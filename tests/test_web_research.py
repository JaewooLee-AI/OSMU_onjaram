"""웹 검색 자료 보강(ai_workers/web_research.py) — 실제 구글 검색·LLM은 부르지 않는다."""
from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from ai_workers import content_writer, web_research
from core import repo
from core.crypto_utils import encrypt_api_key


def _fake_response(text="- 2025년 조사에서 성인 우울 경험률은 ○○%였다 (보건복지부, 2025)\n- 정신건강 위기상담 109 (보건복지부, 2025)",
                   queries=("겨울철 우울감 통계",), chunks=(("mohw.go.kr", "https://vertexaisearch.cloud.google.com/grounding-api-redirect/abc"),)):
    meta = NS(web_search_queries=list(queries),
              grounding_chunks=[NS(web=NS(title=t, uri=u)) for t, u in chunks])
    return NS(text=text, candidates=[NS(grounding_metadata=meta)],
              usage_metadata=NS(prompt_token_count=120, candidates_token_count=80, thoughts_token_count=0))


def _with_google_key():
    repo.upsert_llm_setting("google", "gemini-test", encrypt_api_key("test-key"))


def test_default_is_off_and_campaign_choice_wins():
    assert web_research.default_on() is False
    assert web_research.enabled_for({"web_research": None}) is False
    web_research.save_default(True)
    assert web_research.enabled_for({"web_research": None}) is True
    assert web_research.enabled_for({"web_research": 0}) is False      # 글에서 끈 값이 기본값을 이긴다
    assert web_research.enabled_for({"web_research": 1}) is True


def test_unavailable_without_google_key():
    ok, why = web_research.available()
    assert not ok and "Google" in why
    with pytest.raises(web_research.ResearchUnavailable):
        web_research.research("겨울철 마음 건강")


def test_research_collects_brief_queries_sources_and_logs_usage(monkeypatch):
    _with_google_key()
    sent = {}

    def fake_call(model, key, prompt):
        sent.update(model=model, prompt=prompt)
        return _fake_response()

    monkeypatch.setattr(web_research, "_call_gemini", fake_call)
    found = web_research.research("겨울철 마음 건강 칼럼", post_type_label="칼럼",
                                  resolve=lambda u: "https://www.mohw.go.kr/page")
    assert found["brief"].startswith("- 2025년")
    assert found["queries"] == ["겨울철 우울감 통계"]
    assert found["sources"] == [{"title": "mohw.go.kr", "url": "https://www.mohw.go.kr/page"}]
    assert "겨울철 마음 건강 칼럼" in sent["prompt"]
    from core.db import get_conn
    with get_conn() as conn:
        row = conn.execute("select note, vendor from usage_log order by id desc limit 1").fetchone()
    assert row["vendor"] == "google" and "구글 검색 1회" in row["note"]


def test_research_without_sources_is_an_error(monkeypatch):
    _with_google_key()
    monkeypatch.setattr(web_research, "_call_gemini", lambda *a: _fake_response(chunks=()))
    with pytest.raises(RuntimeError):
        web_research.research("주제")


def test_prompt_block_keeps_brand_and_ethics_rules():
    block = web_research.prompt_block({"brief": "- 자료", "at": "2026-12-11T10:00"})
    assert "2026-12-11" in block and "- 자료" in block
    assert "브랜드 킷이 우선" in block
    assert "다른 상담 기관" in block
    assert "출처 기관 이름" in block


def test_source_links_drop_session_ids():
    assert web_research._resolve_url("https://www.ncmh.go.kr/board/boardView.do;jsessionid=ABC123?x=1") == \
        "https://www.ncmh.go.kr/board/boardView.do?x=1"


def test_check_lines():
    assert web_research.check_lines({}) == []
    ok = web_research.check_lines({"web_research": web_research.ok_report({"sources": [{"title": "a", "url": "u"}]})})
    assert "출처 1곳" in ok[0][1]
    bad = web_research.check_lines({"web_research": web_research.failed_report("시간 초과")})
    assert "시간 초과" in bad[0][1]


class _StopAfterDraft(Exception):
    pass


def _run_until_draft(monkeypatch, campaign_web, research):
    """run_pipeline을 초안 호출까지만 돌리고 그 프롬프트를 돌려준다."""
    c = repo.insert_campaign("manual", memo="12월 연말 마음 돌봄 칼럼", status="draft")
    repo.update_campaign(c["id"], web_research=campaign_web)
    monkeypatch.setattr(content_writer, "get_configured_vendor", lambda slot=None: "google")
    monkeypatch.setattr(content_writer, "caption_attachments", lambda paths: [])
    monkeypatch.setattr(web_research, "research", research)
    seen = {}

    def fake_generate(vendor, prompt, system=None, max_tokens=0, note=None):
        seen["prompt"] = prompt
        raise _StopAfterDraft()

    monkeypatch.setattr(content_writer, "generate_text", fake_generate)
    with pytest.raises(_StopAfterDraft):
        content_writer.run_pipeline(c["id"])
    return seen["prompt"]


def test_pipeline_adds_research_block_when_switched_on(monkeypatch):
    found = {"brief": "- 연말 우울감 조사 (기관, 2025)", "queries": ["q"], "sources": [{"title": "t", "url": "u"}],
             "model": "m", "at": "2026-12-11T09:00"}
    prompt = _run_until_draft(monkeypatch, True, lambda *a, **k: found)
    assert "[웹 검색 참고 자료" in prompt and "연말 우울감 조사" in prompt


def test_pipeline_skips_research_when_switched_off(monkeypatch):
    prompt = _run_until_draft(monkeypatch, False, lambda *a, **k: pytest.fail("검색하면 안 됩니다"))
    assert "[웹 검색 참고 자료" not in prompt


def test_pipeline_keeps_writing_when_research_fails(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("검색 실패")

    prompt = _run_until_draft(monkeypatch, True, boom)
    assert "[웹 검색 참고 자료" not in prompt and "12월 연말 마음 돌봄" in prompt
