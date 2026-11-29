"""Cảm xúc của giọng lồng: câu lồng lên / xuống giọng theo diễn viên, quanh giọng thường của chính vai đó.

Đo trên clip thật trước khi có phần này: câu lồng chỉ lên xuống ~1 nửa cung giữa các câu, diễn viên
2–8 nửa cung, và hai thứ không liên quan gì nhau — diễn viên giận hay buồn thì giọng lồng vẫn một tầm.
"""

from __future__ import annotations

import wave

import numpy as np
import pytest

from backend.core import dubbing, jobs, pipeline
from backend.core.dubbing import SR
from backend.core.jobs import Step
from backend.core.subtitles import Cue


def giong(hz: float, seconds: float, sr: int = 16000, amp: float = 0.3) -> np.ndarray:
    t = np.arange(int(seconds * sr)) / sr
    x = sum(np.sin(2 * np.pi * hz * k * t) / k for k in (1, 2, 3))
    return (amp * x / 1.8).astype(np.float32)


def ghi(path, samples, sr: int = 16000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return path


def c(start, end, text, speaker="S1"):
    return Cue(start=start, end=end, text=text, text2=text, speaker=speaker)


# Vai S1 nói thường ở 150 Hz. Dòng 3 lên giọng (200 Hz), dòng 5 hạ giọng (120 Hz),
# dòng 6 quát lên hẳn một quãng tám (300 Hz), dòng 7 chỉ nhích nhẹ (158 Hz).
HZ = [150.0, 150.0, 200.0, 150.0, 120.0, 300.0, 158.0]


@pytest.fixture
def goc(tmp_path):
    audio = np.concatenate([np.concatenate([giong(f, 2.0), np.zeros(16000, dtype=np.float32)]) for f in HZ])
    wav = ghi(tmp_path / "vocals.wav", audio)
    cues = [c(i * 3.0, i * 3.0 + 2.0, f"Câu thoại số {i + 1} của vai này.") for i in range(len(HZ))]
    dubbing._emotion_bases.clear()
    return wav, cues


def don_vi(cues, i):
    return {"cues": [i], "start": cues[i].start, "end": cues[i].end, "text": cues[i].text2, "speaker": cues[i].speaker}


def test_tam_giong_thuong_cua_vai_la_trung_vi_cac_dong(goc):
    wav, cues = goc
    assert dubbing.emotion_baselines(wav, cues)["S1"] == pytest.approx(150.0, rel=0.02)


def test_cau_len_giong_thi_nang_cau_ha_giong_thi_ha_co_chan(goc):
    wav, cues = goc
    up = dubbing.emotion_move(wav, cues, don_vi(cues, 2))
    assert up == pytest.approx(0.4 * 12 * np.log2(200 / 150), abs=0.15), "theo 40 % độ lệch của câu gốc"
    assert dubbing.emotion_move(wav, cues, don_vi(cues, 4)) == dubbing.EMOTION_RANGE[0], "hạ quá biên thì chặn ở biên"


def test_cau_noi_binh_thuong_va_so_do_dang_ngo_thi_de_yen(goc):
    wav, cues = goc
    assert dubbing.emotion_move(wav, cues, don_vi(cues, 0)) == 0.0
    assert dubbing.emotion_move(wav, cues, don_vi(cues, 6)) == 0.0, "nhích dưới ngưỡng thì khỏi xử lý"
    assert dubbing.emotion_move(None, cues, don_vi(cues, 2)) == 0.0


def test_cau_quat_len_ca_quang_tam_van_duoc_len_giong_o_muc_tran(goc):
    """Ca thật (cổ trang): 22 câu nam chính quát cao hơn giọng thường 10–19 nửa cung — từng bị coi là
    đo nhầm nên đúng những câu cảm xúc nhất lại đều đều."""
    wav, cues = goc
    assert dubbing.emotion_move(wav, cues, don_vi(cues, 5)) == dubbing.EMOTION_RANGE[1]


def test_vai_qua_it_cau_thi_khong_biet_giong_thuong_nen_khong_chinh(goc):
    wav, cues = goc
    cues[2].speaker = cues[4].speaker = "S2"
    assert "S2" not in dubbing.emotion_baselines(wav, cues)
    assert dubbing.emotion_move(wav, cues, don_vi(cues, 2)) == 0.0


def test_phu_de_bi_dich_chuyen_thi_van_do_dung_cho_trong_tieng_goc(goc):
    wav, cues = goc
    shifted = [c(k.start + 2.0, k.end + 2.0, k.text2) for k in cues]
    assert dubbing.emotion_move(wav, shifted, don_vi(shifted, 2), offset=2.0) == pytest.approx(
        dubbing.emotion_move(wav, cues, don_vi(cues, 2)), abs=0.05)


class Doc:
    def infer(self, text, **kw):
        return giong(180.0, 1.6, sr=SR)


@pytest.fixture
def may(monkeypatch):
    moves = []
    monkeypatch.setattr(dubbing, "get_engine", Doc)
    monkeypatch.setattr(dubbing, "_pitch_shift",
                        lambda audio, semis, tmp, tag, formant=True: moves.append((round(semis, 2), formant)) or audio)
    monkeypatch.setattr(dubbing, "_time_stretch", lambda samples, factor, tmp, tag: samples)
    return moves


def test_long_tieng_len_xuong_giong_theo_dien_vien(goc, may, tmp_path):
    wav, cues = goc
    logs = []
    _, stats = dubbing.build_dub_track(cues, 22.0, tmp_path, voice="A", on_log=logs.append, emotion_from=wav)
    assert stats["emotion"] == 3 and stats["count"] == len(cues)
    assert [m for m, _ in may] == [pytest.approx(1.99, abs=0.15), dubbing.EMOTION_RANGE[0], dubbing.EMOTION_RANGE[1]]
    assert all(formant for _, formant in may), "giữ formant: vẫn là giọng ấy, chỉ lên / xuống giọng"
    assert any("lên / xuống giọng theo diễn viên" in line for line in logs)


def test_khong_co_giong_goc_sach_nhac_thi_khong_dung_toi_cao_do(goc, may, tmp_path):
    _, cues = goc
    _, stats = dubbing.build_dub_track(cues, 22.0, tmp_path, voice="A")
    assert stats["emotion"] == 0 and may == []


class BanThu:
    """Kho bản thu nghe thử tối thiểu."""

    def __init__(self):
        self.saved = None

    def key(self, unit, voice, style):
        return "k"

    def read(self, key):
        return self.saved

    def remember(self, key, raw):
        self.saved = np.asarray(raw, dtype=np.float32)
        return self.saved

    def record_fit(self, *a):
        pass


def test_nghe_thu_cung_len_xuong_giong_nhu_luc_xuat_va_khong_luu_vao_ban_thu(goc, may, tmp_path):
    wav, cues = goc
    takes = BanThu()
    dubbing.audition_unit(cues, don_vi(cues, 2), "A", "tu_nhien", 1.5, tmp_path, 22.0, takes, lambda: None,
                          emotion_from=wav)
    assert [m for m, _ in may] == [pytest.approx(1.99, abs=0.15)]
    assert np.array_equal(takes.saved, dubbing._trim_silence(giong(180.0, 1.6, sr=SR))[0]), \
        "bản thu giữ nguyên giọng đọc gốc; cao độ chỉnh lúc phát, để lần xuất chỉnh lại y hệt"
    dubbing.audition_unit(cues, don_vi(cues, 2), "A", "tu_nhien", 1.5, tmp_path, 22.0, takes, lambda: None,
                          emotion_from=wav)
    assert len(may) == 2, "nghe lại bản thu cũ vẫn được chỉnh như lần đầu"


# ------------------------------------------------------------ nhận vai trên giọng đã tách nhạc


def _nhan_vai(monkeypatch, tmp_path, cfg, tach):
    seen = {}
    (tmp_path / "audio.wav").write_bytes(b"x")
    monkeypatch.setattr(pipeline.separate, "available", lambda: (True, ""))
    monkeypatch.setattr(pipeline.separate, "split_vocals", tach)
    monkeypatch.setattr(pipeline.voiceprint, "identify",
                        lambda wav, cues, **kw: (seen.setdefault("wav", wav), ([], "pitch"))[1])
    monkeypatch.setattr(pipeline.characters, "sync", lambda *a, **k: None)
    job = jobs.Job("nhan-vai", "analyze", steps=[Step("gender", "Tách giọng nam / nữ")])
    pipeline._run_gender(job, cfg, tmp_path / "phim.mp4", tmp_path, [Cue(0, 1, "a")], [])
    return seen["wav"], job


def test_nhan_vai_tren_giong_da_tach_nhac(monkeypatch, tmp_path):
    """Nhạc nền đổi giữa hai cảnh làm một người bị nghe thành hai vai — một nhân vật, hai giọng."""
    wav, job = _nhan_vai(monkeypatch, tmp_path, {}, lambda video, workdir, **kw: (workdir / "vocals.wav", workdir / "no_vocals.wav"))
    assert wav == tmp_path / "vocals.wav"
    assert any("trước khi nhận vai" in line for line in job.logs)


def test_tat_hoac_tach_hong_thi_nhan_vai_tren_tieng_goc(monkeypatch, tmp_path):
    wav, _ = _nhan_vai(monkeypatch, tmp_path, {"voice_clean": False}, lambda *a, **k: pytest.fail("đã tắt thì không tách"))
    assert wav == tmp_path / "audio.wav"

    def hong(video, workdir, **kw):
        raise RuntimeError("hết bộ nhớ")

    wav, job = _nhan_vai(monkeypatch, tmp_path, {}, hong)
    assert wav == tmp_path / "audio.wav" and any("nhận vai trên tiếng gốc" in line for line in job.logs)
