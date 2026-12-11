"""웹 검색 자료 보강(선택) — 블로그 초안을 쓰기 전에 Gemini의 구글 검색(grounding)으로 주제의 배경 자료를 모은다.

메모 한 줄만으로 쓰면 글이 일반론에 머물기 쉬워서, 사용자가 글마다 켜면(`campaigns.web_research`, 처음 값은
⚙️ 설정 → 📣 생성 채널의 기본값 — 기본 꺼짐) 초안 직전에 한 번 검색해 요약과 출처를 초안 프롬프트에 붙인다.

지키는 것
- 검색으로 확인한 사실만, 기준 연도와 출처 기관을 붙여서. 회사 정보(가격·연락처·인증)는 브랜드 킷이 우선.
- 개별 사례·후기, 다른 상담 기관 홍보, 치료·효과 보장 표현은 모으지 않는다(상담 윤리 — CLAUDE.md 5번).
- 검색이 실패해도 글 생성은 멈추지 않는다: 자료 없이 쓰고 보고서에 이유를 남긴다.
- 비용: 글자 토큰은 usage_log에 기록. 구글 검색 요청은 Google 가격표 기준(2026-12 확인) Gemini 3 이후 모델에서
  월 5,000회 무료, 그 뒤 1,000회당 $14 — 단가표에 없으므로 금액으로 더하지 않고 검색 횟수만 남긴다.
- 출처 링크는 Gemini API가 구글 리디렉트 주소로 주므로, 실제 주소로 바꿔 둔다(실패하면 리디렉트 주소 그대로).
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Callable, Dict, List, Optional

from core import repo

STATE_KEY = "web_research_default"
MAX_SOURCES = 8
MAX_BRIEF_CHARS = 2500
PRICE_NOTE = "구글 검색 요청은 월 5,000회까지 무료, 그 뒤 1,000회당 약 $14(Google 가격표, Gemini 3 이후 모델)"


class ResearchUnavailable(RuntimeError):
    """Google 키가 없는 등, 검색을 할 수 없는 상태 — 화면에 그대로 보여 줄 문장."""


# --- 켜고 끄기 ----------------------------------------------------------------

def default_on() -> bool:
    return bool((repo.get_app_state(STATE_KEY) or {}).get("value"))


def save_default(on: bool) -> None:
    repo.set_app_state(STATE_KEY, {"value": bool(on)})


def enabled_for(campaign: dict) -> bool:
    """글에 고른 값(켬/끔)이 있으면 그것, 없으면 설정의 기본값."""
    value = (campaign or {}).get("web_research")
    return default_on() if value is None else bool(value)


def available() -> tuple[bool, str]:
    """검색을 쓸 수 있는지 — Google(Gemini) 키가 등록돼 있어야 한다(다른 벤더로 글을 써도 검색은 Gemini가 한다)."""
    if not repo.get_llm_setting("google"):
        return False, "웹 검색은 Google(Gemini) 키가 있어야 합니다 — ⚙️ 설정 → 🤖 AI 연결·모델에서 등록하세요."
    return True, ""


# --- 검색 ---------------------------------------------------------------------

SYSTEM = """당신은 심리상담·정신건강 사회적기업 블로그의 자료 조사 담당입니다.
구글 검색으로 주어진 주제의 배경 자료를 찾아 한국어로 요약합니다.

규칙
- 검색으로 확인한 내용만 씁니다. 확인하지 못한 것은 쓰지 않습니다.
- 정부·공공기관·학회·대학·주요 언론 같은 공신력 있는 출처와 최근 자료를 우선합니다.
- 숫자·통계·제도·날짜는 출처에 적힌 그대로, 기준 연도와 출처 기관 이름을 함께 적습니다.
- 개인의 상담 사례·후기, 특정 상담소·병원·업체의 홍보, 치료·완치·효과 보장, 낙인·공포를 주는 표현은 모으지 않습니다.
- 진단 기준이나 자가진단 점수처럼 독자가 스스로 진단하게 만드는 내용은 넣지 않습니다.

출력 형식: '- '로 시작하는 항목 5~8개만. 항목마다 한두 문장, 끝에 (출처 기관, 연도). 머리말·맺음말 없이."""


def _query_prompt(memo: str, title: str = "", post_type_label: str = "", industry: str = "") -> str:
    parts = [f"[글 소재 — 담당자 메모]\n{memo.strip()[:1500]}"]
    if title.strip():
        parts.append(f"[글 제목]\n{title.strip()}")
    if post_type_label:
        parts.append(f"[글 유형] {post_type_label}")
    if industry:
        parts.append(f"[회사 분야] {industry}")
    today = _dt.date.today().isoformat()
    parts.append(
        f"오늘은 {today}입니다. 이 글을 독자에게 더 정확하고 쓸모 있게 만드는 배경 자료를 찾아 주세요 — "
        "주제와 관련된 최근 통계·조사 결과, 공공 지원 제도·상담 창구, 일반적인 심리교육 내용(증상이 아니라 이해·대처 방법), "
        "시기와 맞물린 이슈. 회사 자체에 대한 정보는 찾지 않습니다."
    )
    return "\n\n".join(parts)


def _strip_session(url: str) -> str:
    """주소에 붙은 세션 값(;jsessionid=…)은 남에게 보일 출처 링크에 필요 없다."""
    return re.sub(r";jsessionid=[^?#]*", "", url or "", flags=re.I)


def _resolve_url(url: str) -> str:
    """구글 리디렉트 주소를 실제 주소로(실패하면 그대로)."""
    if "grounding-api-redirect" not in (url or ""):
        return _strip_session(url)
    try:
        import requests

        res = requests.head(url, allow_redirects=True, timeout=5)
        return _strip_session(res.url or url)
    except Exception:  # noqa: BLE001 — 출처 표시용, 실패해도 그대로 둔다
        return url


def _clean_brief(text: str) -> str:
    lines = [ln.rstrip() for ln in (text or "").splitlines()]
    items = [ln for ln in lines if re.match(r"^\s*[-•*]\s+\S", ln)]
    out = "\n".join("- " + re.sub(r"^\s*[-•*]\s+", "", ln) for ln in items) if items else (text or "").strip()
    return out[:MAX_BRIEF_CHARS]


def _call_gemini(model: str, api_key: str, prompt: str):
    """grounding 검색 한 번. 응답 객체를 돌려준다(시험에서는 이 함수를 바꿔 끼운다)."""
    from google.genai import types

    from ai_workers.multi_llm_router import GOOGLE_NO_ZERO_THINKING, google_client, google_rejects_zero_thinking

    client = google_client(api_key)

    def config(thinking_off: bool):
        # 구글 검색은 서버 쪽 도구라 SDK의 자동 함수 호출(AFC)은 필요 없다 — 끄면 SDK 경고도 사라진다.
        kwargs = {"tools": [types.Tool(google_search=types.GoogleSearch())], "system_instruction": SYSTEM,
                  "max_output_tokens": 2000,
                  "automatic_function_calling": types.AutomaticFunctionCallingConfig(disable=True)}
        if thinking_off:
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        else:
            kwargs["max_output_tokens"] = 2000 + 8192
        return types.GenerateContentConfig(**kwargs)

    if model in GOOGLE_NO_ZERO_THINKING:
        return client.models.generate_content(model=model, contents=prompt, config=config(False))
    try:
        return client.models.generate_content(model=model, contents=prompt, config=config(True))
    except Exception as exc:  # noqa: BLE001
        if not google_rejects_zero_thinking(exc):
            raise
        GOOGLE_NO_ZERO_THINKING.add(model)
        return client.models.generate_content(model=model, contents=prompt, config=config(False))


def _grounding(res) -> tuple[list, list]:
    """(검색어 목록, 출처 [{title, url}]) — 같은 주소는 한 번만."""
    cands = getattr(res, "candidates", None) or []
    meta = getattr(cands[0], "grounding_metadata", None) if cands else None
    if not meta:
        return [], []
    queries = [q for q in (getattr(meta, "web_search_queries", None) or []) if q]
    sources, seen = [], set()
    for chunk in getattr(meta, "grounding_chunks", None) or []:
        web = getattr(chunk, "web", None)
        uri = getattr(web, "uri", None) if web else None
        if not uri or uri in seen:
            continue
        seen.add(uri)
        sources.append({"title": (getattr(web, "title", None) or "").strip() or uri, "url": uri})
    return queries, sources[:MAX_SOURCES]


def research(memo: str, title: str = "", post_type_label: str = "", industry: str = "",
             resolve: Callable[[str], str] = _resolve_url) -> Dict:
    """주제를 검색해 {"brief", "queries", "sources", "model", "at"}를 돌려준다.
    Google 키가 없으면 ResearchUnavailable, 검색 결과가 비면 RuntimeError."""
    ok, why = available()
    if not ok:
        raise ResearchUnavailable(why)
    from ai_workers.multi_llm_router import _estimate_tokens, load_vendor_config

    model, api_key = load_vendor_config("google", slot="text_blog")
    prompt = _query_prompt(memo, title, post_type_label, industry)
    res = _call_gemini(model, api_key, prompt)
    brief = _clean_brief(getattr(res, "text", "") or "")
    queries, sources = _grounding(res)

    meta = getattr(res, "usage_metadata", None)
    usage_in = (getattr(meta, "prompt_token_count", 0) or 0) if meta else 0
    usage_out = ((getattr(meta, "candidates_token_count", 0) or 0) + (getattr(meta, "thoughts_token_count", 0) or 0)) if meta else 0
    repo.log_usage(kind="text", vendor="google", model=model,
                   est_input_tokens=usage_in or _estimate_tokens(SYSTEM + prompt),
                   est_output_tokens=usage_out or _estimate_tokens(brief),
                   note=f"web-research (구글 검색 {len(queries)}회)")

    if not brief or not sources:
        raise RuntimeError("검색 결과에서 쓸 만한 자료를 찾지 못했습니다" + ("" if sources else "(출처 없음)") + ".")
    for s in sources:
        s["url"] = resolve(s["url"])
    return {"brief": brief, "queries": queries, "sources": sources, "model": model,
            "at": _dt.datetime.now().isoformat(timespec="minutes")}


# --- 초안 프롬프트·보고서 ----------------------------------------------------

def prompt_block(found: Dict) -> str:
    """초안 프롬프트에 붙이는 자료 블록과 사용 규칙."""
    day = (found.get("at") or "")[:10]
    return (
        f"[웹 검색 참고 자료 — {day} 구글 검색 결과 요약]\n{found['brief']}\n\n"
        "이 자료를 쓰는 규칙:\n"
        "- 글의 소재는 위 담당자 메모입니다. 이 자료는 배경 설명과 근거를 보강하는 데만 쓰고, 메모와 맞지 않으면 쓰지 않습니다.\n"
        "- 자료에 있는 사실만 쓰고, 숫자·제도·날짜는 자료 그대로(기준 연도 포함) 옮기며, 쓸 때는 문장 안에 출처 기관 이름을 밝힙니다.\n"
        "- 회사 정보(프로그램·가격·연락처·인증)는 브랜드 킷이 우선이며 이 자료로 바꾸거나 더하지 않습니다.\n"
        "- 다른 상담 기관·병원·업체를 소개하거나 추천하지 않습니다. 공공 상담 창구(전화번호 등)는 자료에 있을 때만 씁니다.\n"
        "- 자료를 나열하지 말고 글의 흐름 속에 자연스럽게 녹입니다."
    )


def failed_report(reason: str) -> Dict:
    return {"used": True, "ok": False, "error": reason}


def ok_report(found: Dict) -> Dict:
    return {"used": True, "ok": True, "queries": found.get("queries") or [], "sources": found.get("sources") or [],
            "brief": found.get("brief") or "", "model": found.get("model"), "at": found.get("at")}


def check_lines(report: Optional[Dict]) -> List[tuple]:
    """게시 전 확인 상자에 보탤 줄 [(level, text)]."""
    web = (report or {}).get("web_research") or {}
    if not web.get("used"):
        return []
    if not web.get("ok"):
        return [("info", f"웹 검색을 켰지만 자료 없이 썼습니다 — {web.get('error') or '검색 실패'}")]
    return [("info", f"웹 검색 자료로 보강한 글입니다(출처 {len(web.get('sources') or [])}곳) — "
                     "본문의 숫자·제도·기관 이름이 출처와 맞는지 확인하세요.")]
