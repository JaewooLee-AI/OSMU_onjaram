"""AI 그림 장면 기획 — 그림을 만들기 전에 글쓰기 모델이 글 내용과 최근 그림을 보고 장면을 한꺼번에 정합니다.

왜: 글을 쓰며 덤으로 나온 '사진 자리' 설명은 머그잔·노트·화분·소파 같은 분위기 소품에 몰리고(2026-12 실제 보관함 24장 분석),
전에 무엇을 그렸는지 모르기 때문에 글마다 같은 그림이 되풀이됐습니다. 여기서는 장마다 서로 다른 '종류'를 코드가 나눠 주고,
모델은 그 종류 안에서 글 내용에 맞는 장면을 정합니다(장소·빛·구도까지 한 장면으로 — 무작위 장소를 덧붙이지 않음).

- 글자 호출 한 번(사용 기록 note `image-scenes`). 실패하면 빈 결과를 돌려주고, 호출한 쪽은 원래 설명으로 그립니다.
- 윤리: 내담자 사례·온자람의 실제 공간처럼 보이는 장면·얼굴·글자를 넣지 않게 지시합니다(그림 프롬프트에도 SAFETY_RULE이 항상 붙음).
"""
from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence

from cards.image_variety import PALETTES, STYLES, Look

KINDS = {
    "people": "사람들이 함께 무언가를 하는 장면(뒷모습·멀리 보이는 모습·실루엣, 두 명 이상)",
    "alone": "한 사람이 바깥에서 움직이는 장면(걷기·자전거·계단 오르기 등, 뒷모습이나 멀리서)",
    "hands": "손으로 하는 활동의 클로즈업(심기·빚기·엮기·요리·건네기 등, 글쓰기는 제외)",
    "nature": "자연 풍경(산·바다·강·들·하늘 가운데 하나, 계절이 드러나게)",
    "town": "동네·거리 풍경(골목·시장·다리·버스·놀이터 등)",
    "metaphor": "글의 핵심을 빗댄 은유 장면(예: 엉킨 실이 풀림, 안개 속 등대, 갈라진 틈의 새싹)",
    "creature": "작은 생명(새·고양이·나비·물고기 등)이 주인공인 장면",
    "scale": "아주 넓거나 아주 높은 곳에서 본 장면(하늘에서 내려다봄, 큰 풍경 속 작은 사람)",
    "object": "글 내용과 바로 이어지는 사물 하나(찻잔·노트·화분·책·의자는 제외)",
}
SOURCE_LIMIT = 5000


@dataclass(frozen=True)
class Spot:
    """그림이 들어갈 자리 하나."""
    about: str                 # 이 자리의 내용(사진 자리 설명 또는 카드 제목·본문)
    cover: bool = False
    previous: str = ""         # 다시 만들 때 이전 그림 설명


@dataclass(frozen=True)
class Planned:
    scene: str      # 그림 모델에 보낼 영어 장면
    caption: str    # 사람이 읽을 한국어 한 줄


def assign_kinds(n: int, rng: random.Random) -> List[str]:
    """장마다 다른 종류. 모자라면(9장 초과) 처음부터 다시."""
    out: List[str] = []
    while len(out) < n:
        names = list(KINDS)
        rng.shuffle(names)
        out += names
    return out[:n]


def build_prompt(source: str, spots: Sequence[Spot], looks: Sequence[Look], kinds: Sequence[str],
                 recent: Sequence[str]) -> tuple:
    system = (
        "당신은 심리상담·교육 사회적기업의 블로그와 카드뉴스에 들어갈 그림의 장면을 정하는 아트 디렉터입니다. "
        "글의 뜻을 살리되 뻔하지 않고 서로 확연히 다른 장면을 고릅니다. 출력은 JSON 하나만, 다른 설명 없이."
    )
    lines = []
    for n, (spot, look, kind) in enumerate(zip(spots, looks, kinds), 1):
        line = f"{n}. 자리 내용: {spot.about.strip()[:240]}\n   종류: {KINDS[kind]}\n   그림 느낌: {STYLES[look.style][0]}, 색감 {look.palette}({PALETTES[look.palette]})"
        if spot.cover:
            line += "\n   표지: 넓은 구도, 아래쪽 1/3은 제목 자리로 비움"
        if spot.previous:
            line += f"\n   이전 그림(이것과 소재·장소·구도가 완전히 달라야 함): {spot.previous[:160]}"
        lines.append(line)
    past = "\n".join(f"- {r[:120]}" for r in recent if r) or "- 없음"
    prompt = (
        f"[글]\n{(source or '').strip()[:SOURCE_LIMIT]}\n\n[그림 자리 {len(lines)}곳]\n" + "\n".join(lines)
        + f"\n\n[최근에 쓴 그림 — 같은 소재·장소를 되풀이하지 않기]\n{past}\n\n"
        "규칙\n"
        "- 자리마다 정해진 '종류' 안에서, 그 자리 내용이나 글의 뜻과 이어지는 장면을 고르세요. 자리 내용에 적힌 소품을 그대로 따를 필요는 없습니다.\n"
        "- 자리끼리 중심 소재·장소·구도(멀리/가까이/위에서)가 모두 달라야 합니다.\n"
        "- 찻잔·머그잔·노트·다이어리·화분·소파·나무 테이블·커튼 드리운 창가는 쓰지 마세요(너무 자주 나온 장면).\n"
        "- 그 자리의 색감이 실제 풍경에서 자연스럽게 나오는 장면을 고르세요(예: 따뜻한 노란 색감에 얼음·눈 장면은 맞지 않음). "
        "거리·건물·자연은 한국에서 볼 수 있는 모습으로 하고, scene에도 'in Korea'처럼 드러내세요.\n"
        "- 장소·시간대·날씨가 서로 어울리는 한 장면으로 쓰고, 계절은 글에 맞추세요. 실제로 있을 법하지 않은 조합은 은유 종류에서만 씁니다.\n"
        "- 사람은 뒷모습·손·실루엣·멀리 보이는 모습만. 식별되는 얼굴, 글자·간판·로고, 병원·진료 장면, 고통을 자극적으로 보여 주는 장면은 금지.\n"
        "- 상담실 내부나 행사 현장처럼 이 기관의 실제 공간·행사로 오해할 장면, 특정 내담자의 사연, 실제 지명·기관명은 쓰지 마세요.\n"
        "- scene: 그림 모델에 보낼 영어 1~2문장(무엇이 어디에서 어떻게 보이는지, 구도 포함). 스타일 이름과 금지할 물건 이름은 적지 마세요.\n"
        "- caption: 그 장면을 있는 그대로 적은 한국어 한 줄(40자 안팎, 효과나 사실 주장 없이).\n\n"
        '{"scenes": [{"n": 1, "scene": "...", "caption": "..."}]}'
    )
    return system, prompt


def _clean(text: Any, limit: int) -> str:
    text = re.sub(r"[\[\]\r\n]+", " ", str(text or ""))
    return re.sub(r"\s+", " ", text).strip()[:limit].strip()


def parse(raw: str, count: int) -> Dict[int, Planned]:
    """모델 답 → {자리 순서(0부터): 장면}. 빠지거나 이상한 자리는 건너뜀."""
    text = raw or ""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        rows = json.loads(text[start:end + 1]).get("scenes")
    except (ValueError, AttributeError):
        return {}
    out: Dict[int, Planned] = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        try:
            i = int(row.get("n")) - 1
        except (TypeError, ValueError):
            continue
        scene, caption = _clean(row.get("scene"), 500), _clean(row.get("caption"), 80)
        if 0 <= i < count and scene and caption:
            out.setdefault(i, Planned(scene, caption))
    return out


def plan(source: str, spots: Sequence[Spot], looks: Sequence[Look], recent: Sequence[str] = (),
         rng: Optional[random.Random] = None, blacklist: Optional[dict] = None,
         ask: Optional[Callable[[str, str, int], str]] = None) -> Dict[int, Planned]:
    """장면을 한꺼번에 정한다. 글쓰기 모델이 없거나 실패하면 {} — 그림 만들기를 막지 않는다."""
    if not spots:
        return {}
    system, prompt = build_prompt(source, spots, looks, assign_kinds(len(spots), rng or random.Random()), recent)
    max_tokens = 800 + 350 * len(spots)
    try:
        if ask is not None:
            raw = ask(system, prompt, max_tokens)
        else:
            from ai_workers.multi_llm_router import generate_text, get_configured_vendor
            raw = generate_text(vendor=get_configured_vendor(), prompt=prompt, system=system, max_tokens=max_tokens, note="image-scenes")
        planned = parse(raw, len(spots))
    except Exception as exc:  # noqa: BLE001 — 기획 실패가 그림을 막지 않게(원래 설명으로 그림)
        print(f"[image_planner] 장면 기획 실패, 원래 설명으로 그립니다: {type(exc).__name__}: {str(exc)[:160]}")
        return {}
    if blacklist:
        from ai_workers.guardrail import apply_blacklist_dictionary
        planned = {i: Planned(p.scene, apply_blacklist_dictionary(p.caption, blacklist)[0]) for i, p in planned.items()}
    return planned
