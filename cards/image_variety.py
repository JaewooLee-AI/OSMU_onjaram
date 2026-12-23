"""AI 이미지가 매번 비슷해지지 않게 하는 '장면 변화 축'과 '그림 느낌'(스타일·색감).

무엇을 그릴지(장면)는 cards/image_planner.py가 글 내용으로 정하고, 여기서는 어떤 느낌으로 그릴지(`Look`)를 고릅니다.
아래 장소·빛·시점 축은 기획을 하지 못했을 때만 쓰는 예비 수단입니다.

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
import re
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
        parts = (("Setting", self.setting), ("Light", self.light), ("Camera", self.view))
        return " ".join(f"{k}: {v}." for k, v in parts if v)

    def label(self) -> str:
        return " · ".join(v for v in (self.setting, self.light, self.view) if v)


# 장면 문장에 이미 장소·빛이 적혀 있으면 자동 축을 붙이지 않는다(실제 사례: '머그잔과 목화솜' + 시장 통로 → 시장 바닥의 머그잔,
# '소파가 놓인 실내' + 골목). 소품도 놓일 곳이 정해진 셈이라 장소로 본다.
_PLACE_WORDS = re.compile(
    r"실내|실외|야외|방 ?안|거실|창가|창밖|창틀|창문|테이블|식탁|책상|선반|소파|의자|벤치|골목|거리|길가|산책로|숲|공원|강가|강변|바닷가|바다|"
    r"해변|들판|언덕|마당|정원|옥상|도서관|상담실|교실|강당|시장|정류장|카페|부엌|주방|머그|찻잔|책과|화분|"
    r"\b(?:room|indoors?|outdoors?|window|table|desk|shelf|sofa|couch|chair|bench|street|alley|path|trail|forest|park|river\w*|"
    r"sea|seaside|seashore|beach|shore|field|hill|garden|rooftop|library|kitchen|cafe|market|station|bus stop|bridge|lake|mountain|classroom|hall)\b", re.I)
_LIGHT_WORDS = re.compile(
    r"아침|새벽|오전|한낮|오후|저녁|노을|해 ?질|해돋이|일출|일몰|밤|햇살|햇볕|햇빛|조명|불빛|가로등|안개|그림자|"
    r"\b(?:morning|dawn|noon|midday|afternoon|evening|sunset|sunrise|dusk|night|sunlight|sunlit|lamp\w*|lights?|streetlights?|mist\w*|fog\w*)\b", re.I)


def fit(scene: str, variation: Variation, keep_light: bool = True) -> Variation:
    """장면 문장과 부딪히는 축을 뺀다. 색감(`Look`)을 따로 정했으면 빛도 색감에 맡긴다(`keep_light=False`)."""
    return Variation("" if _PLACE_WORDS.search(scene or "") else variation.setting,
                     variation.light if keep_light and not _LIGHT_WORDS.search(scene or "") else "",
                     variation.view)


# --- 그림 느낌(스타일 + 색감) -----------------------------------------------------

STYLES = {
    "documentary": ("다큐 사진", "photo", "Candid documentary photograph of everyday life in Korea, natural unposed moment, "
                                       "true-to-life colors, real textures, not a staged interior catalog shot."),
    "film": ("필름 사진", "photo", "35mm film photograph taken in present-day Korea, visible fine grain, slightly faded tones, spontaneous framing."),
    "bright": ("맑은 사진", "photo", "Bright airy photograph taken in present-day Korea, high-key daylight, crisp clean colors, open space."),
    "watercolor": ("수채화", "illust", "Loose watercolor painting on textured paper, visible brush strokes and pigment blooms, soft edges."),
    "paper": ("종이 공예", "illust", "Layered cut-paper craft illustration, visible paper texture, soft drop shadows between layers."),
    "flat": ("플랫 일러스트", "illust", "Modern flat editorial illustration, simple bold shapes, limited colors, subtle grain, generous negative space."),
    "pencil": ("색연필 그림", "illust", "Hand-drawn colored pencil illustration, gentle hatching, picture-book warmth."),
    "print": ("판화 느낌", "illust", "Risograph-style print illustration, two or three overlapping ink colors, grainy texture, bold composition."),
}
FAMILIES = {"photo": "사진 느낌만", "illust": "일러스트만"}
AUTO = "auto"
PALETTES = {
    "맑은 파랑": "clear sky blue and white with a touch of lemon yellow",
    "싱그러운 초록": "fresh leaf greens with soft white",
    "노을": "sunset coral, peach and lavender",
    "겨울빛": "cool winter blue-grey and snow white",
    "봄꽃": "blossom pink, pale mint and ivory",
    "밤 불빛": "deep navy night with small golden lights",
    "선명한 포인트": "quiet light grey with one vivid accent color",
    "햇살": "honey yellow and terracotta with bright highlights",
}
CHOICE_KEY = "image_look"      # app_state — 마지막에 고른 '그림 느낌'(다음 창의 처음 값)
# 사용자가 직접 쓴 설명에 그림 방식이 있으면 그 말을 따른다(고정 스타일 문장과 부딪히지 않게).
_STYLE_WORDS = re.compile(r"수채화|유화|일러스트|삽화|만화|판화|색연필|종이 ?공예|그림체|그림으로|사진|동양화|수묵|"
                          r"\b(?:watercolou?r|illustration|painting|drawing|photo\w*|sketch|cartoon|paper[- ]?cut)\b", re.I)


def names_style(text: str) -> bool:
    """사용자가 쓴 설명에 그림 방식(수채화·사진 등)이 적혀 있는지."""
    return bool(_STYLE_WORDS.search(text or ""))


@dataclass(frozen=True)
class Look:
    style: str      # STYLES의 키
    palette: str    # PALETTES의 키

    @property
    def label(self) -> str:
        return f"{STYLES[self.style][0]} · {self.palette}"

    def prompt(self, own_scene: str = "") -> str:
        if own_scene and _STYLE_WORDS.search(own_scene):
            return "Follow the medium, style and colors described in the scene."
        color = f"Color palette: {PALETTES[self.palette]}."
        if own_scene:
            color = f"Unless the scene says otherwise, color palette: {PALETTES[self.palette]}."
        if STYLES[self.style][1] == "photo":      # 사진은 색감을 억지로 입히면 언 호수가 사막처럼 보인다(2026-12-22 실제 그림)
            color += " Let these colors come from the subject, light and weather; keep snow, ice, water, sky and skin in believable natural colors."
        return f"{STYLES[self.style][2]} {color}"


def look_choices() -> List[tuple]:
    """화면 드롭다운 [(키, 이름)]."""
    return [(AUTO, "자동 (사진·일러스트를 번갈아)")] + [(k, v) for k, v in FAMILIES.items()] + [
        (k, f"{'사진' if fam == 'photo' else '일러스트'} — {name}") for k, (name, fam, _p) in STYLES.items()]


def valid_choice(value: Optional[str]) -> str:
    return value if value in STYLES or value in FAMILIES else AUTO


def saved_choice() -> str:
    from core import repo
    return valid_choice((repo.get_app_state(CHOICE_KEY) or {}).get("value"))


def save_choice(value: str) -> None:
    from core import repo
    repo.set_app_state(CHOICE_KEY, {"value": valid_choice(value)})


def style_in(description: str) -> Optional[str]:
    """그림 설명(`summary`)에 남긴 스타일 키. 예전 그림처럼 표시가 없으면 None."""
    tail = (description or "").rsplit(" | ", 1)[-1]
    return next((k for k, (name, _f, _p) in STYLES.items() if tail.startswith(name + " · ")), None)


def look_in(description: str) -> Optional["Look"]:
    """그림 설명에 남긴 느낌(스타일+색감). 표시가 없으면 None."""
    style = style_in(description)
    tail = (description or "").rsplit(" | ", 1)[-1]
    palette = next((p for p in PALETTES if tail.endswith(" · " + p)), None)
    return Look(style, palette) if style and palette else None


def pick_style(choice: str, recent: Sequence[str], rng: random.Random) -> str:
    """이번 글·카드 묶음의 스타일 하나. 자동이면 직전과 사진↔일러스트를 번갈고, 최근에 쓴 스타일은 피한다."""
    choice = valid_choice(choice)
    if choice in STYLES:
        return choice
    used = [style_in(r) for r in recent]
    family = choice
    if choice == AUTO:
        # 느낌 표시가 없는 예전 AI 그림은 모두 사진이었다.
        last = (STYLES[used[0]][1] if used[0] else "photo") if used else rng.choice(("photo", "illust"))
        family = "illust" if last == "photo" else "photo"
    pool = [k for k, v in STYLES.items() if v[1] == family]
    return rng.choice([k for k in pool if k not in used] or [k for k in pool if k != (used[0] if used else None)])


def pick_palettes(n: int, recent: Sequence[str], rng: random.Random) -> List[str]:
    """서로 다른 색감 n개(가장 최근 그림들의 색감은 뒤로)."""
    text = " ".join((r or "").rsplit(" | ", 1)[-1] for r in list(recent)[:4])
    names = list(PALETTES)
    rng.shuffle(names)
    names.sort(key=lambda p: p in text)
    return [names[i % len(names)] for i in range(n)]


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


def compose(scene: str, variation: Optional[Variation], style: str, safety: str, previous: str = "",
            extra: str = "") -> str:
    """장면 + 변화 축(기획한 장면이면 None) + 스타일 + 안전 규칙. `previous`가 있으면 그 그림과 다르게 만들라고 덧붙인다."""
    lines: List[str] = [f"Scene: {scene}"]
    if variation is not None and variation.line():
        lines.append(variation.line())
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


def custom_summary(scene: str, look: Optional[Look] = None) -> str:
    keep_look = look is not None and not _STYLE_WORDS.search(scene)
    return " | ".join([scene.strip()[:140], CUSTOM_TAG] + ([look.label] if keep_look else []))


def summary(scene: str, variation: Optional[Variation] = None, look: Optional[Look] = None) -> str:
    """보관함·카드에 남길 한 줄 설명(다음에 만들 때 같은 장면·축·느낌을 피하는 데도 씀)."""
    parts = [scene.strip()[:140], variation.label() if variation is not None else "", look.label if look is not None else ""]
    return " | ".join(p for p in parts if p)
