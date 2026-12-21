"""Kiểm thử HP-5 — vòng lặp đóng về ngân sách thời gian."""

from __future__ import annotations

import pytest

from backend.core import budget
from backend.core.budget import assess, over_budget, run_loop, target_syllables, window_seconds
from backend.core.duration import DurationModel
from backend.core.subtitles import Cue


def c(start, end, text, text2):
    return Cue(start=start, end=end, text=text, text2=text2)


class MoHinhGia(DurationModel):
    """Mỗi âm tiết 0,25 s — dễ tính bằng tay."""

    def __init__(self):
        super().__init__(weights=[1.0], meta={})

    def predict(self, text):
        from backend.core.duration import syllables
        return syllables(text) * 0.25


def cat_ngan(requests):
    """Bộ rút gọn giả: giữ đúng số âm tiết được yêu cầu."""
    out = []
    for r in requests:
        words = r["text"].split()
        out.append(" ".join(words[: r["target_syllables"]]) + ".")
    return out


# ------------------------------------------------------------ ngân sách


def test_ngan_sach_gom_khung_va_khoang_lang_sau():
    cues = [c(0, 2, "a", "a"), c(5, 6, "b", "b")]
    # khung 2s + (5 - 2 - 0.02) khoảng lặng sau
    assert window_seconds(cues, [0]) == pytest.approx(2 + 2.98 + 0.0, abs=1e-6)


def test_cue_cuoi_duoc_cong_hai_giay():
    cues = [c(0, 2, "a", "a")]
    assert window_seconds(cues, [0]) == pytest.approx(2 + (2.0 - 0.02), abs=1e-6)


def test_hai_cau_khong_muon_cung_khoang_lang():
    cues = [c(0, 1, "a", "a"), c(1.05, 2, "b", "b")]
    assert window_seconds(cues, [0]) == pytest.approx(1.03)
    assert window_seconds(cues, [1]) == pytest.approx((2 - 1.05) + 1.98)


def test_khung_doc_dung_o_moc_sau_hoac_cuoi_video_ke_ca_phu_de_chong_nhau():
    cues = [c(0, 2, "a", "a"), c(1, 3, "b", "b")]
    assert window_seconds(cues, [0]) == 1
    assert window_seconds(cues, [1], video_duration=1.25) == .25


# ------------------------------------------------------------ đánh giá


def test_danh_gia_tung_nhom():
    # Hai câu riêng (nguồn có dấu chấm) nhưng sát nút (1,1s): câu đầu không mượn
    # được khoảng lặng phía sau. Nguồn không có dấu chấm thì group_cues gộp chung.
    cues = [c(0, 1, "x.", "một hai ba bốn năm sáu bảy tám"), c(1.1, 2, "y.", "ngắn")]
    items = assess(cues, MoHinhGia())
    assert len(items) == 2
    assert items[0]["predicted"] == 2.0 and items[0]["over"] > 0
    assert items[1]["over"] < 0


def test_khoang_lang_phia_sau_khong_con_duoc_lan_het():
    """Diễn viên nói 1 s rồi im 4 s: câu đọc 2 s KHÔNG còn được coi là vừa.

    Bản cũ cho lấn hết khoảng lặng nên tiếng lồng dứt sau diễn viên cả giây — đúng cái
    người dùng nghe ra là "lồng tiếng chậm hơn bản gốc".
    """
    cues = [c(0, 1, "x", "một hai ba bốn năm sáu bảy tám"), c(5, 6, "y", "ngắn")]
    item = assess(cues, MoHinhGia())[0]
    assert item["over"] > 0
    assert item["budget"] == pytest.approx((1 + 0.12 + 0.35) * 1.2, abs=1e-3)


def test_ngan_sach_khong_vuot_moc_cau_ke():
    """Câu kế sát nút thì ngân sách dừng ở mốc đó, không cộng thêm phần trễ cho phép."""
    cues = [c(0, 1, "x.", "một hai"), c(1.05, 2, "y.", "ba")]
    assert budget.budget_seconds(cues, [0]) == pytest.approx(1.03 * 1.2, abs=1e-6)


def test_bo_qua_cue_chua_co_ban_dich():
    cues = [c(0, 1, "x", ""), c(2, 3, "y", "có")]
    assert len(assess(cues, MoHinhGia())) == 1


def test_loc_cau_vuot_co_dung_sai():
    items = [{"budget": 1.0, "ratio": 1.03}, {"budget": 1.0, "ratio": 1.2}, {"budget": 0, "ratio": 9}]
    assert over_budget(items) == [items[1]]


def test_so_am_tiet_muc_tieu_luon_nho_hon_hien_tai():
    it = {"syllables": 10, "budget": 1.0, "predicted": 2.5}
    t = target_syllables(it)
    assert 1 <= t < 10
    assert t == int(10 * 1.0 / 2.5 * 0.92)


# ------------------------------------------------------------ vòng lặp


def test_vong_lap_rut_gon_cau_vuot():
    cues = [c(0, 1.0, "x.", "một hai ba bốn năm sáu bảy tám chín mười"), c(1.05, 6, "y.", "ổn")]
    stats = run_loop(cues, cat_ngan, MoHinhGia())
    assert stats["over_before"] == 1
    assert stats["over_after"] == 0
    assert stats["tightened"] >= 1 and stats["passes"] >= 1
    assert len(cues[0].text2.split()) < 10


def test_khong_dong_toi_cau_da_vua():
    cues = [c(0, 5, "x", "ngắn thôi"), c(10, 11, "y", "ổn")]
    goc = [k.text2 for k in cues]
    stats = run_loop(cues, cat_ngan, MoHinhGia())
    assert stats["over_before"] == 0 and stats["tightened"] == 0
    assert [k.text2 for k in cues] == goc


def test_toi_da_hai_luot():
    cues = [c(0, 0.3, "x", " ".join(["từ"] * 40))]
    goi = []

    def lì(requests):
        goi.append(len(requests))
        return [r["text"] for r in requests]  # không rút gọn gì -> vẫn vượt

    stats = run_loop(cues, lì, MoHinhGia(), max_passes=2)
    assert stats["passes"] == 1, "không rút được gì thì dừng ngay, khỏi gọi API lần hai vô ích"
    assert stats["over_after"] == 1 and stats["unresolved"]


def test_hai_luot_khi_luot_dau_chua_du():
    cues = [c(0, 0.5, "x", " ".join(["từ"] * 20))]

    def cat_tung_chut(requests):
        return [" ".join(r["text"].split()[:-4]) + "." for r in requests]

    stats = run_loop(cues, cat_tung_chut, MoHinhGia(), max_passes=2)
    assert stats["passes"] == 2


def test_khong_co_cach_rut_gon_thi_chi_do_va_bao():
    cues = [c(0, 0.5, "x", " ".join(["từ"] * 20))]
    log = []
    stats = run_loop(cues, None, MoHinhGia(), on_log=log.append)
    assert stats["over_before"] == 1 and stats["over_after"] == 1
    assert stats["unresolved"][0]["lines"] == "1"
    assert any("atempo" in ln for ln in log)


def test_ban_dich_rut_gon_duoc_chia_lai_vao_tung_cue():
    # cue 0 và 1 là hai mảnh của MỘT câu (nguồn chỉ kết thúc ở cue 1) -> một nhóm;
    # cue 2 là câu khác, sát nút để nhóm đầu không mượn được khoảng lặng.
    cues = [
        c(0.0, 0.5, "aaaa", "một hai ba bốn năm"),
        c(0.5, 1.0, "bbbb.", "sáu bảy tám chín mười"),
        c(1.05, 10, "c.", "ổn"),
    ]
    from backend.core.duration import syllables

    truoc = syllables(cues[0].text2) + syllables(cues[1].text2)
    stats = run_loop(cues, cat_ngan, MoHinhGia())
    assert stats["over_before"] == 1 and stats["tightened"] == 1
    assert cues[0].text2 and cues[1].text2, "cả hai cue của nhóm đều phải còn chữ"
    assert syllables(cues[0].text2) + syllables(cues[1].text2) < truoc


def test_loi_cua_bo_rut_gon_khong_lam_sap():
    cues = [c(0, 0.3, "x", " ".join(["từ"] * 30))]

    def hong(requests):
        raise RuntimeError("API chết")

    stats = run_loop(cues, hong, MoHinhGia())
    assert stats["over_after"] == 1


def test_bao_khi_chua_co_mo_hinh_that():
    cues = [c(0, 5, "x", "ngắn")]
    log = []
    stats = run_loop(cues, None, DurationModel(), on_log=log.append)
    assert stats["model_trained"] is False
    assert any("ước lượng thô" in ln for ln in log)


def test_du_doan_theo_giong_cua_nhan_vat():
    """Giọng gán cho nhân vật được truyền vào mô hình; nhân vật chưa gán dùng giọng chung."""
    from backend.core.subtitles import Cue

    seen = []

    class GhiGiong:
        trained = True

        def predict(self, text, voice=""):
            seen.append(voice)
            return 0.5

    cues = [Cue(0.0, 2.0, "a", "Xin chào", speaker="S1"),
            Cue(5.0, 7.0, "b", "Tạm biệt", speaker="S2")]
    budget.assess(cues, GhiGiong(), voice="Ngọc Linh", voice_map={"S1": "Minh Đức"})
    assert seen == ["Minh Đức", "Ngọc Linh"]
