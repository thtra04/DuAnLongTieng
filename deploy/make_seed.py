"""Dựng gói dữ liệu mẫu cho bản web (Render / Docker): 9 tập phim mẫu trong thư viện.

    uv run python deploy/make_seed.py

Chép từ data/jobs/ sang deploy/seed/jobs/:
  - thư mục job của tập: state.json, *.peaks.json, video gốc (nén 480p) trong source/
  - bản xuất mới nhất (thư mục có render.json trỏ về job): phụ đề .srt/.ass, kịch bản .txt,
    dub_timing/eval .json, video lồng tiếng (nén 480p)
Bỏ các tệp .wav (rãnh tiếng tách, rất nặng) — web vẫn xem phụ đề, kịch bản, video gốc và bản lồng tiếng.
Dockerfile chép deploy/seed/jobs vào /data/jobs.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JOBS = ROOT / "data" / "jobs"
OUT = ROOT / "deploy" / "seed" / "jobs"
FFMPEG = next((str(p) for p in (ROOT / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe",
                                ROOT / "tools" / "ffmpeg" / "bin" / "ffmpeg") if p.is_file()), "ffmpeg")

# job của tập 1 trong 9 bộ "Video mẫu — …" (bảng episodes)
SAMPLE_JOBS = [
    "7169447f296a",  # Trung — Liêu Trai chí dị
    "0c4b6d94bc0f",  # Hàn — SBS
    "2553006f5fe6",  # Nhật — NTV
    "db92b3d18427",  # Đức — Easy German
    "375d54fc35b4",  # Anh — Caribou English
    "e2bb145bfcd9",  # Thái — Pineapple
    "11d829685715",  # Pháp — France 2
    "7df1fd49c2d7",  # Tây Ban Nha — CoEquipo
    "ad7471504543",  # Nga — Cozy history
]
MAX_BYTES = 95 * 1024 * 1024  # GitHub chặn tệp > 100 MB


def encode(src: Path, dst: Path, crf: int = 30) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [FFMPEG, "-y", "-v", "error", "-i", str(src),
           "-vf", "scale=-2:'min(480,ih)'", "-c:v", "libx264", "-preset", "slow", "-crf", str(crf),
           "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-movflags", "+faststart", str(dst)]
    subprocess.run(cmd, check=True)
    if dst.stat().st_size > MAX_BYTES and crf < 40:
        encode(src, dst, crf + 4)


def newest_render(job: str) -> Path | None:
    found = []
    for folder in JOBS.iterdir():
        marker = folder / "render.json"
        if marker.is_file():
            try:
                if json.loads(marker.read_text(encoding="utf-8")).get("source_job") == job:
                    found.append(folder)
            except ValueError:
                pass
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def copy_folder(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        if item.is_dir():
            if item.name == "source":
                for video in item.iterdir():
                    if video.is_file():
                        print("   nén", video.name)
                        encode(video, dst / "source" / video.name)
            continue
        if item.suffix.lower() == ".wav":
            continue
        if item.suffix.lower() in (".mp4", ".mkv", ".mov", ".webm"):
            print("   nén", item.name)
            encode(item, dst / item.name)
        else:
            shutil.copy2(item, dst / item.name)


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    for job in SAMPLE_JOBS:
        print("job", job)
        copy_folder(JOBS / job, OUT / job)
        render = newest_render(job)
        if render:
            print(" bản xuất", render.name)
            copy_folder(render, OUT / render.name)
    total = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file())
    big = max((f for f in OUT.rglob("*") if f.is_file()), key=lambda f: f.stat().st_size)
    print(f"Xong: {total / 1e6:.1f} MB; tệp lớn nhất {big.name} {big.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    sys.exit(main())
