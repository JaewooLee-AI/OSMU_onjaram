"""데이터 옮기기 — 한 PC에서 세팅한 브랜드 킷·회사 설정·API 키·AI 단가·키워드 측정값·제목 이력을
파일 하나(.osmu)로 내보내고 다른 담당자 PC에서 가져온다.

같은 엔진을 쓰는 OSMU_osw의 📦 데이터 옮기기(2026-10-21)를 이 앱의 구조에 맞춰 옮긴 것이다.
이 앱은 서버 없이 PC마다 데이터를 따로 저장하므로, 담당자가 여럿이면 각자 키를 넣고 브랜드 킷을
맞춰야 한다. 데이터 폴더를 통째로 복사하면 받는 PC의 글·사진·사용 기록까지 덮어쓰므로, 이 파일은
고른 항목만 담고 가져올 때도 그 항목만 바꾼다.

OSMU_osw와 다른 점:
- 브랜드 킷이 여러 개다. 보관하지 않은 킷을 전부 담고, 받는 PC에서는 **킷 이름**으로 맞춘다
  (같은 이름의 킷은 내용을 바꾸고, 없으면 새로 만든다). 킷 ID는 PC마다 다르므로 옮기지 않는다 —
  받는 PC의 글·주제·반복 규칙이 들고 있는 킷 ID가 그대로 유효해야 한다. 받는 PC에만 있는 킷은 그대로 둔다.
- 회사 공통 값(company_profile)과 앱 설정(app_settings)은 브랜드 킷과 테이블이 다르므로 따로 고른다.
- 기능 보완 v2의 AI 단가(model_prices)·환율·월 예산, 제목 이력(title_history)도 고를 수 있다.
- 가져오기는 한 트랜잭션이다. 중간에 실패하면 아무것도 바뀌지 않고, 바꾸기 직전에 받는 PC의
  DB를 데이터 폴더의 backups/에 복사해 둔다.
- 다른 앱(OSMU_osw 등)이 만든 파일은 형식 이름이 달라 받지 않는다 — 다른 회사의 브랜드 킷이 섞이면 안 된다.

API 키는 각 PC의 마스터 키(데이터 폴더의 .master_key)로 암호화되어 있어 그대로 옮기면 다른 PC에서
열리지 않는다. 그래서 내보낼 때 평문으로 풀어 **내보내는 사람이 정한 비밀번호**로 다시 암호화하고
(PBKDF2-HMAC-SHA256 → AES-256-GCM), 가져올 때 그 비밀번호로 풀어 받는 PC의 마스터 키로 다시
암호화해 저장한다. 마스터 키 파일 자체는 절대 옮기지 않는다.
"""
from __future__ import annotations

import base64
import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from core import crypto_utils, repo
from core.db import ASSETS_DIR, DATA_DIR, DB_PATH, DEFAULT_KIT_NAME, dumps, get_conn

FORMAT = "osmu-onjaram-transfer"
# 같은 엔진을 쓰는 다른 앱이 만든 파일 — 형식은 비슷하지만 다른 회사의 데이터다.
_OTHER_APP_FORMATS = {"osmu-transfer"}
VERSION = 1
FILE_EXTENSION = "osmu"
_KDF_ITERATIONS = 390_000
MIN_PASSWORD_LENGTH = 6
BACKUP_DIR_NAME = "backups"
_BACKUP_KEEP = 5

PARTS = {
    "brand_kits": "브랜드 킷 — 사업 분야별 킷 전부 (페르소나·톤앤매너·핵심 팩트·샘플·용어집·SEO 키워드·서식 기본값)",
    "company": "회사 공통·앱 설정 — 계정·금기어 사전·가드레일·기본 생성 모델·사진 분석·생성 채널·네이버 서식 방식",
    "api_keys": "API 키 — LLM 벤더·네이버 API HUB·검색광고 (비밀번호로 암호화)",
    "models": "모델 등록 — 모델 이름·버전·용도·이미지/영상 단가와 기능별 모델 지정",
    "cost_settings": "AI 비용 설정 — 모델 단가·환율·월 예산",
    "keyword_cache": "키워드 측정값 — 검색량·경쟁도 (받는 PC에서 다시 재지 않아도 됨)",
    "title_history": "제목 이력 — 같은 블로그에 겹치는 제목을 피하는 데 씀",
    "work": "작업 내용 — 글(본문·서식·카드뉴스·쇼츠 대본·게시 기록)·올린 사진·사진 분석 결과·카드 그림(AI 이미지 포함)·쇼츠 영상 (올린 동영상 원본은 크기 때문에 빠짐)",
}

# app_state 중 옮기는 키와 그 키가 속한 항목. 나머지 키(키워드 화면 진행 상태 sweep:{킷 ID}·
# category_sweep:{킷 ID}, 키워드 화면에서 고른 킷, 글자 크기, 시드 수정 적용 기록)는 PC마다 다르다.
# naver_format_mode는 ai_workers.formatting.NAVER_FORMAT_STATE_KEY와 같은 값이다(core가 ai_workers를
# import하지 않도록 여기 적는다 — 시험이 둘이 같은지 확인한다).
APP_STATE_PARTS = {
    "naver_format_mode": "company",
    # ai_workers.write_quality.STATE_KEY·LEVELS_KEY와 같은 값(고정 모델은 등록 번호가 아니라 벤더·모델 ID로 저장해 옮겨도 맞음)
    "write_quality_default": "company",
    "write_quality_levels": "company",
    "image_look": "company",            # cards.image_variety.CHOICE_KEY와 같은 값
    repo.USD_KRW_STATE_KEY: "cost_settings",
    repo.BUDGET_STATE_KEY: "cost_settings",
}

# DB의 모든 테이블이 어느 항목으로 옮겨지는지(None = 옮기지 않음). 새 테이블을 만들면 여기에도
# 넣어야 tests/test_transfer.py가 통과한다 — 새 데이터를 옮길지 말지 한 번은 정하게 하려는 것이다.
TABLE_PARTS: Dict[str, Optional[str]] = {
    "brand_kit": "brand_kits",
    "company_profile": "company",
    "app_settings": "company",
    "app_state": "company",  # APP_STATE_PARTS의 키만
    "llm_settings": "api_keys",
    "naver_api_settings": "api_keys",
    "searchad_settings": "api_keys",
    "model_prices": "cost_settings",
    "model_registry": "models",
    "model_slots": "models",
    "keyword_cache": "keyword_cache",
    "title_history": "title_history",
    # 글과 그 글에 딸린 것 — "작업 내용" 항목으로만 옮기고, 가져올 때도 받는 PC에 없는 글만 더한다(같은 글은 건드리지 않음).
    "campaigns": "work",
    "assets": "work",
    "vision_cache": "work",
    "usage_log": None,       # AI 사용 기록 — 그 PC에서 쓴 비용이다
    "naver_api_calls": None,  # API HUB 호출 기록 — 그 PC의 일일 상한 계산용
}

# 화면과 문서에 보여 줄 '옮기지 않는 것'.
NOT_TRANSFERRED = (
    "AI 사용 기록·네이버 API 호출 기록·키워드 화면 진행 상태·글자 크기·네이버 로그인 세션·API 키 암호화 마스터 키"
)


class TransferError(Exception):
    """사용자에게 그대로 보여 줄 수 있는 오류."""


# --- 비밀번호 암호화 ---------------------------------------------------------


def _logo_b64() -> str:
    """회사 로고 그림을 base64로(없으면 빈 문자열) — 받는 PC에 같은 로고가 들어가게."""
    import base64

    from cards.paths import BRAND_ASSETS_DIR

    name = repo.get_company_profile().get("logo_file") or ""
    path = os.path.join(BRAND_ASSETS_DIR, name) if name else ""
    if not path or not os.path.exists(path):
        return ""
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()


def _restore_logo(data: str | None, name: str | None) -> str:
    """보낸 로고를 받는 PC의 데이터 폴더 brand/에 씁니다. 반환: 저장한 파일 이름(로고가 없으면 빈 문자열)."""
    import base64

    from cards.paths import BRAND_ASSETS_DIR

    if not data or not name or "/" in name or "\\" in name or ".." in name:
        return ""
    os.makedirs(BRAND_ASSETS_DIR, exist_ok=True)
    with open(os.path.join(BRAND_ASSETS_DIR, name), "wb") as f:
        f.write(base64.b64decode(data))
    return name

def _derive(password: str, salt: bytes, iterations: int = _KDF_ITERATIONS) -> bytes:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations)
    return kdf.derive(password.encode("utf-8"))


def _seal(payload: dict, password: str) -> dict:
    salt, nonce = os.urandom(16), os.urandom(12)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    ct = AESGCM(_derive(password, salt)).encrypt(nonce, data, FORMAT.encode())
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return {"kdf": "pbkdf2-sha256", "iterations": _KDF_ITERATIONS, "salt": b64(salt), "nonce": b64(nonce), "ciphertext": b64(ct)}


def _open(sealed: dict, password: str) -> dict:
    try:
        salt = base64.b64decode(sealed["salt"])
        nonce = base64.b64decode(sealed["nonce"])
        ct = base64.b64decode(sealed["ciphertext"])
        key = _derive(password, salt, int(sealed["iterations"]))
        data = AESGCM(key).decrypt(nonce, ct, FORMAT.encode())
    except Exception as exc:  # noqa: BLE001 — 틀린 비밀번호는 InvalidTag로 온다
        raise TransferError("비밀번호가 맞지 않거나 파일이 손상되었습니다.") from exc
    return json.loads(data.decode("utf-8"))


def _plain_secrets() -> dict:
    """이 PC에 저장된 키를 평문으로 — 내보내기 직전에만, 메모리 안에서만 쓴다."""
    dec = crypto_utils.decrypt_api_key
    out: dict = {"llm": [], "naver_api": None, "searchad": None}
    for row in repo.list_llm_settings():
        out["llm"].append({
            "vendor": row["vendor"], "model_name": row["model_name"],
            "api_key": dec(row["encrypted_api_key"]), "is_active": bool(row["is_active"]),
        })
    naver = repo.get_naver_api_settings()
    if naver:
        out["naver_api"] = {
            "client_id": dec(naver["encrypted_client_id"]),
            "client_secret": dec(naver["encrypted_client_secret"]),
            "daily_call_cap": naver.get("daily_call_cap"),
        }
    searchad = repo.get_searchad_settings()
    if searchad:
        out["searchad"] = {
            "customer_id": dec(searchad["encrypted_customer_id"]),
            "api_key": dec(searchad["encrypted_api_key"]),
            "secret_key": dec(searchad["encrypted_secret_key"]),
        }
    # 키만 가져가는 PC에 기본 생성 모델이 없을 때 따를 값 (import_bundle 참고).
    out["default_generation_vendor"] = repo.get_app_settings().get("default_generation_vendor")
    return out


# --- 내보내기 ---------------------------------------------------------------

def _state_values(part: str) -> Dict[str, Any]:
    out = {}
    for key, owner in APP_STATE_PARTS.items():
        if owner == part:
            value = repo.get_app_state(key)
            if value is not None:
                out[key] = value
    return out


# --- 작업 내용(글·사진·카드·영상) ----------------------------------------------

def _under_data(path: Optional[str]) -> Optional[Path]:
    """데이터 폴더 안의 파일이면 그 경로, 아니면 None(다른 곳의 파일은 옮기지 않는다)."""
    if not path:
        return None
    try:
        p = Path(path).resolve()
        p.relative_to(DATA_DIR.resolve())
    except (OSError, ValueError):
        return None
    return p if p.is_file() else None


def _rel(p: Path) -> str:
    return p.resolve().relative_to(DATA_DIR.resolve()).as_posix()


def _rebase(path: Optional[str], src_root: str, dst_root: Path) -> Optional[str]:
    """보낸 PC의 절대 경로 → 이 PC의 데이터 폴더 아래 같은 위치(윈도우 \\와 /를 가리지 않음)."""
    if not path or not src_root:
        return None
    a, b = str(path).replace("\\", "/"), str(src_root).replace("\\", "/").rstrip("/")
    if not a.startswith(b + "/"):
        return None
    return str(dst_root.joinpath(*a[len(b) + 1:].split("/")))


def _is_video(rel: str) -> bool:
    return Path(rel or "").suffix.lower() in (".mp4", ".mov", ".webm", ".m4v")


def _work_files(campaigns: List[dict], assets: List[dict]) -> Dict[str, str]:
    """옮길 파일들(데이터 폴더 기준 상대 경로 → 내용 base64): 올린 사진, 카드 그림(PNG)·AI 이미지, 쇼츠 영상."""
    paths: Dict[str, Path] = {}

    def add(p: Optional[Path]) -> None:
        if p is not None:
            paths[_rel(p)] = p

    for a in assets:
        if not _is_video(a["rel_path"]):
            add(_under_data(str(ASSETS_DIR / a["rel_path"])))
    for c in campaigns:
        for rel in list(c.get("storage_file_paths") or []) + list(c.get("card_photo_paths") or []):
            if not _is_video(rel):      # 올린 동영상은 크기 때문에 옮기지 않는다(받는 PC에서 다시 올림)
                add(_under_data(str(ASSETS_DIR / rel)))
        card_dir = c.get("card_export_dir")
        if card_dir and Path(card_dir).is_dir():
            for f in Path(card_dir).glob("slide_*.png"):
                add(_under_data(str(f)))
        # AI 이미지는 돈을 내고 만든 것이라 꼭 옮긴다(카드 폴더 옆 assets/).
        ai_dir = DATA_DIR / "exports" / "cards" / str(c.get("id")) / "assets"
        if ai_dir.is_dir():
            for f in ai_dir.rglob("*"):
                add(_under_data(str(f)) if f.is_file() else None)
        add(_under_data(c.get("shorts_video_path")))
    return {rel: base64.b64encode(p.read_bytes()).decode("ascii") for rel, p in paths.items()}


def _work_export() -> Dict[str, Any]:
    with get_conn() as conn:
        campaigns = [repo._decode(r, repo._CAMPAIGN_JSON_COLS, ()) for r in conn.execute("select * from campaigns order by created_at")]
        assets = [dict(r) for r in conn.execute("select * from assets")]
        vision = [dict(r) for r in conn.execute("select * from vision_cache")]
    return {"source_data_dir": str(DATA_DIR), "campaigns": campaigns, "assets": assets, "vision_cache": vision,
            "files": _work_files(campaigns, assets)}


def _work_size_mb() -> float:
    """내보내면 파일이 얼마나 커지는지(MB, 어림값 — base64로 약 1.33배)."""
    with get_conn() as conn:
        campaigns = [repo._decode(r, repo._CAMPAIGN_JSON_COLS, ()) for r in conn.execute("select * from campaigns")]
        assets = [dict(r) for r in conn.execute("select * from assets")]
    total = 0
    seen: set = set()
    def add(p: Optional[Path]) -> None:
        nonlocal total
        if p is not None and p not in seen:
            seen.add(p)
            total += p.stat().st_size
    for a in assets:
        if not _is_video(a["rel_path"]):
            add(_under_data(str(ASSETS_DIR / a["rel_path"])))
    for c in campaigns:
        for rel in list(c.get("storage_file_paths") or []) + list(c.get("card_photo_paths") or []):
            if not _is_video(rel):      # 올린 동영상은 크기 때문에 옮기지 않는다(받는 PC에서 다시 올림)
                add(_under_data(str(ASSETS_DIR / rel)))
        if c.get("card_export_dir") and Path(c["card_export_dir"]).is_dir():
            for f in Path(c["card_export_dir"]).glob("slide_*.png"):
                add(_under_data(str(f)))
        ai_dir = DATA_DIR / "exports" / "cards" / str(c.get("id")) / "assets"
        if ai_dir.is_dir():
            for f in ai_dir.rglob("*"):
                add(_under_data(str(f)) if f.is_file() else None)
        add(_under_data(c.get("shorts_video_path")))
    return total * 1.34 / (1024 * 1024)


def _import_work(conn, work: dict) -> str:
    """글·사진·카드·영상. 이 PC에 **없는 글만** 더하고(같은 id의 글은 그대로 둠), 사진·카드 파일은 이 PC의 데이터 폴더에 풀며,
    파일 경로는 이 PC 기준으로 고친다. 브랜드 킷은 이름으로 이 PC의 킷에 이어 준다."""
    src_root = str(work.get("source_data_dir") or "")
    local_cols = {r[1] for r in conn.execute("pragma table_info(campaigns)")}
    kits = {r["name"]: r["id"] for r in conn.execute("select id, name from brand_kit where is_archived = 0")}
    have = {r[0] for r in conn.execute("select id from campaigns")}

    written = 0
    root = DATA_DIR.resolve()
    for rel, b64 in (work.get("files") or {}).items():
        target = (DATA_DIR / rel).resolve()
        try:
            target.relative_to(root)           # '..' 같은 경로로 데이터 폴더 밖에 쓰지 못하게
        except ValueError:
            continue
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(base64.b64decode(b64))
        written += 1

    added = skipped = 0
    for c in work.get("campaigns") or []:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        if c["id"] in have:
            skipped += 1
            continue
        row = {k: v for k, v in c.items() if k in local_cols}
        name = c.get("brand_kit_name")
        row["brand_kit_id"] = kits.get(name) if name else None
        if row.get("status") == "processing":
            row["status"] = "failed"
        for col in ("card_export_dir", "shorts_video_path"):
            moved = _rebase(row.get(col), src_root, DATA_DIR)
            row[col] = moved if moved and Path(moved).exists() else None
        sb = row.get("card_storyboard")
        if isinstance(sb, dict):
            for a in sb.get("assets") or []:
                moved = _rebase(a.get("path"), src_root, DATA_DIR)
                if moved:
                    a["path"] = moved
            for slide in sb.get("card_slides") or []:     # 카드 다듬기에서 올린 QR 이미지도 받는 PC 경로로 고친다
                moved = _rebase(slide.get("qr_image"), src_root, DATA_DIR) if slide.get("qr_image") else None
                if moved:
                    slide["qr_image"] = moved
        encoded = repo._encode(row, repo._CAMPAIGN_JSON_COLS, ())
        cols = list(encoded)
        conn.execute(f"insert into campaigns ({', '.join(cols)}) values ({', '.join('?' * len(cols))})", tuple(encoded.values()))
        added += 1

    # 보관함 칸(출처·분류·태그·즐겨찾기·프롬프트·비용 등)도 그대로 옮긴다 — 받는 PC에 있는 칸만, 예전 파일은 있는 칸만.
    asset_cols = [r[1] for r in conn.execute("pragma table_info(assets)") if r[1] not in ("is_style_ref",)]
    for a in work.get("assets") or []:
        cols = [k for k in asset_cols if k in a]
        conn.execute(f"insert or ignore into assets ({', '.join(cols)}) values ({', '.join('?' * len(cols))})",
                     tuple(a[k] for k in cols))
    for v in work.get("vision_cache") or []:
        conn.execute("insert or ignore into vision_cache (image_sha256, prompt_version, quality, caption) values (?, ?, ?, ?)",
                     (v.get("image_sha256"), v.get("prompt_version"), v.get("quality"), v.get("caption")))
    return (f"글 {added}건을 더했습니다" + (f"(이 PC에 이미 있는 글 {skipped}건은 그대로 둠)" if skipped else "")
            + f" · 사진·카드 그림·영상 파일 {written}개를 풀었습니다.")


def summary_of_local() -> Dict[str, str]:
    """내보내기 화면에 보여 줄 '이 PC에 무엇이 있는지'."""
    kits = repo.list_brand_kits()
    company = repo.get_company_profile()
    vendors = [r["vendor"] for r in repo.list_llm_settings()]
    keys = []
    if vendors:
        keys.append("LLM " + ", ".join(vendors))
    if repo.get_naver_api_settings():
        keys.append("네이버 API HUB")
    if repo.get_searchad_settings():
        keys.append("검색광고")
    with get_conn() as conn:
        prices = conn.execute("select count(*) from model_prices").fetchone()[0]
    models = repo.list_models()
    return {
        "brand_kits": f"{len(kits)}개 — " + ", ".join(k["name"] for k in kits),
        "company": f"{company.get('brand_name') or '(이름 없음)'} · 블로그 {company.get('naver_blog_id') or '-'}",
        "api_keys": ", ".join(keys) or "(저장된 키 없음)",
        "models": f"{len(models)}개 모델",
        "cost_settings": f"단가 {prices}개 · 환율 {repo.get_usd_krw():,.0f}원",
        "keyword_cache": f"{repo.keyword_cache_size():,}건",
        "title_history": f"{repo.title_history_count():,}건",
        "work": _work_summary(),
    }


def _work_summary() -> str:
    with get_conn() as conn:
        n = conn.execute("select count(*) from campaigns").fetchone()[0]
        m = conn.execute("select count(*) from assets").fetchone()[0]
    return f"글 {n}건 · 사진 {m}장 · 카드 그림·영상 포함 약 {_work_size_mb():,.1f} MB"


def export_bundle(parts: List[str], password: Optional[str] = None) -> bytes:
    """고른 항목을 담은 .osmu 파일 내용(bytes)."""
    parts = [p for p in PARTS if p in set(parts)]
    if not parts:
        raise TransferError("내보낼 항목을 하나 이상 고르세요.")
    if "api_keys" in parts and (not password or len(password) < MIN_PASSWORD_LENGTH):
        raise TransferError(f"API 키를 내보내려면 {MIN_PASSWORD_LENGTH}자 이상의 비밀번호가 필요합니다.")

    contents: Dict[str, Any] = {}
    if "brand_kits" in parts:
        contents["brand_kits"] = [
            {
                **{k: kit.get(k) for k in repo.BRAND_KIT_FIELDS},
                "sort_order": kit.get("sort_order") or 0,
                "updated_at": kit.get("updated_at"),  # 미리 보기용 — 가져올 때는 받는 PC 시각
            }
            for kit in repo.list_brand_kits()
        ]
    if "company" in parts:
        contents["company"] = {
            "company_profile": repo.get_company_profile(),
            "logo_png": _logo_b64(),
            "app_settings": repo.get_app_settings(),
            "app_state": _state_values("company"),
        }
    if "models" in parts:
        by_id = {m["id"]: m for m in repo.list_models()}
        ref = lambda i: [by_id[i]["vendor"], by_id[i]["model_id"]] if i in by_id else None  # noqa: E731
        contents["models"] = {
            "registry": [
                {k: m.get(k) for k in ("vendor", "model_id", "display_name", "capabilities", "enabled",
                                       "per_image", "per_second", "note", "options", "sort_order")}
                for m in by_id.values()
            ],
            # 슬롯은 PC마다 다른 행 ID가 아니라 (벤더, 모델 ID)로 옮긴다.
            "slots": {slot: {"model": ref(cfg["model_ref"]), "fallback": ref(cfg["fallback_ref"])}
                      for slot, cfg in repo.get_slots().items()},
        }
    if "cost_settings" in parts:
        contents["cost_settings"] = {
            "model_prices": [
                {k: p[k] for k in ("vendor", "model", "input_per_mtok", "output_per_mtok", "cached_input_per_mtok")}
                for p in repo.list_model_prices()
            ],
            "app_state": _state_values("cost_settings"),
        }
    if "work" in parts:
        contents["work"] = _work_export()
    with get_conn() as conn:
        if "keyword_cache" in parts:
            contents["keyword_cache"] = [
                dict(r) for r in conn.execute("select keyword, metric, value, fetched_at from keyword_cache")
            ]
        if "title_history" in parts:
            # campaign_id는 보낸 PC의 글 ID라 받는 PC에서는 뜻이 없어 뺀다.
            contents["title_history"] = [
                dict(r) for r in conn.execute("select title, created_at from title_history order by id")
            ]

    bundle: Dict[str, Any] = {
        "format": FORMAT, "version": VERSION,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "parts": parts, "contents": contents,
    }
    if "api_keys" in parts:
        bundle["secrets"] = _seal(_plain_secrets(), password)
    return json.dumps(bundle, ensure_ascii=False, indent=1).encode("utf-8")


def default_file_name() -> str:
    return f"OSMU_ONJARAM_데이터_{datetime.now():%Y%m%d}.{FILE_EXTENSION}"


# --- 가져오기 ---------------------------------------------------------------

def read_bundle(raw: bytes) -> dict:
    """파일을 읽어 형식만 확인한다(가져오기 전 미리 보기용)."""
    try:
        bundle = json.loads((raw or b"").decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise TransferError("OSMU 데이터 파일이 아닙니다.") from exc
    if not isinstance(bundle, dict):
        raise TransferError("OSMU 데이터 파일이 아닙니다.")
    if bundle.get("format") in _OTHER_APP_FORMATS:
        raise TransferError("다른 회사용 OSMU 앱에서 만든 파일입니다. 온자람 OSMU 앱에서 내보낸 파일만 가져올 수 있습니다.")
    if bundle.get("format") != FORMAT:
        raise TransferError("OSMU 데이터 파일이 아닙니다.")
    try:
        version = int(bundle.get("version") or 0)
    except (TypeError, ValueError):
        version = 0
    if version > VERSION:
        raise TransferError("더 새 버전의 앱에서 만든 파일입니다. 앱을 업데이트한 뒤 가져오세요.")
    if not isinstance(bundle.get("contents") or {}, dict):
        raise TransferError("파일이 손상되었습니다.")
    return bundle


def _clean_name(name: Any) -> str:
    return " ".join(str(name or "").split()) or DEFAULT_KIT_NAME


def preview_bundle(bundle: dict) -> Dict[str, str]:
    """가져오기 전에 항목마다 '이 PC에서 무엇이 바뀌는지'."""
    contents = bundle.get("contents") or {}
    out: Dict[str, str] = {}
    available = set(bundle.get("parts") or [])
    if "brand_kits" in available:
        local = {k["name"] for k in repo.list_brand_kits()}
        names = [_clean_name(k.get("name")) for k in contents.get("brand_kits") or []]
        changed = [n for n in names if n in local]
        added = [n for n in names if n not in local]
        bits = []
        if changed:
            bits.append("내용을 바꿈: " + ", ".join(changed))
        if added:
            bits.append("새로 만듦: " + ", ".join(added))
        out["brand_kits"] = " / ".join(bits) or "(킷 없음)"
    if "company" in available:
        prof = (contents.get("company") or {}).get("company_profile") or {}
        out["company"] = f"{prof.get('brand_name') or '-'} · 블로그 {prof.get('naver_blog_id') or '-'} (이 PC의 값을 바꿈)"
    if "api_keys" in available:
        out["api_keys"] = "비밀번호를 넣어야 내용을 볼 수 있습니다. 같은 벤더의 키는 바뀝니다."
    if "models" in available:
        n = len((contents.get("models") or {}).get("registry") or [])
        out["models"] = f"{n}개 모델 (같은 벤더·모델 ID는 내용을 바꿈, 슬롯 지정도 반영)"
    if "cost_settings" in available:
        prices = (contents.get("cost_settings") or {}).get("model_prices") or []
        out["cost_settings"] = f"단가 {len(prices)}개 (같은 모델의 단가는 바뀜)"
    if "keyword_cache" in available:
        out["keyword_cache"] = f"{len(contents.get('keyword_cache') or []):,}건 (이 PC에 더 최근 값이 있으면 유지)"
    if "title_history" in available:
        out["title_history"] = f"{len(contents.get('title_history') or []):,}건 (이미 있는 제목은 건너뜀)"
    if "work" in available:
        w = contents.get("work") or {}
        with get_conn() as conn:
            have = {r[0] for r in conn.execute("select id from campaigns")}
        new = [c for c in w.get("campaigns") or [] if isinstance(c, dict) and c.get("id") not in have]
        out["work"] = (f"글 {len(new)}건을 더함 (이 PC에 이미 있는 글 {len(w.get('campaigns') or []) - len(new)}건은 그대로) · "
                       f"파일 {len(w.get('files') or {})}개")
    return out


def backup_database() -> Optional[Path]:
    """가져오기 직전의 DB를 데이터 폴더의 backups/에 복사한다(최근 5개만 남김).
    설치 폴더가 아니라 데이터 폴더에 둔다 — CLAUDE.md '데이터 폴더' 참고."""
    if not DB_PATH.exists():
        return None
    folder = DATA_DIR / BACKUP_DIR_NAME
    folder.mkdir(parents=True, exist_ok=True)
    # 마이크로초까지 붙여 이름순 = 시간순이 되게 한다(아래 정리가 이름순으로 오래된 것을 지움).
    target = folder / f"osmu-before-import-{datetime.now():%Y%m%d-%H%M%S-%f}.db"
    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)  # WAL에 있는 내용까지 일관된 사본으로
    finally:
        dst.close()
        src.close()
    for old in sorted(folder.glob("osmu-before-import-*.db"))[:-_BACKUP_KEEP]:
        old.unlink(missing_ok=True)
    return target


def _encrypted_secrets(secrets: dict) -> dict:
    """받는 PC의 마스터 키로 다시 암호화. 트랜잭션을 열기 전에 한다 — 마스터 키를 처음
    만들 때 crypto_utils가 DB를 따로 읽기 때문이다."""
    enc = crypto_utils.encrypt_api_key
    out: dict = {"llm": [], "naver_api": None, "searchad": None}
    for item in secrets.get("llm") or []:
        if item.get("vendor") and item.get("api_key"):
            out["llm"].append({
                "vendor": item["vendor"], "model_name": item.get("model_name") or "",
                "encrypted_api_key": enc(item["api_key"]), "is_active": int(bool(item.get("is_active", True))),
            })
    n = secrets.get("naver_api")
    if n and n.get("client_id") and n.get("client_secret"):
        out["naver_api"] = (enc(n["client_id"]), enc(n["client_secret"]), int(n.get("daily_call_cap") or 500))
    s = secrets.get("searchad")
    if s and s.get("customer_id") and s.get("api_key") and s.get("secret_key"):
        out["searchad"] = (enc(s["customer_id"]), enc(s["api_key"]), enc(s["secret_key"]))
    return out


def _import_kits(conn, kits: List[dict]) -> str:
    active = {r["name"]: r["id"] for r in conn.execute("select id, name from brand_kit where is_archived = 0")}
    changed, added = [], []
    for kit in kits:
        if not isinstance(kit, dict):
            continue
        name = _clean_name(kit.get("name"))
        values = {k: kit[k] for k in repo.BRAND_KIT_FIELDS if k in kit and k != "name"}
        if isinstance(kit.get("sort_order"), int):
            values["sort_order"] = kit["sort_order"]
        encoded = repo._encode(values, repo._BRAND_KIT_JSON_COLS, repo._BRAND_KIT_BOOL_COLS)
        if name in active:
            if encoded:
                assignments = ", ".join(f"{k} = ?" for k in encoded)
                conn.execute(
                    f"update brand_kit set {assignments}, updated_at = datetime('now') where id = ?",
                    (*encoded.values(), active[name]),
                )
            changed.append(name)
        else:
            cols = ["name", *encoded.keys()]
            cur = conn.execute(
                f"insert into brand_kit ({', '.join(cols)}) values ({', '.join('?' * len(cols))})",
                (name, *encoded.values()),
            )
            active[name] = cur.lastrowid
            added.append(name)
    bits = []
    if changed:
        bits.append("바꿈 " + ", ".join(changed))
    if added:
        bits.append("새로 만듦 " + ", ".join(added))
    return "브랜드 킷: " + (" / ".join(bits) or "파일에 킷 없음")


def _update_single_row(conn, table: str, values: Dict[str, Any]) -> None:
    if not values:
        return
    assignments = ", ".join(f"{k} = ?" for k in values)
    conn.execute(f"insert or ignore into {table} (id) values (1)")
    conn.execute(f"update {table} set {assignments}, updated_at = datetime('now') where id = 1", tuple(values.values()))


def _set_state(conn, values: Dict[str, Any], part: str) -> None:
    for key, value in (values or {}).items():
        if APP_STATE_PARTS.get(key) != part:
            continue
        conn.execute(
            "insert into app_state (key, value) values (?, ?) "
            "on conflict(key) do update set value = excluded.value, updated_at = datetime('now')",
            (key, dumps(value)),
        )


def _import_models(conn, models: dict) -> str:
    """모델 등록과 슬롯 지정. 같은 (벤더, 모델 ID)는 내용을 바꾸고, 없으면 만든다.
    받는 PC에만 있는 모델은 그대로 둔다."""
    count = 0
    for m in models.get("registry") or []:
        try:
            vendor, model_id = str(m["vendor"]).strip(), str(m["model_id"]).strip()
            caps = [c for c in (m.get("capabilities") or ["text"]) if c in repo.MODEL_CAPABILITIES] or ["text"]
            per_image = None if m.get("per_image") is None else float(m["per_image"])
            per_second = None if m.get("per_second") is None else float(m["per_second"])
        except (KeyError, TypeError, ValueError):
            continue
        if not vendor or not model_id or min(per_image or 0, per_second or 0) < 0:
            continue
        values = (str(m.get("display_name") or model_id), dumps(caps), int(bool(m.get("enabled", True))),
                  per_image, per_second, m.get("note") or None, dumps(m.get("options") or {}))
        row = conn.execute("select id from model_registry where vendor = ? and model_id = ?", (vendor, model_id)).fetchone()
        if row:
            conn.execute(
                "update model_registry set display_name = ?, capabilities = ?, enabled = ?, per_image = ?, "
                "per_second = ?, note = ?, options = ?, updated_at = datetime('now') where id = ?", (*values, row["id"]),
            )
        else:
            order = conn.execute("select coalesce(max(sort_order), 0) + 1 as n from model_registry").fetchone()["n"]
            conn.execute(
                "insert into model_registry (display_name, capabilities, enabled, per_image, per_second, note, options, "
                "vendor, model_id, sort_order) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (*values, vendor, model_id, order),
            )
        count += 1

    def lookup(pair):
        if not pair or len(pair) != 2:
            return None
        row = conn.execute("select id from model_registry where vendor = ? and model_id = ?", (pair[0], pair[1])).fetchone()
        return row["id"] if row else None

    synced = []
    for slot, cfg in (models.get("slots") or {}).items():
        if slot not in repo.MODEL_SLOTS or not isinstance(cfg, dict):
            continue
        model_ref, fallback_ref = lookup(cfg.get("model")), lookup(cfg.get("fallback"))
        conn.execute(
            "insert into model_slots (slot, model_ref, fallback_ref) values (?, ?, ?) "
            "on conflict(slot) do update set model_ref = excluded.model_ref, fallback_ref = excluded.fallback_ref",
            (slot, model_ref, fallback_ref),
        )
        synced.append((slot, cfg.get("model")))
    # 기본 글쓰기·사진 분석 슬롯은 예전 설정(app_settings)의 벤더와 같이 움직인다.
    for slot, pair in synced:
        column = repo.SLOT_VENDOR_COLUMNS.get(slot)
        if column and pair:
            _update_single_row(conn, "app_settings", {column: pair[0]})
    return f"모델 {count}개와 기능별 모델 지정을 반영했습니다."


def import_bundle(raw: bytes, parts: List[str], password: Optional[str] = None) -> Dict[str, str]:
    """고른 항목만 이 PC에 반영한다. 반환값은 항목별 결과 문구(+ "backup": 백업 파일 경로)."""
    bundle = read_bundle(raw)
    available = set(bundle.get("parts") or [])
    parts = [p for p in PARTS if p in set(parts) and p in available]
    if not parts:
        raise TransferError("가져올 항목을 하나 이상 고르세요.")
    contents = bundle.get("contents") or {}

    # 키부터 풀어 본다 — 비밀번호가 틀리면 아무것도 바꾸지 않고 멈춘다.
    secrets = enc = None
    if "api_keys" in parts:
        if not password:
            raise TransferError("API 키를 가져오려면 내보낼 때 정한 비밀번호를 입력하세요.")
        secrets = _open(bundle.get("secrets") or {}, password)
        enc = _encrypted_secrets(secrets)

    backup = backup_database()
    result: Dict[str, str] = {}
    with get_conn() as conn:
        conn.execute("begin immediate")

        if enc is not None:
            names = []
            for item in enc["llm"]:
                conn.execute(
                    """
                    insert into llm_settings (vendor, model_name, encrypted_api_key, is_active, updated_at)
                    values (?, ?, ?, ?, datetime('now'))
                    on conflict(vendor) do update set model_name = excluded.model_name,
                        encrypted_api_key = excluded.encrypted_api_key, is_active = excluded.is_active,
                        updated_at = datetime('now')
                    """,
                    (item["vendor"], item["model_name"], item["encrypted_api_key"], item["is_active"]),
                )
                names.append(item["vendor"])
            if enc["naver_api"]:
                conn.execute(
                    """
                    insert into naver_api_settings (id, encrypted_client_id, encrypted_client_secret, daily_call_cap)
                    values (1, ?, ?, ?)
                    on conflict(id) do update set encrypted_client_id = excluded.encrypted_client_id,
                        encrypted_client_secret = excluded.encrypted_client_secret,
                        daily_call_cap = excluded.daily_call_cap, updated_at = datetime('now')
                    """,
                    enc["naver_api"],
                )
                names.append("네이버 API HUB")
            if enc["searchad"]:
                conn.execute(
                    """
                    insert into searchad_settings (id, encrypted_customer_id, encrypted_api_key, encrypted_secret_key)
                    values (1, ?, ?, ?)
                    on conflict(id) do update set encrypted_customer_id = excluded.encrypted_customer_id,
                        encrypted_api_key = excluded.encrypted_api_key,
                        encrypted_secret_key = excluded.encrypted_secret_key, updated_at = datetime('now')
                    """,
                    enc["searchad"],
                )
                names.append("검색광고")
            result["api_keys"] = "API 키: " + (", ".join(names) or "파일에 키 없음")

        if "brand_kits" in parts:
            result["brand_kits"] = _import_kits(conn, contents.get("brand_kits") or [])

        keyed = {r["vendor"] for r in conn.execute("select vendor from llm_settings")}
        if "company" in parts:
            company = contents.get("company") or {}
            profile = dict(company.get("company_profile") or {})
            if "logo_png" in company:           # 로고 기능 전에 만든 파일에는 이 항목이 없다 — 그때는 받는 PC의 로고를 그대로 둔다
                profile["logo_file"] = _restore_logo(company.get("logo_png"), profile.get("logo_file"))
            else:
                profile.pop("logo_file", None)
            _update_single_row(conn, "company_profile", repo._encode(
                {k: profile[k] for k in repo.COMPANY_FIELDS if k in profile},
                repo._COMPANY_JSON_COLS, repo._COMPANY_BOOL_COLS,
            ))
            app = {k: v for k, v in (company.get("app_settings") or {}).items() if k in repo.APP_SETTINGS_FIELDS}
            # 이 PC에 키가 없는 벤더로 모델 선택을 바꾸면 생성·사진 분석이 바로 실패하므로 그 값은 두고 간다.
            skipped = [k for k in ("default_generation_vendor", "vision_vendor") if app.get(k) and app[k] not in keyed]
            for k in skipped:
                app.pop(k)
            _update_single_row(conn, "app_settings", repo._encode(
                app, repo._APP_SETTINGS_JSON_COLS, repo._APP_SETTINGS_BOOL_COLS,
            ))
            _set_state(conn, company.get("app_state"), "company")
            note = " (이 PC에 키가 없는 모델 선택은 그대로 둠)" if skipped else ""
            result["company"] = f"회사 공통·앱 설정을 바꿨습니다{note}."

        if secrets is not None:
            # 키만 가져오고 이 PC에 '기본 생성 모델'이 아직 없으면, 보낸 PC의 선택(없으면 첫 벤더)을 쓴다.
            row = conn.execute("select default_generation_vendor from app_settings where id = 1").fetchone()
            if not (row and row[0]):
                sent = secrets.get("default_generation_vendor")
                vendors = [i["vendor"] for i in enc["llm"]]
                choice = sent if sent in vendors else (vendors[0] if vendors else None)
                if choice:
                    _update_single_row(conn, "app_settings", {"default_generation_vendor": choice})

        if "models" in parts:
            result["models"] = _import_models(conn, contents.get("models") or {})

        if "cost_settings" in parts:
            cost = contents.get("cost_settings") or {}
            count = 0
            for p in cost.get("model_prices") or []:
                try:
                    vendor, model = str(p["vendor"]).strip(), str(p["model"]).strip()
                    inp, out = float(p["input_per_mtok"]), float(p["output_per_mtok"])
                    cached = None if p.get("cached_input_per_mtok") is None else float(p["cached_input_per_mtok"])
                except (KeyError, TypeError, ValueError):
                    continue
                if not vendor or not model or min(inp, out, cached or 0) < 0:
                    continue
                conn.execute(
                    """
                    insert into model_prices (vendor, model, input_per_mtok, output_per_mtok, cached_input_per_mtok)
                    values (?, ?, ?, ?, ?)
                    on conflict (vendor, model) do update set input_per_mtok = excluded.input_per_mtok,
                        output_per_mtok = excluded.output_per_mtok,
                        cached_input_per_mtok = excluded.cached_input_per_mtok, updated_at = datetime('now')
                    """,
                    (vendor, model, inp, out, cached),
                )
                # 이 PC의 '단가 미등록' 기록도 받은 단가로 채운다 (⚙️ 설정에서 단가를 저장할 때와 같음).
                repo.backfill_unpriced_usage(conn, vendor, model)
                count += 1
            _set_state(conn, cost.get("app_state"), "cost_settings")
            result["cost_settings"] = f"AI 단가 {count}개와 환율·예산을 반영했습니다."

        if "keyword_cache" in parts:
            rows = [r for r in contents.get("keyword_cache") or []
                    if isinstance(r, dict) and r.get("keyword") and r.get("metric") and r.get("value") is not None]
            for r in rows:
                # 더 최근에 잰 값이 이 PC에 있으면 그대로 둔다.
                conn.execute(
                    """
                    insert into keyword_cache (keyword, metric, value, fetched_at) values (?, ?, ?, coalesce(?, datetime('now')))
                    on conflict(keyword, metric) do update set value = excluded.value, fetched_at = excluded.fetched_at
                    where excluded.fetched_at > keyword_cache.fetched_at
                    """,
                    (r["keyword"], r["metric"], str(r["value"]), r.get("fetched_at")),
                )
            result["keyword_cache"] = f"키워드 측정값 {len(rows):,}건을 반영했습니다."

        if "title_history" in parts:
            have = {r[0] for r in conn.execute("select title from title_history")}
            rows = sorted(
                (r for r in contents.get("title_history") or [] if isinstance(r, dict) and (r.get("title") or "").strip()),
                key=lambda r: r.get("created_at") or "",
            )
            added = 0
            for r in rows:
                title = r["title"].strip()
                if title in have:
                    continue
                conn.execute(
                    "insert into title_history (campaign_id, title, created_at) values (null, ?, coalesce(?, datetime('now')))",
                    (title, r.get("created_at")),
                )
                have.add(title)
                added += 1
            result["title_history"] = f"제목 이력 {added:,}건을 더했습니다."

        if "work" in parts:
            result["work"] = _import_work(conn, contents.get("work") or {})

    if backup:
        result["backup"] = str(backup)
    return result
