"""Kiểm tra khoá engine AI trước khi tạo job (translate.key_problem + /api/analyze, /retranslate)."""

from __future__ import annotations

import sys
import types

import pytest

from backend.core import translate


@pytest.fixture
def env(monkeypatch):
    for k in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


@pytest.mark.parametrize("engine, key, base, set_env, ok", [
    ("google", "", "", {}, True),
    ("mymemory", "", "", {}, True),
    ("openai", "", "", {}, False),                                            # không khoá nào
    ("openai", "", "", {"OPENAI_API_KEY": "k"}, True),                       # khoá máy chủ, endpoint mặc định
    ("openai", "sk-u", "https://api.vi-du.com/v1", {}, True),                # khoá riêng cho endpoint riêng
    ("openai", "", "https://api.vi-du.com/v1", {"OPENAI_API_KEY": "k"}, False),  # không gửi khoá máy chủ đi
    ("openai", "", "https://api.vi-du.com/v1/", {"OPENAI_API_KEY": "k",
                                                 "OPENAI_BASE_URL": "https://api.vi-du.com/v1"}, True),
    ("claude", "", "", {}, False),
    ("claude", "", "", {"ANTHROPIC_API_KEY": "k"}, True),
])
def test_key_problem(env, engine, key, base, set_env, ok):
    for k, v in set_env.items():
        env.setenv(k, v)
    assert (translate.key_problem(engine, key, base) == "") is ok


def test_bao_ro_endpoint_nao_can_khoa(env):
    env.setenv("OPENAI_API_KEY", "k")
    why = translate.key_problem("openai", "", "https://api.vi-du.com/v1")
    assert "api.vi-du.com" in why and "bước 2" in why


def test_client_dung_chung_mot_luat(env):
    # Thư viện openai thuộc nhóm tuỳ chọn `ai` (máy CI không cài) -> thế bằng bản giả để luật khoá vẫn
    # được kiểm ở mọi nơi; nếu luật bị bỏ sót thì bản giả báo hỏng thay vì tạo client với khoá máy chủ.
    env.setitem(sys.modules, "openai", types.SimpleNamespace(
        OpenAI=lambda **kw: pytest.fail("không được tạo client khi khoá không hợp lệ")))
    env.setenv("OPENAI_API_KEY", "k")
    with pytest.raises(translate.TranslateError, match="api.vi-du.com"):
        translate._openai_client("", "https://api.vi-du.com/v1")


def test_analyze_bao_thieu_khoa_ngay_khong_tao_job(env, studio_client):
    """Đo thật: trước đây phải tải video 6 phút + nghe xong mới hỏng ở bước dịch."""
    env.setattr(translate, "engine_available", lambda e: (True, ""))
    env.setenv("OPENAI_API_KEY", "k")
    from backend.core import pipeline

    env.setattr(pipeline, "run_analyze", lambda *a, **k: pytest.fail("không được tạo job"))
    r = studio_client.post("/api/analyze", json={
        "source_type": "url", "url": "https://example.com/v", "translate": True, "target_lang": "vi",
        "engine": "openai", "api_key": "", "ai_base_url": "https://api.vi-du.com/v1"})
    assert r.status_code == 400 and "api.vi-du.com" in r.json()["error"]


def test_dich_lai_bao_thieu_khoa_ngay(env, studio_client, workdir):
    import json

    from backend.api import jobs as jobs_api
    from backend.core.subtitles import Cue

    env.setattr(translate, "engine_available", lambda e: (True, ""))
    env.setattr(jobs_api, "JOB_DIR", workdir)
    (workdir / "duan").mkdir()
    (workdir / "duan" / "state.json").write_text(json.dumps(
        {"cues": [Cue(0, 1, "你好").to_dict()], "target_lang": "", "source_lang": "zh"}), encoding="utf-8")
    r = studio_client.post("/api/jobs/duan/retranslate", json={
        "target_lang": "vi", "engine": "claude", "api_key": ""})
    assert r.status_code == 400 and "ANTHROPIC_API_KEY" in r.json()["error"]
