"""Google(Gemini) 모델·가격 자동 불러오기 — '간편 설정'용.

사용자는 Google API 키만 넣으면 됩니다. 이 모듈이
1) 키로 쓸 수 있는 모델 목록을 조회하고(`list_available`, Gemini models.list),
2) 공식 가격 페이지(`PRICING_URL`, 로그인 없이 마크다운으로 내려옴)를 읽어 모델별 단가를 뽑고(`parse_pricing`),
3) 기능(슬롯)마다 추천 모델을 고르고(`recommend`),
4) 사용자가 [적용]을 누르면 모델·단가·슬롯을 저장합니다(`apply`).

원칙
- 모델 이름은 코드에 박지 않습니다. 추천은 '정식(미리보기 아님) 최신 Flash' 같은 **규칙**으로만 고릅니다.
- 가격표를 읽지 못한 값은 지어내지 않고 비워 둡니다('단가 미등록'). 금액은 참고용 예상치입니다.
- 가격표에 날짜가 붙은 변경(예: "$0.75 through December 31, 2026. $1.50 starting January 1, 2027.")은
  오늘 기준 단가를 저장하고, 앞으로의 변경은 모델 옵션 `price_schedule`에 넣어 두었다가 그날이 되면
  `apply_due_prices`가 바꿉니다(앱 시작·모델 탭을 열 때 호출).
- 단가는 'Standard' 탭의 유료(Paid Tier) 칸, 구간이 나뉘면 첫 구간(짧은 프롬프트·글자 입력)을 씁니다.
  이미지 모델은 1K 이미지 1장당 가격(앱이 1K로 요청)과 '글자·추론 출력' 100만 토큰당 가격을 씁니다.
"""
from __future__ import annotations

import datetime as _dt
import html
import re
import urllib.request
from typing import Any, Callable, Dict, List, Optional

# 공식 가격표. 2026-12 무렵 ai.google.dev 주소가 이 주소로 영구 이동(301)했다. 예전 주소는 이동 안내가 남아 있는 동안의
# 예비로만 둔다(새 주소가 안 열릴 때 차례로 시도).
PRICING_URL = "https://aistudio.google.com/docs/pricing"
LEGACY_PRICING_URLS = ("https://ai.google.dev/gemini-api/docs/pricing",)
STATE_KEY = "google_catalog"
# 마지막으로 '정상으로 읽은' 가격표의 요약 — 다음에 읽은 값이 이상한지(모델 수 급감·단가 급변·2K 단가 사라짐) 견주는 기준.
SNAPSHOT_KEY = "google_pricing_snapshot"
DRIFT_RATIO = 3.0            # 단가가 예전의 3배 넘게 오르거나 1/3 밑으로 내리면 잘못 읽은 것으로 본다
MIN_MODEL_SHARE = 0.5        # 읽은 모델 수가 예전의 절반 밑이면 표가 깨진 것으로 본다
_PRICE_KEYS = ("input", "output", "per_image", "per_image_2k", "per_second")

_MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november",
     "december"], 1)}
_DATE = r"([A-Z][a-z]+ \d{1,2}, \d{4})"
_SECTION_RE = re.compile(r"^## (.+?)\s*(?:\{% id=\"[^\"]*\" %\}|\{#[^}]+\})\s*$", re.M)
_ID_RE = re.compile(r"\*\[`([a-z0-9][a-z0-9.\-]*)`\]")
_PRICE_RE = re.compile(r"\$([0-9]+(?:\.[0-9]+)?)")
_IMAGE_ANY_RE = re.compile(r"\$([0-9]+(?:\.[0-9]+)?) per image")
# 영상 모델(Omni): 출력 칸 "$12.00 (video)*" + 각주 "5,792 tokens per second of 720p video … $0.023/s for 360p at 1,931 tokens/s …"
_VIDEO_OUT_RE = re.compile(r"\$([0-9]+(?:\.[0-9]+)?)\s*\(video\)")
_VIDEO_720_RE = re.compile(r"([\d,]+) tokens per second of 720p")
_VIDEO_RES_RE = re.compile(r"for (\d{3,4}p|4K)[^;)]*? at ([\d,]+) tokens/s")
VIDEO_RESOLUTIONS = ("360p", "720p", "1080p")      # 앱에서 고를 수 있는 영상 해상도(4K는 쇼츠에 필요 없음)
_SHUTDOWN_RE = re.compile(
    r"deprecated\]?(?:\([^)]*\))?(?:\s|>)+and(?:\s|>)+will(?:\s|>)+be(?:\s|>)+shut(?:\s|>)+down(?:\s|>)+on(?:\s|>)+" + _DATE,
    re.S,
)
_IMAGE_1K_RE = re.compile(r"\$([0-9]+(?:\.[0-9]+)?) per (?:[0-9.]+K/)*1K(?:/[0-9.]+K)*(?: resolution)? image")
# 설정에서 2K를 고르면 쓰는 단가("$0.101 per 2K image", "$0.134 per 1K/2K image"). 없으면 2K는 '단가 미등록'.
_IMAGE_2K_RE = re.compile(r"\$([0-9]+(?:\.[0-9]+)?) per (?:[0-9.]+K/)*2K(?:/[0-9.]+K)*(?: resolution)? image")


# --- 가격표 읽기 --------------------------------------------------------------

def fetch_pricing_text(opener: Optional[Callable[[str], str]] = None, timeout: int = 20) -> str:
    if opener is not None:
        return opener(PRICING_URL)
    last_exc: Optional[Exception] = None
    for url in (PRICING_URL,) + LEGACY_PRICING_URLS:
        req = urllib.request.Request(url, headers={"User-Agent": "OSMU-Onjaram/1.0", "Accept": "text/markdown"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 — 고정된 공식 주소
                return resp.read().decode("utf-8", "replace")
        except Exception as exc:  # noqa: BLE001 — 다음 주소로
            last_exc = exc
    raise last_exc or RuntimeError("가격표 주소가 없습니다.")


def _date(text: str) -> Optional[_dt.date]:
    m = re.match(r"([A-Za-z]+) (\d{1,2}), (\d{4})", text.strip())
    if not m or m.group(1).lower() not in _MONTHS:
        return None
    return _dt.date(int(m.group(3)), _MONTHS[m.group(1).lower()], int(m.group(2)))


def _rows(table: str) -> List[List[str]]:
    """HTML <table> 또는 마크다운 Markdoc 표(`* 칸` / `---`)를 [기능, 무료, 유료] 줄 목록으로."""
    if "<tr" in (table or "").lower():
        rows = []
        for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table, re.S | re.I):
            cells = [
                html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
                for c in re.findall(r"<t[hd]\b[^>]*>(.*?)</t[hd]>", tr, re.S | re.I)
            ]
            if cells:
                rows.append(cells)
        return rows
    rows = []
    for chunk in re.split(r"^\s*---\s*$", table, flags=re.M):
        cells: List[str] = []
        for line in chunk.splitlines():
            s = line.strip()
            if not s or s.startswith("{%"):
                continue
            if s.startswith("* "):
                cells.append(s[2:].strip())
            elif cells:
                cells[-1] += "\n" + s
        if cells:
            rows.append(cells)
    return rows


def _segments(cell: str) -> List[Dict[str, Any]]:
    """유료 칸 한 개 → [{"value", "from", "until", "text"}]. 줄마다 가격 하나(+조건)."""
    out = []
    for line in re.split(r"\n|(?<=\.)\s{2,}", cell):
        line = re.sub(r"\{%.*?%\}", "", line).strip()
        if not line or line.lower().startswith("equivalent to") or "per hour" in line:
            continue
        m = _PRICE_RE.search(line)
        if not m:
            continue
        until = re.search(r"through " + _DATE, line)
        start = re.search(r"starting " + _DATE, line)
        out.append({"value": float(m.group(1)), "until": _date(until.group(1)) if until else None,
                    "from": _date(start.group(1)) if start else None, "text": line})
    return out


def _pick(segs: List[Dict[str, Any]], today: _dt.date) -> Optional[float]:
    for s in segs:
        if (s["from"] is None or s["from"] <= today) and (s["until"] is None or today <= s["until"]):
            return s["value"]
    return None


def _future(segs: List[Dict[str, Any]], today: _dt.date) -> Dict[_dt.date, float]:
    out: Dict[_dt.date, float] = {}
    for s in segs:
        if s["from"] and s["from"] > today and s["from"] not in out:
            out[s["from"]] = s["value"]
    return out


def _standard_table(body: str) -> str:
    m = re.search(r'\{% tab title="Standard" %\}(.*?)\{% /tab %\}', body, re.S)
    if m:
        return m.group(1)
    m = re.search(r"\{% table %\}(.*?)\{% /table %\}", body, re.S)
    if m:
        return m.group(1)
    m = re.search(r"(?:^|\n)Standard\s*(<table\b.*?</table>)", body, re.S)
    if m:
        return m.group(1)
    m = re.search(r"(<table\b.*?</table>)", body, re.S)
    return m.group(1) if m else ""


def parse_pricing(text: str, today: Optional[_dt.date] = None) -> Dict[str, Dict[str, Any]]:
    """가격 페이지 마크다운 → {model_id: {"name", "input", "output", "cache", "per_image", "schedule": [...]}}.
    값을 못 읽은 칸은 None. `schedule`은 오늘 이후 바뀌는 단가 [{"from": "YYYY-MM-DD", "input": …}]."""
    today = today or _dt.date.today()
    heads = list(_SECTION_RE.finditer(text or ""))
    result: Dict[str, Dict[str, Any]] = {}
    for i, h in enumerate(heads):
        body = text[h.end(): heads[i + 1].start() if i + 1 < len(heads) else len(text)]
        header = re.split(r"\{% hr /%\}|<table\b", body, maxsplit=1)[0]
        ids = _ID_RE.findall(header)
        if not ids:
            continue
        name = re.sub(r"\s*🍌", "", h.group(1)).strip()
        entry: Dict[str, Any] = {"name": name, "input": None, "output": None, "cache": None, "per_image": None, "per_image_2k": None,
                                 "shutdown": None}
        shut = _SHUTDOWN_RE.search(re.sub(r"\s+", " ", body[:3000]))
        if shut and _date(shut.group(1)):
            entry["shutdown"] = _date(shut.group(1)).isoformat()
        changes: Dict[_dt.date, Dict[str, float]] = {}
        for cells in _rows(_standard_table(body)):
            if len(cells) < 3:
                continue
            feature, paid = cells[0].lower(), cells[2]
            key = ("input" if feature.startswith("input price") else
                   "output" if feature.startswith("output price") else
                   "cache" if feature.startswith("context caching") else None)
            if key is None:
                continue
            segs = _segments(paid)
            entry[key] = _pick(segs, today)
            for d, v in _future(segs, today).items():
                changes.setdefault(d, {})[key] = v
            if key == "output":
                img = _IMAGE_1K_RE.search(paid) or _IMAGE_ANY_RE.search(paid)
                img2 = _IMAGE_2K_RE.search(paid)
                if img2:
                    entry["per_image_2k"] = float(img2.group(1))
                if img:
                    entry["per_image"] = float(img.group(1))
                    # 이미지 모델: 출력 칸 첫 줄 "$3 (text and thinking)"이 글자·추론 출력 단가
                    text_seg = next((s for s in segs if "text" in s["text"].lower()), None)
                    entry["output"] = text_seg["value"] if text_seg else None
        entry.update(_video_prices(body))
        entry["schedule"] = [{"from": d.isoformat(), **v} for d, v in sorted(changes.items())]
        for mid in ids:
            result.setdefault(mid, dict(entry))
    return result


def _video_prices(body: str) -> Dict[str, Any]:
    """영상 모델 단가: 출력 '(video)' 100만 토큰당 단가 × 각주의 해상도별 초당 토큰 → 1초 단가.
    {"per_second": 720p 1초 단가, "per_second_res": {"360p": …, "720p": …, "1080p": …}}. 못 읽으면 빈 dict(값을 지어내지 않음)."""
    flat = re.sub(r"\s+", " ", body)
    out = _VIDEO_OUT_RE.search(flat)
    if not out:
        return {}
    per_m = float(out.group(1))
    tokens: Dict[str, int] = {}
    m720 = _VIDEO_720_RE.search(flat)
    if m720:
        tokens["720p"] = int(m720.group(1).replace(",", ""))
    for res, tok in _VIDEO_RES_RE.findall(flat):
        tokens.setdefault(res, int(tok.replace(",", "")))
    res_prices = {r: round(per_m * tokens[r] / 1e6, 4) for r in VIDEO_RESOLUTIONS if r in tokens}
    if "720p" not in res_prices:
        return {}
    return {"per_second": res_prices["720p"], "per_second_res": res_prices}


# --- 쓸 수 있는 모델 목록 -------------------------------------------------------

def list_available(api_key: str) -> List[str]:
    """이 키로 호출할 수 있는 Gemini 모델 ID 목록(`models/` 접두사 없이)."""
    from ai_workers.multi_llm_router import google_client

    client = google_client(api_key)
    out = []
    for m in client.models.list(config={"page_size": 1000}):
        name = (getattr(m, "name", "") or "").split("/", 1)[-1]
        if name:
            out.append(name)
    return out


# --- 추천 규칙 ----------------------------------------------------------------

# 슬롯 → 이름 규칙(앞에서부터 우선). 정식 버전이 있으면 미리보기(preview)는 고르지 않습니다.
# 블로그·사진 분석 슬롯은 비워 두면 기본 글쓰기 모델을 따르므로 추천하지 않습니다. 영상은 Omni(쇼츠 표지 AI 영상, cards/ai_video.py).
RULES = {
    "text": [r"^gemini-[\d.]+-flash$", r"^gemini-[\d.]+-flash-lite$"],
    # 고급 글쓰기(글마다 고르는 '글 품질 — 고급', ai_workers/write_quality.py): 가장 깊이 추론하는 모델 → Pro.
    # 규칙에 맞는 모델이 없으면 추천하지 않고 비워 둡니다(비우면 블로그 글 모델을 씀).
    "text_premium": [r"^gemini-[\d.]+-carbon$", r"^gemini-[\d.]+-pro$"],
    "image": [
        r"^gemini-nano-banana-[\d.]+$",
        r"^gemini-[\d.]+-flash-image$",
        r"^gemini-[\d.]+-flash-lite-image$",
        r"^gemini-[\d.]+-pro-image$",
    ],
    "tts": [r"^gemini-[\d.]+-flash-tts$", r"^gemini-[\d.]+-flash-lite-tts$"],
    "video": [r"^gemini-omni-[\d.]+-flash$"],
}
SLOT_NEEDS = {"text": "text", "text_premium": "text", "image": "image", "tts": "tts", "video": "video"}
# 규칙에 맞는 모델이 없으면 추천하지 않는 슬롯(비워 두는 것이 정상인 선택 기능).
OPTIONAL_SLOTS = ("text_premium",)
_EXCLUDE = (
    "live", "transcribe", "translate", "embedding", "robotics",
    "native-audio", "omni", "lyria", "gemma", "genie", "decision",
)


def _is_image_model(model_id: str) -> bool:
    return "image" in model_id or "nano-banana" in model_id


def _version(model_id: str) -> tuple:
    m = re.search(r"(?:gemini-nano-banana-|gemini-omni-|gemini-)([\d.]+)", model_id)
    return tuple(int(x) for x in m.group(1).split(".") if x.isdigit()) if m else ()


def candidates(
    slot: str,
    priced: Dict[str, Dict[str, Any]],
    available: Optional[List[str]],
    *,
    include_unpriced: bool = False,
    prefer_latest_preview: bool = False,
    prefer_pro: bool = False,
) -> List[str]:
    """그 슬롯에 고를 수 있는 모델(가격표에 있고, 키로 쓸 수 있는 것). 추천 순서대로."""
    pool = [m for m in priced if not any(x in m for x in _EXCLUDE) and not priced[m].get("shutdown")]
    need = SLOT_NEEDS[slot]
    if need == "video":
        pool = [m for m in priced if "omni" in m and not priced[m].get("shutdown")]
    elif need == "image":
        pool = [m for m in pool if priced[m].get("per_image") is not None or _is_image_model(m)]
        if include_unpriced and available:
            for m in available:
                if _is_image_model(m) and not any(x in m for x in _EXCLUDE) and m not in priced and m not in pool:
                    pool.append(m)
    elif need == "tts":
        pool = [m for m in pool if m.endswith("-tts")]
    else:
        pool = [m for m in pool if not _is_image_model(m) and not m.endswith("-tts")]
    if available is not None:
        # 키의 모델 목록(models.list)에 그 용도 모델이 하나도 안 나오는 경우가 있다(특히 음성 TTS 모델 — 목록에서 빠져도
        # 호출은 되는 계정이 있음). 그때는 슬롯을 조용히 비우지 않고 가격표의 후보를 그대로 보여 준다(화면에 '목록에 없음' 표시).
        avail = set(available)
        listed = [m for m in pool if m in avail]
        pool = listed or pool
    rules = list(RULES[slot])
    if prefer_pro and slot == "image":
        rules = [
            r"^gemini-nano-banana-[\d.]+$",
            r"^gemini-[\d.]+-pro-image$",
            r"^gemini-[\d.]+-flash-image$",
            r"^gemini-[\d.]+-flash-lite-image$",
        ]
    ranked: List[str] = []
    if prefer_latest_preview:
        for rule in rules:
            hits = [m for m in pool if re.match(rule, m.replace("-preview", ""))]
            for m in sorted(hits, key=lambda x: (_version(x), 0 if "preview" in x else 1), reverse=True):
                if m not in ranked:
                    ranked.append(m)
    else:
        for preview_ok in (False, True):
            for rule in rules:
                hits = [m for m in pool if re.match(rule, m.replace("-preview", "")) and (preview_ok or "preview" not in m)]
                for m in sorted(hits, key=_version, reverse=True):
                    if m not in ranked:
                        ranked.append(m)
    ranked += sorted([m for m in pool if m not in ranked], key=_version, reverse=True)
    return ranked


def _matches_rule(slot: str, model_id: Optional[str]) -> bool:
    return bool(model_id) and any(re.match(r, model_id.replace("-preview", "")) for r in RULES[slot])


def recommend(
    priced: Dict[str, Dict[str, Any]],
    available: Optional[List[str]],
    *,
    include_unpriced: bool = False,
    prefer_latest_preview: bool = False,
    prefer_pro: bool = False,
) -> Dict[str, Optional[str]]:
    out = {
        slot: (
            candidates(
                slot,
                priced,
                available,
                include_unpriced=include_unpriced if slot == "image" else False,
                prefer_latest_preview=prefer_latest_preview if slot == "image" else False,
                prefer_pro=prefer_pro if slot == "image" else False,
            )
            or [None]
        )[0]
        for slot in RULES
    }
    for slot in OPTIONAL_SLOTS:
        if not _matches_rule(slot, out.get(slot)):
            out[slot] = None
    return out


def image_model_badge(model_id: str, priced: Dict[str, Dict[str, Any]]) -> str:
    """이미지 모델의 성향·상태 요약 배지 문구를 돌려줍니다."""
    parts: List[str] = []
    if "nano-banana" in model_id:
        parts.append("나노바나나")
    if "pro-image" in model_id:
        parts.append("고화질 Pro")
    elif "flash-image" in model_id:
        parts.append("고속 Flash")
    if "preview" in model_id:
        parts.append("프리뷰")
    if model_id not in priced:
        parts.append("신규 감지 · 단가 미등록")
    return " · ".join(parts)


# --- 형식 점검 ----------------------------------------------------------------

FORMAT_MESSAGE = ("⚠️ Google 가격표 형식이 바뀌어 단가를 제대로 읽지 못했습니다. "
                  "아래 '⚙️ 고급 설정'에서 직접 입력하시거나 관리자에게 문의하세요.")


def _complete(slot: str, p: Optional[Dict[str, Any]]) -> bool:
    if not p or p.get("input") is None:
        return False
    if SLOT_NEEDS[slot] == "video":
        return p.get("per_second") is not None
    return p.get("per_image") is not None if SLOT_NEEDS[slot] == "image" else p.get("output") is not None


_LOAD = object()


def format_problems(priced: Dict[str, Dict[str, Any]], available: Optional[List[str]] = None,
                    previous: Any = _LOAD) -> List[str]:
    """가격표를 제대로 읽었는지 점검합니다. 빈 목록이면 정상.
    모델을 하나도 못 읽었거나, 기능마다 단가가 온전히 읽힌 후보가 하나도 없으면 형식이 바뀐 것으로 봅니다.
    `previous`(지난번 정상 요약, 기본은 이 PC에 저장된 것)와 견주어 모델 수 급감·단가 급변·2K 단가 사라짐도 문제로 봅니다."""
    if not priced:
        return ["가격표에서 모델을 하나도 찾지 못했습니다."]
    problems = []
    for slot in RULES:
        if slot in OPTIONAL_SLOTS:
            continue
        cands = candidates(slot, priced, available)
        if cands and not any(_complete(slot, priced.get(m)) for m in cands[:3]):
            problems.append(f"{SLOT_NEEDS[slot]} 모델의 단가를 읽지 못했습니다.")
    prev = last_snapshot() if previous is _LOAD else previous
    problems += [msg for _, msg in drift_problems(priced, prev)]
    return problems


def snapshot(priced: Dict[str, Dict[str, Any]], today: Optional[_dt.date] = None) -> Dict[str, Any]:
    """견주기용 요약: {"date", "models": {모델: {input, output, per_image, per_image_2k}}} (읽은 값만)."""
    today = today or _dt.date.today()
    models = {m: {k: p[k] for k in _PRICE_KEYS if p.get(k) is not None} for m, p in priced.items()}
    return {"date": today.isoformat(), "models": {m: v for m, v in models.items() if v}}


def last_snapshot() -> Optional[Dict[str, Any]]:
    try:
        from core import repo
        return repo.get_app_state(SNAPSHOT_KEY)
    except Exception:  # noqa: BLE001 — DB가 없는 곳(자동 점검 스크립트 등)
        return None


def remember(priced: Dict[str, Dict[str, Any]], today: Optional[_dt.date] = None) -> None:
    """정상으로 읽은 가격표를 다음 견주기 기준으로 남긴다(이상하다고 본 것은 남기지 않음)."""
    from core import repo
    repo.set_app_state(SNAPSHOT_KEY, snapshot(priced, today))


def drift_problems(priced: Dict[str, Dict[str, Any]], previous: Optional[Dict[str, Any]]) -> List[tuple]:
    """지난번 정상 요약과 견주어 이상한 점. 반환: [(모델 또는 "", 문장)]. 모델이 붙은 문제는 그 모델의 단가만 믿지 않는다."""
    if not previous or not previous.get("models"):
        return []
    prev_models: Dict[str, Dict[str, Any]] = previous["models"]
    since = previous.get("date") or "지난번"
    out: List[tuple] = []
    read = [m for m in priced if any(priced[m].get(k) is not None for k in _PRICE_KEYS)]
    if len(read) < len(prev_models) * MIN_MODEL_SHARE:
        out.append(("", f"단가를 읽은 모델이 {len(read)}개로 {since}({len(prev_models)}개)보다 크게 줄었습니다."))
    for m, old in prev_models.items():
        new = priced.get(m)
        if not new:
            continue        # 모델이 표에서 빠지는 것은 흔한 일(종료) — 위의 '모델 수 급감'으로만 본다
        for k, was in old.items():
            now = new.get(k)
            if now is None:
                if k in ("per_image_2k", "per_second") or (k == "per_image" and new.get("input") is not None):
                    out.append((m, f"{m}의 {_KEY_NAMES[k]} 단가를 이번에 읽지 못했습니다({since}에는 ${was:g})."))
                continue
            if was and (now > was * DRIFT_RATIO or now < was / DRIFT_RATIO):
                out.append((m, f"{m}의 {_KEY_NAMES[k]} 단가가 ${was:g} → ${now:g}로 크게 바뀌었습니다(잘못 읽었을 수 있음)."))
    return out


_KEY_NAMES = {"input": "입력", "output": "출력", "per_image": "이미지(1K)", "per_image_2k": "이미지(2K)", "per_second": "영상 1초(720p)"}


def failure_message(problems: List[str]) -> str:
    """가격표를 믿을 수 없을 때의 안내: 무엇이 이상한지 + 지금 쓰는 단가가 언제 읽은 값인지."""
    prev = last_snapshot() or {}
    when = f"{prev['date']}에 읽은 단가" if prev.get("date") else "지금 저장된 단가"
    detail = ("\n(" + " ".join(problems[:4]) + (" …" if len(problems) > 4 else "") + ")") if problems else ""
    return FORMAT_MESSAGE + f" {when}를 그대로 씁니다." + detail


# --- 저장 --------------------------------------------------------------------

def price_line(p: Optional[Dict[str, Any]]) -> str:
    """화면용 한 줄 요약."""
    if not p:
        return "단가를 읽지 못했습니다 — 단가 미등록"
    parts = []
    if p.get("input") is not None and p.get("per_second") is None:
        parts.append(f"입력 ${p['input']:g}")
    if p.get("per_image") is not None:
        parts.append(f"이미지 1장(1K) ${p['per_image']:g}")
        if p.get("per_image_2k") is not None and p["per_image_2k"] != p["per_image"]:
            parts.append(f"2K ${p['per_image_2k']:g}")
    if p.get("per_second") is not None:
        res = p.get("per_second_res") or {}
        parts.append("영상 1초 " + " · ".join(f"{r} ${v:g}" for r, v in res.items()) if res else f"영상 1초(720p) ${p['per_second']:g}")
    elif p.get("output") is not None:
        parts.append(f"{'글자 출력' if p.get('per_image') is not None else '출력'} ${p['output']:g}")
    text = " · ".join(parts) + (" (100만 토큰당)" if p.get("input") is not None and p.get("per_second") is None else "")
    if p.get("shutdown"):
        text += f"\n  ⚠️ {p['shutdown']} 서비스 종료 예정"
    for ch in p.get("schedule") or []:
        moved = ", ".join(f"{k} ${v:g}" for k, v in ch.items() if k != "from")
        text += f"\n  ↳ {ch['from']}부터 {moved.replace('input', '입력').replace('output', '출력').replace('cache', '캐시').replace('per_image', '이미지')}"
    return text or "단가를 읽지 못했습니다 — 단가 미등록"


def _save_price(vendor: str, model_id: str, p: Dict[str, Any]) -> None:
    from core import repo

    if p.get("input") is not None and p.get("output") is not None:
        repo.save_model_price(vendor, model_id, p["input"], p["output"], p.get("cache"))
    elif p.get("input") is not None and p.get("per_image") is not None:
        repo.save_model_price(vendor, model_id, p["input"], 0.0, p.get("cache"))


def _caps(slot_need: str) -> List[str]:
    return ["text", "vision"] if slot_need == "text" else [slot_need]


def apply(choices: Dict[str, Optional[str]], priced: Dict[str, Dict[str, Any]], today: Optional[_dt.date] = None) -> List[str]:
    """고른 모델을 등록하고 단가·슬롯을 저장합니다. 반환: 화면에 보일 결과 줄."""
    from core import repo

    today = today or _dt.date.today()
    done = []
    flagged = {m for m, _ in drift_problems(priced, last_snapshot()) if m}
    for slot, model_id in choices.items():
        if not model_id:
            continue
        need = SLOT_NEEDS.get(slot, slot)
        existing = repo.find_model("google", model_id)
        if model_id in flagged and existing:
            # 이번에 읽은 이 모델의 단가가 이상하다 — 단가는 건드리지 않고 슬롯만 지정한다.
            repo.set_slot(slot, existing["id"])
            done.append(f"{repo.MODEL_SLOTS[slot][0]}: {existing['display_name']} (단가는 예전 값 유지)")
            continue
        p = {} if model_id in flagged else (priced.get(model_id) or {})
        caps = list(dict.fromkeys(((existing or {}).get("capabilities") or []) + _caps(need)))
        options = dict((existing or {}).get("options") or {})
        options["price_schedule"] = p.get("schedule") or []
        options["price_source"] = f"{PRICING_URL} ({today.isoformat()} 불러옴)"
        _set_2k(options, p)
        _set_video(options, p)
        _set_shutdown(options, p)
        note = (
            f"공식 가격표에서 자동으로 불러옴 ({today.isoformat()})"
            if p
            else f"API 키에서 감지된 신규 모델 ({today.isoformat()})"
        )
        ref = repo.upsert_model("google", model_id, display_name=p.get("name") or model_id, capabilities=caps,
                                enabled=True, per_image=p.get("per_image"),
                                per_second=p.get("per_second") if p.get("per_second") is not None else (existing or {}).get("per_second"),
                                note=note, options=options,
                                model_ref=(existing or {}).get("id"))
        if p:
            _save_price("google", model_id, p)
        repo.set_slot(slot, ref)
        done.append(f"{repo.MODEL_SLOTS[slot][0]}: {p.get('name') or model_id}")
    repo.set_app_state(STATE_KEY, {"fetched": today.isoformat()})
    if not format_problems(priced):
        remember(priced, today)
    return done


def _set_2k(options: Dict[str, Any], p: Dict[str, Any]) -> None:
    """2K 이미지 단가를 모델 옵션에 둔다. 가격표에서 못 읽었으면 예전 값을 지워 1K 단가로 잘못 셈하지 않게 한다."""
    if p.get("per_image_2k") is not None:
        options["per_image_2k"] = p["per_image_2k"]
    else:
        options.pop("per_image_2k", None)


def _set_shutdown(options: Dict[str, Any], p: Dict[str, Any]) -> None:
    """가격표에 적힌 서비스 종료일을 모델 옵션에 둔다 — 시작 점검·글 품질 설정이 미리 알리는 데 씀.
    이번 가격표에 종료일이 없으면 지운다(가격표를 못 읽은 모델 p={}은 예전 값을 그대로 둠)."""
    if p.get("shutdown"):
        options["shutdown"] = p["shutdown"]
    elif p:
        options.pop("shutdown", None)


def _set_video(options: Dict[str, Any], p: Dict[str, Any]) -> None:
    """영상 모델의 해상도별 1초 단가를 모델 옵션에 둔다(가격표에서 읽은 값만)."""
    if p.get("per_second_res"):
        options["per_second_res"] = p["per_second_res"]


def refresh_registered(priced: Dict[str, Dict[str, Any]], today: Optional[_dt.date] = None) -> int:
    """이미 등록된 Google 모델의 단가를 새 가격표로 갱신합니다. 갱신한 모델 수."""
    from core import repo

    today = today or _dt.date.today()
    n = 0
    flagged = {m for m, _ in drift_problems(priced, last_snapshot()) if m}
    for m in repo.list_models():
        if m["vendor"] != "google" or m["model_id"] not in priced or m["model_id"] in flagged:
            continue
        p = priced[m["model_id"]]
        options = dict(m.get("options") or {})
        options["price_schedule"] = p.get("schedule") or []
        options["price_source"] = f"{PRICING_URL} ({today.isoformat()} 불러옴)"
        _set_2k(options, p)
        _set_video(options, p)
        _set_shutdown(options, p)
        repo.upsert_model("google", m["model_id"], display_name=m["display_name"], capabilities=m["capabilities"],
                          enabled=m["enabled"], per_image=p.get("per_image") if p.get("per_image") is not None else m.get("per_image"),
                          per_second=p.get("per_second") if p.get("per_second") is not None else m.get("per_second"), note=m.get("note") or "", options=options, model_ref=m["id"])
        _save_price("google", m["model_id"], p)
        n += 1
    repo.set_app_state(STATE_KEY, {"fetched": today.isoformat()})
    if not format_problems(priced):
        remember(priced, today)
    return n


def apply_due_prices(today: Optional[_dt.date] = None) -> List[str]:
    """예정된 단가 변경 중 날짜가 된 것을 적용합니다(앱 시작·모델 탭을 열 때). 반환: 바꾼 모델 이름."""
    from core import repo

    today = today or _dt.date.today()
    changed = []
    for m in repo.list_models():
        options = dict(m.get("options") or {})
        sched = options.get("price_schedule") or []
        due = [c for c in sched if c.get("from") and c["from"] <= today.isoformat()]
        if not due:
            continue
        price = repo.get_model_price(m["vendor"], m["model_id"]) or {}
        cur = {"input": price.get("input_per_mtok"), "output": price.get("output_per_mtok"),
               "cache": price.get("cached_input_per_mtok"), "per_image": m.get("per_image")}
        for c in due:
            cur.update({k: v for k, v in c.items() if k != "from"})
        options["price_schedule"] = [c for c in sched if c not in due]
        repo.upsert_model(m["vendor"], m["model_id"], display_name=m["display_name"], capabilities=m["capabilities"],
                          enabled=m["enabled"], per_image=cur["per_image"], per_second=m.get("per_second"),
                          note=m.get("note") or "", options=options, model_ref=m["id"])
        if cur["input"] is not None and cur["output"] is not None:
            repo.save_model_price(m["vendor"], m["model_id"], cur["input"], cur["output"], cur["cache"])
        changed.append(m["display_name"])
    return changed
