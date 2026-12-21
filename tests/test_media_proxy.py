from backend.core import media


def test_normalize_proxy_formats():
    assert media._normalize_proxy("1.2.3.4:8080:user:pass") == "http://user:pass@1.2.3.4:8080"
    assert media._normalize_proxy("1.2.3.4:8080") == "http://1.2.3.4:8080"
    assert media._normalize_proxy("http://u:p@1.2.3.4:8080") == "http://u:p@1.2.3.4:8080"
    assert media._normalize_proxy("socks5://1.2.3.4:1080") == "socks5://1.2.3.4:1080"
    assert media._normalize_proxy("# comment") == ""
    assert media._normalize_proxy("   ") == ""


def test_ytdlp_proxies_env_and_dedup(monkeypatch, tmp_path):
    proxy_file = tmp_path / "proxies.txt"
    proxy_file.write_text("# header\n1.1.1.1:8000:a:b\n3.3.3.3:9000\n", encoding="utf-8")

    monkeypatch.setenv("VSUB_YTDLP_PROXY", "1.1.1.1:8000:a:b")
    monkeypatch.setenv("VSUB_YTDLP_PROXIES", "2.2.2.2:8000:c:d\n1.1.1.1:8000:a:b,4.4.4.4:7000")
    monkeypatch.setenv("VSUB_YTDLP_PROXY_FILE", str(proxy_file))

    assert media._ytdlp_proxies() == [
        "http://a:b@1.1.1.1:8000",
        "http://c:d@2.2.2.2:8000",
        "http://4.4.4.4:7000",
        "http://3.3.3.3:9000",
    ]


def test_proxy_candidates_empty_and_rotation(monkeypatch):
    monkeypatch.delenv("VSUB_YTDLP_PROXY", raising=False)
    monkeypatch.delenv("VSUB_YTDLP_PROXIES", raising=False)
    monkeypatch.delenv("VSUB_YTDLP_PROXY_FILE", raising=False)
    assert media._proxy_candidates() == [None]

    monkeypatch.setenv(
        "VSUB_YTDLP_PROXIES",
        "1.1.1.1:8000:u:p,2.2.2.2:8000:u:p,3.3.3.3:8000:u:p,4.4.4.4:8000:u:p",
    )
    monkeypatch.setenv("VSUB_YTDLP_PROXY_TRIES", "2")
    media._PROXY_INDEX = 0

    first = media._proxy_candidates()
    second = media._proxy_candidates()
    assert first == ["http://u:p@1.1.1.1:8000", "http://u:p@2.2.2.2:8000"]
    assert second == ["http://u:p@2.2.2.2:8000", "http://u:p@3.3.3.3:8000"]


def test_mask_proxy():
    assert media._mask_proxy(None) == "direct"
    assert media._mask_proxy("http://secret:pass@1.2.3.4:8080") == "http://***@1.2.3.4:8080"
