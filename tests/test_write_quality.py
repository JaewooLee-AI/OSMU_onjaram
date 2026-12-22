"""글 품질(블로그 초안의 모델·생각) — 슬롯·기본값·라우터의 생각 설정·초안/다시 쓰기에만 적용 (LLM 호출 없음)."""
import pytest

from ai_workers import content_writer, web_research, write_quality
from ai_workers import multi_llm_router as router
from core import crypto_utils as c
from core import google_catalog, repo


def _key(vendor):
    repo.upsert_llm_setting(vendor, "legacy-model", c.encrypt_api_key("k-" + vendor))


def _models():
    _key("google")
    _key("anthropic")
    flash = repo.upsert_model("google", "g-flash", "Flash", ["text", "vision"])
    premium = repo.upsert_model("anthropic", "claude-big", "Big", ["text"])
    repo.set_slot("text", flash)
    return flash, premium


def test_premium_slot_follows_blog_slot_when_empty():
    flash, premium = _models()
    assert repo.resolve_slot_model("text_premium")["model_id"] == "g-flash"
    assert write_quality.premium_model() is None
    repo.set_slot("text_premium", premium)
    assert repo.resolve_slot_model("text_premium")["model_id"] == "claude-big"
    assert write_quality.premium_model()["model_id"] == "claude-big"


def test_level_default_and_per_post_choice():
    assert write_quality.default_level() == "careful"
    assert write_quality.level_for({}) == "careful"
    write_quality.save_default("fast")
    assert write_quality.level_for({"write_quality": None}) == "fast"
    assert write_quality.level_for({"write_quality": "premium"}) == "premium"
    assert write_quality.level_for({"write_quality": "엉뚱한 값"}) == "fast"
    with pytest.raises(ValueError):
        write_quality.save_default("nope")


def test_describe_warns_when_premium_slot_is_empty_and_shows_cost():
    flash, premium = _models()
    assert "비어 있어" in write_quality.describe("premium")
    repo.set_slot("text_premium", premium)
    repo.save_model_price("anthropic", "claude-big", 4.0, 20.0, None)
    line = write_quality.describe("premium")
    assert "Big" in line and "초안 약 $" in line and "비어 있어" not in line
    assert "단가 미등록" in write_quality.describe("careful")   # Flash는 단가를 넣지 않음


class _FakeModels:
    def __init__(self):
        self.configs = []

    def generate_content(self, model, contents, config):
        self.configs.append(config)

        class R:
            text = "본문"
            usage_metadata = None
            candidates = []
        return R()


def test_router_thinking_switch_for_gemini(monkeypatch):
    fake = _FakeModels()
    monkeypatch.setattr(router, "google_client", lambda key: type("C", (), {"models": fake})())
    router._call_google("g-x", "k", "p", None, 1000)
    assert fake.configs[-1].thinking_config.thinking_budget == 0      # 기본: 생각 끔
    assert fake.configs[-1].max_output_tokens == 1000
    with router.text_thinking(True):
        router._call_google("g-x", "k", "p", None, 1000)
    cfg = fake.configs[-1]
    assert cfg.thinking_config is None                                 # 끄는 시도 없이 모델 기본 생각
    assert cfg.max_output_tokens == 1000 + router._DEEP_THINKING_HEADROOM
    assert router.thinking_on() is False                               # 블록을 벗어나면 원래대로


def test_anthropic_options_follow_thinking_switch():
    assert router.anthropic_request_options("claude-opus-5-5", 1000)["output_config"]["effort"] == "medium"
    with router.text_thinking(True):
        opts = router.anthropic_request_options("claude-opus-5-5", 1000)
    assert opts["output_config"]["effort"] == "high"
    assert opts["max_tokens"] == 1000 + router._DEEP_THINKING_HEADROOM


class _Stop(Exception):
    pass


def _capture(monkeypatch):
    seen = []

    def fake_generate(vendor, prompt, system=None, max_tokens=0, note=None):
        seen.append({"vendor": vendor, "model": router.load_vendor_config(vendor)[0],
                     "thinking": router.thinking_on(), "note": note})
        raise _Stop()

    monkeypatch.setattr(content_writer, "generate_text", fake_generate)
    monkeypatch.setattr(content_writer, "caption_attachments", lambda paths: [])
    monkeypatch.setattr(web_research, "research", lambda *a, **k: pytest.fail("검색하면 안 됩니다"))
    return seen


@pytest.mark.parametrize("level, model, thinking", [
    ("fast", "g-flash", False),
    ("careful", "g-flash", True),
    ("premium", "claude-big", True),
])
def test_draft_uses_the_chosen_quality(monkeypatch, level, model, thinking):
    flash, premium = _models()
    repo.set_slot("text_premium", premium)
    camp = repo.insert_campaign("manual", memo="연말 마음 돌봄 칼럼", status="draft")
    repo.update_campaign(camp["id"], web_research=False, write_quality=level)
    seen = _capture(monkeypatch)
    with pytest.raises(_Stop):
        content_writer.run_pipeline(camp["id"])
    draft = seen[-1]
    assert draft["note"].startswith("blog-draft:")
    assert (draft["model"], draft["thinking"]) == (model, thinking)
    # 초안 밖(블록을 벗어난 뒤)은 블로그 슬롯·생각 끔으로 돌아간다
    with router.text_slot("text_blog"):
        assert router.get_configured_vendor() == "google" and router.thinking_on() is False


def test_revision_uses_premium_model(monkeypatch):
    flash, premium = _models()
    repo.set_slot("text_premium", premium)
    camp = repo.insert_campaign("manual", memo="m", status="draft")
    repo.update_campaign(camp["id"], content="지금 본문입니다.", write_quality="premium")
    seen = _capture(monkeypatch)
    with pytest.raises(_Stop):
        content_writer.revise_content(camp["id"], instruction="조금 더 따뜻하게")
    assert seen[-1]["note"].startswith("revision:")
    assert (seen[-1]["model"], seen[-1]["thinking"]) == ("claude-big", True)


def test_catalog_recommends_premium_only_by_rule():
    priced = {
        "gemini-3.8-flash": {"name": "Flash", "input": 0.75, "output": 3.75},
        "gemini-4-carbon": {"name": "Carbon", "input": 4.0, "output": 20.0},
        "gemini-3.1-pro": {"name": "Pro", "input": 2.0, "output": 12.0},
    }
    assert google_catalog.recommend(priced, None)["text_premium"] == "gemini-4-carbon"
    del priced["gemini-4-carbon"]
    assert google_catalog.recommend(priced, None)["text_premium"] == "gemini-3.1-pro"
    del priced["gemini-3.1-pro"]
    assert google_catalog.recommend(priced, None)["text_premium"] is None   # 맞는 모델이 없으면 비워 둠
    assert google_catalog.recommend(priced, None)["text"] == "gemini-3.8-flash"
    assert not google_catalog.format_problems(priced, previous=None)       # 고급 슬롯이 비어도 형식 문제 아님


# --- 단계별 모델·생각 설정(⚙️ 설정 → 📣 생성 채널) ---------------------------------

def test_level_config_save_and_reset():
    assert write_quality.level_config("careful") == {"model": "text_blog", "thinking": True}
    write_quality.save_level("careful", thinking=False)
    write_quality.save_level("fast", model="fixed:anthropic:claude-big")
    assert write_quality.level_config("careful") == {"model": "text_blog", "thinking": False}
    assert write_quality.level_config("fast")["model"] == "fixed:anthropic:claude-big"
    with pytest.raises(ValueError):
        write_quality.save_level("careful", model="gemini-x")       # 슬롯도 고정도 아님
    with pytest.raises(ValueError):
        write_quality.save_level("nope", thinking=True)
    write_quality.reset_levels()
    assert write_quality.level_config("fast") == {"model": "text_blog", "thinking": False}


@pytest.mark.parametrize("level, cfg, model, thinking", [
    ("careful", {"thinking": False}, "g-flash", False),                     # 생각을 끈 꼼꼼하게
    ("fast", {"model": "fixed:anthropic:claude-big"}, "claude-big", False),  # 고정 모델(다른 벤더)
    ("premium", {"model": "text_blog"}, "g-flash", True),                    # 고급을 블로그 모델로
])
def test_draft_follows_level_settings(monkeypatch, level, cfg, model, thinking):
    _models()
    write_quality.save_level(level, **cfg)
    camp = repo.insert_campaign("manual", memo="m", status="draft")
    repo.update_campaign(camp["id"], web_research=False, write_quality=level)
    seen = _capture(monkeypatch)
    with pytest.raises(_Stop):
        content_writer.run_pipeline(camp["id"])
    assert (seen[-1]["model"], seen[-1]["thinking"]) == (model, thinking)
    assert router.load_vendor_config("google")[0] == "g-flash"   # 블록 밖에서는 고정이 풀림


def test_missing_fixed_model_falls_back_to_blog_model_with_warning():
    flash, premium = _models()
    write_quality.save_level("premium", model="fixed:anthropic:claude-big")
    assert write_quality.model_for("premium")["model_id"] == "claude-big"
    assert write_quality.fixed_models()[0]["model_id"] == "claude-big"
    repo.upsert_model("anthropic", "claude-big", "Big", ["text"], enabled=False, model_ref=premium)
    assert write_quality.fixed_missing("premium")
    assert write_quality.model_for("premium")["model_id"] == "g-flash"
    assert "없거나 꺼져" in write_quality.describe("premium")
    with write_quality.use("premium"):
        assert router.get_configured_vendor() == "google"


def test_model_choices_lists_slots_and_enabled_text_models():
    _models()
    keys = [k for k, _ in write_quality.model_choices()]
    assert keys[:2] == ["text_blog", "text_premium"]
    assert "fixed:google:g-flash" in keys and "fixed:anthropic:claude-big" in keys


def test_shutdown_note_and_setup_check(monkeypatch):
    import datetime as dt
    from core import setup_check
    flash, _ = _models()
    today = dt.date(2027, 3, 1)
    model = repo.get_model(flash)
    assert repo.model_shutdown_note(model, today) is None
    model["options"] = {"shutdown": "2027-03-20"}
    assert "19일 남음" in repo.model_shutdown_note(model, today)
    assert repo.model_shutdown_note(model, today, within_days=10) is None
    model["options"] = {"shutdown": "2027-02-01"}
    assert "종료됐습니다" in repo.model_shutdown_note(model, today)
    # 시작 점검: 종료된 모델은 필수 항목으로
    repo.upsert_model("google", "g-flash", "Flash", ["text", "vision"], options={"shutdown": "2020-01-01"}, model_ref=flash)
    item = [i for i in setup_check.items() if i["key"].startswith("shutdown_")]
    assert item and item[0]["required"] and not item[0]["ok"]
    assert "종료됐습니다" in write_quality.describe("careful")


def test_catalog_saves_and_clears_shutdown_date():
    opts = {}
    google_catalog._set_shutdown(opts, {"input": 1, "shutdown": "2027-06-01"})
    assert opts["shutdown"] == "2027-06-01"
    google_catalog._set_shutdown(opts, {})                 # 가격표를 못 읽은 모델: 예전 값 유지
    assert opts["shutdown"] == "2027-06-01"
    google_catalog._set_shutdown(opts, {"input": 1})       # 새 가격표에 종료일이 없어짐
    assert "shutdown" not in opts


def test_transfer_moves_write_quality_settings():
    from core import transfer
    assert transfer.APP_STATE_PARTS[write_quality.STATE_KEY] == "company"
    assert transfer.APP_STATE_PARTS[write_quality.LEVELS_KEY] == "company"


def test_default_mark_follows_the_setting_not_the_name():
    assert write_quality.label("careful") == "꼼꼼하게 (기본)"
    write_quality.save_default("fast")
    assert write_quality.label("careful") == "꼼꼼하게"
    assert dict(write_quality.options())["fast"] == "빠르게 (기본)"


def test_warns_when_fixed_models_vendor_has_no_key():
    _models()
    repo.upsert_model("openai", "gpt-x", "GPT X", ["text"])      # OpenAI 키는 등록하지 않음
    write_quality.save_level("premium", model="fixed:openai:gpt-x")
    assert any("API 키가 없어" in w for w in write_quality.warnings("premium"))
    assert not any("API 키" in w for w in write_quality.warnings("careful"))


@pytest.mark.parametrize("vendor, model_id, kind", [
    ("google", "gemini-3.8-flash", "switch"),
    ("anthropic", "claude-opus-5-5", "always"),
    ("anthropic", "claude-sonnet-4-5", "none"),
    ("openai", "gpt-5.2", "always"),
    ("openai", "gpt-4o", "none"),
])
def test_thinking_control_by_model(vendor, model_id, kind):
    assert router.thinking_control(vendor, model_id) == kind


def test_thinking_text_tells_what_the_switch_really_does():
    _models()
    write_quality.save_level("fast", model="fixed:anthropic:claude-big")   # 세대 숫자 없음 → 생각 설정 없음
    assert "생각 설정이 없어" in write_quality.summary("fast")
    repo.upsert_model("anthropic", "claude-opus-5-5", "Opus", ["text"])
    write_quality.save_level("fast", model="fixed:anthropic:claude-opus-5-5")
    assert "끌 수 없어" in write_quality.summary("fast")
    assert "생각 없이 바로" not in write_quality.summary("fast")
    assert "생각한 뒤" in write_quality.summary("careful")                 # Gemini 생각 켬


def test_model_shutdown_is_structured():
    import datetime as dt
    m = {"display_name": "M", "options": {"shutdown": "2027-01-01"}}
    assert repo.model_shutdown(m, dt.date(2027, 1, 2))["ended"] is True
    info = repo.model_shutdown(m, dt.date(2026, 12, 22))
    assert info["ended"] is False and info["left"] == 10
    assert repo.model_shutdown({"options": {"shutdown": "언젠가"}}) is None
