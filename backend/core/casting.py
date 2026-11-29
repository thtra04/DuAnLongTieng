"""Chọn giọng đọc cho từng nhân vật: đúng giới tính, đúng nhóm tuổi, gần màu giọng gốc nhất.

Ba việc, đều dựa trên véc-tơ giọng 192 chiều của bộ mã hoá đi kèm VieNeu-TTS — cùng một
không gian với véc-tơ của 23 giọng dựng sẵn, nên so thẳng giọng trong phim với giọng đọc:

* `gender_margin` — nhân vật nghiêng về nhóm giọng nam hay nữ. Cao độ (F0) một mình hay
  sai với thoại thật: người dẫn nam nói phấn khích lên 200–300 Hz bị tính là nữ (đo trên
  clip talk show: trung vị F0 của vai nam là 215 Hz). Màu giọng thì không đổi theo cảm xúc.
* `pick_voice` — giọng dựng sẵn cùng giới, cùng nhóm tuổi, gần màu giọng nhân vật nhất.
* giọng theo tuổi (`voice_id` / `split_voice`): bộ giọng dựng sẵn chỉ có người lớn, nên
  vai trẻ em / cao tuổi dùng một giọng người lớn đã nâng / hạ cả cao độ lẫn formant.
  Muốn đúng hẳn giọng của vai thì nhân bản (`dubbing.CLONE_VOICE`) — cách đó tự mang theo
  giới tính, tuổi và màu giọng của diễn viên.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

MALE, FEMALE = "M", "F"
CHILD, ADULT, ELDER = "C", "A", "E"

# Giọng theo tuổi = giọng gốc + hậu tố. Số nửa cung nâng (+) / hạ (−), formant đi theo.
VARIANT_SEP = "@"
AGE_VARIANTS = {
    "tre": {"age": CHILD, "label": "giọng trẻ em", "semitones": 3.0},
    "gia": {"age": ELDER, "label": "giọng cao tuổi", "semitones": -1.5},
}
# Mỗi nhóm tuổi lấy bấy nhiêu giọng gốc mỗi giới làm nền (đủ cho vài vai, không làm dài danh sách)
VARIANTS_PER_GENDER = 3
# Giọng trẻ em (trai lẫn gái) dựng từ giọng NỮ: giọng nam nâng lên nghe ra người lớn bị méo
CHILD_BASE_GENDER = FEMALE

# Nhóm nam / nữ: trung bình độ giống với ngần này giọng dựng sẵn gần nhất của mỗi giới
ANCHOR_TOP = 3
# Lệch từ mức này trở lên thì màu giọng nói chắc một phiếu; nhỏ hơn thì phiếu yếu dần và
# cao độ quyết nhiều hơn (đo trên thoại thật lẫn nhạc: vai nữ −0,05, vai nam +0,03)
MARGIN_SURE = 0.04

_presets: list[dict] | None = None


def voice_id(base: str, variant: str = "") -> str:
    return f"{base}{VARIANT_SEP}{variant}" if variant else base


def split_voice(voice: str) -> tuple[str, str]:
    """`"Trúc Ly@tre"` -> `("Trúc Ly", "tre")`; giọng thường -> `(id, "")`."""
    base, sep, variant = str(voice or "").rpartition(VARIANT_SEP)
    if sep and variant in AGE_VARIANTS and base:
        return base, variant
    return str(voice or ""), ""


def variant_semitones(voice: str) -> float:
    return float(AGE_VARIANTS[split_voice(voice)[1]]["semitones"]) if split_voice(voice)[1] else 0.0


def with_age_variants(voices: list[dict]) -> list[dict]:
    """Thêm giọng trẻ em / cao tuổi dựng từ vài giọng người lớn đầu danh sách.

    Mỗi giọng có thêm khoá `age` ("A" | "C" | "E"). Giọng gốc đứng trước, giọng theo tuổi
    đứng sau, nên chỗ nào chọn "giọng đầu tiên" vẫn ra giọng người lớn như cũ.
    """
    out = [{**v, "age": v.get("age") or ADULT} for v in voices]
    extra: list[dict] = []
    for variant, spec in AGE_VARIANTS.items():
        for g in (MALE, FEMALE):
            base_gender = CHILD_BASE_GENDER if spec["age"] == CHILD else g
            pool = [v for v in voices if v.get("gender") == base_gender][:VARIANTS_PER_GENDER]
            for v in pool:
                name = str(v.get("label") or v["id"]).split("—", 1)[0].strip()
                who = {MALE: "Nam", FEMALE: "Nữ"}[g]
                vid = voice_id(v["id"], variant)
                if spec["age"] == CHILD and g == MALE:
                    continue  # giọng trẻ em dùng chung cho bé trai lẫn bé gái, khỏi lặp
                extra.append({
                    "id": vid, "gender": "" if spec["age"] == CHILD else g, "age": spec["age"],
                    "label": f"{name} — {spec['label']}" + ("" if spec["age"] == CHILD else f" · {who}"),
                })
    return out + extra


# ------------------------------------------------------------ véc-tơ giọng dựng sẵn


def _unit(v) -> np.ndarray | None:
    v = np.asarray(v, dtype=np.float32).reshape(-1)
    n = float(np.linalg.norm(v))
    return v / n if v.size and np.isfinite(n) and n > 0 else None


def _gender_code(value: str) -> str:
    value = str(value or "").strip().lower()
    return MALE if value in ("male", "nam", "m") else FEMALE if value in ("female", "nữ", "nu", "f") else ""


def presets() -> list[dict]:
    """`[{"id", "gender", "emb"}]` của các giọng dựng sẵn có véc-tơ giọng; `[]` nếu không đọc được.

    Engine đã nạp thì lấy từ engine; chưa thì đọc thẳng file giọng đi kèm gói `vieneu` —
    nạp cả engine (gần một phút) chỉ để biết véc-tơ giọng là quá phí.
    """
    global _presets
    if _presets is not None:
        return _presets
    raw: dict = {}
    try:
        from . import dubbing

        raw = dict(getattr(dubbing._engine, "_preset_voices", None) or {})
    except Exception:
        raw = {}
    if not raw:
        try:
            import importlib.util

            spec = importlib.util.find_spec("vieneu")
            path = Path(spec.origin).parent / "assets" / "voices_v3_turbo.json" if spec and spec.origin else None
            if path and path.is_file():
                raw = json.loads(path.read_text(encoding="utf-8")).get("presets") or {}
        except Exception:
            raw = {}
    out = []
    for name, v in raw.items():
        emb = _unit(v.get("speaker_emb")) if isinstance(v, dict) and v.get("speaker_emb") is not None else None
        g = _gender_code(v.get("gender") or str(v.get("description") or "").split("·")[0]) if isinstance(v, dict) else ""
        if emb is not None and g:
            out.append({"id": str(name), "gender": g, "emb": emb})
    if out:
        _presets = out
    return out


def reset() -> None:
    global _presets
    _presets = None


def gender_margin(vec, anchors: list[dict] | None = None) -> float | None:
    """Giọng này giống nhóm giọng NAM hơn nhóm NỮ bao nhiêu (dương = nam). None nếu không so được."""
    anchors = presets() if anchors is None else anchors
    v = _unit(vec) if vec is not None else None
    if v is None:
        return None
    tops = {}
    for g in (MALE, FEMALE):
        sims = sorted((float(a["emb"] @ v) for a in anchors if a["gender"] == g and a["emb"].size == v.size),
                      reverse=True)[:ANCHOR_TOP]
        if not sims:
            return None
        tops[g] = sum(sims) / len(sims)
    return tops[MALE] - tops[FEMALE]


def decide_gender(margin: float | None, f0_low: float, f0_gender: str, split_hz: float = 165.0) -> str:
    """Giới tính của một VAI từ hai căn cứ: màu giọng (`margin`) và cao độ.

    `f0_low`: mức cao độ THẤP của vai (phân vị 25 các câu) — người nói phấn khích thì cao
    độ vọt lên nhưng đáy giọng vẫn ở chỗ cũ, nên đáy giọng phân biệt nam / nữ tốt hơn trung
    vị. `f0_gender`: kết luận cũ theo trung vị, dùng khi không có căn cứ nào khác.
    """
    if margin is None:
        return f0_gender
    vote = max(-1.0, min(1.0, margin / MARGIN_SURE))
    if f0_low > 0:
        vote += max(-1.0, min(1.0, (split_hz - f0_low) / 40.0))
    if abs(vote) < 1e-6:
        return f0_gender
    return MALE if vote > 0 else FEMALE


def pick_voice(vec, gender: str, age: str = ADULT, taken: set[str] | None = None,
               voices: list[dict] | None = None, anchors: list[dict] | None = None) -> str:
    """Id giọng dựng sẵn hợp nhất với vai: đúng giới, đúng nhóm tuổi, gần màu giọng nhất.

    `voices`: danh sách của `dubbing.list_voices()` (có giọng theo tuổi). Ưu tiên giọng chưa
    vai nào dùng (`taken`) để hai vai không trùng giọng. Không có véc-tơ thì lấy giọng đầu
    tiên hợp giới / tuổi. `""` nếu không có giọng nào hợp.
    """
    anchors = presets() if anchors is None else anchors
    taken = taken or set()
    age = age or ADULT
    if voices is None:
        voices = with_age_variants([{"id": a["id"], "gender": a["gender"], "label": a["id"]} for a in anchors])
    pool = [v for v in voices if (v.get("age") or ADULT) == age and (not v.get("gender") or v.get("gender") == gender)]
    if not pool and age != ADULT:  # không có giọng theo tuổi -> giọng người lớn cùng giới
        pool = [v for v in voices if (v.get("age") or ADULT) == ADULT and v.get("gender") == gender]
    if not gender and age == ADULT:
        pool = []
    if not pool:
        return ""
    by_id = {a["id"]: a["emb"] for a in anchors}
    v = _unit(vec) if vec is not None else None

    def near(item) -> float:
        emb = by_id.get(split_voice(item["id"])[0])
        return float(emb @ v) if v is not None and emb is not None and emb.size == v.size else -2.0

    order = sorted(range(len(pool)), key=lambda i: (-near(pool[i]), i))
    for i in order:
        if pool[i]["id"] not in taken:
            return pool[i]["id"]
    return pool[order[0]]["id"]
