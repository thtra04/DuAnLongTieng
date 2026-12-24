"""Kiểm thử phần đo độ phủ của nhận dạng lời thoại.

Whisper có thể bỏ sót cả đoạn dài **mà không báo lỗi**. Mấy hàm đo dưới đây là
thứ duy nhất phát hiện ra chuyện đó, nên chúng phải đúng.
"""

from __future__ import annotations

import pytest

from backend.core.asr import (
    GAP_RESCAN,
    _collect,
    _is_cuda_failure,
    coverage,
    find_gaps,
    looks_like_speech,
    voiced_time,
)


def seg(start, end, text="chữ", **kw):
    return {"start": start, "end": end, "text": text, **kw}


def rescan_seg(text="Xin chào", no_speech=0.2, logprob=-0.5, compression=1.4):
    return {"start": 0, "end": 1, "text": text, "no_speech_prob": no_speech,
            "avg_logprob": logprob, "compression_ratio": compression}


# ------------------------------------------- giữ/bỏ đoạn quét bù


def test_giu_thoai_that_ro_rang():
    assert looks_like_speech(rescan_seg())


def test_giu_loi_hat_de_nhac_du_no_speech_cao():
    """Đo thật: lời hát "我愛你" trên nhạc to bị chấm no_speech 0,84 nhưng là tiếng thật.

    Mất đoạn này thì khán giả nghe tiếng gốc chưa dịch — đúng lỗi 'chỗ dịch chỗ mất'.
    """
    assert looks_like_speech(rescan_seg(no_speech=0.84, logprob=-1.1))


def test_bo_van_ban_lap_vi_la_whisper_bia():
    """Lời bịa trên nhạc lặp đi lặp lại nên tỉ lệ nén cao — chặn ở đây."""
    assert not looks_like_speech(rescan_seg(text="啦啦啦啦啦啦啦啦", compression=3.5))


def test_bo_doan_do_tin_qua_thap():
    assert not looks_like_speech(rescan_seg(logprob=-2.0))


@pytest.mark.parametrize("text", [
    "字幕by索兰娅",
    "請不吝點贊訂閱轉發打賞支持明鏡與點點欄目",
    "谢谢观看",
    "Subtitles by the Amara.org community",
])
def test_bo_cau_ghi_cong_va_keu_goi_dang_ky(text):
    """Whisper bịa mấy câu này trên nhạc dù độ tin cao — thoại phim không có."""
    assert not looks_like_speech(rescan_seg(text=text, no_speech=0.2, logprob=-0.3))


def test_thoai_that_khong_bi_chan_nham():
    for text in ("我愛你", "我是独眼巨人", "我们获胜了", "Tôi yêu bạn"):
        assert looks_like_speech(rescan_seg(text=text)), text


def test_bo_doan_rong():
    assert not looks_like_speech(rescan_seg(text="   "))


def test_bo_khi_gan_chac_la_khong_co_tieng():
    assert not looks_like_speech(rescan_seg(no_speech=0.95))


def test_nguong_quet_bu_bat_duoc_khoang_ngan():
    """Từng để 20s nên đoạn thoại 4–13s lọt lưới; nay phải bắt được khoảng ~4s."""
    assert GAP_RESCAN <= 4.0
    assert find_gaps([seg(0, 10), seg(14, 20)], 20) == [(10, 14)]


# -------------------------------------------------------- thời gian có lời


def test_cong_don_cac_doan_roi():
    assert voiced_time([seg(0, 2), seg(5, 8)]) == 5.0


def test_gop_doan_chong_lan_khong_dem_hai_lan():
    assert voiced_time([seg(0, 5), seg(3, 8)]) == 8.0


def test_gop_doan_lien_ke_sat_nhau():
    assert voiced_time([seg(0, 5), seg(5.005, 8)]) == pytest.approx(8.0)


def test_doan_nam_gon_trong_doan_khac():
    assert voiced_time([seg(0, 10), seg(2, 4)]) == 10.0


def test_khong_phu_thuoc_thu_tu_dau_vao():
    assert voiced_time([seg(5, 8), seg(0, 2)]) == voiced_time([seg(0, 2), seg(5, 8)])


def test_danh_sach_rong():
    assert voiced_time([]) == 0.0


# ------------------------------------------------------------- độ phủ


def test_phu_tinh_theo_moc_ket_thuc_xa_nhat():
    assert coverage([seg(0, 30)], 100) == 0.3


def test_phu_khong_vuot_qua_mot():
    assert coverage([seg(0, 200)], 100) == 1.0


def test_khong_co_doan_nao_thi_phu_bang_khong():
    assert coverage([], 100) == 0.0


def test_khong_biet_thoi_luong_thi_phu_bang_khong():
    assert coverage([seg(0, 30)], 0) == 0.0


def test_phu_thap_la_dau_hieu_bo_sot():
    """Ca thật: video 9 tiếng nhưng chỉ ra phụ đề vài chục giây đầu."""
    assert coverage([seg(0, 40)], 33000) < 0.01


# ------------------------------------------------------- khoảng trống


def test_tim_khoang_trong_o_giua():
    assert find_gaps([seg(0, 10), seg(60, 70)], 70, min_gap=20) == [(10, 60)]


def test_tim_khoang_trong_o_dau():
    assert find_gaps([seg(30, 40)], 40, min_gap=20) == [(0, 30)]


def test_tim_khoang_trong_o_duoi():
    assert find_gaps([seg(0, 10)], 100, min_gap=20) == [(10, 100)]


def test_bo_qua_khoang_trong_ngan():
    assert find_gaps([seg(0, 10), seg(15, 20)], 20, min_gap=20) == []


def test_khong_co_doan_nao_thi_ca_video_la_khoang_trong():
    assert find_gaps([], 100, min_gap=20) == [(0, 100)]


def test_khoang_trong_khong_bi_lech_vi_doan_chong_lan():
    """Đoạn sau kết thúc sớm hơn đoạn trước — không được sinh khoảng trống ảo."""
    assert find_gaps([seg(0, 50), seg(10, 20)], 60, min_gap=20) == []


def test_video_phu_kin_thi_khong_co_khoang_trong():
    assert find_gaps([seg(0, 100)], 100, min_gap=20) == []


# ------------------------------------------------------- lỗi CUDA


@pytest.mark.parametrize(
    "msg",
    [
        "Library cublas64_12.dll is not found",
        "cuDNN error: CUDNN_STATUS_NOT_INITIALIZED",
        "CUDA out of memory",
        "libcudart.so.12: cannot open shared object file",
        "no GPU detected",
    ],
)
def test_nhan_ra_loi_cuda_de_roi_ve_cpu(msg):
    assert _is_cuda_failure(Exception(msg)) is True


@pytest.mark.parametrize("msg", ["file not found", "invalid audio format", "permission denied"])
def test_loi_thuong_khong_bi_nham_la_loi_cuda(msg):
    assert _is_cuda_failure(Exception(msg)) is False


# ----------------------------------------------- đổi segment thành dict


class SegGia:
    def __init__(self, start, end, text, words=None, no_speech_prob=0.1, avg_logprob=-0.5):
        self.start, self.end, self.text = start, end, text
        self.words = words
        self.no_speech_prob = no_speech_prob
        self.avg_logprob = avg_logprob


class TuGia:
    def __init__(self, word, start, end):
        self.word, self.start, self.end = word, start, end


def test_doi_segment_thanh_dict_thuan():
    out = _collect([SegGia(0, 2, " xin chào ", [TuGia("xin", 0, 1), TuGia("chào", 1, 2)])])
    assert out[0]["start"] == 0.0 and out[0]["text"] == " xin chào "
    assert [w["word"] for w in out[0]["words"]] == ["xin", "chào"]


def test_bo_qua_tu_thieu_moc_gio():
    """faster-whisper đôi khi trả word không có start/end — giữ lại là vỡ khâu canh giờ."""
    words = [TuGia("tốt", 0, 1), TuGia("hỏng", None, None), TuGia(None, 1, 2)]
    assert len(_collect([SegGia(0, 2, "x", words)])[0]["words"]) == 1


def test_segment_khong_co_word_nao():
    assert _collect([SegGia(0, 2, "x", None)])[0]["words"] == []


def test_goi_callback_cho_tung_segment():
    thay = []
    _collect([SegGia(0, 1, "a"), SegGia(1, 2, "b")], on_seg=thay.append)
    assert len(thay) == 2


def test_giu_lai_diem_tin_cay_de_loc_khi_quet_bu():
    out = _collect([SegGia(0, 1, "x", no_speech_prob=0.9, avg_logprob=-2.0)])
    assert out[0]["no_speech_prob"] == 0.9
    assert out[0]["avg_logprob"] == -2.0


# --------------------------------- dò ngôn ngữ / câu bịa ở lượt chính (phim Thái)

from backend.core import asr  # noqa: E402


@pytest.mark.parametrize("text", ["โปรดติดตามตอนต่อไป", "โปรดติดตามต่อไป", "Thank you for watching.",
                                  "See you in the next video."])
def test_bo_cau_bia_tieng_thai_va_tieng_anh(text):
    """Đo thật (phim Thái The Rules EP5): Whisper bịa mấy câu này trên nhạc."""
    assert not looks_like_speech(rescan_seg(text=text))


def test_thoai_thai_that_khong_bi_chan():
    for text in ("วันนี้ครบสิบวันตามสัญญาแล้วนะครับ", "แม่ เป็นยังไงบ้าง"):
        assert looks_like_speech(rescan_seg(text=text)), text


def test_luot_chinh_cung_bo_cau_bia():
    notes = []
    kept = asr._drop_boilerplate([seg(0, 1, "โปรดติดตามตอนต่อไป"), seg(2, 3, "แม่")], notes)
    assert [s["text"] for s in kept] == ["แม่"]
    assert notes and "1" in notes[0]


def _wav(path, seconds):
    import wave

    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * int(seconds * 16000))
    return str(path)


class ModelDoGia:
    """Model giả: mỗi khúc trả một bảng xác suất ngôn ngữ cho sẵn."""

    def __init__(self, tables):
        self.tables, self.calls = list(tables), []

    def detect_language(self, audio=None):
        self.calls.append(len(audio))
        probs = self.tables.pop(0)
        return probs[0][0], probs[0][1], probs


def test_do_ngon_ngu_tren_khuc_co_tieng_nguoi_va_cong_xac_suat(tmp_path, monkeypatch):
    import faster_whisper.vad as vad

    # 40 s tiếng người -> 2 khúc (30 s + 10 s)
    monkeypatch.setattr(vad, "get_speech_timestamps", lambda audio, opts=None: [{"start": 0, "end": 40 * 16000}])
    model = ModelDoGia([[("th", 0.9), ("lo", 0.1)], [("th", 0.8), ("nn", 0.2)]])
    lang, prob = asr.detect_language(model, _wav(tmp_path / "a.wav", 60))
    assert lang == "th" and prob == pytest.approx(0.85)
    assert model.calls == [30 * 16000, 10 * 16000]


def test_qua_it_tieng_nguoi_thi_de_whisper_tu_do(tmp_path, monkeypatch):
    import faster_whisper.vad as vad

    monkeypatch.setattr(vad, "get_speech_timestamps", lambda audio, opts=None: [{"start": 0, "end": 16000}])
    model = ModelDoGia([])
    assert asr.detect_language(model, _wav(tmp_path / "a.wav", 10)) == (None, 0.0)
    assert model.calls == []


class InfoGia:
    def __init__(self, language="nn", duration=60.0):
        self.language, self.language_probability, self.duration = language, 0.2, duration


class WhisperGia:
    """Ghi lại ngôn ngữ mỗi lượt được giao; lượt chính có một khoảng trống dài để bị quét bù."""

    def __init__(self):
        self.langs = []

    def transcribe(self, path, **kw):
        self.langs.append(kw.get("language"))
        if kw.get("clip_timestamps"):
            return iter([SegGia(30, 31, "ขอบคุณครับ")]), InfoGia()
        segs = [SegGia(0, 2, "โปรดติดตามตอนต่อไป"), SegGia(2, 4, "แม่ เป็นยังไงบ้าง"), SegGia(50, 52, "อันนี้อากาศดีนะ")]
        return iter(segs), InfoGia()


def test_moi_luot_dung_chung_ngon_ngu_da_do(monkeypatch):
    """Trước đây lượt quét bù truyền language=None nên mỗi khúc tự dò lại trên nhạc."""
    fake = WhisperGia()
    monkeypatch.setattr(asr, "load_model", lambda *a, **k: (fake, "cpu"))
    monkeypatch.setattr(asr, "detect_language", lambda model, path: ("th", 0.98))
    logs = []
    res = asr.transcribe("khong-can-file.wav", duration=60.0, on_log=logs.append)
    assert len(fake.langs) >= 2 and set(fake.langs) == {"th"}
    assert res["language"] == "th" and res["language_probability"] == pytest.approx(0.98)
    assert "โปรดติดตามตอนต่อไป" not in [s["text"] for s in res["segments"]]
    assert any("large-v3" in m for m in logs)  # medium + tiếng Thái -> gợi ý model lớn


def test_nguoi_dung_chon_ngon_ngu_thi_khong_do_lai(monkeypatch):
    fake = WhisperGia()
    monkeypatch.setattr(asr, "load_model", lambda *a, **k: (fake, "cpu"))

    def cam_goi(*a, **k):
        raise AssertionError("không được dò khi người dùng đã chọn ngôn ngữ")

    monkeypatch.setattr(asr, "detect_language", cam_goi)
    res = asr.transcribe("x.wav", language="zh", duration=60.0)
    assert set(fake.langs) == {"zh"} and res["language"] == "zh"


def test_do_hong_thi_quay_ve_cach_cu(monkeypatch):
    fake = WhisperGia()
    monkeypatch.setattr(asr, "load_model", lambda *a, **k: (fake, "cpu"))

    def hong(*a, **k):
        raise RuntimeError("không đọc được file")

    monkeypatch.setattr(asr, "detect_language", hong)
    res = asr.transcribe("x.wav", duration=60.0)
    # lượt 1 để faster-whisper tự dò; các lượt sau dùng đúng ngôn ngữ lượt 1 báo về
    assert fake.langs[0] is None and set(fake.langs[1:]) == {"nn"}
    assert res["language"] == "nn"


class NapGia:
    """load_model giả: mỗi cỡ model một WhisperGia riêng, ghi lại lần nạp."""

    def __init__(self, device="cuda", hong=()):
        self.device, self.hong, self.models, self.calls = device, set(hong), {}, []

    def __call__(self, size="medium", device="auto", on_log=None, cpu_fallback=True):
        self.calls.append((size, device, cpu_fallback))
        if size in self.hong:
            raise RuntimeError("CUDA out of memory")
        return self.models.setdefault(size, WhisperGia()), self.device


def _tu_doi(monkeypatch, lang="th", device="cuda", co_san=True, hong=()):
    nap = NapGia(device, hong)
    monkeypatch.setattr(asr, "load_model", nap)
    monkeypatch.setattr(asr, "detect_language", lambda model, path: (lang, 0.98))
    monkeypatch.setattr(asr, "_model_on_disk", lambda size: co_san)
    logs = []
    res = asr.transcribe("x.wav", duration=60.0, on_log=logs.append)
    return nap, res, logs


def test_tieng_thai_tren_gpu_tu_doi_sang_large_v3(monkeypatch):
    monkeypatch.setitem(asr._cache, ("medium", "cuda", "float16"), object())
    nap, res, logs = _tu_doi(monkeypatch)
    assert ("large-v3", "cuda", False) in nap.calls  # không lặng lẽ rơi về CPU
    # dò ngôn ngữ bằng medium, mọi lượt nghe bằng large-v3
    assert nap.models["medium"].langs == [] and set(nap.models["large-v3"].langs) == {"th"}
    assert res["model"] == "large-v3"
    assert any("tự chuyển sang Whisper `large-v3`" in m for m in logs)
    assert not any(m.startswith("Gợi ý") for m in logs)
    assert ("medium", "cuda", "float16") not in asr._cache  # nhả VRAM của medium


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_trung_anh_tren_gpu_cung_tu_doi_sang_large_v3(monkeypatch, lang):
    # Đo thật 5 video bilibili, chỉ nghe: medium → large-v3 lỗi chữ 29,7 → 14,2 % (楚乔传),
    # 12,0 → 8,7 % (recap), 18,8 → 16,0 % WER (phim Anh) — trước đây Trung/Anh giữ medium.
    nap, res, logs = _tu_doi(monkeypatch, lang=lang)
    assert res["model"] == "large-v3" and set(nap.models["large-v3"].langs) == {lang}
    assert any("tự chuyển sang Whisper `large-v3`" in m for m in logs)


@pytest.mark.parametrize("lang", ["th", "zh"])
@pytest.mark.parametrize("kw, ly_do", [
    ({"device": "cpu"}, "CPU"),
    ({"co_san": False}, "chưa có model"),
    ({"hong": ("large-v3",)}, "Không nạp được"),
])
def test_khong_doi_duoc_thi_giu_medium_va_noi_vi_sao(monkeypatch, kw, ly_do, lang):
    nap, res, logs = _tu_doi(monkeypatch, lang=lang, **kw)
    assert res["model"] == "medium" and set(nap.models["medium"].langs) == {lang}
    goi_y = [m for m in logs if m.startswith("Gợi ý")]
    assert len(goi_y) == 1 and ly_do in goi_y[0]


def test_tat_tu_doi_hoac_tu_chon_model_khac(monkeypatch):
    monkeypatch.setattr(asr, "AUTO_UPGRADE", False)
    nap, res, _ = _tu_doi(monkeypatch)
    assert res["model"] == "medium" and [c[0] for c in nap.calls] == ["medium"]

    monkeypatch.setattr(asr, "AUTO_UPGRADE", True)
    nap = NapGia()
    monkeypatch.setattr(asr, "load_model", nap)
    res = asr.transcribe("x.wav", model_size="small", duration=60.0)
    assert res["model"] == "small" and [c[0] for c in nap.calls] == ["small"]


# ------------------------- bản đồ tiếng nói, giải mã theo khúc, nghe bù (làm lại 11/2026)
#
# Lỗi thật trên video bilibili (recap / phim bộ có nhạc nền liên tục): đoạn ra chữ, đoạn
# không. Nguyên nhân: giải mã cả file theo cửa sổ 30 s nối nhau, một cửa sổ hỏng là mất
# nguyên cửa sổ; quét bù cũ lại chỉ vá 40 chỗ đầu video. Các test dưới đây dựng "phim"
# giả: mỗi câu thoại là một mức DC dương mã hoá số thứ tự câu, nhạc là sóng vuông.

import wave  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import numpy as np  # noqa: E402

_GOC, _BUOC = 0.1, 0.002


def _ghi_phim(path, seconds, cau=(), nhac=()):
    audio = np.zeros(int(seconds * 16000), dtype=np.float32)
    for a, b, k in cau:
        audio[int(a * 16000):int(b * 16000)] = _GOC + _BUOC * k
    for a, b, co_loi in nhac:
        n = int(b * 16000) - int(a * 16000)
        audio[int(a * 16000):int(b * 16000)] = (0.06 if co_loi else 0.05) * np.where(np.arange(n) % 2, 1.0, -1.0)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes((audio * 32767).astype("<i2").tobytes())
    return str(path)


def _cac_cau(audio):
    """(đầu, cuối, số câu) của các dải mẫu dương liền nhau dài ≥ 0,15 s."""
    on = np.concatenate([[0], (audio > 0.01).astype(np.int8), [0]])
    d = np.diff(on)
    out = []
    for s, e in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)):
        if e - s >= 0.15 * 16000:
            out.append((s, e, round((float(audio[s:e].mean()) - _GOC) / _BUOC)))
    return out


def _cac_tu(text, a, b):
    """Mốc giờ từng chữ như Whisper thật: không chữ nào dài quá 1 s (chữ đầu mang cả câu)."""
    n = max(1, int(np.ceil((b - a) - 1e-9)))
    step = (b - a) / n
    return [SimpleNamespace(word=text if i == 0 else "", start=a + i * step, end=b if i == n - 1 else a + (i + 1) * step)
            for i in range(n)]


def _vad_gia(audio, opts=None, **kw):
    return [{"start": int(s), "end": int(e)} for s, e, _ in _cac_cau(audio)]


class WhisperKhuc:
    """Whisper giả nghe theo khúc: chỉ nhận mảng âm thanh, không biết khúc nằm đâu trong phim.

    `kho`: câu lượt chính (no_speech 0,9) nghe không ra; `luoi=True` thì gặp câu khó là
    "kết sớm" và bỏ luôn phần sau của khúc — đúng kiểu lỗi mốc giờ đơn của Whisper.
    `khong_bao_gio`: câu không lượt nào nghe ra.
    """

    def __init__(self, kho=(), khong_bao_gio=(), luoi=False, rac_goi_y=False):
        self.kho, self.never, self.luoi, self.rac_goi_y = set(kho), set(khong_bao_gio), luoi, rac_goi_y
        self.calls = []

    def transcribe(self, audio, **kw):
        assert isinstance(audio, np.ndarray), "phải giải mã từng khúc, không đưa cả file"
        ns = kw.get("no_speech_threshold")
        self.calls.append({"len": len(audio) / 16000, "no_speech": ns, "prompt": kw.get("initial_prompt")})
        out = []
        for s, e, k in _cac_cau(audio):
            if k in self.never:
                continue
            if ns == asr.MAIN_NO_SPEECH and k in self.kho:
                if self.luoi:
                    break
                continue
            a, b = s / 16000, e / 16000
            m = (a + b) / 2
            out.append(SimpleNamespace(
                start=a, end=b, text=f" câu {k}", no_speech_prob=0.1, avg_logprob=-0.3, compression_ratio=1.2,
                words=[SimpleNamespace(word=" câu", start=a, end=m), SimpleNamespace(word=f" {k}", start=m, end=b)]))
        hat = np.flatnonzero(audio < -0.055)
        if ns == asr.SWEEP_NO_SPEECH and len(hat):
            a, b = hat[0] / 16000, hat[-1] / 16000
            out.append(SimpleNamespace(start=a, end=b, text=" la la tình yêu", no_speech_prob=0.6,
                                       avg_logprob=-0.7, compression_ratio=1.3,
                                       words=_cac_tu(" la la tình yêu", a, b)))
        if self.rac_goi_y and not out:
            out.append(SimpleNamespace(start=0.0, end=1.0, text=" Tiêu Viêm, Huân Nhi", no_speech_prob=0.5,
                                       avg_logprob=-0.6, compression_ratio=1.1, words=[]))
        info = SimpleNamespace(language=kw.get("language") or "zh", language_probability=0.9,
                               duration=len(audio) / 16000)
        return iter(out), info


def _nghe(monkeypatch, workdir, seconds, cau=(), nhac=(), model=None, **kw):
    import faster_whisper.vad as vad

    path = _ghi_phim(workdir / "phim.wav", seconds, cau, nhac)
    model = model or WhisperKhuc()
    monkeypatch.setattr(vad, "get_speech_timestamps", _vad_gia)
    monkeypatch.setattr(asr, "load_model", lambda *a, **k: (model, "cpu"))
    logs = []
    kw.setdefault("language", "zh")
    res = asr.transcribe(path, duration=seconds, on_log=logs.append, **kw)
    return res, model, logs


def _chu(res):
    return [s["text"].strip() for s in res["segments"]]


def test_moi_khuc_giai_ma_rieng_moc_gio_tuyet_doi_va_dung_goi_y(monkeypatch, workdir):
    res, model, _ = _nghe(monkeypatch, workdir, 60, cau=[(5, 7, 1), (8, 9.5, 2), (40, 43, 3)],
                          initial_prompt="Tiêu Viêm")
    assert _chu(res) == ["câu 1", "câu 2", "câu 3"]
    assert [round(s["start"], 2) for s in res["segments"]] == [5.0, 8.0, 40.0]
    # hai câu sát nhau nghe chung một khúc, câu xa một khúc riêng; khúc im lặng không được nghe
    assert [c["no_speech"] for c in model.calls] == [asr.MAIN_NO_SPEECH] * 2
    # gợi ý từ khoá áp cho MỌI khúc (cũ: chỉ cửa sổ 30 s đầu tiên được dùng)
    assert {c["prompt"] for c in model.calls} == {"Tiêu Viêm"}
    assert res["speech_gaps"] == [] and res["speech_coverage"] == pytest.approx(1.0)
    assert res["words"][0]["seg"] == 0 and res["words"][-1]["seg"] == 2


def test_whisper_ket_som_bo_nua_khuc_thi_nghe_bu_khong_lap_cau(monkeypatch, workdir):
    """Lỗi chính: model kết sớm giữa khúc -> mất nguyên phần sau. Nghe bù kèm ngữ cảnh,
    và câu ngữ cảnh đã có (câu 1) không được chép thành dòng thứ hai."""
    res, model, logs = _nghe(monkeypatch, workdir, 40, cau=[(5, 7, 1), (7.8, 9.5, 2), (10.2, 12, 3)],
                             model=WhisperKhuc(kho={2}, luoi=True))
    assert _chu(res) == ["câu 1", "câu 2", "câu 3"]
    assert res["segments"][1]["start"] == pytest.approx(7.8, abs=0.01)
    assert any(c["no_speech"] is None for c in model.calls)
    assert any("nghe bù thêm 2" in n for n in res["notes"])


def test_nghe_bu_khong_con_gioi_han_40_cho_dau_video(monkeypatch, workdir):
    """Cũ: chỉ quét bù 40 chỗ ĐẦU video -> nửa sau phim dài mất lời mà không ai biết."""
    cau = [(10 + 12 * i, 11.5 + 12 * i, i) for i in range(80)]
    res, _, _ = _nghe(monkeypatch, workdir, 980, cau=cau, model=WhisperKhuc(kho=range(80)))
    assert _chu(res) == [f"câu {i}" for i in range(80)]
    assert res["segments"][-1]["start"] == pytest.approx(10 + 12 * 79, abs=0.01)
    assert res["speech_gaps"] == []


def test_cho_van_khong_nghe_ra_thi_bao_ve_de_kiem_tra(monkeypatch, workdir):
    res, model, logs = _nghe(monkeypatch, workdir, 40, cau=[(5, 7, 1), (20, 23, 2)],
                             model=WhisperKhuc(khong_bao_gio={2}), initial_prompt="Tiêu Viêm")
    assert _chu(res) == ["câu 1"]
    assert res["speech_gaps"] == [(20.0, 23.0)]
    assert res["speech_coverage"] == pytest.approx(2 / 5, abs=0.05)
    # đã thử thêm một lượt cửa sổ sát, bỏ gợi ý từ khoá, trước khi chịu thua
    assert [c["prompt"] for c in model.calls if c["no_speech"] is None] == ["Tiêu Viêm", None]
    assert any("chưa đọc được thêm lời" in m for m in logs)


def test_quet_phan_nhac_bat_loi_hat_ma_vad_bo_qua(monkeypatch, workdir):
    res, model, _ = _nghe(monkeypatch, workdir, 60, cau=[(2, 6, 1)], nhac=[(20, 40, True)])
    assert _chu(res) == ["câu 1", "la la tình yêu"]
    assert res["segments"][1]["start"] == pytest.approx(20.0, abs=0.01)


def test_bat_loc_vad_thi_khong_nghe_phan_nhac(monkeypatch, workdir):
    res, model, _ = _nghe(monkeypatch, workdir, 60, cau=[(2, 6, 1)], nhac=[(20, 40, True)], vad=True)
    assert _chu(res) == ["câu 1"]
    assert asr.SWEEP_NO_SPEECH not in [c["no_speech"] for c in model.calls]


def test_vad_khong_nghe_thay_ai_thi_van_nghe_ca_phan_nhac(monkeypatch, workdir):
    """Video ca nhạc: VAD bảo không có tiếng nói — vẫn phải nghe, kể cả khi bật lọc VAD."""
    res, _, _ = _nghe(monkeypatch, workdir, 60, nhac=[(5, 50, True)], vad=True)
    assert _chu(res) == ["la la tình yêu"]


def test_bo_doan_chep_lai_goi_y_tu_khoa(monkeypatch, workdir):
    res, _, _ = _nghe(monkeypatch, workdir, 30, cau=[(5, 7, 1)], initial_prompt="Tiêu Viêm, Huân Nhi",
                      model=WhisperKhuc(khong_bao_gio={1}, rac_goi_y=True))
    assert _chu(res) == []


@pytest.mark.parametrize("co_large, nap_mong", [
    (False, [("medium", "auto"), ("medium", "cpu")]),
    # có large-v3 -> tự đổi trên GPU; GPU hỏng giữa chừng thì CPU quay về đúng model đã chọn
    (True, [("medium", "auto"), ("large-v3", "cuda"), ("medium", "cpu")]),
])
def test_gpu_hong_giua_chung_thi_nghe_lai_bang_cpu(monkeypatch, workdir, co_large, nap_mong):
    import faster_whisper.vad as vad

    class GpuHong:
        def transcribe(self, audio, **kw):
            raise RuntimeError("CUDA failed with error: cublas64_12.dll not found")

    cpu = WhisperKhuc()
    calls = []

    def nap(size="medium", device="auto", on_log=None, cpu_fallback=True):
        calls.append((size, device))
        return (cpu, "cpu") if device == "cpu" else (GpuHong(), "cuda")

    monkeypatch.setattr(vad, "get_speech_timestamps", _vad_gia)
    monkeypatch.setattr(asr, "load_model", nap)
    monkeypatch.setattr(asr, "_cuda_broken", False)
    monkeypatch.setattr(asr, "_model_on_disk", lambda size: co_large)  # không phụ thuộc máy chạy test
    path = _ghi_phim(workdir / "p.wav", 30, cau=[(5, 7, 1), (15, 17, 2)])
    res = asr.transcribe(path, language="zh", duration=30)
    assert calls == nap_mong and res["device"] == "cpu" and res["model"] == "medium"
    assert _chu(res) == ["câu 1", "câu 2"]


# ------------------------------------------------------------- các hàm khoảng


def test_chia_khuc_gop_cau_gan_va_le_khong_chong_nhau():
    # khe 1 s được gộp; khe 6 s (> CHUNK_JOIN_GAP) thì sang khúc mới
    chunks = asr.plan_chunks([(1, 3), (4, 6), (12, 14)], 20)
    assert chunks == [(0.7, 6.3), (11.7, 14.3)]


def test_vung_noi_dai_duoc_chia_khuc_khong_qua_cua_so_whisper():
    chunks = asr.plan_chunks([(0, 60)], 60)
    assert len(chunks) == 3
    assert all(b - a <= asr.CHUNK_MAX + 2 * asr.CHUNK_PAD for a, b in chunks)
    assert all(chunks[i][1] <= chunks[i + 1][0] for i in range(2))


def test_cau_qua_ngan_duoc_noi_them_ngu_canh_nhung_khong_lan_sang_khuc_ben():
    (a1, b1), (a2, b2) = asr.plan_chunks([(5, 5.4), (10, 10.4)], 20)
    assert b1 - a1 == pytest.approx(asr.CHUNK_MIN, abs=0.01)
    assert b1 <= 7.7 <= a2  # không vượt điểm giữa hai câu


def test_cho_co_tieng_ma_chua_co_chu():
    segs = [{"start": 0, "end": 3, "text": "a", "words": [{"word": "a", "start": 0, "end": 3}]},
            {"start": 6, "end": 10, "text": "b", "words": [{"word": "b", "start": 6, "end": 10}]}]
    assert asr.missed_speech([(0, 10)], segs) == [(3.25, 5.75)]
    # khe giữa hai chữ ngắn hơn ngưỡng thì không tính là sót
    segs[1]["words"][0]["start"] = 3.8
    assert asr.missed_speech([(0, 10)], segs) == []


def test_ban_do_tieng_noi_noi_cau_vat_qua_ranh_khoi(monkeypatch, workdir):
    import faster_whisper.vad as vad

    monkeypatch.setattr(vad, "get_speech_timestamps", _vad_gia)
    monkeypatch.setattr(asr, "MAP_BLOCK", 10.0)
    path = _ghi_phim(workdir / "b.wav", 30, cau=[(8, 13, 1), (15, 16, 2), (25, 26, 3)])
    assert asr.speech_map(path) == [(8.0, 13.0), (15.0, 16.0), (25.0, 26.0)]
    assert asr.speech_map(path, spans=[(14, 30)]) == [(15.0, 16.0), (25.0, 26.0)]


def test_chi_giu_chu_roi_vao_cho_trong():
    seg = {"start": 9, "end": 13, "text": "x y z", "no_speech_prob": 0.1, "avg_logprob": -0.3,
           "words": [{"word": "x", "start": 9, "end": 10}, {"word": " y", "start": 10.6, "end": 11.4},
                     {"word": " z", "start": 12, "end": 13}]}
    cover = [(8, 10)]
    (got,) = asr._carve(seg, [(10.5, 11.5)], cover, [8])
    assert (got["text"], got["start"], got["end"]) == ("y", 10.6, 11.4)
    assert asr._carve(seg, [(20, 21)], cover, [8]) == []


def test_cua_so_nghe_bu_gop_cho_gan_va_chia_cho_dai():
    wins = asr._recovery_windows([(10, 11), (12, 13), (100, 150)], 200, 1.5)
    assert wins[0][:2] == [8.5, 14.5] and wins[0][2] == [(10, 11), (12, 13)]
    assert all(b - a <= asr.RECOVER_SPLIT + 3.0 + 1e-6 for a, b, _ in wins[1:])
    assert sum(len(w[2]) for w in wins[1:]) == 3


def test_echo_goi_y_chi_khi_chep_gan_het():
    assert asr._echoes_prompt("Tiêu Viêm, Huân Nhi.", "Tiêu Viêm, Huân Nhi")
    assert not asr._echoes_prompt("Tiêu Viêm", "Tiêu Viêm, Huân Nhi, Dược Lão, Nạp Lan Yên Nhiên")
    assert not asr._echoes_prompt("bất kỳ", None)


class WhisperKetSom(WhisperKhuc):
    """Cửa sổ có từ 3 câu trở lên thì chỉ đọc câu đầu rồi "kết sớm" (đo thật trên bilibili)."""

    def transcribe(self, audio, **kw):
        segs, info = super().transcribe(audio, **kw)
        segs = list(segs)
        return iter(segs[:1] if len(_cac_cau(audio)) >= 3 else segs), info


def test_khuc_ket_som_duoc_nghe_tiep_ngay_trong_khuc(monkeypatch, workdir):
    res, model, _ = _nghe(monkeypatch, workdir, 40, cau=[(2, 4, 1), (5, 7, 2), (8, 10, 3), (11, 13, 4)],
                          model=WhisperKetSom())
    assert _chu(res) == ["câu 1", "câu 2", "câu 3", "câu 4"]
    # khúc + một lượt nghe tiếp (còn 3 câu -> lại kết sớm) + lượt nữa; không cần nghe bù lẻ tẻ
    assert [c["no_speech"] for c in model.calls] == [asr.MAIN_NO_SPEECH] * 3
    assert not any("nghe bù" in n for n in res["notes"])


def _doan(a, b, text, **kw):
    return {"start": a, "end": b, "text": text, "words": [{"word": text, "start": a, "end": b}],
            "no_speech_prob": 0.1, "avg_logprob": -0.3, "compression_ratio": 1.1, **kw}


def test_noi_cau_bi_cat_ngang_o_ranh_gioi_khuc():
    out = asr._stitch([(0, 10), (10, 20)], [[_doan(1, 5, "在家里"), _doan(5.5, 9.8, "怎么看")],
                                            [_doan(10.1, 14, "都不像"), _doan(15, 17, "公主")]])
    assert [s["text"] for s in out] == ["在家里", "怎么看都不像", "公主"]
    assert (out[1]["start"], out[1]["end"]) == (5.5, 14)


@pytest.mark.parametrize("chunks, tail", [
    ([(0, 9.9), (10, 20)], "怎么看"),      # hai khúc không liền nhau: có khoảng nghỉ thật
    ([(0, 10), (10, 20)], "怎么看。"),     # câu trước đã kết thúc
])
def test_khong_noi_khi_khong_phai_cau_bi_cat(chunks, tail):
    out = asr._stitch(chunks, [[_doan(5.5, 9.8, tail)], [_doan(10.1, 14, "都不像")]])
    assert len(out) == 2


class WhisperHaiThuTieng(WhisperKhuc):
    """Câu số chẵn là tiếng Anh: ép tiếng Trung thì Whisper "dịch" bừa, độ tin thấp."""

    def detect_language(self, audio=None):
        ids = [k for _, _, k in _cac_cau(audio)]
        return ("en", 0.96, []) if ids and all(k % 2 == 0 for k in ids) else ("zh", 0.99, [])

    def transcribe(self, audio, **kw):
        segs, info = super().transcribe(audio, **kw)
        out = []
        for s in segs:
            k = int(s.text.split()[-1])
            if k % 2 == 0 and kw.get("language") == "zh":
                s.text, s.avg_logprob = " 咳咳下一步", -0.88
            elif k % 2 == 0:
                s.text = f" Are you searching {k}"
            s.words = _cac_tu(s.text, s.start, s.end)
            out.append(s)
        return iter(out), info


def test_khuc_noi_tieng_khac_duoc_nghe_dung_thu_tieng(monkeypatch, workdir):
    res, model, logs = _nghe(monkeypatch, workdir, 60, cau=[(2, 6, 1), (20, 24, 2), (40, 44, 3)],
                             model=WhisperHaiThuTieng())
    assert _chu(res) == ["câu 1", "Are you searching 2", "câu 3"]
    assert [s.get("lang") for s in res["segments"]] == [None, "en", None]
    assert res["language"] == "zh" and any("tiếng khác" in m for m in logs)


def test_ngon_ngu_nguon_la_thu_tieng_chiem_phan_lon_loi(monkeypatch, workdir):
    """Đo thật: clip anime mở đầu bằng giọng đọc tiêu đề tiếng Trung -> dò ra zh dù đa số là tiếng Nhật."""
    monkeypatch.setattr(asr, "detect_language", lambda model, path: ("zh", 0.79))
    res, _, logs = _nghe(monkeypatch, workdir, 60, cau=[(2, 4, 1), (20, 26, 2), (40, 46, 4)],
                         model=WhisperHaiThuTieng(), language=None)
    assert res["language"] == "en"
    assert [s.get("lang") for s in res["segments"]] == ["zh", None, None]
    assert any("Phần lớn lời thoại là" in m for m in logs)


def test_nguoi_dung_chon_ngon_ngu_thi_khong_doi_nguon(monkeypatch, workdir):
    res, _, _ = _nghe(monkeypatch, workdir, 60, cau=[(2, 4, 1), (20, 26, 2), (40, 46, 4)],
                      model=WhisperHaiThuTieng(), language="zh")
    assert res["language"] == "zh"


def test_khong_doi_tieng_khi_do_khong_chac(monkeypatch, workdir):
    class DoMoHo(WhisperHaiThuTieng):
        def detect_language(self, audio=None):
            return "en", 0.6, []

    res, _, _ = _nghe(monkeypatch, workdir, 60, cau=[(20, 24, 2)], model=DoMoHo())
    assert _chu(res) == ["咳咳下一步"] and "lang" not in res["segments"][0]


def test_cat_dau_chu_bi_keo_dan_giu_diem_ket_thuc():
    segs = asr._trim_stretched([{"start": 181.47, "end": 190.3, "text": "恶的", "words": [
        {"word": "恶", "start": 181.47, "end": 188.51}, {"word": "的", "start": 188.51, "end": 188.71}]}])
    assert segs[0]["words"][0] == {"word": "恶", "start": pytest.approx(187.51), "end": 188.51}
    assert segs[0]["start"] == pytest.approx(187.51) and segs[0]["words"][1]["start"] == 188.51


class WhisperKeoDan(WhisperKhuc):
    """Lượt chính: câu 1 bị "nuốt" — chữ đầu câu 2 kéo dãn ngược về tận đầu câu 1 (đo thật)."""

    def transcribe(self, audio, **kw):
        segs, info = super().transcribe(audio, **kw)
        segs = list(segs)
        if kw.get("no_speech_threshold") == asr.MAIN_NO_SPEECH and len(segs) == 2:
            first, second = segs
            second.words[0].start = second.start = first.start
            segs = [second]
        return iter(segs), info


def test_cau_bi_chu_keo_dan_che_mat_van_duoc_nghe_bu(monkeypatch, workdir):
    res, _, _ = _nghe(monkeypatch, workdir, 40, cau=[(5, 9, 1), (10, 12, 2)], model=WhisperKeoDan())
    assert _chu(res) == ["câu 1", "câu 2"]
    assert res["segments"][1]["start"] == pytest.approx(10.0, abs=0.01)


# ------------------------------------------- canh giờ phụ đề theo tiếng thật (lời dứt -> tắt)


def _cau(*tu):
    words = [{"word": w, "start": a, "end": b} for w, a, b in tu]
    return {"start": words[0]["start"], "end": words[-1]["end"], "text": "".join(w for w, _, _ in tu), "words": words}


def test_chu_cuoi_cau_keo_sang_khoang_lang_bi_cat_ve_luc_loi_dut():
    """Đo thật: "刻" kéo 64,14–65,36 s trong khi lời dứt ~64,4 s -> dòng phụ đề treo thêm 1 s."""
    s = asr.snap_words([_cau(("那", 63.78, 63.98), ("一", 63.98, 64.14), ("刻", 64.14, 65.36))], [(62.8, 64.4)])[0]
    assert s["words"][-1]["end"] == pytest.approx(64.4 + asr.SNAP_TAIL)
    assert s["end"] == pytest.approx(64.6)


def test_chu_dau_cau_keo_sang_khoang_lang_phia_truoc_bi_day_ve_luc_loi_bat_dau():
    s = asr.snap_words([_cau(("它", 59.88, 60.5), ("只", 60.5, 60.78))], [(60.3, 61.6)])[0]
    assert s["start"] == pytest.approx(60.3 - asr.SNAP_HEAD)


def test_chu_dau_cau_bam_vung_noi_cua_chinh_no_khong_phai_vung_truoc():
    """Chữ đầu câu kéo ngược qua cả một đoạn tiếng khác: bám vùng nơi chữ kết thúc."""
    s = asr.snap_words([_cau(("恶", 181.5, 188.5), ("的", 188.5, 188.7))], [(182, 187), (188.3, 190)])[0]
    assert s["start"] == pytest.approx(188.2)


def test_vad_khong_nghe_thay_thi_khong_xoa_chu_chi_chan_chu_dai_bat_thuong():
    segs = asr.snap_words([_cau(("a", 10, 10.2), ("b", 10.2, 10.4), ("c", 10.4, 12.4))], [(50, 51)])
    assert [(w["start"], w["end"]) for w in segs[0]["words"]] == [(10, 10.2), (10.2, 10.4), (10.4, 10.9)]


def test_khong_co_ban_do_thi_giu_nguyen():
    seg = _cau(("x", 1, 3))
    assert asr.snap_words([seg], [])[0]["words"][0] == {"word": "x", "start": 1, "end": 3}


class WhisperKeoDuoi(WhisperKhuc):
    """Chữ cuối mỗi câu kéo thêm 1,5 s vào khoảng lặng phía sau (đúng lỗi người dùng gặp)."""

    def transcribe(self, audio, **kw):
        segs, info = super().transcribe(audio, **kw)
        out = []
        for s in segs:
            s.words[-1].end += 1.5
            s.end += 1.5
            out.append(s)
        return iter(out), info


def test_phu_de_tat_khi_loi_dut_khong_treo_them(monkeypatch, workdir):
    res, _, _ = _nghe(monkeypatch, workdir, 40, cau=[(5, 7, 1), (15, 17, 2)], model=WhisperKeoDuoi())
    assert [round(s["end"], 2) for s in res["segments"]] == [7.0 + asr.SNAP_TAIL, 17.0 + asr.SNAP_TAIL]
    assert max(w["end"] for w in res["words"]) == pytest.approx(17.0 + asr.SNAP_TAIL)


def test_luot_chinh_bo_doan_lap_vong():
    notes = []
    kept = asr._drop_junk([seg(0, 1, "我们走吧" * 12, compression_ratio=3.1), seg(2, 3, "好")], None, notes)
    assert [s["text"] for s in kept] == ["好"] and notes


# ------------------------------------------- hồi quy sau lượt rà logic (27/11/2026)


def _doan_ro(a, b, words):
    return {"start": a, "end": b, "text": "".join(w for w, _, _ in words), "no_speech_prob": 0.1,
            "avg_logprob": -0.3, "compression_ratio": 1.1,
            "words": [{"word": w, "start": s, "end": e} for w, s, e in words]}


def test_hai_cua_so_nghe_bu_goi_nhau_khong_lap_chu(monkeypatch):
    """Chỗ trống > ~27 s bị chia nhỏ, hai cửa sổ gối nhau: chữ ở chỗ nối từng bị thêm hai lần."""
    import copy

    seg_noi = _doan_ro(9, 11, [(f"w{i}", 9 + i * 0.25, 9.25 + i * 0.25) for i in range(8)])
    monkeypatch.setattr(asr, "_decode", lambda *a, **k: ([copy.deepcopy(seg_noi)], None))
    added = asr._listen_spans(None, "x.wav", "zh", None, 30, [[0, 20, [(5, 10)]], [8, 30, [(10, 15)]]], [], None)
    got = [w["word"] for s in added for w in s["words"]]
    assert got and len(got) == len(set(got))


def test_cat_chu_bi_ngat_quang_thanh_doan_rieng():
    seg = _doan_ro(5, 9, [("L1", 5, 6), ("L2", 6.5, 7.5), ("L3", 8, 9)])
    out = asr._carve(seg, [(4, 10)], [(6.5, 7.5)], [6.5])
    assert [(s["text"], s["start"], s["end"]) for s in out] == [("L1", 5, 6), ("L3", 8, 9)]


def test_noi_cau_khi_mot_nua_khong_co_moc_chu():
    first = {"start": 5.5, "end": 9.8, "text": "怎么看", "words": []}
    asr._join(first, _doan_ro(10.1, 14, [("都不像", 10.1, 14)]))
    assert first["text"] == "怎么看都不像" and [w["word"] for w in first["words"]] == ["怎么看", "都不像"]


def test_video_chi_co_hat_van_biet_ngon_ngu(monkeypatch, workdir):
    """VAD không nghe thấy lời nói + dò ngôn ngữ thất bại -> lấy thứ tiếng nghe ra trong phần nhạc."""
    monkeypatch.setattr(asr, "detect_language", lambda model, path: (None, 0.0))
    res, _, _ = _nghe(monkeypatch, workdir, 60, nhac=[(5, 50, True)], language=None)
    assert res["language"] == "zh" and _chu(res) == ["la la tình yêu"]


def test_loi_o_buoc_nghe_tiep_khong_lam_mat_phan_da_nghe(monkeypatch, workdir):
    def hong(*a, **k):
        raise RuntimeError("đĩa đầy")

    monkeypatch.setattr(asr, "_resume", hong)
    res, _, logs = _nghe(monkeypatch, workdir, 30, cau=[(5, 7, 1), (8, 10, 2)])
    assert _chu(res) == ["câu 1", "câu 2"] and any("giữ phần đã nghe được" in m for m in logs)


@pytest.mark.parametrize("text, lang", [("哈利・波特", None), ("卡ー", None), ("ハリー", "ja"), ("사랑", "ko")])
def test_dau_cham_giua_va_gach_dai_khong_phai_kana(text, lang):
    assert asr._script_lang(text) == lang


@pytest.mark.parametrize("text", ["字幕志愿者 杨茜茜", "字幕志願者 李宗盛", "中文字幕提供", "字幕制作：某某", "字志愿 杨茜"])
def test_bo_cau_ghi_cong_phu_de_whisper_bia_tren_doan_lang(text):
    """Đo thật: large-v3 trên 3 s im lặng ra "字幕志愿者 杨茜茜"."""
    assert not looks_like_speech(rescan_seg(text=text))
    assert asr._drop_boilerplate([seg(0, 1, text), seg(2, 3, "我等不了了")], []) [0]["text"] == "我等不了了"


@pytest.mark.parametrize("text", ["ご視聴ありがとうございました", "ご聴ありがとうございました",
                                  "最後までご視聴いただきありがとうございました", "チャンネル登録よろしくお願いします",
                                  "시청해 주셔서 감사합니다", "구독과 좋아요 부탁드려요"])
def test_bo_cau_cam_on_da_xem_tieng_nhat_han_whisper_bia(text):
    """Đo thật (phim Nhật 逃げ恥, lượt quét nhạc): 2 câu "cảm ơn đã xem" bịa trên đoạn chỉ có nhạc."""
    assert asr._is_boilerplate(text)
    assert not looks_like_speech(rescan_seg(text=text))


@pytest.mark.parametrize("text", ["ありがとうございました", "ありがとうございます", "お誕生日おめでとうございます",
                                  "감사합니다", "좋아요"])
def test_loi_cam_on_that_trong_phim_khong_bi_bo(text):
    assert not asr._is_boilerplate(text)


def test_huy_giua_chung_dung_ngay_trong_vong_lap_khuc(monkeypatch, workdir):
    """Bấm Huỷ giữa lúc Whisper giải mã nhiều khúc phải dừng ngay bằng JobCancelled, không chạy hết các khúc còn lại."""
    import faster_whisper.vad as vad
    from backend.core.jobs import JobCancelled

    monkeypatch.setattr(vad, "get_speech_timestamps", _vad_gia)
    model = WhisperKhuc()
    monkeypatch.setattr(asr, "load_model", lambda size="medium", device="auto", on_log=None, **kw: (model, "cpu"))
    path = _ghi_phim(workdir / "cancel.wav", 60, cau=[(2, 4, 1), (20, 22, 2), (40, 42, 3)])

    def cancel_after_first():
        if len(model.calls) >= 1:
            raise JobCancelled()

    with pytest.raises(JobCancelled):
        asr.transcribe(path, language="zh", duration=60, cancel=cancel_after_first)
    assert len(model.calls) == 1
