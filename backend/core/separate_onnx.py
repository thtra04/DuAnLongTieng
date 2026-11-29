"""Tách giọng nói khỏi nhạc nền bằng MDX-Net chạy trên onnxruntime — không cần torch hay Demucs.

`separate.py` vốn chỉ biết Demucs (cần torch + torchaudio + demucs). Máy chỉ cài nhóm `tts` thì
không có mấy thứ đó, nên chế độ "bỏ giọng gốc" lặng lẽ rơi về "giữ tiếng gốc, hạ nhỏ": giọng
gốc vẫn nghe thấy dưới giọng lồng, chỗ diễn viên nói to thì lấn cả giọng lồng. onnxruntime thì
máy nào lồng tiếng được cũng có (VieNeu-TTS chạy bằng nó), nên đây là đường dự phòng.

Model: `UVR-MDX-NET-Voc_FT.onnx` (67 MB) từ kho model công khai của Ultimate Vocal Remover.
Vào: phổ STFT của tiếng stereo 44,1 kHz; ra: phổ của riêng GIỌNG. Nền = tiếng gốc − giọng, nên
tiếng động và nhạc được giữ nguyên vẹn, chỉ phần model nhận là giọng mới bị lấy đi.

Đọc / ghi theo từng khúc ~6 giây nên bộ nhớ không phụ thuộc độ dài phim.
"""

from __future__ import annotations

import hashlib
import threading
import wave
from pathlib import Path
from typing import Callable

import numpy as np

from ..config import MODEL_DIR

MODEL_FILE = "UVR-MDX-NET-Voc_FT.onnx"
MODEL_URL = "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/" + MODEL_FILE
MODEL_BYTES = 66_762_490
MODEL_SHA256 = "534b2070fcc7df514b13ef660dc8cbb328679c2374d04354a5c42bb14ecce111"

SR = 44100
# Thông số của đúng model này (đầu vào [lô, 4, 3072, 256]); đổi model là phải đổi theo.
N_FFT = 7680
HOP = 1024
DIM_F = 3072
DIM_T = 256
# Model ước lượng giọng hơi nhỏ hơn thật; nhân bù theo khuyến nghị của bộ model
COMPENSATE = 1.021

CHUNK = HOP * (DIM_T - 1)      # số mẫu một khúc đưa vào model (~5,9 s)
TRIM = N_FFT // 2              # mép mỗi khúc bị méo do cửa sổ STFT -> bỏ, lấy từ khúc bên cạnh
STEP = CHUNK - 2 * TRIM        # mỗi khúc góp ngần này mẫu vào kết quả (~5,7 s)

_WINDOW = np.hanning(N_FFT + 1)[:-1].astype(np.float32)   # Hann tuần hoàn, như torch.hann_window
_BINS = N_FFT // 2 + 1

_lock = threading.Lock()
_session = None


class SeparateError(RuntimeError):
    pass


def model_path() -> Path:
    return MODEL_DIR / "uvr_mdx" / MODEL_FILE


def have_model() -> bool:
    p = model_path()
    return p.is_file() and p.stat().st_size == MODEL_BYTES


def available() -> tuple[bool, str]:
    """Chạy được đường ONNX không. Model chưa có thì sẽ tự tải ở lần tách đầu tiên."""
    import importlib.util

    try:
        if importlib.util.find_spec("onnxruntime") is None:
            return False, "Chưa có onnxruntime (cài extra `tts`)."
    except (ImportError, ValueError):
        return False, "Chưa có onnxruntime (cài extra `tts`)."
    return True, ""


def download_model(on_log: Callable[[str], None] | None = None,
                   on_progress: Callable[[float], None] | None = None) -> Path:
    """Tải model về `MODEL_DIR/uvr_mdx` (một lần), kiểm đúng kích thước và mã băm rồi mới dùng."""
    path = model_path()
    if have_model():
        return path
    import httpx

    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    if on_log:
        on_log(f"Tải model tách giọng {MODEL_FILE} ({MODEL_BYTES / 1e6:.0f} MB, một lần) từ github.com/TRvlvr/model_repo…")
    digest, got = hashlib.sha256(), 0
    try:
        with httpx.stream("GET", MODEL_URL, follow_redirects=True, timeout=60.0) as resp:
            resp.raise_for_status()
            with part.open("wb") as fh:
                for block in resp.iter_bytes(1 << 20):
                    fh.write(block)
                    digest.update(block)
                    got += len(block)
                    if on_progress:
                        on_progress(min(0.99, got / MODEL_BYTES))
    except Exception as exc:
        part.unlink(missing_ok=True)
        raise SeparateError(f"Không tải được model tách giọng: {exc}") from exc
    if got != MODEL_BYTES or digest.hexdigest() != MODEL_SHA256:
        part.unlink(missing_ok=True)
        raise SeparateError("File model tải về không đúng (sai kích thước hoặc mã băm) — đã bỏ, không dùng.")
    part.replace(path)
    return path


def _get_session():
    global _session
    with _lock:
        if _session is None:
            import onnxruntime as ort

            _session = ort.InferenceSession(str(model_path()), providers=["CPUExecutionProvider"])
        return _session


# ------------------------------------------------------------------ STFT


def _stft(x: np.ndarray) -> np.ndarray:
    """`x` (kênh, CHUNK) -> phổ phức (kênh, tần số, DIM_T); như torch.stft(center=True, reflect)."""
    padded = np.pad(x, ((0, 0), (TRIM, TRIM)), mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(padded, N_FFT, axis=1)[:, ::HOP]
    return np.fft.rfft(frames * _WINDOW, axis=2).transpose(0, 2, 1)


_ENVELOPE: np.ndarray | None = None


def _istft(spec: np.ndarray) -> np.ndarray:
    """Ngược của `_stft`: phổ (kênh, tần số, DIM_T) -> (kênh, CHUNK)."""
    global _ENVELOPE
    frames = np.fft.irfft(spec.transpose(0, 2, 1), n=N_FFT, axis=2) * _WINDOW
    count = frames.shape[1]
    total = N_FFT + HOP * (count - 1)
    if _ENVELOPE is None or _ENVELOPE.size != total:
        env = np.zeros(total, dtype=np.float64)
        for t in range(count):
            env[t * HOP:t * HOP + N_FFT] += _WINDOW.astype(np.float64) ** 2
        _ENVELOPE = np.maximum(env, 1e-8)
    out = np.zeros((frames.shape[0], total), dtype=np.float64)
    for t in range(count):
        out[:, t * HOP:t * HOP + N_FFT] += frames[:, t]
    out /= _ENVELOPE
    return out[:, TRIM:TRIM + CHUNK].astype(np.float32)


def _vocals_of(chunk: np.ndarray, run) -> np.ndarray:
    """Giọng trong một khúc stereo (2, CHUNK). `run`: hàm chạy model trên mảng [1, 4, DIM_F, DIM_T]."""
    spec = _stft(chunk)
    feed = np.stack([spec[0].real, spec[0].imag, spec[1].real, spec[1].imag])[None, :, :DIM_F].astype(np.float32)
    got = np.asarray(run(feed), dtype=np.float32)[0]
    full = np.zeros((4, _BINS, DIM_T), dtype=np.float32)
    full[:, :DIM_F] = got
    voc = np.stack([full[0] + 1j * full[1], full[2] + 1j * full[3]])
    return _istft(voc) * COMPENSATE


# ------------------------------------------------------------------ tách cả file


def _read_block(wav: wave.Wave_read, frames: int) -> np.ndarray:
    raw = wav.readframes(frames)
    data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    return data.reshape(-1, 2).T if data.size else np.zeros((2, 0), dtype=np.float32)


def _write_block(wav: wave.Wave_write, block: np.ndarray) -> None:
    wav.writeframes((np.clip(block.T, -1.0, 1.0) * 32767.0).astype("<i2").tobytes())


def split_file(mix_wav: Path, vocals_wav: Path, rest_wav: Path,
               on_progress: Callable[[float], None] | None = None, run=None) -> None:
    """Tách `mix_wav` (stereo 44,1 kHz, 16 bit) thành giọng và nền, ghi ra hai file cùng định dạng.

    Mỗi lượt đưa vào model một khúc `CHUNK` mẫu nhưng chỉ lấy `STEP` mẫu ở giữa; hai mép lấy từ
    khúc kế bên, nên chỗ nối không có vết. `run` chỉ để kiểm thử (thay cho phiên onnxruntime).
    """
    if run is None:
        session = _get_session()
        name = session.get_inputs()[0].name

        def run(feed):  # noqa: E306
            return session.run(None, {name: feed})[0]

    with wave.open(str(mix_wav), "rb") as src:
        if (src.getnchannels(), src.getsampwidth(), src.getframerate()) != (2, 2, SR):
            raise SeparateError("Tiếng đưa vào tách phải là WAV stereo 44,1 kHz 16 bit.")
        total = src.getnframes()
        with wave.open(str(vocals_wav), "wb") as out_v, wave.open(str(rest_wav), "wb") as out_r:
            for out in (out_v, out_r):
                out.setnchannels(2)
                out.setsampwidth(2)
                out.setframerate(SR)
            # `window` luôn là CHUNK mẫu: TRIM mẫu trước vùng cần lấy, STEP mẫu cần lấy, TRIM mẫu sau
            window = np.zeros((2, CHUNK), dtype=np.float32)
            head = _read_block(src, STEP + TRIM)
            window[:, TRIM:TRIM + head.shape[1]] = head
            done = 0
            while done < total:
                voc = _vocals_of(window, run)[:, TRIM:TRIM + STEP]
                mix = window[:, TRIM:TRIM + STEP]
                keep = min(STEP, total - done)
                _write_block(out_v, voc[:, :keep])
                _write_block(out_r, (mix - voc)[:, :keep])
                done += keep
                if on_progress:
                    on_progress(min(0.99, done / max(1, total)))
                nxt = _read_block(src, STEP)
                window = np.concatenate([window[:, STEP:], np.zeros((2, STEP), dtype=np.float32)], axis=1)
                window[:, 2 * TRIM:2 * TRIM + nxt.shape[1]] = nxt
    if on_progress:
        on_progress(1.0)
