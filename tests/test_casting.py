"""Chọn giọng cho từng nhân vật: đúng giới tính, đúng nhóm tuổi, gần màu giọng gốc."""

from __future__ import annotations

import numpy as np
import pytest

from backend.core import casting, dubbing, gender, voiceprint
from backend.core.subtitles import Cue


def vec(*xs):
    v = np.array(xs, dtype=np.float32)
    return v / np.linalg.norm(v)


# Không gian giả 3 chiều: trục 0 = "nam", trục 1 = "nữ", trục 2 = màu giọng riêng
ANCHORS = [
    {"id": "Nam Trầm", "gender": "M", "emb": vec(1, 0, 0.0)},
    {"id": "Nam Sáng", "gender": "M", "emb": vec(1, 0, 0.6)},
    {"id": "Nam Ba", "gender": "M", "emb": vec(1, 0.1, -0.5)},
    {"id": "Nữ Trầm", "gender": "F", "emb": vec(0, 1, 0.0)},
    {"id": "Nữ Sáng", "gender": "F", "emb": vec(0, 1, 0.6)},
    {"id": "Nữ Ba", "gender": "F", "emb": vec(0.1, 1, -0.5)},
]
VOICES = casting.with_age_variants([
    {"id": a["id"], "gender": a["gender"], "label": f"{a['id']} — {'Nam' if a['gender'] == 'M' else 'Nữ'} · Bắc"}
    for a in ANCHORS
])


@pytest.fixture(autouse=True)
def anchors(monkeypatch):
    monkeypatch.setattr(casting, "_presets", ANCHORS)


# ------------------------------------------------------------ giới tính


def test_mau_giong_cho_biet_nam_hay_nu():
    assert casting.gender_margin(vec(1, 0.2, 0.1)) > 0
    assert casting.gender_margin(vec(0.2, 1, 0.1)) < 0
    assert casting.gender_margin(None) is None
    assert casting.gender_margin(vec(1, 0, 0, 0)) is None, "khác không gian véc-tơ thì không so được"


def test_nam_noi_phan_khich_khong_bi_tinh_la_nu():
    """Ca thật (talk show): người dẫn nam, trung vị cao độ 219 Hz, đáy giọng 164 Hz, màu giọng nghiêng nam."""
    assert casting.decide_gender(0.031, 164.0, "F") == "M"
    assert casting.decide_gender(-0.048, 194.0, "F") == "F"


def test_khong_co_mau_giong_thi_giu_ket_luan_theo_cao_do():
    assert casting.decide_gender(None, 120.0, "M") == "M"
    assert casting.decide_gender(None, 0.0, "F") == "F"


def test_mau_giong_va_cao_do_trai_nhau_thi_can_cu_manh_hon_thang():
    assert casting.decide_gender(0.005, 240.0, "F") == "F", "màu giọng lệch rất nhẹ, cao độ rõ là nữ"
    assert casting.decide_gender(0.08, 175.0, "F") == "M", "màu giọng rõ là nam, cao độ chỉ hơi cao"


# ------------------------------------------------------------ chọn giọng


def test_chon_giong_cung_gioi_gan_mau_giong_nhat():
    assert casting.pick_voice(vec(0.9, 0, 0.6), "M", voices=VOICES) == "Nam Sáng"
    assert casting.pick_voice(vec(0, 0.9, -0.5), "F", voices=VOICES) == "Nữ Ba"


def test_khong_bao_gio_chon_giong_khac_gioi_du_gan_hon():
    assert casting.pick_voice(vec(0, 1, 0.6), "M", voices=VOICES) == "Nam Sáng"


def test_hai_vai_khong_trung_giong():
    first = casting.pick_voice(vec(1, 0, 0.6), "M", voices=VOICES)
    second = casting.pick_voice(vec(1, 0, 0.6), "M", taken={first}, voices=VOICES)
    assert first == "Nam Sáng" and second != first and second.startswith("Nam")


def test_vai_nguoi_lon_khong_roi_vao_giong_tre_em_hay_cao_tuoi():
    taken = {a["id"] for a in ANCHORS if a["gender"] == "M"}
    assert casting.split_voice(casting.pick_voice(vec(1, 0, 0), "M", taken=taken, voices=VOICES))[1] == ""


def test_vai_tre_em_va_cao_tuoi_lay_giong_theo_tuoi():
    child = casting.pick_voice(vec(0, 1, 0.6), "M", "C", voices=VOICES)
    assert casting.split_voice(child) == ("Nữ Sáng", "tre"), "giọng trẻ em dựng từ giọng nữ gần màu giọng nhất"
    elder = casting.pick_voice(vec(1, 0, 0), "M", "E", voices=VOICES)
    assert casting.split_voice(elder) == ("Nam Trầm", "gia")


def test_chua_biet_gioi_tinh_thi_khong_doan_bua():
    assert casting.pick_voice(vec(1, 0, 0), "", voices=VOICES) == ""


def test_khong_co_vec_to_thi_van_chon_dung_gioi():
    assert casting.pick_voice(None, "F", voices=VOICES) == "Nữ Trầm"


# ------------------------------------------------------------ giọng theo tuổi


def test_danh_sach_giong_co_them_giong_theo_tuoi_xep_sau():
    ids = [v["id"] for v in VOICES]
    assert ids[:6] == [a["id"] for a in ANCHORS]
    assert all(v["age"] == "A" for v in VOICES[:6])
    kids = [v for v in VOICES if v["age"] == "C"]
    old = [v for v in VOICES if v["age"] == "E"]
    assert kids and all(casting.split_voice(v["id"])[0].startswith("Nữ") and v["gender"] == "" for v in kids)
    assert {v["gender"] for v in old} == {"M", "F"}
    assert len(set(ids)) == len(ids)


def test_tach_id_giong_theo_tuoi():
    assert casting.split_voice("Trúc Ly@tre") == ("Trúc Ly", "tre")
    assert casting.split_voice("Trúc Ly") == ("Trúc Ly", "")
    assert casting.split_voice("ten@la") == ("ten@la", ""), "hậu tố lạ không phải giọng theo tuổi"
    assert casting.split_voice(dubbing.CLONE_VOICE) == (dubbing.CLONE_VOICE, "")
    assert casting.variant_semitones("Trúc Ly@tre") > 0 > casting.variant_semitones("Minh Quân@gia")
    assert casting.variant_semitones("Minh Quân") == 0.0


def test_giong_theo_tuoi_doc_bang_giong_goc_roi_doi_cao_do(monkeypatch):
    calls, shifts = [], []

    class Engine:
        def infer(self, text, **kw):
            calls.append(kw)
            return (0.2 * np.sin(np.arange(dubbing.SR // 2) * 0.05)).astype(np.float32)

    monkeypatch.setattr(dubbing, "get_engine", Engine)
    monkeypatch.setattr(dubbing, "_pitch_shift",
                        lambda audio, semis, tmp, tag, formant=True: shifts.append((semis, formant)) or audio)
    unit = {"cues": [0], "text": "Con chào mẹ ạ.", "speaker": "S1"}
    dubbing._synthesize_unit(unit, "Trúc Ly@tre", "tu_nhien", "", "dòng 1")
    dubbing._synthesize_unit(unit, "Trúc Ly", "tu_nhien", "", "dòng 1")
    assert [k["voice"] for k in calls] == ["Trúc Ly", "Trúc Ly"]
    assert shifts == [(3.0, False)], "nâng cả formant: giọng trẻ em chứ không phải người lớn nói the thé"


def test_giong_theo_tuoi_khong_lam_hong_cach_chon_cu():
    assert gender.pick_voice(VOICES, "M") == "Nam Trầm"
    assert gender.pick_voice(VOICES, "F", {"Nữ Trầm"}) == "Nữ Sáng"
    assert casting.split_voice(gender.pick_voice(VOICES, "F", age="C"))[1] == "tre"
    assert casting.split_voice(gender.pick_voice(VOICES, "M", age="E")) == ("Nam Trầm", "gia")
    assert gender.pick_voice(VOICES, "") == ""


# ------------------------------------------------------------ chốt vai


def test_chot_vai_sua_gioi_tinh_tuoi_va_goi_y_giong():
    cues = [Cue(0, 2, "a", speaker="S1"), Cue(2, 4, "b", speaker="S1"), Cue(4, 6, "c", speaker="S2")]
    embeds = [vec(1, 0.1, 0.6), vec(1, 0.1, 0.5), vec(0.1, 1, -0.5)]
    # S1: nam nói phấn khích — trung vị 220 Hz nhưng đáy giọng 160 Hz
    pitches = [{"f0": 160.0, "voiced": 300}, {"f0": 250.0, "voiced": 100}, {"f0": 230.0, "voiced": 200}]
    speakers = [{"id": "S1", "gender": "F", "f0": 220.0}, {"id": "S2", "gender": "F", "f0": 230.0}]
    voiceprint.cast(speakers, voiceprint.voice_evidence(cues, embeds, pitches))
    assert [(s["gender"], s["age"]) for s in speakers] == [("M", "A"), ("F", "A")], \
        "nam trung vị 220 Hz vượt ngưỡng trẻ em của nam, nhưng đáy giọng 160 Hz là người lớn"
    assert speakers[0]["voice"] == "Nam Sáng" and speakers[1]["voice"] == "Nữ Ba"


def test_khong_co_vec_to_cung_khong_gian_thi_khong_dung_toi_gioi_tinh():
    cues = [Cue(0, 2, "a", speaker="S1")]
    speakers = [{"id": "S1", "gender": "F", "f0": 230.0}]
    voiceprint.cast(speakers, voiceprint.voice_evidence(cues, None, [{"f0": 230.0, "voiced": 100}]))
    assert speakers[0]["gender"] == "F" and speakers[0]["age"] == "A" and "voice" not in speakers[0]
