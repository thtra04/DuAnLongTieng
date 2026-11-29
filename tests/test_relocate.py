"""Thư mục data mở bằng máy khác (Windows -> Docker /data): đường dẫn cũ trong state.json vẫn tìm ra file."""
from backend import config


def test_doi_duong_dan_windows_ve_thu_muc_data_hien_tai(tmp_path, monkeypatch):
    up, jobs = tmp_path / "uploads", tmp_path / "jobs"
    monkeypatch.setattr(config, "UPLOAD_DIR", up)
    monkeypatch.setattr(config, "JOB_DIR", jobs)
    (up / "ab12").mkdir(parents=True)
    (up / "ab12" / "phim.mp4").write_bytes(b"x")
    (jobs / "j1" / "source").mkdir(parents=True)
    (jobs / "j1" / "source" / "goc.mp4").write_bytes(b"x")

    old = r"D:\B-KIEMTIEN\0002 FILM+VIDEO\tool_video\data\uploads\ab12\phim.mp4"
    assert config.relocate(old) == str(up / "ab12" / "phim.mp4")
    assert config.relocate("/data/jobs/j1/source/goc.mp4") == str(jobs / "j1" / "source" / "goc.mp4")
    # không thấy file ở chỗ mới thì giữ nguyên (các chỗ khác còn tự tìm lại theo media_id)
    missing = r"D:\x\data\uploads\khong\co.mp4"
    assert config.relocate(missing) == missing
    assert config.relocate("") == ""

    state = {"video_path": old, "cfg": {"video_path": old}}
    config.localize_state(state)
    assert state["video_path"] == state["cfg"]["video_path"] == str(up / "ab12" / "phim.mp4")
