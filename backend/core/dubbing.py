"""Lồng tiếng (dubbing) bằng VieNeu-TTS.

Luồng: mỗi cue -> TTS ra audio -> ép vừa khung thời gian của cue -> ghép thành
một track hoàn chỉnh -> trộn với tiếng gốc -> mux vào video.

Repo TTS: https://github.com/pnnbao97/VieNeu-TTS (Apache-2.0)
"""

from __future__ import annotations

import math
import re
import subprocess
import sys
import threading
import wave
from pathlib import Path
from typing import Callable

from . import budget, casting, dubfit, duration, gender, hf_cache, media, pacing
from .subtitles import Cue

SR = 48000  # VieNeu-TTS v3 Turbo xuất 48 kHz

STYLES = [
    {"id": "tu_nhien", "label": "Tự nhiên (hội thoại)"},
    {"id": "tin_tuc", "label": "Bản tin"},
    {"id": "doc_truyen", "label": "Đọc truyện"},
]

CLONE_VOICE = "__clone__"  # giá trị đặc biệt: nhân bản giọng trong video

_lock = threading.Lock()
_infer_lock = threading.Lock()
_engine = None


class DubError(RuntimeError):
    pass


# --------------------------------------------------------------- engine


def available(deep: bool = False) -> tuple[bool, str]:
    """VieNeu-TTS dùng được chưa.

    `deep=False` (mặc định) chỉ tra xem gói có tồn tại không — `/api/system` gọi
    hàm này mỗi lần mở trang, mà `import vieneu` kéo theo onnxruntime mất mấy
    giây. `deep=True` nạp thật, dùng ở `/api/tts/voices` — chỗ đó vốn đã phải
    chờ nạp model nên thêm vài giây không ai để ý, và đổi lại thì lỗi kiểu
    "thiếu DLL onnxruntime" được báo đúng tên thay vì im lặng.
    """
    if not deep:
        import importlib.util

        try:
            if importlib.util.find_spec("vieneu") is None:
                return False, "Chưa cài VieNeu-TTS: uv sync --extra tts"
        except (ImportError, ValueError):
            return False, "Chưa cài VieNeu-TTS: uv sync --extra tts"
        return True, ""

    try:
        import vieneu  # noqa: F401

        return True, ""
    except ImportError:
        return False, "Chưa cài VieNeu-TTS: uv sync --extra tts"
    except Exception as exc:  # lỗi import khác (thiếu onnxruntime…)
        return False, f"VieNeu-TTS lỗi khi nạp: {exc}"


def clone_available() -> tuple[bool, str]:
    """Nhân bản giọng cần torch + torchaudio.

    Giọng có sẵn thì không cần: VieNeu-TTS v3 Turbo đọc bằng onnxruntime. Nhưng
    lúc nhân bản, nó gọi `prepare_reference()` để rút đặc trưng từ đoạn mẫu —
    chỗ đó mới cần torch. Đây là lý do phải tách thành nhóm `clone` riêng: kéo
    torch về chỉ vì tính năng này thì tốn thêm mấy GB.
    """
    ok, reason = available()
    if not ok:
        return False, reason
    if _clone_without_torch():
        return True, ""
    missing = []
    for mod in ("torch", "torchaudio"):
        try:
            __import__(mod)
        except ImportError:
            missing.append(mod)
    if missing:
        return False, (
            f"Nhân bản giọng cần thêm {' và '.join('`' + m + '`' for m in missing)}. "
            "Chạy: uv sync --extra clone (hoặc chọn một giọng có sẵn thay thế)."
        )
    return True, ""


def _clone_without_torch() -> bool:
    """VieNeu-TTS v3 Turbo đời mới rút đặc trưng mẫu giọng bằng onnxruntime, khỏi cần torch.

    Kiểm tra đúng các gói mà đường đó dùng (bộ mã hoá người nói ONNX, fbank, soxr) thay vì
    đòi torch + torchaudio như bản cũ — máy không có torchaudio vẫn nhân bản được, và nhân
    bản là cách duy nhất để giọng lồng ra đúng giới tính, tuổi, màu giọng của từng vai.
    """
    import importlib.util

    try:
        # Tra file chứ không import: `import vieneu` kéo onnxruntime mất mấy giây
        spec = importlib.util.find_spec("vieneu")
        if spec is None or not spec.origin:
            return False
        encoder = Path(spec.origin).parent / "_v3_turbo_engine" / "speaker" / "onnx_extractor.py"
        return encoder.is_file() and all(
            importlib.util.find_spec(mod) is not None for mod in ("kaldi_native_fbank", "soxr", "soundfile")
        )
    except (ImportError, ValueError):
        return False


def get_engine():
    global _engine
    with _lock:
        if _engine is not None:
            return _engine
        ok, reason = available()
        if not ok:
            raise DubError(reason)
        from vieneu import Vieneu  # type: ignore

        _fix_symlinked_onnx()
        try:
            _engine = Vieneu()
        except Exception as exc:
            # Cache HF vừa tải xong lần đầu -> symlink mới xuất hiện sau lượt
            # trên. Hardlink lại rồi thử thêm một lần trước khi bó tay.
            if "External data path" not in str(exc) or not _fix_symlinked_onnx():
                raise
            _engine = Vieneu()
        return _engine


# Hai repo VieNeu-TTS v3 Turbo tải về (backbone + codec). Chỉ đụng tới đúng
# hai thư mục này trong cache HuggingFace, không quét cả cache của máy.
_VIENEU_REPOS = (
    "models--pnnbao-ump--VieNeu-TTS-v3-Turbo",
    "models--OpenMOSS-Team--MOSS-Audio-Tokenizer-Nano-ONNX",
)


def _fix_symlinked_onnx() -> bool:
    """Đổi symlink trong cache HF của VieNeu thành hardlink — xem `hf_cache.dereference`.

    onnxruntime mới từ chối graph ONNX có file `.data` nằm sau symlink
    ("External data path escapes model directory"), mà cache HuggingFace trên
    Windows bật Developer Mode thì toàn symlink. Trả về True nếu có đổi gì.
    """
    try:
        from huggingface_hub import constants  # type: ignore

        root = Path(constants.HF_HUB_CACHE)
    except Exception:
        return False
    try:
        return bool(hf_cache.dereference(root, _VIENEU_REPOS))
    except Exception:
        return False


def list_voices() -> list[dict]:
    """Danh sách giọng đọc có sẵn. Trả về [] nếu chưa cài TTS."""
    ok, _ = available()
    if not ok:
        return []
    try:
        raw = get_engine().list_preset_voices()
    except Exception:
        return []

    voices: list[dict] = []
    for item in raw or []:
        if isinstance(item, (tuple, list)) and len(item) >= 2:
            label, vid = str(item[0]), str(item[1])
        else:
            label = vid = str(item)
        # gender: "M" | "F" | "" — để giao diện gán giọng nam cho vai nam, nữ cho vai nữ
        voices.append({"id": vid, "label": label, "gender": gender.voice_gender(label)})
    # age: "A" | "C" | "E" — giọng trẻ em / cao tuổi dựng từ giọng người lớn (xem `casting`)
    return casting.with_age_variants(voices)


# ------------------------------------------------------------- WAV I/O


# Ghi/đọc wav theo khối thay vì cả file một lượt. Track lồng tiếng của một tập
# 9 tiếng là mảng float32 ~5.9 GB; nếu clip/đổi kiểu/tobytes trên cả mảng thì
# giữ đồng thời 2 bản float32 + 2 bản int16 = ~17.8 GB. Chia khối 30 giây thì
# đỉnh chỉ hơn chính mảng gốc vài MB.
_IO_CHUNK = 30 * SR


def _write_wav(path: Path, samples, sr: int = SR) -> Path:
    import numpy as np

    data = np.asarray(samples, dtype=np.float32).reshape(-1)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        for start in range(0, data.size, _IO_CHUNK):
            block = np.clip(data[start:start + _IO_CHUNK], -1.0, 1.0)
            wf.writeframes((block * 32767.0).astype("<i2").tobytes())
    return path


def _read_wav(path: Path):
    import numpy as np

    with wave.open(str(path), "rb") as wf:
        total, channels, sr = wf.getnframes(), wf.getnchannels(), wf.getframerate()
        out = np.empty(total * channels, dtype=np.float32)
        at = 0
        while at < out.size:
            raw = wf.readframes(_IO_CHUNK)
            if not raw:
                break
            block = np.frombuffer(raw, dtype="<i2")
            out[at:at + block.size] = block
            at += block.size
    out = out[:at]
    out /= 32768.0
    if channels > 1:
        out = out.reshape(-1, channels).mean(axis=1)
    return out, sr


# ---------------------------------------------------- ép vừa khung giờ


def _atempo_chain(factor: float) -> str:
    """atempo chỉ nhận 0.5–2.0 mỗi tầng, nối nhiều tầng cho hệ số lớn."""
    parts: list[str] = []
    remaining = factor
    while remaining > 2.0:
        parts.append("atempo=2.0")
        remaining /= 2.0
    while remaining < 0.5:
        parts.append("atempo=0.5")
        remaining /= 0.5
    parts.append(f"atempo={remaining:.5f}")
    return ",".join(parts)


def _run_filter(samples, filt: str, tmpdir: Path, tag: str):
    """Cho `samples` qua một chuỗi lọc âm thanh của ffmpeg. Lỗi thì trả lại nguyên bản."""
    src = tmpdir / f"s{tag}.wav"
    dst = tmpdir / f"d{tag}.wav"
    _write_wav(src, samples)
    cmd = [
        media.ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
        "-i", str(src), "-filter:a", filt,
        "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", str(dst),
    ]
    proc = subprocess.run(
        cmd, capture_output=True, text=True, errors="ignore",
        creationflags=(0x08000000 if sys.platform == "win32" else 0),
    )
    if proc.returncode != 0 or not dst.exists():
        src.unlink(missing_ok=True)
        return samples  # không lọc được thì giữ nguyên
    out, _ = _read_wav(dst)
    src.unlink(missing_ok=True)
    dst.unlink(missing_ok=True)
    return out


def _time_stretch(samples, factor: float, tmpdir: Path, tag: str):
    """Tăng/giảm tốc audio mà giữ nguyên cao độ (ffmpeg atempo)."""
    if abs(factor - 1.0) < 0.00001:
        return samples
    return _run_filter(samples, _atempo_chain(factor), tmpdir, tag)


def _pitch_shift(samples, semitones: float, tmpdir: Path, tag: str, formant: bool = True):
    """Nâng/hạ cao độ `semitones` nửa cung mà giữ nguyên độ dài.

    `formant=False`: formant trượt theo cao độ — như đổi cả kích cỡ khoang miệng, dùng để
    dựng giọng trẻ em / cao tuổi từ giọng người lớn (ở đó đổi "người" mới là điều muốn có).

    Có `rubberband` thì dùng nó với formant giữ nguyên — chỉ dây thanh "căng/chùng",
    khoang miệng không đổi, nên nghe vẫn là người đó. Không có thì đổi tần số lấy mẫu
    rồi bù tốc độ: formant trượt theo, chấp nhận được vì biên chỉnh chỉ vài nửa cung.
    """
    if abs(semitones) < 0.05:
        return samples
    ratio = 2.0 ** (semitones / 12.0)
    if _has_filter("rubberband"):
        # pitchq=quality: ưu tiên chất lượng thay vì tốc độ (mặc định của ffmpeg là speed). Đo trên cùng
        # một bản lồng thì bốn thiết lập đã thử cho độ rõ chữ ngang nhau (88–89 %), nên lấy mức chất lượng.
        filt = f"rubberband=pitch={ratio:.5f}:formant={'preserved' if formant else 'shifted'}:pitchq=quality"
    else:
        filt = f"asetrate={SR * ratio:.0f},aresample={SR},{_atempo_chain(1.0 / ratio)}"
    return _run_filter(samples, filt, tmpdir, f"p{tag}")


# Một đơn vị đọc không dài quá bao nhiêu giây / bao nhiêu ký tự.
#
# Đo trên video thật (69 cue / 392s), số câu phải tăng tốc theo mức chặn:
#     không chặn (15 đơn vị)  ->  8 câu, nén tối đa 1.24x
#     chặn 20s   (31 đơn vị)  -> 18 câu, nén tối đa 1.42x
#     chặn 14s   (43 đơn vị)  -> 24 câu, nén tối đa 1.41x
#     từng cue   (69 đơn vị)  -> 43 câu, nén tối đa 1.44x
# Giọng bị nén nghe gấp và máy móc — đó là khuyết điểm dễ nghe nhất — nên chặn
# càng ít càng tốt. `translate.group_cues` đã giới hạn 6 cue mỗi nhóm nên không
# có khối nào quá to; hai hằng số này chỉ để bắt ca bất thường.
MAX_UNIT_SPAN = 30.0
MAX_UNIT_CHARS = 900
# Ngưỡng coi là im lặng khi cắt đầu/cuối clip TTS (tỉ lệ so với đỉnh của clip)
_SILENCE_GATE = 0.015


def _trim_silence(audio, keep: float = 0.02):
    """Cắt lặng đầu/cuối clip TTS. Trả về (audio đã cắt, số giây đã cắt).

    Giữ lại `keep` giây ở hai đầu cho khỏi cụt phụ âm bật (p, t, k).
    """
    import numpy as np

    a = np.abs(audio)
    peak = float(a.max()) if a.size else 0.0
    if peak <= 1e-6:
        return audio, 0.0
    hits = np.flatnonzero(a > peak * _SILENCE_GATE)
    if not hits.size:
        return audio, 0.0
    pad = int(keep * SR)
    lo = max(0, int(hits[0]) - pad)
    hi = min(a.size, int(hits[-1]) + pad + 1)
    if hi - lo >= a.size:
        return audio, 0.0
    return audio[lo:hi], (a.size - (hi - lo)) / SR


_CUE_TAG = re.compile(r"\[[^\]]{1,20}\]")


# Chữ mà giọng đọc tiếng Việt phát âm được. Không có ký tự nào thuộc nhóm này
# thì đưa vào TTS là vô nghĩa.
_READABLE = re.compile(r"[0-9A-Za-zÀ-ỹ]")

# Chữ của tiếng nguồn mà giọng tiếng Việt không đọc được: Hán, Kana, Hangul.
_SOURCE_SCRIPT = re.compile(
    r"[぀-ヿ㐀-䶿一-鿿豈-﫿가-힯]+"
)


def untranslated_lines(cues: list[Cue]) -> list[int]:
    """Số thứ tự (từ 1) những dòng mà bản dịch còn sót chữ tiếng nguồn.

    Engine dịch gặp đoạn khó (tiếng động, chữ nhoè) hay trả lại nguyên văn. Phần
    đó không đọc thành tiếng Việt được nên sẽ biến mất khỏi bản lồng tiếng —
    đúng kiểu "chỗ dịch chỗ mất". Phải gọi tên ra chứ không được im lặng bỏ.
    """
    return [
        i + 1 for i, c in enumerate(cues)
        if _SOURCE_SCRIPT.search(c.text2 or "")
    ]


def _clean_for_tts(text: str, add_stop: bool = True) -> str:
    """Bỏ xuống dòng, ký tự lạ; giữ lại cue cảm xúc dạng [cười].

    Trả về chuỗi rỗng nếu chẳng còn gì đọc được. Bỏ bước này thì những cue chỉ
    có dấu câu hay chữ Hán vẫn được đưa vào TTS, và model **sinh chạy loạn**:
    đo thật, "..." ra 2,16 giây, "第一集" (3 ký tự) ra 2,08 giây, có lần chạm
    đúng trần 24 giây — rồi đổ vào track, đè lên mấy câu thoại thật phía sau,
    mà vẫn bị đếm là đọc thành công.

    `add_stop=False` khi text chỉ là **một mảnh giữa câu** sắp được nối với mảnh
    khác. Đây là chỗ từng sai: mảnh nào cũng bị chấm câu trước khi nối, nên
    "Hôm nay" + "trời đẹp." ra "Hôm nay. trời đẹp." — TTS đọc thành hai câu, tụt
    giọng và nghỉ ngay giữa câu, đúng cái mà `speech_units` sinh ra để tránh.
    """
    text = text.replace("\n", " ").replace("♪", " ")
    text = re.sub(r"<[^>]+>", " ", text)
    # Chữ Hán / Kana / Hangul còn sót trong bản dịch: engine dịch trả nguyên văn
    # cho đoạn nó chịu thua, nên một dòng có thể nửa Việt nửa Trung. Giọng tiếng
    # Việt không đọc được phần đó — để nguyên thì TTS đọc sai hoặc chạy loạn, mà
    # log vẫn báo thành công. Bỏ đi ở đây; ai bị mất chữ thì `untranslated_lines`
    # kể tên ra cho người dùng dịch lại.
    text = _SOURCE_SCRIPT.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not _READABLE.search(text):
        return ""
    if add_stop and text and text[-1] not in ".!?…,;:":
        text += "."
    return text


# Đọc lại tối đa bao nhiêu lần khi TTS sinh đoạn dài bất thường
RUNAWAY_RETRIES = 2
# Câu đọc dư quá khung không quá ngần này mẫu (20 ms) coi như vừa khít: sai số làm tròn của ffmpeg atempo
ROUNDING_SLACK = SR // 50
# Câu dài hơn ngần này ký tự mà đọc lại vẫn loạn thì chẻ đôi theo dấu phẩy rồi đọc từng nửa
SPLIT_MIN_CHARS = 60


def _split_middle(text: str) -> tuple[str, str] | None:
    """Chẻ câu làm hai ở dấu phẩy / chấm phẩy gần giữa nhất; không có thì ở khoảng trắng gần giữa."""
    if len(text) < SPLIT_MIN_CHARS:
        return None
    mid = len(text) // 2
    for marks in ((",", ";", ":"), (" ",)):
        best = None
        for i, ch in enumerate(text):
            if ch in marks and 12 <= i <= len(text) - 12 and (best is None or abs(i - mid) < abs(best - mid)):
                best = i
        if best is not None:
            a, b = text[:best + (0 if text[best] == " " else 1)].strip(), text[best + 1:].strip()
            if a and b:
                return a, b
    return None


def _has_spoken_audio(audio, text, speed=1.0):
    """Reject DC, isolated clicks and implausibly short fragments, not just all-zero buffers."""
    import numpy as np

    frame = SR // 100
    count = audio.size // frame
    if not count or not np.isfinite(audio).all():
        return False
    level = audio[:count * frame].reshape(count, frame).std(axis=1)
    active = np.count_nonzero(level > max(0.001, float(level.max()) * 0.03))
    # Deliberately below fluent speech duration; this is not a pronunciation score.
    return active * 0.01 * speed >= max(0.065, 0.045 * duration.syllables(text))


def _infer_sane(engine, text: str, kwargs: dict, label: str, on_log=None, depth: int = 0):
    """Đọc `text`; TTS sinh đoạn dài bất thường thì đọc lại, rồi chẻ đôi câu dài. Trả về None nếu bó tay.

    TTS đôi khi không gặp điểm kết thúc và sinh tới trần 24 giây. Trước đây bỏ luôn câu đó
    (8/186 câu ở video 16 phút). Cắt lặng đầu/cuối TRƯỚC khi xét, vì câu ngắn 15 ký tự ra 3,1 s
    chủ yếu là lặng chứ không phải tiếng bịa.
    """
    import numpy as np

    for attempt in range(RUNAWAY_RETRIES + 1):
        try:
            with _infer_lock:
                samples = engine.infer(text, **kwargs)
            audio = np.asarray(samples, dtype=np.float32).reshape(-1)
        except Exception:
            if attempt == RUNAWAY_RETRIES:
                raise
            continue
        if audio.size and np.isfinite(audio).all():
            audio, _ = _trim_silence(audio)
            if not _runaway(audio.size / SR, text) and _has_spoken_audio(audio, text):
                return audio
        if on_log and attempt < RUNAWAY_RETRIES:
            on_log(f"{label}: tiếng đọc trống hoặc bất thường — đọc lại (lần {attempt + 1}).")
    halves = _split_middle(text) if depth < 2 else None
    if halves is None:
        return None
    if on_log:
        on_log(f"{label}: vẫn loạn — chẻ câu làm hai ({len(halves[0])} + {len(halves[1])} ký tự) rồi đọc từng nửa.")
    parts = []
    for half in halves:
        a = _infer_sane(engine, half, kwargs, label, on_log, depth + 1)
        if a is None:
            return None
        parts.append(a)
    gap = np.zeros(int(0.15 * SR), dtype=np.float32)
    return np.concatenate([parts[0], gap, parts[1]])


def _runaway(audio_seconds: float, text: str) -> bool:
    """Clip có dài bất thường so với số chữ không.

    TTS đôi khi không gặp điểm kết thúc và sinh tới trần (24 giây). Giọng thật
    đọc ~22 ký tự/giây; lấy 11 ký tự/giây + 1,5 giây làm mức khoan dung, câu
    tiếng Việt ngắn thật ("Dạ.", "Cứu tôi!") đo được 0,64–1,28 giây nên không
    bị bắt oan.
    """
    return audio_seconds > len(text) / 11.0 + 1.5


# ------------------------------------------------------------ pipeline


# Nhãn âm thanh / lời nhạc — không phải thoại, đừng lấy làm mẫu giọng
_NOT_SPEECH = re.compile(r"^[\s♪♫\[\](){}（）【】《》\-—…]*$|^[\[(（【].{0,30}[\])）】]$")


def _score_reference(video: Path, cue: Cue, tmp: Path, min_len: float) -> tuple[float, float]:
    """Cắt thử một cue rồi cho điểm: (tỉ lệ khung có tiếng, mức dBFS)."""
    length = min(8.0, max(min_len, cue.end - cue.start))
    try:
        media.run_ffmpeg_progress(
            [
                "-ss", f"{cue.start:.2f}", "-t", f"{length:.2f}",
                "-i", str(Path(video).resolve()),
                "-vn", "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le",
                str(tmp.resolve()),
            ],
            0.0,
        )
    except Exception:
        return 0.0, -99.0
    if not tmp.exists():
        return 0.0, -99.0

    import numpy as np

    samples, sr = _read_wav(tmp)
    data = np.abs(np.asarray(samples, dtype=np.float32).reshape(-1))
    if not data.size:
        return 0.0, -99.0
    peak = float(data.max())
    if peak <= 1e-5:
        return 0.0, -99.0
    step = max(1, int(sr * 0.02))
    n = data.size // step
    frames = data[: n * step].reshape(n, step).max(axis=1)
    voiced = float((frames > peak * 0.05).mean())
    level, _ = wav_levels(tmp)
    return voiced, level


def _clean_neighbours(cues: list[Cue], index: dict[int, int], cue: Cue, gap: float = 0.3) -> bool:
    """Cue này có cách xa lượt thoại của người khác không.

    Cắt mẫu ngay sát chỗ người khác vừa nói xong thì dễ dính đuôi giọng của họ,
    và mẫu lai hai giọng làm bản nhân bản nghe không ra ai. Chỉ nhận cue nào mà
    hàng xóm hai bên hoặc cùng người nói, hoặc cách ít nhất `gap` giây.
    """
    i = index.get(id(cue))
    if i is None:
        return True
    for j in (i - 1, i + 1):
        if not (0 <= j < len(cues)):
            continue
        other = cues[j]
        if (other.speaker or "") == (cue.speaker or ""):
            continue
        distance = cue.start - other.end if j < i else other.start - cue.end
        if distance < gap:
            return False
    return True


def extract_reference(
    video: Path,
    cues: list[Cue],
    out_path: Path,
    min_len: float = 4.0,
    speaker: str = "",
) -> Path:
    """Cắt 4–8 giây **có tiếng nói** từ video để nhân bản giọng.

    Chấm điểm ~15 cue đầu rồi chọn cái tốt nhất, thay vì lấy cái đầu tiên đủ dài.
    Lấy bừa cue đầu là hỏng thật: phụ đề tải về thường mở đầu bằng tên phim hoặc
    lời nhạc mở màn, và khi tắt VAD thì Whisper cũng biến nhạc thành cue. Mẫu rơi
    vào chỗ không có thoại thì model sinh chạy loạn — đo trên video thật, cùng một
    câu: mẫu thoại sạch ra 3,4 giây, mẫu đoạn không thoại ra **24,0 giây** (đúng
    trần sinh), và khi đó MỌI câu đều tràn, đè chồng suốt cả tập.

    Truyền `speaker` thì chỉ xét cue của đúng nhân vật đó, và ưu tiên những cue
    không nằm sát lượt thoại của người khác — đây là chỗ quyết định để mỗi nhân
    vật ra một giọng riêng thay vì mấy giọng lai vào nhau.
    """
    tmp = out_path.parent / (out_path.stem + ".try.wav")
    pool = [c for c in cues if c.speaker == speaker] if speaker else list(cues)
    index = {id(c): i for i, c in enumerate(cues)}

    def usable(c: Cue) -> bool:
        return c.end - c.start >= min_len and not _NOT_SPEECH.match((c.text or "").strip())

    # Vòng 1: cue đủ dài, có thoại, và không sát lượt của người khác
    candidates = [c for c in pool if usable(c) and _clean_neighbours(cues, index, c)][:15]
    # Vòng 2: nới điều kiện hàng xóm — thà mẫu hơi dính còn hơn không có mẫu
    if not candidates:
        candidates = [c for c in pool if usable(c)][:15]
    if not candidates and pool:
        candidates = [max(pool, key=lambda c: c.end - c.start)]
    if not candidates and cues:
        candidates = [max(cues, key=lambda c: c.end - c.start)]

    best, best_score = None, (-1.0, -99.0)
    for cue in candidates:
        voiced, level = _score_reference(video, cue, tmp, min_len)
        # đủ tiếng nói là điều kiện chính, mức to là tiêu chí phụ
        score = (voiced, level)
        if score > best_score:
            best, best_score = cue, score
        if voiced >= 0.85:
            break
    tmp.unlink(missing_ok=True)

    if best is None:
        raise DubError("Không có đoạn nào đủ dài để cắt mẫu nhân bản giọng.")

    length = min(8.0, max(min_len, best.end - best.start))
    if speaker:
        # Mẫu của MỘT vai chỉ được nằm trong câu của chính vai đó. Trước đây câu dài nhất của vai mà
        # ngắn hơn `min_len` thì vẫn cắt đủ `min_len` giây, tức đọc lấn sang lời người nói kế tiếp:
        # vai phụ chỉ có mấy câu "Vâng." bị nhân bản thành giọng lai của người khác (đo trên clip cổ
        # trang: độ giống giọng gốc chỉ 0,24, giọng nữ ra giọng nam). Quá ít tiếng thì báo lỗi để bên
        # gọi cấp một giọng dựng sẵn đúng giới tính, còn hơn một giọng nhân bản sai người.
        length = min(8.0, best.end - best.start)
        if length < REF_MIN_SOLO:
            raise DubError(f"Vai {speaker} chỉ có những câu rất ngắn (dài nhất {length:.1f}s) — không đủ để nhân bản giọng.")
    media.run_ffmpeg_progress(
        [
            "-ss", f"{best.start:.2f}", "-t", f"{length:.2f}",
            "-i", str(Path(video).resolve()),
            "-vn", "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le",
            str(out_path.resolve()),
        ],
        0.0,
    )
    if not out_path.exists():
        raise DubError("Không cắt được đoạn mẫu để nhân bản giọng.")
    # Guard cũ là `size < 2048`: wav im lặng 5 giây nặng 240 KB nên qua được hết.
    level, _ = wav_levels(out_path)
    if level <= -40.0 or best_score[0] < 0.30:
        raise DubError(
            f"Đoạn mẫu cắt được gần như không có tiếng nói "
            f"(mức {level:.0f} dBFS, {best_score[0]*100:.0f}% khung có tiếng). "
            "Chọn một giọng có sẵn, hoặc sửa mốc giờ phụ đề cho trúng đoạn có thoại."
        )
    return out_path


# Mẫu nhân bản ghép từ nhiều câu của CÙNG một nhân vật
REF_TARGET = 8.0      # gom tới ngần này giây tiếng nói thì dừng
REF_MAX = 10.0        # mẫu dài hơn không giống hơn mà TTS chậm đi — cắt bớt khúc cuối
REF_OUTLIER_DROP = 0.2  # khúc kém "giọng chung" của vai hơn trung vị ngần này thì coi là lạc giọng
REF_MIN_TOTAL = 3.0   # ít hơn thế thì mẫu ghép không đáng tin, quay về cách cắt một đoạn
REF_MIN_PIECE = 0.8   # câu ngắn hơn chỉ là thán từ, không mang đủ màu giọng
REF_MIN_SOLO = 1.5    # mẫu cắt từ MỘT câu của vai phải dài ít nhất ngần này giây
REF_MAX_TRIES = 30
# Khúc thấp hơn tầm giọng của vai quá ngần này nửa cung thì không đưa vào mẫu (xem `_upper_pitch`)
REF_PITCH_FLOOR = -0.25
# ...và cao hơn quá ngần này nửa cung cũng không: đó là câu quát, hét. Từ khi gán vai theo véc-tơ giọng
# không chặn giới, câu nam chính quát lên 205–220 Hz (tầm thường ~148 Hz, +6 nửa cung) nằm đúng vai
# nam chính — đưa vào mẫu thì giọng nhân bản the thé.
REF_PITCH_CEIL = 4.0
# Hai mức trên là cho VieNeu-TTS đời 3.2, vốn đọc THẤP hơn mẫu 2–3 nửa cung. Từ đời dưới đây
# engine đọc đúng cao độ của mẫu — đo trên 3.6.4 với clip talk show: mẫu 281 Hz → đọc 281 Hz,
# mẫu 213 Hz → 219 Hz — nên lấy mẫu ở nửa trên làm giọng nhân bản CAO hơn diễn viên (vai nữ
# 239 Hz → 281 Hz, gần 3 nửa cung). Khi đó lấy các câu quanh tầm giọng của vai.
REF_PITCH_EXACT_FROM = (3, 6)
REF_PITCH_AROUND = (-2.0, 2.0)


def _ref_pitch_window() -> tuple[float, float]:
    """Khúc ghép mẫu được lệch tầm giọng của vai bao nhiêu nửa cung: (thấp nhất, cao nhất)."""
    try:
        from importlib.metadata import version

        release = tuple(int(part) for part in version("vieneu").split(".")[:2])
    except Exception:
        release = (0, 0)
    return REF_PITCH_AROUND if release >= REF_PITCH_EXACT_FROM else (REF_PITCH_FLOOR, REF_PITCH_CEIL)
REF_JOIN_GAP = 0.12
REF_SR = 24000


def _cut_piece(video: Path, start: float, length: float, tmp: Path):
    """Cắt một khúc tiếng mono 24 kHz, trả về mảng float hoặc None."""
    import numpy as np

    try:
        media.run_ffmpeg_progress(
            [
                "-ss", f"{max(0.0, start):.2f}", "-t", f"{length:.2f}",
                "-i", str(Path(video).resolve()),
                "-vn", "-ac", "1", "-ar", str(REF_SR), "-c:a", "pcm_s16le",
                str(tmp.resolve()),
            ],
            0.0,
        )
        if not tmp.exists():
            return None
        samples, _sr = _read_wav(tmp)
    except Exception:
        return None
    data = np.asarray(samples, dtype=np.float32).reshape(-1)
    return data if data.size else None


def _piece_quality(data, sr: int = REF_SR) -> tuple[float, float]:
    """(tỉ lệ khung 20 ms có tiếng, mức RMS dBFS của phần có tiếng) của một khúc đã cắt."""
    import numpy as np

    mag = np.abs(np.asarray(data, dtype=np.float32).reshape(-1))
    if not mag.size:
        return 0.0, -99.0
    peak = float(mag.max())
    if peak <= 1e-5:
        return 0.0, -99.0
    step = max(1, int(sr * 0.02))
    n = mag.size // step
    if n == 0:
        return 0.0, -99.0
    blocks = mag[: n * step].reshape(n, step)
    loud = blocks.max(axis=1) > peak * 0.05
    voiced = float(loud.mean())
    rms = float(np.sqrt(np.mean(np.square(blocks[loud])))) if loud.any() else 0.0
    return voiced, _db(rms)


def compose_reference(video: Path, cues: list[Cue], out_path: Path, speaker: str) -> tuple[float, int] | None:
    """Ghép mẫu nhân bản từ nhiều câu của đúng nhân vật `speaker`. Trả về (số giây, số câu) hoặc None.

    Cách cũ cắt MỘT đoạn dài ít nhất 4 giây tính từ đầu một cue. Thoại phim thì ngắn
    (bộ gold: trung vị 1,5 giây/câu), nên đoạn 4 giây ấy ăn sang câu đáp của người khác —
    mẫu lai hai giọng, bản nhân bản nghe không ra ai. Ở đây mỗi khúc cắt đúng trong mốc
    giờ của một câu do chính nhân vật đó nói, ưu tiên câu không sát lượt người khác và
    câu dài, bỏ khúc lí nhí, rồi nối lại theo thứ tự thời gian cho tới khi đủ ~8 giây.
    Trong số đó chỉ giữ các câu có cao độ từ tầm giọng của vai trở lên (`_upper_pitch`).
    """
    import numpy as np

    pool = [
        c for c in cues
        if c.speaker == speaker and c.end - c.start >= REF_MIN_PIECE
        and not _NOT_SPEECH.match((c.text or "").strip())
    ]
    if not pool:
        return None
    index = {id(c): i for i, c in enumerate(cues)}
    pool.sort(key=lambda c: (not _clean_neighbours(cues, index, c), -(c.end - c.start)))

    tmp = out_path.parent / (out_path.stem + ".piece.wav")
    good: list[tuple[float, object]] = []
    try:
        for cue in pool[:REF_MAX_TRIES]:
            length = min(8.0, cue.end - cue.start)
            data = _cut_piece(video, cue.start, length, tmp)
            if data is None:
                continue
            voiced, level = _piece_quality(data)
            if voiced < 0.5 or level <= -40.0:
                continue
            data, _ = _trim_silence_sr(data, REF_SR)
            if data.size < REF_SR * 0.4:
                continue
            good.append((cue.start, data))
    finally:
        tmp.unlink(missing_ok=True)

    picked: list[tuple[float, object]] = []
    total = 0.0
    for start, data in _typical_first(_upper_pitch(good)):
        room = REF_MAX - total
        if room < REF_MIN_PIECE:
            break
        if data.size / REF_SR > room:
            data = data[: int(room * REF_SR)]
        picked.append((start, data))
        total += data.size / REF_SR
        if total >= REF_TARGET:
            break

    if total < REF_MIN_TOTAL:
        return None

    picked.sort(key=lambda item: item[0])
    fade = int(REF_SR * 0.01)
    ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
    gap = np.zeros(int(REF_SR * REF_JOIN_GAP), dtype=np.float32)
    parts = []
    for _start, data in picked:
        data = np.array(data, dtype=np.float32)
        if data.size > 2 * fade:  # mép mềm để chỗ nối không lách tách
            data[:fade] *= ramp
            data[-fade:] *= ramp[::-1]
        parts += [data, gap]
    _write_wav(out_path, np.concatenate(parts[:-1]), REF_SR)
    return round(total, 2), len(picked)


def _upper_pitch(pieces: list, window: tuple[float, float] | None = None) -> list:
    """Giữ các khúc có cao độ hợp để làm mẫu, cho giọng nhân bản ra đúng tầm giọng của vai.

    `window` (nửa cung quanh tầm giọng của vai) mặc định theo đời engine — xem `_ref_pitch_window`.
    Phần dưới đây là lý do của mức dành cho engine đời 3.2:

    Đo trên phim thật: VieNeu-TTS đọc THẤP hơn mẫu của nó 2–3 nửa cung, và một người nói
    trong phim trải rộng 4–7 nửa cung giữa các câu. Mẫu ghép lấy cả câu trầm thì bản đọc
    trầm hơn người thật trung bình 4,5 nửa cung (vai nữ có khi 7 — nghe ra người khác);
    chỉ lấy các câu ở nửa trên thì còn 1,7, và cosine véc-tơ giọng với giọng gốc không
    giảm (0,68 → 0,71; `data/_bench/ref_pitch.py`). Tầm giọng = trung vị F0 của chính các
    khúc ứng viên. Lọc xong mà không còn đủ giây để ghép thì trả lại nguyên danh sách.
    """
    if len(pieces) < 3:
        return pieces
    try:
        import math

        import numpy as np

        pitch = [_median_f0(_to_pitch_sr(data, REF_SR), PITCH_SR) for _start, data in pieces]
    except Exception:
        return pieces
    known = [f for f in pitch if f > 0]
    if len(known) < 3:
        return pieces
    base = float(np.median(known))
    low, high = window or _ref_pitch_window()
    kept = [
        item for item, f in zip(pieces, pitch)
        if f > 0 and low <= 12.0 * math.log2(f / base) <= high
    ]
    if sum(data.size for _start, data in kept) < REF_MIN_TOTAL * REF_SR:
        return pieces
    return kept


def _to_pitch_sr(data, sr: int):
    """Hạ tần số lấy mẫu về `PITCH_SR` để đo cao độ cho nhanh."""
    import numpy as np

    x = np.asarray(data, dtype=np.float32).reshape(-1)
    if sr <= PITCH_SR:
        return x
    step = sr // PITCH_SR
    if sr % PITCH_SR == 0:
        try:
            from scipy.signal import resample_poly

            return resample_poly(x, 1, step).astype(np.float32)
        except Exception:
            return x[::step]
    idx = np.linspace(0, x.size - 1, int(x.size * PITCH_SR / sr))
    return np.interp(idx, np.arange(x.size), x).astype(np.float32)


def _typical_first(pieces: list) -> list:
    """Xếp các khúc theo độ giống "giọng chung" của cả nhóm và bỏ khúc lạc giọng.

    Nhãn người nói do máy gán, thỉnh thoảng một câu của người khác lọt vào vai này;
    câu dài cũng có thể chứa tiếng người đối diện chen ngang. Tính véc-tơ giọng từng
    khúc, lấy trung bình làm "giọng chung", khúc nào xa hẳn thì loại — mẫu ghép khi
    đó gồm những câu tiêu biểu nhất cho giọng của vai. Không có mô hình véc-tơ giọng
    (chưa cài pyannote) hoặc quá ít khúc thì giữ nguyên thứ tự.
    """
    if len(pieces) < 3:
        return pieces
    try:
        import numpy as np

        from . import voiceprint

        if not voiceprint.available()[0]:
            return pieces
        vecs = [voiceprint.embed_array(data, REF_SR) for _start, data in pieces]
    except Exception:
        return pieces
    known = [v for v in vecs if v is not None]
    if len(known) < 3:
        return pieces
    centre = np.mean(known, axis=0)
    centre = centre / (np.linalg.norm(centre) + 1e-9)
    sims = [float(v @ centre) if v is not None else None for v in vecs]
    floor = float(np.median([s for s in sims if s is not None])) - REF_OUTLIER_DROP
    ranked = sorted(
        (i for i, s in enumerate(sims) if s is not None and s >= floor),
        key=lambda i: -sims[i],
    )
    # khúc quá ngắn để tính véc-tơ thì xếp cuối, chỉ dùng khi chưa đủ giây
    ranked += [i for i, s in enumerate(sims) if s is None]
    return [pieces[i] for i in ranked]


def _trim_silence_sr(audio, sr: int, keep: float = 0.03):
    """Như `_trim_silence` nhưng cho tần số lấy mẫu bất kỳ (mẫu giọng là 24 kHz)."""
    import numpy as np

    data = np.asarray(audio, dtype=np.float32).reshape(-1)
    if not data.size:
        return data, 0.0
    mag = np.abs(data)
    peak = float(mag.max())
    if peak <= 1e-5:
        return data, 0.0
    loud = np.nonzero(mag > peak * 0.03)[0]
    pad = int(sr * keep)
    a, b = max(0, int(loud[0]) - pad), min(data.size, int(loud[-1]) + pad + 1)
    return data[a:b], (data.size - (b - a)) / sr


def speaker_ids(cues: list[Cue]) -> list[str]:
    """Nhãn nhân vật có trong `cues`, sắp theo tổng thời gian nói giảm dần."""
    talk: dict[str, float] = {}
    for c in cues:
        sid = (c.speaker or "").strip()
        if sid:
            talk[sid] = talk.get(sid, 0.0) + max(0.0, c.end - c.start)
    return sorted(talk, key=lambda s: (-talk[s], s))


def extract_references(
    video: Path,
    cues: list[Cue],
    workdir: Path,
    min_len: float = 4.0,
    only: set[str] | None = None,
    on_log: Callable[[str], None] | None = None,
    on_progress: Callable[[float], None] | None = None,
) -> tuple[dict[str, str], list[str]]:
    """Cắt mẫu giọng riêng cho **từng nhân vật** trong video.

    Trả về ``(map nhãn -> đường dẫn wav, danh sách nhãn không cắt được)``.

    Cố ý KHÔNG để một nhân vật hỏng làm sập cả job: cắt trượt nhân vật nào thì
    ghi tên nhân vật đó vào danh sách thứ hai để bên gọi cấp một giọng dựng sẵn
    thay thế. Cảnh phụ chỉ có hai câu thoại lí nhí là ca rất thường gặp, và bỏ
    cả bản lồng tiếng chỉ vì nó thì vô lý.
    """
    ids = [s for s in speaker_ids(cues) if only is None or s in only]
    refs: dict[str, str] = {}
    failed: list[str] = []

    for n, sid in enumerate(ids, 1):
        out_path = workdir / f"voice_ref_{sid}.wav"
        try:
            made = compose_reference(video, cues, out_path, sid)
            if made is not None:
                refs[sid] = str(out_path)
                if on_log:
                    on_log(f"  {sid}: mẫu giọng ghép từ {made[1]} câu của chính vai này ({made[0]:.1f}s).")
                if on_progress:
                    on_progress(n / max(1, len(ids)))
                continue
            extract_reference(video, cues, out_path, min_len=min_len, speaker=sid)
            refs[sid] = str(out_path)
            if on_log:
                on_log(f"  {sid}: đã cắt mẫu giọng ({out_path.name}).")
        except Exception as exc:
            failed.append(sid)
            out_path.unlink(missing_ok=True)
            if on_log:
                on_log(f"  {sid}: không cắt được mẫu ({exc}) — sẽ dùng giọng dựng sẵn.")
        if on_progress:
            on_progress(n / max(1, len(ids)))

    return refs, failed


def _spoken_text(cue: Cue, use_translation: bool, add_stop: bool = True) -> str:
    """Chữ sẽ đưa vào TTS cho một cue, hoặc rỗng nếu không có gì đọc được.

    Cố ý KHÔNG rơi về `cue.text` khi thiếu bản dịch. Trước đây có fallback đó,
    nên chỉ cần một dòng dịch lỗi là dòng ấy bị đọc bằng nguyên văn tiếng Trung
    qua giọng tiếng Việt; và nếu cả tập không có bản dịch nào thì đọc nguyên văn
    tiếng Trung từ đầu tới cuối — ra một tập tiếng bịa mà log vẫn báo thành công.
    Thà bỏ trống rồi chỉ rõ dòng nào để người dùng dịch lại.
    """
    if use_translation:
        return _clean_for_tts(cue.text2 or "", add_stop=add_stop)
    return _clean_for_tts(cue.text or "", add_stop=add_stop)


# ------------------------------------------------ kịch bản lồng tiếng (đặt dấu câu)
# Dịch từng dòng (Google, NLLB) trả mỗi dòng một mảnh không dấu câu, viết hoa chữ đầu.
# Nối thẳng các mảnh đó thành câu đọc thì ra "Đồ ăn và quần áo sang trọng Thật là một
# giai điệu lớn Đó là trường hợp Gia đình…": giọng đọc không có chỗ nghỉ, chữ hoa giữa
# câu. Ở chỗ nối, đặt dấu chấm / phẩy / hỏi dựa vào câu gốc của từng dòng.
_END_MARKS = ".!?…"
_ANY_MARK = ".!?…,;:"
# Câu gốc tiếng Trung là câu hỏi: tiểu từ cuối câu hoặc đại từ nghi vấn
_ZH_QUESTION = re.compile(r"(吗|嗎|呢|么|麼)\s*$|什么|什麼|谁|誰|哪|为何|為何|为什么|為什麼|怎么|怎麼|怎样|如何|多少|是不是|何必|何时|何處|何处|几时|幾時")
# Vế phụ tiếng Trung (nếu / đã… thì / tuy / vì…) → nối vế sau bằng dấu phẩy
_ZH_SUB_START = re.compile(r"^(若|如果|要是|既然|虽然|雖然|因为|因為|既|倘若|只要|即使|就算|哪怕|当|當|一旦|除非|不管|无论|無論)")
_ZH_LINK_START = re.compile(r"^(便|就|所以|但|但是|可是|而且|而|那么|那麼|还|還|也|又|才|却|卻|则|則|否则|否則)")
# Vế phụ tiếng Việt mở đầu bằng liên từ → dấu phẩy
_VI_SUB_START = re.compile(r"^(nếu|khi|vì|bởi vì|bởi|do|tuy|tuy rằng|dù|mặc dù|hễ|giá mà|giá như|một khi|trước khi|sau khi|để|lỡ|nhỡ|miễn là)\b", re.I)
_HAN_CHAR = re.compile(r"[一-鿿]")
# Dòng chữ Hán từ ngần này chữ trở lên thường là dòng bị cắt vì đủ độ dài (subtitles.cues_from_words cắt
# ở max_chars // 3 = 28 với cấu hình mặc định), không phải ranh giới câu
CJK_CUT_CHARS = 22


def _is_question(src: str) -> bool:
    src = (src or "").strip()
    return src.endswith(("?", "？")) or bool(_ZH_QUESTION.search(src))


def _cap_first(text: str) -> str:
    for i, ch in enumerate(text):
        if ch.isalpha():
            return text[:i] + ch.upper() + text[i + 1:]
    return text


def _lower_first(text: str) -> str:
    """Hạ chữ hoa đầu mảnh khi nó chỉ là chữ thường bị dịch máy viết hoa ("Tôi thấy" → "tôi thấy").

    Giữ nguyên nếu từ thứ hai cũng viết hoa: đó là tên riêng ("Chu Đại Thăng", "Lang Quân")."""
    words = text.split()
    if not words or not words[0][:1].isupper():
        return text
    if len(words) > 1 and words[1][:1].isupper():
        return text
    if len(words[0]) > 1 and words[0].isupper():
        return text  # viết tắt: "AI", "TV"
    return text[0].lower() + text[1:] if text[0].isalpha() else text


def _join_mark(src_a: str, src_b: str, vi_a: str) -> str:
    """Dấu đặt giữa hai mảnh dịch không dấu: '?', ',' hay '.'."""
    src_a, src_b = (src_a or "").strip(), (src_b or "").strip()
    if _is_question(src_a):
        return "?"
    if _ZH_SUB_START.search(src_a) or _ZH_LINK_START.search(src_b) or _VI_SUB_START.search(vi_a.strip()):
        return ","
    han = len(_HAN_CHAR.findall(src_a))
    if 0 < han <= 3:
        return ","  # lời gọi / thán từ ngắn: "Lão gia, đây là ai?"
    return "."


def _boundary_mark(cues: list[Cue], a: int, b: int, before: str, after: str) -> str:
    """Dấu đặt giữa mảnh dịch của dòng `a` và mảnh của dòng `b`: '.', '?', ',' hoặc "" (nối liền)."""
    before, after = before.strip(), after.strip()
    src_a = (cues[a].text or "").strip()
    if before[-1:] in _ANY_MARK:
        return ""
    if after[:1].isupper() or _is_question(src_a) or src_a.endswith(("。", "！", "!", "？", "…")):
        # mảnh sau viết hoa = dòng được dịch riêng (Google/NLLB viết hoa đầu mỗi dòng)
        return _join_mark(src_a, cues[b].text, before)
    if 0 < len(_HAN_CHAR.findall(src_a)) < CJK_CUT_CHARS:
        # Dòng gốc chữ Hán NGẮN: Whisper ngắt ở ranh giới đoạn, tức hết một vế; Google vẫn có khi trả
        # mảnh sau viết thường ("他不懂事" + "别理他" → "…không biết gì, phớt lờ anh ấy"). Lời gọi ngắn
        # ("老爷" + "这是谁") cũng rơi vào đây → dấu phẩy; câu hỏi thì dấu hỏi.
        mark = _join_mark(src_a, cues[b].text, before)
        return "," if mark == "." else mark
    # Dòng gốc dài tới mức bị cắt vì đủ ký tự: câu dịch bị chia giữa chừng ra nhiều dòng — nối liền
    return ""


def script_join(cues: list[Cue], idx: list[int], parts: list[str]) -> str:
    """Nối các mảnh dịch của một câu đọc thành câu có dấu câu đúng chỗ."""
    if not parts:
        return ""
    out = parts[0].strip()
    for k in range(1, len(parts)):
        nxt = parts[k].strip()
        if not nxt:
            continue
        mark = "" if out[-1:] in _ANY_MARK else _boundary_mark(cues, idx[k - 1], idx[k], parts[k - 1], nxt)
        end = mark or out[-1:]
        if end in _END_MARKS:
            nxt = _cap_first(nxt)
        elif end in ",;:":
            nxt = _lower_first(nxt)
        out = f"{out}{mark} {nxt}" if out else nxt
    return out


def finish_sentence(text: str, last_src: str = "") -> str:
    """Viết hoa chữ đầu, chấm hết câu (câu gốc là câu hỏi thì dấu hỏi)."""
    text = (text or "").strip()
    if not text:
        return ""
    text = _cap_first(text)
    if text[-1] in ",;:":
        text = text[:-1].rstrip()
    if text and text[-1] not in _END_MARKS:
        text += "?" if _is_question(last_src) else "."
    return text


def script_text(units: list[dict], names: dict[str, str] | None = None) -> str:
    """A reading script grouped by start minute; a crossing line is never split."""
    def stamp(t):
        ms = round(t * 1000)
        return f"{ms // 60000:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"

    names = names or {}
    lines = []
    minute = None
    for u in units:
        m = int(u["start"] // 60)
        if m != minute:
            lines.append(f"Phút {m} · {m:02d}:00")
            minute = m
        who = u.get("speaker") or ""
        who = f"{names.get(who) or who}: " if who else ""
        lines.append(f"[{stamp(u['start'])} → {stamp(u['end'])}] {who}{u['text']}")
    return "\n".join(lines) + "\n"


def apply_script(units: list[dict], script: list[dict] | None) -> int:
    """Thay chữ của câu đọc bằng bản người dùng đã sửa ở khung "Kịch bản lồng tiếng".

    Mỗi mục sửa nhớ `cues` (các dòng của câu) và `base` (chữ tự dựng lúc người dùng
    mở kịch bản). Chỉ áp khi cả hai còn khớp: nếu sau đó người dùng sửa lại bản
    dịch hay chia lại dòng, bản sửa cũ đã lỗi thời và bị bỏ qua thay vì đọc nhầm."""
    if not script:
        return 0
    edits = {}
    for s in script:
        try:
            key = tuple(int(i) for i in s.get("cues") or [])
        except (TypeError, ValueError):
            continue
        if key and (s.get("text") or "").strip():
            edits[key] = s
    used = 0
    for u in units:
        e = edits.get(tuple(u["cues"]))
        if not e or (e.get("base") is not None and e.get("base") != u["text"]):
            continue
        text = finish_sentence(_clean_for_tts(e["text"], add_stop=False))
        if text and text != u["text"]:
            u["text"] = text
            used += 1
    return used


# Hai dòng liền nhau của cùng một người chỉ được đọc liền một hơi khi diễn viên cũng nói liền:
# khoảng lặng giữa chúng không quá ngần này giây. Dài hơn là diễn viên đã ngừng — tiếng lồng
# cũng phải ngừng ở đó và vào lại đúng mốc của dòng sau. Bản cũ gộp tới 6 dòng (cách nhau tới
# 1,5 s) thành một lượt đọc liền mạch: đo trên clip phim 32 dòng, 21 dòng vào lệch quá 0,5 s
# (trung vị 1,3 s, có dòng 3,5 s) vì giọng đọc không nghỉ ở chỗ diễn viên nghỉ.
UNIT_JOIN_GAP = 0.45


def _split_at_pauses(cues: list[Cue], idx: list[int]) -> list[list[int]]:
    """Chẻ nhóm cue ở mỗi chỗ diễn viên ngừng lâu hơn `UNIT_JOIN_GAP`."""
    out: list[list[int]] = [[idx[0]]] if idx else []
    for a, b in zip(idx, idx[1:]):
        if cues[b].start - cues[a].end > UNIT_JOIN_GAP:
            out.append([])
        out[-1].append(b)
    return out


def _pinned_follow(cues: list[Cue], last: int, use_translation: bool):
    """Dòng kế nói liền hơi với dòng `last` nhưng bị tách lượt đọc vì đặt mốc tay, hoặc None.

    Lúc duyệt kịch bản, mỗi dòng phụ đề là một lượt đọc riêng (`pinned`). Một câu trải trên
    hai dòng khi đó bị chấm hết ở cuối dòng đầu, giọng đọc hạ xuống giữa câu rồi mới đọc tiếp.
    Trả về dòng kế (cùng dạng một phần tử của `texts` trong `speech_units`) để chỗ gọi xét
    dấu câu như với hai mảnh của cùng một câu.
    """
    from .translate import _cjk_segment_break

    nxt = last + 1
    if nxt >= len(cues):
        return None
    prev, follow = cues[last], cues[nxt]
    if not (prev.pinned or follow.pinned):
        return None
    if (follow.speaker or "").strip() != (prev.speaker or "").strip():
        return None
    if follow.start - prev.end > UNIT_JOIN_GAP or _cjk_segment_break(prev, follow):
        return None
    text = _spoken_text(follow, use_translation, add_stop=False)
    return (text, [nxt], [text]) if text else None


def _unit_text(cues: list[Cue], part: list[int], use_translation: bool) -> tuple[str, list[int], list[str]]:
    """(chữ đã nối, các cue có góp chữ, mảnh chữ của từng cue đó) cho một lượt đọc."""
    from .translate import _join_fragments

    parts, taken = [], []
    for i in part:
        # add_stop=False: đây mới là mảnh, dấu chấm chỉ đặt sau khi nối
        raw = _spoken_text(cues[i], use_translation, add_stop=False)
        if raw:
            parts.append(raw)
            taken.append(i)
    if use_translation and len(parts) > 1:
        text = _clean_for_tts(script_join(cues, taken, parts), add_stop=False)
    else:
        text = _clean_for_tts(_join_fragments(parts), add_stop=False)
    return text, taken, parts


def speech_units(cues: list[Cue], use_translation: bool = True) -> list[dict]:
    """Chia cue thành **lượt đọc**: một hơi nói liền của một nhân vật = một lần đọc TTS.

    Phụ đề được cắt theo giới hạn ký tự chứ không theo ngữ pháp, nên các mảnh của cùng một
    vai mà diễn viên nói liền thì nối lại để TTS không xuống giọng giữa vế. Nhưng chỗ nào
    diễn viên ngừng (`UNIT_JOIN_GAP`) thì lượt đọc cũng dừng ở đó: mỗi lượt bắt đầu đúng
    mốc của dòng đầu tiên trong nó, nên tiếng lồng luôn vào cùng lúc diễn viên mở lời.
    Câu bị ngắt giữa chừng như thế kết bằng dấu phẩy để giọng đọc treo lên chứ không hạ
    xuống như hết câu. Câu người dùng đặt mốc tay (`pinned`) luôn có lượt đọc riêng.
    """
    from .translate import group_cues

    units: list[dict] = []
    for g in group_cues(cues):
        for same_voice in _split_by_speaker(cues, g):
            breaths = [part for run in _split_at_pauses(cues, same_voice) for part in _cap_unit(cues, run)]
            texts = [_unit_text(cues, part, use_translation) for part in breaths]
            for k, (text, taken, parts) in enumerate(texts):
                if not text or not taken:
                    continue
                # Còn lượt đọc phía sau của cùng câu này -> xem câu đã hết ở đây chưa
                later = next((t for t in texts[k + 1:] if t[0] and t[1]), None)
                if later is None:
                    later = _pinned_follow(cues, taken[-1], use_translation)
                mark = ""
                if later is not None and text[-1] not in _END_MARKS:
                    mark = _boundary_mark(cues, taken[-1], later[1][0], parts[-1], later[2][0]) or ","
                if mark == ",":
                    text = _cap_first(text.rstrip(",;: ")) + ","
                else:
                    text = finish_sentence(text, cues[taken[-1]].text)
                if not text:
                    continue
                # `taken` chứ không phải `part`: cue nào không góp chữ nào (thiếu
                # bản dịch, chỉ có dấu câu) thì không được coi là đã đọc — nếu
                # không thì nó lọt khỏi danh sách cảnh báo, và khoảng thời gian
                # bị tính rộng ra phần chẳng ai đọc.
                units.append(
                    {
                        "cues": taken,
                        "start": cues[taken[0]].start,
                        "end": cues[taken[-1]].end,
                        "text": text,
                        "speaker": (cues[taken[0]].speaker or "").strip(),
                    }
                )
    return units


def _split_by_speaker(cues: list[Cue], idx: list[int]) -> list[list[int]]:
    """Chẻ nhóm cue mỗi khi đổi người nói.

    Một đơn vị đọc phải do **đúng một nhân vật** nói. Bỏ bước này thì hai nhân
    vật đối đáp nhanh sẽ bị `group_cues` gom chung vào một câu, đọc bằng một
    giọng duy nhất — mất sạch ý nghĩa của việc tách nhân vật, mà log vẫn báo
    thành công.

    Cue chưa gán nhãn (nhãn rỗng) được coi là một "nhân vật" riêng, nên nó cũng
    không bị dính vào lượt của người khác.
    """
    out: list[list[int]] = []
    cur: list[int] = []
    last: str | None = None
    for i in idx:
        speaker = (cues[i].speaker or "").strip()
        if cur and speaker != last:
            out.append(cur)
            cur = []
        cur.append(i)
        last = speaker
    if cur:
        out.append(cur)
    return out


def _cap_unit(cues: list[Cue], idx: list[int]) -> list[list[int]]:
    """Chẻ đơn vị đọc quá dài, cắt ở khoảng lặng to nhất bên trong.

    Đơn vị càng dài thì nội dung càng trôi được xa chỗ đáng nói (đo thật: bỏ
    chặn thì lệch lớn nhất lên 1040 ms), và câu quá dài cũng làm TTS đọc kém.
    Cắt ở chỗ nghỉ dài nhất là chỗ ít làm hỏng ngữ pháp nhất.
    """
    if len(idx) < 2:
        return [idx]
    span = cues[idx[-1]].end - cues[idx[0]].start
    chars = sum(len(cues[i].text2 or cues[i].text) for i in idx)
    if span <= MAX_UNIT_SPAN and chars <= MAX_UNIT_CHARS:
        return [idx]

    # ranh giới nào bên trong có khoảng lặng to nhất thì cắt ở đó
    best, best_gap = 1, -1.0
    for k in range(1, len(idx)):
        gap = cues[idx[k]].start - cues[idx[k - 1]].end
        if gap > best_gap:
            best, best_gap = k, gap
    return _cap_unit(cues, idx[:best]) + _cap_unit(cues, idx[best:])


# Giọng lồng to/nhỏ theo thoại gốc: tối đa ngần này dB quanh mức thường của vai đó
ENERGY_RANGE_DB = (-4.0, 4.0)
# Chỉ theo một phần độ lệch — theo trọn thì câu thì thầm chìm dưới nhạc nền
ENERGY_FOLLOW = 0.6
ENERGY_SR = 8000


def energy_gains(voice_wav: Path, units: list[dict], workdir: Path) -> list[float]:
    """Hệ số khuếch đại cho từng đơn vị đọc, để câu gốc hét thì bản lồng to hơn, thì thầm thì nhỏ hơn.

    TTS đọc mọi câu ở cùng một mức, nên cảnh cãi nhau và cảnh thì thầm nghe như nhau.
    Đo RMS giọng gốc (đã tách khỏi nhạc) trong khung giờ của từng câu, so với trung vị
    của CHÍNH nhân vật đó (mỗi người thu một mức khác nhau), rồi theo 60 % độ lệch,
    chặn ±4 dB. Trả về toàn 1.0 nếu không đo được.
    """
    import numpy as np

    flat = [1.0] * len(units)
    if not units:
        return flat
    tmp = workdir / "_energy.wav"
    try:
        media.run_ffmpeg_progress(
            ["-i", str(Path(voice_wav).resolve()), "-vn", "-ac", "1", "-ar", str(ENERGY_SR),
             "-c:a", "pcm_s16le", str(tmp.resolve())],
            0.0,
        )
        data, sr = _read_wav(tmp)
    except Exception:
        return flat
    finally:
        tmp.unlink(missing_ok=True)

    levels: list[float | None] = []
    for u in units:
        seg = data[int(u["start"] * sr): int(u["end"] * sr)]
        if seg.size < sr * 0.2:
            levels.append(None)
            continue
        mag = np.abs(seg)
        peak = float(mag.max())
        loud = seg[mag > max(peak * 0.05, 1e-4)]
        if loud.size < sr * 0.1:
            levels.append(None)
            continue
        levels.append(_db(float(np.sqrt(np.mean(np.square(loud))))))

    by_speaker: dict[str, list[float]] = {}
    for u, lv in zip(units, levels):
        if lv is not None:
            by_speaker.setdefault(u.get("speaker") or "", []).append(lv)
    gains = []
    for u, lv in zip(units, levels):
        own = by_speaker.get(u.get("speaker") or "", [])
        if lv is None or len(own) < 3:  # quá ít câu thì không biết mức "thường" của vai này
            gains.append(1.0)
            continue
        delta = (lv - float(np.median(own))) * ENERGY_FOLLOW
        delta = max(ENERGY_RANGE_DB[0], min(ENERGY_RANGE_DB[1], delta))
        gains.append(float(10 ** (delta / 20)))
    return gains


# ------------------------------------------------ tone giọng theo thoại gốc
#
# Nhân bản giọng bắt được màu giọng nhưng hay lệch cao độ: vai nam trầm đọc ra cao hơn
# người thật một hai nửa cung, và câu nào cũng đọc ở cùng một tầm dù câu gốc đang lên
# giọng hay xuống giọng. Ở đây đo cao độ (F0) của giọng gốc rồi kéo câu lồng về đó.

PITCH_SR = 16000
# Theo ngần này phần độ lệch của CÂU so với tầm thường của vai (lên giọng / xuống giọng)
PITCH_FOLLOW = 0.5
# ... nhưng không quá ngần này nửa cung quanh tầm thường
PITCH_FOLLOW_RANGE = (-2.0, 2.0)
# Không chỉnh một câu quá ngần này nửa cung: xa hơn là nghe ra tiếng máy
PITCH_MAX_SHIFT = 3.0
# Lệch ít hơn thế thì tai không phân biệt được, khỏi xử lý
PITCH_DEADBAND = 0.5
# Lệch từ ngần này trở lên thường là đo nhầm quãng tám, không phải lệch thật — bỏ qua
PITCH_DISTRUST = 7.0
# Ít hơn ngần này khung hữu thanh (~0,25 s) thì trung vị F0 chưa đáng tin
PITCH_MIN_FRAMES = 25


def _median_f0(samples, sr: int) -> float:
    """Trung vị F0 (Hz) của đoạn tiếng, 0.0 nếu không đủ khung hữu thanh."""
    import numpy as np

    from . import gender

    f0 = gender.frame_pitches(samples, sr)
    return float(np.median(f0)) if f0.size >= PITCH_MIN_FRAMES else 0.0


def pitch_targets(voice_wav: Path, units: list[dict], workdir: Path) -> list[float]:
    """Cao độ đích (Hz) cho từng đơn vị đọc; 0.0 = không đủ căn cứ, đừng chỉnh.

    Tầm giọng của mỗi vai là trung vị F0 các câu của CHÍNH vai đó trong giọng gốc (đã
    tách khỏi nhạc). Câu nào gốc nói cao/thấp hơn tầm đó thì đích nhích theo 50 % độ
    lệch, chặn ±2 nửa cung. Câu không đo được (quá ngắn, thì thầm) lấy tầm của vai.
    Vai có dưới 3 câu đo được thì không chỉnh.
    """
    import math

    import numpy as np

    none = [0.0] * len(units)
    if not units:
        return none
    tmp = workdir / "_pitch.wav"
    try:
        media.run_ffmpeg_progress(
            ["-i", str(Path(voice_wav).resolve()), "-vn", "-ac", "1", "-ar", str(PITCH_SR),
             "-c:a", "pcm_s16le", str(tmp.resolve())],
            0.0,
        )
        data, sr = _read_wav(tmp)
    except Exception:
        return none
    finally:
        tmp.unlink(missing_ok=True)

    own = [_median_f0(data[int(u["start"] * sr): int(u["end"] * sr)], sr) for u in units]
    by_speaker: dict[str, list[float]] = {}
    for u, f in zip(units, own):
        if f > 0:
            by_speaker.setdefault(u.get("speaker") or "", []).append(f)

    out = []
    for u, f in zip(units, own):
        vals = by_speaker.get(u.get("speaker") or "", [])
        if len(vals) < 3:
            out.append(0.0)
            continue
        base = float(np.median(vals))
        if f <= 0:
            out.append(base)
            continue
        dev = 12.0 * math.log2(f / base) * PITCH_FOLLOW
        dev = max(PITCH_FOLLOW_RANGE[0], min(PITCH_FOLLOW_RANGE[1], dev))
        out.append(base * 2.0 ** (dev / 12.0))
    return out


def pitch_gap(audio, target_hz: float, sr: int = SR) -> float | None:
    """Câu vừa đọc cần nâng (+) / hạ (−) bao nhiêu nửa cung mới tới `target_hz`. None = không đo được."""
    import math

    if not target_hz or target_hz <= 0:
        return None
    x = _to_pitch_sr(audio, sr)
    have = _median_f0(x, PITCH_SR if sr >= PITCH_SR else sr)
    if have <= 0:
        return None
    return 12.0 * math.log2(target_hz / have)


def pitch_correction(audio, target_hz: float, sr: int = SR) -> float:
    """Số nửa cung cần nâng (+) / hạ (−) để câu vừa đọc về đúng `target_hz`. 0.0 = để yên."""
    semis = pitch_gap(audio, target_hz, sr)
    if semis is None or abs(semis) < PITCH_DEADBAND or abs(semis) >= PITCH_DISTRUST:
        return 0.0
    return max(-PITCH_MAX_SHIFT, min(PITCH_MAX_SHIFT, semis))


# ------------------------------------------------ lên / xuống giọng theo diễn viên (cảm xúc)
#
# Giọng đọc gần như đều đều giữa các câu: đo trên 5 clip, câu lồng chỉ lên xuống ~1 nửa cung trong
# khi diễn viên lên xuống 2–8 nửa cung, và hai thứ không liên quan gì nhau (tương quan −0,3…0,3).
# Diễn viên lên giọng (giận, phấn khích) hay hạ giọng (buồn, dằn lại) mà câu lồng cứ một tầm thì
# nghe vô cảm. Ở đây mỗi câu lồng được nâng / hạ theo một phần độ lệch của câu gốc so với tầm
# giọng THƯỜNG của chính vai đó — chỉ dịch tương đối quanh giọng đọc, không ép về cao độ tuyệt đối,
# giữ nguyên formant nên vẫn là giọng ấy. Cùng với độ to (`energy_gains`) và nhịp (khớp thời gian)
# đã bám theo câu gốc, ba thứ đó là phần cảm xúc nghe rõ nhất.
#
# Mức dưới đây chọn bằng đo: theo 40 %, biên −1,5…+2 nửa cung thì tương quan cao độ lên 0,6–0,7 mà
# độ đồng nhất giọng của vai (cosine véc-tơ giọng từng câu với giọng chung) còn 0,74–0,77 — ngang
# chính diễn viên thật (0,61–0,81). Theo 60 %, biên −2,5…+3 thì tương quan 0,8–0,9 nhưng đồng nhất
# tụt còn 0,70.
EMOTION_FOLLOW = 0.4
EMOTION_RANGE = (-1.5, 2.0)
# Lệch ít hơn thế thì để yên: khỏi xử lý tín hiệu những câu nói bình thường
EMOTION_DEADBAND = 0.8
# KHÔNG bỏ qua câu lệch rất xa. Đã thử coi lệch từ 7 nửa cung là "đo nhầm quãng tám": trên clip cổ
# trang, 22 câu như vậy của nam chính (cao hơn giọng thường 10–19 nửa cung) hoá ra đúng là anh ta đang
# quát — véc-tơ giọng của các câu đó vẫn giống anh ta 0,4–0,6 và gần như không giống ai khác. Bỏ qua
# tức là đúng những câu cảm xúc nhất lại không được lên giọng. Biên `EMOTION_RANGE` đã chặn mức dịch,
# nên lỡ có câu đo nhầm thật thì cũng chỉ lệch tối đa 2 nửa cung.
EMOTION_MIN_LINES = 3

_emotion_bases: dict[tuple, dict[str, float]] = {}


def _span_f0(voice_wav, start: float, end: float) -> float:
    """Trung vị cao độ (Hz) của tiếng gốc trong [start, end]; 0.0 nếu không đo được."""
    x = pacing.read_slice(voice_wav, max(0.0, start), end)
    if x is None or x.size < pacing.SR * 0.3:
        return 0.0
    return _median_f0(x, pacing.SR)


def emotion_baselines(voice_wav, cues: list[Cue], offset: float = 0.0) -> dict[str, float]:
    """Tầm giọng thường (Hz) của từng vai trong tiếng gốc: trung vị cao độ các DÒNG của vai đó.

    Tính theo dòng phụ đề chứ không theo lượt đọc, để bản nghe thử một câu và bản xuất cả phim ra
    cùng một con số. Nhớ lại kết quả theo file + danh sách dòng (đo cả phim mất vài giây).
    """
    import numpy as np

    path = Path(voice_wav)
    try:
        st = path.stat()
    except OSError:
        return {}
    key = (str(path.resolve()), st.st_size, st.st_mtime_ns, round(offset, 3),
           tuple((round(c.start, 3), round(c.end, 3), c.speaker) for c in cues))
    if key not in _emotion_bases:
        seen: dict[str, list[float]] = {}
        for c in cues:
            f = _span_f0(path, c.start - offset, c.end - offset)
            if f > 0:
                seen.setdefault((c.speaker or "").strip(), []).append(f)
        if len(_emotion_bases) >= 8:
            _emotion_bases.clear()
        _emotion_bases[key] = {s: float(np.median(v)) for s, v in seen.items() if len(v) >= EMOTION_MIN_LINES}
    return _emotion_bases[key]


def emotion_move(voice_wav, cues: list[Cue], unit: dict, offset: float = 0.0) -> float:
    """Câu lồng này nên nâng (+) / hạ (−) bao nhiêu nửa cung để theo mức lên xuống giọng của diễn viên.

    0.0 = để yên: không có tiếng gốc sạch nhạc, vai có quá ít câu đo được, câu gốc nói ở tầm
    thường của vai, hoặc số đo đáng ngờ. `offset`: phụ đề đã bị dịch chuyển ngần này giây."""
    if voice_wav is None:
        return 0.0
    base = emotion_baselines(voice_wav, cues, offset).get((unit.get("speaker") or "").strip())
    if not base:
        return 0.0
    idx = unit["cues"]
    f = _span_f0(voice_wav, cues[idx[0]].start - offset, cues[idx[-1]].end - offset)
    if f <= 0:
        return 0.0
    dev = 12.0 * math.log2(f / base)
    move = max(EMOTION_RANGE[0], min(EMOTION_RANGE[1], dev * EMOTION_FOLLOW))
    return move if abs(move) >= EMOTION_DEADBAND else 0.0


# Giọng nhân bản của một vai lệch tầm giọng gốc từ ngần này nửa cung trở lên (trung vị các
# câu) thì báo cho người dùng: nghe ra người khác, nên chọn giọng dựng sẵn cho vai đó.
PITCH_WARN = 4.0
PITCH_WARN_MIN_LINES = 3


def clone_pitch_report(gaps: dict[str, list[float]]) -> dict[str, float]:
    """{vai: độ lệch} cho các vai nhân bản lệch tone. Dương = bản đọc CAO hơn gốc, âm = trầm hơn."""
    import numpy as np

    out: dict[str, float] = {}
    for speaker, vals in gaps.items():
        if len(vals) < PITCH_WARN_MIN_LINES:
            continue
        off = -float(np.median(vals))  # gaps là "cần nâng bao nhiêu" -> đổi dấu thành "đang lệch bao nhiêu"
        if abs(off) >= PITCH_WARN:
            out[speaker] = round(off, 1)
    return out


def slot_frames(cues, indices, video_duration):
    """Số mẫu từ mốc bắt đầu của lượt đọc tới mốc câu kế (hoặc hết video) — giới hạn CỨNG."""
    start = cues[indices[0]].start
    window = budget.window_seconds(cues, indices, video_duration)
    return round((start + window) * SR) - round(start * SR)


def unit_window(cues, unit, video_duration=0, delay=0.0, crosstalk=False) -> tuple[float, float]:
    """(diễn viên nói bao lâu, còn bao lâu tới câu kế) của một lượt đọc, tính bằng giây.

    `delay`: lượt đọc bị lùi lại ngần này giây vì câu trước chưa dứt — cả hai con số đều
    tính từ lúc nó thật sự bắt đầu. `crosstalk`: câu kế là của NGƯỜI KHÁC và phụ đề hai
    người chồng nhau — khi đó lượt đọc này vẫn được nói hết khung của chính nó, như hai
    diễn viên nói đè lên nhau trong phim.
    """
    idx = unit["cues"]
    span = max(0.0, cues[idx[-1]].end - cues[idx[0]].start - delay)
    hard = max(0.0, slot_frames(cues, idx, video_duration) / SR - delay)
    if crosstalk:
        hard = max(hard, span)
    return span, hard


def fit_spoken_unit(audio, cues, unit, max_speed, tmpdir, tag, video_duration=0, *, delay=0.0, crosstalk=False,
                    actor=None, info=None):
    """Ép một lượt đọc vào đúng lúc diễn viên nói; bản nghe thử và bản xuất dùng chung hàm này.

    `actor`: các quãng diễn viên có tiếng trong khung thoại (giây kể từ mốc của lượt đọc), hoặc
    một hàm không tham số trả về danh sách đó — chỉ được gọi khi câu đọc ngắn hơn hẳn lúc diễn
    viên nói, để ngắt câu đọc theo nhịp của diễn viên (`dubfit.pace_like_actor`). `info`: nhận
    `paced` = số giây lặng đã chèn theo nhịp đó.

    Trả về ``(audio, mốc đặt vào track, hệ số tốc độ, số giây lấn quá mốc câu kế)``. Hệ số
    > 1 là đọc nhanh lên, < 1 là giãn ra (câu đọc ngắn hơn hẳn lúc diễn viên nói). Không
    bao giờ cắt cụt chữ: không vừa thì con số cuối dương, bên gọi quyết định báo lỗi hay để tràn.
    Cách ép xem `dubfit.plan`.
    """
    if not math.isfinite(max_speed) or not 1 <= max_speed <= 2:
        raise DubError("Tăng tốc tối đa phải nằm trong khoảng 1–2×.")
    start = unit["start"] + delay
    span, hard = unit_window(cues, unit, video_duration, delay, crosstalk)
    room = round(hard * SR)
    length = audio.size / SR
    over_target = length > dubfit.target_seconds(span, hard)
    spare = dubfit.pause_room(audio, SR) if over_target else 0.0
    gaps = 0 if over_target else len(dubfit.pauses(audio, SR))
    todo = dubfit.plan(length, span, hard, max_speed, spare, gaps)
    if todo["squeeze"] > 0.01:
        audio, _ = dubfit.squeeze_pauses(audio, SR, todo["squeeze"])
    factor = todo["factor"]
    if abs(factor - 1.0) < 0.015:
        factor = 1.0
    if factor != 1.0:
        raw = audio
        audio = _time_stretch(raw, factor, tmpdir, tag)
        limit = round((todo["target"] + todo["late"]) * SR)
        # atempo works in frames. Measure its result, don't assume len(raw)/factor.
        if factor > 1 and audio.size > limit > 0 and factor < max_speed:
            factor = min(max_speed, factor * (audio.size + SR * 0.012) / limit)
            audio = _time_stretch(raw, factor, tmpdir, tag)
        if not _has_spoken_audio(audio, unit["text"], factor):
            raise DubError(f"dòng {unit['cues'][0] + 1}: mất tiếng sau khi ép tốc độ. "
                           "Rút gọn lời đọc hoặc nới mốc rồi nghe lại.")
    if todo["short"]:
        # Diễn viên nói chậm, ngắt nghỉ dài: ngắt câu đọc theo nhịp của diễn viên; không dò được
        # nhịp (hoặc không có chỗ nào ngắt được) thì nới các quãng nghỉ sẵn có của câu đọc.
        paced = 0.0
        segments = actor() if callable(actor) else actor
        if segments:
            segments = [(max(0.0, a - delay), b - delay) for a, b in segments if b - delay > 0]
            audio, paced = dubfit.pace_like_actor(audio, SR, segments, todo["target"])
        if paced < 0.05 and todo["stretch"] > 0.05:
            audio, _ = dubfit.stretch_pauses(audio, SR, todo["stretch"])
        if info is not None:
            info["paced"] = paced
    excess = audio.size - room
    if 0 < excess <= ROUNDING_SLACK:
        # atempo / cắt lặng làm tròn theo khung mẫu: câu đọc vừa khít khung thì dư vài mili giây.
        # Cắt phần dư (dưới ngưỡng nghe) thay vì báo "vượt mốc 0,000 s" rồi dừng xuất.
        audio, excess = audio[:room], 0
    return audio, start, factor, excess / SR


# Mẫu nhân bản đã rút đặc trưng: {mã băm nội dung file mẫu: giọng}. Thiếu bảng này thì engine
# khử ồn + mã hoá lại file mẫu ở MỖI câu đọc (đo: ~2–18 giây/lần trên CPU). Khoá theo nội dung
# chứ không theo đường dẫn: lúc nghe thử, mẫu của cùng một vai được cắt lại vào thư mục tạm mới
# ở mỗi lần bấm — nội dung y hệt thì dùng lại, khỏi mã hoá và đo nhịp lần nữa.
_ref_voices: dict[str, dict] = {}

# Giọng nhân bản bắt chước cả NHỊP NÓI của mẫu. Mẫu là người dẫn nói rất nhanh (clip tóm tắt phim)
# thì giọng đọc ra 8,4 âm tiết/giây và líu chữ. Đo bằng cách cho Whisper nghe lại bản lồng, trên
# cùng 45 câu: mẫu để nguyên 8,4 âm tiết/giây → nghe đúng 71 % số chữ; làm chậm mẫu còn 7,0 → 82 %;
# còn 5,7 (rồi tua bằng atempo cho kịp khung) → 86 %. Độ giống giọng và cao độ không đổi (0,68–0,69).
# Vậy nên giọng nhân bản đọc nhanh hơn mức dưới đây thì làm chậm mẫu rồi mới nhân bản.
# Không ép chậm hẳn về nhịp nói thường: lời dịch của loại video này cần ~7 âm tiết/giây mới kịp
# khung, ép về 5,8 thì cả clip 161 câu có 47 câu vẫn vượt mốc câu kế dù đã tua 1,5× (để nguyên
# mẫu: 6 câu). Mức dưới đây là chỗ cân bằng: rõ chữ hơn hẳn mà phần lớn câu vẫn kịp khung.
CLONE_RATE_MAX = 6.8      # âm tiết/giây
CLONE_SLOW_FLOOR = 0.65   # không làm chậm mẫu quá mức này
_RATE_PROBES = (
    "Hôm nay chúng ta cùng nhau đi dạo một vòng quanh hồ.",
    "Tôi không biết vì sao họ lại quyết định rời khỏi thành phố.",
)


def _voice_rate(engine, voice) -> float:
    """Giọng này đọc bao nhiêu âm tiết mỗi giây (trung bình các câu thử); 0.0 nếu không đo được."""
    rates = []
    for text in _RATE_PROBES:
        try:
            audio = _infer_sane(engine, text, {"style": "tu_nhien", "voice": voice}, "đo nhịp đọc")
        except Exception:
            audio = None
        if audio is not None and audio.size > SR // 4:
            rates.append(duration.syllables(text) / (audio.size / SR))
    return sum(rates) / len(rates) if rates else 0.0


def _slow_reference(path: Path, tempo: float, out: Path) -> bool:
    """Ghi bản chậm lại `tempo` lần của file mẫu (giữ nguyên cao độ) ra `out`."""
    cmd = [
        media.ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
        "-i", str(path), "-filter:a", _atempo_chain(tempo), "-ac", "1", "-c:a", "pcm_s16le", str(out),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True,
                              creationflags=(0x08000000 if sys.platform == "win32" else 0))
    except OSError:
        return False
    return proc.returncode == 0 and out.exists() and out.stat().st_size > 2048


def _natural_pace(engine, encode, path: Path, voice: dict, on_log=None) -> dict:
    """Giọng nhân bản đọc nhanh quá mức tự nhiên thì nhân bản lại từ mẫu đã làm chậm."""
    from tempfile import TemporaryDirectory

    rate = _voice_rate(engine, voice)
    if rate <= CLONE_RATE_MAX:
        return voice
    tempo = max(CLONE_SLOW_FLOOR, CLONE_RATE_MAX / rate)
    try:
        with TemporaryDirectory() as tmp:
            slow = Path(tmp) / "mau_cham.wav"
            if not _slow_reference(path, tempo, slow):
                return voice
            with _infer_lock:
                emb, codes = encode(str(slow), denoise=True)
    except Exception:
        return voice
    if on_log:
        who = path.stem.replace("voice_ref", "").strip("_")
        on_log(f"Mẫu giọng {who or 'chung'}: người nói rất nhanh nên giọng nhân bản đọc "
               f"{rate:.1f} âm tiết/giây, dễ líu chữ — làm chậm mẫu còn {tempo * 100:.0f} % để đọc rõ hơn "
               "(câu nào không kịp khung thì tăng tốc sau).")
    return {"speaker_emb": emb, "codes": codes}


def _reference_voice(engine, reference, on_log=None):
    """Giọng nhân bản rút sẵn từ file mẫu, hoặc None nếu engine không hỗ trợ rút trước."""
    import hashlib

    encode = getattr(engine, "encode_reference", None)
    if encode is None:
        return None
    path = Path(reference)
    try:
        key = hashlib.sha1(path.read_bytes()).hexdigest()
    except OSError:
        return None
    if key not in _ref_voices:
        with _infer_lock:
            emb, codes = encode(str(path), denoise=True)
        voice = _natural_pace(engine, encode, path, {"speaker_emb": emb, "codes": codes}, on_log)
        if len(_ref_voices) >= 64:
            _ref_voices.clear()
        _ref_voices[key] = voice
    return _ref_voices[key]


def _best_take(engine, text, kwargs, first, target, label, on_log=None):
    """Câu đọc dài hơn khung thì đọc thêm lượt khác và lấy lượt vừa nhất. Trả về (audio, số lượt)."""
    tries = dubfit.retakes_for(duration.syllables(text))
    if target <= 0 or not tries or first.size / SR <= target * dubfit.RETAKE_OVER:
        return first, 1
    takes = [first]
    for _ in range(tries):
        try:
            other = _infer_sane(engine, text, kwargs, label, None)
        except Exception:
            break
        if other is None:
            continue
        takes.append(other)
        if other.size / SR <= target:
            break
    return takes[dubfit.pick_take([t.size / SR for t in takes], target)], len(takes)


def _synthesize_unit(unit, voice, style, reference, label, on_log=None, target=0.0, info=None):
    """Đọc một lượt. `target` (giây) > 0 thì được đọc lại vài lượt để chọn lượt vừa khung nhất."""
    engine = get_engine()
    kwargs = {"style": style}
    if reference:
        cloned = _reference_voice(engine, reference, on_log)
        if cloned is not None:
            kwargs["voice"] = cloned
        else:
            kwargs.update(ref_audio=str(reference), denoise=True)
    elif voice:
        kwargs["voice"] = casting.split_voice(voice)[0]
    audio = _infer_sane(engine, unit["text"], kwargs, label, on_log)
    if audio is None:
        return None
    audio, count = _best_take(engine, unit["text"], kwargs, audio, target, label, on_log)
    if info is not None:
        info["takes"] = count
    shift = 0.0 if reference else casting.variant_semitones(voice)
    if shift:
        audio = _age_voice(audio, shift)
    return audio


def _age_voice(audio, semitones: float):
    """Dựng giọng trẻ em / cao tuổi: nâng / hạ cả cao độ lẫn formant của câu vừa đọc."""
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as tmp:
        out = _pitch_shift(audio, semitones, Path(tmp), "age", formant=False)
    return _trim_silence(out)[0]


def _actor_lookup(pace_from, cues, unit, pace_offset=0.0):
    """Hàm tra nhịp ngắt của diễn viên cho một lượt đọc, hoặc None nếu không có tiếng gốc để dò.

    `pace_offset`: phụ đề đã bị dịch chuyển ngần này giây so với tiếng gốc (ô "lệch mốc")."""
    if pace_from is None:
        return None
    a = cues[unit["cues"][0]].start - pace_offset
    b = cues[unit["cues"][-1]].end - pace_offset
    return lambda: pacing.actor_segments(pace_from, a, b)


def audition_unit(cues, unit, voice, style, max_speed, workdir, video_duration, takes, prepare_reference,
                  *, new_variant=False, pace_from=None, pace_offset=0.0, emotion_from=None):
    key = takes.key(unit, voice, style)
    raw = takes.read(key)
    if raw is None:
        label = f"Dòng #{unit['cues'][0] + 1}"
        if unit.get("variant") and not new_variant:
            raise DubError(f"{label}: bản thu không còn phù hợp. Chọn “Tạo lượt đọc khác” rồi duyệt lại.")
        target = dubfit.target_seconds(*unit_window(cues, unit, video_duration))
        raw = _synthesize_unit(unit, voice, style, prepare_reference(), label, target=target)
        if raw is None:
            raise DubError(f"{label}: không tạo được tiếng đọc. Sửa lời đọc hoặc đổi giọng.")
        raw = takes.remember(key, raw)
    # lên / xuống giọng theo diễn viên: làm ở đây (không lưu vào bản thu) để nghe sao thì xuất vậy
    move = emotion_move(emotion_from, cues, unit, pace_offset)
    if move:
        raw = _pitch_shift(raw, move, workdir, "emo")
    audio, start, _, over = fit_spoken_unit(raw, cues, unit, max_speed, workdir, "preview", video_duration,
                                            actor=_actor_lookup(pace_from, cues, unit, pace_offset))
    takes.record_fit(key, slot_frames(cues, unit["cues"], video_duration), max_speed, max(0, over))
    return _write_wav(workdir / "preview.wav", audio), start, max(0, over)


# Tiếng lồng dứt sau diễn viên quá ngần này giây thì báo cáo tính là "trễ"
LATE_REPORT = 0.3


def build_dub_track(
    cues: list[Cue],
    total_duration: float,
    workdir: Path,
    voice: str = "",
    ref_audio: str = "",
    style: str = "tu_nhien",
    use_translation: bool = True,
    max_speed: float = 1.5,
    per_cue: bool = False,
    voice_map: dict[str, str] | None = None,
    ref_map: dict[str, str] | None = None,
    on_progress: Callable[[float], None] | None = None,
    on_log: Callable[[str], None] | None = None,
    energy_from: Path | None = None,
    pitch_from: Path | None = None,
    pitch_shift: bool = True,
    script: list[dict] | None = None,
    reviewed_units: list[dict] | None = None,
    read_take: Callable | None = None,
    pace_from: Path | None = None,
    pace_offset: float = 0.0,
    emotion_from: Path | None = None,
) -> tuple[Path, dict]:
    """Sinh file wav lồng tiếng khớp mốc giờ của `cues`.

    `emotion_from`: giọng gốc ĐÃ TÁCH NHẠC — truyền vào thì câu lồng lên / xuống giọng theo diễn
    viên (xem `emotion_move`); áp cho cả giọng dựng sẵn lẫn giọng nhân bản, kể cả câu đã nghe thử.

    `pace_from`: file tiếng gốc (giọng đã tách nhạc, tiếng gốc 16 kHz hoặc chính video) — truyền
    vào thì câu đọc nào ngắn hơn hẳn lúc diễn viên nói sẽ được ngắt nghỉ theo nhịp của diễn viên
    (xem `pacing`). `pace_offset`: phụ đề đã bị dịch chuyển ngần này giây so với tiếng gốc.

    Khớp thời gian (xem `dubfit`): mỗi lượt đọc vào đúng lúc diễn viên mở lời và được ép
    để dứt cùng lúc diễn viên dứt lời (trễ tối đa ~1/4 giây), không kéo dài tới sát câu kế
    như trước. Số đo từng lượt ghi ra `dub_timing.json` trong `workdir`.

    `script`: các câu người dùng đã sửa trong khung "Kịch bản lồng tiếng" (xem
    `apply_script`); câu nào không sửa thì đọc đúng kịch bản tự dựng có dấu câu.

    `energy_from`: file giọng gốc đã tách khỏi nhạc — truyền vào thì từng câu lồng
    được chỉnh to/nhỏ theo câu gốc tương ứng (xem `energy_gains`).

`pitch_from`: cũng file đó — truyền vào thì câu đọc bằng giọng NHÂN BẢN được kéo về
    cao độ của vai gốc và lên/xuống giọng theo câu gốc (xem `pitch_targets`). Giọng dựng
    sẵn do người dùng tự chọn nên không đụng tới.
    `pitch_shift=False`: chỉ ĐO chứ không chỉnh — vai nào bản nhân bản lệch tầm giọng gốc
    từ 4 nửa cung trở lên thì ghi vào `stats["pitch_off"]` và báo trong nhật ký.

    Mặc định đọc theo **câu trọn** (xem `speech_units`). `per_cue=True` thì đọc
    từng cue một như trước — giữ lại để so sánh, chứ nghe kém hơn rõ rệt.

    Lồng tiếng đa nhân vật: truyền `voice_map` (nhãn nhân vật -> id giọng dựng
    sẵn) và/hoặc `ref_map` (nhãn nhân vật -> file mẫu để nhân bản). Nhân vật nào
    không có trong hai bảng đó thì rơi về `ref_audio`/`voice` dùng chung, nên
    hàm vẫn chạy y như cũ khi không truyền gì.
    """
    import numpy as np

    tmpdir = workdir / "tts_tmp"
    tmpdir.mkdir(parents=True, exist_ok=True)

    if reviewed_units is not None:
        units = reviewed_units
    elif per_cue:
        units = [
            {"cues": [i], "start": c.start, "end": c.end,
             "text": _spoken_text(c, use_translation),
             "speaker": (c.speaker or "").strip()}
            for i, c in enumerate(cues)
        ]
        units = [u for u in units if u["text"]]
    else:
        units = speech_units(cues, use_translation)
    edited = apply_script(units, script) if not per_cue and reviewed_units is None else 0
    if edited and on_log:
        on_log(f"Đọc theo kịch bản đã sửa tay cho {edited} câu.")
    try:
        (workdir / "kich_ban_long_tieng.txt").write_text(script_text(units), encoding="utf-8")
    except OSError:
        pass

    # Dòng có chữ nhưng không đọc được (thiếu bản dịch, hoặc chỉ có dấu câu /
    # chữ Hán) — nói rõ là dòng nào, đừng lặng lẽ bỏ trống.
    voiced = {i for u in units for i in u["cues"]}
    skipped = [
        i + 1 for i, c in enumerate(cues)
        if i not in voiced and (c.text or c.text2 or "").strip()
    ]
    if skipped and on_log:
        head = ", ".join(str(n) for n in skipped[:12])
        on_log(
            f"⚠ {len(skipped)} dòng không đọc được nên bỏ trống (dòng {head}"
            + ("…" if len(skipped) > 12 else "")
            + "). Thường là chưa có bản dịch, hoặc dòng chỉ có dấu câu / chữ gốc."
        )
    # Dòng dịch dở: còn nguyên chữ tiếng nguồn. Phần đó bị bỏ khi đọc nên khán
    # giả nghe tiếng gốc chưa dịch ở đúng chỗ ấy — nói rõ là dòng nào.
    half_done = untranslated_lines(cues) if use_translation else []
    stats_untranslated = len(half_done)
    if half_done and on_log:
        head = ", ".join(str(n) for n in half_done[:12])
        on_log(
            f"⚠ {len(half_done)} dòng bản dịch còn sót chữ tiếng gốc (dòng {head}"
            + ("…" if len(half_done) > 12 else "")
            + "). Phần chữ đó không đọc được nên sẽ lặng — dịch lại mấy dòng này ở bước 4."
        )
    if on_log and reviewed_units is not None:
        on_log(f"Lồng theo {len(units)} câu đã duyệt, mỗi câu bắt đầu ở đúng mốc phụ đề.")
    elif on_log and not per_cue and units:
        on_log(
            f"Đọc theo câu trọn: {len(cues)} dòng phụ đề gộp thành {len(units)} câu "
            "— tránh đọc cụt giữa từ."
        )

    tail = max((c.end for c in cues), default=0.0)
    total = max(total_duration, tail) + 0.5
    track = np.zeros(int(total * SR) + SR, dtype=np.float32)

    stats: dict = {
        "count": 0, "sped_up": 0, "overflow": 0, "failed": 0, "max_factor": 1.0,
        "trimmed_ms": 0.0, "overflow_s": 0.0, "worst": [], "runaway": 0,
        "skipped": len(skipped), "reused": 0,
        "untranslated": stats_untranslated,
        # khớp thời gian với thoại gốc
        "slowed": 0, "retaken": 0, "squeezed": 0, "pushed": 0, "paced": 0, "emotion": 0, "late": 0,
        "late_median_s": 0.0, "late_max_s": 0.0,
    }
    first_error = ""
    stats["units"] = len(units)

    gains = [1.0] * len(units)
    if energy_from is not None and units:
        gains = energy_gains(Path(energy_from), units, workdir)
        moved = sum(1 for g in gains if abs(g - 1.0) > 0.06)
        stats["energy_matched"] = moved
        if on_log and moved:
            on_log(f"Chỉnh độ to theo thoại gốc cho {moved}/{len(units)} câu (câu gốc nói to thì lồng to, nói khẽ thì nhỏ).")

    targets = [0.0] * len(units)
    if pitch_from is not None and units:
        targets = pitch_targets(Path(pitch_from), units, workdir)
    stats["pitch_matched"] = 0
    pitch_moves: list[float] = []
    pitch_gaps: dict[str, list[float]] = {}
    placed: list[dict] = []
    prev_end: float | None = None   # lượt đọc trước dứt ở giây nào trên track
    prev_speaker: str | None = None

    for u, unit in enumerate(units):
        text = unit["text"]
        first_cue, last_cue = unit["cues"][0], unit["cues"][-1]
        label = (
            f"dòng {first_cue + 1}"
            if first_cue == last_cue
            else f"dòng {first_cue + 1}–{last_cue + 1}"
        )
        try:
            # Giọng riêng của nhân vật này; không có thì dùng giọng chung.
            speaker = (unit.get("speaker") or "").strip()
            unit_ref = (ref_map or {}).get(speaker) or ref_audio
            unit_voice = (voice_map or {}).get(speaker) or voice
            # Câu đã duyệt thì nằm đúng mốc của nó (tràn là báo lỗi). Còn lại: câu trước chưa
            # dứt thì lùi câu này một chút, và hai người khác nhau được nói đè nhẹ lên nhau.
            delay, crosstalk = 0.0, False
            if reviewed_units is None:
                delay = dubfit.delay_after(prev_end, unit["start"], speaker == prev_speaker)
                crosstalk = last_cue + 1 < len(cues) and (cues[last_cue + 1].speaker or "").strip() != speaker
            span, hard = unit_window(cues, unit, total_duration, delay, crosstalk)
            took: dict = {}
            if read_take and unit.get("take"):
                audio = read_take(unit["take"])
                if audio is None or not _has_spoken_audio(audio, text):
                    raise DubError("Bản đã nghe không còn dùng được. Hãy nghe thử lại dòng này.")
                stats["reused"] += 1
            else:
                audio = _synthesize_unit(unit, unit_voice, style, unit_ref, label, on_log,
                                         target=dubfit.target_seconds(span, hard), info=took)
        except Exception as exc:
            if reviewed_units is not None:
                raise DubError(f"Không tạo được tiếng cho {label}: {exc}. Chưa xuất video lồng tiếng.") from exc
            stats["failed"] += 1
            if not first_error:
                first_error = str(exc)
            if on_log:
                on_log(f"{label} đọc lỗi, bỏ qua: {exc}")
            # Lỗi ngay từ đầu thường là lỗi cấu hình (thiếu thư viện, sai giọng…)
            # -> dừng sớm thay vì chạy hết rồi xuất ra video không tiếng.
            if stats["failed"] >= 3 and stats["count"] == 0:
                raise DubError(
                    f"Không đọc được câu nào (đã thử {stats['failed']}). Lỗi đầu tiên: {first_error}"
                ) from exc
            if on_progress:
                on_progress((u + 1) / len(units))
            continue

        # None = đọc lại và chẻ đôi vẫn loạn. Không chặn thì cục tiếng bịa dài tới
        # 24 giây đổ vào track, đè lên mấy câu thoại thật phía sau.
        if audio is None:
            if reviewed_units is not None:
                raise DubError(f"{label}: tiếng đọc trống hoặc bất thường sau khi thử lại. "
                               "Chưa xuất video lồng tiếng; hãy nghe thử câu này hoặc đổi giọng.")
            stats["failed"] += 1
            stats["runaway"] += 1
            if on_log:
                on_log(f"{label}: TTS sinh tiếng dài bất thường dù đã đọc lại và chẻ câu — bỏ câu này.")
            if on_progress:
                on_progress((u + 1) / len(units))
            continue
        audio = np.asarray(audio, dtype=np.float32).reshape(-1)
        if audio.size == 0:
            if reviewed_units is not None:
                raise DubError(f"{label}: bộ đọc trả về âm thanh rỗng. Chưa xuất video lồng tiếng.")
            continue

        # VieNeu-TTS chèn ~100ms lặng ở đầu và ~140ms ở cuối mỗi câu. Không cắt
        # thì mọi câu vào trễ 100ms so với hình — lệch đều, nghe rõ — và mất
        # ~240ms ngân sách mỗi câu, làm câu dài càng dễ tràn.
        audio, trimmed = _trim_silence(audio)
        stats["trimmed_ms"] += trimmed * 1000

        # Tone giọng: chỉ với giọng nhân bản, và làm TRƯỚC khi ép tốc độ để đo cho sạch
        if unit_ref and targets[u] > 0:
            gap = pitch_gap(audio, targets[u])
            if gap is not None and abs(gap) < 12.0:
                pitch_gaps.setdefault(speaker, []).append(gap)
            semis = pitch_correction(audio, targets[u]) if pitch_shift and not unit.get("take") else 0.0
            if semis:
                audio = _pitch_shift(audio, semis, tmpdir, str(u))
                stats["pitch_matched"] += 1
                pitch_moves.append(semis)

        # Lên / xuống giọng theo diễn viên. Đã bật chỉnh tone tuyệt đối cho giọng nhân bản thì thôi,
        # kẻo dịch cao độ hai lần.
        if emotion_from is not None and not (pitch_shift and unit_ref):
            move = emotion_move(emotion_from, cues, unit, pace_offset)
            if move:
                audio = _pitch_shift(audio, move, tmpdir, f"e{u}")
                stats["emotion"] += 1

        raw_len = audio.size / SR
        spare = dubfit.pause_room(audio, SR) if raw_len > dubfit.target_seconds(span, hard) else 0.0
        fitted: dict = {}
        audio, start, factor, over = fit_spoken_unit(audio, cues, unit, max_speed, tmpdir, str(u), total_duration,
                                                     delay=delay, crosstalk=crosstalk, info=fitted,
                                                     actor=_actor_lookup(pace_from, cues, unit, pace_offset))
        if reviewed_units is not None and over > 0:
            nxt = last_cue + 1
            edge = (f"mốc dòng #{nxt + 1}" if nxt < len(cues) and
                    (not total_duration or cues[nxt].start < total_duration) else "khung cuối video")
            raise DubError(f"{label}: lời đọc vượt {edge} {over:.3f}s ở giới hạn {max_speed:g}×. "
                           "Chưa xuất video. Rút gọn lời đọc, nới mốc hoặc tăng tốc tối đa rồi nghe lại.")
        if factor > 1:
            stats["sped_up"] += 1
            stats["max_factor"] = max(stats["max_factor"], factor)
        elif factor < 1:
            stats["slowed"] += 1
        stats["retaken"] += took.get("takes", 1) > 1
        stats["squeezed"] += spare > 0.01
        stats["pushed"] += delay > 0
        stats["paced"] += fitted.get("paced", 0.0) > 0.05
        # dứt lời sau diễn viên bao lâu (âm = dứt sớm hơn)
        late = start + audio.size / SR - cues[last_cue].end
        placed.append({
            "cues": list(unit["cues"]), "speaker": speaker, "text": text,
            "start": round(cues[first_cue].start, 3), "end": round(cues[last_cue].end, 3),
            "at": round(start, 3), "len": round(audio.size / SR, 3), "raw": round(raw_len, 3),
            "factor": round(factor, 3), "late": round(late, 3), "over": round(max(0.0, over), 3),
            "takes": took.get("takes", 1),
        })
        prev_end, prev_speaker = start + audio.size / SR, speaker
        if over > 0.05:
            stats["overflow"] += 1
            stats["overflow_s"] += over
            stats["worst"].append({"line": label, "over_s": round(over, 2), "chars": len(text),
                                   "window_s": round(unit["end"] - unit["start"], 2), "text": text[:60]})
        pos = round(start * SR)
        end = pos + audio.size
        if end > track.size:
            track = np.pad(track, (0, end - track.size))
        # cộng dồn phòng khi hai đoạn chồng nhau
        track[pos:end] += audio * gains[u]
        stats["count"] += 1

        if on_progress:
            on_progress((u + 1) / len(units))

    if units and stats["count"] == 0:
        raise DubError(
            "Không đọc được câu nào." + (f" Lỗi: {first_error}" if first_error else "")
        )

    off = clone_pitch_report(pitch_gaps)
    if off:
        stats["pitch_off"] = off
        if on_log:
            for speaker, d in sorted(off.items(), key=lambda kv: -abs(kv[1])):
                on_log(
                    f"⚠ Vai {speaker or '(không nhãn)'}: giọng nhân bản đọc "
                    f"{'trầm' if d < 0 else 'cao'} hơn giọng gốc {abs(d):.1f} nửa cung — dễ nghe ra người khác. "
                    "Nên chọn một giọng dựng sẵn cho vai này ở bảng vai rồi xuất lại."
                )
    if pitch_moves:
        stats["pitch_mean_shift"] = round(sum(abs(m) for m in pitch_moves) / len(pitch_moves), 2)
        if on_log:
            up = sum(1 for m in pitch_moves if m > 0)
            on_log(
                f"Chỉnh tone giọng theo thoại gốc cho {len(pitch_moves)}/{len(units)} câu "
                f"({up} câu nâng, {len(pitch_moves) - up} câu hạ; trung bình "
                f"{stats['pitch_mean_shift']:.1f} nửa cung, tối đa {PITCH_MAX_SHIFT:.0f})."
            )

    stats["worst"].sort(key=lambda w: w["over_s"], reverse=True)
    del stats["worst"][8:]

    if placed:
        lates = sorted(p["late"] for p in placed)
        stats["late"] = sum(1 for x in lates if x > LATE_REPORT)
        stats["late_median_s"] = round(lates[len(lates) // 2], 3)
        stats["late_max_s"] = round(lates[-1], 3)
        if on_log:
            on_log(
                f"Khớp thời gian với thoại gốc: {len(placed) - stats['late']}/{len(placed)} câu dứt lời trong vòng "
                f"{LATE_REPORT:g}s sau diễn viên (trung vị {stats['late_median_s'] * 1000:+.0f} ms, "
                f"trễ nhất {stats['late_max_s']:.2f}s)"
                + (f"; {stats['retaken']} câu đọc lại để chọn lượt gọn hơn" if stats["retaken"] else "")
                + (f"; {stats['pushed']} câu lùi nhẹ vì câu trước chưa dứt" if stats["pushed"] else "")
                + (f"; {stats['paced']} câu ngắt nghỉ theo nhịp của diễn viên" if stats["paced"] else "")
                + (f"; {stats['emotion']} câu lên / xuống giọng theo diễn viên" if stats["emotion"] else "")
                + "."
            )
        try:
            import json

            (workdir / "dub_timing.json").write_text(
                json.dumps({"max_speed": max_speed, "units": placed}, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    peak = float(np.max(np.abs(track))) if track.size else 0.0
    if peak > 0.99:
        track = track * (0.99 / peak)

    out = _write_wav(workdir / "dub.wav", track)
    for leftover in tmpdir.glob("*.wav"):
        leftover.unlink(missing_ok=True)
    try:
        tmpdir.rmdir()
    except OSError:
        pass
    return out, stats


# --------------------------------------------------- cân bằng âm lượng

# Mức giọng đọc muốn đạt (RMS phần có tiếng). Giọng TTS ra khoảng -17..-20 dBFS,
# còn thoại trong phim thường -10..-13 dBFS, nên phải kéo lên mới không bị lép.
VOICE_TARGET_DBFS = -16.0
# Giọng đọc cao hơn nền bao nhiêu dB LÚC ĐANG ĐỌC
VOICE_ABOVE_BG_DB = 8.0
# ...và bao nhiêu dB lúc KHÔNG ai đọc. Phải nhỏ, nếu không nền sẽ gào lên mỗi lần
# người đọc ngưng rồi tụt xuống khi đọc lại — nghe giật rất khó chịu.
VOICE_ABOVE_GAP_DB = 3.0
# Kéo/hạ giọng đọc tối đa bao nhiêu dB (đỉnh do limiter ở cuối chuỗi lo, không
# dùng đỉnh để chặn gain — track lồng tiếng luôn bị ghim đỉnh về 0.99 ở
# build_dub_track nên lấy đỉnh làm hạn mức thì gain luôn ra 0)
GAIN_LIMIT_DB = (-6.0, 12.0)
# Trần cuối cùng sau khi trộn; chừa chỗ cho aac vọt lên ~1 dB
OUT_CEILING = 0.89
# Lấy mẫu tiếng gốc bao nhiêu giây để đo (đo cả phim dài mấy tiếng thì quá lâu)
PROBE_SECONDS = 120.0


def _db(x: float) -> float:
    return 20 * math.log10(max(x, 1e-12))


def wav_levels(path: Path) -> tuple[float, float]:
    """(mức phần có tiếng, peak) của một wav — đều dBFS.

    Bỏ khoảng lặng khi tính, vì track lồng tiếng im tới 80-90% thời lượng: lấy
    RMS cả file sẽ ra một con số vô nghĩa, thấp hơn mức nghe thật cả chục dB.
    """
    import numpy as np

    samples, _ = _read_wav(path)
    data = np.abs(np.asarray(samples, dtype=np.float32).reshape(-1))
    if not data.size:
        return -99.0, -99.0
    peak = float(data.max())
    if peak <= 1e-6:
        return -99.0, -99.0
    voiced = data[data > peak * 0.02]
    if not voiced.size:
        return -99.0, _db(peak)
    return _db(float(np.sqrt((voiced.astype(np.float64) ** 2).mean()))), _db(peak)


def original_level(video: Path, duration: float = 0.0, tmpdir: Path | None = None) -> float | None:
    """Mức tiếng gốc (dBFS), lấy mẫu ~2 phút ở giữa video. None nếu không có tiếng.

    File tạm ghi vào `tmpdir` — KHÔNG ghi cạnh video nguồn, vì nguồn có thể nằm
    trên ổ chỉ-đọc hay ổ mạng; ghi lỗi thì cả bước cân âm lượng bị bỏ im lặng.
    """
    video = Path(video)
    start = max(0.0, (duration - PROBE_SECONDS) / 2) if duration > PROBE_SECONDS else 0.0
    probe = Path(tmpdir or video.parent) / f".probe_{video.stem[:20]}.wav"
    try:
        subprocess.run(
            [
                media.ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-ss", f"{start:.2f}", "-t", f"{PROBE_SECONDS:.0f}", "-i", str(video.resolve()),
                "-vn", "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", str(probe),
            ],
            check=True, capture_output=True,
            creationflags=(0x08000000 if sys.platform == "win32" else 0),
        )
        level, _ = wav_levels(probe)
    except Exception:
        return None
    finally:
        probe.unlink(missing_ok=True)
    return None if level <= -90 else level


def balance(
    dub_wav: Path,
    video: Path,
    original_volume: float,
    duration: float = 0.0,
    boost: float = 1.0,
    duck: bool = True,
    keep_original: bool = True,
    tmpdir: Path | None = None,
    on_log=None,
    bg_source: Path | None = None,
) -> tuple[float, float, float]:
    """Tính (dub_volume, mức nền, độ né) từ số đo thật.

    `bg_source`: đo mức nền từ file này (nền đã tách giọng) thay vì từ tiếng của video.

    Trả về:
        dub_volume  -- hệ số nhân cho giọng đọc
        bg_volume   -- mức tiếng gốc: lúc KHÔNG ai đọc nếu bật ducking, còn tắt
                       ducking thì là mức đều suốt cả video
        duck_db     -- ducking hụp thêm bao nhiêu dB lúc có người đọc (0 nếu tắt)

    Hai điều dễ làm sai, đã tránh:

    * KHÔNG lấy đỉnh làm hạn mức cho gain. `build_dub_track` ghim đỉnh track về
      0.99, nên đỉnh gần như luôn ~-0.1 dBFS; lấy nó làm trần thì gain luôn ra 0
      và giọng vĩnh viễn ở mức thô. Đỉnh do limiter ở cuối chuỗi mux lo.
    * Mức nền tính theo ĐÚNG nhánh filter sẽ chạy. Bật ducking thì nền có hai
      mức (lúc nghỉ / lúc đọc) và phải đặt mức lúc nghỉ **thấp hơn giọng** —
      nếu để nền chạy 100% ở đoạn nghỉ thì phim gào lên rồi tụt xuống mỗi lần
      người đọc ngưng, đó mới là cái nghe khó chịu nhất.
    """
    voice, peak = wav_levels(dub_wav)
    if voice <= -90:
        if on_log:
            on_log("Track lồng tiếng gần như không có tiếng — bỏ qua bước cân âm lượng.")
        return boost, original_volume, 0.0

    # 1. chuẩn hoá giọng đọc về mức mong muốn
    want = VOICE_TARGET_DBFS - voice
    lo, hi = GAIN_LIMIT_DB
    gain_db = max(lo, min(want, hi))
    voice_after = voice + gain_db

    if on_log:
        how = f"{gain_db:+.1f} dB" if abs(gain_db) > 0.05 else "không đổi"
        on_log(
            f"Cân âm lượng — giọng đọc thô {voice:.1f} dBFS (đỉnh {peak:.1f}) → {how} "
            f"→ {voice_after:.1f} dBFS."
        )

    if not keep_original or original_volume <= 0.001:
        if on_log:
            on_log("  Không giữ tiếng gốc — chỉ còn giọng đọc.")
        return 10 ** (gain_db / 20) * boost, 0.0, 0.0

    src = original_level(bg_source or video, duration, tmpdir=tmpdir)
    if src is None:
        if on_log:
            on_log("  Không đo được tiếng gốc (video im, hoặc không đọc được) — giữ nền như bạn đặt.")
        return 10 ** (gain_db / 20) * boost, original_volume, 0.0

    if duck:
        # Nền lúc nghỉ đặt thấp hơn giọng VOICE_ABOVE_GAP_DB, còn lúc đọc thì
        # hụp thêm cho đủ VOICE_ABOVE_BG_DB. Chênh nhau ít nên không bị bơm.
        #
        # `original_volume` là TRẦN do người dùng đặt: tool chỉ được hạ xuống,
        # không được tự nâng lên — nâng lên thì thanh trượt thành vô nghĩa.
        gap_db = (voice_after - VOICE_ABOVE_GAP_DB) - src
        want_bg = 10 ** (max(-30.0, min(0.0, gap_db)) / 20)
        bg_volume = max(0.02, min(original_volume, want_bg))
        duck_db = VOICE_ABOVE_BG_DB - VOICE_ABOVE_GAP_DB
        if on_log:
            rest = src + _db(bg_volume)
            on_log(
                f"  Tiếng gốc {src:.1f} dBFS → nền {bg_volume * 100:.0f}% = {rest:.1f} dBFS "
                f"lúc không ai đọc (thấp hơn giọng {voice_after - rest:.1f} dB), "
                f"hụp thêm {duck_db:.0f} dB lúc đang đọc."
            )
    else:
        bg_volume = original_volume
        short = max(0.0, (src + _db(bg_volume) + VOICE_ABOVE_BG_DB) - voice_after)
        if short > 0.05:
            bg_volume = max(0.0, bg_volume * 10 ** (-short / 20))
        duck_db = 0.0
        if on_log:
            rest = src + _db(bg_volume)
            on_log(
                f"  Tiếng gốc {src:.1f} dBFS → nền giảm đều còn {bg_volume * 100:.0f}% "
                f"= {rest:.1f} dBFS"
                + (f" (hạ thêm {short:.1f} dB)" if short > 0.05 else "")
                + f", giọng hơn nền {voice_after - rest:.1f} dB."
            )

    if boost > 1.001 and on_log:
        on_log(f"  Bạn kéo giọng đọc lên {boost * 100:.0f}% — limiter ở cuối sẽ chặn vỡ tiếng.")
    return 10 ** (gain_db / 20) * boost, bg_volume, duck_db


_filters_cache: set[str] | None = None


def _has_filter(name: str) -> bool:
    global _filters_cache
    if _filters_cache is None:
        try:
            out = subprocess.run(
                [media.ffmpeg_exe(), "-hide_banner", "-filters"],
                capture_output=True, text=True, errors="ignore",
                creationflags=(0x08000000 if sys.platform == "win32" else 0),
            ).stdout
        except Exception:
            out = ""
        _filters_cache = {
            line.split()[1] for line in out.splitlines()
            if len(line.split()) > 2 and line.startswith(" ")
        }
    return name in _filters_cache


def has_ducking() -> bool:
    """ffmpeg hiện tại có `sidechaincompress` để né tiếng gốc theo giọng đọc không."""
    return _has_filter("sidechaincompress")


AFMT = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"


def _limiter() -> str:
    """Chặn vỡ tiếng ở cuối chuỗi. amix dùng normalize=0 nên cộng thẳng, tổng
    giọng + nền có thể vượt full scale rồi bị bộ mã hoá aac chặt cứng -> nghe rè."""
    if _has_filter("alimiter"):
        return f"alimiter=limit={OUT_CEILING:.3f}"
    if _has_filter("acompressor"):
        return f"acompressor=threshold={OUT_CEILING:.3f}:ratio=20:attack=1:release=60:makeup=1"
    return f"volume={OUT_CEILING:.3f}"


def _duck_filter(bg_volume: float, duck_db: float, voice_dbfs: float, dub_volume: float,
                 bg_in: str = "[0:a]") -> str:
    """Né tiếng gốc theo giọng đọc, dùng chính giọng làm tín hiệu điều khiển.

    `bg_volume` là mức nền lúc KHÔNG ai đọc — phải có, nếu thiếu thì tiếng gốc
    chạy 100% ở mọi khoảng nghỉ và gào lên mỗi lần người đọc ngưng.
    `duck_db` là hụp thêm bao nhiêu dB lúc đang đọc.
    """
    thr_db = -30.0
    thr = 10 ** (thr_db / 20)
    # aformat mono -> stereo chia đều 2 kênh, mỗi kênh thấp hơn 3 dB
    key_db = voice_dbfs + _db(dub_volume) - 3.0
    excess = max(6.0, key_db - thr_db)          # key cao hơn ngưỡng bao nhiêu dB
    depth = max(0.0, min(duck_db, excess - 3.0))
    ratio = 1.0 if depth <= 0.01 else max(1.5, min(8.0, 1 / (1 - depth / excess)))
    return (
        f"[1:a]volume={dub_volume:.3f},{AFMT},asplit=2[vomix][vokey];"
        f"{bg_in}volume={bg_volume:.4f},{AFMT}[bg];"
        f"[bg][vokey]sidechaincompress="
        f"threshold={thr:.5f}:ratio={ratio:.2f}:attack=20:release=700:makeup=1:level_sc=1[bgduck];"
        f"[bgduck][vomix]amix=inputs=2:duration=longest:dropout_transition=0:normalize=0[mix];"
        f"[mix]{_limiter()}[aout]"
    )


def mux_dub(
    video: Path,
    dub_wav: Path,
    out_path: Path,
    original_volume: float = 0.12,
    dub_volume: float = 1.0,
    keep_original: bool = True,
    duck: bool = True,
    duck_db: float = 0.0,
    voice_dbfs: float = -18.0,
    duration: float = 0.0,
    on_log=None,
    on_progress=None,
    bg_wav: Path | None = None,
) -> Path:
    """Ghép track lồng tiếng vào video.

    `bg_wav`: dùng file này làm nền thay cho tiếng của video (nền đã TÁCH giọng gốc,
    xem separate.py) — khi đó tiếng gốc trong video bị bỏ hẳn, chỉ còn nhạc / tiếng động + giọng mới.

    keep_original=False  -> thay hẳn tiếng gốc
    keep_original=True   -> giữ tiếng gốc ở `original_volume`, và:
        duck=True  hụp thêm `duck_db` dB lúc người đọc đang nói, đoạn không ai
                   đọc vẫn nghe nguyên nhạc/tiếng động ở mức `original_volume`
        duck=False giảm đều suốt cả video

    Chuỗi nào cũng kết bằng limiter — amix cộng thẳng (normalize=0) nên tổng
    giọng + nền có thể vượt full scale.
    """
    video = Path(video).resolve()
    dub_wav = Path(dub_wav).resolve()
    out_path = Path(out_path)

    # Video không có track tiếng thì không có [0:a] mà trộn — ffmpeg sẽ báo lỗi.
    # Ca này có thật: chế độ "đã có .srt/.vtt" cho phép video im lặng.
    if keep_original and bg_wav is None:
        try:
            keep_original = bool(media.probe(video).get("has_audio"))
        except Exception:
            pass
    bg_in = "[2:a]" if bg_wav is not None else "[0:a]"
    extra_in = ["-i", str(Path(bg_wav).resolve())] if bg_wav is not None else []

    if keep_original and original_volume > 0.001:
        if duck and duck_db > 0.01 and has_ducking():
            filt = _duck_filter(original_volume, duck_db, voice_dbfs, dub_volume, bg_in)
            mode = f"né theo giọng đọc (hụp {duck_db:.0f} dB)"
        else:
            # aformat cả hai phía: dub.wav là mono 48k, phim có thể 5.1 / 44.1k
            filt = (
                f"{bg_in}volume={original_volume:.4f},{AFMT}[bg];"
                f"[1:a]volume={dub_volume:.3f},{AFMT}[vo];"
                f"[bg][vo]amix=inputs=2:duration=longest:dropout_transition=0:normalize=0[mix];"
                f"[mix]{_limiter()}[aout]"
            )
            mode = "giảm đều cả video"
        if bg_wav is not None:
            mode = "nền đã tách giọng gốc, " + mode
        args = [
            "-i", str(video), "-i", str(dub_wav), *extra_in,
            "-filter_complex", filt,
            "-map", "0:v", "-map", "[aout]",
        ]
    else:
        mode = "thay hẳn tiếng gốc"
        args = [
            "-i", str(video), "-i", str(dub_wav),
            "-filter_complex",
            f"[1:a]volume={dub_volume:.3f},{AFMT}[mix];[mix]{_limiter()}[aout]",
            "-map", "0:v", "-map", "[aout]",
        ]

    args += [
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-shortest", "-movflags", "+faststart",
        str(out_path.resolve()),
    ]
    if on_log:
        on_log(f"Trộn tiếng: {mode}, chặn vỡ tiếng bằng `{_limiter().split('=')[0]}`.")
    media.run_ffmpeg_progress(args, duration, on_progress)
    return out_path


def preview(text: str, voice: str = "", style: str = "tu_nhien", out_path: Path | None = None) -> Path:
    """Đọc thử một câu để nghe giọng."""
    engine = get_engine()
    kwargs = {"style": style}
    if voice:
        kwargs["voice"] = casting.split_voice(voice)[0]
    with _infer_lock:
        audio = engine.infer(_clean_for_tts(text) or "Xin chào, đây là giọng đọc thử.", **kwargs)
    shift = casting.variant_semitones(voice)
    if shift:  # giọng trẻ em / cao tuổi: nghe thử đúng như lúc lồng tiếng
        import numpy as np

        audio = _age_voice(np.asarray(audio, dtype=np.float32).reshape(-1), shift)
    out_path = out_path or Path("preview.wav")
    return _write_wav(out_path, audio)
