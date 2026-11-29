"""Khớp thời gian lồng tiếng với lời thoại gốc.

Nguyên tắc: khán giả nhìn diễn viên mở miệng lúc nào thì phải nghe tiếng lồng lúc đó,
diễn viên dứt lời thì tiếng lồng cũng dứt. Bản cũ chỉ tăng tốc khi câu đọc vượt cả
KHOẢNG LẶNG phía sau, nên tiếng lồng luôn kéo dài tới sát câu kế — đo trên clip thật,
giọng Việt đọc 4–4,8 âm tiết/giây trong khi thoại gốc dứt sớm hơn nhiều.

Module này chỉ làm toán và xử lý mảng numpy (không gọi TTS, không gọi ffmpeg) để
`dubbing.py` dùng chung cho bản nghe thử và bản xuất, và để kiểm thử được bằng tay.

Thứ tự ép một câu vào khung, từ ít hại tới hại hơn:

1. bóp các quãng nghỉ bên trong câu đọc (không đụng tới tiếng nói);
2. tăng tốc tới `COMFORT_SPEED` — tai gần như không nhận ra;
3. mượn tối đa `LATE_MAX` giây khoảng lặng ngay sau câu thoại;
4. tăng tốc tiếp tới mức người dùng cho phép.
"""

from __future__ import annotations

import numpy as np

# Tiếng lồng được dứt sau diễn viên một chút: tỉ lệ khung thoại, kẹp trong [MIN, MAX] giây.
# Lồng tiếng không cần khớp khẩu hình tuyệt đối; trễ dưới ~1/4 giây thì mắt không bắt được.
GRACE_SHARE, GRACE_MIN, GRACE_MAX = 0.12, 0.08, 0.25
# Tăng tốc tới mức này nghe vẫn như người nói nhanh tự nhiên
COMFORT_SPEED = 1.2
# Vượt mức dễ chịu thì mới mượn khoảng lặng phía sau, và không quá ngần này giây
LATE_MAX = 0.35
# Câu đọc ngắn hơn hẳn khung thoại thì giãn ra cho khỏi dứt quá sớm
SLOW_BELOW = 0.78   # chỉ giãn khi câu đọc ngắn hơn ngần này phần khung thoại
SLOW_TO = 0.9       # giãn tới ngần này phần khung thoại...
MIN_TEMPO = 0.88    # ...nhưng không chậm hơn mức này (chậm nữa nghe lê thê)
SLOW_MIN_SPAN = 0.7  # câu thoại ngắn hơn thế thì không giãn
# Giãn tốc độ rồi vẫn ngắn thì nới các quãng nghỉ SẴN CÓ trong câu đọc (chỗ dấu phẩy): diễn viên
# nói chậm là nhờ ngắt nghỉ dài chứ không chỉ kéo dài từng chữ. Mỗi quãng nới thêm tối đa ngần này giây.
PAUSE_GROW_MAX = 0.8

# Quãng nghỉ bên trong câu đọc
PAUSE_FRAME = 0.01        # khung đo năng lượng
PAUSE_GATE = 0.035        # dưới ngần này phần RMS lớn nhất thì coi là lặng
PAUSE_MIN = 0.12          # lặng ngắn hơn là khép môi giữa hai âm tiết, không phải nghỉ
PAUSE_KEEP = 0.06         # bóp xong vẫn giữ lại ngần này giây mỗi quãng nghỉ
PAUSE_FADE = 0.004        # mép nối mềm để khỏi lách tách

# Hai câu chồng nhau: đẩy câu sau ra tối đa ngần này giây (nó sẽ tự đọc nhanh hơn để bắt kịp)
PUSH_MAX = 0.6
# Khác người nói thì được chồng nhẹ như đối đáp thật
CROSSTALK = 0.2
# Cùng người nói: chừa một nhịp lấy hơi giữa hai câu
BREATH = 0.05


def grace(span: float) -> float:
    """Số giây tiếng lồng được dứt sau khi diễn viên dứt lời."""
    return min(GRACE_MAX, max(GRACE_MIN, span * GRACE_SHARE))


def target_seconds(span: float, hard: float) -> float:
    """Tiếng lồng nên dứt trong bao nhiêu giây kể từ lúc diễn viên mở lời.

    `span`: diễn viên nói bao lâu. `hard`: còn bao nhiêu giây trước khi câu kế bắt đầu
    (hoặc hết video) — có thể nhỏ hơn `span` khi hai dòng phụ đề chồng nhau.
    """
    soft = max(0.0, span) + grace(max(0.0, span))
    return max(0.0, min(soft, hard)) if hard > 0 else 0.0


def late_cap(span: float, hard: float) -> float:
    """Sau mức `target_seconds`, còn được lấn thêm bao nhiêu giây khoảng lặng."""
    return max(0.0, min(hard - target_seconds(span, hard), LATE_MAX))


def budget_seconds(span: float, hard: float) -> float:
    """Câu đọc dài tối đa bao nhiêu giây (trước khi tăng tốc) thì vẫn khớp mà nghe tự nhiên.

    Dùng cho vòng rút gọn lời dịch: dự đoán vượt mức này thì nên viết gọn lại, vì
    phần dư chỉ còn cách tua nhanh quá mức dễ chịu.
    """
    return (target_seconds(span, hard) + late_cap(span, hard)) * COMFORT_SPEED


def plan(length: float, span: float, hard: float, max_speed: float, pause_room: float = 0.0,
         pause_count: int = 0) -> dict:
    """Quyết định bóp nghỉ bao nhiêu và đổi tốc độ thế nào cho một câu đọc dài `length` giây.

    Trả về ``{"squeeze": giây nghỉ cần bỏ, "factor": hệ số tốc độ (>1 nhanh lên, <1 chậm lại),
    "stretch": giây nghỉ cần thêm vào các quãng nghỉ sẵn có (sau khi đã giãn tốc độ),
    "target": giây, "late": giây được lấn}``. `pause_count`: câu đọc có mấy quãng nghỉ bên trong.
    """
    target = target_seconds(span, hard)
    late = late_cap(span, hard)
    out = {"squeeze": 0.0, "factor": 1.0, "stretch": 0.0, "short": False, "target": target, "late": late}
    if length <= 0 or target <= 0:
        if target <= 0 and length > 0 and max_speed > 1:
            out["factor"] = max_speed
        return out
    if length <= target:
        if span >= SLOW_MIN_SPAN and length < span * SLOW_BELOW:
            want = min(span * SLOW_TO, target)
            out["factor"] = max(MIN_TEMPO, length / want)
            short = want - length / out["factor"]
            out["stretch"] = max(0.0, min(short, max(0, pause_count) * PAUSE_GROW_MAX))
            out["short"] = True
        return out

    squeeze = min(max(0.0, pause_room), length - target)
    rest = length - squeeze
    comfort = min(COMFORT_SPEED, max_speed)
    if rest <= target:
        factor = 1.0
    elif rest / comfort <= target:
        factor = rest / target
    elif rest / comfort <= target + late:
        factor = comfort
    else:
        factor = min(max_speed, rest / (target + late))
    out.update(squeeze=squeeze, factor=max(1.0, factor))
    return out


# ------------------------------------------------------------ quãng nghỉ


def pauses(audio, sr: int) -> list[tuple[int, int]]:
    """Các quãng lặng BÊN TRONG câu đọc, dạng (mẫu đầu, mẫu cuối). Không tính lặng ở hai mép."""
    x = np.asarray(audio, dtype=np.float32).reshape(-1)
    frame = max(1, int(PAUSE_FRAME * sr))
    count = x.size // frame
    if count < 3:
        return []
    level = np.sqrt((x[: count * frame].reshape(count, frame) ** 2).mean(axis=1))
    top = float(level.max())
    if top <= 1e-5:
        return []
    quiet = level < max(top * PAUSE_GATE, 1e-4)
    need = max(1, int(round(PAUSE_MIN / PAUSE_FRAME)))
    out: list[tuple[int, int]] = []
    i = 0
    while i < count:
        if not quiet[i]:
            i += 1
            continue
        j = i
        while j < count and quiet[j]:
            j += 1
        if i > 0 and j < count and j - i >= need:
            out.append((i * frame, j * frame))
        i = j
    return out


def pause_room(audio, sr: int) -> float:
    """Bóp hết các quãng nghỉ thì bớt được bao nhiêu giây."""
    keep = int(PAUSE_KEEP * sr)
    return sum(max(0, b - a - keep) for a, b in pauses(audio, sr)) / sr


def squeeze_pauses(audio, sr: int, save: float):
    """Bỏ bớt `save` giây lặng, chia đều theo độ dài từng quãng nghỉ. Trả về (audio, giây đã bớt).

    Chỉ cắt phần GIỮA của quãng lặng nên đuôi âm tiết trước và đầu âm tiết sau còn nguyên.
    """
    x = np.asarray(audio, dtype=np.float32).reshape(-1)
    if save <= 0:
        return x, 0.0
    runs = pauses(x, sr)
    keep = int(PAUSE_KEEP * sr)
    rooms = [max(0, b - a - keep) for a, b in runs]
    total = sum(rooms)
    if total <= 0:
        return x, 0.0
    share = min(1.0, save * sr / total)
    fade = max(1, int(PAUSE_FADE * sr))
    ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
    cuts: list[tuple[int, int]] = []
    for (a, b), room in zip(runs, rooms):
        cut = int(room * share)
        if cut >= 2 * fade:
            lo = (a + b - cut) // 2
            cuts.append((lo, lo + cut))
    if not cuts:
        return x, 0.0
    parts, at = [], 0
    for lo, hi in cuts + [(x.size, x.size)]:
        piece = np.array(x[at:lo], dtype=np.float32)  # bản sao: không sửa mảng của bên gọi
        if piece.size >= 2 * fade:
            if at:
                piece[:fade] *= ramp
            if lo < x.size:
                piece[-fade:] *= ramp[::-1]
        parts.append(piece)
        at = hi
    return np.concatenate(parts), sum(hi - lo for lo, hi in cuts) / sr


def stretch_pauses(audio, sr: int, add: float):
    """Nới các quãng nghỉ bên trong câu đọc thêm tổng cộng `add` giây. Trả về (audio, giây đã thêm).

    Chia theo độ dài sẵn có của từng quãng (nghỉ dài là ranh giới vế lớn), mỗi quãng thêm tối đa
    `PAUSE_GROW_MAX`. Chỉ chèn lặng vào GIỮA quãng nghỉ; không có quãng nghỉ nào thì trả nguyên —
    không bao giờ ngắt giữa hai chữ đang đọc liền.
    """
    x = np.asarray(audio, dtype=np.float32).reshape(-1)
    runs = pauses(x, sr)
    if add <= 0 or not runs:
        return x, 0.0
    cap = PAUSE_GROW_MAX * sr
    sizes = np.array([b - a for a, b in runs], dtype=np.float64)
    grow = np.minimum(add * sr * sizes / sizes.sum(), cap)
    # phần bị chặn trần chia lại cho các quãng còn nới được
    for _ in range(len(runs)):
        left = add * sr - grow.sum()
        free = grow < cap - 1
        if left <= 1 or not free.any():
            break
        grow[free] = np.minimum(grow[free] + left * sizes[free] / sizes[free].sum(), cap)
    extra = grow.astype(int)
    parts, at = [], 0
    for (a, b), n in zip(runs, extra):
        mid = (a + b) // 2
        parts += [x[at:mid], np.zeros(n, dtype=np.float32)]
        at = mid
    parts.append(x[at:])
    return np.concatenate(parts), float(extra.sum()) / sr


# ------------------------------------------------------------ nhịp theo diễn viên
#
# Diễn viên nói chậm là nhờ NGẮT NGHỈ: "Dường như… em cũng bất giác… âm thầm nếm trải" trải trên 6 giây,
# còn câu đọc liền một hơi hết 2,5 giây rồi im. Biết diễn viên nói ở những quãng nào trong khung thoại
# (`pacing.actor_segments`) thì ngắt câu đọc ở chỗ tương ứng và chèn lặng, cho mỗi vế vào cùng lúc
# với vế của diễn viên.

# Chỗ ngắt trong câu đọc được lệch vị trí lý tưởng tối đa ngần này phần độ dài câu...
PACE_SNAP = 0.2
# ...riêng quãng nghỉ thật (chỗ dấu phẩy) được lệch xa hơn: đó là ranh giới vế chắc chắn, còn tỉ lệ
# dài ngắn giữa các vế của bản dịch thì không bao giờ khớp hẳn với câu gốc
PACE_SNAP_PAUSE = 0.35
# Không phải quãng nghỉ thật thì chỗ ngắt phải là chỗ tiếng tụt hẳn (âm tắc giữa hai tiếng): mức ở đó
# không quá ngần này phần so với đỉnh hai bên. Ngắt ở chỗ tụt nông là xé đôi một tiếng đang ngân.
PACE_DIP = 0.4
PACE_NEAR = 0.12        # so với đỉnh trong ngần này giây hai bên
# Không ngắt sát hai đầu câu hay sát chỗ ngắt trước
PACE_EDGE = 0.25
# Một chỗ ngắt chèn tối đa ngần này giây lặng
PACE_GAP_MAX = 2.5
PACE_FADE = 0.006
# Diễn viên mở lời sau mốc phụ đề từ ngần này giây trở lên (mốc phụ đề ôm cả khoảng lặng phía trước)
# thì câu đọc cũng vào trễ theo, sớm hơn diễn viên một nhịp nhỏ
PACE_LEAD_MIN = 0.3
PACE_LEAD_KEEP = 0.05


def boundaries(audio, sr: int) -> list[tuple[int, float]]:
    """Các chỗ có thể ngắt câu đọc: `(vị trí mẫu, độ rõ 0–1)`, xếp theo vị trí.

    Quãng nghỉ thật (chỗ dấu phẩy) có độ rõ 1. Ngoài ra là các chỗ tiếng tụt hẳn xuống giữa hai
    tiếng — thường là âm tắc (t, k, p, ch, đ…), cắt ở đó không chạm vào nguyên âm nào.
    """
    x = np.asarray(audio, dtype=np.float32).reshape(-1)
    frame = max(1, int(PAUSE_FRAME * sr))
    count = x.size // frame
    if count < 8:
        return []
    level = np.sqrt((x[: count * frame].reshape(count, frame) ** 2).mean(axis=1))
    smooth = np.convolve(level, np.ones(3) / 3, mode="same")
    real = pauses(x, sr)
    out: list[tuple[int, float]] = [((a + b) // 2, 1.0) for a, b in real]
    near = max(2, int(round(PACE_NEAR / PAUSE_FRAME)))
    dips: list[tuple[int, float]] = []
    for i in range(2, count - 2):
        if smooth[i] > smooth[i - 2:i + 3].min():
            continue
        peak = min(float(smooth[max(0, i - near):i].max()), float(smooth[i + 1:i + 1 + near].max()))
        if peak <= 1e-6 or smooth[i] / peak > PACE_DIP:
            continue
        pos = i * frame + frame // 2
        if any(a - frame <= pos <= b + frame for a, b in real):
            continue  # nằm trong quãng nghỉ thật, đã tính ở trên
        depth = 1.0 - float(smooth[i] / peak)
        if dips and pos - dips[-1][0] < 6 * frame:  # hai đáy sát nhau: giữ đáy sâu hơn
            if depth > dips[-1][1]:
                dips[-1] = (pos, depth)
            continue
        dips.append((pos, depth))
    return sorted(out + dips)


def pace_like_actor(audio, sr: int, segments, limit: float):
    """Ngắt câu đọc theo nhịp của diễn viên. Trả về `(audio, số giây lặng đã chèn)`.

    `segments`: các quãng diễn viên có tiếng, giây kể từ lúc câu đọc bắt đầu. `limit`: câu đọc
    sau khi chèn không được dài quá ngần này giây. Diễn viên mở lời trễ so với mốc (`PACE_LEAD_MIN`)
    thì câu đọc lùi vào theo. Mỗi chỗ diễn viên ngừng ứng với một chỗ trong
    câu đọc đã đọc được cùng tỉ lệ lời; tìm chỗ ngắt được (`boundaries`) gần đó nhất rồi chèn lặng
    cho vế sau bắt đầu đúng lúc vế sau của diễn viên bắt đầu. Không có chỗ ngắt nào hợp thì bỏ
    qua chỗ ngừng ấy — thà dứt sớm còn hơn xé đôi một tiếng.
    """
    x = np.asarray(audio, dtype=np.float32).reshape(-1)
    segments = [(float(a), float(b)) for a, b in segments or [] if b > a]
    voiced = sum(b - a for a, b in segments)
    if not segments or voiced <= 0 or not x.size:
        return x, 0.0
    room = max(0.0, limit - x.size / sr)
    lead = min(segments[0][0] - PACE_LEAD_KEEP, room) if segments[0][0] >= PACE_LEAD_MIN else 0.0
    # câu quá ngắn ("Vâng.") thì không có chỗ nào để ngắt, nhưng vẫn lùi vào theo diễn viên được
    spots = boundaries(x, sr) if len(segments) > 1 and x.size >= sr * 2 * PACE_EDGE else []
    edge = int(PACE_EDGE * sr)
    cuts: list[tuple[int, float]] = []
    last, spoken = 0, 0.0
    for k in range(len(segments) - 1):
        spoken += segments[k][1] - segments[k][0]
        ideal = spoken / voiced * x.size
        best = None
        for pos, clear in spots:
            reach = PACE_SNAP_PAUSE if clear >= 1.0 else PACE_SNAP
            if pos < last + edge or pos > x.size - edge or abs(pos - ideal) > reach * x.size:
                continue
            cost = abs(pos - ideal) / x.size - 0.12 * clear
            if best is None or cost < best[0]:
                best = (cost, pos)
        if best is not None:
            cuts.append((best[1], segments[k + 1][0]))
            last = best[1]
    gaps: list[float] = []
    at, clock = 0, lead
    for pos, begin in cuts:
        clock += (pos - at) / sr
        gap = min(PACE_GAP_MAX, max(0.0, begin - clock))
        gaps.append(gap)
        clock += gap
        at = pos
    total = sum(gaps)
    if total > room - lead:  # giữ phần vào trễ (khớp lúc mở lời), bớt các quãng ngắt
        gaps = [g * max(0.0, room - lead) / total for g in gaps]
    if lead + sum(gaps) < 0.05:
        return x, 0.0
    fade = max(1, int(PACE_FADE * sr))
    ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
    parts, at, mend = [np.zeros(int(lead * sr), dtype=np.float32)], 0, False
    for (pos, _begin), gap in zip(cuts, gaps):
        n = int(gap * sr)
        if n < 2 * fade:
            continue  # câu đọc đã tới chỗ này muộn hơn diễn viên: đọc tiếp, không ngắt
        piece = np.array(x[at:pos], dtype=np.float32)
        if mend and piece.size >= fade:
            piece[:fade] *= ramp
        if piece.size >= fade:
            piece[-fade:] *= ramp[::-1]
        parts += [piece, np.zeros(n, dtype=np.float32)]
        at, mend = pos, True
    tail = np.array(x[at:], dtype=np.float32)
    if mend and tail.size >= fade:
        tail[:fade] *= ramp
    parts.append(tail)
    out = np.concatenate(parts)
    return out, (out.size - x.size) / sr


# ------------------------------------------------------------- chọn lượt đọc

# Câu đọc dài hơn khung quá ngần này thì đọc thêm lượt khác rồi chọn lượt vừa nhất: cùng một
# câu, mỗi lượt đọc dài ngắn lệch nhau tới ±15 % (đo trên VieNeu-TTS), chọn lượt gọn nhất là
# cách rút thời lượng tự nhiên nhất — không phải tua.
RETAKE_OVER = 1.1
RETAKES = 2
RETAKE_MIN_SYLLABLES = 3
# Câu càng dài thì các lượt đọc càng ít lệch nhau (sai khác từng chữ tự bù trừ) mà mỗi lượt
# càng tốn thời gian: câu dài hơn ngần này âm tiết chỉ đọc lại một lượt, dài gấp đôi thì thôi.
RETAKE_FULL_SYLLABLES = 14
# Lượt ngắn hơn trung vị các lượt quá ngần này là nuốt chữ, không phải đọc gọn
TAKE_TOO_SHORT = 0.8


def retakes_for(syllables: int) -> int:
    """Được đọc lại mấy lượt cho một câu dài ngần này âm tiết."""
    if syllables < RETAKE_MIN_SYLLABLES or syllables > 2 * RETAKE_FULL_SYLLABLES:
        return 0
    return RETAKES if syllables <= RETAKE_FULL_SYLLABLES else 1


def pick_take(lengths: list[float], target: float) -> int:
    """Chỉ số lượt đọc nên dùng: lượt gần khung nhất, bỏ qua lượt ngắn bất thường."""
    if not lengths:
        raise ValueError("Không có lượt đọc nào.")
    middle = float(np.median(lengths))
    usable = [i for i, n in enumerate(lengths) if n >= middle * TAKE_TOO_SHORT] or list(range(len(lengths)))
    fitting = [i for i in usable if lengths[i] <= target]
    if fitting:
        return max(fitting, key=lambda i: lengths[i])  # vừa khung mà đầy đặn nhất
    return min(usable, key=lambda i: lengths[i])


# ------------------------------------------------------------- xếp vào track


def delay_after(prev_end: float | None, start: float, same_speaker: bool) -> float:
    """Câu trước còn đang đọc khi câu này tới mốc: lùi câu này bao nhiêu giây.

    Cùng người nói thì không được chồng (một người không nói hai câu một lúc). Khác người
    nói thì cho chồng nhẹ như đối đáp thật. Lùi tối đa `PUSH_MAX`; câu bị lùi sẽ đọc nhanh
    hơn để vẫn dứt đúng lúc diễn viên của nó dứt lời.
    """
    if prev_end is None or prev_end <= start:
        return 0.0
    overlap = prev_end - start
    if same_speaker:
        return min(PUSH_MAX, overlap + BREATH)
    return min(PUSH_MAX, max(0.0, overlap - CROSSTALK))
