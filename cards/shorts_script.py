"""카드 → 쇼츠 대본(장면 목록) 변환.

원칙(형제 프로젝트의 '확정 카드 → 쇼츠'를 온자람용으로 다시 쓴 것):
- 장면 순서와 사진은 카드를 그대로 따른다(새 AI 이미지를 만들지 않음 — 카드의 사진을 재사용).
- 화면 큰 문구(display_caption) = 카드 제목, 내레이션 = 카드 본문을 듣기 좋은 문장으로 이은 것, 첫 장면은 3초 훅,
  마지막 장면은 상담 안내(연락처·슬로건은 브랜드 킷 값으로 고정 — 말로 읽는 숫자를 AI가 만들지 않게).
- 카드에 없는 숫자는 만들지 않고(경고), 금기어 사전을 대본에 다시 적용한다.
- AI 변환은 선택(기본 글쓰기 모델 슬롯). 꺼 두거나 실패하면 규칙 기반으로 만든다(AI 호출 0원).
카드를 고치면 `is_stale`이 참이 되어 대본을 다시 만들라고 안내한다.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Optional, Tuple

from ai_workers.guardrail import apply_blacklist_dictionary
from ai_workers.multi_llm_router import generate_text, get_configured_vendor
from cards import emphasis
from cards.brand import from_db
from cards.photo_layout import cover_hides_photo, plan as photo_plan
from cards.schema import CardSlide, EditableStoryboard, ShortsScene
from core import repo
from core.brand_seed import SLOGAN_SUB

CHARS_PER_SEC = 6.5   # 한국어 내레이션 초당 글자 수(공백 포함) 어림값
MIN_SCENE_SEC = 2.5
_NUM_RE = re.compile(r"\d[\d,.]*")


def card_hash(sb: EditableStoryboard) -> str:
    """카드 내용 지문 — 카드가 바뀌었는지 알아보는 데 쓴다."""
    parts = [(c.slide_type, c.lead_headline, c.body_content, c.takeaway, c.stat_value, c.stat_label, c.asset_id) for c in sb.card_slides]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:16]


def is_stale(sb: Optional[EditableStoryboard]) -> bool:
    return bool(sb and sb.shorts_scenes and sb.shorts_source_hash != card_hash(sb))


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", emphasis.strip(text).replace("…", "")).strip().rstrip(".")


def _sentence(text: str) -> str:
    t = _clean(text)
    return t if not t or t[-1] in "?!.。" else t + "."


def _items(body: str) -> List[str]:
    out = []
    for line in (body or "").replace("\\n", "\n").splitlines():
        line = re.sub(r"^\s*(?:[-•·*]|\d+[.)])\s*", "", line).strip()
        if line:
            out.append(line)
    return out


_END_RE = re.compile(r"(?:[.?!。]|[다요죠까]|니다|세요)$")
_ORDINALS = ("첫째", "둘째", "셋째", "넷째", "다섯째", "여섯째")


def _prose_sentences(body: str) -> List[str]:
    """카드 본문(화면용으로 줄을 나눈 글)을 실제 문장으로 되돌린다. 문장 끝(마침표·~다·~요 등)이 아닌 줄은 다음 줄과 잇는다.
    예: '중요한 과제를 마주하면 우리 뇌는' + '스스로를 보호하기 위해 에너지를 모아요.' → 한 문장."""
    out, cur = [], ""
    for line in _items(body):
        cur = f"{cur} {line}".strip()
        if _END_RE.search(_clean(line)):
            out.append(_sentence(cur))
            cur = ""
    if cur:
        out.append(_sentence(cur))
    return out


def list_items(card: CardSlide) -> List[str]:
    """목록 카드의 항목(화면의 목록 칸과 같은 순서)."""
    return [_clean(x) for x in _items(card.body_content)]


def _numbers(text: str) -> set:
    return {n.strip(".,").replace(",", "") for n in _NUM_RE.findall(text or "") if n.strip(".,")}


def _cta_narration(brand) -> str:
    contact = f"전화 {brand.phone}이나 네이버 예약으로" if brand.phone else "네이버 예약으로"
    return f"혼자 해결하기 어려우시다면, {contact} 편하게 문의해 주세요. {SLOGAN_SUB}, {brand.brand_name}입니다."


def _card_narration(card: CardSlide, budget: int) -> str:
    """카드 하나의 내레이션. 문장은 절대 중간에서 끊지 않는다(글자 예산은 문장 단위로만 적용).
    목록 카드는 화면에 칸이 하나씩 나타나므로 예산과 상관없이 모든 항목을 읽는다."""
    head = _sentence(card.lead_headline)
    head_key = _clean(card.lead_headline)
    if card.slide_type == "big_number" and card.stat_value:
        return f"{head} {_sentence(f'{card.stat_label} {card.stat_value}'.strip())}".strip()
    if card.slide_type in ("steps", "numbered", "checklist"):
        pieces = []
        for i, item in enumerate(list_items(card)):
            if not item:
                continue
            ordinal = _ORDINALS[i] + ", " if card.slide_type != "checklist" and i < len(_ORDINALS) else ""
            pieces.append(_sentence(ordinal + item))
        return " ".join([head] + pieces).strip()
    text = head
    for piece in _prose_sentences(card.body_content):
        if _clean(piece) == head_key:   # 제목과 같은 문장은 두 번 읽지 않는다
            continue
        if len(text) + 1 + len(piece) > budget:   # 넘치면 그 문장부터는 읽지 않는다(문장 중간에서 자르지 않음)
            break
        text = f"{text} {piece}".strip()
    return text


def screen_narration(card: CardSlide) -> str:
    """'글자 중심' 쇼츠용 내레이션: 그 장면 화면에 보이는 내용(제목·본문·항목·요약 한 줄·큰 숫자)을 빠짐없이 말로 잇는다.
    화면과 말이 같은 내용을 다뤄야 장면 사이에 말 없이 화면만 남는 시간이 생기지 않는다.
    순서: 표지는 제목 → 소개 → 본문, 그 밖에는 제목 → 본문(항목) → 요약 한 줄(마무리)."""
    from cards import shorts_typo
    c = shorts_typo.content_of(card)
    head = _sentence(card.lead_headline)
    said = {_clean(card.lead_headline)}
    parts: List[str] = [head] if head else []

    def add(text: str) -> None:
        s = _sentence(text)
        key = _clean(text)
        if s and key and key not in said:
            said.add(key)
            parts.append(s)

    if c.kind == "stat":
        add(f"{c.stat[1]} {c.stat[0]}".strip())
        for s in _prose_sentences("\n".join(c.lines)):
            add(s)
    elif c.kind == "list":
        for i, (item, desc) in enumerate(c.items):
            ordinal = _ORDINALS[i] + ", " if c.marker == "number" and i < len(_ORDINALS) else ""
            if c.marker == "label" and desc:            # 안내 표: '일정, 매주 화요일.'
                add(f"{item}, {desc}")
                continue
            add(ordinal + item)
            if desc:
                add(desc)
        if c.sub:
            add(c.sub)
    else:
        cover_intro = card.slide_type == "cover" and c.sub and not _clean(card.takeaway)
        # 표지의 소개 줄은 본문 첫 줄이라 문장 중간에서 끊겼을 수 있다 → 본문과 이어 붙여 문장으로 되돌린다
        body = ([c.sub] if cover_intro else []) + c.lines
        for s in _prose_sentences("\n".join(body)):
            add(s)
        if c.sub and not cover_intro:
            add(c.sub)
    return " ".join(parts).strip()


def _rule_based(sb: EditableStoryboard, seconds: int, brand, follow_screen: bool = False) -> List[Dict[str, Any]]:
    cards = sb.card_slides
    body = [c for c in cards if c.slide_type != "call_to_action"]
    has_cta = any(c.slide_type == "call_to_action" for c in cards)
    cta_chars = len(_cta_narration(brand))
    budget_total = max(60, int(seconds * CHARS_PER_SEC) - (cta_chars if has_cta else 0))
    # 목록 카드는 모든 항목을 읽으므로(화면에 칸이 하나씩 나타남) 그 길이를 먼저 빼고, 남은 예산을 글 카드에 나눈다.
    lists = [c for c in body if c.slide_type in ("steps", "numbered", "checklist", "big_number")]
    used = sum(len(_card_narration(c, 0)) for c in lists)
    pool = max(0, budget_total - used)
    prose_left = max(0, len(body) - len(lists))
    scenes: List[Dict[str, Any]] = []
    for i, card in enumerate(cards):
        number = card.slide_number or i + 1
        if card.slide_type == "call_to_action":
            scenes.append({"source_cards": [number], "section_type": "conclusion", "narration_script": _cta_narration(brand),
                           "display_caption": _clean(card.lead_headline)[:30], "emphasis_words": []})
            continue
        _, terms = emphasis.parse(card.lead_headline)
        if follow_screen:
            narration = screen_narration(card)
        elif card in lists:
            narration = _card_narration(card, 0)
        else:   # 남은 예산을 남은 글 카드에 나눠 주고(쓰고 남으면 다음 카드로), 한 문장이 조금 넘치는 정도(25%)는 허용
            share = pool / max(1, prose_left)
            narration = _card_narration(card, int(share * 1.25))
            pool = max(0, pool - len(narration))
            prose_left -= 1
        scenes.append({"source_cards": [number], "section_type": "hook" if not scenes else "body",
                       "narration_script": narration,
                       "display_caption": _clean(card.lead_headline)[:30], "emphasis_words": terms[:2]})
    if scenes and not has_cta:
        scenes[-1]["section_type"] = "conclusion"
    return scenes


def _prompt(sb: EditableStoryboard, seconds: int, kit: dict, follow_screen: bool = False) -> str:
    cards = [{"번호": c.slide_number, "종류": c.slide_type, "제목": emphasis.strip(c.lead_headline), "내용": _items(c.body_content),
              "마지막한줄": c.takeaway, "큰숫자": c.stat_value, "숫자설명": c.stat_label}
             for c in sb.card_slides if c.slide_type != "call_to_action"]
    return (
        f"[말투]\n{kit.get('tone_and_manner') or ''}\n\n"
        f"아래 카드뉴스를 약 {seconds}초 쇼츠 내레이션으로 바꿉니다. 카드마다 한 장면입니다(순서 유지). 첫 장면은 3초 안의 훅입니다.\n"
        "내레이션은 귀로 듣기 좋게 카드 문장을 풀어 쓰되, **카드에 없는 숫자·사실·가격을 만들지 말고**, 치료·완치·효과 보장 표현과 "
        "낙인 표현을 쓰지 마세요. 차분하고 따뜻한 말투로, " + (
            "화면에는 카드의 제목·내용·마지막한줄·큰숫자가 모두 글자로 보입니다. 장면마다 그 내용을 **빠짐없이**(목록은 모든 항목을, "
            "항목의 설명까지) 차례대로 풀어 말하세요. 글자를 그대로 읽기보다 이어지는 말투로 바꾸되 새 내용을 더하지 마세요. "
            if follow_screen else "한 장면은 2~3문장 이내입니다. ") + "마지막 상담 안내는 시스템이 붙입니다.\n\n"
        f"[카드]\n{json.dumps(cards, ensure_ascii=False)}\n\n"
        '반드시 JSON만 출력: {"scenes": [{"source_cards": [1], "narration_script": "...", "display_caption": "30자 이내", '
        '"emphasis_words": ["문구 속 단어"]}]}'
    )


def _from_llm(raw: str, sb: EditableStoryboard) -> List[Dict[str, Any]]:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip())
    data = json.loads(text[text.find("{"):text.rfind("}") + 1])
    scenes = [s for s in data.get("scenes") or [] if isinstance(s, dict) and str(s.get("narration_script") or "").strip()]
    if not scenes:
        raise ValueError("장면이 없습니다.")
    return scenes


def convert(sb: EditableStoryboard, kit_id: Optional[int] = None, seconds: int = 45, use_llm: bool = False,
            generate=generate_text, follow_screen: bool = True) -> Tuple[List[ShortsScene], Dict[str, Any]]:
    """카드 → (쇼츠 장면, 보고서). 보고서: engine, warnings, blacklist_hits.
    follow_screen(기본): 화면('글자 중심' 쇼츠)에 보이는 카드 내용을 빠짐없이 읽는다 — 목표 길이로 문장을 덜어 내지 않는다.
    끄면 예전처럼 목표 길이에 맞춰 글 카드의 문장을 덜어 낸다(영상 띠·카드 모양처럼 화면에 본문이 다 보이지 않는 경우)."""
    if not sb.card_slides:
        raise ValueError("카드가 없습니다. 먼저 카드뉴스를 기획하세요.")
    kit = repo.get_brand_kit(kit_id)
    brand = from_db(kit_id)
    blacklist = kit.get("blacklist_map") or {}
    report: Dict[str, Any] = {"engine": "rule-based", "warnings": [], "blacklist_hits": []}
    drafts = None
    if use_llm:
        try:
            raw = generate(vendor=get_configured_vendor("text"), prompt=_prompt(sb, seconds, kit, follow_screen),
                           system="당신은 심리상담 기관의 쇼츠 대본 작가입니다. 카드에 없는 사실을 만들지 않습니다.",
                           max_tokens=3000, note="shorts-script")
            drafts = _from_llm(raw, sb)
            report["engine"] = "llm"
        except Exception as exc:  # noqa: BLE001 — 실패하면 규칙 기반으로 계속
            report["warnings"].append(f"AI 변환을 쓰지 못해 규칙 기반으로 만들었습니다: {exc}")
    rule = _rule_based(sb, seconds, brand, follow_screen)
    if drafts is not None:
        # AI는 카드 장면 부분만 쓰고, 마지막 상담 안내는 규칙 기반(고정) 장면을 그대로 쓴다.
        cta = [s for s in rule if s["section_type"] == "conclusion" and any(
            sb.card_slides[min(n, len(sb.card_slides)) - 1].slide_type == "call_to_action" for n in s["source_cards"])]
        drafts = [d for d in drafts][:max(1, len([c for c in sb.card_slides if c.slide_type != "call_to_action"]))]
        for i, d in enumerate(drafts):
            d.setdefault("source_cards", [i + 1])
            d["section_type"] = "hook" if i == 0 else "body"
        drafts += cta
        if not cta and drafts:
            drafts[-1]["section_type"] = "conclusion"
    scenes_raw = drafts if drafts is not None else rule

    allowed = _numbers(" ".join(f"{c.lead_headline} {c.body_content} {c.takeaway} {c.stat_value}" for c in sb.card_slides)) \
        | _numbers(f"{brand.phone} {brand.email}")
    scenes: List[ShortsScene] = []
    for i, d in enumerate(scenes_raw):
        narration, hits1 = apply_blacklist_dictionary(str(d.get("narration_script") or "").strip(), blacklist)
        caption, hits2 = apply_blacklist_dictionary(_clean(str(d.get("display_caption") or ""))[:30], blacklist)
        report["blacklist_hits"] += hits1 + hits2
        extra = sorted(_numbers(narration) - allowed)
        if extra:
            report["warnings"].append(f"{i + 1}번 장면에 카드에 없는 숫자가 있습니다: {', '.join(extra)} — 확인하세요.")
        sources = [int(n) for n in (d.get("source_cards") or []) if str(n).isdigit()] or [i + 1]
        first = sb.card_slides[min(sources[0], len(sb.card_slides)) - 1]
        asset_id = first.asset_id if first.slide_type != "call_to_action" else None
        if first.slide_type == "cover" and not asset_id and cover_hides_photo(sb):      # '큰 글자만' 표지: 쇼츠 첫 장면은 다음 카드의 사진으로
            asset_id = next((c.asset_id for c in sb.card_slides[1:] if c.asset_id), None)
        words = [w for w in (d.get("emphasis_words") or []) if w and w in caption][:2]
        scenes.append(ShortsScene(
            scene_number=i + 1, section_type=d.get("section_type") or "body", narration_script=narration, display_caption=caption,
            duration_seconds=max(MIN_SCENE_SEC, round(len(narration) / CHARS_PER_SEC, 1)),
            asset_id=asset_id, emphasis_words=words, source_cards=sources,
        ))
    est = sum(s.duration_seconds for s in scenes) + 0.3 * max(0, len(scenes) - 1)
    if est > seconds * 1.2:
        if follow_screen:
            report["warnings"].append(f"화면에 보이는 카드 내용을 모두 읽어서 대본이 목표 길이({seconds}초)보다 깁니다(약 {round(est)}초). "
                                      "더 짧게 하려면 카드의 본문·항목을 줄이거나, 아래 대본에서 문장을 빼세요.")
        else:
            report["warnings"].append(f"대본이 목표 길이({seconds}초)보다 깁니다(약 {round(est)}초). 문장을 중간에서 자르지 않으려고 "
                                      "그대로 두었습니다 — 더 짧게 하려면 목표 길이를 늘리거나, 'AI로 내레이션 다듬기'를 켜거나, 아래 대본에서 문장을 빼세요.")
    if report["blacklist_hits"]:
        terms = ", ".join(sorted({h["forbidden"] for h in report["blacklist_hits"]}))
        report["warnings"].append(f"금기어({terms})를 사전의 대체 표현으로 자동으로 바꿨습니다 — 문장이 어색하지 않은지 확인하세요.")
    return scenes, report


# =============================================================================
# 짧은 대본: 한 화면에 한 문장. 읽을 말(say)과 화면 문장(show)을 한 쌍으로 만들어 장면에 담는다.
# =============================================================================
GRAPHIC, CARD = "graphic", "typo"      # 고객이 고르는 쇼츠 모양 두 가지: 타이포그래픽 | 카드형 — 같은 짧은 대본을 쓴다
SHORT_SHOW_MAX = 34                    # 규칙 기반이 화면 문장으로 고르는 문장의 최대 글자 수
SHORT_CHECK_MAX, SHORT_STEP_MAX = 4, 5  # 하나씩 보여 줄 체크·실천 항목 수
_LIST_TYPES = ("steps", "numbered", "checklist")
_FIXED_TYPES = ("call_to_action", "event_info", "big_number", "comparison_table")   # 연락처·일정·가격·숫자는 AI가 고쳐 쓰지 않고 카드 값 그대로
_PROMISE_RE = re.compile(r"\d+\s*(?:회기|회|주|개월|일)(?!\s*(?:\d|기준)).*(?:되찾|회복|나아|좋아|해결|풀(?:어|려|립)|달라)")      # 횟수·기간 + 결과
_COUNT_RE = re.compile(r"\d+\s*(?:가지|개|단계|신호)|(?:한|두|세|네|다섯|여섯|일곱)\s*(?:가지|단계)")


def script_kind(sb: Optional[EditableStoryboard]) -> str:
    """지금 대본의 종류: short(화면 문장이 따로 있음) | full(카드 내용을 빠짐없이 읽음) | ""(대본 없음)."""
    scenes = [s for s in (sb.shorts_scenes if sb else []) if (s.narration_script or "").strip()]
    return "" if not scenes else ("short" if any(s.screen for s in scenes) else "full")


def is_long_script(sb: Optional[EditableStoryboard]) -> bool:
    """예전에 만든 긴 대본(카드 내용을 빠짐없이 읽음)인가 — 다시 만들면 30~45초로 짧아진다."""
    return script_kind(sb) == "full"


def recommend_layout(sb: Optional[EditableStoryboard], post_type: str = "") -> Tuple[str, str]:
    """(추천 모양, 까닭). 정보를 한눈에 봐야 하거나 직접 찍은 사진·영상이 중요한 글은 카드형, 공감·이야기 글은 타이포그래픽."""
    kinds = [c.slide_type for c in (sb.card_slides if sb else [])]
    if post_type == "notice" or "event_info" in kinds or "comparison_table" in kinds:
        return CARD, "일정·비용 같은 정보를 한눈에 봐야 하는 글이라"
    if post_type == "review":
        return CARD, "현장 사진이 중요한 글이라"
    if sb is not None and any(a.kind == "video" and a.source == "user" for a in sb.assets):
        return CARD, "직접 올린 동영상이 있어서"
    return GRAPHIC, "마음을 전하는 글이라"


def convert_for(native: bool, sb: EditableStoryboard, kit_id: Optional[int] = None, seconds: int = 45, use_llm: bool = False,
                generate=generate_text) -> Tuple[List[ShortsScene], Dict[str, Any]]:
    """디자인에 맞는 대본: 온자람 디자인(native)은 모든 쇼츠 모양이 함께 쓰는 짧은 대본, 이전 디자인은 카드를 읽어 주는 예전 대본."""
    if native:
        return convert_short(sb, kit_id, seconds, use_llm, generate)
    return convert(sb, kit_id, seconds, use_llm, generate)


def _line(show: str, say: str = "") -> Dict[str, str]:
    return {"show": re.sub(r"\s+", " ", (show or "").strip()).rstrip("."), "say": _sentence(re.sub(r"[\s,;:·]+$", "", say or show))}


def _short_rule(sb: EditableStoryboard, seconds: int, brand, report: Dict[str, Any]) -> List[Dict[str, Any]]:
    """카드 → [{card, note, lines:[{show, say}]}]. 카드 문장을 고쳐 쓰지 않고 골라 쓴다(줄이면 무엇을 뺐는지 report에 남긴다)."""
    from cards import shorts_typo
    cards = sb.card_slides
    few = len([c for c in cards if c.slide_type != "call_to_action"]) <= 2
    informs = any(c.slide_type == "event_info" for c in cards)
    out: List[Dict[str, Any]] = []
    for i, c in enumerate(cards):
        head = _clean(c.lead_headline)
        d: Dict[str, Any] = {"card": i + 1, "type": c.slide_type, "note": "", "lines": []}
        if c.slide_type == "call_to_action":
            name = re.sub(r"주식회사|\(주\)|㈜", "", brand.brand_name or "").strip() or "온자람"
            d["lines"] = [_line("궁금한 점이 *있다면*", f"궁금한 점이 있으시다면, {name}에 편하게 문의해 주세요") if informs else
                          _line("혼자 해결하기 *어렵다면*", f"혼자 해결하기 어려우시다면, {name}에 편하게 문의해 주세요")]
        elif c.slide_type == "big_number" and (c.stat_value or "").strip():
            d["note"], d["lines"] = head, [_line(c.stat_label or head, f"{c.stat_label or head} {c.stat_value}")]
        elif c.slide_type == "event_info" and list_items(c):
            d["note"], said = head, len(head)
            for item in list_items(c):
                a, b = shorts_typo.split_item(item)
                say = _sentence(f"{a}, {b}" if b else a)
                if len(say) > 30 or said + len(say) > 110:       # 긴 주소까지 다 읽으면 늘어진다 — 화면에는 모두 보인다
                    say = ""
                said += len(say)
                d["lines"].append({"show": item, "say": say})
            d["lines"][0]["say"] = f"{_sentence(head)} {d['lines'][0]['say']}".strip()
        elif c.slide_type in _LIST_TYPES and list_items(c):
            items = [shorts_typo.split_item(x)[0] for x in list_items(c) if x]
            cap = SHORT_CHECK_MAX if c.slide_type == "checklist" else SHORT_STEP_MAX
            if len(items) > cap and not _COUNT_RE.search(head):       # '7가지 신호'처럼 개수를 말한 제목이면 빼지 않는다
                report["warnings"].append(f"{i + 1}번 카드의 항목 {len(items)}개 중 앞의 {cap}개만 넣었습니다.")
                items = items[:cap]
            d["note"], d["lines"] = head, [_line(x) for x in items]
        else:
            d["lines"] = [_line(c.lead_headline)] if head else []
            if c.slide_type != "cover" or few:
                more = [s for s in _prose_sentences(c.body_content) if _clean(s) != head]
                if c.slide_type == "comparison_table":
                    more = []
                if _clean(c.takeaway):
                    more.append(_sentence(c.takeaway))
                fit = [s for s in more if len(_clean(s)) <= SHORT_SHOW_MAX]
                if not fit or (len(fit) == 1 and _clean(fit[0]) == _clean(c.takeaway)):     # 문장으로 끝나지 않는 줄(안내 문구)은 줄 단위로
                    fit = [s for s in shorts_typo.body_lines(c) if len(s) <= SHORT_SHOW_MAX and _clean(s) != head] + fit
                d["lines"] += [_line(s) for s in fit[:3 if few else 1]]
        if d["lines"]:
            out.append(d)
    # 목표 길이에 맞추기: 글 카드의 둘째 문장 → 글 카드(뒤에서부터, 하나는 남김) 순으로 뺀다. 목록·안내·숫자 카드는 그대로.
    budget = (seconds - 0.3 * len(out) - 1.5) * CHARS_PER_SEC          # 장면 사이 쉼과 끝 화면을 보여 주는 시간을 뺀 몫
    size = lambda: sum(len(x["say"]) for d in out for x in d["lines"])  # noqa: E731
    prose = [d for d in out if d["type"] not in _LIST_TYPES + _FIXED_TYPES + ("cover",)]
    for d in reversed(prose):
        if size() > budget:
            d["lines"] = d["lines"][:1]
    cut = []
    while size() > budget * 1.1 and len(prose) > 1:
        d = prose.pop()
        out.remove(d)
        cut.append(d["card"])
    if cut:
        report["warnings"].append(f"짧게 만들려고 {', '.join(str(n) for n in sorted(cut))}번 카드는 쇼츠에서 뺐습니다(카드뉴스에는 그대로).")
    return out


def _short_prompt(sb: EditableStoryboard, seconds: int, kit: dict, fixed: int = 55) -> str:
    cards = [{"번호": i + 1, "종류": c.slide_type, "제목": c.lead_headline, "내용": _items(c.body_content), "마지막한줄": c.takeaway}
             for i, c in enumerate(sb.card_slides) if c.slide_type not in _FIXED_TYPES]
    chars = max(80, int((seconds - 4) * CHARS_PER_SEC) - fixed)          # 장면 사이 쉼과 시스템이 쓰는 장면(상담 안내·안내 표·숫자) 몫을 뺀다
    return (
        f"[말투]\n{kit.get('tone_and_manner') or ''}\n\n"
        f"아래 카드뉴스를 {seconds}초를 넘지 않는 짧은 쇼츠로 바꿉니다. 읽는 말(say)을 모두 더해 {chars}자 이내여야 합니다.\n"
        "화면에는 한 번에 한 문장(show)만 아주 크게 보이고, say를 읽는 동안 그 문장이 떠 있습니다.\n"
        "규칙:\n"
        "- 카드 하나가 한 장면. 순서 유지, 겹치는 카드는 빼도 됩니다. 첫 장면은 표지 카드로, 20자 안팎의 물음이나 공감 한 문장만.\n"
        "- body·quote·qa·single 카드: lines 1~2개(카드에 생각이 둘이면 둘로 나눔).\n"
        f"- checklist·steps·numbered 카드: 항목 하나에 lines 하나씩, **항목을 빼거나 합치지 말고** 차례대로 모두(체크는 앞에서 {SHORT_CHECK_MAX}개, 실천은 {SHORT_STEP_MAX}개까지). "
        "항목마다 짧게 줄입니다. head에는 그 목록의 짧은 제목(16자 이내).\n"
        "- show는 8~20자, 가장 중요한 말 하나를 *별표*로 감쌉니다.\n"
        "- say는 **바로 그 show를** 소리 내어 읽는 말입니다(show의 핵심 낱말이 모두 들어가고 35자 이내). show에 없는 다른 내용을 말하지 마세요.\n"
        "- say는 하나하나 끝맺은 문장입니다. '~하고,' '~거나,'처럼 다음 줄로 이어지게 쓰지 마세요('~날', '~하기'로 끝나는 것은 됩니다).\n"
        "- 상담 횟수·기간과 회복을 묶어 결과를 약속하는 것처럼 쓰지 마세요.\n"
        "- **카드에 있는 내용만** 씁니다. 새로운 사실·숫자·원인·효과를 더하지 마세요. 치료·완치·효과 보장, 진단하는 말, 낙인·공포 표현 금지.\n"
        "- 상담 안내 장면은 시스템이 붙이니 쓰지 마세요.\n\n"
        f"[카드]\n{json.dumps(cards, ensure_ascii=False)}\n\n"
        '반드시 JSON만 출력: {"scenes": [{"card": 1, "head": "", "lines": [{"say": "...", "show": "... *강조* ..."}]}]}'
    )


def _short_from_llm(raw: str, sb: EditableStoryboard, rule: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """AI 답 → 장면. 표지가 빠졌거나 숫자·안내 카드는 규칙 기반 장면을 그대로 쓴다. 쓸 장면이 없으면 ValueError."""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip())
    data = json.loads(text[text.find("{"):text.rfind("}") + 1])
    got: Dict[int, Dict[str, Any]] = {}
    for s in data.get("scenes") or []:
        if not isinstance(s, dict) or not str(s.get("card") or "").strip().isdigit():
            continue
        n = int(s["card"])
        if not 1 <= n <= len(sb.card_slides) or sb.card_slides[n - 1].slide_type in _FIXED_TYPES:
            continue
        lines = [_line(str(x.get("show") or x.get("say")), str(x.get("say") or x.get("show")))
                 for x in s.get("lines") or [] if isinstance(x, dict) and _clean(str(x.get("show") or x.get("say") or ""))]
        kind = sb.card_slides[n - 1].slide_type
        if lines:
            d = got.setdefault(n, {"card": n, "type": kind, "note": _clean(str(s.get("head") or "")) if kind in _LIST_TYPES else "", "lines": []})
            d["lines"] = (d["lines"] + lines)[:1 if kind == "cover" and len(sb.card_slides) > 3 else SHORT_STEP_MAX]      # 첫 장면은 한 문장
    if not got:
        raise ValueError("장면이 없습니다.")
    for d in rule:
        if d["card"] in got:
            if d["type"] in _LIST_TYPES and len(got[d["card"]]["lines"]) != len(d["lines"]):     # AI가 항목을 빼거나 합쳤으면 카드 항목 그대로
                got[d["card"]] = d
            elif d["type"] in _LIST_TYPES and not got[d["card"]]["note"]:
                got[d["card"]]["note"] = d["note"]
        elif d["type"] in _FIXED_TYPES or d["type"] == "cover":
            got[d["card"]] = d
    return [got[n] for n in sorted(got)]


def convert_short(sb: EditableStoryboard, kit_id: Optional[int] = None, seconds: int = 45, use_llm: bool = False,
                  generate=generate_text) -> Tuple[List[ShortsScene], Dict[str, Any]]:
    """카드 → 짧은 쇼츠 장면(화면 문장 screen + 그 문장을 읽는 내레이션). 보고서는 convert와 같은 모양."""
    if not sb.card_slides:
        raise ValueError("카드가 없습니다. 먼저 카드뉴스를 기획하세요.")
    kit = repo.get_brand_kit(kit_id)
    brand = from_db(kit_id)
    blacklist = kit.get("blacklist_map") or {}
    report: Dict[str, Any] = {"engine": "rule-based", "warnings": [], "blacklist_hits": []}
    rule_notes: Dict[str, Any] = {"warnings": []}
    drafts = _short_rule(sb, seconds, brand, rule_notes)
    fixed = sum(len(x["say"]) for d in drafts if d["type"] in _FIXED_TYPES for x in d["lines"])
    if use_llm:
        try:
            raw = generate(vendor=get_configured_vendor("text"), prompt=_short_prompt(sb, seconds, kit, fixed),
                           system="당신은 심리상담 기관의 짧은 쇼츠 대본 작가입니다. 카드에 없는 사실을 만들지 않습니다.",
                           max_tokens=3000, note="shorts-script")
            drafts = _short_from_llm(raw, sb, drafts)
            report["engine"] = "llm"
        except Exception as exc:  # noqa: BLE001 — 실패하면 규칙 기반으로 계속
            report["warnings"].append(f"AI 변환을 쓰지 못해 카드 문장을 골라 만들었습니다: {exc}")
    if report["engine"] != "llm":
        report["warnings"] += rule_notes["warnings"]

    def safe(text: str) -> str:
        out, hits = apply_blacklist_dictionary(text, blacklist)
        report["blacklist_hits"] += hits
        return out

    allowed = _numbers(" ".join(f"{c.lead_headline} {c.body_content} {c.takeaway} {c.stat_value} {c.stat_label}" for c in sb.card_slides)) \
        | _numbers(f"{brand.phone} {brand.email}")
    scenes: List[ShortsScene] = []
    for i, d in enumerate(drafts):
        card = sb.card_slides[d["card"] - 1]
        screen = [safe(x["show"]) for x in d["lines"]]
        narration = " ".join(safe(x["say"]) for x in d["lines"] if x["say"]).strip()
        extra = sorted(_numbers(" ".join([narration, d["note"]] + screen)) - allowed)
        if extra:
            report["warnings"].append(f"{i + 1}번 장면에 카드에 없는 숫자가 있습니다: {', '.join(extra)} — 확인하세요.")
        if card.slide_type != "event_info" and _PROMISE_RE.search(narration):
            report["warnings"].append(f"{i + 1}번 장면은 횟수·기간과 회복을 함께 말해 결과를 약속하는 것처럼 들릴 수 있습니다 — 문장을 확인하세요.")
        asset_id = None if card.slide_type == "call_to_action" else card.asset_id
        if not asset_id and card.slide_type in ("steps", "numbered"):          # 실천 장면은 카드처럼 앞 장면과 다른 사진을 빌려 쓴다
            asset_id = photo_plan(sb, d["card"] - 1).get("band")
        if card.slide_type == "cover" and not asset_id and cover_hides_photo(sb):
            asset_id = next((c.asset_id for c in sb.card_slides[1:] if c.asset_id), None)
        scenes.append(ShortsScene(
            scene_number=i + 1, section_type="hook" if i == 0 else ("conclusion" if i == len(drafts) - 1 else "body"),
            narration_script=narration, display_caption=_clean(screen[0])[:30], screen=screen, screen_note=safe(d["note"]),
            duration_seconds=max(MIN_SCENE_SEC, round(len(narration) / CHARS_PER_SEC, 1)),
            asset_id=asset_id, emphasis_words=emphasis.parse(screen[0])[1][:2], source_cards=[d["card"]]))
    est = sum(s.duration_seconds for s in scenes) + 0.3 * max(0, len(scenes) - 1)
    if est > seconds * 1.2:
        report["warnings"].append(f"대본이 목표 길이({seconds}초)보다 깁니다(약 {round(est)}초). 아래 대본에서 문장을 빼면 짧아집니다.")
    if report["blacklist_hits"]:
        terms = ", ".join(sorted({h["forbidden"] for h in report["blacklist_hits"]}))
        report["warnings"].append(f"금기어({terms})를 사전의 대체 표현으로 자동으로 바꿨습니다 — 문장이 어색하지 않은지 확인하세요.")
    return scenes, report


def apply_to_storyboard(sb: EditableStoryboard, scenes: List[ShortsScene]) -> None:
    sb.shorts_scenes = scenes
    sb.shorts_source_hash = card_hash(sb)
