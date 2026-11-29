"""Dò và che phụ đề cứng — chữ đã nung sẵn trong hình của video gốc.

Phim tải về thường đã có phụ đề tiếng gốc nung vào hình. Nung thêm phụ đề tiếng
Việt lên thì hai dòng chữ chồng nhau, đọc không nổi. Module này tìm dải chứa phụ
đề gốc, để lúc nung thì che dải đó (làm mờ hoặc phủ hộp tối) rồi đặt phụ đề mới
lên đúng chỗ.

Cách dò. Lấy một khung hình ở giữa mỗi dòng thoại (đã biết mốc từ bước nhận
dạng), đánh dấu điểm "giống nét chữ phụ đề": sáng, có viền tối sát bên, và
**mảnh** (mảng sáng to như áo trắng, bầu trời bị loại). Rồi tìm dải hàng ngang mà
ở hai câu thoại liền nhau đều dày nét chữ **nhưng nét đã đổi khác** — vì câu
thoại đổi thì chữ phụ đề đổi, còn cảnh nền trong cùng một cảnh quay thì đứng yên.

Đã thử và bỏ hai cách đơn giản hơn (đo trên 3 video có phụ đề + 2 bản cắt bỏ phụ
đề, xem tests/test_hardsub.py):
  * so khung có thoại với khung im lặng — hỏng khi phụ đề nán lại suốt khoảng lặng;
  * ngưỡng tuyệt đối cho mật độ nét — phim hoạt hình có viền đen khắp hình.
"""

from __future__ import annotations

import math
import subprocess
from pathlib import Path

import numpy as np

from . import media
from .subtitles import Cue

WIDTH = 480                 # khung được thu nhỏ về bề ngang này cho nhanh
MAX_FRAMES = 36
BRIGHT = 200                # nét chữ phụ đề: trắng / vàng
CONTRAST = 120              # ...có viền tối hẳn trong vòng 2 px
ROW_HIT = 0.015             # hàng có >= 1,5 % điểm là nét chữ...
ROW_REL = 2.0               # ...và dày gấp đôi mức trung vị các hàng của chính khung đó
SAME_IOU = 0.5              # nét ở hai câu liền nhau trùng nhau hơn ngần này = cảnh nền đứng yên
LOOKAHEAD = 3               # so mỗi khung với ngần này khung kế tiếp (một dòng phụ đề dài qua vài câu)
LONG_LINE_PCT = 100         # che theo câu rộng nhất trong các khung mẫu (không theo câu trung bình).
                            # Đo thật: phân vị 90–95 % vẫn hụt — "Carol" câu dài cần ±0,32 mà chỉ khung
                            # rộng nhất đạt ±0,30. Che mờ dư một chút gần như không hại, che thiếu là lộ chữ.
COMPANION_GAP = 3.0         # dòng phụ đề đi kèm (song ngữ) cách dải chính không quá ngần này lần chiều cao
                            # dải lõi (lõi chỉ là các hàng điểm cao nhất, thấp hơn dòng chữ thật: "Carol" 5 hàng, cách 11)
COMPANION_REL = 4.0         # ...mật độ nét gấp ngần này lần mức nền của khung
COMPANION_MIN_DENSITY = 0.004
COMPANION_PRESENT = 0.15    # ...có chữ ở ít nhất ngần này phần số khung
COMPANION_CHANGE = 0.5      # ...và chữ đổi theo câu ở ít nhất ngần này phần số lần so (chữ tĩnh, logo thì ~0)
# Đo được: có phụ đề 0,56–0,97; không có 0,00–0,14 (anime, clip QA: 0,04–0,07). Clip ghép nhiều
# phim (BV1yX4y1C7zP, 28/11/2026) chỉ được 0,3996 — mỗi phim để phụ đề một độ cao, xen cảnh không
# chữ — ngưỡng 0,4 cũ bỏ sót, nung xong chữ Trung cũ lộ dưới chữ Việt.
MIN_SCORE = 0.3
MIN_BAND, MAX_BAND = 0.015, 0.25   # chiều cao dải hợp lệ, tính theo chiều cao khung
CENTER_TOL = 0.15           # tâm nét chữ theo chiều ngang phải cách giữa khung <= 15 %


# ------------------------------------------------------------------ lấy khung


def _size(info: dict) -> tuple[int, int]:
    w, h = int(info.get("width") or 0), int(info.get("height") or 0)
    if w <= 0 or h <= 0:
        raise ValueError("Không đọc được kích thước khung hình.")
    return WIDTH, max(2, int(round(h * WIDTH / w / 2)) * 2)


def grab_frame(video: str | Path, t: float, size: tuple[int, int]) -> np.ndarray | None:
    """Một khung xám ở giây `t`, thu về `size`. None nếu không đọc được."""
    w, h = size
    cmd = [
        media.ffmpeg_exe(), "-hide_banner", "-loglevel", "error",
        "-ss", f"{max(0.0, t):.3f}", "-i", str(video), "-frames:v", "1",
        "-vf", f"scale={w}:{h},format=gray", "-f", "rawvideo", "pipe:1",
    ]
    try:
        raw = subprocess.run(
            cmd, capture_output=True, timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    if len(raw) < w * h:
        return None
    return np.frombuffer(raw[: w * h], dtype=np.uint8).reshape(h, w)


def sample_times(cues: list[Cue]) -> list[float]:
    """Giữa các dòng thoại đủ dài, theo thứ tự thời gian, tối đa `MAX_FRAMES` mốc."""
    spoken = sorted((c for c in cues if c.end - c.start >= 0.6), key=lambda c: c.start)
    times = [(c.start + c.end) / 2 for c in spoken]
    if len(times) > MAX_FRAMES:
        step = len(times) / MAX_FRAMES
        times = [times[int(i * step)] for i in range(MAX_FRAMES)]
    return times


# ------------------------------------------------------------- nét chữ


def _window(a: np.ndarray, r: int, op, fill) -> np.ndarray:
    """Áp `op` (max/min/or/and) trên cửa sổ (2r+1)² quanh mỗi điểm."""
    h, w = a.shape
    pad = np.pad(a, r, mode="constant", constant_values=fill) if fill is not None else np.pad(a, r, mode="edge")
    out = a.copy()
    for dy in range(2 * r + 1):
        for dx in range(2 * r + 1):
            op(out, pad[dy:dy + h, dx:dx + w], out=out)
    return out


def text_mask(gray: np.ndarray) -> np.ndarray:
    """Điểm giống nét chữ phụ đề: sáng, có viền tối trong vòng 2 px, và nét mảnh."""
    g = gray.astype(np.int16)
    lo = _window(g, 2, np.minimum, None)
    bright = g >= BRIGHT
    # Mở ảnh (co rồi giãn 1 px): thứ còn lại là mảng sáng dày — áo trắng, mây, đèn.
    # Nét chữ phụ đề mảnh hơn 3 px nên biến mất khi co, không bị tính vào mảng dày.
    thick = _window(_window(bright, 1, np.logical_and, False), 1, np.logical_or, False)
    return bright & (g - lo >= CONTRAST) & ~thick


# ------------------------------------------------------------------ dò dải


def band_score(masks: list[np.ndarray]) -> np.ndarray:
    """Điểm "dải phụ đề" của từng hàng: tỉ lệ cặp câu liền nhau mà hàng đó dày nét
    chữ ở cả hai khung nhưng nét đã đổi (chữ mới), không phải cảnh nền đứng yên."""
    h = masks[0].shape[0]
    rows = np.stack([m.mean(axis=1) for m in masks])
    base = np.median(rows, axis=1, keepdims=True) + 0.002
    dense = (rows >= ROW_HIT) & (rows / base >= ROW_REL)
    changed = []
    grown = [_window(m, 1, np.logical_or, False) for m in masks]  # nới 1 px cho khung lấy lệch một chút
    for a in range(len(masks) - 1):
        # So với vài khung kế tiếp chứ không chỉ khung liền sau: một dòng phụ đề nung sẵn hay
        # kéo dài qua 2–3 câu Whisper nghe được, nên hai khung liền nhau thấy cùng một dòng.
        # Đo thật (clip luyện thoại bilibili, video dọc): so khung liền sau chỉ được 0,30 dù
        # dải đúng chỗ. Chữ tĩnh (kịch bản in sẵn, logo) thì khung nào cũng giống -> vẫn 0.
        hit = np.zeros(h, dtype=bool)
        for b in range(a + 1, min(len(masks), a + 1 + LOOKAHEAD)):
            inter = (masks[a] & grown[b]).sum(axis=1)
            union = (masks[a] | masks[b]).sum(axis=1)
            iou = inter / np.maximum(union, 1)
            hit |= dense[a] & dense[b] & (iou < SAME_IOU)
        changed.append(hit)
    score = np.mean(changed, axis=0) if changed else np.zeros(h)
    return np.convolve(score, np.ones(3) / 3, mode="same")


def _long_line_half(masks: list[np.ndarray], y0: int, y1: int) -> float:
    """Nửa bề ngang (tính từ giữa khung, 0–0,5) của câu dài: phân vị LONG_LINE_PCT các khung.

    Lấy nét xa nhất của từng khung, không gom cụm: chữ Hán khi thu nhỏ khung hở giữa các nét tới
    8 % bề ngang (đo thật), gom cụm là cắt cụt câu dài. Viền sát mép khung (2 %) thì bỏ; vật sáng lẻ
    trong dải có làm vùng che rộng thêm thì cũng chỉ là thêm một vệt mờ.
    """
    w = masks[0].shape[1]
    edge = max(1, int(0.02 * w))
    halves = []
    for m in masks:
        on = np.flatnonzero(m[y0:y1 + 1, edge:w - edge].any(axis=0)) + edge
        if on.size < 3:
            continue
        halves.append(max(abs(on[0] / w - 0.5), abs((on[-1] + 1) / w - 0.5)))
    return float(np.percentile(halves, LONG_LINE_PCT)) if halves else 0.0


def _with_companion(masks: list[np.ndarray], score: np.ndarray, y0: int, y1: int) -> tuple[int, int]:
    """Nới dải chính ra một dòng phụ đề đi kèm ngay trên / dưới nó, nếu có bằng chứng.

    Dòng đi kèm: mật độ nét gấp `COMPANION_REL` lần mức nền của khung, cao cỡ một dòng chữ, cách
    dải chính không quá `COMPANION_GAP` lần chiều cao dải, và chữ trong đó đổi theo câu
    (`_text_changes`). Đo thật (phim "Carol" trên bilibili, phụ đề Trung + Anh): dòng Trung mật độ
    ~0,008 trên nền 0,000; nền cảnh lấm tấm dưới phụ đề recap Disney 0,006 trên nền 0,003 — không gộp.
    """
    h = masks[0].shape[0]
    density = np.stack([m.mean(axis=1) for m in masks]).mean(axis=0)
    floor = max(COMPANION_MIN_DENSITY, COMPANION_REL * (float(np.median(density)) + 1e-4))
    like = density >= floor
    line_h = y1 - y0 + 1
    reach = int(COMPANION_GAP * line_h)
    # Chiều cao thật của dòng chính = lõi + phần đuôi điểm thấp hơn (lõi chỉ là hàng điểm cao
    # nhất: "Carol" lõi 6 hàng, cả dòng 9) — so cỡ dòng đi kèm với nó, không với lõi.
    full_lo, full_hi = y0, y1
    while full_lo > 0 and like[full_lo - 1]:
        full_lo -= 1
    while full_hi < h - 1 and like[full_hi + 1]:
        full_hi += 1
    full_h = full_hi - full_lo + 1
    lo, hi = y0, y1
    for step in (-1, 1):
        r = (y0 if step < 0 else y1) + step
        while 0 <= r < h and like[r]:  # phần đuôi điểm thấp của chính dòng chính: đi qua
            r += step
        gap = 0
        while 0 <= r < h and not like[r] and gap <= reach:
            r, gap = r + step, gap + 1
        if gap > reach or not 0 <= r < h:
            continue  # không có chữ, hoặc chữ ở quá xa: không phải dòng đi kèm
        block, miss = [], 0
        while 0 <= r < h and miss <= 1:  # cho hở một hàng trong dòng (nét ngang thưa)
            if like[r]:
                block.append(r)
                miss = 0
            else:
                miss += 1
            r += step
        if 0.4 * line_h <= len(block) <= 1.6 * full_h and _text_changes(masks, min(block), max(block)):
            lo, hi = min(lo, *block), max(hi, *block)
    return lo, hi


def _text_changes(masks: list[np.ndarray], a: int, b: int) -> bool:
    """Các hàng a..b có chữ ở đủ nhiều khung, và chữ đổi theo câu (so với vài khung kế tiếp)?

    Không dùng `band_score` cho dòng đi kèm: điểm đó chỉ tính ở hàng dày nét >= 1,5 %, mà dòng
    chữ mảnh (dòng Trung của phụ đề song ngữ khi khung bị thu nhỏ) chỉ ~0,8 % — đo thật "Carol":
    điểm 0,02–0,05 dù dòng đó đổi theo từng câu.
    """
    rows = [m[a:b + 1] for m in masks]
    need = max(3, int(0.002 * rows[0].size))
    present = [int(r.sum()) >= need for r in rows]
    if sum(present) < max(3, COMPANION_PRESENT * len(rows)):
        return False
    grown = [_window(r, 1, np.logical_or, False) for r in rows]
    pairs = changed = 0
    for i in range(len(rows) - 1):
        if not present[i]:
            continue
        nxt = [j for j in range(i + 1, min(len(rows), i + 1 + LOOKAHEAD)) if present[j]]
        if not nxt:
            continue
        pairs += 1
        changed += any((rows[i] & grown[j]).sum() / max(1, (rows[i] | rows[j]).sum()) < SAME_IOU for j in nxt)
    return pairs >= 2 and changed / pairs >= COMPANION_CHANGE


def find_band(frames: list[np.ndarray]) -> dict:
    """Tìm dải phụ đề trong các khung (theo thứ tự thời gian). Toạ độ là tỉ lệ 0–1."""
    if len(frames) < 4:
        return {"found": False, "reason": "Quá ít dòng thoại để dò phụ đề có sẵn."}
    h, w = frames[0].shape
    masks = [text_mask(f) for f in frames]
    score = band_score(masks)
    best = float(score.max())
    if best < MIN_SCORE:
        return {"found": False, "score": round(best, 3),
                "reason": "Không thấy phụ đề nung sẵn trong hình."}

    # Dải liền quanh đỉnh, cho phép đứt quãng nhỏ (khoảng giữa hai dòng chữ)
    on = score >= best * 0.4
    peak = int(score.argmax())
    y0 = y1 = peak
    slack = max(2, int(0.02 * h))
    while y0 > 0 and (on[y0 - 1] or on[max(0, y0 - 1 - slack):y0 - 1].any()):
        y0 -= 1
    while y1 < h - 1 and (on[y1 + 1] or on[y1 + 2:min(h, y1 + 2 + slack)].any()):
        y1 += 1
    while not on[y0]:
        y0 += 1
    while not on[y1]:
        y1 -= 1
    band_h = (y1 - y0 + 1) / h
    if not (MIN_BAND <= band_h <= MAX_BAND):
        return {"found": False, "score": round(best, 3),
                "reason": f"Dải chữ tìm được cao {band_h:.0%} khung — không giống phụ đề."}

    # Bề ngang: nơi nét chữ dồn lại trong dải
    cols = np.stack([m[y0:y1 + 1].mean(axis=0) for m in masks]).mean(axis=0)
    mass = np.cumsum(cols)
    if mass[-1] <= 0:
        return {"found": False, "score": round(best, 3), "reason": "Không thấy nét chữ trong dải."}
    x0 = int(np.searchsorted(mass, 0.02 * mass[-1]))
    x1 = int(np.searchsorted(mass, 0.98 * mass[-1]))
    center = float(np.searchsorted(mass, 0.5 * mass[-1])) / w
    if abs(center - 0.5) > CENTER_TOL:
        return {"found": False, "score": round(best, 3),
                "reason": "Dải chữ không canh giữa — có lẽ là vật sáng trong cảnh, không phải phụ đề."}

    # Phụ đề hai dòng / song ngữ (中英双字): dòng kia mảnh hơn khi khung bị thu nhỏ nên điểm thấp,
    # nhưng vẫn là nét chữ đổi theo câu nằm sát dải chính — che luôn, không thì lộ nguyên một dòng.
    y0, y1 = _with_companion(masks, score, y0, y1)
    band_h = (y1 - y0 + 1) / h

    # Chừa thêm cho viền chữ, dấu thanh và những câu dài hơn mẫu đã thấy
    # Đo thật (phim Nhật song ngữ, 28/11/2026): chữ thật ở 87–97 % mà chừa 30 % mỗi phía thì
    # dải thành 84–100 % — to, che cả cằm nhân vật. 20 % vẫn đủ cho viền chữ và dấu thanh.
    pad_y = max(0.012, 0.2 * band_h)
    top = max(0.0, y0 / h - pad_y)
    bottom = min(1.0, (y1 + 1) / h + pad_y)
    # Che theo câu DÀI chứ không theo câu trung bình: đo thật (recap bilibili) câu thường rộng
    # ±23 % quanh giữa khung nhưng một phần mười số câu tới ±41 % — che theo trung bình là lộ mép.
    half = max(0.15, abs(x0 / w - 0.5), abs((x1 + 1) / w - 0.5), _long_line_half(masks, y0, y1)) + 0.05
    left, right = max(0.0, 0.5 - half), min(1.0, 0.5 + half)  # phụ đề canh giữa: che đối xứng
    return {
        "found": True, "score": round(best, 3),
        "y0": round(top, 4), "y1": round(bottom, 4),
        "x0": round(left, 4), "x1": round(right, 4),
    }


def detect(video: str | Path, cues: list[Cue], info: dict | None = None) -> dict:
    """Dò dải phụ đề nung sẵn của `video`, dùng mốc thời gian của `cues`."""
    info = info or media.probe(video)
    if not info.get("width"):
        return {"found": False, "reason": "File không có hình."}
    size = _size(info)
    frames = [f for f in (grab_frame(video, t, size) for t in sample_times(cues)) if f is not None]
    out = find_band(frames)
    out["frames"] = len(frames)
    return out


# ------------------------------------------------------------------ che


MASK_MODES = ("blur", "box")


def clean_mask(raw) -> dict | None:
    """Kiểm tra cấu hình che từ giao diện. None = không che."""
    if not isinstance(raw, dict) or raw.get("mode") not in MASK_MODES:
        return None
    try:
        y0, y1 = float(raw["y0"]), float(raw["y1"])
        x0, x1 = float(raw.get("x0", 0.0)), float(raw.get("x1", 1.0))
    except (KeyError, TypeError, ValueError):
        return None
    y0, y1 = sorted((min(1.0, max(0.0, y0)), min(1.0, max(0.0, y1))))
    x0, x1 = sorted((min(1.0, max(0.0, x0)), min(1.0, max(0.0, x1))))
    if y1 - y0 < 0.005 or x1 - x0 < 0.05:
        return None
    return {"mode": raw["mode"], "y0": y0, "y1": y1, "x0": x0, "x1": x1}


# ----------------------------------------------- chỉ che lúc có chữ cũ, ô tự co theo chữ
# Che một dải cố định suốt cả video thì đoạn nhạc, cảnh không thoại cũng bị một vệt mờ to ở
# đáy, và câu ngắn cũng bị che rộng bằng câu dài nhất — người dùng thấy vướng (28/11/2026).
# Nên: quét riêng dải che, tách từng câu chữ cũ (chữ đổi = câu mới), đo đúng khung chữ của câu
# đó, rồi chỉ làm mờ đúng khung ấy trong đúng lúc câu ấy hiện.
SPAN_FPS = 5.0          # khung mỗi giây khi quét dải (đo thật: 3 khung/giây lộ 0,8 % khung có chữ ở chỗ chuyển câu nhanh)
SPAN_ROWS = 2           # khung có >= ngần này hàng dày nét chữ trong dải = đang có chữ cũ
SPAN_PAD = 0.4          # nới mỗi đầu (giây): chữ hiện / tắt giữa hai khung quét
CUE_PAD = (0.2, 0.3)    # (cách dự phòng) lúc phụ đề mới hiện cũng che, nới trước / sau
SPAN_JOIN = 1.0         # hai đoạn cách nhau ít hơn ngần này thì che liền, khỏi nhấp nháy
MAX_SPANS = 600         # tổng số đoạn trong bộ lọc ffmpeg (~27 ký tự/đoạn; dòng lệnh Windows tối đa ~32k)
TEXT_GAP = 0.04         # nét chữ cách cụm chữ giữa khung quá ngần này (tỉ lệ bề ngang) thì không
                        # phải chữ của câu đó (vật sáng trong cảnh) — không tính vào bề ngang ô che
BOX_PAD_X = 0.025       # ô che chừa thêm mỗi bên ngang (tỉ lệ bề ngang khung)
BOX_PAD_Y = 0.25        # ...và mỗi phía dọc (tỉ lệ bề cao chữ của câu), tối thiểu 1 % khung
MAX_BOXES = 6           # số cỡ ô khác nhau (mỗi cỡ một nhánh lọc ffmpeg)
MIN_TEXT_COVER = 0.3    # chữ cũ quét được phủ dưới ngần này thời gian phụ đề mới -> không tin
                        # bộ quét, che cả dải theo thời gian như cách dự phòng


def _band_px(mask: dict, size: tuple[int, int]) -> tuple[int, int, int, int]:
    w, h = size
    y0, y1 = int(mask["y0"] * h), max(int(mask["y0"] * h) + 1, int(round(mask["y1"] * h)))
    x0, x1 = int(mask["x0"] * w), max(int(mask["x0"] * w) + 1, int(round(mask["x1"] * w)))
    return y0, y1, x0, x1


def _scan(video: str | Path, mask: dict, info: dict, fps: float):
    """Từng khung (đã thu nhỏ, chỉ phần dải che) của `video`, `fps` khung mỗi giây."""
    size = _size(info)
    w, h = size
    y0, y1, x0, x1 = _band_px(mask, size)
    cmd = [
        media.ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-i", str(video), "-an",
        "-vf", f"fps={fps},scale={w}:{h},format=gray", "-f", "rawvideo", "pipe:1",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    n = 0
    try:
        while True:
            raw = proc.stdout.read(w * h)
            if len(raw) < w * h:
                break
            yield n / fps, np.frombuffer(raw, dtype=np.uint8).reshape(h, w)[y0:y1, x0:x1]
            n += 1
    finally:
        proc.stdout.close()
        proc.wait()
    if n == 0:
        raise RuntimeError("Không đọc được khung hình nào.")


def _text_half(cols: np.ndarray, w: int) -> float:
    """Nửa bề ngang (tỉ lệ khung) của cụm chữ quanh giữa khung, từ các cột có nét chữ.

    Phụ đề canh giữa: bắt đầu từ nét gần giữa nhất, nới sang hai bên chừng nào nét kế tiếp còn
    cách dưới `TEXT_GAP` (khoảng trắng giữa hai chữ). Đo thật (recap bilibili): vật sáng trong
    cảnh nằm cùng hàng với chữ làm ô che phình ra cả bề ngang khung.
    """
    if not len(cols):
        return 0.0
    cols = np.unique(cols)
    c = w / 2
    i = int(np.argmin(np.abs(cols + 0.5 - c)))
    if abs(cols[i] + 0.5 - c) > CENTER_TOL * w:  # không có chữ gần giữa -> lấy rộng cho chắc
        return float(np.percentile(np.abs(cols + 0.5 - c), 98)) / w
    gap = max(2, int(TEXT_GAP * w))
    lo = hi = i
    while lo > 0 and cols[lo] - cols[lo - 1] <= gap:
        lo -= 1
    while hi < len(cols) - 1 and cols[hi + 1] - cols[hi] <= gap:
        hi += 1
    return max(c - cols[lo], cols[hi] + 1 - c) / w


def text_events(video: str | Path, mask: dict, info: dict, fps: float = SPAN_FPS) -> list[dict]:
    """Các câu chữ cũ trong dải: `start`/`end` (giây) và khung chữ `top`/`bottom`/`half`
    (tỉ lệ khung hình; `half` = nửa bề ngang tính từ giữa khung). Chữ đổi thì sang câu mới."""
    w, h = _size(info)
    y0, _, x0, _ = _band_px(mask, (w, h))
    step = 1.0 / fps
    events: list[dict] = []
    prev = None
    for t, band in _scan(video, mask, info, fps):
        m = text_mask(band)
        dense = np.where(m.mean(axis=1) >= ROW_HIT)[0]
        if len(dense) < SPAN_ROWS:
            prev = None
            continue
        top, bottom = int(dense.min()), int(dense.max())
        half = _text_half(np.where(m[top:bottom + 1].any(axis=0))[0] + x0, w)
        same = False
        if prev is not None and events and t - events[-1]["end"] <= step * 1.5:
            inter = (m & _window(prev, 1, np.logical_or, False)).sum()
            same = inter / max(1, (m | prev).sum()) >= SAME_IOU
        box = {"top": (y0 + top) / h, "bottom": (y0 + bottom + 1) / h, "half": half}
        if same:
            ev = events[-1]
            ev["end"] = t + step
            ev["top"], ev["bottom"] = min(ev["top"], box["top"]), max(ev["bottom"], box["bottom"])
            ev["half"] = max(ev["half"], half)
            ev["times"].append(t)
        else:
            events.append({"start": t, "end": t + step, **box, "times": [t]})
        prev = m
    return events


def text_times(video: str | Path, mask: dict, info: dict, fps: float = SPAN_FPS) -> list[float]:
    """Các mốc (giây) mà trong dải `mask` đang có nét chữ phụ đề — quét `fps` khung mỗi giây."""
    return [t for ev in text_events(video, mask, info, fps) for t in ev["times"]]


def merge_spans(spans: list[tuple[float, float]], join: float = SPAN_JOIN,
                limit: int = MAX_SPANS) -> list[tuple[float, float]]:
    """Gộp các đoạn chồng / sát nhau; quá `limit` đoạn thì nới khoảng gộp tới khi đủ ít."""
    while True:
        out: list[tuple[float, float]] = []
        for a, b in sorted(spans):
            if out and a - out[-1][1] <= join:
                out[-1] = (out[-1][0], max(out[-1][1], b))
            else:
                out.append((a, b))
        if len(out) <= limit:
            return out
        join *= 2


def _cue_spans(cues: list[Cue]) -> list[tuple[float, float]]:
    return [(max(0.0, c.start - CUE_PAD[0]), c.end + CUE_PAD[1]) for c in cues
            if (c.text or c.text2 or "").strip()]


def _event_span(ev: dict) -> tuple[float, float]:
    return max(0.0, ev["start"] - SPAN_PAD), ev["end"] + SPAN_PAD


def _overlap(a: list[tuple[float, float]], b: list[tuple[float, float]]) -> float:
    a, b = merge_spans(a, 0.0, 10**9), merge_spans(b, 0.0, 10**9)
    return sum(max(0.0, min(x1, y1) - max(x0, y0)) for x0, x1 in a for y0, y1 in b)


def mask_spans(video: str | Path, mask: dict, info: dict, cues: list[Cue],
               fps: float = SPAN_FPS, events: list[dict] | None = None) -> list[tuple[float, float]] | None:
    """(Cách dự phòng) đoạn che cả dải: lúc có chữ cũ trong dải, cộng lúc phụ đề mới hiện.

    None = không quét được -> che suốt video (thà che thừa còn hơn lộ chữ cũ).
    """
    if events is None:
        try:
            events = text_events(video, mask, info, fps)
        except Exception:  # noqa: BLE001
            return None
    step = 1.0 / fps
    spans = [(max(0.0, t - SPAN_PAD), t + step + SPAN_PAD) for ev in events for t in ev["times"]]
    return merge_spans(spans + _cue_spans(cues))


def _event_box(ev: dict, band: dict) -> tuple[float, float, float]:
    """Ô che của một câu (y0, y1, nửa bề ngang), làm tròn để các câu cỡ gần nhau trùng ô."""
    py = max(0.01, BOX_PAD_Y * (ev["bottom"] - ev["top"]))
    y0 = max(band["y0"], math.floor((ev["top"] - py) * 100) / 100)
    y1 = min(band["y1"], math.ceil((ev["bottom"] + py) * 100) / 100)
    half = min((band["x1"] - band["x0"]) / 2, math.ceil((ev["half"] + BOX_PAD_X) * 40) / 40)
    return y0, max(y1, y0 + 0.01), max(0.05, half)


def _timeline_spans(events: list[dict], step: float) -> list[tuple[float, float]]:
    """Đoạn bật ô che của từng câu, theo dòng thời gian (không gộp trong từng cỡ ô).

    - Câu sau đến trong vòng `SPAN_JOIN` giây: câu trước kéo dài tới lúc câu sau bắt đầu (khỏi
      nhấp nháy), hai ô cùng bật thêm 1,5 khung quét ở chỗ chuyển (chữ đổi đâu đó giữa hai khung).
    - Đầu / cuối một chuỗi câu: nới `SPAN_PAD` (chữ hiện / tắt giữa hai khung quét).
    Đo thật (recap đọc liền): gộp trong từng cỡ ô làm ô to bật luôn suốt các câu ngắn ở giữa.
    """
    out = []
    for i, ev in enumerate(events):
        joined_prev = i > 0 and ev["start"] - events[i - 1]["end"] <= SPAN_JOIN
        joined_next = i + 1 < len(events) and events[i + 1]["start"] - ev["end"] <= SPAN_JOIN
        a = ev["start"] - (1.5 * step if joined_prev else SPAN_PAD)
        b = (max(ev["end"], events[i + 1]["start"]) + 1.5 * step) if joined_next else ev["end"] + SPAN_PAD
        out.append((max(0.0, a), b))
    return out


def _union_area_time(boxes: list[dict], grid: float = 0.1) -> float:
    """Diện tích × thời gian thật sự bị mờ (phần các ô chồng nhau chỉ tính một lần)."""
    if not boxes:
        return 0.0
    end = max((b for bx in boxes for _, b in bx["spans"]), default=0.0)
    total = 0.0
    for k in range(int(end / grid) + 1):
        t = (k + 0.5) * grid
        on = [bx for bx in boxes if any(a <= t <= b for a, b in bx["spans"])]
        if on:  # các ô cùng canh giữa: hợp ≈ ô cao nhất theo dọc × ô rộng nhất theo ngang
            y0, y1 = min(bx["y0"] for bx in on), max(bx["y1"] for bx in on)
            total += (y1 - y0) * max(bx["x1"] - bx["x0"] for bx in on) * grid
    return total


def _group_boxes(events: list[dict], band: dict, step: float, limit: int = MAX_BOXES) -> list[dict]:
    """Gom các câu theo ô; quá `limit` ô thì gộp cặp ô làm mờ thừa ít nhất (diện tích × thời gian)."""
    spans = _timeline_spans(events, step)
    groups: dict[tuple, list[tuple[float, float]]] = {}
    for ev, sp in zip(events, spans):
        groups.setdefault(_event_box(ev, band), []).append(sp)
    items = [[box, sps] for box, sps in groups.items()]

    def cost(box, sps):
        return (box[1] - box[0]) * 2 * box[2] * sum(b - a for a, b in sps)

    while len(items) > limit:
        best = None
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                (bi, ei), (bj, ej) = items[i], items[j]
                u = (min(bi[0], bj[0]), max(bi[1], bj[1]), max(bi[2], bj[2]))
                extra = cost(u, ei + ej) - cost(bi, ei) - cost(bj, ej)
                if best is None or extra < best[0]:
                    best = (extra, i, j, u)
        _, i, j, u = best
        items[i] = [u, items[i][1] + items[j][1]]
        del items[j]
    per_box = max(1, MAX_SPANS // max(1, len(items)))
    return [{"y0": b[0], "y1": b[1], "x0": 0.5 - b[2], "x1": 0.5 + b[2],
             "spans": merge_spans(sps, join=0.05, limit=per_box)} for b, sps in items]


def mask_plan(video: str | Path, mask: dict, info: dict, cues: list[Cue],
              fps: float = SPAN_FPS) -> dict | None:
    """Kế hoạch che tự tối ưu cho `mask` (dải đã dò). Trả một trong:

    - `{"boxes": [...], ...}`: mỗi ô che đúng cỡ câu chữ cũ, chỉ bật lúc câu đó hiện;
    - `{"spans": [...], ...}`: (dự phòng) che cả dải, chỉ lúc có chữ cũ hoặc phụ đề mới —
      khi bộ quét không đáng tin (chữ cũ quét được phủ quá ít thời gian phụ đề mới);
    - None: không quét được -> che cả dải suốt video như trước.
    Kèm `stats`: thời gian có che và tỉ lệ diện tích × thời gian so với che cả dải suốt video.
    """
    try:
        events = text_events(video, mask, info, fps)
    except Exception:  # noqa: BLE001
        return None
    duration = float(info.get("duration") or 0.0) or max((e["end"] for e in events), default=1.0)
    band_area_time = (mask["y1"] - mask["y0"]) * (mask["x1"] - mask["x0"]) * duration
    cue_spans = _cue_spans(cues)
    cue_time = sum(b - a for a, b in merge_spans(cue_spans, 0.0, 10**9))
    seen = _overlap([_event_span(e) for e in events], cue_spans)
    trusted = bool(events) and (cue_time < 5.0 or seen / cue_time >= MIN_TEXT_COVER)
    if not trusted:
        spans = mask_spans(video, mask, info, cues, fps, events=events)
        covered = sum(b - a for a, b in spans)
        return {"spans": spans, "stats": {
            "mode": "band", "events": len(events), "covered": covered,
            "area_ratio": covered * (mask["y1"] - mask["y0"]) * (mask["x1"] - mask["x0"]) / max(1e-9, band_area_time),
            "text_cover": seen / cue_time if cue_time else 0.0}}
    boxes = _group_boxes(events, mask, 1.0 / fps)
    covered = sum(b - a for a, b in merge_spans([s for bx in boxes for s in bx["spans"]], 0.0, 10**9))
    area_time = _union_area_time(boxes)
    return {"boxes": boxes, "stats": {
        "mode": "boxes", "events": len(events), "boxes": len(boxes), "covered": covered,
        "area_ratio": area_time / max(1e-9, band_area_time),
        "text_cover": seen / cue_time if cue_time else 1.0}}


def _box_filter(box: dict, mode: str, width: int, height: int, src: str, dst: str) -> tuple[str, int, int]:
    def even(v):
        return max(0, int(v) // 2 * 2)

    x, y = even(box["x0"] * width), even(box["y0"] * height)
    w = max(2, min(width - x, even(box["x1"] * width) - x))
    h = max(2, min(height - y, even(box["y1"] * height) - y))
    # Làm mờ đủ mạnh để chữ cũ thành vệt mờ, rồi phủ tối cho chữ mới nổi lên. Kiểu
    # "hộp" cũng làm mờ trước: chỉ phủ hộp đen 82 % thì chữ trắng vẫn lộ ra đọc được.
    sigma = max(6, min(40, h // 3))
    dark = 0.85 if mode == "box" else 0.28
    chain = (f"[{src}]crop={w}:{h}:{x}:{y},gblur=sigma={sigma}:steps=2,"
             f"drawbox=x=0:y=0:w={w}:h={h}:color=black@{dark}:t=fill[{dst}]")
    return chain, x, y


def _enable(spans) -> str:
    if spans is None:
        return ""
    # không có đoạn nào cần che thì giữ hình nguyên vẹn (vẫn để lớp phủ cho chuỗi lọc gọn)
    expr = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in spans) or "0"
    return f":enable='{expr}'"


def mask_filter(mask: dict, width: int, height: int) -> str:
    """Chuỗi bộ lọc ffmpeg che phụ đề cũ (một đầu vào, một đầu ra).

    - `mask["boxes"]`: mỗi ô một nhánh làm mờ, bật trong `spans` của ô đó;
    - `mask["spans"]`: che cả dải, chỉ trong các đoạn đó;
    - không có cả hai: che cả dải suốt video.
    """
    boxes = mask.get("boxes")
    if boxes:
        n = len(boxes)
        parts = ["split=" + str(n + 1) + "[hs_base]" + "".join(f"[hs_c{i}]" for i in range(n))]
        prev = "hs_base"
        for i, box in enumerate(boxes):
            chain, x, y = _box_filter(box, mask["mode"], width, height, f"hs_c{i}", f"hs_b{i}")
            parts.append(chain)
            out = "" if i == n - 1 else f"[hs_o{i}]"
            parts.append(f"[{prev}][hs_b{i}]overlay={x}:{y}{_enable(box.get('spans'))}{out}")
            prev = f"hs_o{i}"
        return ";".join(parts)
    chain, x, y = _box_filter(mask, mask["mode"], width, height, "hs_cut", "hs_blur")
    return f"split=2[hs_base][hs_cut];{chain};[hs_base][hs_blur]overlay={x}:{y}{_enable(mask.get('spans'))}"
