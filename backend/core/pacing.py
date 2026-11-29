"""Nhịp ngắt của diễn viên: trong khung một câu thoại, diễn viên nói ở những quãng nào.

Diễn viên nói chậm, ngắt nghỉ dài (độc thoại, cảnh xúc động) thì câu đọc của TTS — đọc liền
một hơi — dứt sớm hơn diễn viên cả mấy giây: đo trên clip độc thoại 43 câu, 17 câu dứt sớm
hơn 0,6 s, có câu 3 s. Giãn tốc độ không chữa được (chậm quá 0,88× là lê thê). Module này tìm
các quãng diễn viên có tiếng trong khung câu thoại để `dubfit.pace_like_actor` ngắt câu đọc
theo đúng nhịp đó.

Dò bằng Silero VAD (đi kèm faster-whisper, cùng bộ dò mà bước nghe dùng); máy không có thì
dùng bộ dò theo năng lượng — bộ này chịu thua khi nhạc nền to (nhạc lấp hết chỗ nghỉ), khi đó
không thấy chỗ ngắt nào và câu đọc được để nguyên: sai theo hướng an toàn.
"""

from __future__ import annotations

import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

SR = 16000
# Đọc dư hai đầu khung cho bộ dò có ngữ cảnh (âm đầu câu không bị coi là chưa bắt đầu)
PAD = 0.3
# Diễn viên ngừng ngắn hơn thế là lấy hơi giữa hai chữ, không phải ngắt nhịp
MIN_PAUSE = 0.3
# Quãng có tiếng ngắn hơn thế là tiếng động lẻ, gộp vào quãng nghỉ
MIN_VOICED = 0.12

# Bộ dò năng lượng (dự phòng)
ENERGY_FRAME = 0.02
ENERGY_DROP_DB = 20.0   # thấp hơn mức nói to của chính đoạn này ngần ấy dB thì coi là lặng

AUDIO_NAMES = ("vocals.wav", "audio.wav")


def source(folders, video=None) -> Path | None:
    """File tiếng gốc để dò nhịp: giọng đã tách nhạc, rồi tới tiếng gốc 16 kHz, cuối cùng là video.

    Bản nghe thử và bản xuất phải gọi hàm này với cùng danh sách thư mục, để cả hai dò trên
    cùng một file và ra cùng một nhịp ngắt.
    """
    for folder in folders or []:
        for name in AUDIO_NAMES:
            path = Path(folder) / name
            if path.is_file():
                return path
    return Path(video) if video else None


def _resample(x: np.ndarray, sr: int) -> np.ndarray:
    if sr == SR or not x.size:
        return x.astype(np.float32)
    idx = np.linspace(0, x.size - 1, max(1, int(round(x.size * SR / sr))))
    return np.interp(idx, np.arange(x.size), x).astype(np.float32)


def _read_wav(path: Path, start: float, end: float) -> np.ndarray | None:
    try:
        with wave.open(str(path), "rb") as w:
            sr, ch, width, total = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
            if width != 2:
                return None
            a = max(0, min(total, int(start * sr)))
            b = max(a, min(total, int(end * sr)))
            w.setpos(a)
            x = np.frombuffer(w.readframes(b - a), dtype="<i2").astype(np.float32) / 32768.0
    except (OSError, EOFError, wave.Error):
        return None
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return _resample(x, sr)


def _read_media(path: Path, start: float, end: float) -> np.ndarray | None:
    """Cắt đúng một khúc tiếng từ video bằng ffmpeg (không ghi file tạm)."""
    from . import media

    cmd = [
        media.ffmpeg_exe(), "-hide_banner", "-nostdin", "-loglevel", "error",
        "-ss", f"{max(0.0, start):.3f}", "-t", f"{max(0.0, end - start):.3f}", "-i", str(path),
        "-vn", "-ac", "1", "-ar", str(SR), "-f", "s16le", "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=30,
                              creationflags=(0x08000000 if sys.platform == "win32" else 0))
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or len(proc.stdout) < 2:
        return None
    return np.frombuffer(proc.stdout[: len(proc.stdout) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0


def read_slice(path, start: float, end: float) -> np.ndarray | None:
    """Tiếng mono 16 kHz của `path` trong [start, end] giây; None nếu không đọc được."""
    path = Path(path)
    if end <= start or not path.is_file():
        return None
    if path.suffix.lower() == ".wav":
        x = _read_wav(path, start, end)
        if x is not None:
            return x
    return _read_media(path, start, end)


def _silero(x: np.ndarray) -> list[tuple[float, float]] | None:
    """Quãng có tiếng người theo Silero; None nếu máy không có faster-whisper."""
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
    except Exception:
        return None
    if x.size < 512:
        return []
    try:
        # cùng mức với bản đồ "sát" của bước nghe (asr._vad_options, tight=True)
        opts = VadOptions(threshold=0.35, min_speech_duration_ms=80, min_silence_duration_ms=120, speech_pad_ms=60)
        return [(s["start"] / SR, s["end"] / SR) for s in get_speech_timestamps(x, opts)]
    except Exception:
        return None


def _energy(x: np.ndarray) -> list[tuple[float, float]]:
    """Quãng có tiếng theo năng lượng: khung nào to gần bằng lúc nói to của chính đoạn này."""
    frame = int(ENERGY_FRAME * SR)
    count = x.size // frame
    if count < 5:
        return []
    y = np.append(x[0], x[1:] - 0.97 * x[:-1])  # nhấn tần số cao: bớt tiếng ù, tiếng trầm của nhạc
    level = np.sqrt((y[: count * frame].reshape(count, frame) ** 2).mean(axis=1))
    top = float(np.percentile(level, 90))
    if top <= 1e-5:
        return []
    loud = level > top * 10 ** (-ENERGY_DROP_DB / 20)
    out, i = [], 0
    while i < count:
        if not loud[i]:
            i += 1
            continue
        j = i
        while j < count and loud[j]:
            j += 1
        out.append((i * ENERGY_FRAME, j * ENERGY_FRAME))
        i = j
    return out


def tidy(segments, span: float) -> list[tuple[float, float]]:
    """Gọt các quãng có tiếng vào [0, span]: nối chỗ ngừng ngắn, bỏ tiếng động lẻ."""
    kept: list[list[float]] = []
    for a, b in sorted(segments):
        a, b = max(0.0, a), min(span, b)
        if b - a <= 0:
            continue
        if kept and a - kept[-1][1] < MIN_PAUSE:
            kept[-1][1] = max(kept[-1][1], b)
        else:
            kept.append([a, b])
    kept = [s for s in kept if s[1] - s[0] >= MIN_VOICED]
    merged: list[list[float]] = []
    for a, b in kept:  # bỏ tiếng động lẻ xong có thể lộ ra chỗ ngừng ngắn mới
        if merged and a - merged[-1][1] < MIN_PAUSE:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    return [(round(a, 3), round(b, 3)) for a, b in merged]


def actor_segments(path, start: float, end: float) -> list[tuple[float, float]]:
    """Các quãng diễn viên có tiếng trong khung [start, end], tính bằng giây KỂ TỪ `start`.

    Trả về `[]` khi không đọc / không dò được — bên gọi coi như không biết nhịp và để nguyên câu đọc.
    """
    if path is None or end - start < 2 * MIN_PAUSE:
        return []
    lead = min(PAD, max(0.0, start))
    x = read_slice(path, start - lead, end + PAD)
    if x is None or x.size < SR // 4:
        return []
    found = _silero(x)
    if found is None:
        found = _energy(x)
    return tidy([(a - lead, b - lead) for a, b in found], end - start)
