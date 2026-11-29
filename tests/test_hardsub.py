"""Kiểm thử dò & che phụ đề nung sẵn (backend/core/hardsub.py).

Khung hình tổng hợp: nền có vân, "phụ đề" là các nét trắng mảnh viền đen ở một
dải ngang, đổi nội dung theo từng câu — đúng như phụ đề thật. Ngưỡng của bộ dò
được chọn trên video thật (3 video có phụ đề, 2 bản cắt bỏ phụ đề; xem docstring
của module); ở đây giữ cho các trường hợp then chốt không bị hỏng về sau.
"""

from __future__ import annotations

import numpy as np
import pytest

from backend.core import hardsub
from backend.core.pipeline import analyze_steps
from backend.core.subtitles import Cue

H, W = 270, 480


def _scene(rng, busy: bool = False) -> np.ndarray:
    """Nền: mảng màu trung bình, có thêm hình khối viền đen nếu `busy` (kiểu hoạt hình)."""
    f = np.full((H, W), 90, np.uint8) + rng.integers(0, 25, (H, W), dtype=np.uint8)
    if busy:
        for _ in range(30):
            y, x = rng.integers(0, H - 30), rng.integers(0, W - 30)
            hh, ww = rng.integers(10, 30, 2)
            f[y:y + hh, x:x + ww] = 225                      # mảng sáng to (áo trắng)
            f[y:y + hh, x] = f[y:y + hh, x + ww - 1] = 20    # viền đen
            f[y, x:x + ww] = f[y + hh - 1, x:x + ww] = 20
    return f


def _text(f: np.ndarray, rng, y0: int, center: float = 0.5, n: int = 9, seed_text=None) -> None:
    """Vẽ một "câu" phụ đề: n chữ, mỗi chữ vài nét trắng mảnh có viền đen."""
    r = np.random.default_rng(seed_text) if seed_text is not None else rng
    cw, gap = 14, 3
    x0 = int(center * W - n * (cw + gap) / 2)
    for k in range(n):
        cx = x0 + k * (cw + gap)
        for _ in range(4):
            if r.random() < 0.5:   # nét ngang
                yy, xa = y0 + r.integers(1, 12), cx + r.integers(0, 6)
                f[yy - 1:yy + 2, xa - 1:xa + 9] = 15
                f[yy, xa:xa + 8] = 250
            else:                  # nét dọc
                xx, ya = cx + r.integers(1, 12), y0 + r.integers(0, 5)
                f[ya - 1:ya + 9, xx - 1:xx + 2] = 15
                f[ya:ya + 8, xx] = 250


def _frames(text=True, busy=False, center=0.5, same_text=False, n=20, y0=215):
    rng = np.random.default_rng(3)
    out = []
    for i in range(n):
        f = _scene(rng, busy)
        if text:
            _text(f, rng, y0, center, seed_text=7 if same_text else None)
        out.append(f)
    return out


# ------------------------------------------------------------------ dò


def test_tim_dung_dai_phu_de_doi_chu_theo_cau():
    r = hardsub.find_band(_frames())
    assert r["found"], r
    assert r["y0"] <= 214 / H and 228 / H <= r["y1"], "dải phải trùm hết dòng chữ (hàng 214–228)"
    assert r["y1"] - r["y0"] < 0.2
    assert r["x0"] < 0.4 and r["x1"] > 0.6 and abs((r["x0"] + r["x1"]) / 2 - 0.5) < 1e-3


def test_tim_duoc_ca_tren_nen_hoat_hinh_nhieu_net():
    r = hardsub.find_band(_frames(busy=True))
    assert r["found"] and r["y0"] <= 215 / H <= r["y1"], r


def test_khong_co_phu_de_thi_khong_bao_nham():
    assert not hardsub.find_band(_frames(text=False))["found"]
    assert not hardsub.find_band(_frames(text=False, busy=True))["found"]


def test_mot_dong_phu_de_keo_dai_qua_nhieu_cau_van_nhan_ra():
    """Đo thật (clip luyện thoại bilibili): Whisper chia một dòng nung sẵn thành 2–3 câu, nên
    khung lấy mẫu liền nhau thấy cùng một dòng — so khung liền sau chỉ được 0,30, lọt ngưỡng."""
    rng = np.random.default_rng(3)
    frames = []
    for i in range(21):
        f = _scene(rng)
        _text(f, rng, 215, seed_text=100 + i // 3)  # mỗi dòng chữ đứng qua 3 câu
        frames.append(f)
    r = hardsub.find_band(frames)
    assert r["found"] and r["y0"] <= 215 / H <= r["y1"], r


def test_clip_ghep_nhieu_phim_phu_de_o_hai_do_cao_van_nhan_ra():
    """Đo thật (BV1yX4y1C7zP, clip ghép thoại nhiều phim): mỗi phim để phụ đề một độ cao, xen
    cảnh không chữ -> điểm chỉ 0,3996, ngưỡng 0,4 cũ bỏ sót. Phải che được cả hai độ cao."""
    rng = np.random.default_rng(5)
    frames = []
    for y in [215] * 8 + [None] * 4 + [245] * 8 + [None] * 4 + [215, None] * 6:
        f = _scene(rng)
        if y is not None:
            _text(f, rng, y)
        frames.append(f)
    r = hardsub.find_band(frames)
    assert r["found"] and 0.3 <= r["score"] < 0.4, r
    assert r["y0"] <= 215 / H and (245 + 12) / H <= r["y1"], r


def test_logo_dung_yen_khong_phai_phu_de():
    """Chữ không đổi qua các câu (logo, tên kênh) thì không che — nó không phải phụ đề."""
    assert not hardsub.find_band(_frames(same_text=True))["found"]


def test_chu_lech_mot_ben_khong_phai_phu_de():
    r = hardsub.find_band(_frames(center=0.2))
    assert not r["found"] and "canh giữa" in r["reason"]


def test_qua_it_cau_thoai_thi_khong_do():
    r = hardsub.find_band(_frames(n=3))
    assert not r["found"] and "Quá ít" in r["reason"]


def test_net_manh_moi_tinh_mang_sang_to_thi_bo():
    f = np.full((60, 60), 80, np.uint8)
    f[10:40, 10:40] = 230                     # mảng sáng to viền đen
    f[10:40, 9] = f[10:40, 40] = 10
    f[50, 5:55] = 250                         # nét chữ mảnh viền đen
    f[49, 5:55] = f[51, 5:55] = 10
    m = hardsub.text_mask(f)
    assert m[50, 10:50].all(), "nét mảnh phải được giữ"
    assert not m[15:35, 15:35].any(), "lòng mảng sáng to không phải nét chữ"


def test_moc_lay_khung_o_giua_cau_va_gioi_han_so_luong():
    cues = [Cue(i * 2.0, i * 2.0 + 1.5, "x") for i in range(100)] + [Cue(500, 500.3, "ngắn")]
    t = hardsub.sample_times(cues)
    assert len(t) == hardsub.MAX_FRAMES and t == sorted(t)
    assert t[0] == 0.75 and 500.15 not in t


# ------------------------------------------------------------------ che


def test_clean_mask_kiem_tra_dau_vao():
    assert hardsub.clean_mask(None) is None
    assert hardsub.clean_mask({"mode": "xoa", "y0": 0.8, "y1": 0.9}) is None
    assert hardsub.clean_mask({"mode": "blur", "y0": "a", "y1": 0.9}) is None
    assert hardsub.clean_mask({"mode": "blur", "y0": 0.8, "y1": 0.801}) is None, "dải quá mỏng"
    m = hardsub.clean_mask({"mode": "box", "y0": 1.4, "y1": 0.8, "x0": -1, "x1": 0.7})
    assert m == {"mode": "box", "y0": 0.8, "y1": 1.0, "x0": 0.0, "x1": 0.7}


@pytest.mark.parametrize("mode,dark", [("blur", "0.28"), ("box", "0.85")])
def test_bo_loc_che_dung_toa_do_chan(mode, dark):
    vf = hardsub.mask_filter({"mode": mode, "y0": 0.77, "y1": 0.84, "x0": 0.3, "x1": 0.7}, 1920, 1080)
    assert "crop=768:76:576:830" in vf and "gblur" in vf and f"black@{dark}" in vf
    assert vf.endswith("overlay=576:830"), "một đầu ra để nối tiếp bộ lọc subtitles"


def test_nung_co_che_thi_bo_loc_che_dung_truoc_phu_de(tmp_path, monkeypatch):
    from backend.core import media

    seen = {}
    monkeypatch.setattr(media, "probe", lambda v: {"duration": 5.0, "width": 1280, "height": 720})
    monkeypatch.setattr(media, "run_ffmpeg_progress", lambda args, dur, cb, cwd=None: seen.update(args=args))
    ass = tmp_path / "burn.ass"
    ass.write_text("x", encoding="utf-8")
    mask = {"mode": "blur", "y0": 0.77, "y1": 0.84, "x0": 0.3, "x1": 0.7}
    media.burn_subtitles(tmp_path / "v.mp4", ass, tmp_path / "o.mp4", mask=mask)
    vf = seen["args"][seen["args"].index("-vf") + 1]
    assert vf.index("gblur") < vf.index("subtitles=burn.ass")

    media.burn_subtitles(tmp_path / "v.mp4", ass, tmp_path / "o.mp4")
    assert seen["args"][seen["args"].index("-vf") + 1] == "subtitles=burn.ass"


def test_buoc_do_luon_co_khi_phan_tich():
    keys = [s.key for s in analyze_steps({"source_type": "file", "sub_mode": "auto", "translate": True})]
    assert keys.index("asr") < keys.index("hardsub") < keys.index("translate")


def test_api_do_lai_du_an_khong_ton_tai(tmp_db, studio_client):
    assert studio_client.post("/api/projects/khongco/hardsub").status_code == 404


# ---------------------------------------------- che đủ câu dài và phụ đề song ngữ


def test_che_theo_cau_dai_khong_theo_cau_trung_binh():
    """Đo thật (recap bilibili): câu thường ±23 % bề ngang, 1/10 số câu tới ±41 % — lộ mép."""
    rng = np.random.default_rng(3)
    frames = []
    for i in range(30):
        f = _scene(rng)
        _text(f, rng, 215, n=12, seed_text=200 + i)
        if i % 5 == 0:   # 1/5 số câu dài: hai đầu chỉ có nét thưa (ngoặc kép, chữ cuối câu)
            _text(f, rng, 215, center=0.09, n=1, seed_text=500 + i)
            _text(f, rng, 215, center=0.91, n=1, seed_text=600 + i)
        frames.append(f)
    r = hardsub.find_band(frames)
    assert r["found"] and r["x0"] <= 0.08 and r["x1"] >= 0.92, r      # cách cũ: chỉ ~0,2–0,8


def test_che_ca_dong_phu_de_di_kem_cua_phu_de_song_ngu():
    """Đo thật (phim "Carol" trên bilibili): dòng Trung mảnh nên điểm thấp, chỉ dòng Anh được che."""
    rng = np.random.default_rng(3)
    frames = []
    for i in range(30):
        f = _scene(rng)
        _text(f, rng, 215, seed_text=300 + i)                        # dòng chính, đổi theo câu
        if i % 3 == 0:                                               # dòng đi kèm ở trên, thưa hơn
            _text(f, rng, 195, n=7, seed_text=900 + i)
        frames.append(f)
    r = hardsub.find_band(frames)
    assert r["found"] and r["y0"] <= 195 / H and r["y1"] >= 228 / H, r


def test_khong_gop_nen_canh_lam_tam_lam_dong_di_kem():
    """Nền cảnh có nét lác đác quanh phụ đề nhưng không đổi theo câu thì không gộp."""
    rng = np.random.default_rng(3)
    clutter = np.random.default_rng(55)
    frames = []
    for i in range(30):
        f = _scene(rng)
        _text(f, rng, 215, seed_text=400 + i)
        _text(f, clutter, 245, n=5, seed_text=77)                    # cùng một "vật" ở mọi khung
        frames.append(f)
    r = hardsub.find_band(frames)
    assert r["found"] and r["y1"] < 245 / H, r


# ------------------------------------- chỉ che lúc có chữ cũ (đo thật 28/11/2026: phim Nhật
# 2:16 bị một vệt mờ to ở đáy suốt cả video, kể cả cảnh không có chữ nào)


def test_gop_doan_che_va_gioi_han_so_doan():
    assert hardsub.merge_spans([(5, 6), (1, 2), (2.5, 3)], join=1.0) == [(1, 3), (5, 6)]
    many = [(i * 3.0, i * 3.0 + 1) for i in range(1000)]
    out = hardsub.merge_spans(many, join=1.0, limit=300)
    assert len(out) <= 300 and out[0][0] == 0 and out[-1][1] == many[-1][1]


def test_bo_loc_chi_bat_lop_mo_trong_cac_doan_can_che():
    base = {"mode": "blur", "y0": 0.77, "y1": 0.84, "x0": 0.3, "x1": 0.7}
    vf = hardsub.mask_filter({**base, "spans": [(1.0, 2.5), (10, 12.25)]}, 1920, 1080)
    assert vf.endswith("overlay=576:830:enable='between(t,1.00,2.50)+between(t,10.00,12.25)'")
    assert hardsub.mask_filter({**base, "spans": []}, 1920, 1080).endswith(":enable='0'")
    assert hardsub.mask_filter(base, 1920, 1080).endswith("overlay=576:830"), "không quét được -> che suốt"


def _video_co_chu(path, seconds=6, fps=10, chu_tu=2.0, chu_den=4.0):
    """Video thật (ffmpeg): nền vân, phụ đề đổi chữ mỗi khung từ `chu_tu` tới `chu_den` giây."""
    import subprocess

    from backend.core import media

    rng = np.random.default_rng(1)
    raw = bytearray()
    for i in range(seconds * fps):
        f = _scene(rng)
        if chu_tu <= i / fps < chu_den:
            _text(f, rng, 215)
        raw += f.tobytes()
    subprocess.run([media.ffmpeg_exe(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray",
                    "-s", f"{W}x{H}", "-r", str(fps), "-i", "-", "-c:v", "libx264", "-qp", "0",
                    "-pix_fmt", "yuv444p", str(path)], input=bytes(raw), check=True)
    return {"width": W, "height": H, "duration": float(seconds)}


def test_quet_dai_tim_dung_luc_co_chu_cu(workdir):
    info = _video_co_chu(workdir / "v.mp4")
    band = {"y0": 205 / H, "y1": 235 / H, "x0": 0.2, "x1": 0.8}
    times = hardsub.text_times(workdir / "v.mp4", band, info, fps=5)
    assert times and 1.8 <= min(times) and max(times) <= 4.0
    assert len(times) >= 8, "2 giây có chữ, quét 5 khung/giây"


def test_doan_che_gom_luc_co_chu_cu_va_luc_phu_de_moi(workdir):
    info = _video_co_chu(workdir / "v.mp4")
    band = {"mode": "blur", "y0": 205 / H, "y1": 235 / H, "x0": 0.2, "x1": 0.8}
    spans = hardsub.mask_spans(workdir / "v.mp4", band, info, [Cue(6.5, 7.0, "", "Xin chào")])
    assert len(spans) == 2
    (a, b), (c, d) = spans
    assert a <= 2.0 and 4.0 <= b < 4.8, "che trùm lúc có chữ cũ, không lan cả video"
    assert c <= 6.5 and d >= 7.0, "lúc phụ đề mới hiện cũng che làm nền cho chữ"
    # hai đoạn sát nhau (< 1 s) thì che liền, khỏi nhấp nháy
    assert len(hardsub.mask_spans(workdir / "v.mp4", band, info, [Cue(5.0, 5.5, "", "Xin chào")])) == 1


def test_khong_quet_duoc_thi_che_suot_video(monkeypatch):
    def hong(*a, **k):
        raise RuntimeError("không đọc được video")

    monkeypatch.setattr(hardsub, "text_events", hong)
    band = {"mode": "blur", "y0": 0.8, "y1": 0.9, "x0": 0.2, "x1": 0.8}
    assert hardsub.mask_spans("v.mp4", band, {"width": 480, "height": 270}, []) is None
    assert hardsub.mask_plan("v.mp4", band, {"width": 480, "height": 270}, []) is None


# ---------------------------- che tự tối ưu: ô co theo từng câu chữ cũ (28/11/2026, đo thật:
# vùng mờ còn 40 % phim Nhật, 63 % recap, 68 % talk show so với che cả dải suốt video; quét kiểm
# 10 khung/giây không thấy khung nào lộ chữ cũ)


def _video_hai_cau(path, fps=10):
    """0–2 s không chữ · 2–4 s câu ngắn (4 chữ) · 4–6 s không chữ · 6–8 s câu dài (14 chữ) · 8–10 s không chữ."""
    import subprocess

    from backend.core import media

    rng = np.random.default_rng(2)
    raw = bytearray()
    for i in range(10 * fps):
        t = i / fps
        f = _scene(rng)
        if 2 <= t < 4:
            _text(f, rng, 215, n=4, seed_text=11)    # phụ đề thật đứng yên suốt câu
        elif 6 <= t < 8:
            _text(f, rng, 215, n=14, seed_text=12)
        raw += f.tobytes()
    subprocess.run([media.ffmpeg_exe(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray",
                    "-s", f"{W}x{H}", "-r", str(fps), "-i", "-", "-c:v", "libx264", "-qp", "0",
                    "-pix_fmt", "yuv444p", str(path)], input=bytes(raw), check=True)
    return {"width": W, "height": H, "duration": 10.0}


BAND = {"mode": "blur", "y0": 205 / H, "y1": 235 / H, "x0": 0.05, "x1": 0.95}


def test_be_ngang_chu_khong_tinh_vat_sang_xa_cum_chu():
    cols = np.array(list(range(200, 281)) + [470, 471])   # chữ giữa khung + 2 cột sáng ở mép phải
    assert hardsub._text_half(cols, 480) == pytest.approx(41 / 480)
    assert hardsub._text_half(np.array([]), 480) == 0.0


def test_moi_cau_mot_o_dung_co_chi_bat_luc_cau_do_hien(workdir):
    info = _video_hai_cau(workdir / "v.mp4")
    cues = [Cue(2.0, 4.0, "", "Câu ngắn"), Cue(6.0, 8.0, "", "Câu dài hơn nhiều")]
    plan = hardsub.mask_plan(workdir / "v.mp4", BAND, info, cues, fps=5)
    assert plan["stats"]["mode"] == "boxes" and len(plan["boxes"]) == 2, plan["stats"]
    short, long_ = sorted(plan["boxes"], key=lambda b: b["x1"] - b["x0"])
    assert short["x1"] - short["x0"] < 0.5 * (long_["x1"] - long_["x0"]), "câu ngắn thì ô che nhỏ"
    assert all(a >= 1.3 and b <= 4.8 for a, b in short["spans"]), short["spans"]
    assert all(a >= 5.3 and b <= 8.8 for a, b in long_["spans"]), long_["spans"]
    assert plan["stats"]["area_ratio"] < 0.5, "không che suốt 10 s cả dải"


def test_cau_noi_lien_nhau_khong_nhap_nhay_va_cung_bat_o_cho_chuyen():
    evs = [{"start": 1.0, "end": 2.0}, {"start": 2.4, "end": 3.0}, {"start": 6.0, "end": 7.0}]
    sp = hardsub._timeline_spans(evs, 0.2)
    assert sp[0][1] >= sp[1][0] + 0.2, "chỗ chuyển câu hai ô cùng bật"
    assert sp[1][1] == pytest.approx(3.0 + hardsub.SPAN_PAD) and sp[2][0] == pytest.approx(6.0 - hardsub.SPAN_PAD)


def test_quet_khong_dang_tin_thi_che_ca_dai_theo_thoi_gian(workdir):
    """Phụ đề mới có suốt 30 s nhưng chữ cũ chỉ quét thấy ~4 s -> không tin bộ quét, che cả dải."""
    info = _video_hai_cau(workdir / "v.mp4")
    plan = hardsub.mask_plan(workdir / "v.mp4", BAND, info, [Cue(0.0, 30.0, "", "x" * 30)], fps=5)
    assert plan["stats"]["mode"] == "band" and "spans" in plan and "boxes" not in plan


def test_bo_loc_nhieu_o_chay_duoc_that_bang_ffmpeg(workdir):
    import subprocess

    from backend.core import media

    info = _video_hai_cau(workdir / "v.mp4")
    plan = hardsub.mask_plan(workdir / "v.mp4", BAND, info, [Cue(2, 4, "", "a"), Cue(6, 8, "", "b")], fps=5)
    vf = hardsub.mask_filter({"mode": "blur", **BAND, "boxes": plan["boxes"]}, W, H)
    assert vf.count("gblur") == len(plan["boxes"]) and "enable='between(t," in vf
    out = subprocess.run([media.ffmpeg_exe(), "-v", "error", "-i", str(workdir / "v.mp4"), "-vf", vf,
                          "-f", "null", "-"], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
