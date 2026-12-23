"""Data access layer over SQLite.

Keeps the same call shapes OSMU_admin's `core/db_client.py` exposed
(get_brand_kit / list_campaigns / update_campaign / ...) so the ported
ai_workers needed no rewiring, while hiding the JSON-in-TEXT column encoding
from every caller.
"""
from __future__ import annotations

import contextvars
import uuid
from contextlib import contextmanager
from datetime import date as _date, datetime
from typing import Any, Dict, Iterator, List, Optional, Tuple

from core.db import (
    _APP_SETTINGS_COLUMNS,
    _COMPANY_COLUMNS,
    ASSETS_DIR,
    DEFAULT_KIT_NAME,
    dumps,
    get_conn,
    loads,
)

# --- column encoding map ----------------------------------------------------
# name -> default value when the column is empty/absent.
_CAMPAIGN_JSON_COLS = {
    "notice_fields": {},
    "product_fields": {},
    "storage_file_paths": [],
    "guardrail_report": None,
    "instagram_hashtags": [],
    "naver_hashtags": [],
    "shorts_script": None,
    "content_format": {},
    "card_storyboard": None,
    "card_photo_paths": [],
    "labels": [],
    "consent": [],
}

_BRAND_KIT_JSON_COLS = {
    "core_facts": [],
    "few_shot_samples": [],
    "terminology": {},
    "seo_keywords": [],
    "keyword_weights": {},
    "non_target_keywords": [],
}
_COMPANY_JSON_COLS = {"blacklist_map": {}}
_APP_SETTINGS_JSON_COLS = {"enabled_channels": ["instagram", "shorts"]}

_CAMPAIGN_BOOL_COLS = ("guardrail_passed",)
_BRAND_KIT_BOOL_COLS = ("is_archived",)
_COMPANY_BOOL_COLS = ("guardrail_enabled",)
_APP_SETTINGS_BOOL_COLS = ("vision_enabled", "naver_keywords_enabled", "show_legacy_designs")

# 킷마다 따로 두는 값. 이 밖의 값은 회사 공통(company_profile)이거나 앱 설정(app_settings)입니다.
BRAND_KIT_FIELDS = (
    "name", "industry", "persona", "tone_and_manner", "core_facts", "few_shot_samples",
    "terminology", "seo_keywords", "keyword_weights", "non_target_keywords",
    "default_content_mode", "design_template", "design_strength",
)
# 킷을 복제할 때 옮기는 값 — 이름만 빼고 전부.
_KIT_COPY_FIELDS = tuple(f for f in BRAND_KIT_FIELDS if f != "name")
COMPANY_FIELDS = _COMPANY_COLUMNS + ("phone", "email", "address", "logo_file")
APP_SETTINGS_FIELDS = _APP_SETTINGS_COLUMNS + (
    "naver_keywords_enabled", "show_legacy_designs", "image_resolution", "image_style_ref_path",
)


def _decode(row, json_cols: Dict[str, Any], bool_cols) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    data = dict(row)
    for col, default in json_cols.items():
        if col in data:
            data[col] = loads(data[col], default)
    for col in bool_cols:
        if col in data and data[col] is not None:
            data[col] = bool(data[col])
    return data


def _encode(fields: Dict[str, Any], json_cols: Dict[str, Any], bool_cols) -> Dict[str, Any]:
    out = {}
    for key, value in fields.items():
        if key in json_cols and not isinstance(value, (str, type(None))):
            out[key] = dumps(value)
        elif key in json_cols and value is None:
            out[key] = None
        elif key in bool_cols and value is not None:
            out[key] = int(bool(value))
        else:
            out[key] = value
    return out


# --- llm_settings -----------------------------------------------------------

def get_llm_setting(vendor: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("select * from llm_settings where vendor = ?", (vendor,)).fetchone()
    if row is None:
        return None
    data = dict(row)
    data["is_active"] = bool(data["is_active"])
    return data


def list_llm_settings() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("select * from llm_settings order by vendor").fetchall()
    return [dict(r) for r in rows]


def upsert_llm_setting(vendor: str, model_name: str, encrypted_api_key: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            insert into llm_settings (vendor, model_name, encrypted_api_key, is_active, updated_at)
            values (?, ?, ?, 1, datetime('now'))
            on conflict(vendor) do update set
                model_name = excluded.model_name,
                encrypted_api_key = excluded.encrypted_api_key,
                is_active = 1,
                updated_at = datetime('now')
            """,
            (vendor, model_name, encrypted_api_key),
        )


def delete_llm_setting(vendor: str) -> None:
    with get_conn() as conn:
        conn.execute("delete from llm_settings where vendor = ?", (vendor,))


# --- model registry · slots --------------------------------------------------
# 모델 이름(버전 포함)·용도·이미지/영상 단가를 사용자가 등록합니다. 코드에는 모델 이름이 없습니다
# (core/model_seed.py의 예시는 첫 실행 때 한 번 들어가는 편집 가능한 데이터일 뿐입니다).

MODEL_CAPABILITIES = {
    "text": "텍스트(글쓰기)",
    "vision": "사진 분석",
    "image": "이미지 생성",
    "tts": "음성(TTS)",
    "video": "영상 생성",
    "embedding": "임베딩",
}
# 슬롯 → (화면 이름, 필요한 capability)
MODEL_SLOTS = {
    "text": ("기본 글쓰기 모델", "text"),
    "text_blog": ("블로그 글 모델 (비우면 기본 글쓰기 모델)", "text"),
    "text_premium": ("고급 글쓰기 모델 (중요한 글의 초안, 비우면 블로그 글 모델)", "text"),
    "vision": ("사진 분석 모델 (비우면 기본 글쓰기 모델)", "vision"),
    "image": ("AI 이미지 생성 모델", "image"),
    "tts": ("음성 내레이션 모델", "tts"),
    "video": ("AI 영상 모델", "video"),
}
# 슬롯이 비어 있을 때 대신 보는 슬롯(자동 대체가 아니라 '비우면 이 슬롯을 따른다'는 뜻의 설정).
SLOT_FOLLOWS = {"text_blog": "text", "text_premium": "text_blog", "vision": "text"}
# 이 슬롯을 지정하면 예전 설정(app_settings)의 벤더도 같이 맞춥니다 — 라우터·API 키 확인이 그 값을 봅니다.
SLOT_VENDOR_COLUMNS = {"text": "default_generation_vendor", "vision": "vision_vendor"}
_MODEL_JSON_COLS = {"capabilities": ["text"], "options": {}}
_MODEL_BOOL_COLS = ("enabled",)
MEDIA_COST_KINDS = ("image", "video", "tts")


def _clean_price(value, label: str) -> Optional[float]:
    if value is None or value == "":
        return None
    number = float(value)
    if number < 0:
        raise ValueError(f"{label}은(는) 0 이상이어야 합니다.")
    return number


def list_models(capability: Optional[str] = None, include_disabled: bool = True) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("select * from model_registry order by sort_order, vendor, model_id").fetchall()
    models = [_decode(r, _MODEL_JSON_COLS, _MODEL_BOOL_COLS) for r in rows]
    if capability:
        models = [m for m in models if capability in (m.get("capabilities") or [])]
    if not include_disabled:
        models = [m for m in models if m["enabled"]]
    return models


def get_model(model_ref: Optional[int]) -> Optional[Dict[str, Any]]:
    if model_ref is None:
        return None
    with get_conn() as conn:
        row = conn.execute("select * from model_registry where id = ?", (model_ref,)).fetchone()
    return _decode(row, _MODEL_JSON_COLS, _MODEL_BOOL_COLS)


def find_model(vendor: str, model_id: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "select * from model_registry where vendor = ? and model_id = ?", (vendor, model_id)
        ).fetchone()
    return _decode(row, _MODEL_JSON_COLS, _MODEL_BOOL_COLS)


def upsert_model(
    vendor: str,
    model_id: str,
    display_name: str = "",
    capabilities: Optional[List[str]] = None,
    enabled: bool = True,
    per_image: Optional[float] = None,
    per_second: Optional[float] = None,
    note: str = "",
    options: Optional[Dict[str, Any]] = None,
    model_ref: Optional[int] = None,
) -> int:
    """모델을 등록하거나 고칩니다. `model_ref`를 주면 그 행의 이름·버전(model_id)까지 바꿉니다 —
    단종된 모델을 새 버전으로 바꿀 때 슬롯 연결이 끊기지 않습니다. 없으면 (벤더, model_id)로 맞춥니다."""
    vendor, model_id = (vendor or "").strip(), (model_id or "").strip()
    if not vendor or not model_id:
        raise ValueError("벤더와 모델 ID가 필요합니다.")
    caps = list(dict.fromkeys(capabilities or ["text"]))
    unknown = [c for c in caps if c not in MODEL_CAPABILITIES]
    if not caps or unknown:
        raise ValueError(f"알 수 없는 용도: {', '.join(unknown) or '(비어 있음)'}")
    per_image = _clean_price(per_image, "이미지 단가")
    per_second = _clean_price(per_second, "초당 단가")
    values = (vendor, model_id, (display_name or "").strip() or model_id, dumps(caps), int(bool(enabled)),
              per_image, per_second, (note or "").strip() or None, dumps(options or {}))
    with get_conn() as conn:
        if model_ref is None:
            existing = conn.execute(
                "select id from model_registry where vendor = ? and model_id = ?", (vendor, model_id)
            ).fetchone()
            model_ref = existing["id"] if existing else None
        else:
            clash = conn.execute(
                "select id from model_registry where vendor = ? and model_id = ? and id != ?",
                (vendor, model_id, model_ref),
            ).fetchone()
            if clash:
                raise ValueError(f"이미 같은 모델({vendor} · {model_id})이 등록되어 있습니다.")
        if model_ref is None:
            order = conn.execute("select coalesce(max(sort_order), 0) + 1 as n from model_registry").fetchone()["n"]
            cur = conn.execute(
                "insert into model_registry (vendor, model_id, display_name, capabilities, enabled, per_image, "
                "per_second, note, options, sort_order) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (*values, order),
            )
            return cur.lastrowid
        conn.execute(
            "update model_registry set vendor = ?, model_id = ?, display_name = ?, capabilities = ?, enabled = ?, "
            "per_image = ?, per_second = ?, note = ?, options = ?, updated_at = datetime('now') where id = ?",
            (*values, model_ref),
        )
        return model_ref


def delete_model(model_ref: int) -> None:
    """등록만 지웁니다. 슬롯에서 가리키던 곳은 비워지고, 이미 기록된 사용량·금액은 그대로입니다."""
    with get_conn() as conn:
        conn.execute("update model_slots set model_ref = null where model_ref = ?", (model_ref,))
        conn.execute("update model_slots set fallback_ref = null where fallback_ref = ?", (model_ref,))
        conn.execute("delete from model_registry where id = ?", (model_ref,))


def get_slots() -> Dict[str, Dict[str, Optional[int]]]:
    with get_conn() as conn:
        rows = conn.execute("select * from model_slots").fetchall()
    out = {slot: {"model_ref": None, "fallback_ref": None} for slot in MODEL_SLOTS}
    for r in rows:
        if r["slot"] in out:
            out[r["slot"]] = {"model_ref": r["model_ref"], "fallback_ref": r["fallback_ref"]}
    return out


def set_slot(slot: str, model_ref: Optional[int], fallback_ref: Optional[int] = None) -> None:
    """슬롯에 모델을 지정합니다(None이면 비움). 모델은 그 슬롯이 요구하는 용도를 가져야 합니다."""
    if slot not in MODEL_SLOTS:
        raise ValueError(f"알 수 없는 슬롯: {slot}")
    need = MODEL_SLOTS[slot][1]
    for ref, label in ((model_ref, "모델"), (fallback_ref, "대체 모델")):
        if ref is None:
            continue
        model = get_model(ref)
        if model is None:
            raise ValueError(f"등록되지 않은 {label}입니다.")
        if need not in model["capabilities"]:
            raise ValueError(f"{label}({model['display_name']})은(는) '{MODEL_CAPABILITIES[need]}' 용도로 등록되어 있지 않습니다.")
    with get_conn() as conn:
        conn.execute(
            "insert into model_slots (slot, model_ref, fallback_ref) values (?, ?, ?) "
            "on conflict(slot) do update set model_ref = excluded.model_ref, fallback_ref = excluded.fallback_ref",
            (slot, model_ref, fallback_ref),
        )
    column = SLOT_VENDOR_COLUMNS.get(slot)
    if column:
        chosen = get_model(model_ref)
        save_app_settings(**{column: chosen["vendor"] if chosen else None})


def resolve_slot_model(slot: str) -> Optional[Dict[str, Any]]:
    """슬롯이 쓸 모델(사용 중으로 켜 둔 것). 슬롯이 비어 있으면 SLOT_FOLLOWS의 슬롯을 따르고,
    지정한 모델이 꺼져 있으면 사용자가 지정한 대체 모델만 씁니다. 아무것도 없으면 None."""
    seen = set()
    while slot and slot not in seen:
        seen.add(slot)
        cfg = get_slots().get(slot) or {}
        for ref in (cfg.get("model_ref"), cfg.get("fallback_ref")):
            model = get_model(ref)
            if model and model["enabled"]:
                return model
        slot = SLOT_FOLLOWS.get(slot)
    return None


SHUTDOWN_WARN_DAYS = 45


def model_shutdown(model: Optional[Dict[str, Any]], today: Optional[_date] = None,
                   within_days: int = SHUTDOWN_WARN_DAYS) -> Optional[Dict[str, Any]]:
    """모델의 서비스 종료일(간편 설정이 공식 가격표에서 읽어 옵션 `shutdown`에 둔 값)이 `within_days`일 안이거나
    지났으면 {'day': 날짜, 'left': 남은 날, 'ended': 지났는지, 'note': 안내 한 줄}, 아니면 None."""
    raw = ((model or {}).get("options") or {}).get("shutdown")
    if not raw:
        return None
    try:
        day = _date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None
    left = (day - (today or _date.today())).days
    if left > within_days:
        return None
    name = model.get("display_name") or model.get("model_id")
    note = (f"'{name}'은(는) {day.isoformat()}에 서비스가 종료됐습니다 — 이 모델로는 만들 수 없습니다." if left < 0
            else f"'{name}'은(는) {day.isoformat()}에 서비스가 종료될 예정입니다({left}일 남음).")
    return {"day": day, "left": left, "ended": left < 0, "note": note}


def model_shutdown_note(model: Optional[Dict[str, Any]], today: Optional[_date] = None,
                        within_days: int = SHUTDOWN_WARN_DAYS) -> Optional[str]:
    info = model_shutdown(model, today, within_days)
    return info["note"] if info else None


# 공식 가격 페이지(Gemini 이미지 모델 각주): 1K 이미지 한 장의 출력은 1,120토큰. 앱은 이미지를 1K로 요청하므로(cards/images.py
# IMAGE_SIZE) 응답의 전체 출력 토큰에서 이만큼을 빼면 '글자·추론 출력' 토큰이 남는다.
IMAGE_1K_OUTPUT_TOKENS = 1120
# 2K 이미지 한 장의 출력 토큰(같은 가격표 각주: 2048x2048px = 1,680토큰). 모델에 따라 1K와 같게 세는 경우도 있어 근사값.
IMAGE_OUTPUT_TOKENS = {"1K": IMAGE_1K_OUTPUT_TOKENS, "2K": 1680}
IMAGE_SIZES = ("1K", "2K")


def image_unit_price(entry: Optional[Dict[str, Any]], size: str = "1K") -> Optional[float]:
    """해상도별 이미지 1장 단가. 1K는 `per_image`, 2K는 모델 옵션 `per_image_2k`(공식 가격표에서 읽은 값).
    2K 단가를 모르면 None — 1K 단가로 대신 계산하면 실제보다 적게 보이므로 쓰지 않는다('단가 미등록')."""
    if not entry:
        return None
    if (size or "1K").upper() == "2K":
        v = (entry.get("options") or {}).get("per_image_2k")
        return float(v) if v is not None else None
    v = entry.get("per_image")
    return float(v) if v is not None else None


def media_cost_usd(vendor: Optional[str], model: Optional[str], image_count: int = 0,
                   seconds: float = 0.0) -> Optional[float]:
    """이미지 장수·영상/음성 초에 등록 단가를 곱한 금액. 단가가 없으면 None('단가 미등록')."""
    entry = find_model(vendor, model) if vendor and model else None
    if not entry:
        return None
    total, priced = 0.0, False
    if image_count and entry.get("per_image") is not None:
        total += image_count * entry["per_image"]
        priced = True
    if seconds and entry.get("per_second") is not None:
        total += seconds * entry["per_second"]
        priced = True
    return total if priced else None



# --- brand_kit · company_profile · app_settings -----------------------------
# 브랜드 킷은 여러 개이고(사업 분야별), 회사 공통 값과 앱 설정은 한 줄씩입니다.
# get_brand_kit()은 셋을 합친 dict를 돌려줍니다 — 생성 파이프라인은 "이 글을 쓸 때
# 필요한 모든 값"을 한 번에 받으면 되고, 어느 값이 어느 테이블에 있는지 몰라도 됩니다.

class BrandKitError(ValueError):
    """킷 보관·이름 규칙 위반 — 화면에 그대로 보여줄 수 있는 문장을 담습니다."""


def get_company_profile() -> Dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("select * from company_profile where id = 1").fetchone()
    data = _decode(row, _COMPANY_JSON_COLS, _COMPANY_BOOL_COLS) or {}
    data.pop("id", None)
    data.pop("updated_at", None)
    return data


def save_company_profile(**fields) -> None:
    _save_single_row("company_profile", COMPANY_FIELDS, _COMPANY_JSON_COLS, _COMPANY_BOOL_COLS, fields)


def get_app_settings() -> Dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("select * from app_settings where id = 1").fetchone()
    data = _decode(row, _APP_SETTINGS_JSON_COLS, _APP_SETTINGS_BOOL_COLS) or {}
    data.pop("id", None)
    data.pop("updated_at", None)
    return data


def save_app_settings(**fields) -> None:
    _save_single_row("app_settings", APP_SETTINGS_FIELDS, _APP_SETTINGS_JSON_COLS, _APP_SETTINGS_BOOL_COLS, fields)


def _save_single_row(table: str, allowed, json_cols, bool_cols, fields: Dict[str, Any]) -> None:
    unknown = set(fields) - set(allowed)
    if unknown:
        raise KeyError(f"{table}에 없는 항목: {sorted(unknown)}")
    if not fields:
        return
    encoded = _encode(fields, json_cols, bool_cols)
    assignments = ", ".join(f"{k} = ?" for k in encoded)
    with get_conn() as conn:
        conn.execute(f"insert or ignore into {table} (id) values (1)")
        conn.execute(
            f"update {table} set {assignments}, updated_at = datetime('now') where id = 1",
            tuple(encoded.values()),
        )


def list_brand_kits(include_archived: bool = False) -> List[Dict[str, Any]]:
    """킷 목록(킷 값만, 공통 값은 합치지 않음). 보관된 킷은 뒤에 옵니다."""
    sql = "select * from brand_kit"
    if not include_archived:
        sql += " where is_archived = 0"
    sql += " order by is_archived, sort_order, id"
    with get_conn() as conn:
        rows = conn.execute(sql).fetchall()
    return [_decode(r, _BRAND_KIT_JSON_COLS, _BRAND_KIT_BOOL_COLS) for r in rows]


def default_brand_kit_id() -> Optional[int]:
    """목록 맨 앞의(보관되지 않은) 킷 — 킷을 고르지 않은 곳이 쓰는 킷입니다."""
    with get_conn() as conn:
        row = conn.execute(
            "select id from brand_kit order by is_archived, sort_order, id limit 1"
        ).fetchone()
    return row["id"] if row else None


def _get_kit_row(kit_id: Optional[int]) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = None
        if kit_id is not None:
            row = conn.execute("select * from brand_kit where id = ?", (kit_id,)).fetchone()
        if row is None:
            row = conn.execute(
                "select * from brand_kit order by is_archived, sort_order, id limit 1"
            ).fetchone()
    return _decode(row, _BRAND_KIT_JSON_COLS, _BRAND_KIT_BOOL_COLS)


def get_brand_kit(kit_id: Optional[int] = None) -> Dict[str, Any]:
    """킷 값 + 회사 공통 값 + 앱 설정을 합친 dict.

    `kit_id`가 None이거나 없는 킷이면 기본 킷(default_brand_kit_id)을 씁니다.
    보관된 킷도 ID로 직접 부르면 그대로 돌려줍니다 — 그 킷으로 쓰던 글은 계속
    그 킷으로 다시 생성할 수 있어야 하기 때문입니다.
    """
    merged: Dict[str, Any] = {}
    merged.update(get_app_settings())
    merged.update(get_company_profile())
    kit = _get_kit_row(kit_id) or {}
    merged.update(kit)
    return merged


def get_campaign_brand_kit(campaign: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """글에 연결된 킷으로 get_brand_kit()을 부릅니다."""
    return get_brand_kit((campaign or {}).get("brand_kit_id"))


def save_brand_kit(kit_id: Optional[int] = None, **fields) -> None:
    """값마다 맞는 테이블에 저장합니다 — 킷 값은 `kit_id` 킷에(None이면 기본 킷),
    회사 공통 값은 company_profile에, 앱 설정은 app_settings에."""
    kit_fields = {k: v for k, v in fields.items() if k in BRAND_KIT_FIELDS}
    company_fields = {k: v for k, v in fields.items() if k in COMPANY_FIELDS}
    app_fields = {k: v for k, v in fields.items() if k in APP_SETTINGS_FIELDS}
    unknown = set(fields) - set(kit_fields) - set(company_fields) - set(app_fields)
    if unknown:
        raise KeyError(f"브랜드 킷에 없는 항목: {sorted(unknown)}")
    if company_fields:
        save_company_profile(**company_fields)
    if app_fields:
        save_app_settings(**app_fields)
    if not kit_fields:
        return
    if "name" in kit_fields:
        kit_fields["name"] = _clean_kit_name(kit_fields["name"], exclude_id=kit_id)
    target = kit_id if kit_id is not None else default_brand_kit_id()
    encoded = _encode(kit_fields, _BRAND_KIT_JSON_COLS, _BRAND_KIT_BOOL_COLS)
    assignments = ", ".join(f"{k} = ?" for k in encoded)
    with get_conn() as conn:
        conn.execute(
            f"update brand_kit set {assignments}, updated_at = datetime('now') where id = ?",
            tuple(encoded.values()) + (target,),
        )


def _clean_kit_name(name: Optional[str], exclude_id: Optional[int] = None) -> str:
    """앞뒤 공백을 지우고, 빈 이름과 (보관되지 않은 킷끼리) 같은 이름을 막습니다.
    선택 목록에서 같은 이름 두 개는 구별할 수 없기 때문입니다."""
    cleaned = " ".join((name or "").split())
    if not cleaned:
        raise BrandKitError("킷 이름을 입력해주세요.")
    with get_conn() as conn:
        row = conn.execute(
            "select id from brand_kit where name = ? and is_archived = 0 and id != ?",
            (cleaned, exclude_id if exclude_id is not None else -1),
        ).fetchone()
    if row:
        raise BrandKitError(f"'{cleaned}' 이름의 킷이 이미 있습니다. 다른 이름을 써주세요.")
    return cleaned


def unique_kit_name(base: str) -> str:
    """'기본 복사본', '기본 복사본 2' … 처럼 겹치지 않는 이름을 만듭니다."""
    existing = {k["name"] for k in list_brand_kits()}
    if base not in existing:
        return base
    n = 2
    while f"{base} {n}" in existing:
        n += 1
    return f"{base} {n}"


def create_brand_kit(
    name: str,
    copy_from: Optional[int] = None,
    preset_key: Optional[str] = None,
) -> int:
    """새 킷을 만들고 ID를 돌려줍니다.
    `preset_key`를 주면 분야별 프리셋(core.brand_seed.KIT_PRESETS)으로 채우고,
    아니면 `copy_from` 킷(None이면 기본 킷)을 그대로 복사합니다."""
    cleaned = _clean_kit_name(name)
    source = _get_kit_row(copy_from) or {}
    values = {k: source.get(k) for k in _KIT_COPY_FIELDS if source.get(k) is not None}
    if preset_key:
        from core.brand_seed import KIT_PRESETS

        preset = KIT_PRESETS.get(preset_key)
        if preset:
            values["keyword_weights"] = {}
            values["non_target_keywords"] = []
            for k in _KIT_COPY_FIELDS:
                if k in preset:
                    values[k] = preset[k]
    encoded = _encode(values, _BRAND_KIT_JSON_COLS, _BRAND_KIT_BOOL_COLS)
    cols = ["name", "sort_order", *encoded.keys()]
    with get_conn() as conn:
        next_order = conn.execute("select coalesce(max(sort_order), 0) + 1 as n from brand_kit").fetchone()["n"]
        cur = conn.execute(
            f"insert into brand_kit ({', '.join(cols)}) values ({', '.join('?' * len(cols))})",
            (cleaned, next_order, *encoded.values()),
        )
        return cur.lastrowid


def count_campaigns_using_kit(kit_id: int, unpublished_only: bool = True) -> int:
    sql = "select count(*) as n from campaigns where brand_kit_id = ?"
    if unpublished_only:
        sql += " and status != 'published'"
    with get_conn() as conn:
        return conn.execute(sql, (kit_id,)).fetchone()["n"]


def archive_brand_kit(kit_id: int, move_unpublished_to: Optional[int] = None) -> int:
    """킷을 보관(화면 표기 '삭제')합니다. 행은 지우지 않으므로 restore_brand_kit으로 되살릴 수 있습니다.

    `move_unpublished_to`를 주면 그 킷을 쓰던, 아직 게시되지 않은 글을 그 킷으로 옮기고
    옮긴 글 수를 돌려줍니다. 보관되지 않은 마지막 킷은 보관할 수 없습니다.
    """
    with get_conn() as conn:
        conn.execute("begin immediate")
        active = [r["id"] for r in conn.execute("select id from brand_kit where is_archived = 0")]
        if kit_id not in active:
            return 0
        if len(active) <= 1:
            raise BrandKitError("마지막 남은 브랜드 킷은 삭제할 수 없습니다. 새 킷을 먼저 만들어주세요.")
        moved = 0
        if move_unpublished_to is not None:
            target = conn.execute(
                "select id, name from brand_kit where id = ? and is_archived = 0", (move_unpublished_to,)
            ).fetchone()
            if target is None or target["id"] == kit_id:
                raise BrandKitError("글을 옮길 킷을 다시 골라주세요.")
            moved = conn.execute(
                "update campaigns set brand_kit_id = ?, brand_kit_name = ?, updated_at = datetime('now') "
                "where brand_kit_id = ? and status != 'published'",
                (target["id"], target["name"], kit_id),
            ).rowcount
        conn.execute(
            "update brand_kit set is_archived = 1, updated_at = datetime('now') where id = ?", (kit_id,)
        )
        return moved


def restore_brand_kit(kit_id: int) -> str:
    """보관한 킷을 되살리고 최종 이름을 돌려줍니다. 그 사이 같은 이름의 킷이
    생겼으면 '(되살림)'을 붙여 겹치지 않게 합니다."""
    kit = _get_kit_row(kit_id)
    if not kit or kit.get("id") != kit_id:
        raise BrandKitError("되살릴 킷을 찾지 못했습니다.")
    name = kit.get("name") or DEFAULT_KIT_NAME
    if name in {k["name"] for k in list_brand_kits()}:
        name = unique_kit_name(f"{name} (되살림)")
    with get_conn() as conn:
        conn.execute(
            "update brand_kit set is_archived = 0, name = ?, updated_at = datetime('now') where id = ?",
            (name, kit_id),
        )
    return name


def kit_state_key(base: str, kit_id: int) -> str:
    """킷마다 따로 두는 app_state 키 — 예: kit_state_key("sweep", 3) == "sweep:3"."""
    return f"{base}:{kit_id}"


def append_tone_rule(rule: str, kit_id: Optional[int] = None) -> bool:
    """Adds `rule` as a new "- " bullet at the end of the kit's tone guide.

    Returns False (and changes nothing) if the guide already contains it.
    Backs the workbench's "이 요청을 브랜드 킷에 저장" button: a revision
    request applies to one post only, and marketers were retyping the same
    style request ("문장은 짧게") on every draft.
    """
    rule = " ".join((rule or "").split()).lstrip("-• ").strip()
    if not rule:
        return False
    kit = get_brand_kit(kit_id)
    current = (kit.get("tone_and_manner") or "").rstrip()
    if rule in current:
        return False
    updated = f"{current}\n- {rule}" if current else f"- {rule}"
    save_brand_kit(kit.get("id"), tone_and_manner=updated)
    return True


# --- campaigns --------------------------------------------------------------

def list_campaigns(source_type: Optional[str] = None, statuses: Optional[List[str]] = None,
                   include_archived: bool = False) -> List[Dict[str, Any]]:
    sql = "select * from campaigns"
    clauses, params = [], []
    if not include_archived:
        clauses.append("archived = 0")
    if source_type:
        clauses.append("source_type = ?")
        params.append(source_type)
    if statuses:
        clauses.append("status in (%s)" % ", ".join("?" * len(statuses)))
        params.extend(statuses)
    if clauses:
        sql += " where " + " and ".join(clauses)
    sql += " order by created_at desc"
    with get_conn() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
    return [_decode(r, _CAMPAIGN_JSON_COLS, _CAMPAIGN_BOOL_COLS) for r in rows]


def get_campaign(campaign_id: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("select * from campaigns where id = ?", (campaign_id,)).fetchone()
    return _decode(row, _CAMPAIGN_JSON_COLS, _CAMPAIGN_BOOL_COLS)


def recent_posts(
    exclude_id: Optional[str] = None,
    limit: int = 10,
    brand_kit_id: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Title + body of the most recently touched campaigns that have a body,
    newest first — the history ai_workers/body_variety.py compares against.
    Excludes the campaign being generated, which would match itself.
    When `brand_kit_id` is passed, filters to posts written with that kit so
    cross-domain opening/closing sentences aren't injected into the draft prompt."""
    sql = """
        select id, title, content from campaigns
        where content is not null and trim(content) != '' and id != ?
          and status != 'processing'
    """
    params: list[Any] = [exclude_id or ""]
    if brand_kit_id is not None:
        sql += " and brand_kit_id = ?"
        params.append(brand_kit_id)
    sql += " order by updated_at desc limit ?"
    params.append(limit)
    with get_conn() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
    return [dict(r) for r in rows]


def list_known_source_urls() -> set:
    """Every source_url already in the pipeline — used to dedup keyword news
    search results so the same article isn't re-suggested on every search."""
    with get_conn() as conn:
        rows = conn.execute("select source_url from campaigns where source_url is not null").fetchall()
    return {r["source_url"] for r in rows if r["source_url"]}


def insert_campaign(
    source_type: str,
    source_url: Optional[str] = None,
    title: Optional[str] = None,
    memo: Optional[str] = None,
    status: str = "awaiting_media",
    source_title: Optional[str] = None,
    brand_kit_id: Optional[int] = None,
) -> Dict[str, Any]:
    """`brand_kit_id`가 None이면 기본 킷에 연결합니다."""
    campaign_id = uuid.uuid4().hex
    kit = _get_kit_row(brand_kit_id) or {}
    with get_conn() as conn:
        conn.execute(
            """
            insert into campaigns (id, source_type, source_url, source_title, title, memo, status,
                                   brand_kit_id, brand_kit_name)
            values (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (campaign_id, source_type, source_url, source_title, title, memo, status,
             kit.get("id"), kit.get("name")),
        )
    return get_campaign(campaign_id)


def set_campaign_brand_kit(campaign_id: str, kit_id: int) -> None:
    """글의 킷을 바꾸고 이름 스냅샷도 그 킷의 지금 이름으로 맞춥니다."""
    kit = _get_kit_row(kit_id) or {}
    update_campaign(campaign_id, brand_kit_id=kit.get("id"), brand_kit_name=kit.get("name"))


def update_campaign(campaign_id: str, **fields) -> None:
    if not fields:
        return
    encoded = _encode(fields, _CAMPAIGN_JSON_COLS, _CAMPAIGN_BOOL_COLS)
    assignments = ", ".join(f"{k} = ?" for k in encoded)
    with get_conn() as conn:
        conn.execute(
            f"update campaigns set {assignments}, updated_at = datetime('now') where id = ?",
            tuple(encoded.values()) + (campaign_id,),
        )


class CampaignBusyError(RuntimeError):
    """Another generation/revision is already running for this campaign."""


def begin_processing(campaign_id: str) -> str:
    """Atomically flips a campaign to 'processing' and returns its previous
    status. Raises CampaignBusyError if it is already processing.

    The workbench view is rebuilt from scratch on every navigation, so its
    own "button disabled while running" state doesn't survive leaving the
    screen and coming back — without this check the same campaign could be
    generated twice at once, each run overwriting the other's result.
    `begin immediate` takes the write lock before reading, so two threads
    can't both see a non-processing status.
    """
    with get_conn() as conn:
        conn.execute("begin immediate")
        row = conn.execute("select status from campaigns where id = ?", (campaign_id,)).fetchone()
        if row is None:
            raise RuntimeError(f"campaign {campaign_id} not found")
        if row["status"] == "processing":
            raise CampaignBusyError("이 콘텐츠는 이미 생성·수정 작업이 진행 중입니다. 끝날 때까지 기다려주세요.")
        conn.execute(
            "update campaigns set status = 'processing', publish_error = null, "
            "updated_at = datetime('now') where id = ?",
            (campaign_id,),
        )
        return row["status"]


def recover_interrupted_processing() -> int:
    """Marks campaigns left in 'processing' by a previous app session as
    failed. Generation runs in-process, so at startup nothing can still be
    working on them — without this they would stay 'processing' forever and
    begin_processing would refuse to ever run them again."""
    with get_conn() as conn:
        return conn.execute(
            "update campaigns set status = 'failed', publish_error = ?, updated_at = datetime('now') "
            "where status = 'processing'",
            ("앱이 생성 도중 종료되어 작업이 중단되었습니다. 다시 생성해주세요.",),
        ).rowcount


def mark_sns_stale(campaign_id: str) -> None:
    """Flags the SNS channels as describing an older body — used when the
    marketer edits the body by hand. regenerate_sns clears it."""
    campaign = get_campaign(campaign_id)
    if not campaign:
        return
    report = dict(campaign.get("guardrail_report") or {})
    if not (campaign.get("instagram_caption") or campaign.get("shorts_script")):
        return
    if report.get("sns_stale"):
        return
    report["sns_stale"] = True
    update_campaign(campaign_id, guardrail_report=report)


def delete_campaign(campaign_id: str) -> None:
    with get_conn() as conn:
        conn.execute("delete from campaigns where id = ?", (campaign_id,))


def mark_published(campaign_id: str, url: Optional[str] = None) -> None:
    """게시 완료로 바꾸고 게시 시각을 남깁니다. `url`이 있으면 네이버 글 주소도 저장합니다.

    이미 게시 완료인 글을 다시 게시한 경우에도 시각은 이번 게시로 갱신합니다.
    """
    fields: Dict[str, Any] = {
        "status": "published",
        "publish_error": None,
        "published_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    cleaned = normalize_post_url(url)
    if cleaned:
        fields["published_url"] = cleaned
    update_campaign(campaign_id, **fields)


def normalize_post_url(url: Optional[str]) -> Optional[str]:
    """담당자가 붙여 넣은 주소를 정리합니다. 주소처럼 보이지 않으면 None."""
    cleaned = (url or "").strip()
    if not cleaned:
        return None
    if not cleaned.lower().startswith(("http://", "https://")):
        if cleaned.lower().startswith(("blog.naver.com", "m.blog.naver.com")):
            cleaned = "https://" + cleaned
        else:
            return None
    return cleaned


def set_published_url(campaign_id: str, url: Optional[str]) -> bool:
    """게시 완료 글의 주소를 고칩니다. 빈 값이면 지웁니다. 주소 형식이 아니면 False."""
    if not (url or "").strip():
        update_campaign(campaign_id, published_url=None)
        return True
    cleaned = normalize_post_url(url)
    if not cleaned:
        return False
    update_campaign(campaign_id, published_url=cleaned)
    return True


def reset_generated_content() -> Dict[str, int]:
    """Deletes every campaign, its uploaded-photo records, and the title-
    repetition memory — everything 워크벤치/뉴스 큐레이션/네이버 게시 produce.

    Brand kit, LLM/네이버 API keys, and the keyword/vision caches are
    configuration and infrastructure, not generated content, and are
    deliberately left untouched — this is the counterpart to the brand-kit
    page's now-removed '기준값으로 되돌리기', scoped to content instead of
    settings so it can't silently erase tuning work the way that button did.

    Asset *rows* are cleared here; the files backing them live under
    data/assets and are removed separately by core.storage.clear_all(), which
    the caller is expected to run alongside this — kept apart because one is
    a DB operation and the other touches the filesystem.
    """
    with get_conn() as conn:
        counts = {
            "campaigns": conn.execute("select count(*) as n from campaigns").fetchone()["n"],
            "assets": conn.execute("select count(*) as n from assets").fetchone()["n"],
            "titles": conn.execute("select count(*) as n from title_history").fetchone()["n"],
        }
        conn.execute("delete from campaigns")
        conn.execute("delete from assets")
        conn.execute("delete from title_history")
    return counts


# --- title history ----------------------------------------------------------
# Outlives the campaigns it came from — see the schema comment in core/db.py.

def record_title(title: str, campaign_id: Optional[str] = None) -> None:
    """Records a produced title, replacing this campaign's previous entry.

    Regeneration would otherwise stack one row per attempt, and the variety
    check would end up steering away from titles that were never published.
    Ignores blanks and the 'no title' placeholder so neither pollutes it.
    """
    cleaned = (title or "").strip()
    if not cleaned or cleaned == "제목 미정":
        return
    with get_conn() as conn:
        if campaign_id:
            conn.execute("delete from title_history where campaign_id = ?", (campaign_id,))
        conn.execute(
            "insert into title_history (campaign_id, title) values (?, ?)", (campaign_id, cleaned)
        )


def recent_titles(limit: int = 40) -> List[str]:
    with get_conn() as conn:
        rows = conn.execute(
            "select title from title_history order by id desc limit ?", (limit,)
        ).fetchall()
    return [r["title"] for r in rows]


def title_history_count() -> int:
    with get_conn() as conn:
        return conn.execute("select count(*) as n from title_history").fetchone()["n"]


def clear_title_history() -> None:
    with get_conn() as conn:
        conn.execute("delete from title_history")


def campaign_status_counts() -> Dict[str, int]:
    with get_conn() as conn:
        rows = conn.execute("select status, count(*) as n from campaigns where archived = 0 group by status").fetchall()
    return {r["status"]: r["n"] for r in rows}


# --- 보관함(검색·보관·라벨·용량 정리) ---------------------------------------------

def recent_campaigns(limit: int = 15, include: Optional[str] = None) -> List[Dict[str, Any]]:
    """작업 화면의 글 선택용: 보관하지 않은 글 중 최근 `limit`개(진행 중인 글 먼저, 게시 완료 글은 뒤). `include` 글은 항상 포함."""
    rows = list_campaigns()
    rows.sort(key=lambda c: (c["status"] == "published",))      # 안정 정렬: 같은 그룹 안에서는 최신순 유지
    out = rows[:limit]
    if include and include not in [c["id"] for c in out]:
        extra = get_campaign(include)
        if extra:
            out.append(extra)
    return out


# 이만큼 손대지 않은 진행 중 글은 '멈춘 글'로 본다(대시보드 안내·보관함 필터).
STALE_DAYS = 14
_STALE_SQL = "(status not in ('published', 'failed') and updated_at < datetime('now', ?))"


def stale_campaign_counts(days: int = STALE_DAYS) -> Dict[str, int]:
    """`days`일 넘게 손대지 않은 글의 상태별 수(게시 완료·실패·보관한 글은 뺀다)."""
    with get_conn() as conn:
        rows = conn.execute(f"select status, count(*) as n from campaigns where archived = 0 and {_STALE_SQL} group by status",
                            (f"-{int(days)} days",)).fetchall()
    return {r["status"]: r["n"] for r in rows}


def search_campaigns(query: str = "", status: str = "", archived: str = "no", kit: str = "", label: str = "",
                     has: str = "", sort: str = "new", limit: int = 20, offset: int = 0, stale: bool = False):
    """보관함 목록. 반환: (글 목록, 조건에 맞는 전체 개수).

    status: ''(전체) | awaiting(소재 대기) | processing(대기열 포함) | draft | ready(게시 대기) | published | failed · archived: no(보관 안 한 것) | yes(보관한 것) | all ·
    kit: 브랜드 킷 이름 · label: 라벨 · has: cards | shorts | blog · sort: new | old | touched(손댄 지 오래된 순) | published | title ·
    stale: STALE_DAYS일 넘게 손대지 않은 진행 중 글만"""
    clauses, params = [], []
    if archived == "no":
        clauses.append("archived = 0")
    elif archived == "yes":
        clauses.append("archived = 1")
    if query.strip():
        like = f"%{query.strip()}%"
        clauses.append("(title like ? or memo like ? or content like ? or source_title like ?)")
        params += [like] * 4
    groups = {"awaiting": ("awaiting_media",), "processing": ("queued", "processing"), "draft": ("draft",),
              "ready": ("ready_to_publish",), "published": ("published",), "failed": ("failed",)}
    if status in groups:
        clauses.append("status in (%s)" % ", ".join("?" * len(groups[status])))
        params += list(groups[status])
    if stale:
        clauses.append(_STALE_SQL)
        params.append(f"-{STALE_DAYS} days")
    if kit:
        clauses.append("brand_kit_name = ?")
        params.append(kit)
    if label:
        clauses.append("labels like ?")
        params.append(f'%"{label}"%')
    if has == "cards":
        clauses.append("card_storyboard is not null and card_storyboard != ''")
    elif has == "shorts":
        clauses.append("shorts_video_path is not null and shorts_video_path != ''")
    elif has == "blog":
        clauses.append("content is not null and content != ''")
    where = (" where " + " and ".join(clauses)) if clauses else ""
    order = {"new": "created_at desc", "old": "created_at asc", "touched": "updated_at asc", "published": "published_at desc, created_at desc",
             "title": "title collate nocase asc"}.get(sort, "created_at desc")
    with get_conn() as conn:
        total = conn.execute(f"select count(*) from campaigns{where}", tuple(params)).fetchone()[0]
        rows = conn.execute(f"select * from campaigns{where} order by {order} limit ? offset ?",
                            (*params, int(limit), int(offset))).fetchall()
    return [_decode(r, _CAMPAIGN_JSON_COLS, _CAMPAIGN_BOOL_COLS) for r in rows], total


def set_archived(campaign_ids: List[str], archived: bool) -> int:
    """보관/되살리기. 데이터는 지우지 않는다. 바꾼 글 수를 돌려준다."""
    if not campaign_ids:
        return 0
    with get_conn() as conn:
        cur = conn.execute("update campaigns set archived = ?, updated_at = datetime('now') where id in (%s)"
                           % ", ".join("?" * len(campaign_ids)), (int(bool(archived)), *campaign_ids))
    return cur.rowcount


def set_labels(campaign_id: str, labels: List[str]) -> List[str]:
    clean: List[str] = []
    for raw in labels:
        t = " ".join(str(raw).replace('"', "").split())[:20]
        if t and t not in clean:
            clean.append(t)
    update_campaign(campaign_id, labels=clean)
    return clean


def all_labels() -> List[str]:
    """쓰고 있는 라벨 전체(가나다순)."""
    seen = set()
    with get_conn() as conn:
        for (raw,) in conn.execute("select labels from campaigns where labels != '[]'"):
            seen.update(loads(raw, []))
    return sorted(seen)


def campaign_brand_kit_names() -> List[str]:
    with get_conn() as conn:
        return [r[0] for r in conn.execute("select distinct brand_kit_name from campaigns "
                                           "where brand_kit_name is not null and brand_kit_name != '' order by 1")]


# --- assets -----------------------------------------------------------------

_ASSET_JSON_COLS = {"tags": []}
_ASSET_BOOL_COLS = ("is_favorite", "is_style_ref", "is_hidden")
_VIDEO_SUFFIX_SQL = (
    "lower(rel_path) not like '%.mp4' and lower(rel_path) not like '%.mov' "
    "and lower(rel_path) not like '%.webm' and lower(rel_path) not like '%.m4v'"
)


def _decode_asset(row) -> Optional[Dict[str, Any]]:
    return _decode(row, _ASSET_JSON_COLS, _ASSET_BOOL_COLS)


def register_asset(
    rel_path: str, filename: str, sha256: str, width: int, height: int, byte_size: int,
    *, source: str = "user", category: str = "", tags: Optional[List[str]] = None,
    is_favorite: bool = False, prompt: Optional[str] = None,
    model_id: Optional[str] = None, cost_usd: Optional[float] = None,
) -> str:
    asset_id = uuid.uuid4().hex
    clean_tags = list(dict.fromkeys(str(t).strip() for t in (tags or []) if str(t).strip()))
    src = source if source in ("user", "ai") else "user"
    with get_conn() as conn:
        conn.execute(
            """
            insert into assets (
                id, rel_path, filename, sha256, width, height, byte_size,
                source, category, tags, is_favorite, prompt, model_id, cost_usd
            )
            values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            on conflict(rel_path) do nothing
            """,
            (
                asset_id, rel_path, filename, sha256, width, height, byte_size,
                src, (category or "").strip(), dumps(clean_tags), 1 if is_favorite else 0,
                prompt, model_id, cost_usd,
            ),
        )
    return asset_id


def list_assets(limit: int = 200) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "select * from assets order by created_at desc limit ?", (limit,)
        ).fetchall()
    return [_decode_asset(r) for r in rows]


def search_assets(
    query: str = "",
    source: str = "",
    category: str = "",
    favorite_only: bool = False,
    kind: str = "image",
    limit: int = 120,
    offset: int = 0,
    hidden: bool = False,
) -> Tuple[List[Dict[str, Any]], int]:
    """보관함 검색. 숨긴 이미지는 빼고(`hidden=True`면 숨긴 이미지만) 돌려준다 — 자동 배치·고르기 창에도 안 나온다."""
    clauses: List[str] = ["coalesce(is_hidden, 0) = ?"]
    params: List[Any] = [1 if hidden else 0]
    if kind == "image":
        clauses.append(f"({_VIDEO_SUFFIX_SQL})")
    elif kind == "video":
        clauses.append(f"not ({_VIDEO_SUFFIX_SQL})")
    # kind == "any": 이미지·동영상 모두(숨긴 항목 보기 등)
    if source in ("user", "ai"):
        clauses.append("source = ?")
        params.append(source)
    if (category or "").strip():
        clauses.append("category = ?")
        params.append(category.strip())
    if favorite_only:
        clauses.append("is_favorite = 1")
    q = (query or "").strip().lower()
    if q:
        clauses.append("(lower(coalesce(filename,'')) like ? or lower(coalesce(tags,'')) like ? or lower(coalesce(prompt,'')) like ? or lower(coalesce(category,'')) like ?)")
        like = f"%{q}%"
        params.extend([like, like, like, like])
    where = ("where " + " and ".join(clauses)) if clauses else ""
    with get_conn() as conn:
        total = conn.execute(f"select count(*) from assets {where}", params).fetchone()[0]
        rows = conn.execute(
            f"select * from assets {where} order by is_style_ref desc, is_favorite desc, created_at desc, rowid desc limit ? offset ?",
            (*params, limit, offset),
        ).fetchall()
    return [_decode_asset(r) for r in rows], int(total)


def update_asset(asset_id: str, **fields) -> None:
    allowed = ("filename", "category", "tags", "is_favorite", "is_hidden")
    unknown = set(fields) - set(allowed)
    if unknown:
        raise KeyError(f"assets에 없는 항목: {sorted(unknown)}")
    if not fields:
        return
    clean = dict(fields)
    if "tags" in clean:
        clean["tags"] = list(dict.fromkeys(str(t).strip() for t in (clean["tags"] or []) if str(t).strip()))
    if "category" in clean:
        clean["category"] = (clean["category"] or "").strip()
    encoded = _encode(clean, _ASSET_JSON_COLS, _ASSET_BOOL_COLS)
    assignments = ", ".join(f"{k} = ?" for k in encoded)
    with get_conn() as conn:
        conn.execute(f"update assets set {assignments} where id = ?", (*encoded.values(), asset_id))


def set_style_ref_asset(asset_id: Optional[str]) -> Optional[str]:
    rel_path: Optional[str] = None
    with get_conn() as conn:
        conn.execute("update assets set is_style_ref = 0 where is_style_ref != 0")
        if asset_id:
            row = conn.execute("select rel_path from assets where id = ?", (asset_id,)).fetchone()
            if row:
                rel_path = row["rel_path"]
                conn.execute("update assets set is_style_ref = 1 where id = ?", (asset_id,))
    save_app_settings(image_style_ref_path=rel_path)
    return rel_path


def get_style_ref_asset() -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("select * from assets where is_style_ref = 1 limit 1").fetchone()
    if row:
        return _decode_asset(row)
    rel = (get_app_settings().get("image_style_ref_path") or "").strip()
    return find_asset_by_rel_path(rel) if rel else None


def hide_asset(asset_id: str, hidden: bool = True) -> None:
    """보관함 목록·고르기 창에서 숨기거나 다시 보이게 한다(파일과 그 그림을 쓰는 글은 그대로).
    스타일 기준 그림을 숨기면 기준 지정도 푼다 — 안 보이는 그림이 몰래 모든 생성에 붙지 않게."""
    update_asset(asset_id, is_hidden=hidden)
    if hidden:
        with get_conn() as conn:
            row = conn.execute("select is_style_ref from assets where id = ?", (asset_id,)).fetchone()
        if row and row["is_style_ref"]:
            set_style_ref_asset(None)


def increment_asset_usage(rel_path: str) -> None:
    if not rel_path:
        return
    with get_conn() as conn:
        conn.execute("update assets set used_count = coalesce(used_count, 0) + 1 where rel_path = ?", (rel_path,))


# 그림 파일을 가리킬 수 있는 글 칸: 블로그 사진·카드 전용 사진 목록, 본문의 [IMAGE: …], 카드 기획(보관함에서 바로
# 배치한 그림·AI 이미지의 절대 경로), 쇼츠 대본(장면별 미디어).
_ASSET_REF_COLS = ("storage_file_paths", "card_photo_paths", "content", "card_storyboard", "shorts_script")


def _asset_users(conn, rel_path: str) -> List[Dict[str, Any]]:
    if not rel_path:
        return []
    # 카드 기획은 경로를 JSON 문자열로 담아 윈도 경로의 역슬래시가 두 겹으로 저장되므로 파일 이름(내용 해시라 겹치지 않음)으로도 찾는다.
    needles = list(dict.fromkeys([rel_path, rel_path.replace("\\", "/").rsplit("/", 1)[-1]]))
    where = " or ".join(f"coalesce({c},'') like ?" for c in _ASSET_REF_COLS for _ in needles)
    params = [f"%{n}%" for _ in _ASSET_REF_COLS for n in needles]
    rows = conn.execute(f"select id, title, memo, archived from campaigns where {where}", params).fetchall()
    return [dict(r) for r in rows]


def asset_users(rel_path: str) -> List[Dict[str, Any]]:
    """이 그림 파일을 쓰고 있는 글(id·title·memo·archived). 보관함에서 지우기 전에 보여 주고, 파일을 남길지 정한다."""
    with get_conn() as conn:
        return _asset_users(conn, rel_path)


def delete_asset(asset_id: str, remove_file: bool = True) -> bool:
    with get_conn() as conn:
        row = conn.execute("select * from assets where id = ?", (asset_id,)).fetchone()
        if not row:
            return False
        rel_path = row["rel_path"]
        was_ref = bool(row["is_style_ref"])
        in_use = bool(_asset_users(conn, rel_path))
        conn.execute("delete from assets where id = ?", (asset_id,))
    cur_ref = get_app_settings().get("image_style_ref_path")
    if was_ref or cur_ref == rel_path:
        save_app_settings(image_style_ref_path=None)
    if remove_file and not in_use:
        try:
            (ASSETS_DIR / rel_path).unlink(missing_ok=True)
        except OSError:
            pass
    return True


def vault_stats() -> Dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute(
            f"""
            select
                sum(case when v and img then 1 else 0 end) as total,
                sum(case when v and img and source = 'user' then 1 else 0 end) as user_count,
                sum(case when v and img and source = 'ai' then 1 else 0 end) as ai_count,
                sum(case when v and img and is_favorite = 1 then 1 else 0 end) as favorite_count,
                coalesce(sum(case when source = 'ai' then cost_usd else 0 end), 0.0) as total_ai_cost_usd,
                sum(case when v then 0 else 1 end) as hidden_count,
                sum(case when v and not img and source = 'ai' then 1 else 0 end) as ai_video_count
            from (select *, coalesce(is_hidden, 0) = 0 as v, ({_VIDEO_SUFFIX_SQL}) as img from assets)
            """
        ).fetchone()
    return {
        "total": int((row["total"] if row else 0) or 0),
        "user_count": int((row["user_count"] if row else 0) or 0),
        "ai_count": int((row["ai_count"] if row else 0) or 0),
        "favorite_count": int((row["favorite_count"] if row else 0) or 0),
        "total_ai_cost_usd": float((row["total_ai_cost_usd"] if row else 0.0) or 0.0),
        "ai_video_count": int((row["ai_video_count"] if row else 0) or 0),
        "hidden_count": int((row["hidden_count"] if row else 0) or 0),
    }


def find_asset_by_rel_path(rel_path: str) -> Optional[Dict[str, Any]]:
    # rel_path is UNIQUE (core/db.py), so this is an index lookup.
    with get_conn() as conn:
        row = conn.execute("select * from assets where rel_path = ?", (rel_path,)).fetchone()
    return _decode_asset(row)


def find_asset_by_sha256(sha256: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("select * from assets where sha256 = ? limit 1", (sha256,)).fetchone()
    return _decode_asset(row)


# --- vision cache -----------------------------------------------------------

def get_cached_caption(image_sha256: str, prompt_version: str, quality: str) -> Optional[str]:
    with get_conn() as conn:
        row = conn.execute(
            "select caption from vision_cache where image_sha256 = ? and prompt_version = ? and quality = ?",
            (image_sha256, prompt_version, quality),
        ).fetchone()
    return row["caption"] if row else None


def put_cached_caption(image_sha256: str, prompt_version: str, quality: str, caption: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            insert into vision_cache (image_sha256, prompt_version, quality, caption)
            values (?, ?, ?, ?)
            on conflict(image_sha256, prompt_version, quality) do update set caption = excluded.caption
            """,
            (image_sha256, prompt_version, quality, caption),
        )


def clear_vision_cache() -> int:
    with get_conn() as conn:
        cur = conn.execute("delete from vision_cache")
        return cur.rowcount


def vision_cache_size() -> int:
    with get_conn() as conn:
        return conn.execute("select count(*) as n from vision_cache").fetchone()["n"]


# --- naver api hub ----------------------------------------------------------

def get_naver_api_settings() -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("select * from naver_api_settings where id = 1").fetchone()
    return dict(row) if row else None


def save_naver_api_settings(
    encrypted_client_id: str, encrypted_client_secret: str, daily_call_cap: int
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            insert into naver_api_settings
                (id, encrypted_client_id, encrypted_client_secret, daily_call_cap, updated_at)
            values (1, ?, ?, ?, datetime('now'))
            on conflict(id) do update set
                encrypted_client_id = excluded.encrypted_client_id,
                encrypted_client_secret = excluded.encrypted_client_secret,
                daily_call_cap = excluded.daily_call_cap,
                updated_at = datetime('now')
            """,
            (encrypted_client_id, encrypted_client_secret, daily_call_cap),
        )


def delete_naver_api_settings() -> None:
    with get_conn() as conn:
        conn.execute("delete from naver_api_settings where id = 1")


def get_searchad_settings() -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("select * from searchad_settings where id = 1").fetchone()
    return dict(row) if row else None


def save_searchad_settings(
    encrypted_customer_id: str, encrypted_api_key: str, encrypted_secret_key: str
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            insert into searchad_settings
                (id, encrypted_customer_id, encrypted_api_key, encrypted_secret_key, updated_at)
            values (1, ?, ?, ?, datetime('now'))
            on conflict(id) do update set
                encrypted_customer_id = excluded.encrypted_customer_id,
                encrypted_api_key = excluded.encrypted_api_key,
                encrypted_secret_key = excluded.encrypted_secret_key,
                updated_at = datetime('now')
            """,
            (encrypted_customer_id, encrypted_api_key, encrypted_secret_key),
        )


def delete_searchad_settings() -> None:
    with get_conn() as conn:
        conn.execute("delete from searchad_settings where id = 1")


def get_cached_metric(keyword: str, metric: str, max_age_days: int) -> Optional[str]:
    """Cached value, or None if absent or older than `max_age_days`.

    Expiry is applied in SQL rather than by deleting rows on a schedule: a
    miss on a stale row is immediately overwritten by put_cached_metric, so
    the table self-prunes without a background job.
    """
    with get_conn() as conn:
        row = conn.execute(
            """
            select value from keyword_cache
            where keyword = ? and metric = ?
              and fetched_at > datetime('now', ?)
            """,
            (keyword, metric, f"-{max_age_days} days"),
        ).fetchone()
    return row["value"] if row else None


def get_app_state(key: str, default: Any = None) -> Any:
    """JSON blob parked by a multi-step screen — see the app_state DDL."""
    with get_conn() as conn:
        row = conn.execute("select value from app_state where key = ?", (key,)).fetchone()
    if not row:
        return default
    return loads(row["value"], default)


def set_app_state(key: str, value: Any) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            insert into app_state (key, value) values (?, ?)
            on conflict(key) do update set value = excluded.value,
                                           updated_at = datetime('now')
            """,
            (key, dumps(value)),
        )


def clear_app_state(key: str) -> None:
    with get_conn() as conn:
        conn.execute("delete from app_state where key = ?", (key,))


def app_state_age_days(key: str) -> Optional[float]:
    with get_conn() as conn:
        row = conn.execute(
            "select (julianday('now') - julianday(updated_at)) as age from app_state where key = ?",
            (key,),
        ).fetchone()
    return float(row["age"]) if row and row["age"] is not None else None


def cached_metric_age_days(keyword: str, metric: str) -> Optional[float]:
    """How old the cached value is, in days, or None if it was never fetched.

    `get_cached_metric` deliberately can't answer this: it returns None for
    "absent" and "stale" alike, which is right for a reader that just wants a
    usable number but useless for telling the marketer *why* scoring stopped
    working. Expiry is silent everywhere else in this pipeline, and silence is
    exactly the failure mode — see keyword_research.pool_freshness.
    """
    with get_conn() as conn:
        row = conn.execute(
            """
            select (julianday('now') - julianday(fetched_at)) as age
            from keyword_cache where keyword = ? and metric = ?
            """,
            (keyword, metric),
        ).fetchone()
    return float(row["age"]) if row and row["age"] is not None else None


def put_cached_metric(keyword: str, metric: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            insert into keyword_cache (keyword, metric, value, fetched_at)
            values (?, ?, ?, datetime('now'))
            on conflict(keyword, metric) do update set
                value = excluded.value,
                fetched_at = datetime('now')
            """,
            (keyword, metric, value),
        )


def clear_keyword_cache() -> int:
    with get_conn() as conn:
        return conn.execute("delete from keyword_cache").rowcount


def keyword_cache_size() -> int:
    with get_conn() as conn:
        return conn.execute("select count(*) as n from keyword_cache").fetchone()["n"]


def log_naver_call(path: str, ok: bool) -> None:
    with get_conn() as conn:
        conn.execute(
            "insert into naver_api_calls (path, ok) values (?, ?)", (path, int(ok))
        )


def naver_calls_today() -> int:
    """Calls made since local midnight — the number the daily cap is checked against."""
    with get_conn() as conn:
        return conn.execute(
            "select count(*) as n from naver_api_calls where date(ts, 'localtime') = date('now', 'localtime')"
        ).fetchone()["n"]


# --- usage log --------------------------------------------------------------

# 지금 돌고 있는 생성 작업의 글 ID. content_writer가 usage_scope()로 감싸 두면, 그 안에서
# 일어난 LLM 호출이 어느 글의 비용인지 기록됩니다. 스레드풀로 넘길 때는 호출하는 쪽이
# contextvars.copy_context()로 넘겨야 합니다(ThreadPoolExecutor는 컨텍스트를 물려주지 않음).
_USAGE_CAMPAIGN: contextvars.ContextVar = contextvars.ContextVar("usage_campaign", default=None)


@contextmanager
def usage_scope(campaign_id: Optional[str]) -> Iterator[None]:
    token = _USAGE_CAMPAIGN.set(campaign_id)
    try:
        yield
    finally:
        _USAGE_CAMPAIGN.reset(token)


def current_usage_campaign() -> Optional[str]:
    return _USAGE_CAMPAIGN.get()


def _price_row(conn, vendor: Optional[str], model: Optional[str]):
    if not vendor or not model:
        return None
    return conn.execute(
        "select * from model_prices where vendor = ? and model = ?", (vendor, model)
    ).fetchone()


def compute_cost_usd(price, input_tokens: int, output_tokens: int, cached_input_tokens: int = 0) -> Optional[float]:
    """100만 토큰당 단가로 계산한 금액. 단가가 없으면 None ('단가 미등록' — 0원이 아닙니다).

    `input_tokens`는 캐시 입력을 포함한 전체 입력입니다. 캐시 단가가 비어 있으면
    캐시 입력도 일반 입력 단가로 셉니다.
    """
    if price is None:
        return None
    cached = max(0, min(int(cached_input_tokens or 0), int(input_tokens or 0)))
    fresh = max(0, int(input_tokens or 0) - cached)
    cached_rate = price["cached_input_per_mtok"]
    if cached_rate is None:
        cached_rate = price["input_per_mtok"]
    return (
        fresh * price["input_per_mtok"]
        + cached * cached_rate
        + int(output_tokens or 0) * price["output_per_mtok"]
    ) / 1_000_000


def log_usage(
    kind: str,
    vendor: Optional[str] = None,
    model: Optional[str] = None,
    image_count: int = 0,
    cache_hits: int = 0,
    est_input_tokens: int = 0,
    est_output_tokens: int = 0,
    est_saved_tokens: int = 0,
    note: Optional[str] = None,
    cached_input_tokens: int = 0,
    campaign_id: Optional[str] = None,
    seconds: float = 0.0,
    image_size: str = "1K",
    cost_usd: Optional[float] = None,
) -> None:
    """cost_usd: 호출 측이 단가표로 이미 계산한 금액(예: 해상도별 영상 1초 단가) — 주면 그 값을 그대로 기록한다."""
    campaign_id = campaign_id or current_usage_campaign()
    with get_conn() as conn:
        price = _price_row(conn, vendor, model)
        cost = compute_cost_usd(price, est_input_tokens, est_output_tokens, cached_input_tokens)
        entry = find_model(vendor, model) if (kind == "image" and image_count and vendor and model) else None
        unit = image_unit_price(entry, image_size)
        if entry and unit is not None:
            # 공식 가격표가 '입력은 100만 토큰당, 이미지 출력은 장당, 글자·추론 출력은 100만 토큰당'인 모델:
            # 이미지 토큰은 장당 단가에 들어 있으므로 세지 않고(이중 계산 방지), 그 위의 글자·추론 출력 토큰만 출력 단가로 센다.
            per_img_tokens = IMAGE_OUTPUT_TOKENS.get((image_size or "1K").upper(), IMAGE_1K_OUTPUT_TOKENS)
            text_out = max(0, int(est_output_tokens or 0) - per_img_tokens * int(image_count))
            tokens = compute_cost_usd(price, est_input_tokens, text_out, cached_input_tokens) if price else 0.0
            cost = (tokens or 0.0) + image_count * unit
        elif cost is None and kind in MEDIA_COST_KINDS:
            cost = media_cost_usd(vendor, model, image_count, seconds)
        if cost_usd is not None:
            cost = float(cost_usd)
        # 절감 토큰은 '안 보낸 입력'이라 입력 단가로 셉니다.
        saved_cost = (est_saved_tokens * price["input_per_mtok"] / 1_000_000) if (price and est_saved_tokens) else None
        conn.execute(
            """
            insert into usage_log (kind, vendor, model, image_count, cache_hits,
                                   est_input_tokens, est_output_tokens, est_saved_tokens, note,
                                   campaign_id, cached_input_tokens, cost_usd, saved_cost_usd, media_seconds)
            values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (kind, vendor, model, image_count, cache_hits,
             est_input_tokens, est_output_tokens, est_saved_tokens, note,
             campaign_id, cached_input_tokens, cost, saved_cost, float(seconds or 0)),
        )


# --- prices · exchange rate · budget ----------------------------------------

USD_KRW_STATE_KEY = "usd_krw"
BUDGET_STATE_KEY = "usage_budget"
# 환율 기본값. 실제 환율이 아니라 시작값이며, 화면에서 고쳐 쓰라고 안내합니다.
DEFAULT_USD_KRW = 1400.0
BUDGET_WARN_LEVELS = (70, 90)


def list_model_prices() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("select * from model_prices order by vendor, model").fetchall()
    return [dict(r) for r in rows]


def get_model_price(vendor: str, model: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = _price_row(conn, vendor, model)
    return dict(row) if row else None


def save_model_price(
    vendor: str,
    model: str,
    input_per_mtok: float,
    output_per_mtok: float,
    cached_input_per_mtok: Optional[float] = None,
) -> int:
    """단가를 저장하고, 그 모델의 '단가 미등록'(금액 없음) 기록을 이 단가로 한 번 채웁니다.

    이미 금액이 있는 기록은 그때 단가로 계산한 값이라 건드리지 않습니다 — 단가를 바꿔도
    과거 금액이 바뀌지 않게. 돌려주는 값은 새로 채운 기록 수입니다.
    """
    vendor, model = (vendor or "").strip(), (model or "").strip()
    if not vendor or not model:
        raise ValueError("벤더와 모델 이름이 필요합니다.")
    for value in (input_per_mtok, output_per_mtok, cached_input_per_mtok):
        if value is not None and value < 0:
            raise ValueError("단가는 0 이상이어야 합니다.")
    with get_conn() as conn:
        conn.execute(
            """
            insert into model_prices (vendor, model, input_per_mtok, output_per_mtok, cached_input_per_mtok)
            values (?, ?, ?, ?, ?)
            on conflict (vendor, model) do update set
                input_per_mtok = excluded.input_per_mtok,
                output_per_mtok = excluded.output_per_mtok,
                cached_input_per_mtok = excluded.cached_input_per_mtok,
                updated_at = datetime('now')
            """,
            (vendor, model, float(input_per_mtok), float(output_per_mtok),
             None if cached_input_per_mtok is None else float(cached_input_per_mtok)),
        )
        return backfill_unpriced_usage(conn, vendor, model)


def backfill_unpriced_usage(conn, vendor: str, model: str) -> int:
    """그 모델의 '단가 미등록' 기록을 지금 단가로 한 번 채우고, 채운 기록 수를 돌려줍니다.
    호출하는 쪽의 연결(트랜잭션) 안에서 돕니다 — core/transfer.py의 가져오기도 씁니다."""
    price = _price_row(conn, vendor, model)
    if price is None:
        return 0
    rows = conn.execute(
        "select id, est_input_tokens, est_output_tokens, cached_input_tokens, est_saved_tokens "
        "from usage_log where vendor = ? and model = ? and cost_usd is null",
        (vendor, model),
    ).fetchall()
    for r in rows:
        cost = compute_cost_usd(price, r["est_input_tokens"], r["est_output_tokens"], r["cached_input_tokens"])
        saved = (r["est_saved_tokens"] * price["input_per_mtok"] / 1_000_000) if r["est_saved_tokens"] else None
        conn.execute("update usage_log set cost_usd = ?, saved_cost_usd = ? where id = ?", (cost, saved, r["id"]))
    return len(rows)


def delete_model_price(vendor: str, model: str) -> None:
    """단가만 지웁니다. 이미 계산된 과거 금액은 그대로 둡니다."""
    with get_conn() as conn:
        conn.execute("delete from model_prices where vendor = ? and model = ?", (vendor, model))


def usage_models() -> List[Dict[str, Any]]:
    """단가 표에 보여 줄 (벤더, 모델) — 실제로 호출된 모델 + 등록된 LLM 모델 + 단가가 있는 모델."""
    with get_conn() as conn:
        seen = conn.execute(
            "select distinct vendor, model from usage_log where vendor is not null and model is not null"
        ).fetchall()
        registered = conn.execute("select vendor, model_name as model from llm_settings").fetchall()
        priced = conn.execute("select vendor, model from model_prices").fetchall()
        listed = conn.execute("select vendor, model_id as model from model_registry").fetchall()
    out, keys = [], set()
    for r in list(seen) + list(registered) + list(priced) + list(listed):
        key = (r["vendor"], r["model"])
        if key not in keys and key[0] and key[1]:
            keys.add(key)
            out.append({"vendor": key[0], "model": key[1]})
    return sorted(out, key=lambda x: (x["vendor"], x["model"]))


def get_usd_krw() -> float:
    value = (get_app_state(USD_KRW_STATE_KEY) or {}).get("value")
    try:
        rate = float(value)
    except (TypeError, ValueError):
        return DEFAULT_USD_KRW
    return rate if rate > 0 else DEFAULT_USD_KRW


def set_usd_krw(rate: float) -> None:
    if rate is None or float(rate) <= 0:
        raise ValueError("환율은 0보다 커야 합니다.")
    set_app_state(USD_KRW_STATE_KEY, {"value": float(rate)})


def get_monthly_budget_krw() -> Optional[float]:
    value = (get_app_state(BUDGET_STATE_KEY) or {}).get("monthly_krw")
    try:
        budget = float(value)
    except (TypeError, ValueError):
        return None
    return budget if budget > 0 else None


def set_monthly_budget_krw(amount: Optional[float]) -> None:
    """월 예산(원). None이나 0이면 예산 경고를 끕니다."""
    if not amount or float(amount) <= 0:
        set_app_state(BUDGET_STATE_KEY, {"monthly_krw": None})
        return
    set_app_state(BUDGET_STATE_KEY, {"monthly_krw": float(amount)})


_COST_SELECT = """
    count(*)                                        as calls,
    coalesce(sum(est_input_tokens), 0)              as input_tokens,
    coalesce(sum(est_output_tokens), 0)             as output_tokens,
    coalesce(sum(cached_input_tokens), 0)           as cached_input_tokens,
    coalesce(sum(est_saved_tokens), 0)              as saved_tokens,
    coalesce(sum(cost_usd), 0)                      as cost_usd,
    coalesce(sum(saved_cost_usd), 0)                as saved_cost_usd,
    coalesce(sum(case when cost_usd is null and (est_input_tokens + est_output_tokens) > 0
                      then 1 else 0 end), 0)        as unpriced_calls
"""


def _cost_summary(where: str = "", params: tuple = ()) -> Dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute(f"select {_COST_SELECT} from usage_log {where}", params).fetchone()
    out = dict(row)
    rate = get_usd_krw()
    out["cost_krw"] = out["cost_usd"] * rate
    out["saved_cost_krw"] = out["saved_cost_usd"] * rate
    return out


def cost_today() -> Dict[str, Any]:
    return _cost_summary("where date(ts, 'localtime') = date('now', 'localtime')")


def cost_this_month() -> Dict[str, Any]:
    return _cost_summary("where strftime('%Y-%m', ts, 'localtime') = strftime('%Y-%m', 'now', 'localtime')")


def cost_all_time() -> Dict[str, Any]:
    return _cost_summary()


def cost_for_campaign(campaign_id: str, since_id: Optional[int] = None) -> Dict[str, Any]:
    """한 글의 비용. `since_id`를 주면 그 기록 뒤의 호출만(=이번 생성 실행만) 셉니다."""
    if since_id is None:
        return _cost_summary("where campaign_id = ?", (campaign_id,))
    return _cost_summary("where campaign_id = ? and id > ?", (campaign_id, since_id))


def last_usage_id() -> int:
    with get_conn() as conn:
        return conn.execute("select coalesce(max(id), 0) as n from usage_log").fetchone()["n"]


def cost_by_model() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            f"select vendor, model, {_COST_SELECT} from usage_log group by vendor, model "
            "order by cost_usd desc, calls desc"
        ).fetchall()
    rate = get_usd_krw()
    out = []
    for r in rows:
        d = dict(r)
        d["cost_krw"] = d["cost_usd"] * rate
        out.append(d)
    return out


def generated_post_count() -> int:
    """생성이 끝난 글 수(초안 이후 단계) — 글 1건당 평균 금액의 분모."""
    with get_conn() as conn:
        return conn.execute(
            "select count(*) as n from campaigns where status in ('draft', 'ready_to_publish', 'published')"
        ).fetchone()["n"]


def budget_status() -> Dict[str, Any]:
    """이번 달 사용액이 월 예산의 몇 %인지. 예산이 없으면 level=None.

    level: None(예산 없음 또는 70% 미만) · 70 · 90 · 100(초과).
    """
    budget = get_monthly_budget_krw()
    month = cost_this_month()
    spent = month["cost_krw"]
    out = {"budget_krw": budget, "spent_krw": spent, "ratio": None, "level": None,
           "unpriced_calls": month["unpriced_calls"]}
    if not budget:
        return out
    ratio = spent / budget
    out["ratio"] = ratio
    if ratio >= 1:
        out["level"] = 100
    else:
        for lvl in reversed(BUDGET_WARN_LEVELS):
            if ratio * 100 >= lvl:
                out["level"] = lvl
                break
    return out


def budget_message(status: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """예산 경고 문구 (경고할 것이 없으면 None). 대시보드·워크벤치·사용량 탭이 같은 문구를 씁니다."""
    st = status or budget_status()
    if not st.get("level"):
        return None
    pct = st["ratio"] * 100
    head = "⛔ 이번 달 AI 사용 예산을 넘었습니다" if st["level"] >= 100 else f"⚠️ 이번 달 AI 사용 예산의 {st['level']}%를 넘었습니다"
    return (f"{head} — 약 {st['spent_krw']:,.0f}원 / 예산 {st['budget_krw']:,.0f}원 ({pct:.0f}%). "
            "생성은 계속할 수 있습니다. 금액은 등록한 단가로 계산한 추정값입니다.")


def usage_totals() -> Dict[str, int]:
    with get_conn() as conn:
        row = conn.execute(
            """
            select
                coalesce(sum(est_input_tokens), 0)  as input_tokens,
                coalesce(sum(est_output_tokens), 0) as output_tokens,
                coalesce(sum(est_saved_tokens), 0)  as saved_tokens,
                coalesce(sum(image_count), 0)       as images,
                coalesce(sum(cache_hits), 0)        as cache_hits,
                count(*)                            as calls
            from usage_log
            """
        ).fetchone()
    return dict(row)


def recent_usage(limit: int = 30) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("select * from usage_log order by id desc limit ?", (limit,)).fetchall()
    return [dict(r) for r in rows]
