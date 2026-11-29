"""Kiểm thử tách nhiều người cùng giới theo véc-tơ giọng và đoán nhóm tuổi (voiceprint.py)."""

from __future__ import annotations

import numpy as np

from backend.core import voiceprint
from backend.core.subtitles import Cue


def _unit(v):
    v = np.asarray(v, dtype=np.float64)
    return v / np.linalg.norm(v)


def test_age_of_tre_em_theo_cao_do_va_gioi():
    assert voiceprint.age_of("M", 120) == "A"
    assert voiceprint.age_of("M", 230) == "C"      # bé trai
    assert voiceprint.age_of("F", 220) == "A"
    assert voiceprint.age_of("F", 320) == "C"
    assert voiceprint.age_of("", 300) == ""        # chưa biết giới thì không đoán
    assert voiceprint.age_of("M", 0) == ""


def test_cluster_tach_hai_nguoi_va_gop_cung_nguoi():
    rng = np.random.default_rng(0)
    a, b = _unit([1, 0, 0, 0]), _unit([0, 1, 0, 0])
    vecs = np.stack([_unit(a + 0.05 * rng.normal(size=4)) for _ in range(4)]
                    + [_unit(b + 0.05 * rng.normal(size=4)) for _ in range(4)])
    lab = voiceprint.cluster(vecs, np.ones(8))
    assert len(set(lab[:4])) == 1 and len(set(lab[4:])) == 1 and lab[0] != lab[7]
    assert voiceprint.cluster(np.zeros((0, 4)), np.zeros(0)) == []


def _cues(n, dur=5.0):
    return [Cue(start=i * 6.0, end=i * 6.0 + dur, text="x") for i in range(n)]


def _pitch(f0):
    return {"f0": f0, "voiced": 50}


def test_split_hai_nam_mot_nu_khac_nhau():
    m1, m2, f1 = _unit([1, 0, 0, 0]), _unit([0, 1, 0, 0]), _unit([0, 0, 1, 0])
    # 4 câu m1 (nam), 3 câu m2 (nam), 2 câu f1 (nữ)
    embeds = [m1] * 4 + [m2] * 3 + [f1] * 2
    pitches = [_pitch(110)] * 7 + [_pitch(220)] * 2
    cues = _cues(9)
    st = voiceprint.split_speakers(cues, embeds, pitches)
    labels = [c.speaker for c in cues]
    assert len(set(labels[:4])) == 1 and len(set(labels[4:7])) == 1
    assert labels[0] != labels[4] != labels[7]
    kinds = {k: v["gender"] for k, v in st["speakers"].items()}
    assert sorted(kinds.values()) == ["F", "M", "M"]
    assert st["labeled"] == 9 and st["empty"] == 0
    # nhãn S1 là người nói nhiều nhất
    assert cues[0].speaker == "S1"


def test_cue_ngan_khong_co_vec_to_theo_cum_cung_gioi():
    m1, m2 = _unit([1, 0, 0, 0]), _unit([0, 1, 0, 0])
    embeds = [m1] * 4 + [m2] * 3 + [None]
    pitches = [_pitch(110)] * 8
    cues = _cues(8)
    voiceprint.split_speakers(cues, embeds, pitches)
    assert cues[7].speaker != ""                   # có cao độ -> gán vào một cụm nam
    # không cao độ, không véc-tơ -> để trống
    cues2 = _cues(8)
    pitches2 = pitches[:7] + [_pitch(0)]
    voiceprint.split_speakers(cues2, embeds, pitches2)
    assert cues2[7].speaker == ""


def test_cum_qua_it_tieng_don_vao_cum_gan():
    m1, m2 = _unit([1, 0, 0, 0]), _unit([0, 1, 0, 0])
    embeds = [m1] * 5 + [m2]
    pitches = [_pitch(110)] * 6
    cues = _cues(6)
    cues[5].end = cues[5].start + 1.5             # chỉ 1,5 giây < MIN_CLUSTER_S
    voiceprint.split_speakers(cues, embeds, pitches)
    assert len({c.speaker for c in cues}) == 1


def test_gioi_han_so_nguoi_moi_gioi():
    n = 9
    embeds = [_unit(np.eye(10)[i]) for i in range(n)]
    cues = _cues(n)
    st = voiceprint.split_speakers(cues, embeds, [_pitch(110)] * n)
    assert len(st["speakers"]) <= voiceprint.MAX_PER_GENDER


def test_nguong_thich_nghi_theo_do_sach_cua_thoai():
    rng = np.random.default_rng(1)
    base = _unit([1, 0, 0, 0, 0, 0])
    clean = np.stack([_unit(base + 0.05 * rng.normal(size=6)) for _ in range(8)])
    noisy = np.stack([_unit(base + 1.2 * rng.normal(size=6)) for _ in range(8)])
    assert voiceprint.adaptive_merge_sim(clean) > voiceprint.adaptive_merge_sim(noisy)
    lo, hi = voiceprint.MIN_MERGE, voiceprint.MAX_MERGE
    assert lo <= voiceprint.adaptive_merge_sim(noisy) <= hi
    assert voiceprint.adaptive_merge_sim(clean[:2]) == voiceprint.MERGE_SIM


def test_nam_quat_to_khong_thanh_vai_nu():
    """Ca thật (trích đoạn LieuTrai): nam chính quát lên 205–220 Hz bị chia sang nhóm nữ thành vai "Nữ 2".
    Véc-tơ giọng vẫn giống nam chính hơn hẳn giống nữ -> phải gộp về nam chính."""
    rng = np.random.default_rng(3)
    m, f = _unit([1, 0, 0, 0, 0]), _unit([0, 1, 0, 0, 0])
    noisy = lambda v: _unit(v + 0.08 * rng.normal(size=5))  # noqa: E731
    embeds = [noisy(m) for _ in range(6)] + [noisy(f) for _ in range(5)] + [noisy(m) for _ in range(2)]
    pitches = [_pitch(120)] * 6 + [_pitch(240)] * 5 + [_pitch(215)] * 2
    cues = _cues(13)
    st = voiceprint.split_speakers(cues, embeds, pitches)
    labels = [c.speaker for c in cues]
    assert labels[11] == labels[12] == labels[0], "câu nam quát to phải về vai nam chính"
    assert len(st["speakers"]) == 2
    assert {v["gender"] for v in st["speakers"].values()} == {"M", "F"}


def test_cau_ngan_gan_theo_vec_to_khong_theo_cao_do():
    m, f = _unit([1, 0, 0, 0]), _unit([0, 1, 0, 0])
    embeds = [m] * 4 + [f] * 4 + [m]
    pitches = [_pitch(120)] * 4 + [_pitch(240)] * 4 + [_pitch(240)]  # câu ngắn cao giọng
    cues = _cues(9)
    cues[8].end = cues[8].start + 0.6  # ngắn hơn MIN_EMBED_S nhưng đủ MIN_ASSIGN_S
    voiceprint.split_speakers(cues, embeds, pitches)
    assert cues[8].speaker == cues[0].speaker


def test_cum_nho_so_voi_tong_thoai_bi_don():
    """Video dài: cụm 5 giây trên 400 giây thoại (dưới 1,5 %) là vai ma -> dồn vào cụm gần nhất."""
    a, b = _unit([1, 0.2, 0, 0]), _unit([0.2, 1, 0, 0])
    n = 80
    embeds = [a] * n + [b]
    cues = _cues(n + 1)
    st = voiceprint.split_speakers(cues, embeds, [_pitch(120)] * (n + 1))
    assert len(st["speakers"]) == 1
    assert voiceprint.MIN_CLUSTER_FRAC * 405 > voiceprint.MIN_CLUSTER_S


def test_repeated_short_replies_can_belong_to_a_different_same_gender_actor():
    a, b, noise = np.eye(3)
    cues = _cues(6)
    for c in cues[3:]:
        c.end = c.start + 0.7
    stats = voiceprint.split_speakers(cues, [a, a, a, b, b, noise], [_pitch(230)] * 6)
    assert len(stats["speakers"]) == 2  # a lone outlier is not a third actor
    assert cues[3].speaker == cues[4].speaker != cues[0].speaker


def test_no_long_cues_or_embeddings_does_not_lose_both_voices(monkeypatch):
    pitches = [_pitch(f) for f in (110, 235, 110, 235)]
    monkeypatch.setattr(voiceprint.G, "measure", lambda *a: pitches)
    for emb, expected in (([np.eye(2)[i % 2] for i in range(4)], "voiceprint"), ([None] * 4, "pitch")):
        cues = _cues(4, dur=0.6)
        monkeypatch.setattr(voiceprint, "embed_cues", lambda *a, **kw: emb)
        speakers, method = voiceprint.identify(None, cues)
        assert method == expected and len(speakers) == 2
        assert cues[0].speaker == cues[2].speaker != cues[1].speaker == cues[3].speaker


def test_editor_examples_separate_similar_voices_without_renumbering(monkeypatch):
    a, b = _unit([1, 0]), _unit([0.85, 0.53])
    cues = _cues(5)
    for c in cues:
        c.speaker = "S7"
    cues[3].speaker, cues[3].speaker_fixed = "S9", True
    cues = [Cue.from_dict(c.to_dict()) for c in cues]  # reopen the saved example
    monkeypatch.setattr(voiceprint.G, "measure", lambda *a: [_pitch(220)] * 5)
    monkeypatch.setattr(voiceprint, "embed_cues", lambda *args, **kw: [a, a, a, b, b])
    voiceprint.identify(None, cues)
    assert [c.speaker for c in cues] == ["S7", "S7", "S7", "S9", "S9"]
    assert cues[3].speaker_fixed
    cues[-1].speaker = ""
    voiceprint.identify(None, cues, use_embeddings=False)
    assert [c.speaker for c in cues] == ["S7", "S7", "S7", "S9", ""]


# ------------------------------------------------------------ một nhân vật = một giọng


def _nguoi(rng, voice, scene, n, noise=1.0):
    """`n` câu của một người: cùng hướng giọng `voice`, lệch nhẹ theo cảnh `scene` (nhạc nền), nhiễu từng câu."""
    return [_unit(voice + 0.3 * scene + noise * rng.standard_normal(voice.size) / np.sqrt(voice.size)) for _ in range(n)]


def test_mot_nguoi_bi_nhac_nen_che_lam_hai_cum_thi_gop_lai():
    """Ca thật (cổ trang): nam chính ra 2 vai, "giọng chung" hai vai giống nhau 0,71 trong khi các câu
    của vai lớn chỉ giống giọng chung của chính nó 0,61 — một nhân vật lồng bằng hai giọng.

    Dựng số liệu chính xác (không ngẫu nhiên): mỗi câu = hướng giọng + hướng cảnh + một trục nhiễu riêng.
    Hai câu cùng cảnh giống nhau 0,39, khác cảnh 0,30 -> gom cụm (ngưỡng 0,35) ra đúng hai cụm theo cảnh;
    "giọng chung" hai cụm giống nhau 0,68, hơn mức các câu cụm lớn giống giọng chung của nó (0,66)."""
    n1, n2 = 16, 10
    d = 3 + n1 + n2
    axis = np.eye(d)
    voice, scenes = axis[0], (axis[1], axis[2])
    embeds = [_unit(voice + np.sqrt(0.3) * scenes[0 if k < n1 else 1] + np.sqrt(2.0) * axis[3 + k]) for k in range(n1 + n2)]
    cues = _cues(len(embeds))
    stats = voiceprint.split_speakers(cues, embeds, [_pitch(120)] * len(embeds), merge_sim=0.35)
    assert len(stats["speakers"]) == 1 and {c.speaker for c in cues} == {"S1"}


def test_hai_nguoi_khac_nhau_thi_khong_gop():
    rng = np.random.default_rng(4)
    d = 256
    a, b, canh = (_unit(rng.standard_normal(d)) for _ in range(3))
    embeds = _nguoi(rng, a, canh, 8, noise=0.5) + _nguoi(rng, b, canh, 6, noise=0.5)
    cues = _cues(len(embeds))
    stats = voiceprint.split_speakers(cues, embeds, [_pitch(120)] * len(embeds))
    assert len(stats["speakers"]) == 2
    assert [c.speaker for c in cues] == ["S1"] * 8 + ["S2"] * 6


def _doi_thoai(lech):
    """A A A [câu ngắn mơ hồ] A A B B B B — câu ngắn nghiêng về B một chút `lech`."""
    rng = np.random.default_rng(5)
    d = 128
    a, b = _unit(rng.standard_normal(d)), _unit(rng.standard_normal(d))
    near = lambda v: _unit(v + 0.15 * rng.standard_normal(d) / np.sqrt(d))  # noqa: E731
    embeds = [near(a), near(a), near(a), _unit((0.5 - lech) * a + (0.5 + lech) * b), near(a), near(a),
              near(b), near(b), near(b), near(b)]
    cues = [Cue(start=i * 3.0, end=i * 3.0 + 2.8, text="x") for i in range(len(embeds))]
    cues[3] = Cue(start=9.0, end=9.7, text="x")       # câu ngắn chen sát giữa hai câu dài
    cues[4] = Cue(start=9.9, end=12.6, text="x")
    voiceprint.split_speakers(cues, embeds, [_pitch(120)] * len(embeds))
    return [c.speaker for c in cues]


def test_cau_ngan_le_loi_khong_nghieng_ro_ve_vai_khac_thi_theo_hai_ben():
    """Nhân vật không đổi giọng giữa chừng chỉ vì một câu 0,7 giây nghe hơi giống người kia."""
    assert _doi_thoai(0.02)[:6] == ["S1"] * 6


def test_cau_ngan_nghieng_ro_ve_vai_khac_thi_giu_la_loi_chen_cua_nguoi_kia():
    labels = _doi_thoai(0.3)
    assert labels[3] == "S2" and labels[:3] == ["S1"] * 3 and labels[4:6] == ["S1"] * 2
