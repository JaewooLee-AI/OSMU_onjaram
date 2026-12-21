"""AI 이미지가 매번 비슷해지지 않게 하는 '장면 변화 축'.

같은 장면 문장·같은 스타일 문장을 보내면 이미지 모델은 거의 같은 그림을 돌려줍니다. 그래서 한 번 만들 때마다
장소·빛·시점을 장마다 다르게 골라 프롬프트에 붙이고(한 번에 만드는 장끼리 겹치지 않게), 다시 만들 때는
이전 그림의 축을 피하고 "이전 그림과 확실히 다르게"를 덧붙입니다.

규칙
- 장면 설명(카드의 image_prompt, 블로그 '사진 자리' 설명)이 주제이고, 축은 그 장면을 어디서·어떤 빛으로·어떻게 볼지만 정합니다.
- 특정 기관·간판·실제 장소 이름은 넣지 않습니다(사실을 지어내지 않음). 사람은 뒷모습·손·실루엣까지만(얼굴 금지는 SAFETY_RULE).
- 물건 이름을 '넣지 말라'고 적으면 오히려 그 물건이 자주 나와서, 금지 대신 '장면에 적힌 소품만'이라고 씁니다.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence

SETTINGS = (
    "a quiet residential alley in a Korean city",
    "a riverside walking path",
    "a reading corner in a small public library",
    "a park bench under ginkgo trees",
    "a seaside promenade",
    "a forest trail with tall pine trees",
    "a bus stop on a calm street",
    "a rooftop garden above low city buildings",
    "a kitchen table at home",
    "a view through a train window",
    "stone steps in an old hillside village",
    "a bright community room with wooden floors",
    "a field of tall grass at the edge of town",
    "a covered traditional market street before opening",
)
LIGHTS = (
    "early morning mist",
    "clear midday sunlight with crisp shadows",
    "golden hour warm side light",
    "soft overcast daylight",
    "blue hour dusk with a few warm lights",
    "just after rain, wet reflections on the ground",
    "warm lamp light in the evening",
    "dappled light through leaves",
)
VIEWS = (
    "wide establishing shot with lots of space",
    "eye-level medium shot",
    "low angle looking up",
    "top-down view",
    "close-up detail with shallow depth of field",
    "seen from behind a person walking away (no face)",
    "framed through a window or doorway",
    "long lens view compressing layers of the scene",
)

PROPS_RULE = "Include only the objects the scene describes; keep the frame uncluttered."
DIFFERENT_RULE = ("Make this clearly different from the previous image for this spot "
                  "(different place, subject, colors and camera angle). Previous image: {prev}")


@dataclass(frozen=True)
class Variation:
    setting: str
    light: str
    view: str

    def line(self) -> str:
        return f"Setting: {self.setting}. Light: {self.light}. Camera: {self.view}."


def _fresh(pool: Sequence[str], used: set, rng: random.Random) -> str:
    left = [p for p in pool if p not in used]
    choice = rng.choice(left or list(pool))
    used.add(choice)
    return choice


class Picker:
    """한 번의 생성 실행 동안 장마다 서로 다른 장소·빛·시점을 고릅니다.
    `avoid`에는 이미 쓴 축(예전 그림의 설명 글)을 넣어 다시 만들 때 같은 축이 나오지 않게 합니다."""

    def __init__(self, rng: Optional[random.Random] = None, avoid: Iterable[str] = ()):
        self.rng = rng or random.Random()
        text = " ".join(a for a in avoid if a)
        self.used_settings = {s for s in SETTINGS if s in text}
        self.used_lights = {s for s in LIGHTS if s in text}
        self.used_views = {s for s in VIEWS if s in text}

    def next(self, view: Optional[str] = None) -> Variation:
        v = view if view in VIEWS else _fresh(VIEWS, self.used_views, self.rng)
        self.used_views.add(v)
        return Variation(_fresh(SETTINGS, self.used_settings, self.rng), _fresh(LIGHTS, self.used_lights, self.rng), v)


def compose(scene: str, variation: Variation, style: str, safety: str, previous: str = "",
            extra: str = "") -> str:
    """장면 + 변화 축 + 스타일 + 안전 규칙. `previous`가 있으면 그 그림과 다르게 만들라고 덧붙인다."""
    lines: List[str] = [f"Scene: {scene}", variation.line()]
    if extra:
        lines.append(f"Composition: {extra}")
    lines.append(PROPS_RULE)
    if previous:
        lines.append(DIFFERENT_RULE.format(prev=previous[:200]))
    lines += [f"Style: {style}", safety]
    return "\n".join(lines)


CUSTOM_TAG = "직접 쓴 설명"


def compose_custom(scene: str, style: str, safety: str, previous: str = "", extra: str = "") -> str:
    """사용자가 직접 쓴 장면 설명용: 장소·빛·시점 축을 붙이지 않는다(사용자가 적은 장소·빛과 부딪히지 않게).
    안전 규칙(실존 인물·얼굴·글자 금지)은 항상 붙인다."""
    lines: List[str] = [f"Scene (written by the user — follow it closely): {scene.strip()}"]
    if extra:
        lines.append(f"Composition: {extra}")
    if previous:
        lines.append(DIFFERENT_RULE.format(prev=previous[:200]))
    lines += [f"Style: {style}", safety]
    return "\n".join(lines)


def custom_summary(scene: str) -> str:
    return f"{scene.strip()[:140]} | {CUSTOM_TAG}"


def summary(scene: str, variation: Variation) -> str:
    """보관함·카드에 남길 한 줄 설명(다음에 다시 만들 때 같은 축을 피하는 데도 씀)."""
    return f"{scene[:140]} | {variation.setting} · {variation.light} · {variation.view}"
