"""글 품질 — 블로그 초안을 어떤 모델로, 얼마나 생각하게 해서 쓸지 글마다 고른다.

2026-12-21 같은 메모로 모델을 견준 결과(칼럼 1편, 웹 검색 끔): 3.8 Flash에서 생각을 끄면 35초·초안 약 $0.008이지만
개념을 느슨하게 쓰는 곳이 있었고, 생각을 켜면 약 $0.03에 눈에 띄게 나아졌다. Carbon은 약 $0.04(초안)로 가장 충실했다.
검수·태그·사진 설명·교정은 모델을 바꿔도 차이가 없어 그대로 둔다 — 여기서 바꾸는 것은 **초안과 '수정 요청해서 다시 쓰기'**뿐이다.
카드뉴스·쇼츠는 같은 시험에서 고급 모델의 이득이 없어 이 옵션을 두지 않는다.

단계마다 어떤 모델로·생각을 켤지는 ⚙️ 설정 → 📣 생성 채널 '✍️ 블로그 글 품질'에서 정한다(`app_state write_quality_levels`).
모델 칸은 세 가지 중 하나: 'text_blog'(블로그 글 모델 슬롯 따라가기) · 'text_premium'(고급 글쓰기 모델 슬롯 따라가기) ·
'fixed:<벤더>:<모델 ID>'(등록 모델 고정 — PC마다 다른 등록 번호 대신 이름으로 저장해 데이터 옮기기 뒤에도 같은 모델).
슬롯을 따라가면 간편 설정이 새 모델을 넣을 때 자동으로 바뀌고, 고정하면 그대로다. 처음 값:
- fast(빠르게): 블로그 글 모델, 생각 끔 — 예전 동작.
- careful(꼼꼼하게, 기본): 블로그 글 모델, 생각 켬.
- premium(고급): 고급 글쓰기 모델(슬롯 text_premium, 비우면 블로그 글 모델), 생각 켬.
글마다 고른 단계는 `campaigns.write_quality`, 처음 값은 `app_state write_quality_default`.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Dict, Iterator, Optional

from core import repo

STATE_KEY = "write_quality_default"
LEVELS_KEY = "write_quality_levels"
DEFAULT = "careful"
LEVELS: Dict[str, Dict] = {
    "fast": {"label": "빠르게", "model": "text_blog", "thinking": False},
    "careful": {"label": "꼼꼼하게", "model": "text_blog", "thinking": True},
    "premium": {"label": "고급 (중요한 글)", "model": "text_premium", "thinking": True},
}
ORDER = ("fast", "careful", "premium")
SLOT_CHOICES = ("text_blog", "text_premium")
FIXED = "fixed:"
# 초안 한 번의 대략적인 토큰(2026-12-21 시험의 칼럼 초안: 입력 약 4.5천, 출력(생각 포함) 약 1천~7천 — 넉넉히 잡음).
DRAFT_TOKENS = {False: (4500, 2500), True: (4500, 5000)}


def _level(level: str) -> str:
    return level if level in LEVELS else DEFAULT


def level_config(level: str) -> Dict:
    """{'model': ..., 'thinking': bool} — 설정에 저장한 값, 없으면 처음 값."""
    level = _level(level)
    base = {"model": LEVELS[level]["model"], "thinking": LEVELS[level]["thinking"]}
    saved = ((repo.get_app_state(LEVELS_KEY) or {}).get("levels") or {}).get(level) or {}
    if isinstance(saved.get("model"), str) and (saved["model"] in SLOT_CHOICES or saved["model"].startswith(FIXED)):
        base["model"] = saved["model"]
    if isinstance(saved.get("thinking"), bool):
        base["thinking"] = saved["thinking"]
    return base


def fixed_key(model: dict) -> str:
    return f"{FIXED}{model['vendor']}:{model['model_id']}"


def save_level(level: str, model: Optional[str] = None, thinking: Optional[bool] = None) -> None:
    if level not in LEVELS:
        raise ValueError(f"알 수 없는 글 품질: {level}")
    if model is not None and not (model in SLOT_CHOICES or (model.startswith(FIXED) and model.count(":") >= 2)):
        raise ValueError(f"알 수 없는 모델 지정: {model}")
    state = repo.get_app_state(LEVELS_KEY) or {}
    levels = dict(state.get("levels") or {})
    cur = dict(levels.get(level) or {})
    if model is not None:
        cur["model"] = model
    if thinking is not None:
        cur["thinking"] = bool(thinking)
    levels[level] = cur
    repo.set_app_state(LEVELS_KEY, {"levels": levels})


def reset_levels() -> None:
    repo.set_app_state(LEVELS_KEY, {"levels": {}})


def _fixed_model(key: str) -> Optional[dict]:
    """고정 지정의 등록 모델(사용 중이고 글쓰기용일 때만). 지워졌거나 꺼졌으면 None."""
    _, vendor, model_id = key.split(":", 2)
    model = repo.find_model(vendor, model_id)
    if model and model.get("enabled") and "text" in (model.get("capabilities") or []):
        return model
    return None


def fixed_missing(level: str) -> bool:
    """모델을 고정했는데 그 모델이 없거나 꺼져 있음 — 그때는 블로그 글 모델로 대신 씁니다."""
    key = level_config(level)["model"]
    return key.startswith(FIXED) and _fixed_model(key) is None


def fixed_models() -> list:
    """설정에서 고정해 둔 모델들(시작 점검의 종료 예정 확인용)."""
    out = []
    for level in ORDER:
        key = level_config(level)["model"]
        model = _fixed_model(key) if key.startswith(FIXED) else None
        if model and all(m["id"] != model["id"] for m in out):
            out.append(model)
    return out


def default_level() -> str:
    value = (repo.get_app_state(STATE_KEY) or {}).get("value")
    return value if value in LEVELS else DEFAULT


def save_default(level: str) -> None:
    if level not in LEVELS:
        raise ValueError(f"알 수 없는 글 품질: {level}")
    repo.set_app_state(STATE_KEY, {"value": level})


def label(level: str, default: Optional[str] = None) -> str:
    """화면용 이름 — 지금 기본 단계에는 '(기본)'을 붙인다(기본은 설정에서 바뀌므로 이름에 박지 않음)."""
    level = _level(level)
    mark = " (기본)" if level == (default or default_level()) else ""
    return LEVELS[level]["label"] + mark


def options() -> list:
    """드롭다운용 [(키, 이름)]."""
    d = default_level()
    return [(k, label(k, d)) for k in ORDER]


def level_for(campaign: Optional[dict]) -> str:
    """글에 고른 값이 있으면 그것, 없으면 설정의 기본값."""
    value = (campaign or {}).get("write_quality")
    return value if value in LEVELS else default_level()


def premium_model() -> Optional[dict]:
    """고급 글쓰기 슬롯에 직접 지정한 모델(사용 중). 비어 있으면 None — 그때 '고급'은 블로그 글 모델로 씁니다."""
    cfg = repo.get_slots().get("text_premium") or {}
    for ref in (cfg.get("model_ref"), cfg.get("fallback_ref")):
        model = repo.get_model(ref)
        if model and model["enabled"]:
            return model
    return None


def model_for(level: str) -> Optional[dict]:
    key = level_config(level)["model"]
    if key.startswith(FIXED):
        return _fixed_model(key) or repo.resolve_slot_model("text_blog")
    return repo.resolve_slot_model(key)


def estimate_usd(level: str) -> Optional[float]:
    """초안 한 번의 예상 금액(등록 단가 기준). 단가가 없으면 None."""
    model = model_for(level)
    if not model:
        return None
    price = repo.get_model_price(model["vendor"], model["model_id"])
    if not price:
        return None
    tin, tout = DRAFT_TOKENS[level_config(level)["thinking"]]
    return repo.compute_cost_usd(price, tin, tout)


def warnings(level: str) -> list:
    """이 단계의 설정에서 사용자가 알아야 할 것(비어 있는 슬롯·없어진 고정 모델·키 없음·종료 예정)."""
    key = level_config(level)["model"]
    out = []
    if key == "text_premium" and not premium_model():
        out.append("고급 글쓰기 모델이 비어 있어 블로그 글 모델로 씁니다(⚙️ 설정 → 🤖 AI 연결·모델에서 지정)")
    if fixed_missing(level):
        name = key.split(":", 2)[2]
        out.append(f"고정한 모델 '{name}'이(가) 없거나 꺼져 있어 블로그 글 모델로 씁니다(📣 생성 채널 → 블로그 글 품질에서 바꾸기)")
    model = model_for(level)
    if model:
        setting = repo.get_llm_setting(model["vendor"])
        if not setting or not setting.get("is_active"):
            out.append(f"'{model['display_name']}'의 {model['vendor']} API 키가 없어 이 단계로는 만들 수 없습니다"
                       "(⚙️ 설정 → 🔑 API 키에서 등록)")
    note = repo.model_shutdown_note(model)
    if note:
        out.append(note)
    return out


def thinking_text(level: str) -> str:
    """생각 켬/끔이 이 모델에서 실제로 무엇을 하는지."""
    from ai_workers.multi_llm_router import thinking_control

    on = level_config(level)["thinking"]
    model = model_for(level)
    kind = thinking_control(model["vendor"], model["model_id"]) if model else "switch"
    if kind == "none":
        return "이 모델은 생각 설정이 없어 그대로 씀"
    if on:
        return "생각한 뒤 씀(더 걸리고 비용이 크지만 내용이 더 정확)"
    if kind == "always":
        return "이 모델은 생각을 끌 수 없어 보통 수준으로 생각함"
    return "생각 없이 바로 씀(빠르고 쌈)"


def summary(level: str) -> str:
    """경고를 뺀 안내 한 줄: 모델 이름 · 생각 · 예상 금액."""
    model = model_for(level)
    parts = []
    if model:
        parts.append(f"모델: {model['display_name']}")
    parts.append(thinking_text(level))
    cost = estimate_usd(level)
    if cost is not None:
        parts.append(f"초안 약 ${cost:.3f} (약 {cost * repo.get_usd_krw():,.0f}원)")
    elif model:
        parts.append("단가 미등록")
    return " · ".join(parts)


def describe(level: str) -> str:
    """경고까지 붙인 한 줄(진행 보고·시험용). 화면은 warnings()를 빨간 글씨로, summary()를 따로 보인다."""
    return " · ".join(["⚠️ " + w for w in warnings(level)] + [summary(level)])


def model_choices() -> list:
    """설정 화면의 모델 칸: [(키, 보일 글자)] — 슬롯 따라가기 둘 + 사용 중인 글쓰기 모델 고정."""
    blog = repo.resolve_slot_model("text_blog")
    prem = premium_model()
    out = [
        ("text_blog", f"블로그 글 모델 따라가기 (지금: {blog['display_name'] if blog else '없음'})"),
        ("text_premium", f"고급 글쓰기 모델 따라가기 (지금: {prem['display_name'] if prem else '비어 있음 → 블로그 글 모델'})"),
    ]
    out += [(fixed_key(m), f"고정: {m['display_name']}") for m in repo.list_models("text", include_disabled=False)]
    return out


@contextmanager
def use(level: str) -> Iterator[None]:
    """이 블록 안의 글쓰기 호출이 고른 품질의 모델·생각 설정을 따르게 한다(벤더는 블록 안에서 get_configured_vendor())."""
    from ai_workers.multi_llm_router import text_model, text_slot, text_thinking

    cfg = level_config(level)
    key = cfg["model"]
    fixed = _fixed_model(key) if key.startswith(FIXED) else None
    slot = key if key in SLOT_CHOICES else "text_blog"
    with text_slot(slot), text_model(fixed), text_thinking(cfg["thinking"]):
        yield
