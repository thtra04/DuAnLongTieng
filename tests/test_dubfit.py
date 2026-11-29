"""Khớp thời gian lồng tiếng với lời thoại gốc — toán của `dubfit` và cách `dubbing` dùng nó.

Lỗi người dùng báo: "lồng tiếng chậm hơn bản gốc nói". Bản cũ chỉ tăng tốc khi câu đọc
vượt cả khoảng lặng phía sau và gộp nhiều dòng cách nhau tới 1,5 s vào một lượt đọc liền.
"""

from __future__ import annotations

import numpy as np
import pytest

from pathlib import Path

from backend.core import dubbing, dubfit, duration
from backend.core.dubbing import SR
from backend.core.subtitles import Cue


# ------------------------------------------------------------ khung đích


def test_tieng_long_chi_duoc_tre_mot_chut_sau_dien_vien():
    assert dubfit.grace(0.3) == dubfit.GRACE_MIN
    assert dubfit.grace(1.0) == pytest.approx(0.12)
    assert dubfit.grace(10.0) == dubfit.GRACE_MAX


def test_khung_dich_khong_vuot_moc_cau_ke():
    assert dubfit.target_seconds(2.0, 5.0) == pytest.approx(2.24)
    assert dubfit.target_seconds(2.0, 2.05) == pytest.approx(2.05)
    assert dubfit.target_seconds(2.0, 1.0) == 1.0, "phụ đề chồng nhau: dừng ở mốc câu kế"
    assert dubfit.target_seconds(2.0, 0.0) == 0.0


def test_cau_vua_khung_thi_de_nguyen():
    todo = dubfit.plan(1.9, span=2.0, hard=5.0, max_speed=1.5)
    assert todo["factor"] == 1.0 and todo["squeeze"] == 0.0


def test_khoang_lang_phia_sau_khong_con_la_cho_de_doc_tha_ga():
    """Diễn viên nói 2 s rồi im 3 s. Câu đọc 2,6 s: bản cũ để nguyên (dứt trễ 0,6 s)."""
    todo = dubfit.plan(2.6, span=2.0, hard=5.0, max_speed=1.5)
    assert todo["factor"] == pytest.approx(2.6 / 2.24)
    assert 2.6 / todo["factor"] <= 2.0 + dubfit.GRACE_MAX


def test_qua_muc_de_chiu_thi_muon_them_mot_chut_khoang_lang_roi_moi_tua_tiep():
    # 3,0 s vào khung 2,24 s: 1,34× — quá mức dễ chịu. Giữ 1,2× và lấn 0,26 s khoảng lặng.
    todo = dubfit.plan(3.0, span=2.0, hard=5.0, max_speed=1.5)
    assert todo["factor"] == dubfit.COMFORT_SPEED
    # 4,0 s: lấn hết mức cho phép rồi vẫn phải tua 4,0 / (2,24 + 0,35)
    todo = dubfit.plan(4.0, span=2.0, hard=5.0, max_speed=1.6)
    assert todo["factor"] == pytest.approx(4.0 / (2.24 + dubfit.LATE_MAX))
    assert dubfit.plan(9.0, span=2.0, hard=5.0, max_speed=1.5)["factor"] == 1.5, "không vượt mức người dùng đặt"


def test_cau_ke_sat_nut_thi_khong_co_gi_de_muon():
    todo = dubfit.plan(3.0, span=2.0, hard=2.05, max_speed=1.5)
    assert todo["late"] == 0.0
    assert todo["factor"] == pytest.approx(3.0 / 2.05)


def test_bop_quang_nghi_truoc_khi_tua():
    todo = dubfit.plan(2.6, span=2.0, hard=5.0, max_speed=1.5, pause_room=0.5)
    assert todo["squeeze"] == pytest.approx(0.36) and todo["factor"] == 1.0
    # bóp hết 0,2 s nghỉ vẫn còn 2,8 s: tua ở mức dễ chịu và lấn một chút khoảng lặng
    todo = dubfit.plan(3.0, span=2.0, hard=5.0, max_speed=1.5, pause_room=0.2)
    assert todo["squeeze"] == pytest.approx(0.2) and todo["factor"] == dubfit.COMFORT_SPEED
    todo = dubfit.plan(2.7, span=2.0, hard=5.0, max_speed=1.5, pause_room=0.2)
    assert todo["factor"] == pytest.approx(2.5 / 2.24)


def test_cau_doc_ngan_han_thi_gian_ra_nhung_khong_le_the():
    todo = dubfit.plan(1.5, span=3.0, hard=6.0, max_speed=1.5)
    assert todo["factor"] == dubfit.MIN_TEMPO
    assert dubfit.plan(2.2, span=3.0, hard=6.0, max_speed=1.5)["factor"] == dubfit.MIN_TEMPO
    assert dubfit.plan(2.6, span=3.0, hard=6.0, max_speed=1.5)["factor"] == 1.0, "ngắn hơn chút ít thì thôi"
    assert dubfit.plan(0.2, span=0.5, hard=3.0, max_speed=1.5)["factor"] == 1.0, "câu thoại quá ngắn thì không giãn"


def test_khong_cho_tua_thi_khong_tua():
    assert dubfit.plan(3.0, span=2.0, hard=5.0, max_speed=1.0)["factor"] == 1.0


def test_ngan_sach_cho_vong_rut_gon_loi():
    assert dubfit.budget_seconds(1.0, 5.0) == pytest.approx((1.12 + 0.35) * 1.2)
    assert dubfit.budget_seconds(1.0, 1.03) == pytest.approx(1.03 * 1.2)


# ------------------------------------------------------------ quãng nghỉ


def noi(giay: float, seed: int = 0):
    rng = np.random.default_rng(seed)
    return ((rng.random(int(giay * SR), dtype=np.float32) - 0.5) * 0.6).astype(np.float32)


def lang(giay: float):
    return np.zeros(int(giay * SR), dtype=np.float32)


def test_tim_quang_nghi_ben_trong_khong_tinh_hai_mep():
    audio = np.concatenate([lang(0.3), noi(0.5), lang(0.4), noi(0.5, 1), lang(0.05), noi(0.3, 2), lang(0.3)])
    runs = dubfit.pauses(audio, SR)
    assert len(runs) == 1, "lặng 50 ms là khép môi, lặng ở hai mép không phải quãng nghỉ"
    a, b = runs[0]
    assert (b - a) / SR == pytest.approx(0.4, abs=0.03)
    assert dubfit.pause_room(audio, SR) == pytest.approx(0.4 - dubfit.PAUSE_KEEP, abs=0.03)


def test_bop_quang_nghi_khong_dung_vao_tieng_noi():
    a, b = noi(0.5), noi(0.5, 1)
    audio = np.concatenate([a, lang(0.4), b])
    out, saved = dubfit.squeeze_pauses(audio, SR, 0.2)
    assert saved == pytest.approx(0.2, abs=0.01)
    assert out.size == audio.size - round(saved * SR)
    # hai khúc tiếng nói còn nguyên từng mẫu (trừ vài ms làm mềm mép nằm trong vùng lặng)
    assert np.array_equal(out[: a.size], a)
    assert np.array_equal(out[-b.size:], b)
    assert np.array_equal(audio[: a.size], a), "không được sửa mảng của bên gọi"


def test_bop_khong_qua_phan_co_the_bop():
    audio = np.concatenate([noi(0.5), lang(0.3), noi(0.5, 1)])
    out, saved = dubfit.squeeze_pauses(audio, SR, 5.0)
    assert saved == pytest.approx(0.3 - dubfit.PAUSE_KEEP, abs=0.02)
    assert out.size / SR == pytest.approx(1.0 + dubfit.PAUSE_KEEP, abs=0.02)


def test_khong_co_quang_nghi_thi_tra_nguyen():
    audio = noi(1.0)
    out, saved = dubfit.squeeze_pauses(audio, SR, 0.3)
    assert saved == 0.0 and np.array_equal(out, audio)
    assert dubfit.squeeze_pauses(lang(1.0), SR, 0.3)[1] == 0.0


# ------------------------------------------------------------ chọn lượt đọc


def test_chon_luot_vua_khung_ma_day_dan_nhat():
    assert dubfit.pick_take([2.6, 2.1, 1.9], target=2.2) == 1


def test_khong_luot_nao_vua_thi_lay_luot_gon_nhat():
    assert dubfit.pick_take([2.9, 2.6, 2.7], target=2.2) == 1


def test_luot_ngan_bat_thuong_la_nuot_chu_khong_duoc_chon():
    assert dubfit.pick_take([2.8, 2.6, 1.2], target=2.2) == 1


def test_cau_dai_thi_it_doc_lai():
    assert dubfit.retakes_for(2) == 0
    assert dubfit.retakes_for(8) == dubfit.RETAKES
    assert dubfit.retakes_for(20) == 1
    assert dubfit.retakes_for(60) == 0


# ------------------------------------------------------------ xếp vào track


def test_cung_nguoi_noi_thi_khong_chong_len_nhau():
    assert dubfit.delay_after(None, 5.0, True) == 0.0
    assert dubfit.delay_after(4.8, 5.0, True) == 0.0
    assert dubfit.delay_after(5.2, 5.0, True) == pytest.approx(0.2 + dubfit.BREATH)
    assert dubfit.delay_after(9.0, 5.0, True) == dubfit.PUSH_MAX


def test_khac_nguoi_noi_duoc_chong_nhe_nhu_doi_dap_that():
    assert dubfit.delay_after(5.15, 5.0, False) == 0.0
    assert dubfit.delay_after(5.5, 5.0, False) == pytest.approx(0.5 - dubfit.CROSSTALK)


# ------------------------------------------------------------ lượt đọc


def c(start, end, text, speaker="S1", src=None):
    return Cue(start=start, end=end, text=src or text, text2=text, speaker=speaker)


def test_dien_vien_ngung_thi_luot_doc_cung_ngung():
    """Hai dòng của một câu cách nhau 1 s: bản cũ đọc liền một hơi nên dòng sau vào sớm cả giây."""
    cues = [c(0.0, 1.5, "Nếu ngươi còn dám", src="若你还敢"), c(2.5, 4.0, "ta sẽ không tha", src="我便不饶")]
    units = dubbing.speech_units(cues)
    assert [(u["cues"], u["start"]) for u in units] == [([0], 0.0), ([1], 2.5)]
    assert units[0]["text"] == "Nếu ngươi còn dám,", "câu chưa hết thì giọng treo lên, không hạ như hết câu"
    assert units[1]["text"] == "Ta sẽ không tha."


def test_noi_lien_thi_van_doc_lien_mot_hoi():
    cues = [c(0.0, 1.5, "Nếu ngươi còn dám", src="若你还敢"), c(1.6, 3.0, "ta sẽ không tha", src="我便不饶")]
    assert [u["cues"] for u in dubbing.speech_units(cues)] == [[0, 1]]


def test_ngat_o_cho_ngung_nhung_cau_da_het_thi_van_cham():
    cues = [c(0.0, 1.5, "Đồ ăn sang trọng", src="锦衣玉食"), c(2.6, 4.0, "Thật là lớn lối", src="好大的口气")]
    assert [u["text"] for u in dubbing.speech_units(cues)] == ["Đồ ăn sang trọng.", "Thật là lớn lối."]


def test_moi_luot_doc_phu_du_cac_dong():
    cues = [c(i * 2.0, i * 2.0 + (1.9 if i % 3 else 1.2), f"câu số {i}") for i in range(12)]
    units = dubbing.speech_units(cues)
    assert [i for u in units for i in u["cues"]] == list(range(12))
    for u in units:
        for a, b in zip(u["cues"], u["cues"][1:]):
            assert cues[b].start - cues[a].end <= dubbing.UNIT_JOIN_GAP


# ------------------------------------------------------------ ép vào khung


def tone(giay: float):
    return (0.2 * np.sin(np.arange(int(giay * SR)) * 0.05)).astype(np.float32)


@pytest.fixture
def stretch(monkeypatch):
    """Thay ffmpeg atempo bằng phép lấy mẫu lại (đủ để kiểm độ dài) và ghi lại hệ số."""
    used = []

    def fake(samples, factor, tmpdir, tag):
        used.append(factor)
        idx = np.linspace(0, samples.size - 1, int(round(samples.size / factor)))
        return np.interp(idx, np.arange(samples.size), samples).astype(np.float32)

    monkeypatch.setattr(dubbing, "_time_stretch", fake)
    return used


def test_cau_doc_dai_hon_luc_dien_vien_noi_thi_duoc_ep_du_con_khoang_lang(stretch, tmp_path):
    cues = [c(0.0, 2.0, "Một câu khá dài để đọc cho hết."), c(6.0, 7.0, "Câu sau.")]
    unit = dubbing.speech_units(cues)[0]
    audio, start, factor, over = dubbing.fit_spoken_unit(tone(2.6), cues, unit, 1.5, tmp_path, "t")
    assert start == 0.0 and over < 0
    assert factor == pytest.approx(2.6 / 2.24, rel=0.02)
    assert audio.size / SR <= 2.0 + dubfit.GRACE_MAX + 0.02, "bản cũ để nguyên 2,6 s vì còn 4 s khoảng lặng"


def test_cau_doc_vua_khung_thi_khong_dung_toi(stretch, tmp_path):
    cues = [c(0.0, 2.0, "Câu ngắn thôi."), c(6.0, 7.0, "Câu sau.")]
    audio, _, factor, _ = dubbing.fit_spoken_unit(tone(1.9), cues, dubbing.speech_units(cues)[0], 1.5, tmp_path, "t")
    assert factor == 1.0 and not stretch and audio.size == int(1.9 * SR)


def test_bi_lui_thi_doc_nhanh_hon_de_van_dut_dung_luc(stretch, tmp_path):
    cues = [c(0.0, 2.0, "Câu này đọc vừa khung của nó."), c(2.02, 3.0, "Câu sau.")]
    unit = dubbing.speech_units(cues)[0] if len(dubbing.speech_units(cues)) == 2 else None
    unit = unit or {"cues": [0], "start": 0.0, "end": 2.0, "text": "Câu này đọc vừa khung của nó.", "speaker": "S1"}
    plain = dubbing.fit_spoken_unit(tone(1.9), cues, unit, 1.5, tmp_path, "t")
    pushed = dubbing.fit_spoken_unit(tone(1.9), cues, unit, 1.5, tmp_path, "t", delay=0.3)
    assert plain[1] == 0.0 and pushed[1] == pytest.approx(0.3)
    assert plain[2] == 1.0 and pushed[2] > 1.0
    assert pushed[1] + pushed[0].size / SR <= 2.0 + 0.02


def test_nguoi_khac_noi_de_thi_van_duoc_noi_het_khung_cua_minh(stretch, tmp_path):
    cues = [c(0.0, 2.0, "Tôi nói hết câu của tôi.", "S1"), c(1.0, 3.0, "Còn tôi nói chen vào.", "S2")]
    unit = {"cues": [0], "start": 0.0, "end": 2.0, "text": cues[0].text2, "speaker": "S1"}
    assert dubbing.unit_window(cues, unit) == (2.0, 1.0)
    assert dubbing.unit_window(cues, unit, crosstalk=True) == (2.0, 2.0)
    audio, _, factor, over = dubbing.fit_spoken_unit(tone(1.9), cues, unit, 1.5, tmp_path, "t", crosstalk=True)
    assert factor == 1.0 and over <= 0


class DocLaiNgan:
    """TTS giả: lượt đầu dài, các lượt sau gọn dần — như độ lệch giữa các lượt đọc thật."""

    def __init__(self, giay):
        self.giay, self.calls = list(giay), 0

    def infer(self, text, **kw):
        self.calls += 1
        return tone(self.giay[min(self.calls, len(self.giay)) - 1])


def test_cau_doc_dai_thi_doc_lai_va_lay_luot_vua_khung(monkeypatch):
    engine = DocLaiNgan([2.8, 2.5, 2.1])
    monkeypatch.setattr(dubbing, "get_engine", lambda: engine)
    info = {}
    unit = {"cues": [0], "text": "Một câu đủ dài để đáng đọc lại.", "speaker": ""}
    audio = dubbing._synthesize_unit(unit, "A", "tu_nhien", "", "dòng 1", target=2.2, info=info)
    assert engine.calls == 3 and info["takes"] == 3
    assert audio.size / SR == pytest.approx(2.1, abs=0.05)


def test_cau_vua_khung_thi_chi_doc_mot_luot(monkeypatch):
    engine = DocLaiNgan([2.0, 1.0])
    monkeypatch.setattr(dubbing, "get_engine", lambda: engine)
    unit = {"cues": [0], "text": "Một câu đủ dài để đáng đọc lại.", "speaker": ""}
    dubbing._synthesize_unit(unit, "A", "tu_nhien", "", "dòng 1", target=2.2)
    assert engine.calls == 1


def test_mau_nhan_ban_chi_rut_dac_trung_mot_lan(monkeypatch, tmp_path):
    """Bản cũ đưa đường dẫn mẫu vào từng lần đọc — engine khử ồn + mã hoá lại mẫu ở MỖI câu."""

    class Engine:
        def __init__(self):
            self.encoded, self.voices = 0, []

        def encode_reference(self, path, denoise=True):
            self.encoded += 1
            return np.ones(4, dtype=np.float32), np.zeros((3, 2), dtype=np.int64)

        def infer(self, text, **kw):
            self.voices.append(kw)
            return tone(0.25 * duration.syllables(text))  # 4 âm tiết/giây: nhịp nói thường

    engine = Engine()
    monkeypatch.setattr(dubbing, "get_engine", lambda: engine)
    monkeypatch.setattr(dubbing, "_ref_voices", {})
    ref = tmp_path / "ref.wav"
    ref.write_bytes(b"RIFF")
    for line in ("Câu một.", "Câu hai.", "Câu ba."):
        dubbing._synthesize_unit({"cues": [0], "text": line, "speaker": "S1"}, "", "tu_nhien", str(ref), "dòng")
    assert engine.encoded == 1
    assert all(set(k["voice"]) == {"speaker_emb", "codes"} and "ref_audio" not in k for k in engine.voices)
    # cùng nội dung mẫu ở đường dẫn khác (thư mục tạm của lần nghe thử sau) vẫn dùng lại
    again = tmp_path / "lan_sau" / "reference.wav"
    again.parent.mkdir()
    again.write_bytes(b"RIFF")
    dubbing._synthesize_unit({"cues": [0], "text": "Câu bốn.", "speaker": "S1"}, "", "tu_nhien", str(again), "dòng")
    assert engine.encoded == 1


def test_giong_nhan_ban_doc_qua_nhanh_thi_lam_cham_mau(monkeypatch, tmp_path):
    """Ca thật (tóm tắt phim): mẫu nói rất nhanh → giọng nhân bản 8,4 âm tiết/giây, Whisper nghe đúng 71 % chữ."""

    class Engine:
        def __init__(self):
            self.encoded = []

        def encode_reference(self, path, denoise=True):
            self.encoded.append(Path(path).name)
            fast = Path(path).name != "mau_cham.wav"
            return np.full(4, 8.4 if fast else dubbing.CLONE_RATE_MAX, dtype=np.float32), np.zeros((3, 2), dtype=np.int64)

        def infer(self, text, **kw):
            rate = float(kw["voice"]["speaker_emb"][0])  # giọng mang theo nhịp của mẫu
            return tone(duration.syllables(text) / rate)

    engine = Engine()
    slowed = []

    def slow(path, tempo, out):
        slowed.append(round(tempo, 2))
        out.write_bytes(b"RIFF" * 1000)
        return True

    monkeypatch.setattr(dubbing, "get_engine", lambda: engine)
    monkeypatch.setattr(dubbing, "_ref_voices", {})
    monkeypatch.setattr(dubbing, "_slow_reference", slow)
    ref = tmp_path / "voice_ref_S1.wav"
    ref.write_bytes(b"RIFF nhanh")
    logs = []
    unit = {"cues": [0], "text": "Một con ruồi bên cạnh tình cờ trông thấy.", "speaker": "S1"}
    audio = dubbing._synthesize_unit(unit, "", "tu_nhien", str(ref), "dòng 1", logs.append)
    assert engine.encoded == ["voice_ref_S1.wav", "mau_cham.wav"]
    assert slowed == [round(dubbing.CLONE_RATE_MAX / 8.4, 2)]
    assert duration.syllables(unit["text"]) / (audio.size / SR) == pytest.approx(dubbing.CLONE_RATE_MAX, rel=0.05)
    assert any("làm chậm mẫu" in line for line in logs)


def test_giong_nhan_ban_doc_nhip_thuong_thi_de_nguyen_mau(monkeypatch, tmp_path):
    class Engine:
        encoded = 0

        def encode_reference(self, path, denoise=True):
            Engine.encoded += 1
            return np.ones(4, dtype=np.float32), np.zeros((3, 2), dtype=np.int64)

        def infer(self, text, **kw):
            return tone(duration.syllables(text) / 4.5)

    monkeypatch.setattr(dubbing, "get_engine", Engine)
    monkeypatch.setattr(dubbing, "_ref_voices", {})
    monkeypatch.setattr(dubbing, "_slow_reference", lambda *a: pytest.fail("nhịp thường thì không đụng tới mẫu"))
    ref = tmp_path / "ref.wav"
    ref.write_bytes(b"RIFF thuong")
    dubbing._synthesize_unit({"cues": [0], "text": "Xin chào mọi người.", "speaker": ""}, "", "tu_nhien", str(ref), "dòng")
    assert Engine.encoded == 1


def test_track_dat_moi_luot_dung_moc_va_ghi_so_do(monkeypatch, tmp_path, stretch):
    engine = DocLaiNgan([1.0])
    monkeypatch.setattr(dubbing, "get_engine", lambda: engine)
    cues = [c(0.5, 1.5, "Câu một ở đây.", "S1"), c(3.0, 4.0, "Câu hai ở kia.", "S2")]
    logs = []
    _, stats = dubbing.build_dub_track(cues, 5.0, tmp_path, voice="A", on_log=logs.append)
    import json

    timing = json.loads((tmp_path / "dub_timing.json").read_text(encoding="utf-8"))["units"]
    assert [u["at"] for u in timing] == [0.5, 3.0]
    assert all(abs(u["late"]) < 0.05 for u in timing)
    assert stats["late"] == 0 and stats["count"] == 2
    assert any("Khớp thời gian" in ln for ln in logs)


def test_duyet_tung_dong_cau_chua_het_thi_khong_cham_giua_cau():
    """Lúc duyệt kịch bản mỗi dòng một lượt đọc: câu trải trên hai dòng không được hạ giọng giữa chừng."""
    cues = [c(0.0, 1.5, "Họ mở rèm, còn tôi có một khẩu shotgun,", src="They opened the curtain and I had a shotgun,"),
            c(1.6, 3.0, "một khẩu M4 và đủ thứ khác.", src="an M4 and everything."),
            c(3.1, 4.0, "Tôi không biết.", src="I don't know.")]
    for cue in cues:
        cue.pinned = True
    units = dubbing.speech_units(cues)
    assert [u["cues"] for u in units] == [[0], [1], [2]]
    assert units[0]["text"].endswith("shotgun,"), "bản dịch tự kết bằng dấu phẩy thì giữ dấu phẩy"
    assert units[1]["text"].endswith("khác.") and units[2]["text"] == "Tôi không biết."


def test_duyet_tung_dong_dong_ke_cua_nguoi_khac_hoac_cach_xa_thi_van_cham():
    cues = [c(0.0, 1.5, "Nếu ngươi còn dám", "S1", src="若你还敢"), c(1.6, 3.0, "thôi được", "S2", src="也罢"),
            c(5.0, 6.0, "ta sẽ không tha", "S2", src="我便不饶")]
    for cue in cues:
        cue.pinned = True
    assert [u["text"][-1] for u in dubbing.speech_units(cues)] == [".", ".", "."]


# ------------------------------------------------------------ diễn viên nói chậm


def test_cau_doc_ngan_hon_han_thi_noi_quang_nghi_san_co():
    """Ca thật (độc thoại): diễn viên nói 5,7 s, câu đọc 2,9 s — giãn tốc độ chỉ thêm được 13 %."""
    todo = dubfit.plan(2.9, span=5.66, hard=8.0, max_speed=1.5, pause_count=1)
    assert todo["factor"] == dubfit.MIN_TEMPO
    assert todo["stretch"] == dubfit.PAUSE_GROW_MAX, "một quãng nghỉ thì nới tối đa một lần mức trần"
    todo = dubfit.plan(2.9, span=5.66, hard=8.0, max_speed=1.5, pause_count=3)
    assert todo["stretch"] == pytest.approx(5.66 * dubfit.SLOW_TO - 2.9 / dubfit.MIN_TEMPO)
    assert dubfit.plan(2.9, span=5.66, hard=8.0, max_speed=1.5)["stretch"] == 0.0, "không có quãng nghỉ thì không ngắt giữa chữ"
    assert dubfit.plan(3.0, span=2.0, hard=5.0, max_speed=1.5, pause_count=2)["stretch"] == 0.0, "câu dài thì không nới"


def test_noi_quang_nghi_chi_chen_lang_vao_giua_quang_nghi():
    a, b, c3 = noi(0.5), noi(0.5, 1), noi(0.4, 2)
    audio = np.concatenate([a, lang(0.2), b, lang(0.4), c3])
    out, added = dubfit.stretch_pauses(audio, SR, 0.6)
    assert added == pytest.approx(0.6, abs=0.01) and out.size == audio.size + round(added * SR)
    assert np.array_equal(out[: a.size], a) and np.array_equal(out[-c3.size:], c3)
    got = [(q - p) / SR for p, q in dubfit.pauses(out, SR)]
    assert got == pytest.approx([0.4, 0.8], abs=0.03), "quãng dài hơn được nới nhiều hơn"


def test_noi_quang_nghi_co_tran_va_khong_co_quang_nghi_thi_thoi():
    audio = np.concatenate([noi(0.5), lang(0.2), noi(0.5, 1)])
    out, added = dubfit.stretch_pauses(audio, SR, 5.0)
    assert added == pytest.approx(dubfit.PAUSE_GROW_MAX, abs=0.01)
    whole = noi(1.0)
    same, zero = dubfit.stretch_pauses(whole, SR, 1.0)
    assert zero == 0.0 and np.array_equal(same, whole)


def test_ep_khung_cau_doc_ngan_duoc_noi_nghi_va_van_khong_vuot_khung(stretch, tmp_path):
    cues = [c(0.0, 5.0, "Quang Phục, anh biết trước mắt em là cảnh gì không?"), c(8.0, 9.0, "Câu sau.")]
    unit = dubbing.speech_units(cues)[0]
    spoken = np.concatenate([tone(0.6), lang(0.25), tone(1.6)])
    audio, start, factor, over = dubbing.fit_spoken_unit(spoken, cues, unit, 1.5, tmp_path, "t")
    assert factor == dubfit.MIN_TEMPO and over < 0
    assert audio.size / SR == pytest.approx(2.45 / dubfit.MIN_TEMPO + dubfit.PAUSE_GROW_MAX, abs=0.08)
    assert audio.size / SR <= 5.0
