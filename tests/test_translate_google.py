"""Engine Google: đường gtx gộp nhiều dòng, giãn nhịp, và báo lỗi rõ khi bị chặn."""

from __future__ import annotations

import pytest

from backend.core import translate
from backend.core.subtitles import Cue


@pytest.fixture(autouse=True)
def _khong_ngu(monkeypatch):
    monkeypatch.setattr(translate.time, "sleep", lambda s: None)


def _echo_call(payload: str, src: str, tgt: str) -> str:
    """Google giả: dịch mỗi dòng thành 'vi:<dòng>' và giữ nguyên xuống dòng."""
    return "\n".join(f"vi:{line}" for line in payload.split("\n"))


def test_gtx_gop_nhieu_dong_mot_lo():
    calls: list[str] = []

    def call(payload, src, tgt):
        calls.append(payload)
        return _echo_call(payload, src, tgt)

    out = translate._translate_gtx(["你好", "再见", "谢谢"], "zh-CN", "vi", call=call)

    assert out == ["vi:你好", "vi:再见", "vi:谢谢"]
    assert calls == ["你好\n再见\n谢谢"]  # một lượt gọi cho cả lô


def test_gtx_dong_trong_giu_trong_va_xuong_dong_trong_cau_bi_go():
    out = translate._translate_gtx(["a\nb", "", "c"], "zh-CN", "vi", call=_echo_call)
    assert out == ["vi:a b", "", "vi:c"]


def test_gtx_lo_tach_sai_thi_dich_tung_dong():
    calls: list[str] = []

    def call(payload, src, tgt):
        calls.append(payload)
        if "\n" in payload:
            return "gộp hết vào một dòng"  # Google gộp dòng -> số phần không khớp
        return f"vi:{payload}"

    out = translate._translate_gtx(["một", "hai"], "zh-CN", "vi", call=call)

    assert out == ["vi:một", "vi:hai"]
    assert calls == ["một\nhai", "một", "hai"]


def test_gtx_bi_chan_thi_lui_roi_thu_lai(monkeypatch):
    monkeypatch.setattr(translate, "_BLOCK_BACKOFF", (1.0, 2.0))
    n = {"k": 0}
    logs: list[str] = []

    def call(payload, src, tgt):
        n["k"] += 1
        if n["k"] < 3:
            raise RuntimeError("Server Error: You made too many requests to the server")
        return _echo_call(payload, src, tgt)

    out = translate._translate_gtx(["x"], "zh-CN", "vi", on_log=logs.append, call=call)

    assert out == ["vi:x"]
    assert n["k"] == 3
    assert any("tạm chặn" in m for m in logs)


def test_gtx_chan_mai_thi_bao_loi_ro_thay_vi_tra_rong(monkeypatch):
    monkeypatch.setattr(translate, "_BLOCK_BACKOFF", (1.0,))

    def call(payload, src, tgt):
        raise RuntimeError("HTTP Error 429: Too Many Requests")

    with pytest.raises(translate.TranslateError, match="chặn máy này"):
        translate._translate_gtx(["x"], "zh-CN", "vi", call=call)


def test_gtx_loi_khac_thi_nem_len_de_roi_ve_duong_cu():
    def call(payload, src, tgt):
        raise OSError("mất mạng")

    with pytest.raises(OSError):
        translate._translate_gtx(["x"], "zh-CN", "vi", call=call)


def test_gtx_chia_lo_theo_so_dong_va_do_dai(monkeypatch):
    monkeypatch.setattr(translate, "_GTX_MAX_LINES", 2)
    monkeypatch.setattr(translate, "_GTX_MAX_CHARS", 8)
    assert translate._gtx_batches(["a", "b", "c"]) == [[0, 1], [2]]
    assert translate._gtx_batches(["aaaaaaa", "bbb"]) == [[0], [1]]
    assert translate._gtx_batches([]) == []


def test_engine_google_di_duong_gtx_truoc(monkeypatch):
    monkeypatch.setattr(translate, "_gtx_call", _echo_call)
    cues = [Cue(0, 1, "你好。"), Cue(1, 2, "再见。")]

    translate.translate_cues(cues, source="zh", target="vi", engine="google")

    assert [c.text2 for c in cues] == ["vi:你好。", "vi:再见。"]


def test_engine_google_roi_ve_deep_translator_khi_gtx_hong(monkeypatch):
    def hong(payload, src, tgt):
        raise OSError("endpoint đổi")

    monkeypatch.setattr(translate, "_gtx_call", hong)

    class _FakeGoogle:
        def __init__(self, source, target):
            pass

        def translate(self, text):
            return text.replace("你好", "xin chào")

    import deep_translator

    monkeypatch.setattr(deep_translator, "GoogleTranslator", _FakeGoogle)
    logs: list[str] = []
    out = translate._translate_deep(["你好"], "zh", "vi", "google", on_log=logs.append)

    assert out == ["xin chào"]
    assert any("gtx" in m for m in logs)


def test_dich_tung_dong_bi_chan_lien_tuc_thi_bao_loi(monkeypatch):
    monkeypatch.setattr(translate, "_BLOCK_BACKOFF", (1.0,))

    class _Blocked:
        def translate(self, text):
            raise RuntimeError("too many requests")

    with pytest.raises(translate.TranslateError, match="chặn máy này"):
        translate._translate_one(_Blocked(), "你好")


def test_dich_tung_dong_loi_khac_thi_bo_qua_dong_do():
    class _Broken:
        def translate(self, text):
            raise RuntimeError("lỗi lạ")

    logs: list[str] = []
    assert translate._translate_one(_Broken(), "你好", on_log=logs.append) == ""
    assert any("Bỏ qua" in m for m in logs)


# ---------------------------- dòng khác thứ tiếng với nguồn chính (đo thật: clip anime bilibili)


@pytest.mark.parametrize("text, source, expected", [
    ("雨が降ったら君はここに留まってくれるだろうか", "zh", "ja"),   # kana trong phim "tiếng Trung"
    ("사랑해요", "zh", "ko"),
    ("Are you searching for a place where you belong?", "zh", None),  # câu Anh chèn trong recap Trung
    ("我用iPhone拍的", "zh", "zh"),                                    # chữ Hán lẫn tên Latin: giữ nguồn
    ("言葉之庭經典台詞片段", "ja", "ja"),                                # toàn chữ Hán trong phim Nhật: giữ
    ("你好", "en", None),
    ("Hello there", "en", "en"),
    ("OK", "zh", "zh"),
    ("anything", None, None),
])
def test_nguon_cua_tung_dong(text, source, expected):
    assert translate.line_source(text, source) == expected


def test_dong_khac_thu_tieng_duoc_dich_rieng_theo_dung_tieng(monkeypatch):
    seen: list[tuple[str | None, list[str]]] = []

    def deep(texts, source, target, engine, on_progress=None, on_log=None):
        seen.append((source, list(texts)))
        return [f"{source}:{t}" for t in texts]

    monkeypatch.setattr(translate, "_translate_deep", deep)
    cues = [Cue(0, 1, "你好"), Cue(1, 2, "われはとまらん。"), Cue(2, 3, "That's a yes.")]
    logs: list[str] = []
    translate.translate_cues(cues, "zh", "vi", use_memory=False, on_log=logs.append)
    assert [c.text2 for c in cues] == ["zh:你好", "ja:われはとまらん。", "None:That's a yes."]
    assert ("ja", ["われはとまらん。"]) in seen and (None, ["That's a yes."]) in seen
    assert any("khác thứ tiếng" in m for m in logs)


def test_dong_bi_tra_y_nguyen_chu_han_thi_dich_lai_tu_nhan_tieng(monkeypatch):
    """Đo thật: "请" trong clip anime (nguồn tiếng Nhật) -> Google trả y nguyên "请"."""
    calls: list[str | None] = []

    def deep(texts, source, target, engine, on_progress=None, on_log=None):
        calls.append(source)
        return ["làm ơn" if source is None and t == "请" else t for t in texts]

    monkeypatch.setattr(translate, "_translate_deep", deep)
    cues = [Cue(0, 1, "请"), Cue(1, 2, "Carol")]
    translate.translate_cues(cues, "ja", "vi", use_memory=False)
    assert [c.text2 for c in cues] == ["làm ơn", "Carol"]  # tên riêng Latin giữ nguyên là đúng
    # lượt chính (ja), dòng Latin tự nhận, rồi lưới cuối cho "请"
    assert calls == ["ja", None, None]


def test_luot_dich_rieng_loi_hay_tra_rong_thi_giu_ban_luot_chinh(monkeypatch):
    def deep(texts, source, target, engine, on_progress=None, on_log=None):
        if source == "ja":
            raise translate.TranslateError("Google tạm chặn")
        return [f"{source}:{t}" for t in texts]

    monkeypatch.setattr(translate, "_translate_deep", deep)
    cues = [Cue(0, 1, "你好"), Cue(1, 2, "われはとまらん。")]
    logs: list[str] = []
    translate.translate_cues(cues, "zh", "vi", use_memory=False, on_log=logs.append)
    assert [c.text2 for c in cues] == ["zh:你好", "zh:われはとまらん。"]
    assert any("giữ bản dịch của lượt chính" in m for m in logs)

    monkeypatch.setattr(translate, "_translate_deep",
                        lambda texts, source, *a, **k: ["" if source == "ja" else f"{source}:{t}" for t in texts])
    translate.translate_cues(cues, "zh", "vi", use_memory=False)
    assert cues[1].text2 == "zh:われはとまらん。"


def test_cham_giua_kieu_nhat_trong_cau_trung_van_dich_nhu_tieng_trung():
    assert translate.line_source("哈利・波特", "zh") == "zh"
    assert translate.line_source("卡ー", "zh") == "zh"


def test_mymemory_khong_dung_che_do_tu_nhan(monkeypatch):
    calls: list = []

    def deep(texts, source, target, engine, on_progress=None, on_log=None):
        calls.append(source)
        return list(texts)

    monkeypatch.setattr(translate, "_translate_deep", deep)
    translate.translate_cues([Cue(0, 1, "请"), Cue(1, 2, "Hello there")], "ja", "vi",
                             engine="mymemory", use_memory=False)
    assert None not in calls  # MyMemory không tự nhận được, sẽ bị ép thành tiếng Anh
