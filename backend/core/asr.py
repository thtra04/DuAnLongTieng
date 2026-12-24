"""Nhận dạng giọng nói bằng faster-whisper (CTranslate2).

Vì sao trước đây có đoạn nghe được, đoạn không
----------------------------------------------
Cách cũ đưa CẢ FILE cho faster-whisper; nó giải mã lần lượt từng cửa sổ 30 s và mỗi
khi một cửa sổ hỏng thì nhảy qua NGUYÊN cửa sổ đó mà không báo lỗi:

* model kết bằng một mốc giờ đơn ("hết lời") khi mới đọc được nửa cửa sổ -> nửa sau bị bỏ;
* cửa sổ bị chấm "không có tiếng" vì nhạc nền to -> bỏ cả 30 s;
* lời đầu cửa sổ bị ép bắt đầu trước giây thứ 1 -> mốc giờ lệch sang chỗ khác.

Video có nhạc nền liên tục (recap phim, phim bộ trên bilibili) dính cả ba, nên lời mất
rải rác khắp video. Lượt quét bù cũ chỉ vá được 40 chỗ đầu tiên (video dài thì nửa sau
không bao giờ được vá), khúc lại cắt sát, không có ngữ cảnh nên Whisper vẫn không nghe ra.

Cách làm bây giờ
----------------
1. **Bản đồ tiếng nói** — Silero VAD ngưỡng nhạy (bắt được thoại đè nhạc) chạy trên toàn
   bộ file, từng khối 10 phút cho phim dài khỏi tốn RAM.
2. **Giải mã theo khúc** — gộp vùng tiếng nói thành khúc ≤ 24 s, cắt ở chỗ lặng, rồi giải
   mã TỪNG KHÚC ĐỘC LẬP: một khúc hỏng không kéo theo khúc bên cạnh, mốc giờ bám sát lời.
3. **Quét phần nhạc** (khi không bật "Lọc khoảng lặng") — chỗ VAD bảo không có tiếng nói
   nhưng cũng không im lặng (nhạc, hát) vẫn được nghe, lọc chặt lời bịa.
4. **Nghe bù có ngữ cảnh** — mọi chỗ có tiếng người mà chưa ra chữ được nghe lại kèm âm
   thanh hai bên, ưu tiên chỗ dài, chỉ giữ chữ rơi đúng vào chỗ trống (không trùng lời cũ).
5. Chỗ nào vẫn còn tiếng mà chưa ra chữ thì trả về ``speech_gaps`` để nghe lại ở bước 4.
"""

from __future__ import annotations

import bisect
import math
import os
import re
import sys
import threading
import wave
from pathlib import Path
from typing import Callable

from . import hf_cache
from ..config import MODEL_DIR
from .jobs import JobCancelled
from .languages import name_vi

_lock = threading.Lock()
_cache: dict[tuple, object] = {}
_dll_ready = False
_cache_checked = False
# GPU nhận ra được nhưng tính toán thì lỗi (thiếu cuBLAS/cuDNN, hết VRAM…).
# Biết rồi thì lần sau chọn CPU luôn thay vì lại thất bại giữa đường.
_cuda_broken = False

SR = 16000

# ------------------------------------------------------------ bản đồ tiếng nói
# Ngưỡng Silero cho bản đồ tiếng nói. Mặc định của Silero là 0,5 — thoại đè nhạc nền
# to hay bị chấm 0,3–0,5 nên lọt; 0,35 bắt được mà vẫn bỏ qua nhạc không lời. Lỡ bắt
# nhầm tiếng động thì Whisper không ra chữ hoặc bị bộ lọc lời bịa chặn lại.
MAP_THRESHOLD = 0.35
MAP_NEG_THRESHOLD = 0.2
# Chạy VAD theo khối ngần này giây (phim 2 tiếng không phải nạp ~460 MB vào RAM).
MAP_BLOCK = 600.0
# Chỗ còn sót phải qua VAD ngưỡng chuẩn này mới báo cho người dùng nghe lại.
CONFIRM_THRESHOLD = 0.5

# ------------------------------------------------------------ khúc giải mã
# Mỗi khúc đưa Whisper tối đa ngần này giây (cửa sổ của Whisper là 30 s, chừa chỗ cho lề).
# Khúc dài thì ít phải cắt ngang lời nói liền mạch và ít lượt giải mã hơn.
CHUNK_MAX = 27.0
# Hai vùng tiếng nói cách nhau ít hơn ngần này thì nghe chung một khúc (thêm ngữ cảnh, ít
# lượt giải mã hơn: mỗi khúc dù ngắn cũng tốn trọn một cửa sổ 30 s). Đo thật trên đoạn ghép
# thoại bilibili (CPU): 2 s -> 15 khúc, 4 s -> 10 khúc. Khúc có khoảng nhạc dài dễ "kết sớm"
# hơn, nhưng chỗ đó đã có bước nghe tiếp (`RESUME_*`).
CHUNK_JOIN_GAP = 4.0
# Lề âm thanh thêm vào hai đầu khúc để không xén mất âm đầu/cuối câu.
CHUNK_PAD = 0.3
# Khúc ngắn hơn ngần này được nới thêm âm thanh xung quanh — Whisper nghe câu quá
# ngắn (một tiếng "嗯", "啊") rất kém.
CHUNK_MIN = 2.0
# VAD đã bảo có tiếng nên chỉ bỏ cửa sổ khi Whisper gần như chắc là không có lời.
MAIN_NO_SPEECH = 0.9
# Lượt chính bỏ đoạn có tỉ lệ nén cao hơn ngần này: văn bản lặp vòng, dấu hiệu Whisper bịa
# sau khi đã thử hết các mức temperature. Chỗ đó trống ra và được nghe bù lại.
MAIN_MAX_COMPRESSION = 2.4
# Whisper hay "kết sớm": đọc xong vài câu đầu khúc rồi bỏ trống phần sau (đo thật trên
# đoạn ghép thoại bilibili: khúc 24 s có 10 câu, chỉ ra câu đầu). Còn tiếng chưa ra chữ dài
# ngần này giây thì nghe tiếp ngay phần còn lại của khúc, tối đa `RESUME_ROUNDS` lần.
RESUME_MIN = 1.0
RESUME_ROUNDS = 2

# Khúc nghe ra với độ tin thấp hơn ngần này (avg_logprob) thì dò lại ngôn ngữ của riêng khúc.
# Đo thật (recap bilibili chèn trailer tiếng Anh): ép tiếng Trung lên khúc tiếng Anh thì
# Whisper DỊCH bừa ra chữ Trung (lp ≈ -0,88), còn khúc tiếng Trung thật lp -0,1 … -0,5.
LANG_RECHECK_LOGPROB = -0.7
# ...và chỉ đổi khi chắc chắn: nhạc/ồn thường cho xác suất 0,2–0,5 (đo thật: "nn" 0,20).
LANG_SWITCH_PROB = 0.9
LANG_SWITCH_MIN = 2.5

# Một chữ dài hơn ngần này giây gần như chắc là mốc giờ bị kéo dãn: Whisper gán cả khoảng
# nhạc/lặng (có khi cả lời người khác) phía trước vào chữ đầu câu. Đo thật trên recap
# bilibili: chữ "恶" kéo 181,5–188,5 s, che mất đoạn thoại trailer bên trong; bản cũ còn tệ
# hơn (10,7 s), và dòng phụ đề hiện sớm 10 s. Cắt đầu chữ về `WORD_TRIM_TO` giây trước điểm
# kết thúc (điểm kết thúc thì đúng) — phần lộ ra thành chỗ trống và được nghe bù.
WORD_MAX = 2.0
WORD_TRIM_TO = 1.0

# ------------------------------------------------------------ canh giờ phụ đề
# Whisper hay kéo chữ CUỐI câu sang cả khoảng lặng/nhạc phía sau (và chữ ĐẦU câu sang khoảng
# phía trước), nên dòng phụ đề còn treo sau khi lời đã dứt. Đo thật trên đoạn ghép thoại
# bilibili: 23 % dòng treo quá 0,6 s, dài nhất 1,8 s ("刻" kéo 64,14–65,36 s, lời dứt 64,4 s).
# Canh đầu/cuối từng chữ theo bản đồ tiếng nói "sát" (Silero ngưỡng này, lề 60 ms).
SNAP_THRESHOLD = 0.35
# Chữ được giữ tối đa ngần này giây trước khi tiếng bắt đầu / sau khi tiếng dứt.
SNAP_HEAD = 0.1
SNAP_TAIL = 0.2
# Chữ đầu/cuối câu mà VAD không nghe thấy (âm cuối nói nhỏ dần) thì không cho dài quá
# ngần này lần độ dài chữ thường trong câu, tối thiểu `SNAP_WORD_MIN_CAP` giây.
SNAP_WORD_CAP = 2.5
SNAP_WORD_MIN_CAP = 0.5

# ------------------------------------------------------------ nghe bù
# Mốc giờ từng chữ của Whisper lệch được chừng này giây — nới ra trước khi coi là trống.
WORD_SLACK = 0.25
# Chỗ có tiếng người mà chưa ra chữ dài ít nhất ngần này (giây) mới nghe bù.
RECOVER_MIN = 0.6
# Âm thanh thêm vào mỗi bên khi nghe bù: Whisper cần ngữ cảnh mới nghe ra câu ngắn.
RECOVER_CONTEXT = 1.5
# Chỗ trống dài hơn ngần này được chia nhỏ trước khi nghe bù.
RECOVER_SPLIT = 20.0
# Nghe bù tối đa: ít nhất ngần này chỗ, cộng thêm số chỗ theo mỗi phút video. Ưu tiên
# chỗ dài trước. (Cũ: cứng 40 chỗ ĐẦU video, nên nửa sau phim dài không bao giờ được vá.)
RECOVER_BUDGET = 60
RECOVER_PER_MINUTE = 4
# Chỗ vẫn sót sau lần nghe bù đầu mà dài hơn ngần này thì thử thêm lần nữa, cửa sổ sát.
RETRY_MIN = 1.2

# ------------------------------------------------------------ quét phần nhạc
# Khoảng ngoài các khúc đã nghe dài hơn ngần này mới quét (bắt lời hát, thoại đè nhạc to mà
# VAD bỏ qua). Ngắn hơn thì gần như chỉ là khoảng nghỉ giữa hai câu.
SWEEP_MIN = 3.0
# ...và chỉ quét khi không im lặng: ít nhất ngần này phần khung 100 ms to hơn ngưỡng dBFS.
SWEEP_LOUD_DBFS = -45.0
SWEEP_LOUD_SHARE = 0.25
# Phần nhạc: dùng ngưỡng chuẩn của Whisper để bỏ nhanh cửa sổ chỉ có nhạc, và chỉ giải mã một
# lần (temperature 0): trên nhạc Whisper hay thử lại đủ 6 mức mà vẫn ra rác — đo thật (CPU)
# 5 khoảng nhạc 29 s tốn 50 s, chỉ được thêm 1 câu.
SWEEP_NO_SPEECH = 0.6
SWEEP_TEMPERATURES = (0.0,)
# Nghe bù: thử ít mức temperature hơn mặc định (0 → 1,0); chỗ khó vẫn còn lượt thử lại.
RECOVER_TEMPERATURES = (0.0, 0.2, 0.4)

# ------------------------------------------------------------ đường cũ (không có bản đồ)
# Khi không đọc được file như WAV 16 kHz (không dựng được bản đồ tiếng nói), quét bù các
# khoảng trống dài hơn ngần này (giây). Đo trên recap phim nhạc nền to: ngưỡng 20 s cũ để
# lọt nhiều đoạn thoại 4–13 s.
GAP_RESCAN = 3.5

# Ngưỡng lọc kết quả nghe bù, tránh Whisper bịa lời trên đoạn nhạc/im lặng.
# no_speech nới tới 0,85: lời HÁT hoặc thoại đè nhạc to bị Whisper chấm
# no_speech rất cao (đo thật: "我愛你" hát trên nhạc = 0,84) tuy vẫn là tiếng
# người thật. Chốt chặn thứ thiệt là tỉ lệ nén: lời bịa trên nhạc luôn lặp đi
# lặp lại nên nén rất cao.
RESCAN_MAX_NO_SPEECH = 0.85
RESCAN_MIN_LOGPROB = -1.2
# Đoạn có tỉ lệ nén cao hơn ngần này là văn bản lặp — dấu hiệu Whisper bịa
# (chuẩn của openai-whisper). Onomatopoeia lặp ("啪啪啪…") cũng rơi vào đây,
# bỏ đúng vì đó là tiếng động chứ không phải thoại.
RESCAN_MAX_COMPRESSION = 2.4


# Câu Whisper hay bịa trên nhạc/đoạn lặng: dòng ghi công người làm phụ đề và lời
# kêu gọi đăng ký kênh. Thoại phim gần như không bao giờ chứa mấy chữ này, nên
# thấy là bỏ — kể cả khi độ tin cao. (Đo thật trên video mẫu bắt được
# "字幕by索兰娅" và "請不吝點贊訂閱轉發打賞…".)
_HALLUCINATION_MARKERS = (
    "字幕", "订阅", "訂閱", "点赞", "點贊", "打赏", "打賞", "转发", "轉發",
    "明镜", "明鏡", "点点栏目", "點點欄目", "字幕组", "字幕組", "志愿者", "志願者",
    "谢谢观看", "謝謝觀看", "感谢观看", "感謝觀看", "关注", "關注",
    "amara", "subscribe", "subtitles by", "thanks for watching",
    # Đo thật (phim Thái The Rules EP5): Whisper bịa "โปรดติดตามตอนต่อไป" ("mời đón
    # xem tập sau") 7 lần trên đoạn nhạc, và "Thank you for watching. See you in the
    # next video." trên nhạc mở đầu khi dò nhầm ngôn ngữ.
    "โปรดติดตามตอนต่อไป", "โปรดติดตามต่อไป", "ติดตามชม", "ขอบคุณที่รับชม", "กดติดตาม",
    "thank you for watching", "see you in the next video",
)

# Dò ngôn ngữ trên các khúc có tiếng người trong ngần này giây đầu video...
LANG_PROBE_SPAN = 600.0
# ...cộng xác suất của tối đa ngần này khúc 30 s.
LANG_PROBE_WINDOWS = 3
# Ít tiếng người hơn ngần này (giây) thì không dò được — để faster-whisper tự dò như cũ.
LANG_PROBE_MIN_SPEECH = 3.0
# Đang để medium mà chạy GPU và large-v3 đã có trên máy thì tự đổi sang large-v3 — mọi
# ngôn ngữ. Đo thật, cùng code, chỉ nghe (phụ đề in sẵn trong hình chỉ dùng làm đáp án):
#   5 video bilibili, lỗi chữ medium → large-v3 (cả hai chạy GPU, RTX 3070 Ti):
#   phim bộ 楚乔传 29,7 → 14,2 % · recap kinh dị 12,0 → 8,7 % · recap Disney 46,8 → 35,2 % ·
#   thoại gào trên nhạc 62,1 → 59,1 % · phim Anh (Carol) 18,8 → 16,0 % WER;
#   chữ phồn thể lẫn vào tiếng Trung giản thể 8,3 → 0 %. Khâu nghe lâu gấp ~1,5–2 (vẫn 14–61 s/clip).
#   Phim Thái 40 phút: phụ đề đúng ý 56 % → 72 % / 108 câu gold, dòng lẫn rác 41 → 25.
# (Bench tiếng Trung cũ đọc rõ, ít nhạc: 92,3 → 93,1 % dòng đúng — nên trước đây Trung/Anh
# giữ medium; video bilibili thật có nhạc nền, nói nhanh thì large-v3 hơn rõ.)
_SMALL_MODELS = ("tiny", "base", "small", "medium")
UPGRADE_FROM = "medium"
UPGRADE_TO = "large-v3"
# Đặt VSUB_ASR_AUTO_UPGRADE=0 để luôn chạy đúng model đã chọn.
AUTO_UPGRADE = os.environ.get("VSUB_ASR_AUTO_UPGRADE", "1") != "0"


def _is_boilerplate(text: str) -> bool:
    low = text.strip().lower().strip(".!?…。！？ ")
    # A word like "关注" (pay attention) or the name Amara can be real dialogue.
    return (low in _HALLUCINATION_MARKERS
            or re.fullmatch(r"x+d{2,}", low) is not None
            or low.startswith(("字幕by", "字幕组:", "字幕組：", "subtitles by "))
            # Đo thật (large-v3, 3 s im lặng): "字幕志愿者 杨茜茜" — câu ghi công bịa rất hay gặp
            or low.startswith(("字幕志愿者", "字幕志願者", "字幕提供", "字幕制作", "字幕製作", "字幕由",
                               "中文字幕", "字幕：", "字幕:", "字幕翻译", "字幕翻譯"))
            # Đo thật (recap bilibili, nhạc cuối video): biến thể thiếu chữ "字志愿 杨茜"
            or re.match(r"(?:中文)?字幕?志[愿願]", low) is not None
            or sum(m in low for m in ("點贊", "訂閱", "轉發", "打賞", "点赞", "订阅", "转发", "打赏")) >= 3
            or low == "thank you for watching. see you in the next video"
            # Đo thật (phim Nhật 逃げ恥, lượt quét nhạc, 28/11/2026): "ご視聴ありがとうございました" và
            # biến thể thiếu chữ "ご聴ありがとうございました" trên đoạn chỉ có nhạc. Câu cảm ơn thường
            # ("ありがとうございました") không có 視/聴 nên không bị bỏ.
            or re.fullmatch(r"(?:最後まで)?ご?[視聴]{1,2}(?:いただき|頂き)?(?:本当に)?ありがとうございま(?:した|す)",
                            re.sub(r"[\s、,]", "", low)) is not None
            or "チャンネル登録" in low
            or re.fullmatch(r"시청해\s?주셔서\s?감사합니다", low) is not None
            or ("구독" in low and "좋아요" in low))


def _drop_boilerplate(segs: list[dict], notes: list[str], on_log=None) -> list[dict]:
    """Bỏ các câu Whisper hay bịa (ghi công, "đón xem tập sau"…) ngay ở lượt chính.

    Trước đây chỉ lượt quét bù mới lọc, nên câu bịa ở lượt 1 lọt thẳng ra phụ đề
    (đo thật: 7 dòng "โปรดติดตามตอนต่อไป" trong 8 phút đầu phim Thái).
    """
    kept = [s for s in segs if not _is_boilerplate(s.get("text") or "")]
    dropped = len(segs) - len(kept)
    if dropped:
        notes.append(f"bỏ {dropped} câu Whisper bịa")
        if on_log:
            on_log(f"Bỏ {dropped} câu Whisper hay bịa trên nhạc/đoạn lặng "
                   "(kiểu “đón xem tập sau”, “cảm ơn đã xem”).")
    return kept


_NON_WORD = re.compile(r"[\W_]+", re.UNICODE)


def _echoes_prompt(text: str, prompt: str | None) -> bool:
    """Whisper chép lại gần hết câu gợi ý từ khoá (hay gặp ở khúc nhạc/ồn).

    Chỉ một tên trong danh sách gợi ý ("Tiêu Viêm") thì vẫn là lời thật — chỉ bỏ khi
    đoạn chữ nằm gọn trong câu gợi ý VÀ dài cỡ quá nửa câu đó.
    """
    if not prompt:
        return False
    t = _NON_WORD.sub("", text.lower())
    p = _NON_WORD.sub("", prompt.lower())
    return len(t) >= 4 and t in p and len(t) >= 0.6 * len(p)


def _drop_junk(segs: list[dict], prompt: str | None, notes: list[str], on_log=None) -> list[dict]:
    """Lượt chính: bỏ văn bản lặp vòng và đoạn chép lại câu gợi ý.

    Bỏ đi thì chỗ đó thành "có tiếng mà chưa ra chữ" và được nghe bù lại có ngữ cảnh —
    tốt hơn để nguyên một dòng rác che mất lời thật.
    """
    kept = [s for s in segs
            if s.get("compression_ratio", 1.0) <= MAIN_MAX_COMPRESSION
            and not _echoes_prompt(s.get("text") or "", prompt)]
    dropped = len(segs) - len(kept)
    if dropped:
        notes.append(f"bỏ {dropped} đoạn lặp vòng")
        if on_log:
            on_log(f"Bỏ {dropped} đoạn Whisper đọc lặp vòng / chép lại gợi ý — sẽ nghe lại chỗ đó.")
    return kept


def _suggest_model(model_size: str, lang: str | None, on_log=None, why: str = "") -> None:
    """Vẫn chạy model nhỏ hơn large-v3 thì gợi ý large-v3 (chỉ ghi log)."""
    if not on_log or not lang or model_size not in _SMALL_MODELS:
        return
    on_log(f"Gợi ý: {name_vi(lang)} nhận dạng đúng hơn rõ với model large-v3 (đo thật trên 5 video "
           f"bilibili: lỗi chữ ít đi ~1/4–1/2 so với medium)." + (f" {why}" if why else "")
           + " Đổi ở “Cấu hình nhận dạng” nếu chữ gốc sai nhiều.")


def _model_on_disk(size: str) -> bool:
    """Model đã tải về máy chưa (không tải, không cần mạng)."""
    try:
        from faster_whisper.utils import download_model

        download_model(size, local_files_only=True, cache_dir=str(MODEL_DIR))
        return True
    except Exception:
        return False


def _upgrade_model(model_size: str, lang: str | None, device: str, on_log=None):
    """medium -> nạp large-v3. Trả `(model, "")` hoặc `(None, lý do không đổi)`.

    Chỉ đổi khi chạy GPU (trên CPU large-v3 chậm gấp mấy lần) và model đã có trên máy —
    không tự tải 3,1 GB giữa chừng một job. Nạp hỏng (hết VRAM…) thì giữ medium.
    """
    if not AUTO_UPGRADE or model_size != UPGRADE_FROM or not lang:
        return None, ""
    if device != "cuda":
        return None, f"Đang chạy CPU nên app giữ {UPGRADE_FROM} (large-v3 trên CPU chậm hơn nhiều)."
    if not _model_on_disk(UPGRADE_TO):
        return None, f"Máy chưa có model {UPGRADE_TO} (~3,1 GB) — chọn nó ở “Cấu hình nhận dạng” để tải về."
    try:
        model, used = load_model(UPGRADE_TO, "cuda", on_log=on_log, cpu_fallback=False)
    except Exception as exc:
        return None, f"Không nạp được {UPGRADE_TO} trên GPU ({str(exc)[:80]}) nên giữ {UPGRADE_FROM}."
    with _lock:  # nhả VRAM của medium: job này không dùng tới nữa
        for key in [k for k in _cache if k[0] == model_size and k[1] == "cuda"]:
            _cache.pop(key, None)
    if on_log:
        on_log(f"{name_vi(lang)}: tự chuyển sang Whisper `{UPGRADE_TO}` thay cho `{UPGRADE_FROM}` "
               "vì máy có GPU và đã có model (đo thật trên video bilibili: lỗi chữ ít đi ~1/4–1/2, "
               "khâu nghe lâu gấp ~1,5–2). Đặt VSUB_ASR_AUTO_UPGRADE=0 để giữ đúng model đã chọn.")
    return model, ""


def looks_like_speech(seg: dict) -> bool:
    """Đoạn quét bù này là tiếng người thật, hay Whisper bịa trên nhạc/im lặng?

    Ưu tiên KHÔNG bỏ sót thoại thật: mất một đoạn thoại là khán giả nghe tiếng
    gốc chưa dịch, còn lỡ giữ một dòng bịa thì người dùng xoá tay ở bước 4. Nên
    ngưỡng nới rộng, chỉ chặn những thứ chắc chắn là rác: văn bản lặp (nén cao),
    độ tin quá thấp, và mấy câu ghi công / kêu gọi đăng ký kênh Whisper hay bịa.
    """
    text = (seg.get("text") or "").strip()
    if not text:
        return False
    if _is_boilerplate(text):
        return False
    if seg.get("compression_ratio", 1.0) > RESCAN_MAX_COMPRESSION:
        return False
    if seg.get("avg_logprob", 0.0) < RESCAN_MIN_LOGPROB:
        return False
    if seg.get("no_speech_prob", 0.0) > RESCAN_MAX_NO_SPEECH:
        return False
    return True


def _prepare_cuda_dlls() -> None:
    """Nạp cuBLAS/cuDNN từ các wheel nvidia-* (Windows cần add_dll_directory)."""
    global _dll_ready
    if _dll_ready:
        return
    _dll_ready = True
    if sys.platform != "win32":
        return
    try:
        import nvidia  # type: ignore
    except Exception:
        return
    # `nvidia` là namespace package -> __file__ là None, phải đọc __path__
    roots = [Path(p) for p in getattr(nvidia, "__path__", [])]
    if not roots and getattr(nvidia, "__file__", None):
        roots = [Path(nvidia.__file__).parent]
    for base in roots:
        for sub in ("cublas", "cudnn", "cuda_runtime", "cuda_nvrtc"):
            binpath = base / sub / "bin"
            if binpath.is_dir():
                try:
                    os.add_dll_directory(str(binpath))
                except Exception:
                    pass
                os.environ["PATH"] = str(binpath) + os.pathsep + os.environ.get("PATH", "")


def _repair_model_cache(on_log=None) -> None:
    """Dựng lại symlink cache HuggingFace bị dẹp (xem app/hf_cache.py)."""
    global _cache_checked
    if _cache_checked:
        return
    _cache_checked = True
    try:
        fixed = hf_cache.repair(MODEL_DIR)
    except Exception:
        return
    if fixed and on_log:
        on_log(f"Đã sửa {len(fixed)} file model bị mất liên kết trong cache.")


def gpu_available() -> bool:
    if _cuda_broken:
        return False
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


# Thư viện CUDA thiếu chỉ bung lỗi lúc tính toán thật, không phải lúc nạp model
# — nên phải bắt ở chỗ transcribe mới rơi về CPU được.
_CUDA_ERROR_HINTS = ("cublas", "cudnn", "cudart", "cuda", "libcu", "gpu")


def _is_cuda_failure(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(hint in msg for hint in _CUDA_ERROR_HINTS)


def _forget_cuda_model(size: str) -> None:
    """Bỏ model CUDA khỏi cache và ghi nhận GPU không dùng được."""
    global _cuda_broken
    _cuda_broken = True
    with _lock:
        for key in [k for k in _cache if k[0] == size and k[1] == "cuda"]:
            _cache.pop(key, None)


def load_model(size: str = "medium", device: str = "auto", on_log=None, cpu_fallback: bool = True):
    """Nạp (và cache) model Whisper. device: auto | cuda | cpu

    `cpu_fallback=False`: GPU nạp hỏng thì báo lỗi thay vì lặng lẽ nạp bản CPU.
    """
    from faster_whisper import WhisperModel

    _prepare_cuda_dlls()
    _repair_model_cache(on_log)

    if device == "auto":
        device = "cuda" if gpu_available() else "cpu"
    compute = "float16" if device == "cuda" else "int8"
    key = (size, device, compute)

    with _lock:
        if key in _cache:
            return _cache[key], device

        try:
            model = WhisperModel(
                size, device=device, compute_type=compute, download_root=str(MODEL_DIR)
            )
        except Exception:
            if device != "cpu" and cpu_fallback:
                # GPU hỏng (thiếu cuDNN, hết VRAM...) -> rơi về CPU
                device, compute = "cpu", "int8"
                key = (size, device, compute)
                if key in _cache:
                    return _cache[key], device
                model = WhisperModel(
                    size, device="cpu", compute_type="int8", download_root=str(MODEL_DIR)
                )
            else:
                raise
        _cache[key] = model
        return model, device


# ------------------------------------------------------------------ tiện ích


def _collect(segments, on_seg=None) -> list[dict]:
    """Đổi generator segment của faster-whisper thành list dict thuần."""
    out: list[dict] = []
    for seg in segments:
        item = {
            "start": float(seg.start),
            "end": float(seg.end),
            "text": seg.text,
            "no_speech_prob": float(getattr(seg, "no_speech_prob", 0.0) or 0.0),
            "avg_logprob": float(getattr(seg, "avg_logprob", 0.0) or 0.0),
            "compression_ratio": float(getattr(seg, "compression_ratio", 1.0) or 1.0),
            "words": [
                {"word": w.word, "start": float(w.start), "end": float(w.end)}
                for w in (seg.words or [])
                if w.word is not None and w.start is not None and w.end is not None
            ],
        }
        out.append(item)
        if on_seg:
            on_seg(item)
    return out


def voiced_time(segs: list[dict]) -> float:
    """Tổng thời lượng có lời (đã gộp các đoạn chồng nhau)."""
    if not segs:
        return 0.0
    merged: list[list[float]] = []
    for s in sorted(segs, key=lambda x: x["start"]):
        if merged and s["start"] <= merged[-1][1] + 0.01:
            merged[-1][1] = max(merged[-1][1], s["end"])
        else:
            merged.append([s["start"], s["end"]])
    return sum(b - a for a, b in merged)


def coverage(segs: list[dict], duration: float) -> float:
    """Phụ đề chạy tới đâu so với thời lượng video (0..1)."""
    if not segs or duration <= 0:
        return 0.0
    return min(1.0, max(s["end"] for s in segs) / duration)


def find_gaps(segs: list[dict], duration: float, min_gap: float = GAP_RESCAN) -> list[tuple]:
    """Các khoảng trống dài trong timeline, kể cả phần đầu và phần đuôi."""
    gaps: list[tuple] = []
    prev = 0.0
    for s in sorted(segs, key=lambda x: x["start"]):
        if s["start"] - prev >= min_gap:
            gaps.append((prev, s["start"]))
        prev = max(prev, s["end"])
    if duration - prev >= min_gap:
        gaps.append((prev, duration))
    return gaps


# ------------------------------------------------------------------ phép tính trên khoảng


def _merge(spans, join: float = 0.0) -> list[tuple]:
    """Gộp các khoảng chồng nhau (hoặc cách nhau không quá `join` giây)."""
    out: list[list[float]] = []
    for a, b in sorted(spans):
        if b <= a:
            continue
        if out and a <= out[-1][1] + join:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def _subtract(spans, cover) -> list[tuple]:
    """Phần của `spans` không nằm trong `cover` (cả hai đã sắp xếp, `cover` đã gộp)."""
    out: list[tuple] = []
    j = 0
    for a, b in spans:
        cur = a
        while j < len(cover) and cover[j][1] <= cur:
            j += 1
        k = j
        while k < len(cover) and cover[k][0] < b:
            if cover[k][0] > cur:
                out.append((cur, cover[k][0]))
            cur = max(cur, cover[k][1])
            k += 1
        if cur < b:
            out.append((cur, b))
    return out


def _intersect(xs, ys) -> list[tuple]:
    """Phần chung của hai danh sách khoảng đã sắp xếp, không chồng nhau."""
    out: list[tuple] = []
    i = j = 0
    while i < len(xs) and j < len(ys):
        lo, hi = max(xs[i][0], ys[j][0]), min(xs[i][1], ys[j][1])
        if hi > lo:
            out.append((lo, hi))
        if xs[i][1] < ys[j][1]:
            i += 1
        else:
            j += 1
    return out


def _total(spans) -> float:
    return sum(b - a for a, b in spans)


def _timed(segs: list[dict]) -> list[dict]:
    """Các mốc có giờ thật: từng chữ, hoặc cả đoạn nếu Whisper không trả mốc chữ."""
    return [w for s in segs for w in (s.get("words") or [s]) if w["end"] > w["start"]]


def _cover_of(segs: list[dict], slack: float = 0.0) -> list[tuple]:
    return _merge((w["start"] - slack, w["end"] + slack) for w in _timed(segs))


def _overlap_len(a: float, b: float, cover: list[tuple], starts: list[float]) -> float:
    i = max(0, bisect.bisect_right(starts, a) - 1)
    got = 0.0
    while i < len(cover) and cover[i][0] < b:
        got += max(0.0, min(b, cover[i][1]) - max(a, cover[i][0]))
        i += 1
    return got


# ------------------------------------------------------------------ đọc WAV


def _pcm(wav, start: float, end: float):
    import numpy as np

    if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, SR):
        raise ValueError("Cần WAV mono PCM 16 kHz.")
    pos = min(max(0, round(start * SR)), wav.getnframes())
    wav.setpos(pos)
    raw = wav.readframes(max(0, round(end * SR) - pos))
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0


def _wav_seconds(path: str) -> float | None:
    """Thời lượng nếu là WAV mono 16 bit 16 kHz (định dạng media.extract_audio ghi ra)."""
    try:
        with wave.open(str(path), "rb") as w:
            if (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, SR):
                return w.getnframes() / SR
    except (OSError, EOFError, wave.Error):
        pass
    return None


# ------------------------------------------------------------------ bản đồ tiếng nói


def _vad_options(threshold: float, tight: bool = False):
    from faster_whisper.vad import VadOptions

    neg = MAP_NEG_THRESHOLD if threshold == MAP_THRESHOLD else max(0.01, threshold - 0.15)
    if tight:
        # Bản đồ "sát" để canh giờ chữ: lề nhỏ, tách cả khoảng nghỉ ngắn giữa hai câu.
        return VadOptions(threshold=threshold, neg_threshold=neg, min_speech_duration_ms=80,
                          min_silence_duration_ms=120, speech_pad_ms=60)
    # Cắt ở khoảng lặng 0,3 s để chia khúc đúng chỗ ngắt câu; lề 0,2 s giữ âm đầu/cuối.
    return VadOptions(threshold=threshold, neg_threshold=neg, min_speech_duration_ms=150,
                      min_silence_duration_ms=300, speech_pad_ms=200, max_speech_duration_s=CHUNK_MAX)


def speech_map(path: str, threshold: float = MAP_THRESHOLD, spans=None, tight: bool = False) -> list[tuple]:
    """Các vùng có tiếng người (giây) trên toàn file — hoặc chỉ trong `spans`.

    Chạy Silero theo khối `MAP_BLOCK` giây; vùng nói vắt qua ranh hai khối được nối lại.
    Hai vùng VAD tách riêng (dù sát nhau) được giữ riêng để chia khúc đúng chỗ ngắt câu.
    `tight=True`: lề nhỏ, dùng để canh mốc giờ chữ (`snap_words`), không dùng để chia khúc.
    """
    from faster_whisper.vad import get_speech_timestamps

    opts = _vad_options(threshold, tight)
    found: list[list[float]] = []
    with wave.open(str(path), "rb") as wav:
        length = wav.getnframes() / SR
        for a0, b0 in spans or [(0.0, length)]:
            a, b0 = max(0.0, a0), min(length, b0)
            while a < b0 - 0.05:
                b = min(b0, a + MAP_BLOCK)
                audio = _pcm(wav, a, b)
                for k, s in enumerate(get_speech_timestamps(audio, opts) if len(audio) >= 512 else []):
                    lo, hi = a + s["start"] / SR, min(b, a + s["end"] / SR)
                    if k == 0 and found and found[-1][1] >= a - 0.05 and lo <= a + 0.05:
                        found[-1][1] = max(found[-1][1], hi)  # nói vắt qua ranh khối
                    elif hi > lo:
                        found.append([lo, hi])
                a = b
    found.sort()
    return [(round(a, 3), round(b, 3)) for a, b in found]


def plan_chunks(regions: list[tuple], total: float) -> list[tuple]:
    """Gộp vùng tiếng nói thành khúc giải mã ≤ `CHUNK_MAX` s, mỗi khúc có lề hai đầu.

    Hai khúc không bao giờ chồng lên nhau (lề dừng ở điểm giữa hai khúc), nên một câu
    không thể bị nghe hai lần.
    """
    cores: list[list[float]] = []
    for a, b in regions:
        n = max(1, math.ceil((b - a) / CHUNK_MAX - 1e-9))
        step = (b - a) / n
        for i in range(n):
            lo, hi = a + i * step, (b if i == n - 1 else a + (i + 1) * step)
            if cores and lo - cores[-1][1] <= CHUNK_JOIN_GAP and hi - cores[-1][0] <= CHUNK_MAX:
                cores[-1][1] = max(cores[-1][1], hi)
            else:
                cores.append([lo, hi])
    out: list[tuple] = []
    for i, (lo, hi) in enumerate(cores):
        left = (cores[i - 1][1] + lo) / 2 if i else 0.0
        right = (hi + cores[i + 1][0]) / 2 if i + 1 < len(cores) else max(total, hi)
        lo2, hi2 = max(left, lo - CHUNK_PAD), min(right, hi + CHUNK_PAD)
        short = CHUNK_MIN - (hi2 - lo2)
        if short > 0:
            lo2, hi2 = max(left, lo2 - short / 2), min(right, hi2 + short / 2)
        out.append((round(lo2, 3), round(hi2, 3)))
    return out


def missed_speech(regions: list[tuple], segs: list[dict], min_len: float = RECOVER_MIN) -> list[tuple]:
    """Phần có tiếng người (theo bản đồ) mà chưa có chữ nào rơi vào."""
    pieces = _merge(_subtract(regions, _cover_of(segs, WORD_SLACK)), join=0.01)
    return [(round(a, 3), round(b, 3)) for a, b in pieces if b - a >= min_len]


def _loud_enough(path: str, span: tuple) -> bool:
    """Khoảng này có âm thanh (nhạc, hát, ồn) chứ không phải im lặng?"""
    import numpy as np

    with wave.open(str(path), "rb") as wav:
        audio = _pcm(wav, *span)
    frame = SR // 10
    n = len(audio) // frame
    if n == 0:
        return False
    rms = np.sqrt(np.mean(audio[: n * frame].reshape(n, frame) ** 2, axis=1) + 1e-12)
    loud = 20 * np.log10(rms) > SWEEP_LOUD_DBFS
    return float(loud.mean()) >= SWEEP_LOUD_SHARE


# ------------------------------------------------------------------ dò ngôn ngữ


def _read_head(audio_path: str, seconds: float):
    """Mẫu âm thanh 16 kHz mono (float32) của `seconds` giây đầu file.

    File audio.wav của app là PCM 16 bit, 16 kHz, mono (media.extract_audio) nên đọc
    thẳng phần đầu, khỏi giải mã cả phim dài vào RAM; file khác thì nhờ faster-whisper.
    """
    import numpy as np

    try:
        with wave.open(audio_path, "rb") as w:
            if w.getframerate() == SR and w.getnchannels() == 1 and w.getsampwidth() == 2:
                raw = w.readframes(int(seconds * SR))
                return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    except (wave.Error, OSError, EOFError):
        pass
    from faster_whisper.audio import decode_audio

    return decode_audio(audio_path, sampling_rate=SR)[: int(seconds * SR)]


def _probe_language(model, speech) -> tuple[str | None, float]:
    """Cộng xác suất ngôn ngữ của tối đa `LANG_PROBE_WINDOWS` khúc 30 s tiếng người."""
    window = 30 * SR
    totals: dict[str, float] = {}
    used = 0
    for k in range(0, min(len(speech), LANG_PROBE_WINDOWS * window), window):
        piece = speech[k:k + window]
        if used and len(piece) < 5 * SR:
            break  # khúc cuối quá ngắn, chỉ làm nhiễu
        _lang, _prob, probs = model.detect_language(audio=piece)
        for code, p in probs:
            totals[code] = totals.get(code, 0.0) + float(p)
        used += 1
    if not totals:
        return None, 0.0
    best = max(totals, key=totals.get)
    return best, totals[best] / used


def detect_language(model, audio_path: str) -> tuple[str | None, float]:
    """Dò ngôn ngữ trên các khúc CÓ TIẾNG NGƯỜI thay vì 30 s đầu file.

    Để faster-whisper tự dò thì nó chỉ nghe 30 s đầu (khi tắt VAD); phim mở đầu bằng
    nhạc là đoán bừa, rồi CẢ BÀI bị giải mã bằng ngôn ngữ sai. Đo thật (phim Thái The
    Rules EP5, 30 s đầu là nhạc): tự dò ra "nn" (Na Uy, xác suất 0,20) → câu bịa tiếng
    Anh, chữ Thái lẫn rác La-tinh/Ả Rập, 27/108 câu bị sót. Ở đây: lọc VAD trên 10 phút
    đầu, cộng xác suất ngôn ngữ của tối đa 3 khúc 30 s tiếng người → "th" 0,98, tốn ~3 s;
    bench tiếng Trung vẫn "zh" 1,00.

    Trả (mã, xác suất trung bình), hoặc (None, 0.0) nếu không đủ tiếng người.
    """
    import numpy as np
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    head = _read_head(audio_path, LANG_PROBE_SPAN)
    chunks = get_speech_timestamps(head, VadOptions(min_silence_duration_ms=500))
    if sum(c["end"] - c["start"] for c in chunks) < LANG_PROBE_MIN_SPEECH * SR:
        return None, 0.0
    return _probe_language(model, np.concatenate([head[c["start"]:c["end"]] for c in chunks]))


def _detect_in_regions(model, audio_path: str, regions: list[tuple]) -> tuple[str | None, float]:
    """10 phút đầu không đủ tiếng người (mở đầu dài bằng nhạc) -> dò trên bản đồ cả phim."""
    import numpy as np

    pieces, got = [], 0.0
    with wave.open(audio_path, "rb") as wav:
        for a, b in regions:
            pieces.append(_pcm(wav, a, b))
            got += b - a
            if got >= LANG_PROBE_WINDOWS * 30:
                break
    if got < LANG_PROBE_MIN_SPEECH:
        return None, 0.0
    return _probe_language(model, np.concatenate(pieces))


# ------------------------------------------------------------------ giải mã một khúc


def _decode(
    model,
    audio_path: str,
    language: str | None,
    initial_prompt: str | None,
    total: float,
    clip: tuple[float, float] | None = None,
    vad: bool = False,
    no_speech: float | None = MAIN_NO_SPEECH,
    on_progress: Callable[[float], None] | None = None,
    recheck_lang: bool = True,
    temperatures: tuple[float, ...] | None = None,
) -> tuple[list[dict], object]:
    """Giải mã cả file (`clip=None`) hoặc một khúc; mốc giờ trả về theo giờ của cả file.

    `no_speech=None`: không bao giờ bỏ cửa sổ vì "không có tiếng" — dùng khi đã biết
    chắc chỗ đó có tiếng người (nghe bù); lọc rác do ta tự làm sau.

    `recheck_lang`: khúc nghe ra kém tin cậy thì dò ngôn ngữ của riêng khúc; chắc chắn là
    tiếng khác (trailer tiếng Anh chèn trong recap tiếng Trung…) thì nghe lại bằng tiếng đó.
    Đoạn nghe theo tiếng khác mang khoá ``"lang"``.
    """
    kwargs = dict(
        task="transcribe",
        beam_size=5,
        word_timestamps=True,
        condition_on_previous_text=False,
        initial_prompt=initial_prompt or None,
    )
    if temperatures:
        kwargs["temperature"] = list(temperatures)
    if vad:
        kwargs["vad_filter"] = True
        kwargs["vad_parameters"] = {"min_silence_duration_ms": 500}
    else:
        kwargs["vad_filter"] = False
        kwargs["no_speech_threshold"] = no_speech
    audio = audio_path
    offset = 0.0
    if clip:
        try:
            with wave.open(str(audio_path), "rb") as wav:
                audio = _pcm(wav, *clip)
            offset = clip[0]
        except (OSError, EOFError, ValueError, wave.Error):
            kwargs["clip_timestamps"] = list(clip)
        else:
            if len(audio) < SR // 10:
                return [], None

    lo = clip[0] if clip else 0.0
    hi = clip[1] if clip else (total or float("inf"))

    def run(lang, progress=None):
        segments, info = model.transcribe(audio, language=lang, **kwargs)
        span = max(0.1, (hi if math.isfinite(hi) else float(getattr(info, "duration", 0) or 0)) - lo)

        def report(item: dict) -> None:
            if progress:
                progress(min(1.0, (item["end"] + offset - lo) / span))

        segs = _collect(segments, report)
        if clip or math.isfinite(hi):
            for s in segs:
                for timed in [s, *s["words"]]:
                    timed["start"] = max(lo, timed["start"] + offset)
                    timed["end"] = min(hi, timed["end"] + offset)
                if s["words"]:
                    s["words"] = [w for w in s["words"] if w["end"] > w["start"]]
                    if clip:
                        s["text"] = "".join(w["word"] for w in s["words"]).strip()
            segs = [s for s in segs if s["end"] > s["start"] and s["text"].strip()]
        return _trim_stretched(segs), info

    segs, info = run(language, on_progress)
    if (recheck_lang and language and not isinstance(audio, str) and len(audio) >= LANG_SWITCH_MIN * SR
            and _confidence(segs) < LANG_RECHECK_LOGPROB):
        try:
            other, prob, _ = model.detect_language(audio=audio)
        except Exception:
            other, prob = None, 0.0
        if other and other != language and prob >= LANG_SWITCH_PROB:
            alt, alt_info = run(other)
            if alt and _confidence(alt) > _confidence(segs):
                for s in alt:
                    s["lang"] = other
                segs, info = alt, alt_info
    if on_progress:
        on_progress(1.0)
    return segs, info


def _resume(model, audio_path, lang, prompt, total, chunk, regions, got,
            cancel: Callable[[], None] | None = None) -> list[dict]:
    """Khúc "kết sớm": nghe tiếp phần còn tiếng mà chưa ra chữ, ngay trong khúc đó.

    Một lượt dài từ chỗ hụt tới cuối khúc vừa giữ ngữ cảnh vừa đỡ tốn hơn nhiều lần nghe
    bù lẻ tẻ từng câu. Chỉ giữ chữ rơi vào chỗ còn trống (không chép lại câu đã có).
    """
    a, b = chunk
    inside = _intersect(regions, [(a, b)])
    for _ in range(RESUME_ROUNDS):
        if cancel:
            cancel()
        left = missed_speech(inside, got, RESUME_MIN)
        if not left or not got:
            break  # khúc không ra chữ nào: giải mã lại y hệt là phí — để lượt nghe bù có ngữ cảnh
        lo = max(a, left[0][0] - 0.5)
        if lo <= a + 0.05:
            break  # cùng cửa sổ với lần vừa giải mã
        more, _ = _decode(model, audio_path, lang, prompt, total, (lo, b), no_speech=MAIN_NO_SPEECH,
                          on_progress=(lambda _p: cancel()) if cancel else None)
        cover = _cover_of(got)
        starts = [c[0] for c in cover]
        new = [c for s in more for c in _carve(s, left, cover, starts)]
        if not new:
            break
        got = sorted(got + new, key=lambda s: s["start"])
    return got


_SENTENCE_END = tuple("。！？!?.…")


def _join(first: dict, second: dict) -> None:
    """Gộp `second` vào `first` (hai nửa của một câu bị cắt ở ranh giới khúc)."""
    if first["words"] or second["words"]:
        def as_words(s: dict) -> list[dict]:  # nửa không có mốc chữ: coi cả nửa là một chữ
            return s["words"] or [{"word": s["text"], "start": s["start"], "end": s["end"]}]

        first["words"] = as_words(first) + as_words(second)
        first["text"] = "".join(w["word"] for w in first["words"]).strip()
    else:
        first["text"] = (first["text"].rstrip() + " " + second["text"].lstrip()).strip()
    first["end"] = max(first["end"], second["end"])
    first["no_speech_prob"] = max(first.get("no_speech_prob", 0.0), second.get("no_speech_prob", 0.0))
    first["avg_logprob"] = min(first.get("avg_logprob", 0.0), second.get("avg_logprob", 0.0))
    first["compression_ratio"] = max(first.get("compression_ratio", 1.0), second.get("compression_ratio", 1.0))


def _stitch(chunks: list[tuple], per_chunk: list[list[dict]]) -> list[dict]:
    """Nối câu bị cắt ngang ở ranh giới hai khúc liền nhau.

    Nói liền quá `CHUNK_MAX` giây thì buộc phải cắt ở khoảng ngắt ngắn nhất (có khi giữa
    câu: "怎么看 | 都不像…"). Mỗi đoạn Whisper thành một dòng phụ đề, nên không nối lại
    là ra dòng cụt chỉ 3 chữ.
    """
    out: list[dict] = []
    prev_last = None
    for k, got in enumerate(per_chunk):
        got = sorted(got, key=lambda s: s["start"])
        touching = k > 0 and chunks[k - 1][1] >= chunks[k][0] - 1e-6
        joined = False
        if touching and prev_last is not None and got:
            t, first = chunks[k][0], got[0]
            tail = prev_last["text"].strip().rstrip("\"'”’»)]」』")
            if (t - prev_last["end"] <= 0.5 and first["start"] - t <= 0.5
                    and not tail.endswith(_SENTENCE_END) and prev_last.get("lang") == first.get("lang")):
                _join(prev_last, first)
                got, joined = got[1:], True
        out.extend(got)
        if got:
            prev_last = max(got, key=lambda s: s["end"])
        elif not joined:
            prev_last = None
    return out


def snap_words(segs: list[dict], tight: list[tuple]) -> list[dict]:
    """Kéo đầu/cuối từng chữ về đúng chỗ có tiếng (theo bản đồ "sát" `tight`).

    Chỉ cắt phần chữ thò ra khoảng lặng/nhạc, không bao giờ xoá chữ; chữ không chạm vùng
    tiếng nào (VAD không nghe thấy, ví dụ lời đè nhạc rất to) thì giữ nguyên. Chữ cuối câu
    bám vùng tiếng nơi chữ BẮT ĐẦU (phần kéo dãn nằm ở đuôi), chữ đầu câu bám vùng tiếng
    nơi chữ KẾT THÚC (phần kéo dãn nằm ở đầu).
    """
    if not tight:
        return segs
    starts = [a for a, _ in tight]

    def touching(a: float, b: float) -> list[tuple]:
        i = bisect.bisect_left(starts, b)
        out = []
        while i > 0 and tight[i - 1][1] > a:
            i -= 1
            out.append(tight[i])
        return out[::-1]

    for s in segs:
        words = s.get("words") or []
        n = len(words)
        durs = sorted(w["end"] - w["start"] for w in words)
        cap = max(SNAP_WORD_MIN_CAP, SNAP_WORD_CAP * durs[n // 2]) if n else 0.0
        for i, w in enumerate(words):
            hits = touching(w["start"], w["end"])
            if not hits:
                # VAD không nghe thấy: chỉ chặn chữ đầu/cuối câu dài bất thường.
                if w["end"] - w["start"] > cap:
                    if i == n - 1:
                        w["end"] = round(w["start"] + cap, 3)
                    elif i == 0:
                        w["start"] = round(w["end"] - cap, 3)
                continue
            if n == 1:
                first = last = max(hits, key=lambda r: min(r[1], w["end"]) - max(r[0], w["start"]))
            elif i == 0:
                first = last = hits[-1]
            elif i == n - 1:
                first = last = hits[0]
            else:
                first, last = hits[0], hits[-1]
            lo = max(w["start"], first[0] - SNAP_HEAD)
            hi = min(w["end"], last[1] + SNAP_TAIL)
            if hi - lo >= 0.05:
                w["start"], w["end"] = round(lo, 3), round(hi, 3)
        if words:
            s["start"], s["end"] = words[0]["start"], max(w["end"] for w in words)
    return segs


def _trim_stretched(segs: list[dict]) -> list[dict]:
    """Chữ bị kéo dãn quá `WORD_MAX` giây: cắt đầu chữ, giữ điểm kết thúc (xem `WORD_MAX`)."""
    for s in segs:
        words = s.get("words") or []
        for w in words:
            if w["end"] - w["start"] > WORD_MAX:
                w["start"] = w["end"] - WORD_TRIM_TO
        if words:
            s["start"] = max(s["start"], words[0]["start"])
    return segs


# Chỉ chữ kana thật: bỏ "・" và "ー" — tiếng Trung cũng dùng hai dấu này.
_KANA = re.compile(r"[ぁ-ゖァ-ヺㇰ-ㇿ]")
_HANGUL = re.compile(r"[가-힯ᄀ-ᇿ]")


def _script_lang(text: str) -> str | None:
    """Chữ viết tự nói lên thứ tiếng: có kana là tiếng Nhật, có Hangul là tiếng Hàn."""
    if _KANA.search(text):
        return "ja"
    if _HANGUL.search(text):
        return "ko"
    return None


def _confidence(segs: list[dict]) -> float:
    """avg_logprob trung bình theo thời lượng; không ra chữ nào thì coi như rất thấp."""
    dur = sum(s["end"] - s["start"] for s in segs)
    if dur <= 0:
        return -10.0
    return sum(s.get("avg_logprob", 0.0) * (s["end"] - s["start"]) for s in segs) / dur


def _carve(seg: dict, spans: list[tuple], cover: list[tuple], starts: list[float]) -> list[dict]:
    """Giữ những chữ của `seg` rơi vào `spans` và chưa có trong `cover` (lời đã nghe ra).

    Khúc nghe bù có thêm âm thanh hai bên làm ngữ cảnh, nên Whisper đọc lại cả lời ở
    hai bên — phần đó đã có rồi, giữ lại là dòng phụ đề bị lặp. Chữ được giữ mà bị ngắt
    quãng bởi chữ đã có thì tách thành đoạn riêng (không để một đoạn mới trùm lên đoạn cũ).
    """
    words = seg["words"] or [{"word": seg["text"], "start": seg["start"], "end": seg["end"]}]
    runs: list[list[dict]] = [[]]
    for w in words:
        mid = (w["start"] + w["end"]) / 2
        inside = any(a - 0.15 <= mid <= b + 0.15 for a, b in spans)
        heard = _overlap_len(w["start"], w["end"], cover, starts) > 0.5 * max(0.02, w["end"] - w["start"])
        if inside and not heard:
            runs[-1].append(w)
        elif runs[-1]:
            runs.append([])
    out = []
    for keep in runs:
        text = "".join(w["word"] for w in keep).strip()
        if text:
            out.append({**seg, "start": keep[0]["start"], "end": keep[-1]["end"], "text": text,
                        "words": keep if seg["words"] else []})
    return out


def _listen_spans(model, audio_path, lang, prompt, total, windows, segs, no_speech,
                  on_progress=None, on_log=None, label="Nghe bù", guard: str | None = None,
                  temperatures: tuple[float, ...] | None = None,
                  seen_langs: list | None = None,
                  cancel: Callable[[], None] | None = None) -> list[dict]:
    """Giải mã từng cửa sổ `(lo, hi, spans)`, trả các đoạn MỚI nằm trong `spans`.

    `prompt` là gợi ý đưa cho Whisper lượt này (có thể bỏ trống); `guard` là gợi ý gốc của
    người dùng — đoạn nào chép lại nó vẫn bị bỏ, kể cả ở lượt không dùng gợi ý.
    """
    guard = guard or prompt
    cover = _cover_of(segs)
    starts = [a for a, _ in cover]
    added: list[dict] = []
    for wi, (lo, hi, spans) in enumerate(windows):
        if cancel:
            cancel()

        def prog(x: float, wi=wi) -> None:
            if cancel:
                cancel()
            if on_progress:
                on_progress((wi + x) / len(windows))

        try:
            got, info = _decode(model, audio_path, lang, prompt, total, (lo, hi), no_speech=no_speech,
                                on_progress=prog, temperatures=temperatures)
        except JobCancelled:
            raise
        except Exception as exc:
            if on_log:
                on_log(f"{label} {lo:.0f}–{hi:.0f}s lỗi, bỏ qua: {exc}")
            continue
        if seen_langs is not None and info is not None and getattr(info, "language", None):
            seen_langs.append(info.language)
        new = [c for s in got for c in _carve(s, spans, cover, starts)
               if looks_like_speech(c) and not _echoes_prompt(c["text"], guard)]
        if new:
            added.extend(new)
            # Cửa sổ sau có thể gối lên cửa sổ này (chỗ trống dài bị chia nhỏ): chữ vừa nhận
            # phải tính là "đã có" ngay, không thì được thêm lần nữa.
            cover = _merge(cover + _cover_of(new))
            starts = [a for a, _ in cover]
    if on_progress:
        on_progress(1.0)
    return added


def _recovery_windows(targets: list[tuple], total: float, context: float) -> list[list]:
    """Mỗi chỗ trống + `context` giây hai bên; chỗ gần nhau nghe chung một cửa sổ."""
    pieces: list[tuple] = []
    for a, b in targets:
        n = max(1, math.ceil((b - a) / RECOVER_SPLIT - 1e-9))
        step = (b - a) / n
        pieces.extend((a + i * step, b if i == n - 1 else a + (i + 1) * step) for i in range(n))
    end = total or float("inf")
    windows: list[list] = []
    for a, b in sorted(pieces):
        lo, hi = max(0.0, a - context), min(end, b + context)
        if windows and lo <= windows[-1][1] and hi - windows[-1][0] <= CHUNK_MAX + 2 * context:
            windows[-1][1] = max(windows[-1][1], hi)
            windows[-1][2].append((a, b))
        else:
            windows.append([lo, hi, [(a, b)]])
    return windows


# ------------------------------------------------------------------ chính


def transcribe(
    audio_path: str | Path,
    language: str | None = None,
    model_size: str = "medium",
    device: str = "auto",
    duration: float = 0.0,
    vad: bool = False,
    initial_prompt: str | None = None,
    auto_fix: bool = True,
    on_progress: Callable[[float], None] | None = None,
    on_log: Callable[[str], None] | None = None,
    cancel: Callable[[], None] | None = None,
) -> dict:
    """Trả về {language, duration, words, segments, coverage, speech_gaps, ...}

    `vad=True`: chỉ nghe những chỗ VAD bảo có tiếng nói (nhanh hơn, có thể sót lời hát).
    `vad=False` (mặc định): nghe thêm cả phần nhạc/không lời để bắt lời hát, thoại đè nhạc.
    `auto_fix=True`: nghe bù mọi chỗ có tiếng người mà lượt chính chưa ra chữ.
    """
    audio_path = str(audio_path)
    prompt = (initial_prompt or "").strip() or None
    check = cancel or (lambda: None)

    def log(msg: str) -> None:
        if on_log:
            on_log(msg)

    check()
    model, used_device = load_model(model_size, device, on_log=on_log)
    check()
    log(f"Whisper `{model_size}` chạy trên {used_device.upper()}"
        + (" (chỉ nghe chỗ VAD bảo có tiếng nói)" if vad else ""))

    # ------- bản đồ tiếng nói trên toàn file
    wav_len = _wav_seconds(audio_path)
    total = duration or wav_len or 0.0
    regions: list[tuple] | None = None
    if wav_len:
        try:
            regions = speech_map(audio_path)
        except Exception as exc:
            log(f"Không dựng được bản đồ tiếng nói bằng VAD ({exc}) — nghe cả file theo cách cũ.")
    if regions is not None:
        regions = [(a, min(b, total)) for a, b in regions if a < total]
        log(f"Bản đồ tiếng nói: {_total(regions):.0f}s có tiếng người trên {total:.0f}s "
            f"({len(regions)} vùng).")

    # ------- dò ngôn ngữ trên phần có tiếng người, rồi dùng CHUNG cho mọi khúc.
    # Để None thì mỗi khúc lại tự dò trên khúc nhạc/ồn của nó (đo thật: ra "Mẹ", "Mبة",
    # "M//" giữa phim Thái).
    lang = language or None
    probe_prob = 0.0
    if not lang:
        try:
            lang, probe_prob = detect_language(model, audio_path)
            if not lang and regions:
                lang, probe_prob = _detect_in_regions(model, audio_path, regions)
        except Exception as exc:  # dò hỏng thì để faster-whisper tự dò như trước
            lang, probe_prob = None, 0.0
            log(f"Không dò trước được ngôn ngữ ({exc}) — để Whisper tự dò.")
        if lang:
            log(f"Ngôn ngữ nghe được: {name_vi(lang)} ({lang}, độ tin {probe_prob:.2f}), "
                "dò trên các khúc có tiếng người."
                + (" Độ tin thấp — nếu chữ gốc sai, chọn đúng ngôn ngữ nguồn ở bước 1."
                   if probe_prob < 0.5 else ""))

    # ------- chạy GPU mà đang để medium: đổi sang large-v3 trước lượt chính (nghe đúng hơn rõ)
    asked_size = model_size
    big, why_not = _upgrade_model(model_size, lang, used_device, on_log)
    if big is not None:
        model, model_size = big, UPGRADE_TO

    # Chỗ cho tiến độ: lượt chính chiếm phần lớn, quét nhạc và nghe bù chia phần còn lại.
    sweep_on = regions is not None and (not vad or _total(regions) < max(3.0, 0.02 * total))
    extra_steps = int(sweep_on) + int(auto_fix)
    main_share = 1.0 if not extra_steps else (0.75 if extra_steps == 1 else 0.7)
    sweep_share = 0.0 if not sweep_on else (0.12 if auto_fix else 1.0 - main_share)

    def progress(base: float, share: float):
        def cb(x: float) -> None:
            check()
            if on_progress:
                on_progress(base + share * max(0.0, min(1.0, x)))
        return cb

    chunks = plan_chunks(regions, total) if regions else []

    def main_pass(model):
        nonlocal lang
        check()
        if regions is None:  # không có bản đồ: nghe cả file một lượt như trước
            segs, info = _decode(model, audio_path, lang, prompt, total, None, vad=vad,
                                 no_speech=MAIN_NO_SPEECH, on_progress=progress(0.0, main_share))
            return segs, info
        if chunks:
            log(f"Chia thành {len(chunks)} khúc, giải mã từng khúc độc lập…")
        per_chunk: list[list[dict]] = []
        info = None
        whole = _total(chunks) or 1.0
        done = 0.0
        for a, b in chunks:
            check()
            cb = progress(main_share * done / whole, main_share * (b - a) / whole)
            try:
                got, info_k = _decode(model, audio_path, lang, prompt, total, (a, b),
                                      no_speech=MAIN_NO_SPEECH, on_progress=cb)
                if lang is None and info_k is not None:
                    lang = getattr(info_k, "language", None)  # khúc đầu tự dò, các khúc sau dùng chung
            except JobCancelled:
                raise
            except Exception as exc:
                if _is_cuda_failure(exc):
                    raise
                log(f"Khúc {a:.0f}–{b:.0f}s lỗi ({exc}) — sẽ nghe bù lại.")
                got, info_k = [], None
            if got:  # lỗi ở bước nghe tiếp không được làm mất phần khúc đã nghe ra
                try:
                    got = _resume(model, audio_path, lang, prompt, total, (a, b), regions, got, cancel=check)
                except JobCancelled:
                    raise
                except Exception as exc:
                    if _is_cuda_failure(exc):
                        raise
                    log(f"Nghe tiếp khúc {a:.0f}–{b:.0f}s lỗi ({exc}) — giữ phần đã nghe được.")
            info = info_k or info
            per_chunk.append(got)
            done += b - a
        return _stitch(chunks, per_chunk), info

    try:
        segs, info = main_pass(model)
    except JobCancelled:
        raise
    except Exception as exc:
        if used_device == "cpu" or not _is_cuda_failure(exc):
            raise
        # GPU chào hàng được nhưng chạy không nổi -> làm lại bằng CPU
        log(f"GPU không dùng được: {exc}")
        log("Chuyển sang CPU và nhận dạng lại (chậm hơn nhưng vẫn ra kết quả)…")
        _forget_cuda_model(model_size)
        model_size = asked_size  # large-v3 tự đổi là để chạy GPU; trên CPU quay về model đã chọn
        model, used_device = load_model(model_size, "cpu", on_log=on_log)
        segs, info = main_pass(model)

    total = total or float(getattr(info, "duration", 0.0) or 0.0)
    detected = lang or getattr(info, "language", None)
    # Từ đây mọi lượt dùng đúng ngôn ngữ của lượt chính, kể cả khi lượt chính phải tự dò.
    lang = detected
    notes: list[str] = []
    segs = _drop_boilerplate(segs, notes, on_log)
    segs = _drop_junk(segs, prompt, notes, on_log)
    if model_size != UPGRADE_TO:
        _suggest_model(model_size, detected, on_log, why=why_not)
    log(f"Lượt chính: {len(segs)} đoạn.")

    # ------- quét phần nhạc / không lời mà VAD bỏ qua (lời hát, thoại đè nhạc to)
    check()
    if sweep_on and total > 0:
        # Phần ngoài các khúc đã nghe (khe ≤ 2 s giữa hai câu đã nằm trong khúc rồi).
        quiet = [g for g in _subtract([(0.0, total)], _merge(chunks)) if g[1] - g[0] >= SWEEP_MIN]
        try:
            quiet = [g for g in quiet if _loud_enough(audio_path, g)]
        except Exception:
            pass
        if quiet:
            log(f"Nghe thêm {len(quiet)} khoảng nhạc/không lời ({_total(quiet):.0f}s) "
                "để bắt lời hát, thoại đè nhạc…")
            heard_langs: list[str] = []
            got = _listen_spans(model, audio_path, lang, prompt, total,
                                [[a, b, [(a, b)]] for a, b in quiet], segs, SWEEP_NO_SPEECH,
                                progress(main_share, sweep_share), on_log, label="Quét nhạc",
                                temperatures=SWEEP_TEMPERATURES, seen_langs=heard_langs, cancel=check)
            if not lang and got and heard_langs:
                # Video chỉ có hát/nhạc: VAD không nghe thấy lời nói nên chưa dò được ngôn ngữ —
                # lấy thứ tiếng Whisper nghe ra trong phần nhạc, các lượt sau dùng chung.
                lang = detected = max(set(heard_langs), key=heard_langs.count)
            if got:
                segs = sorted(segs + got, key=lambda s: s["start"])
                notes.append(f"phần nhạc thêm {len(got)} đoạn")
                log(f"Phần nhạc/không lời: thêm {len(got)} đoạn.")
    base = main_share + sweep_share

    # ------- nghe bù mọi chỗ có tiếng người mà chưa ra chữ
    check()
    if auto_fix and total > 0:
        if regions is not None:
            targets = missed_speech(regions, segs)
        else:  # không có bản đồ: coi khoảng trống dài là chỗ nghi sót
            targets = find_gaps(segs, total)
        budget = RECOVER_BUDGET + int(RECOVER_PER_MINUTE * total / 60)
        if len(targets) > budget:
            log(f"Có {len(targets)} chỗ nghi sót lời — nghe bù {budget} chỗ dài nhất trước.")
            targets = sorted(sorted(targets, key=lambda t: t[0] - t[1])[:budget])
        if targets:
            log(f"Còn {len(targets)} chỗ có tiếng người mà chưa ra chữ (tổng {_total(targets):.0f}s, "
                + ", ".join(f"{a:.1f}–{b:.1f}s" for a, b in targets[:4])
                + ("…" if len(targets) > 4 else "") + ") — đang nghe bù có ngữ cảnh…")
            share = 1.0 - base
            got = _listen_spans(model, audio_path, lang, prompt, total,
                                _recovery_windows(targets, total, RECOVER_CONTEXT), segs, None,
                                progress(base, share * 0.75), on_log, temperatures=RECOVER_TEMPERATURES,
                                cancel=check)
            segs = sorted(segs + got, key=lambda s: s["start"])
            # Chỗ dài vẫn trống: nghe lần nữa với cửa sổ sát, không gợi ý từ khoá
            # (ngữ cảnh khác thì Whisper giải mã khác).
            again = [t for t in (missed_speech(regions, segs, RETRY_MIN) if regions is not None else [])
                     if any(t[0] < b and a < t[1] for a, b in targets)]
            got2 = []
            if again:
                got2 = _listen_spans(model, audio_path, lang, None, total,
                                     _recovery_windows(again, total, 0.2), segs, None,
                                     progress(base + share * 0.75, share * 0.25), on_log, guard=prompt,
                                     cancel=check)
                segs = sorted(segs + got2, key=lambda s: s["start"])
            added = len(got) + len(got2)
            if added:
                notes.append(f"nghe bù thêm {added} đoạn")
                log(f"Nghe bù thêm được {added} đoạn.")
            else:
                log("Whisper chưa đọc được thêm lời; không tự điền lời cho đoạn chưa rõ.")

    # ------- chỗ còn tiếng mà chưa ra chữ -> báo cho người dùng nghe lại ở bước 4
    speech_gaps: list[tuple] = []
    speech_cov = 1.0
    if regions:
        left = missed_speech(regions, segs)
        speech_cov = 1.0 - _total(missed_speech(regions, segs, 0.0)) / max(0.1, _total(regions))
        if left:
            try:
                sure = speech_map(audio_path, CONFIRM_THRESHOLD,
                                  spans=[(max(0.0, a - 0.2), b + 0.2) for a, b in left])
                left = [g for g in _intersect(left, _merge(sure)) if g[1] - g[0] >= 0.3]
            except Exception:
                pass
        speech_gaps = [(round(a, 3), round(b, 3)) for a, b in left]

    # Mỗi từ mang chỉ số đoạn Whisper của nó ("seg"): đoạn Whisper thường là một
    # câu/vế trọn, còn tiếng Trung/Nhật thì không có dấu câu lẫn dấu cách nên
    # subtitles.cues_from_words không còn mốc nào khác để ngắt dòng cho đúng.
    # Đo thật (video 271 dòng thoại): ngắt theo đoạn thì 235 dòng khớp 1 cue,
    # ngắt theo độ dài như trước chỉ 46.
    # ------- canh đầu/cuối từng chữ theo tiếng thật: phụ đề tắt khi lời dứt, hiện khi lời bắt đầu
    if regions is not None:
        try:
            segs = snap_words(segs, speech_map(audio_path, SNAP_THRESHOLD, tight=True))
        except Exception as exc:
            log(f"Không canh được mốc giờ chữ theo tiếng nói ({exc}) — giữ mốc của Whisper.")
    segs.sort(key=lambda s: s["start"])
    # ------- ngôn ngữ nguồn = thứ tiếng chiếm phần lớn lời đã nghe ra (khi người dùng để tự dò).
    # Đo thật: clip anime bilibili mở đầu bằng giọng đọc tiêu đề tiếng Trung -> dò ra "zh"
    # (0,79) dù 13/15 câu là tiếng Nhật; cả bài bị dịch "từ tiếng Trung" -> câu Nhật bỏ trống/rác.
    if not language and detected and segs:
        spoken: dict[str, float] = {}
        for s in segs:
            code = s.get("lang") or _script_lang(s["text"]) or detected
            spoken[code] = spoken.get(code, 0.0) + (s["end"] - s["start"])
        top = max(spoken, key=spoken.get)
        share = spoken[top] / max(1e-6, sum(spoken.values()))
        if top != detected and share > 0.5:
            log(f"Phần lớn lời thoại là {name_vi(top)} ({share * 100:.0f}% thời lượng) dù đoạn đầu nghe "
                f"ra {name_vi(detected)} — đặt ngôn ngữ nguồn là {name_vi(top)}.")
            for s in segs:
                code = s.get("lang") or _script_lang(s["text"]) or detected
                if code == top:
                    s.pop("lang", None)
                else:
                    s["lang"] = code
            detected, probe_prob = top, share
    other: dict[str, int] = {}
    for s in segs:
        if s.get("lang"):
            other[s["lang"]] = other.get(s["lang"], 0) + 1
    if other:
        said = ", ".join(f"{n} đoạn {name_vi(code)}" for code, n in other.items())
        notes.append(f"nghe theo tiếng khác: {said}")
        log(f"Có chỗ nói tiếng khác ({said}) — đã nghe đúng thứ tiếng đó thay vì ép theo "
            f"{name_vi(detected) if detected else 'ngôn ngữ chính'}.")
    words: list[dict] = []
    for k, s in enumerate(segs):
        if s["words"]:
            words.extend({**w, "seg": k} for w in s["words"])
        else:
            words.append({"word": s["text"], "start": s["start"], "end": s["end"], "seg": k})
    words.sort(key=lambda w: w["start"])

    cov = coverage(segs, total)
    voiced = voiced_time(segs)
    if total:
        log(f"Kết quả: {len(segs)} đoạn, {voiced:.0f}s có lời trên tổng {total:.0f}s"
            + (f"; đã ra chữ ở {speech_cov * 100:.0f}% phần có tiếng người" if regions else "")
            + (f"; còn {len(speech_gaps)} chỗ nghi có lời chưa nhận ra ({_total(speech_gaps):.0f}s)"
               if speech_gaps else "") + ".")

    if on_progress:  # sau cả hai lượt VAD cuối (phim dài mất vài giây) mới báo xong
        on_progress(1.0)
    return {
        "language": detected,
        # Ngôn ngữ đưa sẵn cho faster-whisper thì nó báo xác suất 1 — số thật là của lượt dò.
        "language_probability": probe_prob or float(getattr(info, "language_probability", 0.0) or 0.0),
        "duration": total,
        "words": words,
        "segments": [{"start": s["start"], "end": s["end"], "text": s["text"],
                      **({"lang": s["lang"]} if s.get("lang") else {})} for s in segs],
        "device": used_device,
        "model": model_size,
        "coverage": cov,
        "speech_coverage": round(speech_cov, 4),
        "speech_seconds": round(_total(regions or []), 1),
        "voiced": voiced,
        "notes": notes,
        "speech_gaps": speech_gaps,
        "gaps": [(round(a, 1), round(b, 1)) for a, b in find_gaps(segs, total)],
    }
