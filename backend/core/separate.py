"""Tách giọng nói gốc ra khỏi nhạc nền và tiếng động.

Hai bộ tách, dùng bộ nào máy có:

* **Demucs** (model htdemucs) — cần torch + torchaudio + demucs (extra `separate`).
* **MDX-Net trên onnxruntime** (`separate_onnx.py`) — máy nào lồng tiếng được cũng chạy được, vì
  VieNeu-TTS vốn dùng onnxruntime. Model 67 MB tự tải ở lần tách đầu. Không có đường này thì máy
  chỉ cài nhóm `tts` lặng lẽ rơi về "giữ tiếng gốc, hạ nhỏ" và giọng gốc vẫn nghe thấy dưới giọng lồng.

Dùng cho lồng tiếng: bỏ hẳn thoại gốc, giữ nguyên nhạc và tiếng động, rồi đặt giọng
mới lên. Trước đây tool chỉ hạ nhỏ tiếng gốc (ducking) nên hai giọng vẫn chồng nhau.

Hai sản phẩm phụ cũng có ích:

* ``vocals.wav`` sạch nhạc -> cắt mẫu nhân bản giọng tốt hơn (mẫu không lẫn nhạc).
* ``no_vocals.wav`` -> nền để trộn với giọng mới.

Chạy trên CPU: ~0,8× thời lượng (đo 18/10/2026: 88 s tiếng mất 71 s). Model ~80 MB tải
về MODEL_DIR/torch lần đầu (TORCH_HOME đặt ở config.py).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable

from . import media

MODEL = "htdemucs"
SR = 44100


def _has_demucs() -> bool:
    try:
        import torch  # noqa: F401
        import demucs.api  # noqa: F401
    except Exception:
        return False
    return True


def backend() -> str:
    """Bộ tách sẽ dùng: `"demucs"`, `"onnx"`, hoặc `""` nếu máy không chạy được bộ nào."""
    from . import separate_onnx

    if _has_demucs():
        return "demucs"
    return "onnx" if separate_onnx.available()[0] else ""


def available() -> tuple[bool, str]:
    if backend():
        return True, ""
    return False, ("Chưa có bộ tách giọng: cài extra `tts` (tách bằng onnxruntime) hoặc extra `separate` "
                   "(Demucs, cần torch).")


def _extract_stereo(video: Path, out_wav: Path) -> Path:
    """Tiếng của video -> WAV 44,1 kHz stereo (định dạng Demucs được huấn luyện)."""
    subprocess.run(
        [media.ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
         "-i", str(Path(video).resolve()), "-vn", "-ac", "2", "-ar", str(SR), "-c:a", "pcm_s16le",
         str(out_wav.resolve())],
        check=True, capture_output=True, creationflags=(0x08000000 if sys.platform == "win32" else 0),
    )
    return out_wav


def split_vocals(
    source: str | Path,
    workdir: str | Path,
    on_progress: Callable[[float], None] | None = None,
    on_log: Callable[[str], None] | None = None,
    reuse_from: list[Path] | None = None,
) -> tuple[Path, Path]:
    """Tách `source` (video hoặc audio) thành ``(vocals.wav, no_vocals.wav)`` trong `workdir`.

    Đã có hai file từ lần trước thì trả luôn, không tách lại (tách 16 phút mất ~14 phút).
    `reuse_from`: các thư mục khác (vd. thư mục dự án phân tích) có thể đã có sẵn hai file này —
    chép sang `workdir` rồi dùng, khỏi tách lại.
    """
    workdir = Path(workdir)
    vocals, rest = workdir / "vocals.wav", workdir / "no_vocals.wav"

    def have(d: Path) -> bool:
        v, r = d / "vocals.wav", d / "no_vocals.wav"
        return v.exists() and r.exists() and v.stat().st_size > 1024

    if have(workdir):
        if on_log:
            on_log("Đã tách giọng gốc ở lần trước — dùng lại.")
        return vocals, rest
    for d in reuse_from or []:
        d = Path(d)
        if d != workdir and have(d):
            shutil.copy(d / "vocals.wav", vocals)
            shutil.copy(d / "no_vocals.wav", rest)
            if on_log:
                on_log("Dùng lại phần giọng / nền đã tách lúc phân tích video.")
            return vocals, rest

    if backend() != "demucs":
        return _split_onnx(Path(source), workdir, vocals, rest, on_progress, on_log)

    import torch
    from demucs.api import Separator, save_audio

    mix = _extract_stereo(Path(source), workdir / "mix44.wav")
    done = {"seconds": 0.0}

    def cb(info: dict) -> None:
        # Demucs gọi lại ở đầu/cuối mỗi đoạn; audio_length và segment_offset tính theo mẫu
        if on_progress and info.get("state") == "end":
            total = float(info.get("audio_length") or 0)
            if total > 0:
                frac = (float(info.get("segment_offset", 0)) + float(info.get("segment_length", 0))) / total
                on_progress(max(0.0, min(0.99, frac)))

    sep = Separator(model=MODEL, device="cpu", shifts=0, overlap=0.2, progress=False, callback=cb)
    if on_log:
        on_log(f"Tách giọng gốc khỏi nhạc nền bằng Demucs ({MODEL}) — chạy trên CPU, chờ khoảng "
               "bằng thời lượng video…")
    origin, stems = sep.separate_audio_file(mix)
    voc = stems["vocals"]
    save_audio(voc, vocals, samplerate=sep.samplerate, clip="rescale")
    save_audio(origin - voc, rest, samplerate=sep.samplerate, clip="rescale")
    del origin, stems, voc
    mix.unlink(missing_ok=True)
    if on_progress:
        on_progress(1.0)
    return vocals, rest


def _split_onnx(source: Path, workdir: Path, vocals: Path, rest: Path, on_progress, on_log) -> tuple[Path, Path]:
    """Tách bằng MDX-Net trên onnxruntime. Ghi ra file tạm rồi mới đổi tên: tách dở mà bị ngắt thì
    lần sau không nhặt nhầm hai file cụt làm "kết quả lần trước"."""
    from . import separate_onnx

    separate_onnx.download_model(on_log)
    mix = _extract_stereo(source, workdir / "mix44.wav")
    tmp_v, tmp_r = workdir / "vocals.part.wav", workdir / "no_vocals.part.wav"
    if on_log:
        on_log("Tách giọng gốc khỏi nhạc nền bằng MDX-Net (onnxruntime, CPU) — chờ khoảng một phần ba "
               "thời lượng video…")
    try:
        separate_onnx.split_file(mix, tmp_v, tmp_r, on_progress)
        tmp_v.replace(vocals)
        tmp_r.replace(rest)
    finally:
        for leftover in (mix, tmp_v, tmp_r):
            leftover.unlink(missing_ok=True)
    return vocals, rest
