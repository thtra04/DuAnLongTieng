"""bilibili chặn yt-dlp bằng HTTP 412 (đo thật 27/11/2026, máy chạy VPN) -> tải thẳng qua API phát."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.core import media

URL = "https://www.bilibili.com/video/BV19ayrzqEQN"
LOI_412 = Exception("ERROR: [BiliBili] 19ayrzqEQN: Unable to download webpage: HTTP Error 412: Precondition Failed")

PAGES = [{"page": 1, "cid": 111, "part": "Tập 1", "duration": 223},
         {"page": 2, "cid": 222, "part": "Tập 2", "duration": 180}]
PLAY = {"dash": {
    "video": [{"id": 32, "height": 480, "codecs": "hev1.1", "bandwidth": 900, "baseUrl": "http://cdn/v-hevc"},
              {"id": 32, "height": 480, "codecs": "avc1.64", "bandwidth": 800, "baseUrl": "http://cdn/v-avc",
               "backupUrl": ["http://cdn2/v-avc"]},
              {"id": 16, "height": 360, "codecs": "avc1.64", "bandwidth": 400, "baseUrl": "http://cdn/v-360"}],
    "audio": [{"id": 30216, "bandwidth": 64, "baseUrl": "http://cdn/a-64"},
              {"id": 30280, "bandwidth": 192, "baseUrl": "http://cdn/a-192"}]}}


def test_chi_coi_la_bi_chan_khi_la_link_bilibili_va_loi_412():
    assert media._bili_blocked(URL, LOI_412)
    assert not media._bili_blocked(URL, Exception("HTTP Error 404: Not Found"))
    assert not media._bili_blocked("https://youtu.be/x", LOI_412)


@pytest.fixture
def api(monkeypatch):
    calls = []

    def fake(path):
        calls.append(path)
        return PAGES if "pagelist" in path else PLAY

    monkeypatch.setattr(media, "_bili_api", fake)
    return calls


def test_kiem_tra_link_nhieu_phan_qua_api(api):
    info = media._bili_list_parts(URL, 500)
    assert info["multi"] and info["count"] == 2
    assert [p["title"] for p in info["parts"]] == ["Tập 1", "Tập 2"]


def test_tai_chon_h264_cao_nhat_va_tieng_tot_nhat_roi_ghep(api, monkeypatch, workdir):
    fetched, cmds = [], []
    monkeypatch.setattr(media, "_content_length", lambda url, headers, opener=None: 1000)

    def fetch(url, headers, dest, size, on_progress=None, **kw):
        assert headers["Referer"] == "https://www.bilibili.com/"  # CDN bilibili đòi Referer
        if url == "http://cdn/v-avc":
            raise media.MediaError("CDN chính hỏng")
        fetched.append(url)
        Path(dest).write_bytes(b"x" * size)

    monkeypatch.setattr(media, "_fetch_ranges", fetch)
    monkeypatch.setattr(media, "run", lambda cmd, cwd=None: cmds.append(cmd) or Path(cmd[-1]).write_bytes(b"mp4"))
    logs = []
    out = media._bili_download(URL + "?p=2", workdir, None, None, logs.append)
    assert out.name == "BV19ayrzqEQN.mp4" and out.exists()
    assert "cid=222" in api[-1]  # ?p=2 -> phần 2
    assert fetched == ["http://cdn2/v-avc", "http://cdn/a-192"]  # link dự phòng khi CDN chính hỏng
    assert not list(workdir.glob("*.part"))
    assert any("480p" in m for m in logs)


def test_video_can_dang_nhap_thi_bao_ro(monkeypatch, workdir):
    monkeypatch.setattr(media, "_bili_api", lambda path: PAGES if "pagelist" in path else {})
    with pytest.raises(media.MediaError, match="đăng nhập"):
        media._bili_download(URL, workdir, None, None, None)


def test_download_url_tu_chuyen_sang_api_khi_bi_412(monkeypatch, workdir):
    import yt_dlp

    class YDL:
        def __init__(self, opts):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=True):
            raise yt_dlp.utils.DownloadError(str(LOI_412))

    monkeypatch.setattr(yt_dlp, "YoutubeDL", YDL)
    monkeypatch.setattr(media, "_bili_download", lambda url, outdir, part, p, log: Path(outdir) / "ok.mp4")
    assert media.download_url(URL, workdir).name == "ok.mp4"
    monkeypatch.setattr(media, "_bili_list_parts", lambda url, limit: {"multi": False, "title": "t"})
    assert media.list_parts(URL)["title"] == "t"


def test_link_co_p_tro_dung_mot_phan(api):
    info = media._bili_list_parts(URL + "?p=2", 500)
    assert not info["multi"] and info["title"] == "Tập 2" and info["duration"] == 180


def _tai_gia(monkeypatch, play):
    fetched, cmds = [], []
    monkeypatch.setattr(media, "_bili_api", lambda path: PAGES if "pagelist" in path else play)
    monkeypatch.setattr(media, "_content_length", lambda url, headers, opener=None: 10)

    def fetch(url, headers, dest, size, on_progress=None, **kw):
        fetched.append(url)
        Path(dest).write_bytes(b"x" * size)

    monkeypatch.setattr(media, "_fetch_ranges", fetch)
    monkeypatch.setattr(media, "run", lambda cmd, cwd=None: cmds.append(cmd) or Path(cmd[-1]).write_bytes(b"mp4"))
    return fetched, cmds


def test_video_doc_khong_bi_mat_hinh(monkeypatch, workdir):
    fetched, _ = _tai_gia(monkeypatch, {"dash": {
        "video": [{"width": 1080, "height": 1920, "codecs": "avc1", "bandwidth": 9, "baseUrl": "http://v"}],
        "audio": [{"bandwidth": 1, "baseUrl": "http://a"}]}})
    media._bili_download(URL, workdir, None, None, None)
    assert fetched == ["http://v", "http://a"]


def test_video_cu_nhieu_doan_tai_du_roi_noi(monkeypatch, workdir):
    fetched, cmds = _tai_gia(monkeypatch, {"durl": [{"url": "http://s1"}, {"url": "http://s2"}]})
    out = media._bili_download(URL, workdir, None, None, None)
    assert fetched == ["http://s1", "http://s2"] and "concat" in cmds[0]
    assert out.suffix == ".mp4" and not list(workdir.glob("*.part")) and not list(workdir.glob("*.txt"))
