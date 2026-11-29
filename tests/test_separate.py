"""Kiểm thử bỏ giọng gốc (separate.py), trộn với nền đã tách (mux_dub bg_wav) và đọc lại câu TTS chạy loạn."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest

from backend.core import dubbing, separate, separate_onnx
from backend.core.subtitles import Cue


def _wav(path: Path, seconds: float = 1.0, sr: int = 48000, freq: float = 220.0, amp: float = 0.3) -> Path:
    t = np.arange(int(seconds * sr)) / sr
    x = (np.sin(2 * np.pi * freq * t) * amp * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(x.tobytes())
    return path


# ------------------------------------------------------------------ separate


def test_available_bao_thieu_thu_vien(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def fake(name, *a, **k):
        if name.startswith("demucs"):
            raise ImportError("no demucs")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake)
    monkeypatch.setattr(separate_onnx, "available", lambda: (False, "không có onnxruntime"))
    ok, why = separate.available()
    assert ok is False and "separate" in why and "tts" in why


def test_khong_co_demucs_thi_tach_bang_onnxruntime(monkeypatch):
    """Máy chỉ cài nhóm `tts`: trước đây lặng lẽ rơi về "giữ tiếng gốc, hạ nhỏ" — giọng gốc vẫn nghe thấy."""
    monkeypatch.setattr(separate, "_has_demucs", lambda: False)
    monkeypatch.setattr(separate_onnx, "available", lambda: (True, ""))
    assert separate.backend() == "onnx" and separate.available() == (True, "")
    monkeypatch.setattr(separate, "_has_demucs", lambda: True)
    assert separate.backend() == "demucs", "có Demucs thì vẫn ưu tiên Demucs"


# ------------------------------------------------------------------ tách bằng onnxruntime


def _stereo(path: Path, left, right) -> Path:
    data = np.stack([left, right], axis=1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(separate_onnx.SR)
        w.writeframes((np.clip(data, -1, 1) * 32767).astype("<i2").tobytes())
    return path


def _doc(path: Path):
    with wave.open(str(path), "rb") as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (2, 2, separate_onnx.SR)
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32).reshape(-1, 2).T / 32767


def test_stft_di_roi_ve_tra_lai_dung_tin_hieu():
    x = (np.random.default_rng(0).random((2, separate_onnx.CHUNK), dtype=np.float32) - 0.5)
    spec = separate_onnx._stft(x)
    assert spec.shape == (2, separate_onnx.N_FFT // 2 + 1, separate_onnx.DIM_T)
    back = separate_onnx._istft(spec)
    assert np.abs(back - x).max() < 1e-4


def test_tach_ca_file_theo_khuc_khong_mat_mau_khong_co_vet_noi(tmp_path):
    """Model giả coi nửa phổ là giọng: giọng = 0,5 × tiếng gốc ở MỌI mẫu, kể cả chỗ nối khúc và khúc cuối cụt."""
    n = int(separate_onnx.STEP * 2.4)  # ba khúc, khúc cuối không đầy
    t = np.arange(n) / separate_onnx.SR
    # mép file tắt dần: model chỉ trả phổ dưới 17,6 kHz, tín hiệu cắt cụt ở mép sẽ mất phần cao hơn
    taper = np.minimum(1.0, np.minimum(np.arange(n), n - 1 - np.arange(n)) / (0.05 * separate_onnx.SR))
    left = 0.4 * np.sin(2 * np.pi * 220 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 0.7 * t)) * taper
    right = 0.3 * np.sin(2 * np.pi * 330 * t) * taper
    mix = _stereo(tmp_path / "mix.wav", left, right)
    seen, progress = [], []

    def half(feed):
        seen.append(feed.shape)
        return feed * 0.5

    separate_onnx.split_file(mix, tmp_path / "v.wav", tmp_path / "r.wav", progress.append, run=half)
    assert seen == [(1, 4, separate_onnx.DIM_F, separate_onnx.DIM_T)] * 3
    src, voc, rest = _doc(mix), _doc(tmp_path / "v.wav"), _doc(tmp_path / "r.wav")
    assert voc.shape == src.shape == rest.shape
    want = src * 0.5 * separate_onnx.COMPENSATE
    assert np.abs(voc - want).max() < 2e-3
    assert np.abs(voc + rest - src).max() < 2e-3, "giọng + nền phải ra lại đúng tiếng gốc"
    assert progress[-1] == 1.0 and progress == sorted(progress)


def test_tu_choi_file_khong_dung_dinh_dang(tmp_path):
    with pytest.raises(separate_onnx.SeparateError, match="44,1 kHz"):
        separate_onnx.split_file(_wav(tmp_path / "mono.wav"), tmp_path / "v.wav", tmp_path / "r.wav", run=lambda f: f)


def test_split_vocals_duong_onnx_ghi_hai_file_va_don_file_tam(tmp_path, monkeypatch):
    monkeypatch.setattr(separate, "_has_demucs", lambda: False)
    monkeypatch.setattr(separate_onnx, "available", lambda: (True, ""))
    monkeypatch.setattr(separate_onnx, "download_model", lambda on_log=None, on_progress=None: tmp_path)
    t = np.arange(separate_onnx.SR) / separate_onnx.SR
    monkeypatch.setattr(separate, "_extract_stereo",
                        lambda video, out: _stereo(out, 0.3 * np.sin(2 * np.pi * 200 * t), 0.3 * np.sin(2 * np.pi * 300 * t)))
    real = separate_onnx.split_file
    monkeypatch.setattr(separate_onnx, "split_file",
                        lambda mix, v, r, on_progress=None: real(mix, v, r, on_progress, run=lambda f: f * 0.0))
    logs, progress = [], []
    vocals, rest = separate.split_vocals(tmp_path / "phim.mp4", tmp_path, on_progress=progress.append, on_log=logs.append)
    assert vocals.name == "vocals.wav" and rest.name == "no_vocals.wav" and vocals.exists() and rest.exists()
    assert np.abs(_doc(vocals)).max() < 1e-3 and np.abs(_doc(rest)).max() > 0.25
    assert sorted(p.name for p in tmp_path.iterdir()) == ["no_vocals.wav", "vocals.wav"], "file tạm đã dọn"
    assert any("MDX-Net" in line for line in logs) and progress[-1] == 1.0


def test_tach_do_dang_thi_khong_de_lai_file_cut(tmp_path, monkeypatch):
    monkeypatch.setattr(separate, "_has_demucs", lambda: False)
    monkeypatch.setattr(separate_onnx, "available", lambda: (True, ""))
    monkeypatch.setattr(separate_onnx, "download_model", lambda on_log=None, on_progress=None: tmp_path)
    monkeypatch.setattr(separate, "_extract_stereo", lambda video, out: _stereo(out, np.zeros(4410), np.zeros(4410)))

    def hong(mix, v, r, on_progress=None):
        Path(v).write_bytes(b"dang ghi do")
        raise RuntimeError("mất điện")

    monkeypatch.setattr(separate_onnx, "split_file", hong)
    with pytest.raises(RuntimeError):
        separate.split_vocals(tmp_path / "phim.mp4", tmp_path)
    assert list(tmp_path.iterdir()) == [], "lần sau không được nhặt nhầm file cụt làm kết quả cũ"


def test_model_tai_ve_sai_ma_bam_thi_bo(tmp_path, monkeypatch):
    import httpx

    monkeypatch.setattr(separate_onnx, "MODEL_DIR", tmp_path)

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def raise_for_status(self):
            pass

        def iter_bytes(self, n):
            yield b"khong phai model"

    monkeypatch.setattr(httpx, "stream", lambda *a, **k: Resp())
    with pytest.raises(separate_onnx.SeparateError, match="mã băm"):
        separate_onnx.download_model()
    assert not separate_onnx.model_path().exists() and not list((tmp_path / "uvr_mdx").glob("*.part"))


def test_split_vocals_dung_lai_ket_qua_cu(tmp_path):
    """Đã có vocals.wav + no_vocals.wav thì không chạy Demucs nữa (16 phút tách mất ~14 phút)."""
    v, r = _wav(tmp_path / "vocals.wav"), _wav(tmp_path / "no_vocals.wav")
    logs = []
    out = separate.split_vocals(tmp_path / "khong_ton_tai.mp4", tmp_path, on_log=logs.append)
    assert out == (v, r)
    assert any("lần trước" in m for m in logs)


def test_split_vocals_goi_demucs_va_ghi_hai_file(tmp_path, monkeypatch):
    """Giả lập Separator: vocals = nửa tín hiệu, nền = phần còn lại; kiểm tra file ra và tiến độ."""
    import sys
    import types

    src = _wav(tmp_path / "mix.wav", seconds=2.0)
    calls = {}

    class FakeSep:
        samplerate = 44100

        def __init__(self, **kw):
            calls["kw"] = kw

        def separate_audio_file(self, path):
            import torch

            calls["path"] = Path(path)
            cb = calls["kw"]["callback"]
            cb({"state": "end", "audio_length": 100, "segment_offset": 0, "segment_length": 50})
            cb({"state": "end", "audio_length": 100, "segment_offset": 50, "segment_length": 50})
            origin = torch.ones(2, 4410) * 0.5
            return origin, {"vocals": origin * 0.4}

    def fake_save(wav, path, samplerate, **kw):
        arr = wav.numpy() if hasattr(wav, "numpy") else np.asarray(wav)
        _wav(Path(path), seconds=arr.shape[-1] / samplerate, sr=samplerate, amp=float(abs(arr).max()))

    fake_api = types.SimpleNamespace(Separator=FakeSep, save_audio=fake_save)
    monkeypatch.setitem(sys.modules, "demucs", types.SimpleNamespace(api=fake_api))
    monkeypatch.setitem(sys.modules, "demucs.api", fake_api)
    monkeypatch.setattr(separate, "_extract_stereo", lambda video, out: _wav(out, seconds=0.1, sr=44100))
    pytest.importorskip("torch")

    progress = []
    vocals, rest = separate.split_vocals(src, tmp_path, on_progress=progress.append)
    assert vocals.exists() and rest.exists()
    assert calls["kw"]["model"] == separate.MODEL and calls["kw"]["device"] == "cpu"
    assert progress[-1] == 1.0 and 0.4 < progress[0] < 0.6
    assert not (tmp_path / "mix44.wav").exists()          # file tạm đã dọn


# ------------------------------------------------------------ mux với nền tách


def test_mux_dub_dung_nen_da_tach_lam_dau_vao_thu_ba(tmp_path, monkeypatch):
    bg = _wav(tmp_path / "no_vocals.wav")
    dub = _wav(tmp_path / "dub.wav")
    seen = {}
    monkeypatch.setattr(dubbing.media, "run_ffmpeg_progress", lambda args, *a, **k: seen.setdefault("args", args))
    monkeypatch.setattr(dubbing.media, "probe", lambda v: (_ for _ in ()).throw(AssertionError("không được probe")))
    dubbing.mux_dub(tmp_path / "phim.mp4", dub, tmp_path / "ra.mp4", original_volume=1.0, keep_original=True,
                    duck=False, bg_wav=bg)
    args = seen["args"]
    assert args[:6] == ["-i", str((tmp_path / "phim.mp4").resolve()), "-i", str(dub.resolve()), "-i", str(bg.resolve())]
    filt = args[args.index("-filter_complex") + 1]
    assert "[2:a]volume=1.0000" in filt and "[0:a]" not in filt


def test_mux_dub_khong_bg_wav_van_nhu_cu(tmp_path, monkeypatch):
    dub = _wav(tmp_path / "dub.wav")
    seen = {}
    monkeypatch.setattr(dubbing.media, "run_ffmpeg_progress", lambda args, *a, **k: seen.setdefault("args", args))
    monkeypatch.setattr(dubbing.media, "probe", lambda v: {"has_audio": True})
    dubbing.mux_dub(tmp_path / "phim.mp4", dub, tmp_path / "ra.mp4", original_volume=0.4, keep_original=True, duck=False)
    filt = seen["args"][seen["args"].index("-filter_complex") + 1]
    assert "[0:a]volume=0.4000" in filt and "[2:a]" not in filt


def test_duck_filter_nhan_nhan_dau_vao_nen():
    f = dubbing._duck_filter(0.5, 6.0, -18.0, 1.0, "[2:a]")
    assert "[2:a]volume=0.5000" in f and "sidechaincompress" in f


# ------------------------------------------------------- TTS đọc lại khi chạy loạn


class _Engine:
    """Lần đầu sinh 24 s (chạy loạn), lần sau sinh bình thường."""

    def __init__(self, bad_first: int):
        self.bad_first, self.calls = bad_first, 0

    def infer(self, text, **kw):
        self.calls += 1
        n = int((24.0 if self.calls <= self.bad_first else 0.8) * dubbing.SR)
        return 0.2 * np.sin(np.arange(n) * 0.03)


def test_build_dub_track_doc_lai_cau_chay_loan(tmp_path, monkeypatch):
    eng = _Engine(bad_first=1)
    monkeypatch.setattr(dubbing, "get_engine", lambda: eng)
    monkeypatch.setattr(dubbing, "_time_stretch", lambda a, f, d, t: a)
    cues = [Cue(start=0.0, end=1.5, text="x", text2="Xin chào các bạn.")]
    logs = []
    _, stats = dubbing.build_dub_track(cues, 3.0, tmp_path, voice="A", on_log=logs.append)
    assert stats["count"] == 1 and stats["failed"] == 0 and stats["runaway"] == 0
    assert eng.calls == 2 and any("đọc lại" in m for m in logs)


def test_build_dub_track_bo_cau_khi_doc_lai_van_loan(tmp_path, monkeypatch):
    eng = _Engine(bad_first=99)
    monkeypatch.setattr(dubbing, "get_engine", lambda: eng)
    cues = [Cue(start=0.0, end=1.5, text="x", text2="Xin chào các bạn.")]
    # đọc lại đủ số lần mà vẫn loạn -> bỏ câu; câu duy nhất bị bỏ thì báo lỗi không đọc được câu nào
    with pytest.raises(dubbing.DubError):
        dubbing.build_dub_track(cues, 4.0, tmp_path, voice="A")
    assert eng.calls == dubbing.RUNAWAY_RETRIES + 1


# ------------------------------------------------------------ dùng lại kết quả tách


def test_split_vocals_chep_tu_thu_muc_du_an_phan_tich(tmp_path):
    src_dir = tmp_path / "phan_tich"
    src_dir.mkdir()
    _wav(src_dir / "vocals.wav"), _wav(src_dir / "no_vocals.wav")
    work = tmp_path / "xuat"
    work.mkdir()
    logs = []
    v, r = separate.split_vocals(tmp_path / "x.mp4", work, on_log=logs.append, reuse_from=[tmp_path / "khong_co", src_dir])
    assert v == work / "vocals.wav" and r == work / "no_vocals.wav" and v.exists() and r.exists()
    assert any("lúc phân tích" in m for m in logs)


def test_analyze_steps_co_buoc_tach_khi_bat_tuy_chon():
    from backend.core.pipeline import analyze_steps

    base = {"source_type": "file", "sub_mode": "auto", "gender_split": True}
    assert "separate" not in [s.key for s in analyze_steps(base)]
    keys = [s.key for s in analyze_steps({**base, "separate_first": True})]
    assert keys.index("separate") < keys.index("gender")
    # Whisper cũng cần nghe trên giọng sạch, kể cả khi không nhận vai.
    ks = [s.key for s in analyze_steps({"sub_mode": "auto", "separate_first": True})]
    assert ks.index("separate") < ks.index("audio") < ks.index("asr")
    assert "separate" not in [s.key for s in analyze_steps({"sub_mode": "srt", "separate_first": True})]


def test_render_steps_co_buoc_tach_theo_che_do_tieng_goc():
    from backend.core.pipeline import render_steps

    cfg = {"outputs": {"dub": True}, "dub": {"voice": "A"}}
    assert "separate" in [s.key for s in render_steps(cfg)]            # mặc định voice_off
    cfg["dub"]["original_mode"] = "keep"
    assert "separate" not in [s.key for s in render_steps(cfg)]


# ------------------------------------------------------- chẻ đôi câu dài khi vẫn loạn


def test_split_middle_che_o_dau_phay_gan_giua():
    t = "Hôm nay trời đẹp quá đi mất, chúng ta cùng nhau đi dạo một vòng quanh hồ Tây nhé các bạn ơi."
    a, b = dubbing._split_middle(t)
    assert a.endswith(",") and b.startswith("chúng ta") and len(t) >= dubbing.SPLIT_MIN_CHARS
    assert dubbing._split_middle("Câu ngắn.") is None
    # không có dấu phẩy -> chẻ ở khoảng trắng gần giữa
    t2 = "một hai ba bốn năm sáu bảy tám chín mười mười một mười hai mười ba mười bốn mười lăm mười sáu"
    a2, b2 = dubbing._split_middle(t2)
    assert " " not in (a2[-1], b2[0]) and abs(len(a2) - len(b2)) < 20


class _LongEngine:
    """Câu dài (>= 90 ký tự) luôn loạn; nửa câu thì đọc bình thường."""

    def __init__(self):
        self.calls = []

    def infer(self, text, **kw):
        self.calls.append(text)
        secs = 24.0 if len(text) >= 90 else 1.2
        return 0.2 * np.sin(np.arange(int(secs * dubbing.SR)) * 0.03)


def test_build_dub_track_che_doi_cau_dai_thay_vi_bo(tmp_path, monkeypatch):
    eng = _LongEngine()
    monkeypatch.setattr(dubbing, "get_engine", lambda: eng)
    monkeypatch.setattr(dubbing, "_time_stretch", lambda a, f, d, t: a)
    text = "Hôm nay trời đẹp quá đi mất, chúng ta cùng nhau đi dạo một vòng quanh hồ Tây nhé các bạn ơi."
    cues = [Cue(start=0.0, end=3.0, text="x", text2=text)]
    logs = []
    _, stats = dubbing.build_dub_track(cues, 5.0, tmp_path, voice="A", on_log=logs.append)
    assert stats["count"] == 1 and stats["runaway"] == 0
    assert len(eng.calls) == dubbing.RUNAWAY_RETRIES + 1 + 2        # 3 lần cả câu + 2 nửa
    assert any("chẻ câu" in m for m in logs)
