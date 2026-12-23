"""쇼츠 '타이포그래픽' 모양(graphic) — 글자 자체가 그림이 되게 화면을 채운다. 추가 이미지·AI 비용 없음.

짧은 대본(shorts_script.convert_short)의 화면 문장을 목소리의 쉬는 곳에 맞춰(phrase_times) 하나씩 보여 준다.
문장마다 줄을 스스로 나눠(break_lines) 폭을 꽉 채우고, 배치는 Planner가 고른다:
- 사진이 있는 장면: full(사진 가득 + 아래 큰 글자) · tint(사진을 어둡게 깔고 화면 가득 글자) · letters(글자 속으로 사진이 보임) · top(위 사진 + 큰 번호 + 색 면)
- 사진이 없는 장면(색 면): echo(배경에 테두리 글자가 흐름) · split(화면이 두 색으로 갈라짐) · fade(같은 말이 흐려지며 되풀이) ·
  scatter(흩어진 글자가 모임) · block(강조 줄에 색 띠). '지치는'·'무거운'처럼 뜻이 분명한 낱말은 그 뜻에 맞는 것을 먼저 쓴다.
- 고정: stat(큰 숫자) · info(안내 표 전체) · cta(상담 안내)
글마다 다른 순서로 시작하게 스토리보드의 shorts_look(최근 글과 겹치지 않게 고른 번호)을 쓴다. 글자는 줄이기만 하고 잘라 내지 않는다.
"""
from __future__ import annotations

import math
import re
import subprocess
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import combinations
from typing import Any, Callable, List, Optional, Tuple

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps, ImageStat

from cards import ffmpeg_tools
from cards import shorts_typo as st
from cards.card_renderer import contrast, mix
from cards.fonts import display_font, korean_font

LAYOUT = "graphic"
W, H, P = 1080, 1920, 64
CW = W - 2 * P
BAR_Y, BAR_H = st.BAR_Y, st.BAR_H
TOP, BOTTOM = 250, BAR_Y - 40          # 큰 글자가 놓이는 자리(위는 머리줄, 아래는 진행 막대)
HEAD_Y = 144                           # 머리줄 가운데
LEAD = 0.18                            # 문장이 바뀌는 순간 첫 낱말이 이미 보이기 시작하게(빈 화면 없음)
WIPE = 0.30                            # 새 화면이 밀고 들어오는 시간
HOOK_MIN, PHRASE_MIN = 3.0, 1.4        # 첫 장면·문장 하나의 최소 시간(초)
PAD_MAX = 1.5                          # 읽을 시간이 모자랄 때 음성 뒤에 더할 수 있는 쉼(장면당)
BRIGHT = 0.42                          # 글자 속 사진(letters)이 이보다 밝으면 진한 바탕에 둔다
LOOKS = 6                              # 배치·색 순서의 가짓수(shorts_look)
LIST_TYPES = ("steps", "numbered", "checklist")


# =============================================================================
# 화면 문장과 시각
# =============================================================================
def sentences(text: str) -> List[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?。])\s+", (text or "").strip()) if s.strip()]


def phrases_of(scene) -> List[str]:
    """장면의 화면 문장. 짧은 대본이 아니면(예전 대본) 내레이션 문장을 하나씩 쓴다."""
    got = [p.strip() for p in (getattr(scene, "screen", None) or []) if st.clean(p)]
    return got or [s.rstrip(".") for s in sentences(scene.narration_script)] or [" "]


def _grams(text: str) -> set:
    t = re.sub(r"[^\w]", "", text or "")
    return {t[i:i + 2] for i in range(len(t) - 1)}


def phrase_times(narration: str, phrases: List[str], speech: float, pauses: Optional[List[float]] = None) -> List[float]:
    """화면 문장마다 나타날 시각(장면 시작 기준, 초). 내레이션의 어느 문장부터가 그 화면 문장인지 글자 겹침으로 찾고,
    글자 수에 비례한 시각을 음성에서 찾은 쉬는 곳(pauses)으로 옮긴다."""
    n = len(phrases)
    if n <= 1:
        return [0.0]
    from cards import shorts_ed
    sents = sentences(narration)
    if len(sents) < n:
        weights = [max(1, len(st.clean(p))) for p in phrases]
    else:
        sg, pg = [_grams(s) for s in sents], [_grams(p) for p in phrases]
        best, cuts = -1.0, tuple(range(1, n))
        pool = combinations(range(1, len(sents)), n - 1) if len(sents) <= 12 else [cuts]
        for c in pool:
            edges = (0,) + c + (len(sents),)
            score = sum(len(set().union(*sg[edges[i]:edges[i + 1]]) & pg[i]) / max(1, len(pg[i])) for i in range(n))
            if score > best + 1e-9:
                best, cuts = score, c
        edges = (0,) + tuple(cuts) + (len(sents),)
        weights = [sum(len(s) + 2 for s in sents[edges[i]:edges[i + 1]]) for i in range(n)]      # +2: 문장 끝 쉼
    total, at, out = float(sum(weights)), 0.0, [0.0]
    for w in weights[:-1]:
        at += w
        out.append(speech * at / total)
    if pauses:
        out = [0.0] + shorts_ed.snap_to_pauses(out[1:], pauses, tolerance=0.9, min_gap=0.6)
    return out


def min_seconds(slide_type: str, phrases: List[str], first: bool) -> float:
    if slide_type == "event_info":                    # 표는 처음부터 모두 보이므로 읽을 시간을 글자 수로
        return min(12.0, 1.5 + sum(len(p) for p in phrases) / 10.0)
    return max(HOOK_MIN if first else 2.5, PHRASE_MIN * len(phrases))


# =============================================================================
# 색 · 배치 고르기
# =============================================================================
def _ink_on(bg: str, *choices: str) -> str:
    """바탕 위에서 가장 앞선(먼저 적은) 읽히는 색. 큰 글자라 명암비 3.5 이상이면 쓴다."""
    return next((c for c in choices if contrast(c, bg) >= 3.5), max(choices, key=lambda c: contrast(c, bg)))


def palette(design) -> dict:
    """디자인 색 → 색 면 네 가지(바탕, 글자색)와 강조색."""
    c = dict(getattr(design, "colors", None) or {})
    prim, acc = c.get("primary") or "#2E6B33", c.get("accent") or "#E07A5F"
    sec, paper = c.get("secondary") or prim, c.get("background") or "#FDF8EC"
    dark = getattr(design, "variant", "") == "dark" and c.get("dark_bg")
    deep = mix(prim, "#000000", 0.4)
    if dark:
        d = c["dark_bg"]
        fields = [mix(d, sec, 0.22), prim if contrast(prim, d) > 1.15 else mix(d, sec, 0.4), d, paper]
    else:
        fields = [mix(paper, sec, 0.24), mix(acc, "#FFFFFF", 0.68), prim, paper]
    return dict(accent=acc, primary=prim, deep=deep, scrim=mix(prim, "#000000", 0.7), grad=(prim, deep), paper=paper,
                fields=[(b, _ink_on(b, prim, "#FFFFFF", deep)) for b in fields], band_ink=_ink_on(acc, "#FFFFFF", deep) if contrast("#FFFFFF", acc) < 2.8 else "#FFFFFF",
                radius=36 if (getattr(design, "radius", 0) or 0) >= 24 else 12)


COLOR_SHOTS = ("echo", "split", "fade", "block", "scatter")
_MEANING = (("fade", re.compile(r"지치|지친|피곤|피로|소진|무기력|방전|번아웃")),
            ("echo", re.compile(r"무거|무겁|가라앉|처지|쌓")),
            ("split", re.compile(r"버거|버겁|멀어|거리|부담|힘겨|비교|남들")),
            ("scatter", re.compile(r"집중|산만|복잡|어지러|불안|초조|조급|흔들|엉키|엉킨")))
_VERB_END = re.compile(r"(?:다|요|까|죠|세|며|고)[.?!,…]*$")
_WEIGHT = re.compile(r"무거|무겁|가라앉|처지|버거|버겁")
_NOT = re.compile(r"^(.*?)(?:이|가|은|는)?\s*(?:아닌|아니라)\s+\S")
_JOSA = re.compile(r"(?:으로|에서|에게|까지|부터|조차|처럼|은|는|이|가|을|를|의|에|도|로|과|와|며|고)$")
_SKIP = {"날", "것", "때", "수", "더", "한", "내", "나", "안", "마음의", "있을", "있는", "없는", "하는", "되는"}


def meaning_of(text: str) -> str:
    """문장의 뜻에 어울리는 색 면 배치(없으면 '')."""
    t = st.clean(text)
    return next((k for k, rx in _MEANING if rx.search(t)), "")


def echo_word(phrase: str) -> str:
    """배경에 흘릴 낱말 하나: 강조한 말에서 고르고, 없으면 문장에서."""
    marked = " ".join(re.findall(r"\*([^*]+)\*", phrase or ""))
    for part in (marked, st.clean(phrase)):
        words = [re.sub(r"[^\w]", "", w) for w in part.split()]
        words = [_JOSA.sub("", w) if len(w) >= 3 and not meaning_of(w) else w for w in words]
        words = [w for w in words if 2 <= len(w) <= 5 and w not in _SKIP]
        if words:
            return next((w for w in words if meaning_of(w)), max(words, key=len))
    return ""


def key_line(rows: List[Tuple[str, bool, int]], phrase: str) -> int:
    """돋보이게 할 줄: 마지막 강조 줄, 없으면 뜻이 담긴 낱말(echo_word)이 있는 줄."""
    marked = [j for j, r in enumerate(rows) if r[1]]
    word = echo_word(phrase)
    return marked[-1] if marked else next((j for j, r in enumerate(rows) if word and word in r[0]), len(rows) - 1)


def letters_word(phrase: str) -> str:
    """글자 속으로 사진을 보여 줄 마지막 낱말(1~3자, 앞에 다른 말이 있을 때만)."""
    words = st.clean(phrase).split()
    last = re.sub(r"[.!?…~]+$", "", words[-1]) if words else ""
    return last if len(words) >= 2 and not _VERB_END.search(last) and 1 <= len(last) <= 3 and re.fullmatch(r"[가-힣]+", last) else ""


@dataclass
class Shot:
    """문장 하나의 배치."""
    kind: str                          # COLOR_SHOTS | full | tint | letters | top | stat | info | cta
    field: int = 0                     # palette()["fields"]의 번호


class Planner:
    """장면 순서대로 next()를 부르면 문장마다 배치를 고른다. 바로 앞과 같은 배치·색은 피하고, look에 따라 시작 순서가 달라진다."""

    def __init__(self, look: int = 0):
        look = int(look) % LOOKS
        self.colors = [(look + i * (1 if look % 2 == 0 else 3)) % 4 for i in range(4)]
        turn = look % len(COLOR_SHOTS)
        self.shots = list(COLOR_SHOTS[turn:] + COLOR_SHOTS[:turn])
        self.photos = [("full", "letters", "tint"), ("full", "tint", "letters"), ("tint", "letters", "full")][look % 3]
        self.nc = self.np = 0
        self.last_shot, self.last_color = "", -1

    def _color(self) -> int:
        while True:
            c = self.colors[self.nc % 4]
            self.nc += 1
            if c != self.last_color:
                self.last_color = c
                return c

    def _color_shot(self, phrase: str) -> Shot:
        kind = meaning_of(phrase)
        repeats = not _VERB_END.search(st.clean(phrase))        # '않아요'·'아닙니다'·물음은 되풀이하면 뜻이 이상해진다
        if not kind or kind == self.last_shot or (kind == "fade" and not repeats):
            kind = next(k for k in self.shots if k != self.last_shot and (k != "fade" or repeats))
        if kind in self.shots:
            self.shots.remove(kind)
            self.shots.append(kind)
        self.last_shot = kind
        return Shot(kind, self._color())

    def next(self, slide_type: str, phrases: List[str], media, size: Tuple[int, int], crop: bool = False) -> List[Shot]:
        """crop: 가장자리를 잘라도 되는 사진(AI 그림 등). 직접 올린 가로 사진은 사람이 잘리지 않게 위 칸(top)에만 쓴다."""
        from cards import shorts_ed
        has = media is not None and bool(size[0] and size[1])
        fixed = {"call_to_action": "cta", "event_info": "info", "big_number": "stat"}.get(slide_type)
        if fixed:
            return [Shot(fixed, self._color() if fixed == "info" else 2)]
        if not has:
            return [self._color_shot(p) for p in phrases]
        self.last_shot = ""
        tall = crop or not shorts_ed.is_landscape(size)
        if slide_type in LIST_TYPES or not tall:
            return [Shot("top", self._color()) for _ in phrases]
        for _ in range(3):
            kind = self.photos[self.np % 3]
            self.np += 1
            if kind == "letters" and (media.kind == "video" or not crop or len(phrases) > 1 or not letters_word(phrases[0])):
                continue
            if kind == "tint" and not crop:                # 직접 올린 사진은 얼굴을 덮지 않게 아래 글자만
                continue
            return [Shot(kind, 3)] * len(phrases)
        return [Shot("full", 3)] * len(phrases)


# =============================================================================
# 큰 글자 줄
# =============================================================================
def _words(phrase: str) -> List[Tuple[str, bool]]:
    """[(낱말, 강조한 말인가)]. 낱말이 너무 많으면(직접 쓴 긴 문장) 이웃끼리 묶어 10덩이 이하로."""
    out: List[Tuple[str, bool]] = []
    for n, seg in enumerate((phrase or "").split("*")):
        glue = bool(out) and seg[:1] not in ("", " ") and not _ends_open(phrase, n)
        for i, w in enumerate(seg.split()):
            if i == 0 and glue:
                out[-1] = (out[-1][0] + w, out[-1][1] or n % 2 == 1)
            else:
                out.append((w, n % 2 == 1))
    while len(out) > 10:
        i = min(range(len(out) - 1), key=lambda k: len(out[k][0]) + len(out[k + 1][0]))
        out[i:i + 2] = [(out[i][0] + " " + out[i + 1][0], out[i][1] or out[i + 1][1])]
    return out or [(" ", False)]


def _ends_open(phrase: str, n: int) -> bool:
    """n번째 조각 앞이 띄어쓰기로 끝났는가."""
    before = "*".join(phrase.split("*")[:n])
    return not before or before[-1:].isspace()


@lru_cache(maxsize=512)
def _ink_size(text: str) -> Tuple[float, float]:
    """글자 크기 200일 때의 (폭, 높이)."""
    b = display_font(200, text).getbbox(text)
    return max(1, b[2] - b[0]), max(1, b[3] - b[1])


GAP = 0.20                             # 줄 사이(글자 크기 대비)


def break_lines(phrase: str, width: int, height: int, cap: int = 330, cap_em: int = 430, max_lines: int = 5) -> List[Tuple[str, bool, int]]:
    """[(줄, 강조 줄, 글자 크기)] — 줄마다 폭에 꽉 차게 키우고, 높이를 넘으면 모두 같은 비율로 줄인다. 화면을 가장 많이 채우는 나누기를 고른다."""
    words = _words(phrase)
    n = len(words)
    best, best_score = [], -1e9
    for lines in range(1, min(n, max_lines) + 1):
        for cut in combinations(range(1, n), lines - 1):
            edges = (0,) + cut + (n,)
            rows = []
            for a, b in zip(edges, edges[1:]):
                text = " ".join(w for w, _ in words[a:b])
                em = sum(len(w) for w, e in words[a:b] if e) * 2 > len(text)
                rows.append((text, em, min(cap_em if em else cap, 200.0 * width / _ink_size(text)[0])))
            tall = sum(_ink_size(t)[1] * s / 200 for t, _, s in rows) + GAP * sum(s for _, _, s in rows[:-1])
            k = min(1.0, height / tall)
            sizes = [s * k for _, _, s in rows]
            area = sum(_ink_size(t)[0] * s / 200 * s for (t, _, _), s in zip(rows, sizes))
            score = area / (width * height) - 0.10 * max(0.0, max(sizes) / min(sizes) - 1.9)
            score -= 0.10 * sum(1 for t, _, _ in rows[:-1] if len(t.split()[-1]) == 1)       # '할 / 일에', '안 / 되는'처럼 끊지 않는다
            score -= 0.05 * sum(1 for a in cut if words[a - 1][1] and words[a][1])           # 강조한 말은 되도록 한 줄에
            score -= 0.22 * sum(1 for t, _, _ in rows if len(re.sub(r"\W", "", t)) == 1)                # '날' 한 글자만 남는 줄
            score -= 0.22 * sum(max(0.0, 0.85 - _ink_size(t)[0] * s / 200 / width) for (t, _, _), s in zip(rows, sizes))      # 폭을 못 채우는 줄
            if min(sizes) < 90:
                score -= (90 - min(sizes)) / 60
            if score > best_score:
                best, best_score = [(t, e, max(24, int(s))) for (t, e, _), s in zip(rows, sizes)], score
    return best


class Line:
    """한 줄. 글자마다 따로 움직인다."""

    def __init__(self, text: str, size: int, ink: str, shadow: bool = False, em: bool = False):
        self.text, self.size, self.em = text, size, em
        self.font = f = display_font(size, text)
        b = f.getbbox(text)
        self.w, self.h, self.left, self.top = b[2] - b[0], b[3] - b[1], b[0], b[1]
        self.ch: List[Tuple[Image.Image, float, float]] = []
        pad = 24
        for i, c in enumerate(text):
            if c == " ":
                continue
            im = Image.new("RGBA", (int(f.getlength(c)) + 2 * pad, self.h + 2 * pad), (0, 0, 0, 0))
            if shadow:
                ImageDraw.Draw(im).text((pad, pad - b[1] + 5), c, font=f, fill=(0, 0, 0, 120))
                im = im.filter(ImageFilter.GaussianBlur(7))
            ImageDraw.Draw(im).text((pad, pad - b[1]), c, font=f, fill=st.rgb(ink) + (255,))
            self.ch.append((im, f.getlength(text[:i]) - b[0] - pad, -pad))

    def draw(self, layer: Image.Image, x: float, y: float, t: float, how: str = "up", at: float = 0.0, alpha: float = 1.0) -> None:
        """how: up(아래에서 올라옴) drop(무겁게 내려앉음) side(옆에서) scatter(흩어졌다 모임) sag(들어온 뒤 가운데가 천천히 처짐)"""
        n = len(self.ch)
        for i, (g, gx, gy) in enumerate(self.ch):
            u = t - at - min(i * 0.035, 0.3)
            if u <= 0 and how != "scatter":
                continue
            k, a, dx, dy = _out(u / 0.42), min(1.0, max(0.0, u / 0.12)), 0.0, 0.0
            if how == "up":
                dy = (1 - k) * self.h * 0.55
            elif how == "side":
                dx = -(1 - k) * 260
            elif how == "drop":
                dy = -(1 - _settle(u / 0.6)) * 330
            elif how == "scatter":
                r0, r1, q = math.sin(i * 12.9 + 1.7), math.cos(i * 7.3 + 0.4), 1 - _out((t - at - 0.2) / 1.0)
                dx, dy, a = r0 * 170 * q, r1 * 180 * q, min(1.0, max(0.0, (t - at + 0.1) / 0.15))
                if q > 0.01:
                    g = g.rotate(r0 * 34 * q, Image.BICUBIC)
            elif how == "sag":
                m = (i - (n - 1) / 2) / max(1.0, n / 2)
                dy = (1 - k) * self.h * 0.5 + _out((t - at - 0.8) / 1.6) * 34 * (1 - m * m)
            _paste(layer, g, x + gx + dx, y + gy + dy, a * alpha)


SETTLE = {"up": 0.75, "side": 0.75, "drop": 0.95, "scatter": 1.25, "sag": 2.45}      # 움직임이 끝나는 시각(시작 기준, 초)


def _out(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


def _settle(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return (x / 0.45) ** 2 if x < 0.45 else 1 - 0.05 * math.sin((x - 0.45) / 0.55 * math.pi)


def _paste(im: Image.Image, img: Image.Image, x: float, y: float, a: float = 1.0) -> None:
    """화면 밖으로 나간 부분은 빼고 얹는다."""
    if a <= 0.01:
        return
    x, y = int(round(x)), int(round(y))
    box = (max(0, -x), max(0, -y), min(img.width, im.width - x), min(img.height, im.height - y))
    if box[2] <= box[0] or box[3] <= box[1]:
        return
    img = img.crop(box)
    if a < 0.99:
        img.putalpha(img.getchannel("A").point(lambda v: int(v * a)))
    im.alpha_composite(img, (max(0, x), max(0, y)))


def outline_strip(text: str, size: int, color: str, stroke: int = 4) -> Tuple[Image.Image, int]:
    """테두리만 있는 글자를 옆으로 이어 붙인 띠와 되풀이 폭."""
    f, unit = display_font(size, text), text + "  "
    w = max(1, int(f.getlength(unit)))
    n = W // w + 3
    outer = Image.new("L", (w * n, int(size * 1.15)), 0)
    inner = outer.copy()
    for i in range(n):
        ImageDraw.Draw(outer).text((i * w, 0), unit, font=f, fill=255, stroke_width=stroke)
        ImageDraw.Draw(inner).text((i * w, 0), unit, font=f, fill=255)
    out = Image.new("RGBA", outer.size, st.rgb(color) + (0,))
    out.putalpha(ImageChops.subtract(outer, inner))
    return out, w


def _label(text: str, size: int, ink: str, width: int, shadow: bool = False, smallest: int = 34) -> Image.Image:
    """작은 한 줄. 폭에 맞춰 줄이고, 그래도 길면 줄을 바꾼다."""
    text = st.clean(text)
    while size > smallest and korean_font(size, "bold").getlength(text) > width:
        size -= 2
    return st.text_block(text, korean_font(size, "bold"), ink, width, 0, 1.12, shadow)


# =============================================================================
# 장면
# =============================================================================
@dataclass
class Spec:
    """장면 하나를 그리는 데 필요한 값."""
    slide_type: str
    phrases: List[str]
    shots: List[Shot]
    note: str = ""
    starts: List[float] = field(default_factory=lambda: [0.0])
    series: str = ""
    logo: str = ""                     # 머리줄(또는 상담 안내)의 회사 로고 경로
    phone: str = ""
    caution: str = ""                  # 상담 안내 아래 작은 안내(예: 체크리스트는 진단이 아닙니다)
    stat: str = ""
    brand: str = ""                    # 상담 안내 배경에 흘릴 회사 이름

    @property
    def box(self) -> str:
        """사진을 쓰는 방식: full(화면 전체) | top(위 칸) | ''."""
        k = self.shots[0].kind
        return "full" if k in ("full", "tint", "letters") else ("top" if k == "top" else "")

    def without_media(self, look: int = 0) -> "Spec":
        """사진을 읽지 못했을 때 쓸 글자만의 장면."""
        import dataclasses
        return dataclasses.replace(self, shots=Planner(look).next(self.slide_type, self.phrases, None, (0, 0)))


class _Drawn:
    """배치가 끝난 문장 하나: 바탕(base) + 흐르는 테두리 글자(strips) + 움직이는 층(paint) + 다 움직인 시각(end)."""

    def __init__(self, base: Optional[Image.Image], bar: Tuple[str, str], paint: Callable[[Image.Image, float], None], end: float):
        self.base, self.bar, self.paint, self.end = base, bar, paint, end
        self.strips: List[Tuple[Image.Image, int, int, int]] = []        # (띠, 되풀이 폭, y, 방향)
        self.cut: Optional[Tuple[Image.Image, int]] = None               # 글자 속 사진: (글자 모양, y)
        self.lines: List[Tuple[Line, float, float]] = []                 # 점검용: (줄, x, y)
        self.done: Optional[Image.Image] = None


class GraphicScene:
    def __init__(self, spec: Spec, pal: dict, msize: Tuple[int, int], seconds: float, animated: bool = True,
                 progress: Tuple[float, float] = (0.0, 1.0), bright: float = 0.4):
        self.s, self.pal, self.dur, self.animated, self.progress, self.bright = spec, pal, seconds, animated, progress, bright
        self.n = len(spec.phrases)
        self.is_list = spec.slide_type in LIST_TYPES
        self.box: Optional[Tuple[int, int, int, int]] = None
        if spec.box == "full":
            self.box = (0, 0, W, H)
        elif spec.box == "top":
            natural = int(W * msize[1] / max(1, msize[0])) if msize[0] else 1010
            self.box = (0, 0, W, max(700, min(1010, natural)))
        self.shots = [getattr(self, "_" + sh.kind)(i, sh) for i, sh in enumerate(spec.shots)]

    # --- 부품 ---------------------------------------------------------------
    def _lines(self, phrase: str, width: int, height: int, ink: str, shadow: bool = False, **kw) -> List[Line]:
        return [Line(t, s, ink, shadow, em) for t, em, s in break_lines(phrase, width, height, **kw)]

    @staticmethod
    def _place(lines: List[Line], y0: float, y1: float, align: float = 0.5) -> List[float]:
        """줄들의 y. 남는 자리는 줄 사이에 조금 더 주고 나머지는 위아래로(align: 위쪽 몫)."""
        tot = sum(x.h for x in lines)
        gaps = [max(24, int(GAP * a.size)) for a in lines[:-1]]
        room = y1 - y0 - tot - sum(gaps)
        if gaps and room > 0:
            extra = min(36, room / len(gaps))
            gaps = [g + extra for g in gaps]
            room -= extra * len(gaps)
        elif gaps and room < 0:
            gaps = [max(8, g + room / len(gaps)) for g in gaps]
            room = 0
        y, out = y0 + max(0, room) * align, []
        for i, ln in enumerate(lines):
            out.append(y)
            y += ln.h + (gaps[i] if i < len(gaps) else 0)
        return out

    def _head(self, layer: Image.Image, i: int, ink: str, dark: bool) -> None:
        from cards.brand import logo_image
        x, note = P, st.clean(self.s.note) or self.s.series
        if self.s.logo:
            lg = logo_image(self.s.logo, 72, plate=dark)
            if lg is not None:
                _paste(layer, lg, P, HEAD_Y - lg.height // 2)
                x += lg.width + 20
        right = 0
        if self.is_list and self.n > 1:
            text = f"{i + 1}/{self.n}"
            f = display_font(62, text)
            ImageDraw.Draw(layer).text((W - P, HEAD_Y), text, font=f, fill=st.rgb(ink) + (255,), anchor="rm")
            right = int(f.getlength(text)) + 24
        if note:
            img = _label(note, 48, ink, W - P - x - right, smallest=30)
            _paste(layer, img, x, HEAD_Y - img.height // 2 - 2)

    @staticmethod
    def _bg(color: str) -> Image.Image:
        return Image.new("RGBA", (W, H), st.rgb(color) + (255,))

    def _add_strips(self, d: _Drawn, word: str, color: str, size: int = 300, y0: int = 235) -> None:
        if not word:
            return
        strip, w = outline_strip(word, size, color)
        y, i = y0, 0
        while y < H:
            d.strips.append((strip, w, y, 1 if i % 2 else -1))
            y += int(size * 1.12)
            i += 1

    def _bars(self, bg: str) -> Tuple[str, str]:
        dark = contrast("#FFFFFF", bg) > 3
        return (self.pal["accent"] if contrast(self.pal["accent"], bg) > 1.6 else ("#FFFFFF" if dark else self.pal["primary"]),
                mix(bg, "#FFFFFF" if dark else self.pal["primary"], 0.3))

    def _simple(self, i: int, bg: str, ink: str, lines: List[Line], ys: List[float], hows: List[str], base: Optional[Image.Image] = None,
                before: Optional[Callable] = None, step: float = 0.16, dark: Optional[bool] = None) -> _Drawn:
        """줄을 차례로 보여 주는 보통 배치."""
        def paint(layer: Image.Image, t: float) -> None:
            self._head(layer, i, ink, contrast("#FFFFFF", bg) > 3 if dark is None else dark)
            if before:
                before(layer, t)
            for j, (ln, y) in enumerate(zip(lines, ys)):
                ln.draw(layer, P, y, t, hows[j], j * step)
        end = max([j * step + SETTLE[h] for j, h in enumerate(hows)] + [0.5])
        d = _Drawn(base if base is not None else self._bg(bg), self._bars(bg), paint, end)
        d.lines = [(ln, P, y) for ln, y in zip(lines, ys)]
        return d

    # --- 색 면(사진 없음) ------------------------------------------------------
    def _echo_shot(self, i: int, sh: Shot, hows: Callable[[Line], str], size: int = 300, strength: float = 0.2,
                   one: bool = False) -> _Drawn:
        bg, ink = self.pal["fields"][sh.field]
        lines = self._lines(self.s.phrases[i], CW, BOTTOM - TOP - 120, ink)
        moves = [hows(x) for x in lines]
        if one and "scatter" not in moves:                                  # 강조가 없으면 뜻이 담긴 줄 하나만 흩어졌다 모인다
            moves[key_line([(x.text, x.em, x.size) for x in lines], self.s.phrases[i])] = "scatter"
        d = self._simple(i, bg, ink, lines, self._place(lines, TOP + 60, BOTTOM - 60, 0.5), moves)
        self._add_strips(d, echo_word(self.s.phrases[i]), mix(bg, ink, strength), size)
        return d

    def _split(self, i: int, sh: Shot) -> _Drawn:
        """화면이 비스듬히 두 색으로 갈라진다. 글자가 한 줄뿐이면 echo로."""
        bg, ink = self.pal["fields"][sh.field]
        rows = break_lines(self.s.phrases[i], CW, BOTTOM - TOP - 220, max_lines=4)
        if len(rows) < 2:
            return self._echo(i, sh)
        cut = next((j for j, r in enumerate(rows) if r[1] and j), len(rows) - 1)
        other = next((f for f in ((self.pal["fields"][k]) for k in (2, 3, 0, 1)) if contrast(f[0], bg) > 2.2), self.pal["fields"][(sh.field + 2) % 4])
        up = [Line(t, s, ink, em=e) for t, e, s in rows[:cut]]
        low = [Line(t, s, other[1], em=e) for t, e, s in rows[cut:]]
        need = lambda ls: sum(x.h for x in ls) + sum(max(24, int(GAP * x.size)) for x in ls[:-1])  # noqa: E731
        mid = int(TOP + 110 + need(up) + (BOTTOM - TOP - 220 - need(up) - need(low)) * 0.5)
        ys = self._place(up, TOP + 10, mid - 100, 0.45) + self._place(low, mid + 100, BOTTOM - 20, 0.45)
        lines = up + low

        def before(layer: Image.Image, t: float) -> None:
            k = 90 * _out(t / 0.7)
            ImageDraw.Draw(layer).polygon([(0, mid + k), (W, mid - k), (W, H), (0, H)], fill=st.rgb(other[0]) + (255,))
        weigh = bool(_WEIGHT.search(st.clean(self.s.phrases[i])))
        d = self._simple(i, bg, ink, lines, ys, ["side"] * len(up) + ["drop" if weigh else "up"] * len(low), before=before)
        d.bar = self._bars(other[0])
        return d

    def _fade(self, i: int, sh: Shot) -> _Drawn:
        """마지막 줄이 아래로 갈수록 흐려지며 되풀이된다."""
        bg, ink = self.pal["fields"][sh.field]
        lines = self._lines(self.s.phrases[i], CW, 640, ink, cap=300, cap_em=300, max_lines=3)
        ys = self._place(lines, TOP + 20, TOP + 20 + 640, 0.0)
        last, y_last = lines[-1], ys[-1]
        pitch = last.h + max(36, int(last.size * 0.22))
        copies = min(7, max(0, int((H - y_last - last.h) // pitch) + 1))

        def before(layer: Image.Image, t: float) -> None:
            for j in range(1, copies + 1):
                q = _out((t - 0.45 - 0.14 * j) / 0.5)
                if q > 0:
                    for g, gx, gy in last.ch:
                        _paste(layer, g, P + gx, y_last + pitch * j + gy - (1 - q) * 60, q * 0.6 * 0.58 ** (j - 1))
        d = self._simple(i, bg, ink, lines, ys, ["up"] * len(lines), before=before)
        d.end = max(d.end, 0.95 + 0.14 * copies)
        return d

    def _scatter(self, i: int, sh: Shot) -> _Drawn:
        return self._echo_shot(i, sh, lambda ln: "scatter" if ln.em or meaning_of(ln.text) == "scatter" else "up", 400, 0.14, True)

    def _echo(self, i: int, sh: Shot) -> _Drawn:
        return self._echo_shot(i, sh, lambda ln: "sag" if _WEIGHT.search(ln.text) else "up")

    def _block(self, i: int, sh: Shot) -> _Drawn:
        """강조 줄 뒤로 화면 폭의 색 띠가 지나간다."""
        bg, ink = self.pal["fields"][sh.field]
        rows = break_lines(self.s.phrases[i], CW, BOTTOM - TOP - 200)
        em = [e for _, e, _ in rows]
        if not any(em):
            em = [j == key_line(rows, self.s.phrases[i]) for j in range(len(rows))]
        lines = [Line(t, s, self.pal["band_ink"] if em[j] else ink, em=em[j]) for j, (t, _, s) in enumerate(rows)]
        ys = self._place(lines, TOP + 50, BOTTOM - 70, 0.5)
        first, final = em.index(True), len(em) - 1 - em[::-1].index(True)
        for j in range(first, final + 1):                                   # 띠 안의 줄은 모두 띠 위 글자색
            if not em[j]:
                lines[j] = Line(rows[j][0], rows[j][2], self.pal["band_ink"])
        above = (ys[first] - ys[first - 1] - lines[first - 1].h) / 2 if first else 50
        below = (ys[final + 1] - ys[final] - lines[final].h) / 2 if final + 1 < len(ys) else 50
        y0, y1 = ys[first] - min(50, above), ys[final] + lines[final].h + min(50, below)

        def before(layer: Image.Image, t: float) -> None:
            x = int(W * _out((t + 0.05) / 0.45))
            if x > 0:
                ImageDraw.Draw(layer).rectangle([0, y0, x, y1], fill=st.rgb(self.pal["accent"]) + (255,))
        return self._simple(i, bg, ink, lines, ys, ["side" if em[j] else "up" for j in range(len(lines))], before=before)

    # --- 사진 ---------------------------------------------------------------
    def _shade(self, top_to: int, frm: int, dark: int = 238) -> Image.Image:
        im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        im.alpha_composite(st.scrim(W, top_to, self.pal["scrim"], 0, 160).transpose(Image.FLIP_TOP_BOTTOM), (0, 0))
        if frm < H:
            im.alpha_composite(st.scrim(W, H - frm, self.pal["scrim"], 0, dark), (0, frm))
        return im

    def _strike(self, i: int, lines: List[Line], ys: List[float]) -> Tuple[Callable[[Image.Image, float], None], float]:
        """'A가 아닌 B'의 A에 줄을 긋는다. (그리는 함수, 끝나는 시각). 해당하지 않으면 아무것도 하지 않는다."""
        m = _NOT.match(st.clean(self.s.phrases[i]))
        target = (m.group(1).strip() if m else "").split(" ")[-1]
        if len(target) >= 2:
            for ln, y in zip(lines, ys):
                at = ln.text.find(target)
                if at >= 0:
                    x0 = P + ln.font.getlength(ln.text[:at]) - ln.left - 8
                    w, th = ln.font.getlength(target) + 16, max(12, ln.size // 9)

                    def draw(layer: Image.Image, t: float) -> None:
                        k = _out((t - 0.8) / 0.45)
                        if k > 0:
                            ImageDraw.Draw(layer).rounded_rectangle([x0, y + ln.h / 2 - th / 2, x0 + max(th, w * k), y + ln.h / 2 + th / 2], th // 2,
                                                                    fill=st.rgb(self.pal["accent"]) + (255,))
                    return draw, 1.3
        return (lambda layer, t: None), 0.0

    def _photo_text(self, i: int, lines: List[Line], ys: List[float], shade: Image.Image, band: bool) -> _Drawn:
        strike, till = self._strike(i, lines, ys)
        last = len(lines) - 1
        hows = ["drop" if band and j == last and _WEIGHT.search(ln.text) else "up" for j, ln in enumerate(lines)]
        y0 = ys[last] - min(40, (ys[last] - ys[last - 1] - lines[last - 1].h) / 2) if band and last else 0

        def paint(layer: Image.Image, t: float) -> None:
            layer.alpha_composite(shade)
            if band:
                k = _out((t - 0.3) / 0.35)
                if k > 0:
                    ImageDraw.Draw(layer).rectangle([0, y0, int(W * k), H], fill=st.rgb(self.pal["accent"]) + (255,))
            self._head(layer, i, "#FFFFFF", True)
            for j, (ln, y) in enumerate(zip(lines, ys)):
                ln.draw(layer, P, y, t, hows[j], j * 0.16)
            strike(layer, t)
        end = max([j * 0.16 + SETTLE[h] for j, h in enumerate(hows)] + [till, 0.75])
        d = _Drawn(None, ("#FFFFFF" if band else self.pal["accent"], mix(self.pal["accent"], "#FFFFFF", 0.35) if band else "#9AA59C"), paint, end)
        d.lines = [(ln, P, y) for ln, y in zip(lines, ys)]
        return d

    def _full(self, i: int, sh: Shot) -> _Drawn:
        """사진 가득 + 아래 큰 글자. 마지막 줄이 강조한 말이면 아래쪽 색 띠 위에."""
        rows = break_lines(self.s.phrases[i], CW, 820, cap=230, cap_em=300, max_lines=4)
        band = len(rows) > 1 and rows[-1][1] and not _NOT.match(st.clean(self.s.phrases[i]))
        lines = [Line(t, s, self.pal["band_ink"] if band and j == len(rows) - 1 else "#FFFFFF", not (band and j == len(rows) - 1), e)
                 for j, (t, e, s) in enumerate(rows)]
        ys = self._place(lines, BOTTOM - 860, BOTTOM - 10, 1.0)
        return self._photo_text(i, lines, ys, self._shade(400, max(0, int(ys[0]) - 460)), band)

    def _tint(self, i: int, sh: Shot) -> _Drawn:
        """사진을 어둡게 깔고 화면 가득 큰 글자."""
        lines = self._lines(self.s.phrases[i], CW, BOTTOM - TOP - 60, "#FFFFFF", True, cap=320, cap_em=480)
        ys = self._place(lines, TOP + 20, BOTTOM - 20, 0.5)
        shade = self._bg(self.pal["deep"])
        shade.putalpha(int(255 * (0.42 + 0.22 * max(0.0, self.bright - 0.35))))
        shade.alpha_composite(self._shade(420, H - 700, 150))
        return self._photo_text(i, lines, ys, shade, False)

    def _letters(self, i: int, sh: Shot) -> _Drawn:
        """앞말은 위에, 마지막 낱말은 아주 크게 — 글자 속으로 사진이 보인다."""
        word = letters_word(self.s.phrases[i])
        words = st.clean(self.s.phrases[i]).split()
        light = next((f for f in self.pal["fields"][::-1] if contrast("#FFFFFF", f[0]) < 2), self.pal["fields"][3])
        darkf = (self.pal["deep"], "#FFFFFF")
        bg, ink = darkf if self.bright > BRIGHT else light                  # 밝은 사진은 진한 바탕, 어두운 사진은 밝은 바탕에서 글자가 읽힌다
        rest = self._lines(" ".join(words[:-1]), CW, 470, ink, cap=230, cap_em=230, max_lines=3)
        ys = self._place(rest, TOP + 10, TOP + 480, 0.0)
        top = int(ys[-1] + rest[-1].h + 64)
        size = int(200 * (W - 40) / _ink_size(word)[0])
        f = display_font(size, word)
        b = f.getbbox(word)
        m = Image.new("L", (b[2] - b[0], b[3] - b[1]), 0)
        ImageDraw.Draw(m).text((-b[0], -b[1]), word, font=f, fill=255)
        room = BOTTOM - top
        hh = min(room, int(m.height * 1.5))                                # 세로로 조금 늘려 화면을 채운다
        ww = min(W - 40, int(m.width * min(1.0, hh / max(1, m.height) * 1.15)))
        m = m.resize((ww, hh), Image.LANCZOS)
        mask = Image.new("L", (W, H), 0)
        mask.paste(m, ((W - ww) // 2, 0))
        d = self._simple(i, bg, ink, rest, ys, ["up"] * len(rest))
        d.cut, d.end = (mask, top + (room - hh) // 3), max(d.end, 1.0)
        return d

    def _top(self, i: int, sh: Shot) -> _Drawn:
        """위 사진 + (실천이면) 큰 번호, 아래 색 면에 폭을 채운 글자."""
        bg, ink = self.pal["fields"][sh.field]
        ph = self.box[3]
        num = None
        if self.is_list and self.s.slide_type != "checklist":
            size = 200
            text = str(i + 1)
            num = Line(text, int(size * min(560, ph * 0.62) / _ink_size(text)[1]), "#FFFFFF")
        lines = self._lines(self.s.phrases[i], CW, BOTTOM - ph - 100, ink, cap=250, cap_em=300, max_lines=4)
        ys = self._place(lines, ph + 60, BOTTOM, 0.45)
        shade = self._shade(400, H).crop((0, 0, W, ph))
        strike, till = self._strike(i, lines, ys)

        def paint(layer: Image.Image, t: float) -> None:
            layer.alpha_composite(shade, (0, 0))
            if num is not None:
                num.draw(layer, W - P - num.w, ph - num.h * 0.86, t, "up", 0.0)
            ImageDraw.Draw(layer).rectangle([0, ph, W, H], fill=st.rgb(bg) + (255,))
            self._head(layer, i, "#FFFFFF", True)
            for j, (ln, y) in enumerate(zip(lines, ys)):
                ln.draw(layer, P, y, t, "up", j * 0.14)
            strike(layer, t)
        d = _Drawn(None, self._bars(bg), paint, max(0.14 * len(lines) + 0.75, till))
        d.lines = [(ln, P, y) for ln, y in zip(lines, ys)]
        return d

    # --- 고정 장면 ------------------------------------------------------------
    def _stat(self, i: int, sh: Shot) -> _Drawn:
        bg, ink = self.pal["fields"][2] if contrast("#FFFFFF", self.pal["fields"][2][0]) > 3 else (self.pal["deep"], "#FFFFFF")
        value = st.clean(self.s.stat)
        size = min(620, int(200 * CW / _ink_size(value)[0]))
        num = Line(value, size, ink)
        label = "" if st.clean(self.s.phrases[0]) == st.clean(self.s.note) else self.s.phrases[0]
        note = self._lines(self.s.note, CW, 420, ink, cap=170, cap_em=170, max_lines=3) if st.clean(self.s.note) else []
        lab = self._lines(label, CW, 420, ink, cap=170, cap_em=170, max_lines=3) if label else []
        tall = lambda ls: sum(x.h for x in ls) + sum(max(24, int(GAP * x.size)) for x in ls[:-1])  # noqa: E731
        block = tall(note) + tall(lab) + num.h + 90 * (bool(note) + bool(lab))
        y = TOP + 40 + max(0, BOTTOM - TOP - 80 - block) * 0.45
        ny = self._place(note, y, y + tall(note), 0.0)
        y_num = y + (tall(note) + 90 if note else 0)
        ly = self._place(lab, y_num + num.h + 90, y_num + num.h + 90 + tall(lab), 0.0)

        def paint(layer: Image.Image, t: float) -> None:
            for j, (ln, yy) in enumerate(zip(note, ny)):
                ln.draw(layer, P, yy, t, "up", j * 0.12)
            if 0.1 < t < 1.1:
                ImageDraw.Draw(layer).text((P - num.left, y_num - num.top), st.count_up(value, st.prog(t, 0.1, 0.95)), font=num.font, fill=st.rgb(ink) + (255,))
            elif t >= 1.1:
                num.draw(layer, P, y_num, 9.0)
            for j, (ln, yy) in enumerate(zip(lab, ly)):
                ln.draw(layer, P, yy, t, "up", 0.5 + j * 0.12)
            keep, self.s.note = self.s.note, ""                             # 제목은 크게 나오므로 머리줄에는 시리즈 이름만
            self._head(layer, i, ink, True)
            self.s.note = keep
        d = _Drawn(self._bg(bg), self._bars(bg), paint, 1.7)
        d.lines = [(x, P, yy) for x, yy in list(zip(note, ny)) + [(num, y_num)] + list(zip(lab, ly))]
        self._add_strips(d, re.sub(r"[^\d]", "", value)[:4], mix(bg, ink, 0.14), 420)
        return d

    def _info(self, i: int, sh: Shot) -> _Drawn:
        """안내 표: 위 색 면에 큰 제목, 아래에 표 전체(처음부터 모두)."""
        bg, ink = self.pal["fields"][3]
        top, tink = self.pal["primary"], _ink_on(self.pal["primary"], "#FFFFFF", self.pal["paper"], "#111111")
        head = self._lines(self.s.note or "안내", CW, 330, tink, cap=190, cap_em=190, max_lines=2)
        hy = self._place(head, 240, 580, 0.0)
        edge = int(hy[-1] + head[-1].h + 64)
        for scale in (1.5, 1.35, 1.2, 1.1, 1.0, 0.9, 0.8, 0.7, 0.6, 0.5):
            y, rows = edge + 60, []
            for p in self.s.phrases:
                a, b = st.split_item(p)
                lab = _label(a, int(42 * scale), mix(ink, bg, 0.2), CW, smallest=24) if b else None
                val = st.text_block(b or a, korean_font(int(64 * scale), "bold"), ink, CW, 0, 1.14)
                h = (lab.height + 2 if lab else 0) + val.height
                rows.append((lab, val, y, h))
                y += h + int(42 * scale)
            if y <= BOTTOM + int(42 * scale):
                break
        spare = min(60, max(0, BOTTOM - y) / max(1, len(rows)))
        rows = [(a, b, y0 + spare * j, h) for j, (a, b, y0, h) in enumerate(rows)]
        self.rows = rows

        def paint(layer: Image.Image, t: float) -> None:
            d = ImageDraw.Draw(layer)
            d.rectangle([0, 0, W, edge], fill=st.rgb(top) + (255,))
            for j, (ln, yy) in enumerate(zip(head, hy)):
                ln.draw(layer, P, yy, t, "up", j * 0.12)
            for j, (lab, val, y0, h) in enumerate(rows):
                p = st.prog(t, 0.3 + 0.15 * j, 0.35)
                if j:
                    d.line([P, y0 - 20, W - P, y0 - 20], fill=st.rgb(mix(bg, ink, 0.25)) + (int(255 * p),), width=3)
                if lab:
                    _paste(layer, lab, P, y0, p)
                _paste(layer, val, P, y0 + (lab.height + 2 if lab else 0) + 20 * (1 - p), p)
            keep, self.s.note = self.s.note, ""
            self._head(layer, i, tink, contrast("#FFFFFF", top) > 3)
            self.s.note = keep
        d = _Drawn(self._bg(bg), self._bars(bg), paint, 0.75 + 0.15 * len(rows))
        d.lines = [(ln, P, yy) for ln, yy in zip(head, hy)]
        return d

    def _cta(self, i: int, sh: Shot) -> _Drawn:
        from cards.brand import logo_image
        logo = logo_image(self.s.logo, 190, plate=True) if self.s.logo else None
        lines = self._lines(self.s.phrases[0], CW, 520, "#FFFFFF", cap=230, cap_em=300, max_lines=3)
        phone = st.clean(self.s.phone)
        img = Image.new("RGBA", (CW, 290), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([0, 0, CW - 1, 289], self.pal["radius"], fill="#FFFFFF")
        main, size = phone or "네이버 예약", 134
        while display_font(size, main).getlength(main) > CW - 92:
            size -= 2
        ink = _ink_on("#FFFFFF", self.pal["primary"], self.pal["deep"], "#222222")
        d.text((48, 34), "전화 상담 문의" if phone else "상담 문의", font=korean_font(46, "bold"), fill=ink)
        d.text((46, 190), main, font=display_font(size, main), fill=ink, anchor="lm")
        small = [_label("네이버 예약으로도 문의하실 수 있어요", 52, "#FFFFFF", CW)] if phone else []
        if self.s.caution:
            small.append(st.text_block(self.s.caution, korean_font(46, "medium"), mix(self.pal["primary"], "#FFFFFF", 0.88), CW, 0, 1.22))
        lh = logo.height + 70 if logo is not None else 0
        text_h = sum(x.h for x in lines) + sum(max(24, int(GAP * x.size)) for x in lines[:-1])
        block = lh + text_h + 80 + 290 + 46 + sum(x.height + 26 for x in small)
        y0 = 210 + max(0, BOTTOM - 210 - block) * 0.42
        ys = self._place(lines, y0 + lh, y0 + lh + text_h, 0.0)
        self.box_y = int(y0 + lh + text_h + 80)
        self.small = small

        def paint(layer: Image.Image, t: float) -> None:
            if logo is not None:
                _paste(layer, logo, P, y0, st.prog(t, 0, 0.3))
            for j, (ln, y) in enumerate(zip(lines, ys)):
                ln.draw(layer, P, y, t, "up", j * 0.16)
            p = st.prog(t, 0.6, 0.4)
            _paste(layer, img, P, self.box_y + 40 * (1 - p), p)
            y = self.box_y + 290 + 46
            for j, im in enumerate(small):
                _paste(layer, im, P + 4, y, st.prog(t, 0.95 + 0.2 * j, 0.35))
                y += im.height + 26
        out = _Drawn(st.vgrad(W, H, *self.pal["grad"]).convert("RGBA"), self._bars(self.pal["primary"]), paint, 1.8)
        out.lines = [(ln, P, y) for ln, y in zip(lines, ys)]
        self._add_strips(out, self.s.brand, mix(self.pal["primary"], "#FFFFFF", 0.14), 300, 0)
        return out

    # --- 그리기 -------------------------------------------------------------
    def at(self, t: float) -> Tuple[int, float]:
        k = 0
        if len(self.shots) > 1:
            k = max(i for i, s0 in enumerate(self.s.starts[:len(self.shots)]) if s0 <= t + 1e-6 or i == 0)
        return k, t - self.s.starts[k]

    def _compose(self, k: int, tk: float, t: float, media: Optional[Image.Image]) -> Image.Image:
        d = self.shots[k]
        tt = tk + LEAD if self.animated else 99.0
        if d.done is None and tt >= d.end + 0.05:
            layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            d.paint(layer, 99.0)
            if d.base is not None and not d.strips and d.cut is None:      # 멈춘 화면은 통째로 둔다
                full = d.base.copy()
                full.alpha_composite(layer)
                layer = full
            d.done = layer
        if d.done is not None and d.base is not None and not d.strips and d.cut is None:
            return d.done.copy()
        out = d.base.copy() if d.base is not None else Image.new("RGBA", (W, H), st.rgb(self.pal["deep"]) + (255,))
        if media is not None and self.box and d.cut is None:
            out.paste(media.convert("RGB"), self.box[:2])
        for strip, w, y, way in d.strips:
            off = (t * 40 + y * 0.37) % w if self.animated else (y * 0.37) % w
            _paste(out, strip, -off if way < 0 else off - w, y)
        if d.cut is not None and media is not None:
            mask, y = d.cut
            p = _out((tt - 0.2) / 0.6)
            pic = media.convert("RGB").crop((0, y, W, H))
            if self.bright <= BRIGHT:                                        # 밝은 바탕 위에서 옅은 부분이 묻히지 않게 살짝 눌러 준다
                pic = Image.blend(pic, Image.new("RGB", pic.size, st.rgb(self.pal["deep"])), 0.16 + 0.8 * max(0.0, self.bright - 0.3))
            shape = Image.new("L", pic.size, 0)
            shape.paste(mask.crop((0, 0, W, H - y)), (0, int(260 * (1 - p))))
            if p < 0.99:
                shape = shape.point(lambda v: int(v * min(1.0, p * 2.5)))
            out.paste(pic, (0, y), shape)
        if d.done is not None:
            out.alpha_composite(d.done)
        else:
            layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            d.paint(layer, tt)
            out.alpha_composite(layer)
        return out

    def frame(self, t: float, media: Optional[Image.Image], before: Optional[Image.Image] = None) -> Image.Image:
        """장면 시작부터 t초의 화면(RGB). media: 사진 칸 크기의 그림, before: 앞 장면의 마지막 화면(밀고 들어올 때 뒤에 보임)."""
        k, tk = self.at(t)
        out = self._compose(k, tk, t, media)
        if self.animated and tk < WIPE and (k or before is not None):
            old = self._compose(k - 1, t - self.s.starts[k - 1], t, media) if k else before.convert("RGBA")
            q = _out((tk + 0.04) / (WIPE + 0.04))
            if (k + len(self.s.phrases[0])) % 2:
                c = int(H * (1 - q))
                old.paste(out.crop((0, c, W, H)), (0, c))
            else:
                c = int(W * (1 - q))
                old.paste(out.crop((c, 0, W, H)), (c, 0))
            out = old
        fill, track = self.shots[k].bar
        d = ImageDraw.Draw(out)
        g0, g1 = self.progress
        frac = g0 + (g1 - g0) * min(1.0, t / max(0.01, self.dur))
        d.rounded_rectangle([P, BAR_Y, W - P, BAR_Y + BAR_H], 4, fill=track)
        if frac > 0.005:
            d.rounded_rectangle([P, BAR_Y, P + CW * frac, BAR_Y + BAR_H], 4, fill=fill)
        return out.convert("RGB")


# =============================================================================
# 사진 움직임 · 조각 만들기
# =============================================================================
class Photo:
    """사진 한 장을 칸에 채우고 천천히 확대. 위 칸(top)에서는 문장마다 다른 곳을 비춘다."""

    def __init__(self, path: str, spec: Spec, box: Tuple[int, int, int, int], seconds: float, moving: bool):
        with Image.open(path) as im:
            self.im = ImageOps.exif_transpose(im).convert("RGB")
        self.spec, self.dur, self.moving = spec, seconds, moving
        _, _, self.w, self.h = box
        limit = 1.5 * max(self.w / self.im.width, self.h / self.im.height)
        if limit < 1:                                  # 큰 원본은 필요한 만큼만 줄여 두고 쓴다(프레임마다 빨라짐)
            self.im = self.im.resize((int(self.im.width * limit), int(self.im.height * limit)), Image.LANCZOS)

    def frame(self, t: float, k: int = 0, tk: float = 0.0) -> Image.Image:
        n = len(self.spec.shots)
        cx, cy = 0.5, 0.45
        if self.spec.box == "top" and self.moving and n > 1:
            cx = 0.15 + 0.7 * k / (n - 1)
            z = 1.22 + 0.02 * min(4.0, tk)
        else:
            z = 1.03 + (0.10 * min(1.0, t / max(0.1, self.dur)) if self.moving else 0.0)
        r = max(self.w / self.im.width, self.h / self.im.height) * z
        cw, ch = self.w / r, self.h / r
        x, y = (self.im.width - cw) * cx, (self.im.height - ch) * cy
        return self.im.resize((self.w, self.h), Image.BICUBIC, box=(x, y, x + cw, y + ch))


def brightness(media) -> float:
    """사진에서 글자가 놓이는 곳(아래 3분의 2)의 평균 밝기(0~1). 읽지 못하거나 동영상이면 0.4."""
    if media is None or media.kind != "image":
        return 0.4
    try:
        with Image.open(media.paths[0]) as im:
            im.draft("L", (200, 200))
            return ImageStat.Stat(im.convert("L").resize((64, 64)).crop((0, 21, 64, 64))).mean[0] / 255
    except OSError:
        return 0.4


def last_frame(spec: Spec, pal: dict, media, seconds: float, progress: float, moving: bool = True) -> Optional[Image.Image]:
    """앞 장면의 마지막 화면(다음 장면이 밀고 들어올 때 뒤에 보인다). 동영상 장면이면 None."""
    if media is not None and media.kind != "image":
        return None
    scene = GraphicScene(spec, pal, st.media_size(media), seconds, False, (progress, progress), brightness(media))
    k, tk = scene.at(seconds)
    pic = Photo(media.paths[0], spec, scene.box, seconds, moving).frame(seconds, k, tk) if media is not None and scene.box else None
    return scene.frame(seconds, pic)


def render_segment(out: str, spec: Spec, pal: dict, media, frames: int, *, animated: bool = True, moving: bool = True,
                   progress: Tuple[float, float] = (0.0, 1.0), fps: int = st.FPS, stop=None, before=None) -> None:
    """장면 하나 → `frames`장짜리 H.264 조각. 영상을 읽지 못하면 RuntimeError, stop()이 참이면 ffmpeg_tools.Cancelled.
    before: 앞 장면 (spec, media, 초) — 새 장면이 그 화면을 밀고 들어온다."""
    scene = GraphicScene(spec, pal, st.media_size(media), frames / fps, animated, progress, brightness(media))
    behind = None
    if before is not None and animated:
        try:
            behind = last_frame(before[0], pal, before[1], before[2], progress[0], moving)
        except Exception:  # noqa: BLE001 — 넘어가는 효과일 뿐이라 없이 만든다
            behind = None
    source, photo = None, None
    if media is not None and scene.box:
        if media.kind == "image":
            photo = Photo(media.paths[0], spec, scene.box, frames / fps, moving)
        else:
            source = st.make_source(media, scene.box[2:], frames, "zoom_in" if moving else "none", fps)
    cmd = [ffmpeg_tools.ffmpeg(), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps),
           "-i", "-", "-frames:v", str(frames), "-pix_fmt", "yuv420p", *ffmpeg_tools.h264_args("good", "veryfast"), "-r", str(fps), out]
    enc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, **ffmpeg_tools.no_window())
    try:
        for i in range(frames):
            if stop is not None and stop():
                raise ffmpeg_tools.Cancelled
            t = i / fps
            pic = photo.frame(t, *scene.at(t)) if photo is not None else (source.frame(i) if source is not None else None)
            enc.stdin.write(scene.frame(t, pic, behind).tobytes())
        enc.stdin.close()
        err = enc.stderr.read().decode("utf-8", "replace") if enc.stderr else ""
        if enc.wait() != 0:
            raise RuntimeError(f"타이포그래픽 쇼츠 장면 인코딩 실패: {err[:300]}")
    except BaseException:
        try:
            enc.kill()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        if isinstance(source, st.VideoSource):
            source.close()


def still_png(path: str, spec: Spec, pal: dict, media, seconds: float) -> str:
    """장면이 끝날 무렵의 화면 한 장(음성·인코딩 없음). 동영상은 그 장면이 시작하는 곳의 정지 화면으로."""
    from cards.shorts_ed import SceneMedia
    if media is not None and media.kind == "video":
        raw = ffmpeg_tools.extract_frame(media.paths[0], media.clip_start or 0.0)
        media = None
        if raw:
            with open(path + ".src.png", "wb") as f:
                f.write(raw)
            media = SceneMedia("image", [path + ".src.png"])
    if media is None and spec.box:
        spec = spec.without_media()
    last_frame(spec, pal, media, max(seconds, (spec.starts or [0.0])[-1] + 0.1), 1.0).save(path)
    return path


def caution_of(slide: Any) -> str:
    """상담 안내 카드 본문의 '진단이 아닙니다' 안내 문장(있으면 짧은 쇼츠에서도 작게 보여 준다)."""
    return next((x for x in st.join_broken_lines(getattr(slide, "body_content", "") or "") if "진단" in x), "")
