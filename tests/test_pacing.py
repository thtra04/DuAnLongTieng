"""Ngắt nghỉ câu đọc theo nhịp của diễn viên.

Ca thật (độc thoại, 43 câu): diễn viên nói chậm, ngắt dài — 17 câu lồng dứt sớm hơn 0,6 s, có
câu 3 s, vì câu đọc liền một hơi còn diễn viên thì "Dường như… em cũng bất giác… âm thầm nếm trải".
"""

from __future__ import annotations

import wave

import numpy as np
import pytest

from backend.core import dubbing, dubfit, pacing
from backend.core.dubbing import SR
from backend.core.subtitles import Cue


def noi(giay: float, seed: int = 0, sr: int = SR, to: float = 0.6):
    rng = np.random.default_rng(seed)
    return ((rng.random(int(giay * sr), dtype=np.float32) - 0.5) * to).astype(np.float32)


def lang(giay: float, sr: int = SR):
    return np.zeros(int(giay * sr), dtype=np.float32)


def ghi_wav(path, samples, sr=16000, kenh=1):
    data = (np.clip(samples, -1, 1) * 32767).astype("<i2")
    if kenh == 2:
        data = np.repeat(data, 2)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(kenh)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(data.tobytes())
    return path


@pytest.fixture
def khong_silero(monkeypatch):
    """Ép dùng bộ dò năng lượng để test không phụ thuộc máy có faster-whisper hay không."""
    monkeypatch.setattr(pacing, "_silero", lambda x: None)


# ------------------------------------------------------------ dò nhịp của diễn viên


def test_gop_cho_ngung_ngan_va_bo_tieng_dong_le():
    got = pacing.tidy([(0.1, 0.8), (0.95, 1.6), (2.4, 2.45), (3.0, 4.2), (4.6, 5.4)], span=5.0)
    assert got == [(0.1, 1.6), (3.0, 4.2), (4.6, 5.0)], "ngừng 0,15 s là lấy hơi; tiếng 50 ms là tiếng động"


def test_do_duoc_cac_quang_dien_vien_noi_trong_khung_thoai(tmp_path, khong_silero):
    # phim: 10 s im, rồi diễn viên nói 1,2 s — ngừng 1,0 s — nói 0,8 s — ngừng 0,6 s — nói 1,4 s
    am = np.concatenate([lang(10, 16000), noi(1.2, 1, 16000), lang(1.0, 16000), noi(0.8, 2, 16000),
                         lang(0.6, 16000), noi(1.4, 3, 16000), lang(3, 16000)])
    wav = ghi_wav(tmp_path / "audio.wav", am)
    got = pacing.actor_segments(wav, 10.0, 15.0)
    assert [(round(a, 1), round(b, 1)) for a, b in got] == [(0.0, 1.2), (2.2, 3.0), (3.6, 5.0)]


def test_doc_duoc_wav_tan_so_khac_va_hai_kenh(tmp_path, khong_silero):
    am = np.concatenate([noi(1.0, 1, 44100), lang(1.0, 44100), noi(1.0, 2, 44100)])
    wav = ghi_wav(tmp_path / "vocals.wav", am, sr=44100, kenh=2)
    got = pacing.actor_segments(wav, 0.0, 3.0)
    assert [(round(a, 1), round(b, 1)) for a, b in got] == [(0.0, 1.0), (2.0, 3.0)]


def test_nhac_nen_lap_het_cho_nghi_thi_khong_thay_cho_ngat(tmp_path, khong_silero):
    """Bộ dò năng lượng chịu thua khi nhạc to: sai theo hướng an toàn — coi như nói liền."""
    am = np.concatenate([noi(1.2, 1, 16000), noi(1.0, 9, 16000, to=0.5), noi(0.8, 2, 16000)])
    got = pacing.actor_segments(ghi_wav(tmp_path / "audio.wav", am), 0.0, 3.0)
    assert len(got) == 1


def test_khong_co_file_hoac_khung_qua_ngan_thi_tra_rong(tmp_path):
    assert pacing.actor_segments(None, 0, 5) == []
    assert pacing.actor_segments(tmp_path / "khong_co.wav", 0, 5) == []
    assert pacing.actor_segments(ghi_wav(tmp_path / "a.wav", noi(2, 0, 16000)), 0.0, 0.4) == []


def test_chon_file_tieng_goc_giong_da_tach_nhac_truoc(tmp_path):
    a, b = tmp_path / "phan_tich", tmp_path / "lan_xuat"
    a.mkdir()
    b.mkdir()
    video = tmp_path / "phim.mp4"
    assert pacing.source([a, b], video) == video
    (b / "audio.wav").touch()
    assert pacing.source([a, b], video) == b / "audio.wav"
    (b / "vocals.wav").touch()
    (a / "audio.wav").touch()
    assert pacing.source([a, b], video) == a / "audio.wav", "theo thứ tự thư mục, bản nghe thử và bản xuất phải ra cùng file"
    (a / "vocals.wav").touch()
    assert pacing.source([a, b], video) == a / "vocals.wav"
    assert pacing.source([], None) is None


# ------------------------------------------------------------ chỗ ngắt được trong câu đọc


def tieng(giay: float, hz: float = 220.0):
    """Một 'tiếng' có nguyên âm: biên độ lên rồi xuống, không có chỗ tụt bên trong."""
    n = int(giay * SR)
    return (0.5 * np.hanning(n) ** 0.3 * np.sin(2 * np.pi * hz * np.arange(n) / SR)).astype(np.float32)


def test_tim_cho_ngat_o_quang_nghi_va_o_am_tac_giua_hai_tieng():
    # ba tiếng: giữa tiếng 1-2 là âm tắc 50 ms (không đủ dài để là quãng nghỉ), giữa 2-3 là nghỉ 0,2 s
    x = np.concatenate([tieng(0.4), lang(0.05), tieng(0.4), lang(0.2), tieng(0.4)])
    spots = dubfit.boundaries(x, SR)
    assert [round(p / SR, 2) for p, _ in spots] == pytest.approx([0.42, 0.95], abs=0.03)
    assert spots[1][1] == 1.0 and 0.5 < spots[0][1] <= 1.0


def test_tieng_ngan_lien_khong_co_cho_ngat():
    x = (0.4 * np.sin(2 * np.pi * 200 * np.arange(int(1.5 * SR)) / SR)).astype(np.float32)
    assert dubfit.boundaries(x, SR) == []


# ------------------------------------------------------------ ngắt theo nhịp diễn viên


def test_ve_sau_vao_dung_luc_ve_sau_cua_dien_vien():
    # câu đọc: vế 1 dài 1,0 s, nghỉ 0,15 s, vế 2 dài 1,0 s. Diễn viên: nói 1,5 s, ngừng 1,5 s, nói 2 s.
    a, b = noi(1.0), noi(1.0, 1)
    x = np.concatenate([a, lang(0.15), b])
    out, added = dubfit.pace_like_actor(x, SR, [(0.0, 1.5), (3.0, 5.0)], limit=5.5)
    assert added > 1.5
    runs = dubfit.pauses(out, SR)
    assert len(runs) == 1
    assert runs[0][1] / SR == pytest.approx(3.0, abs=0.12), "vế sau bắt đầu lúc diễn viên nói tiếp"
    assert np.array_equal(out[: a.size - int(0.01 * SR)], a[: a.size - int(0.01 * SR)])


def test_khong_vuot_qua_khung_cho_phep():
    x = np.concatenate([noi(1.0), lang(0.15), noi(1.0, 1)])
    out, added = dubfit.pace_like_actor(x, SR, [(0.0, 1.5), (3.0, 5.0)], limit=3.0)
    assert out.size / SR == pytest.approx(3.0, abs=0.02) and added == pytest.approx(0.85, abs=0.03)


def test_cau_doc_khong_co_cho_ngat_thi_de_nguyen():
    whole = noi(2.0)
    out, added = dubfit.pace_like_actor(whole, SR, [(0.0, 1.5), (3.0, 5.0)], limit=6.0)
    assert added == 0.0 and np.array_equal(out, whole)


def test_dien_vien_noi_lien_thi_khong_ngat():
    x = np.concatenate([noi(1.0), lang(0.15), noi(1.0, 1)])
    out, added = dubfit.pace_like_actor(x, SR, [(0.0, 5.0)], limit=6.0)
    assert added == 0.0 and out.size == x.size


def test_cho_ngat_cua_cau_doc_qua_xa_cho_dien_vien_ngung_thi_bo_qua():
    # câu đọc chỉ ngắt được ở 10 % đầu, diễn viên ngừng khi đã nói được 60 %
    x = np.concatenate([noi(0.3), lang(0.15), noi(2.5, 1)])
    _, added = dubfit.pace_like_actor(x, SR, [(0.0, 3.0), (4.0, 6.0)], limit=7.0)
    assert added == 0.0


def test_ba_ve_ba_nhip():
    x = np.concatenate([noi(0.8), lang(0.15), noi(0.8, 1), lang(0.15), noi(0.8, 2)])
    out, added = dubfit.pace_like_actor(x, SR, [(0.3, 1.5), (2.5, 3.2), (3.8, 6.0)], limit=6.2)
    starts = [b / SR for _a, b in dubfit.pauses(out, SR)]
    assert starts == pytest.approx([2.5, 3.8], abs=0.12)
    assert added == pytest.approx(out.size / SR - x.size / SR)


# ------------------------------------------------------------ nối vào lồng tiếng


def c(start, end, text, speaker="S1"):
    return Cue(start=start, end=end, text=text, text2=text, speaker=speaker)


@pytest.fixture
def stretch(monkeypatch):
    def fake(samples, factor, tmpdir, tag):
        idx = np.linspace(0, samples.size - 1, int(round(samples.size / factor)))
        return np.interp(idx, np.arange(samples.size), samples).astype(np.float32)

    monkeypatch.setattr(dubbing, "_time_stretch", fake)


def test_cau_doc_ngan_duoc_ngat_theo_dien_vien_va_khong_vuot_khung(stretch, tmp_path):
    cues = [c(10.0, 16.0, "Dường như em cũng bất giác, âm thầm nếm trải."), c(18.0, 19.0, "Câu sau.")]
    unit = dubbing.speech_units(cues)[0]
    spoken = np.concatenate([noi(1.1), lang(0.15), noi(1.1, 1)])
    asked = []

    def actor():
        asked.append(1)
        return [(0.4, 1.6), (3.6, 6.0)]

    info = {}
    audio, start, factor, over = dubbing.fit_spoken_unit(spoken, cues, unit, 1.5, tmp_path, "t", actor=actor, info=info)
    assert asked == [1] and start == 10.0 and over < 0
    assert info["paced"] > 0.8
    second = dubfit.pauses(audio, SR)[0][1] / SR
    assert second == pytest.approx(3.6, abs=0.15), "vế sau vào lúc diễn viên nói tiếp, không phải ngay sau vế đầu"
    assert audio.size / SR <= 6.0 + dubfit.GRACE_MAX


def test_cau_doc_vua_khung_thi_khong_tra_nhip(stretch, tmp_path):
    cues = [c(0.0, 2.0, "Câu vừa khung."), c(5.0, 6.0, "Câu sau.")]
    unit = dubbing.speech_units(cues)[0]
    audio, _, factor, _ = dubbing.fit_spoken_unit(noi(1.9), cues, unit, 1.5, tmp_path, "t",
                                                  actor=lambda: pytest.fail("vừa khung thì khỏi dò nhịp"))
    assert factor == 1.0 and audio.size == int(1.9 * SR)


def test_khong_do_duoc_nhip_thi_noi_quang_nghi_san_co(stretch, tmp_path):
    cues = [c(0.0, 5.0, "Quang Phục, anh biết không?"), c(8.0, 9.0, "Câu sau.")]
    unit = dubbing.speech_units(cues)[0]
    spoken = np.concatenate([noi(0.6), lang(0.25), noi(1.6, 1)])
    info = {}
    audio, *_ = dubbing.fit_spoken_unit(spoken, cues, unit, 1.5, tmp_path, "t", actor=lambda: [], info=info)
    assert info["paced"] == 0.0
    assert audio.size / SR == pytest.approx(2.45 / dubfit.MIN_TEMPO + dubfit.PAUSE_GROW_MAX, abs=0.08)


def test_long_tieng_tra_nhip_tren_tieng_goc_va_tinh_ca_do_lech_moc(monkeypatch, tmp_path, stretch, khong_silero):
    # tiếng gốc: diễn viên nói ở 10,0–11,2 và 13,0–15,8. Phụ đề bị dịch chuyển +2 s (ô "lệch mốc").
    am = np.concatenate([lang(10, 16000), noi(1.2, 1, 16000), lang(1.8, 16000), noi(2.8, 2, 16000), lang(4, 16000)])
    wav = ghi_wav(tmp_path / "audio.wav", am)

    class Engine:
        def infer(self, text, **kw):
            return np.concatenate([noi(1.0), lang(0.15), noi(1.0, 1)])

    monkeypatch.setattr(dubbing, "get_engine", Engine)
    cues = [c(12.0, 18.0, "Dường như em cũng bất giác, âm thầm nếm trải.")]
    logs = []
    _, stats = dubbing.build_dub_track(cues, 20.0, tmp_path, voice="A", on_log=logs.append,
                                       pace_from=wav, pace_offset=2.0)
    assert stats["paced"] == 1 and any("nhịp của diễn viên" in line for line in logs)
    track, _ = dubbing._read_wav(tmp_path / "dub.wav")
    part = track[int(12.0 * SR): int(18.0 * SR)]
    second = dubfit.pauses(part, SR)[0][1] / SR
    assert second == pytest.approx(3.0, abs=0.15), "13,0 s trong tiếng gốc = 15,0 s trên phụ đề đã dịch chuyển"

    _, plain = dubbing.build_dub_track(cues, 20.0, tmp_path, voice="A")
    assert plain["paced"] == 0


def test_dien_vien_mo_loi_tre_thi_cau_doc_cung_vao_tre():
    """Ca thật: mốc phụ đề ôm 1,8 s lặng phía trước; câu đọc vào ngay nên dứt trước cả khi diễn viên nói xong."""
    whole = noi(1.2)
    out, added = dubfit.pace_like_actor(whole, SR, [(1.8, 3.0)], limit=3.3)
    assert added == pytest.approx(1.75, abs=0.01)
    assert not out[: int(1.74 * SR)].any() and np.array_equal(out[-whole.size:], whole)


def test_vao_tre_khong_day_cau_doc_qua_khung():
    whole = noi(1.2)
    out, added = dubfit.pace_like_actor(whole, SR, [(1.8, 3.0)], limit=2.0)
    assert out.size / SR == pytest.approx(2.0, abs=0.01) and added == pytest.approx(0.8, abs=0.01)


def test_mo_loi_gan_dung_moc_thi_khong_lui():
    whole = noi(1.2)
    out, added = dubfit.pace_like_actor(whole, SR, [(0.2, 3.0)], limit=3.3)
    assert added == 0.0 and out.size == whole.size


def test_vua_vao_tre_vua_ngat_giua_cau():
    x2 = np.concatenate([noi(0.8), lang(0.15), noi(0.8, 1)])
    out, added = dubfit.pace_like_actor(x2, SR, [(1.0, 2.0), (3.5, 5.0)], limit=5.2)
    assert not out[: int(0.94 * SR)].any()
    assert dubfit.pauses(out, SR)[0][1] / SR == pytest.approx(3.5, abs=0.12)
    assert added == pytest.approx(out.size / SR - x2.size / SR)


def test_cau_rat_ngan_van_lui_vao_theo_dien_vien():
    """Ca thật (phim Nhật): "Vâng." dài 0,33 s trong khung 1,34 s mà diễn viên tới 0,86 s mới nói."""
    short = noi(0.33)
    out, added = dubfit.pace_like_actor(short, SR, [(0.86, 1.34)], limit=1.5)
    assert added == pytest.approx(0.81, abs=0.01) and np.array_equal(out[-short.size:], short)
