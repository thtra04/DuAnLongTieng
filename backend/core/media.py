"""Tiện ích ffmpeg / ffprobe / yt-dlp."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
from functools import lru_cache
from pathlib import Path
from typing import Callable

from ..config import TOOLS_DIR
from .jobs import JobCancelled

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_thumbnail_slots = threading.BoundedSemaphore(2)

_TIME_RE = re.compile(r"time=(\d+):(\d{2}):(\d{2})\.(\d{1,2})")
_DUR_RE = re.compile(r"Duration:\s*(\d+):(\d{2}):(\d{2})\.(\d{1,2})")


class MediaError(RuntimeError):
    pass


def _bundled(name: str) -> Path | None:
    exe = name + (".exe" if sys.platform == "win32" else "")
    for base in (TOOLS_DIR / "ffmpeg" / "bin", TOOLS_DIR / "ffmpeg", TOOLS_DIR):
        p = base / exe
        if p.exists():
            return p
    return None


def ffmpeg_exe() -> str:
    p = _bundled("ffmpeg")
    if p:
        return str(p)
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover
        raise MediaError(
            "Không tìm thấy ffmpeg. Chạy: uv run python -m backend.core.setup_ffmpeg"
        ) from exc


def ffprobe_exe() -> str | None:
    p = _bundled("ffprobe")
    if p:
        return str(p)
    return shutil.which("ffprobe")


_shim_dir: Path | None = None


def ffmpeg_dir() -> str:
    """Thư mục chứa file tên đúng `ffmpeg(.exe)` — cần cho yt-dlp.

    Bản ffmpeg của gói `imageio-ffmpeg` có tên dạng
    `ffmpeg-win-x86_64-v7.1.exe`; yt-dlp chỉ tìm đúng tên `ffmpeg.exe` nên sẽ
    báo "ffmpeg is not installed". Ở đây ta tạo một bản sao (ưu tiên hardlink)
    tên chuẩn trong tools/ffmpeg/bin/ rồi trỏ yt-dlp vào đó.
    """
    global _shim_dir
    if _shim_dir and (_shim_dir / _exe_name("ffmpeg")).exists():
        return str(_shim_dir)

    real = Path(ffmpeg_exe())
    if real.stem == "ffmpeg":  # đã đúng tên rồi
        _shim_dir = real.parent
        return str(_shim_dir)

    target_dir = TOOLS_DIR / "ffmpeg" / "bin"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / _exe_name("ffmpeg")
    if not target.exists():
        try:
            os.link(real, target)  # hardlink: không tốn thêm dung lượng
        except Exception:
            shutil.copy2(real, target)
        if sys.platform != "win32":
            target.chmod(0o755)

    probe = ffprobe_exe()
    if probe:
        pt = target_dir / _exe_name("ffprobe")
        if not pt.exists() and Path(probe).parent != target_dir:
            try:
                os.link(probe, pt)
            except Exception:
                try:
                    shutil.copy2(probe, pt)
                except Exception:
                    pass

    _shim_dir = target_dir
    return str(target_dir)


def _exe_name(stem: str) -> str:
    return stem + (".exe" if sys.platform == "win32" else "")


_libass: bool | None = None


def has_libass() -> bool:
    """ffmpeg hiện tại có filter `subtitles` (cần libass) để nung phụ đề không.

    Nhớ kết quả: mỗi lần hỏi là một lần chạy `ffmpeg -filters` (~0,3 giây), mà
    `/api/system` hỏi ngay lúc mở trang. Bản ffmpeg không đổi giữa chừng nên
    hỏi một lần là đủ.
    """
    global _libass
    if _libass is not None:
        return _libass
    _libass = _probe_libass()
    return _libass


def _probe_libass() -> bool:
    try:
        out = subprocess.run(
            [ffmpeg_exe(), "-hide_banner", "-filters"],
            capture_output=True,
            text=True,
            errors="ignore",
            creationflags=_CREATE_NO_WINDOW,
        ).stdout
    except Exception:
        return False
    return bool(re.search(r"^\s*\S*\s+subtitles\s", out, re.M))


def run(cmd: list[str], cwd: str | None = None) -> str:
    proc = subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        errors="ignore",
        creationflags=_CREATE_NO_WINDOW,
    )
    if proc.returncode != 0:
        tail = "\n".join((proc.stderr or proc.stdout or "").strip().splitlines()[-12:])
        raise MediaError(f"Lệnh thất bại ({proc.returncode}):\n{tail}")
    return proc.stdout


# ------------------------------------------------------------------ probe


def probe(path: str | Path) -> dict:
    """Trả về {duration, width, height, has_audio, fps}."""
    path = str(path)
    probe_bin = ffprobe_exe()
    if probe_bin:
        try:
            out = run(
                [
                    probe_bin, "-v", "error", "-print_format", "json",
                    "-show_format", "-show_streams", path,
                ]
            )
            data = json.loads(out)
            fmt = data.get("format", {})
            info = {
                "duration": float(fmt.get("duration") or 0.0),
                "width": 0, "height": 0, "has_audio": False, "fps": 25.0,
            }
            for st in data.get("streams", []):
                if st.get("codec_type") == "video" and not info["width"]:
                    info["width"] = int(st.get("width") or 0)
                    info["height"] = int(st.get("height") or 0)
                    rate = st.get("avg_frame_rate") or st.get("r_frame_rate") or "25/1"
                    try:
                        num, den = rate.split("/")
                        if float(den):
                            info["fps"] = round(float(num) / float(den), 3)
                    except Exception:
                        pass
                elif st.get("codec_type") == "audio":
                    info["has_audio"] = True
            return info
        except Exception:
            pass

    # Không có ffprobe: parse stderr của ffmpeg
    proc = subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-i", path],
        capture_output=True, text=True, errors="ignore",
        creationflags=_CREATE_NO_WINDOW,
    )
    err = proc.stderr or ""
    info = {"duration": 0.0, "width": 0, "height": 0, "has_audio": "Audio:" in err, "fps": 25.0}
    m = _DUR_RE.search(err)
    if m:
        h, mm, s, cs = m.groups()
        info["duration"] = int(h) * 3600 + int(mm) * 60 + int(s) + int(cs) / 100
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", err)
    if m:
        info["width"], info["height"] = int(m.group(1)), int(m.group(2))
    m = re.search(r"(\d+(?:\.\d+)?)\s*fps", err)
    if m:
        info["fps"] = float(m.group(1))
    return info


def thumbnail(path: Path) -> bytes | None:
    """A small JPEG from local media; do not leave private stills on disk."""
    try:
        stamp = path.stat()
        return _cached_thumbnail(path, stamp.st_size, stamp.st_mtime_ns)
    except (OSError, MediaError, subprocess.TimeoutExpired):
        return None


@lru_cache(maxsize=192)
def _cached_thumbnail(path: Path, size: int, mtime_ns: int) -> bytes | None:
    with _thumbnail_slots:
        # Skip the opening fade. A very short clip may only have a frame at zero.
        for seek in ("2", "0"):
            result = subprocess.run(
                [ffmpeg_exe(), "-nostdin", "-v", "error", "-threads", "1",
                 "-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,webm,avi,flv,mpegts,asf",
                 "-ss", seek, "-i", str(path), "-map", "0:V:0", "-frames:v", "1",
                 "-vf", "scale=320:240:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1",
                 "-threads", "1", "-c:v", "mjpeg", "-pix_fmt", "yuvj420p", "-q:v", "4", "-f", "image2pipe", "pipe:1"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=8, creationflags=_CREATE_NO_WINDOW,
            )
            if result.returncode == 0 and result.stdout:
                return result.stdout
    return None


# ------------------------------------------------------- chạy ffmpeg có tiến độ


def run_ffmpeg_progress(
    args: list[str],
    total_seconds: float,
    on_progress: Callable[[float], None] | None = None,
    cwd: str | None = None,
) -> None:
    cmd = [ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", *args]
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="ignore",
        bufsize=1,
        creationflags=_CREATE_NO_WINDOW,
    )
    tail: list[str] = []
    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            tail.append(line.rstrip())
            if len(tail) > 40:
                tail.pop(0)
            if on_progress and total_seconds > 0:
                m = _TIME_RE.search(line)
                if m:
                    h, mm, s, cs = m.groups()
                    done = int(h) * 3600 + int(mm) * 60 + int(s) + int(cs) / 100
                    on_progress(min(1.0, done / total_seconds))
    except BaseException:
        try:
            proc.kill()
        except Exception:
            pass
        proc.wait()
        raise
    proc.wait()
    if proc.returncode != 0:
        raise MediaError("ffmpeg lỗi:\n" + "\n".join(tail[-14:]))
    if on_progress:
        on_progress(1.0)


# ------------------------------------------------------------------ thao tác


def extract_audio(video: str | Path, out_wav: str | Path, on_progress=None) -> Path:
    out_wav = Path(out_wav)
    dur = probe(video).get("duration", 0.0)
    run_ffmpeg_progress(
        ["-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out_wav)],
        dur,
        on_progress,
    )
    if not out_wav.exists() or out_wav.stat().st_size < 1024:
        raise MediaError("Không tách được audio — video có thể không có tiếng.")
    return out_wav


def burn_subtitles(
    video: str | Path,
    ass_path: str | Path,
    out_path: str | Path,
    on_progress=None,
    crf: int = 20,
    preset: str = "medium",
    mask: dict | None = None,
) -> Path:
    """Nung (hardsub) file .ass vào video.

    Chạy ffmpeg với cwd = thư mục chứa .ass và dùng tên file tương đối để né
    hoàn toàn chuyện escape đường dẫn Windows trong filter `subtitles`.

    `mask` (xem `hardsub.clean_mask`): che dải phụ đề nung sẵn của video gốc
    trước, rồi mới vẽ phụ đề mới lên trên.
    """
    from .hardsub import mask_filter

    ass_path = Path(ass_path)
    out_path = Path(out_path)
    workdir = ass_path.parent
    info = probe(video)
    dur = info.get("duration", 0.0)
    vf = f"subtitles={ass_path.name}"
    if mask and info.get("width") and info.get("height"):
        vf = mask_filter(mask, int(info["width"]), int(info["height"])) + "," + vf
    run_ffmpeg_progress(
        [
            "-i", str(Path(video).resolve()),
            "-vf", vf,
            "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            str(out_path.resolve()),
        ],
        dur,
        on_progress,
        cwd=str(workdir),
    )
    return out_path


def mux_soft_subs(
    video: str | Path,
    srt_path: str | Path,
    out_path: str | Path,
    lang: str = "und",
    on_progress=None,
) -> Path:
    """Gắn phụ đề dạng track (bật/tắt được) — nhanh vì không encode lại."""
    out_path = Path(out_path)
    dur = probe(video).get("duration", 0.0)
    codec = "mov_text" if out_path.suffix.lower() in (".mp4", ".m4v", ".mov") else "srt"
    run_ffmpeg_progress(
        [
            "-i", str(Path(video).resolve()),
            "-i", str(Path(srt_path).resolve()),
            "-map", "0", "-map", "1",
            "-c", "copy", "-c:s", codec,
            "-metadata:s:s:0", f"language={lang}",
            "-disposition:s:0", "default",
            str(out_path.resolve()),
        ],
        dur,
        on_progress,
    )
    return out_path


# ------------------------------------------------------------------ yt-dlp

_BVID_RE = re.compile(r"/video/(BV[0-9A-Za-z]+)", re.I)
_PROXY_LOCK = threading.Lock()
_PROXY_INDEX = 0


def _normalize_proxy(raw: str) -> str:
    """Chuyển ``ip:port:user:pass`` hoặc ``ip:port`` thành URL proxy cho yt-dlp."""
    s = (raw or "").strip()
    if not s or s.startswith("#"):
        return ""
    if "://" in s:
        return s
    parts = s.split(":")
    if len(parts) == 4:
        host, port, user, pwd = parts
        return f"http://{user}:{pwd}@{host}:{port}"
    if len(parts) == 2:
        host, port = parts
        return f"http://{host}:{port}"
    return s


def _ytdlp_proxies() -> list[str]:
    """Đọc danh sách proxy cho yt-dlp từ biến môi trường (không hardcode trong repo).

    Hỗ trợ ``VSUB_YTDLP_PROXY`` (1 proxy), ``VSUB_YTDLP_PROXIES`` (nhiều proxy cách
    nhau bằng xuống dòng, dấu phẩy hoặc chấm phẩy) và ``VSUB_YTDLP_PROXY_FILE``.
    """
    raw_items: list[str] = []
    single = os.environ.get("VSUB_YTDLP_PROXY", "").strip()
    if single:
        raw_items.append(single)
    multi = os.environ.get("VSUB_YTDLP_PROXIES", "").strip()
    if multi:
        raw_items.extend(re.split(r"[\r\n,;]+", multi))
    proxy_file = os.environ.get("VSUB_YTDLP_PROXY_FILE", "").strip()
    if proxy_file:
        p = Path(proxy_file)
        if p.is_file():
            raw_items.extend(p.read_text(encoding="utf-8", errors="ignore").splitlines())
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        norm = _normalize_proxy(item)
        if norm and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


_BAD_PROXIES: dict[str, float] = {}
_PARTS_CACHE: dict[tuple[str, int], tuple[float, dict]] = {}
_YT_SINGLE_RE = re.compile(
    r"^https?://(?:(?:www|m)\.)?(?:youtube\.com/(?:watch\?[^\s#]*\bv=[A-Za-z0-9_-]{11}(?=$|[&#])|shorts/[A-Za-z0-9_-]{11}(?=$|[?&#/]))|youtu\.be/[A-Za-z0-9_-]{11}(?=$|[?&#/]))",
    re.I,
)


def _mark_proxy_bad(proxy: str | None) -> None:
    if not proxy:
        return
    import time
    with _PROXY_LOCK:
        _BAD_PROXIES[proxy] = time.monotonic() + 300.0


def _youtube_oembed_single(url: str) -> dict | None:
    """Đường nhanh cho link YouTube đơn lẻ (không phải playlist):
    1) oEmbed công khai (~0,3s);
    2) Nếu video tắt nhúng (401), đọc thẻ tiêu đề từ trang HTML (qua proxy nếu có);
    3) Vẫn bị chặn metadata trên IP cloud thì vẫn xác nhận là 1 video đơn lẻ thay vì báo lỗi 400."""
    if not _YT_SINGLE_RE.match(url) or re.search(r"[?&]list=", url):
        return None
    import html as html_mod
    import urllib.parse
    import urllib.request

    title = ""
    api_url = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(url, safe="")
    req = urllib.request.Request(api_url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        title = (data.get("title") or "").strip()
    except Exception:  # noqa: BLE001 — video tắt nhúng (401) hoặc lỗi oEmbed
        pass

    if not title:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept-Language": "vi,en;q=0.9",
        }
        for proxy in _proxy_candidates(max_tries=2):
            opener = (urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
                      if proxy else urllib.request.build_opener())
            try:
                with opener.open(urllib.request.Request(url, headers=headers), timeout=6) as resp:
                    chunk = resp.read(250_000).decode("utf-8", "replace")
                m = (re.search(r'<meta\s+name="title"\s+content="([^"]+)"', chunk)
                     or re.search(r'<meta\s+property="og:title"\s+content="([^"]+)"', chunk)
                     or re.search(r"<title>([^<]+)</title>", chunk))
                if m:
                    cand = html_mod.unescape(m.group(1)).strip()
                    cand = re.sub(r"\s*-\s*YouTube\s*$", "", cand).strip()
                    if cand and cand.lower() != "youtube":
                        title = cand
                        break
            except Exception:  # noqa: BLE001
                _mark_proxy_bad(proxy)

    if not title:
        m_id = re.search(r"(?:[?&]v=|youtu\.be/|/shorts/)([A-Za-z0-9_-]{6,})", url)
        vid = m_id.group(1) if m_id else "video"
        title = f"YouTube ({vid})"

    return {
        "multi": False,
        "title": title,
        "count": 1,
        "truncated": False,
        "duration": 0.0,
        "parts": [],
    }


def _proxy_candidates(max_tries: int | None = None) -> list[str | None]:
    """Trả danh sách proxy xoay vòng (tối đa ``VSUB_YTDLP_PROXY_TRIES``, mặc định 5).

    Ưu tiên proxy chưa bị đánh dấu lỗi gần đây; không cấu hình proxy thì trả ``[None]``.
    """
    proxies = _ytdlp_proxies()
    if not proxies:
        return [None]
    if max_tries is None:
        try:
            max_tries = int(os.environ.get("VSUB_YTDLP_PROXY_TRIES", "5"))
        except ValueError:
            max_tries = 5
    import time
    now = time.monotonic()
    with _PROXY_LOCK:
        healthy = [p for p in proxies if _BAD_PROXIES.get(p, 0.0) <= now]
        pool = healthy if healthy else proxies
        limit = max(1, min(max_tries, len(pool)))
        global _PROXY_INDEX
        start = _PROXY_INDEX % len(pool)
        _PROXY_INDEX = (start + 1) % len(pool)
    return [pool[(start + i) % len(pool)] for i in range(limit)]


def _mask_proxy(proxy: str | None) -> str:
    """Che user:pass khi ghi log."""
    if not proxy:
        return "direct"
    return re.sub(r"://[^/@]+@", "://***@", proxy)


def _ytdlp_message(exc: Exception) -> str:
    """Gọt bớt phần lằng nhằng trong thông báo lỗi của yt-dlp."""
    msg = str(exc).strip()
    msg = re.sub(r"^ERROR:\s*", "", msg)
    msg = re.sub(r"\s*;\s*please report this issue.*$", "", msg, flags=re.S)
    msg = re.sub(r"\s*Confirm you are on the latest version.*$", "", msg, flags=re.S)
    return msg or "yt-dlp không đọc được link này."


def list_parts(url: str, limit: int = 500) -> dict:
    """Xem link có nhiều phần hay không (playlist YouTube, anthology bilibili…).

    Chưa tải gì cả — chỉ đọc danh sách để hỏi người dùng muốn xử lý phần nào.

    Trả về::

        {"multi": True, "title": "...", "count": 5, "truncated": False,
         "parts": [{"index": 1, "title": "P-1", "duration": 2898.0}, ...]}
    """
    import time
    import yt_dlp

    clean_url = url.strip()
    if "http://" in clean_url[8:].lower() or "https://" in clean_url[8:].lower():
        raise MediaError("Link bị dán trùng hai đường dẫn liền nhau. Hãy xoá hết rồi dán lại đúng một link.")

    cache_key = (clean_url, int(limit))
    cached = _PARTS_CACHE.get(cache_key)
    if cached and cached[0] > time.monotonic():
        return dict(cached[1])

    # Video YouTube đơn lẻ: oEmbed trả tiêu đề trong ~0,3s thay vì chạy yt-dlp nặng trên CPU cloud
    fast = _youtube_oembed_single(url.strip())
    if fast is not None:
        _PARTS_CACHE[cache_key] = (time.monotonic() + 600.0, fast)
        return dict(fast)

    info = None
    last_exc: Exception | None = None
    for proxy in _proxy_candidates(max_tries=3):
        opts = {
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "noplaylist": False,          # phải cho phép playlist mới thấy các phần
            "extract_flat": True,         # bỏ giải mã format/JS -> nhanh gấp nhiều lần
            "skip_download": True,
            "retries": 0 if proxy else 2,
            "socket_timeout": 8 if proxy else 12,
            "extractor_args": {"youtube": {"player_client": ["android_vr", "web"]}},
        }
        if proxy:
            opts["proxy"] = proxy
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
            last_exc = None
            break
        except yt_dlp.utils.YoutubeDLError as exc:
            last_exc = exc
            _mark_proxy_bad(proxy)
            if _bili_blocked(url, exc):
                try:
                    res = _bili_list_parts(url, limit)
                    _PARTS_CACHE[cache_key] = (time.monotonic() + 600.0, res)
                    return res
                except Exception:  # noqa: BLE001 — API cũng hỏng thì báo lỗi gốc, dễ hiểu hơn
                    pass
    if last_exc is not None:
        raise MediaError(_ytdlp_message(last_exc)) from last_exc

    if not info:
        raise MediaError("Không đọc được thông tin từ link này.")

    entries = info.get("entries")
    if entries is None:  # link trỏ tới đúng một video
        res = {
            "multi": False,
            "title": info.get("title") or "",
            "count": 1,
            "truncated": False,
            "duration": float(info.get("duration") or 0.0),
            "parts": [],
        }
        _PARTS_CACHE[cache_key] = (time.monotonic() + 600.0, res)
        return res

    entries = [e for e in list(entries) if e]
    total = info.get("playlist_count") or len(entries)
    parts: list[dict] = []
    for i, e in enumerate(entries[:limit], 1):
        parts.append(
            {
                "index": int(e.get("playlist_index") or i),
                "title": (e.get("title") or "").strip(),
                "duration": float(e.get("duration") or 0.0),
            }
        )

    # bilibili: extract_flat chỉ trả về URL, phải lấy thêm tên & thời lượng
    if any(not p["title"] or not p["duration"] for p in parts):
        try:
            _fill_bilibili_parts(url, parts)
        except Exception:
            pass  # chỉ là thông tin cho đẹp — thiếu thì vẫn còn số thứ tự phần

    return {
        "multi": len(entries) > 1,
        "title": info.get("title") or "",
        "count": int(total),
        "truncated": len(entries) > len(parts),
        "duration": 0.0,
        "parts": parts,
    }


# ------------------------------------------------------- bilibili khi yt-dlp bị chặn
#
# bilibili chặn theo IP: trang video và API /x/web-interface/view trả HTTP 412 cho mọi
# client không phải trình duyệt (yt-dlp, curl, cả khi giả vân tay Chrome) — đo thật
# 27/11/2026 trên máy chạy VPN. Nhưng /x/player/pagelist và /x/player/playurl vẫn trả 200
# khi không đăng nhập (video tới 480p H.264, tiếng 192 kbps) — đủ để làm phụ đề, lồng tiếng.

_BILI_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Referer": "https://www.bilibili.com/",
}


def _bili_blocked(url: str, exc: BaseException) -> bool:
    msg = str(exc)
    return bool(_BVID_RE.search(url)) and any(k in msg for k in ("412", "Precondition Failed", "403", "Forbidden"))


def _bili_api(path: str) -> dict | list:
    import urllib.request

    req = urllib.request.Request("https://api.bilibili.com" + path, headers=_BILI_HEADERS)
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8", "replace"))
    if data.get("code") != 0:
        raise MediaError(f"bilibili từ chối: {data.get('message') or data.get('code')}")
    return data.get("data") or {}


def _bili_pages(url: str) -> tuple[str, list[dict]]:
    bvid = _BVID_RE.search(url).group(1)
    return bvid, [p for p in (_bili_api(f"/x/player/pagelist?bvid={bvid}") or []) if p.get("cid")]


def _bili_list_parts(url: str, limit: int) -> dict:
    bvid, pages = _bili_pages(url)
    if not pages:
        raise MediaError("bilibili không trả danh sách phần.")
    m = re.search(r"[?&]p=(\d+)", url)
    picked = next((p for p in pages if m and int(p.get("page") or 0) == int(m.group(1))), None)
    if len(pages) == 1 or picked:  # link trỏ đúng một phần (?p=N): như yt-dlp, không hỏi chọn phần
        page = picked or pages[0]
        return {"multi": False, "title": (page.get("part") or bvid).strip(), "count": 1,
                "truncated": False, "duration": float(page.get("duration") or 0.0), "parts": []}
    parts = [{"index": int(p.get("page") or i), "title": (p.get("part") or "").strip(),
              "duration": float(p.get("duration") or 0.0)} for i, p in enumerate(pages[:limit], 1)]
    return {"multi": True, "title": bvid, "count": len(pages), "truncated": len(pages) > len(parts),
            "duration": 0.0, "parts": parts}


def _bili_download(url: str, outdir: Path, part: int | None, on_progress, on_log) -> Path:
    """Tải thẳng luồng DASH qua API phát của bilibili, ghép hình + tiếng bằng ffmpeg."""
    bvid, pages = _bili_pages(url)
    m = re.search(r"[?&]p=(\d+)", url)
    want = part or (int(m.group(1)) if m else 1)
    page = next((p for p in pages if int(p.get("page") or 0) == want), None)
    if page is None:
        raise MediaError(f"Không tải được phần {want} — video này không có phần đó.")
    data = _bili_api(f"/x/player/playurl?bvid={bvid}&cid={page['cid']}&fnval=16&fourk=1&qn=80")
    dash = data.get("dash") or {}
    streams: list[tuple[str, dict]] = []

    def short_side(v: dict) -> int:  # video dọc 1080×1920: cạnh ngắn mới là "1080p"
        return min(x for x in (v.get("width") or 0, v.get("height") or 0) if x) if (v.get("width") or v.get("height")) else 0

    all_videos = dash.get("video") or []
    videos = [v for v in all_videos if short_side(v) <= 1080] or all_videos
    if videos:  # H.264 trước như đường chính (giải mã nhanh, stream AV1 từng hỏng trên CDN)
        streams.append(("video", max(videos, key=lambda v: (short_side(v),
                                                            str(v.get("codecs", "")).startswith("avc1"),
                                                            v.get("bandwidth") or 0))))
    if dash.get("audio"):
        streams.append(("audio", max(dash["audio"], key=lambda a: a.get("bandwidth") or 0)))
    if streams and not videos:
        raise MediaError("bilibili chỉ đưa luồng tiếng cho video này, không có hình.")
    if not streams:  # video cũ: một hay nhiều đoạn FLV/MP4 liền hình + tiếng — tải đủ rồi nối
        for k, d in enumerate(data.get("durl") or []):
            streams.append((f"seg{k}", {"baseUrl": d.get("url"), "backupUrl": d.get("backup_url") or []}))
    if not streams:
        raise MediaError("bilibili không đưa link phát cho video này (có thể cần đăng nhập "
                         "hoặc video bị giới hạn vùng).")

    prefix = f"p{part}." if part else ""
    final = outdir / f"{prefix}{bvid}.mp4"
    plans: list[tuple[list[str], Path, int]] = []
    for kind, s in streams:
        urls = [u for u in [s.get("baseUrl") or s.get("base_url"), *(s.get("backupUrl") or s.get("backup_url") or [])] if u]
        size = 0
        for u in urls:
            try:
                size = _content_length(u, _BILI_HEADERS)
                urls = [u] + [x for x in urls if x != u]
                break
            except Exception:  # noqa: BLE001 — thử link dự phòng
                continue
        if not size:
            raise MediaError(f"Không hỏi được cỡ luồng {kind} của video bilibili.")
        plans.append((urls, outdir / f"{prefix}{bvid}.{kind}.part", size))

    total = sum(p[2] for p in plans) or 1
    done = 0

    def bump(n: int) -> None:
        nonlocal done
        done += n
        if on_progress:
            on_progress(min(0.99, done / total))

    for urls, tmp, size in plans:
        if on_log:
            on_log(f"  Tải {tmp.name} ({size / 1e6:.0f} MB)…")
        last: Exception | None = None
        for u in urls:
            try:
                _fetch_ranges(u, _BILI_HEADERS, tmp, size, bump)
                break
            except MediaError as exc:
                last = exc
                tmp.unlink(missing_ok=True)
        else:
            raise MediaError(f"Không tải được video bilibili: {last}")

    if streams[0][0].startswith("seg"):
        # Nối các đoạn theo thứ tự (và đổi vỏ FLV -> MP4) — không đổi tên .flv thành .mp4.
        listing = outdir / f"{prefix}{bvid}.concat.txt"
        listing.write_text("".join("file '" + tmp.resolve().as_posix().replace("'", "'\\''") + "'\n"
                                   for _u, tmp, _s in plans), encoding="utf-8")
        run([ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing),
             "-c", "copy", "-movflags", "+faststart", str(final)])
        listing.unlink(missing_ok=True)
    elif len(plans) == 1:
        os.replace(plans[0][1], final)
    else:
        cmd = [ffmpeg_exe(), "-y", "-loglevel", "error"]
        for _u, tmp, _s in plans:
            cmd += ["-i", str(tmp)]
        cmd += ["-c", "copy", "-movflags", "+faststart", str(final)]
        run(cmd)
    for _u, tmp, _s in plans:
        tmp.unlink(missing_ok=True)
    if on_progress:
        on_progress(1.0)
    if on_log:
        height = next((s.get("height") for k, s in streams if k == "video"), None)
        on_log(f"Đã tải: {final.name}" + (f" ({height}p — chưa đăng nhập bilibili chỉ cho tới 480p)"
                                           if height and height <= 480 else ""))
    return final


def _fill_bilibili_parts(url: str, parts: list[dict]) -> None:
    """Điền tên & thời lượng từng phần cho link bilibili (1 request cho mọi phần)."""
    m = _BVID_RE.search(url)
    if not m:
        return

    import urllib.request

    api = f"https://api.bilibili.com/x/player/pagelist?bvid={m.group(1)}&jsonp=jsonp"
    req = urllib.request.Request(
        api,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "Referer": "https://www.bilibili.com/",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return  # không lấy được thì thôi, vẫn còn số thứ tự phần
    if data.get("code") != 0:
        return

    pages = {int(p.get("page") or 0): p for p in (data.get("data") or [])}
    for part in parts:
        page = pages.get(part["index"])
        if not page:
            continue
        if not part["title"]:
            part["title"] = (page.get("part") or "").strip()
        if not part["duration"]:
            part["duration"] = float(page.get("duration") or 0.0)


# Lỗi yt-dlp báo khi máy chủ đóng kết nối trước khi gửi đủ dữ liệu.
_TRUNCATED_RE = re.compile(
    r"bytes read, \d+ more expected|IncompleteRead|ContentTooShort|Connection (?:reset|aborted)",
    re.I,
)
# Mỗi lần xin một khúc ngần này; đo thật với bilibili: 4 MB không bao giờ bị ngắt.
_RANGE_CHUNK = 4 * 1024 * 1024


def _readable_name(path: Path, video_id: str | None, prefix: str = "") -> Path:
    """Đặt lại tên file tải về khi tiêu đề không còn chữ nào đọc được.

    `restrictfilenames` của yt-dlp thay mọi ký tự ngoài ASCII bằng "_", nên video có
    tiêu đề toàn chữ Hán ra file "_.mp4" — tên dự án và các file xuất ("_.longtieng.mp4")
    không phân biệt được video nào với video nào. Khi đó dùng id của video (BV1P8HD63Eha…).
    """
    core = path.stem[len(prefix):] if path.stem.startswith(prefix) else path.stem
    vid = re.sub(r"[^A-Za-z0-9_-]", "", str(video_id or ""))[:40]
    if re.search(r"[A-Za-z0-9]", core) or not vid or not path.exists():
        return path
    target = path.with_name(f"{prefix}{vid}{path.suffix}")
    if target.exists():
        return path
    path.rename(target)
    return target


def _looks_truncated(exc: BaseException) -> bool:
    return bool(_TRUNCATED_RE.search(str(exc)))


def _pick_entry(info: dict, part: int | None) -> dict:
    """Chọn 1 phần khi yt-dlp gói kết quả trong playlist."""
    if info.get("entries") is None:
        return info
    picked = [e for e in list(info["entries"]) if e]
    if not picked:
        raise MediaError(f"Không tải được phần {part} — link có thể không có phần này.")
    return picked[0]


def _content_length(url: str, headers: dict, opener=None) -> int:
    import urllib.request

    req = urllib.request.Request(url, headers={**headers, "Range": "bytes=0-0"})
    with (opener or urllib.request).urlopen(req, timeout=30) as resp:
        rng = resp.headers.get("Content-Range", "")
        if "/" in rng and rng.rsplit("/", 1)[1].isdigit():
            return int(rng.rsplit("/", 1)[1])
        length = resp.headers.get("Content-Length")
        if length and length.isdigit() and resp.status == 200:
            return int(length)
    raise MediaError("Máy chủ không cho tải từng khúc (không trả Content-Range).")


def _fetch_ranges(
    url: str,
    headers: dict,
    dest: Path,
    size: int,
    on_progress: Callable[[int], None] | None = None,
    opener=None,
    retries: int = 6,
) -> None:
    """Tải `url` về `dest` bằng từng khúc Range, nối tiếp nếu `dest` đã có một phần."""
    import time
    import urllib.request

    opener = opener or urllib.request
    pos = dest.stat().st_size if dest.exists() else 0
    if pos > size:
        dest.unlink()
        pos = 0
    with open(dest, "ab") as fh:
        while pos < size:
            hi = min(size - 1, pos + _RANGE_CHUNK - 1)
            last: BaseException | None = None
            for attempt in range(retries):
                try:
                    req = urllib.request.Request(url, headers={**headers, "Range": f"bytes={pos}-{hi}"})
                    with opener.urlopen(req, timeout=60) as resp:
                        data = resp.read()
                    if len(data) != hi - pos + 1:
                        raise MediaError(f"khúc {pos}-{hi} chỉ nhận {len(data)} byte")
                    break
                except Exception as exc:  # noqa: BLE001 — thử lại mọi lỗi mạng
                    last = exc
                    time.sleep(min(8.0, 1.0 * (attempt + 1)))
            else:
                raise MediaError(f"Tải từng khúc thất bại tại byte {pos}: {last}")
            fh.write(data)
            pos += len(data)
            if on_progress:
                on_progress(len(data))


def _alternatives(info: dict, f: dict) -> list[dict]:
    """Các stream cùng loại (chỉ hình / chỉ tiếng) khác `f`, tốt nhất xếp trước.

    Dùng khi stream yt-dlp chọn bị hỏng trên CDN: video thì lấy độ phân giải
    không cao hơn, H.264 đứng trước; audio thì bitrate cao trước.
    """
    is_video = (f.get("vcodec") or "none") != "none"
    out: list[dict] = []
    for g in info.get("formats") or []:
        if g.get("format_id") == f.get("format_id") or not g.get("url"):
            continue
        has_v = (g.get("vcodec") or "none") != "none"
        has_a = (g.get("acodec") or "none") != "none"
        if is_video:
            if not has_v or has_a or (g.get("height") or 0) > (f.get("height") or 0):
                continue
        elif has_v or not has_a:
            continue
        out.append(g)
    if is_video:
        out.sort(key=lambda g: (-(g.get("height") or 0), 0 if str(g.get("vcodec", "")).startswith("avc1") else 1))
    else:
        out.sort(key=lambda g: -(g.get("abr") or g.get("tbr") or 0))
    return out


def _download_in_ranges(ydl, url: str, part: int | None, on_progress, on_log) -> Path:
    """Đường dự phòng: lấy link stream từ yt-dlp, tự tải từng khúc, ghép bằng ffmpeg."""
    import yt_dlp

    try:
        info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.YoutubeDLError as exc:
        raise MediaError(_ytdlp_message(exc)) from exc
    if not info:
        raise MediaError("yt-dlp không trả về thông tin video.")
    info = _pick_entry(info, part)
    final = Path(ydl.prepare_filename(info))
    if final.suffix.lower() not in (".mp4", ".mkv", ".webm"):
        final = final.with_suffix(".mp4")
    final.parent.mkdir(parents=True, exist_ok=True)

    streams = info.get("requested_formats") or [info]
    jobs: list[tuple[dict, Path, int]] = []
    for f in streams:
        if not f.get("url"):
            raise MediaError("yt-dlp không đưa ra link stream để tải từng khúc.")
        headers = dict(f.get("http_headers") or info.get("http_headers") or {})
        size = f.get("filesize") or _content_length(f["url"], headers)
        ext = f.get("ext") or "bin"
        jobs.append((f, final.with_name(f"{final.stem}.f{f.get('format_id', 'x')}.{ext}.part"), int(size)))

    total = sum(j[2] for j in jobs) or 1
    done = 0

    def bump(n: int) -> None:
        nonlocal done
        done += n
        if on_progress:
            on_progress(min(0.99, done / total))

    done_jobs: list[tuple[dict, Path, int]] = []
    for f, tmp, size in jobs:
        candidates = [(f, tmp, size)]
        for alt in _alternatives(info, f)[:3]:
            try:
                alt_size = int(alt.get("filesize") or _content_length(alt["url"], dict(alt.get("http_headers") or {})))
            except Exception:  # noqa: BLE001 — stream thay thế không hỏi được cỡ thì bỏ
                continue
            candidates.append((alt, final.with_name(f"{final.stem}.f{alt.get('format_id', 'x')}.{alt.get('ext') or 'bin'}.part"), alt_size))
        last: Exception | None = None
        for k, (cand, ctmp, csize) in enumerate(candidates):
            if on_log:
                note = " (stream thay thế)" if k else ""
                on_log(f"  Tải {ctmp.name} ({csize / 1e6:.0f} MB) từng khúc {_RANGE_CHUNK // (1024 * 1024)} MB…{note}")
            try:
                _fetch_ranges(cand["url"], dict(cand.get("http_headers") or {}), ctmp, csize, bump)
                done_jobs.append((cand, ctmp, csize))
                break
            except MediaError as exc:
                last = exc
                if on_log:
                    on_log(f"  Stream {cand.get('format_id')} hỏng trên CDN: {exc}")
                ctmp.unlink(missing_ok=True)
        else:
            raise MediaError(f"Không tải được stream nào của video này: {last}")
    jobs = done_jobs

    if len(jobs) == 1:
        os.replace(jobs[0][1], final)
    else:
        cmd = [ffmpeg_exe(), "-y", "-loglevel", "error"]
        for _f, tmp, _s in jobs:
            cmd += ["-i", str(tmp)]
        cmd += ["-c", "copy", "-movflags", "+faststart", str(final)]
        run(cmd)
        for _f, tmp, _s in jobs:
            tmp.unlink(missing_ok=True)
    if on_progress:
        on_progress(1.0)
    if on_log:
        on_log(f"Đã tải: {final.name}")
    return final


def download_url(
    url: str,
    outdir: str | Path,
    on_progress=None,
    on_log=None,
    part: int | None = None,
) -> Path:
    """Tải video từ YouTube/TikTok/bilibili… bằng yt-dlp.

    `part` là số thứ tự phần (1-based) khi link có nhiều phần — xem `list_parts`.
    Không truyền thì lấy đúng một video (phần đầu), không đụng tới playlist.
    """
    import yt_dlp

    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    result: dict = {}
    part = int(part) if part else None

    def hook(d: dict) -> None:
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            if on_progress and total:
                on_progress(min(0.99, done / total))
        elif d.get("status") == "finished":
            if on_progress:
                on_progress(1.0)

    prefix = f"p{part}." if part else ""
    opts = {
        "outtmpl": str(outdir / f"{prefix}%(title).80B.%(ext)s"),
        # H.264 trước: ffmpeg giải mã nhanh nhất, và đo thật (bilibili 9/2026) stream
        # AV1 bị hỏng trên CDN — đứt cố định ở một byte — trong khi H.264 nguyên vẹn.
        "format": (
            "bv*[vcodec^=avc1][height<=1080]+ba/bv*[height<=1080]+ba"
            "/b[height<=1080]/bv*+ba/b"
        ),
        "merge_output_format": "mp4",
        "noplaylist": part is None,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "progress_hooks": [hook],
        "ffmpeg_location": ffmpeg_dir(),
        "restrictfilenames": True,
        "windowsfilenames": True,
        "concurrent_fragment_downloads": 4,
        "retries": 5,
    }
    if part:
        opts["playlist_items"] = str(part)

    path: Path | None = None
    last_exc: Exception | None = None
    is_yt = bool(re.search(r"(?:youtube\.com|youtu\.be)/", url, re.I))
    client_modes: list[dict | None] = [None, {"youtube": {"player_client": ["android_vr"]}}] if is_yt else [None]
    candidates = _proxy_candidates()
    for idx, proxy in enumerate(candidates):
        if on_log and idx > 0 and proxy:
            on_log(f"Đổi sang proxy {_mask_proxy(proxy)} để thử tải lại…")
        for mode_idx, extra_args in enumerate(client_modes):
            run_opts = dict(opts)
            if proxy:
                run_opts["proxy"] = proxy
                run_opts["socket_timeout"] = 20
                run_opts["retries"] = 3
            if extra_args:
                run_opts["extractor_args"] = extra_args
                if on_log and mode_idx > 0:
                    on_log("Thử lại chế độ tải YouTube dự phòng (android_vr)…")
            with yt_dlp.YoutubeDL(run_opts) as ydl:
                try:
                    info = ydl.extract_info(url, download=True)
                except yt_dlp.utils.YoutubeDLError as exc:
                    last_exc = exc
                    if _bili_blocked(url, exc):
                        if on_log:
                            on_log("bilibili chặn yt-dlp (HTTP 412 — hay gặp khi dùng VPN hoặc mạng bị bilibili "
                                   "đánh dấu). Tải thẳng qua API phát của bilibili…")
                        try:
                            return _bili_download(url, outdir, part, on_progress, on_log)
                        except JobCancelled:
                            raise
                        except Exception as alt:  # noqa: BLE001
                            raise MediaError(f"bilibili chặn tải (HTTP 412) và đường dự phòng cũng hỏng: {alt}. "
                                             "Thử tắt VPN, đổi mạng, hoặc tải video về máy rồi chọn “Tải file lên”.") from exc
                    if _looks_truncated(exc):
                        # CDN (đo thật: Akamai của bilibili) đóng kết nối sau vài trăm byte
                        # dù đã thử lại 5 lần — nhưng vẫn trả đúng dữ liệu nếu xin từng
                        # khúc nhỏ bằng Range. Tự tải từng khúc rồi ghép bằng ffmpeg.
                        if on_log:
                            on_log("Máy chủ ngắt kết nối giữa chừng — chuyển sang tải từng khúc nhỏ…")
                        return _download_in_ranges(ydl, url, part, on_progress, on_log)
                    continue
                if not info:
                    last_exc = MediaError("yt-dlp không trả về thông tin video.")
                    continue
                info = _pick_entry(info, part)
                result["title"] = info.get("title") or "video"
                video_id = info.get("id")
                path = Path(ydl.prepare_filename(info))
                last_exc = None
                break
        if path is not None:
            break
        _mark_proxy_bad(proxy)
    if last_exc is not None or path is None:
        if isinstance(last_exc, MediaError):
            raise last_exc
        if last_exc is not None:
            raise MediaError(_ytdlp_message(last_exc)) from last_exc
        raise MediaError("yt-dlp không trả về thông tin video.")

    if not path.exists():
        for cand in (path.with_suffix(".mp4"), path.with_suffix(".mkv"), path.with_suffix(".webm")):
            if cand.exists():
                path = cand
                break
    if not path.exists():
        files = sorted(outdir.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not files:
            raise MediaError("yt-dlp không tải được file nào.")
        path = files[0]

    path = _readable_name(path, video_id, prefix)
    if on_log:
        on_log(f"Đã tải: {path.name}")
    return path
