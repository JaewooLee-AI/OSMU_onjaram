"""SQLite connection + schema for the unified OSMU engine.

Replaces OSMU_admin's Supabase client (core/db_client.py) and OSMU_web's
Supabase JS client. The whole point of folding both apps into one Streamlit
process is that there is no longer a Vercel 10s serverless timeout to work
around, and therefore no reason to keep a hosted Postgres just to act as an
async message queue between two runtimes — a single local file does the job
with zero network latency, zero free-tier storage ceiling, and no RLS/service
-role key handling.

Everything that was a Postgres `jsonb`/`text[]` column is stored here as a
JSON-encoded TEXT column; `core.repo` is the only module that knows that, so
callers still get real Python lists/dicts back.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _is_packaged_app() -> bool:
    """`flet build`으로 만든 exe(설치형·zip)로 실행 중인지.

    Flet 빌드 템플릿은 실행할 때 FLET_APP_STORAGE_DATA를 넣어 주고, 소스에서
    `python flet_app/main.py`로 띄우면 이 값이 없습니다.
    """
    return bool(os.environ.get("FLET_APP_STORAGE_DATA"))


def _default_data_dir() -> Path:
    """Where data/ lives when OSMU_DATA_DIR isn't set.

    - 소스 저장소에서 실행하고 저장소 루트에 data/가 이미 있으면 그 폴더 (개발용).
    - 그 밖에는 사용자별 폴더 (Windows `%APPDATA%\\OSMU_ONJARAM`).

    패키징된 앱은 PROJECT_ROOT/data를 절대 쓰지 않습니다. 설치형에서 PROJECT_ROOT는
    `C:\\Program Files\\…\\app`(빌드가 앱 코드를 exe 옆 app 폴더에 둠)이라 쓰기가 막혀
    있고, 재설치 때 설치 폴더를 통째로 비우므로 거기 둔 데이터는 지워집니다.
    zip으로 배포하던 이전 버전도 app 폴더에 data/가 없어 사용자별 폴더를 썼으므로,
    설치형으로 옮겨도 같은 데이터를 그대로 읽습니다.
    """
    existing = PROJECT_ROOT / "data"
    if not _is_packaged_app() and existing.exists():
        return existing

    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "OSMU_ONJARAM"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "OSMU_ONJARAM"
    return Path.home() / ".local" / "share" / "OSMU_ONJARAM"


DATA_DIR = Path(os.environ["OSMU_DATA_DIR"]) if os.environ.get("OSMU_DATA_DIR") else _default_data_dir()
DB_PATH = DATA_DIR / "osmu.db"
ASSETS_DIR = DATA_DIR / "assets"

_INIT_LOCK = threading.Lock()
_initialized = False

SCHEMA = """
-- LLM vendor registry. Mirrors OSMU_admin's `admin_settings`; API keys stay
-- AES-256-GCM encrypted at rest even though the DB is local, because the
-- .db file is far easier to accidentally copy/sync than a Postgres row was.
create table if not exists llm_settings (
    vendor              text primary key,
    model_name          text not null,
    encrypted_api_key   text not null,
    is_active           integer not null default 1,
    updated_at          text not null default (datetime('now'))
);

-- 회사 전체에 하나인 값. 블로그·인스타그램 계정이 하나이고, 금기어·가드레일은
-- 의료법·표시광고법 기준이라 사업 분야(브랜드 킷)와 관계없이 회사 전체에 적용됩니다.
create table if not exists company_profile (
    id                  integer primary key check (id = 1),
    brand_name          text,
    sub_brand           text,
    homepage            text,
    naver_blog_id       text,
    instagram_handle    text,
    -- 카드뉴스·쇼츠·블로그의 CTA(상담 안내)에 들어가는 연락처. 문서에 있는 값만 넣습니다.
    phone               text,
    email               text,
    address             text,
    -- 회사 로고 그림 파일 이름(데이터 폴더 brand/ 안). 카드 표지·상담 안내·리포트 위 띠에 그린다.
    logo_file           text,
    blacklist_map       text not null default '{}',
    guardrail_enabled   integer not null default 1,
    updated_at          text not null default (datetime('now'))
);

-- 앱 전역 설정(⚙️ 설정 화면). 예전에는 brand_kit 한 줄에 같이 들어 있었습니다.
create table if not exists app_settings (
    id                        integer primary key check (id = 1),
    default_generation_vendor text,
    vision_vendor             text,
    vision_quality            text not null default 'economy',
    vision_enabled            integer not null default 1,
    -- 함께 생성할 SNS 채널(⚙️ 설정 → 📣 생성 채널). 끈 채널은 생성 호출 자체를 하지 않습니다.
    enabled_channels          text not null default '["instagram", "shorts"]',
    -- 네이버 키워드 측정(검색량·경쟁도 API) 사용 여부. 꺼 두면(기본) API를 한 번도 부르지 않고, 글 생성은 킷의
    -- 시드 키워드와 이전에 측정해 둔 값만 씁니다. 측정은 선택 기능입니다(설계안 §8).
    naver_keywords_enabled    integer not null default 0,
    -- 카드 디자인 목록에 '(이전)' 디자인도 보일지(기본 꺼짐 — 온자람 디자인만). 이미 그 디자인으로 만든 글은 꺼져 있어도 그대로 그린다.
    show_legacy_designs       integer not null default 0,
    image_resolution          text not null default '1K',
    image_style_ref_path      text,
    updated_at                text not null default (datetime('now'))
);

__BRAND_KIT_DDL__

-- One row per piece of content, from source selection through publish.
create table if not exists campaigns (
    id                  text primary key,
    source_type         text not null check (source_type in ('news', 'manual')),
    source_url          text,
    -- The original news headline, kept for reference only. It is deliberately NOT
    -- the post's `title`: Naver treats blog/cafe/news as one duplicate-
    -- detection space, so reusing a publisher's headline gets the post
    -- filtered out as a 유사문서 in favour of the original article.
    source_title        text,
    title               text,
    content             text,
    memo                text,
    status              text not null default 'awaiting_media'
        check (status in ('awaiting_media', 'queued', 'processing', 'draft',
                          'ready_to_publish', 'published', 'failed')),
    -- 'rich' | 'balanced' | 'seo'; null = follow the kit's default_content_mode.
    -- Deliberately not CHECK-constrained: ai_workers/content_mode.py falls
    -- back to the default for anything it doesn't recognise, and a rejected
    -- INSERT would be a worse failure than an unknown mode.
    content_mode        text,
    -- 글 유형 'review' | 'column' | 'notice' (ai_workers/post_types.py); null/빈 값 = 구조를 정하지 않음.
    post_type           text,
    -- 발행 전 확인한 동의 항목 키 목록(JSON) — ai_workers/consent.py
    consent             text not null default '[]',
    -- 이 글을 쓸 때 고른 브랜드 킷과, 그때의 킷 이름. 이름을 따로 남기는 이유는
    -- title_history와 같습니다 — 킷을 고치거나 삭제(보관)해도 어느 킷으로 쓴 글인지
    -- 알 수 있어야 합니다. 외래 키를 두지 않는 것도 같은 이유입니다.
    brand_kit_id        integer,
    brand_kit_name      text,
    -- 공지·모집 글의 일시/장소/비용/신청 방법 (JSON 오브젝트, 빈 값은 저장하지
    -- 않음). 비어 있으면 일반 글입니다 — 별도 유형 플래그를 두지 않는 이유는
    -- ai_workers/factsheet.py 참고.
    notice_fields       text not null default '{}',
    -- 답례품·굿즈 글의 가격대/최소수량/제작기간/규격/구매처. 같은 구조이고 같은
    -- 이유로 존재합니다 — 검색해서 들어온 사람이 답을 못 찾으면 이탈하고, 그
    -- 이탈이 노출 순위를 도로 깎습니다.
    product_fields      text not null default '{}',
    storage_file_paths  text not null default '[]',
    guardrail_passed    integer,
    guardrail_report    text,
    instagram_caption   text,
    instagram_hashtags  text not null default '[]',
    naver_hashtags      text not null default '[]',
    shorts_script       text,
    publish_error       text,
    -- 게시 기록. published_url은 실제 네이버 글 주소(수동 입력 또는 발행 후 자동 감지),
    -- published_at은 앱에서 게시 완료로 처리한 시각입니다.
    published_url       text,
    published_at        text,
    -- 원고 서식 레이어 (ai_workers/formatting.py). 본문(content)은 평문 그대로 두고,
    -- 굵게·인용구·구분선 같은 서식은 "어느 문장에 무엇을" 식으로 여기 따로 둡니다 —
    -- 검수·SEO·교정 단계가 평문을 전제로 돌기 때문입니다.
    content_format      text not null default '{}',
    -- 🃏 카드뉴스: 스토리보드(cards.schema.EditableStoryboard의 JSON)와 렌더링 결과 폴더.
    card_storyboard     text,
    card_export_dir     text,
    -- 🎬 쇼츠 영상(MP4) 파일 경로(데이터 폴더 exports/shorts/<글 ID>/).
    shorts_video_path   text,
    -- 'none' | 'minimal' | 'standard' | 'rich'; null = 킷의 design_strength.
    design_strength     text,
    created_at          text not null default (datetime('now')),
    updated_at          text not null default (datetime('now'))
);

create index if not exists campaigns_status_idx on campaigns (status);
create index if not exists campaigns_source_url_idx on campaigns (source_url);

-- Uploaded photos. `rel_path` is relative to data/assets and is what gets
-- written into the draft as `[IMAGE: rel_path]`, exactly like the Supabase
-- storage path used to be — so photo_placement.py needed no changes.
create table if not exists assets (
    id              text primary key,
    rel_path        text not null unique,
    filename        text,
    sha256          text,
    width           integer,
    height          integer,
    byte_size       integer,
    source          text not null default 'user',
    category        text not null default '',
    tags            text not null default '[]',
    is_favorite     integer not null default 0,
    is_style_ref    integer not null default 0,
    prompt          text,
    model_id        text,
    cost_usd        real,
    used_count      integer not null default 0,
    is_hidden       integer not null default 0,   -- 고르기 창·보관함 목록에서 숨김(파일·글은 그대로, 다시 보이기 가능)
    created_at      text not null default (datetime('now'))
);

create index if not exists assets_sha256_idx on assets (sha256);

-- Vision caption cache — the single biggest token saver. Keyed by the
-- *content* hash of the original photo, so the same product shot reused
-- across many posts is analyzed exactly once, ever.
create table if not exists vision_cache (
    image_sha256    text not null,
    prompt_version  text not null,
    quality         text not null,
    caption         text not null,
    created_at      text not null default (datetime('now')),
    primary key (image_sha256, prompt_version, quality)
);

-- Every title this workbench has ever produced. Deliberately *not* a column
-- on campaigns and deliberately without a foreign key: the marketer keeps
-- only the last few campaigns and deletes the rest, but a deleted post was
-- still published, and its title still needs to be avoided next time. Tying
-- this to campaigns.id would make deletion silently reopen the exact
-- repetition this table exists to prevent.
-- `campaign_id` is a plain tag, not a foreign key: it exists only so that
-- regenerating a campaign replaces its own entry instead of appending a new
-- one each time, and it must NOT cascade when that campaign is deleted.
create table if not exists title_history (
    id          integer primary key autoincrement,
    campaign_id text,
    title       text not null,
    created_at  text not null default (datetime('now'))
);

create index if not exists title_history_created_idx on title_history (created_at desc);

-- NAVER API HUB (NCP) credentials. Separate from llm_settings because these
-- are a single id/secret pair with no model name, and because the two are
-- billed by different vendors — mixing them would make the settings UI lie
-- about which key costs what.
create table if not exists naver_api_settings (
    id                      integer primary key check (id = 1),
    encrypted_client_id     text not null,
    encrypted_client_secret text not null,
    daily_call_cap          integer not null default 500,
    updated_at              text not null default (datetime('now'))
);

-- 검색광고 API (광고주센터) credentials. Kept apart from naver_api_settings
-- above despite both being "네이버": different vendor, different auth (HMAC
-- request signing vs. a static header pair), and — the reason it matters
-- operationally — this one is free while API HUB is metered. One table with
-- a shared daily cap would throttle free calls to protect a budget they
-- don't spend.
create table if not exists searchad_settings (
    id                      integer primary key check (id = 1),
    encrypted_customer_id   text not null,
    encrypted_api_key       text not null,
    encrypted_secret_key    text not null,
    updated_at              text not null default (datetime('now'))
);

-- Keyword metrics fetched from API HUB. Unlike the LLM calls elsewhere in
-- this app, these are billed per request against a monthly quota, so every
-- lookup goes through here first. A blog document count moves by fractions
-- of a percent per day on a corpus of millions, so a stale-by-a-week answer
-- is the same answer — caching costs nothing in accuracy and is the main
-- thing keeping a keyword sweep from burning quota on every rerun.
-- 여러 단계에 걸치는 화면 작업의 중간 결과. 지금은 키워드 스윕 하나가 씁니다.
-- st.session_state 에만 두면 브라우저 새로고침 한 번에 사라지는데, 스윕의
-- 2단계는 유료 호출로 산 결과라 날아가면 다시 사야 합니다.
create table if not exists app_state (
    key         text primary key,
    value       text not null,
    updated_at  text not null default (datetime('now'))
);

create table if not exists keyword_cache (
    keyword     text not null,
    metric      text not null,
    value       text not null,
    fetched_at  text not null default (datetime('now')),
    primary key (keyword, metric)
);

-- Append-only record of every API HUB request, so the daily cap can be
-- enforced locally *before* a call goes out rather than discovered on the
-- invoice. Counting rows here is the only quota signal available offline.
create table if not exists naver_api_calls (
    id      integer primary key autoincrement,
    ts      text not null default (datetime('now')),
    path    text not null,
    ok      integer not null default 1
);

create index if not exists naver_api_calls_ts_idx on naver_api_calls (ts desc);

-- Estimated token spend, so the savings from batching/caching/downscaling
-- are visible on the dashboard instead of being taken on faith.
create table if not exists usage_log (
    id                  integer primary key autoincrement,
    ts                  text not null default (datetime('now')),
    kind                text not null,
    vendor              text,
    model               text,
    image_count         integer not null default 0,
    cache_hits          integer not null default 0,
    est_input_tokens    integer not null default 0,
    est_output_tokens   integer not null default 0,
    est_saved_tokens    integer not null default 0,
    note                text,
    -- 어느 글의 호출인지 (생성·수정·SNS 재생성 중일 때만; 그 밖의 호출은 비어 있음).
    campaign_id         text,
    -- 입력 토큰 중 캐시에서 읽은 양 (est_input_tokens에 포함된 값).
    cached_input_tokens integer not null default 0,
    -- 호출 시점의 단가(model_prices)로 계산한 금액. 단가가 없으면 null = '단가 미등록'.
    -- 단가를 나중에 바꿔도 이미 계산한 금액은 바뀌지 않습니다.
    cost_usd            real,
    saved_cost_usd      real
);

-- 사용자가 등록하는 모델 목록. 모델 이름(버전 포함)을 코드에 박지 않으려는 것입니다 — 모델이 단종되거나
-- 바뀌면 설정 화면에서 model_id만 고치면 되고, 슬롯(model_slots)은 행 ID로 가리키므로 그대로 이어집니다.
-- capabilities: text · vision · image · tts · video · embedding 중 하나 이상(JSON 배열).
-- 글자(토큰) 단가는 model_prices에 있고(위와 같은 벤더·모델 이름), 여기에는 이미지·영상 단가만 둡니다.
-- 기본값을 넣지 않습니다: 비어 있으면 '단가 미등록'이고 0원이 아닙니다.
create table if not exists model_registry (
    id            integer primary key autoincrement,
    vendor        text not null,
    model_id      text not null,
    display_name  text not null default '',
    capabilities  text not null default '["text"]',
    enabled       integer not null default 1,
    per_image     real,
    per_second    real,
    note          text,
    options       text not null default '{}',
    sort_order    integer not null default 0,
    updated_at    text not null default (datetime('now')),
    unique (vendor, model_id)
);

-- 기능(슬롯)마다 어떤 모델을 쓸지. fallback_ref는 사용자가 지정했을 때만 씁니다(조용한 자동 대체 없음).
create table if not exists model_slots (
    slot          text primary key,
    model_ref     integer,
    fallback_ref  integer
);

-- 벤더·모델별 단가 (100만 토큰당 USD). 관리자가 ⚙️ 설정 → 📈 사용량에서 입력합니다.
-- 기본값을 넣지 않습니다: 가격은 자주 바뀌고, 지어낸 값으로 계산하면 안 됩니다.
create table if not exists model_prices (
    vendor                  text not null,
    model                   text not null,
    input_per_mtok          real not null,
    output_per_mtok         real not null,
    -- 비우면 캐시 입력도 일반 입력 단가로 계산합니다.
    cached_input_per_mtok   real,
    updated_at              text not null default (datetime('now')),
    primary key (vendor, model)
);
"""

# 사업 분야별 브랜드 킷. 행이 여러 개이고, 글마다 어느 킷으로 쓸지 고릅니다.
# 삭제는 is_archived = 1(보관)로만 합니다 — 글이 킷 ID를 들고 있으므로 행을 지우면
# 그 글이 어느 킷으로 쓰였는지 잃게 되고, 실수로 지운 킷을 되살릴 수도 없습니다.
# 마이그레이션이 같은 정의로 새 테이블을 만들어 옮기므로 테이블 이름만 바꿔 씁니다.
def _brand_kit_ddl(table: str) -> str:
    return f"""
create table if not exists {table} (
    id                        integer primary key autoincrement,
    name                      text not null default '기본',
    sort_order                integer not null default 0,
    is_archived               integer not null default 0,
    industry                  text,
    persona                   text,
    tone_and_manner           text,
    core_facts                text not null default '[]',
    few_shot_samples          text not null default '[]',
    terminology               text not null default '{{}}',
    seo_keywords              text not null default '[]',
    -- keyword -> conversion weight. Keeps "how much traffic can we win" and
    -- "what is that traffic worth to us" as separate inputs: the first is
    -- measurable from Naver, the second only the brand knows. Absent keys
    -- default to 1.0, so an empty map reproduces pure traffic ranking.
    keyword_weights           text not null default '{{}}',
    -- 본문에는 쓰되 제목은 맡기지 않을 키워드. 브랜드 어휘(키노피스, ATUM)가
    -- 여기 들어갑니다 — 검색 수요가 없어 제목을 맡기면 노출을 버리는 셈이지만,
    -- 글에는 계속 등장해야 하는 단어라 풀에서 뺄 수도 없습니다. 가중치로 누르지
    -- 않는 이유는 가중치가 '이 유입의 사업적 가치'라는 다른 뜻이기 때문입니다.
    non_target_keywords       text not null default '[]',
    -- Fallback for campaigns.content_mode — see ai_workers/content_mode.py.
    default_content_mode      text not null default 'balanced',
    -- 원고 서식 기본값 (ai_workers/formatting.py): 템플릿 'basic' | 'info' | 'review',
    -- 강도 'none' | 'minimal' | 'standard' | 'rich'.
    design_template           text not null default 'basic',
    design_strength           text not null default 'standard',
    created_at                text not null default (datetime('now')),
    updated_at                text not null default (datetime('now'))
);
"""


SCHEMA = SCHEMA.replace("__BRAND_KIT_DDL__", _brand_kit_ddl("brand_kit"))


def _connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    # WAL lets the Streamlit UI read while a generation run writes, which a
    # single-file DB otherwise serializes into "database is locked".
    conn.execute("pragma journal_mode = WAL")
    conn.execute("pragma foreign_keys = on")
    conn.execute("pragma busy_timeout = 30000")
    return conn


def init_db() -> None:
    """Idempotent — safe to call on every Streamlit rerun."""
    global _initialized
    if _initialized:
        return
    with _INIT_LOCK:
        if _initialized:
            return
        with _connect() as conn:
            conn.executescript(SCHEMA)
            _migrate(conn)
            conn.execute("insert or ignore into company_profile (id) values (1)")
            conn.execute("insert or ignore into app_settings (id) values (1)")
            # 킷이 하나도 없으면(새 설치) 빈 '기본' 킷을 만듭니다. 내용은
            # core.brand_seed.seed_if_empty()가 채웁니다.
            if conn.execute("select count(*) from brand_kit").fetchone()[0] == 0:
                conn.execute(f"insert into brand_kit (name) values ('{DEFAULT_KIT_NAME}')")
            conn.commit()
        _initialized = True


DEFAULT_KIT_NAME = "기본"

# Columns added after a database was first created. `create table if not
# exists` silently does nothing for an existing table, so a new column in
# SCHEMA above reaches fresh installs only — this brings older files forward.
_ADDED_COLUMNS = {
    # `content_mode` is nullable on purpose: null means "use the brand
    # default", so changing that default moves every campaign that never had
    # an explicit choice, which is what a default should do.
    "campaigns": {
        "source_title": "text",
        "content_mode": "text",
        "post_type": "text",
        "consent": "text not null default '[]'",
        "notice_fields": "text not null default '{}'",
        "product_fields": "text not null default '{}'",
        "brand_kit_id": "integer",
        "brand_kit_name": "text",
        "published_url": "text",
        "published_at": "text",
        "content_format": "text not null default '{}'",
        "card_storyboard": "text",
        # 카드·쇼츠에만 쓰는 사진. 블로그 사진(storage_file_paths)과 따로 둔다 — 같은 곳에 두면 네이버 게시 때 본문에 안 쓴 사진이
        # 글 뒤에 붙고, 블로그를 다시 만들 때도 전부 본문에 들어간다.
        "card_photo_paths": "text not null default '[]'",
        # 보관함: 보관한 글은 작업 목록·대시보드에서 빠지고 📚 보관함(보관됨 필터)에서만 보인다. 라벨은 글을 묶어 찾는 가벼운 꼬리표(JSON 목록).
        "archived": "integer not null default 0",
        "labels": "text not null default '[]'",
        "card_export_dir": "text",
        "shorts_video_path": "text",
        "design_strength": "text",
        # 웹 검색 자료 보강(ai_workers/web_research.py): null = 설정의 기본값, 1 = 켬, 0 = 끔.
        "web_research": "integer",
        # 글 품질(ai_workers/write_quality.py): null = 설정의 기본값, 'fast' | 'careful' | 'premium'.
        "write_quality": "text",
    },
    "app_settings": {
        "naver_keywords_enabled": "integer not null default 0",
        "show_legacy_designs": "integer not null default 0",
        "image_resolution": "text not null default '1K'",
        "image_style_ref_path": "text",
    },
    "assets": {
        "source": "text not null default 'user'",
        "category": "text not null default ''",
        "tags": "text not null default '[]'",
        "is_favorite": "integer not null default 0",
        "is_style_ref": "integer not null default 0",
        "prompt": "text",
        "model_id": "text",
        "cost_usd": "real",
        "used_count": "integer not null default 0",
        "is_hidden": "integer not null default 0",
    },
    "company_profile": {
        "phone": "text",
        "email": "text",
        "address": "text",
        "logo_file": "text",
    },
    "usage_log": {
        "campaign_id": "text",
        "cached_input_tokens": "integer not null default 0",
        "cost_usd": "real",
        "saved_cost_usd": "real",
        "media_seconds": "real not null default 0",
    },
    "brand_kit": {
        "design_template": "text not null default 'basic'",
        "design_strength": "text not null default 'standard'",
    },
}

# 새 컬럼에 거는 인덱스는 SCHEMA에 둘 수 없습니다 — SCHEMA가 먼저 실행되는데, 예전 DB에는
# 그 시점에 컬럼이 아직 없습니다. 컬럼을 추가한 뒤에 만듭니다.
_ADDED_INDEXES = (
    "create index if not exists usage_log_campaign_idx on usage_log (campaign_id)",
    "create index if not exists usage_log_ts_idx on usage_log (ts)",
    "create index if not exists assets_source_fav_idx on assets (source, is_favorite, created_at)",
)

# 예전 한 줄짜리 brand_kit에서 회사 공통 값과 앱 설정으로 옮겨 가는 컬럼.
_COMPANY_COLUMNS = (
    "brand_name", "sub_brand", "homepage", "naver_blog_id", "instagram_handle",
    "blacklist_map", "guardrail_enabled",
)
_APP_SETTINGS_COLUMNS = (
    "default_generation_vendor", "vision_vendor", "vision_quality", "vision_enabled",
    "enabled_channels",
)
# 킷마다 다른 키워드 화면 진행 상태. 예전에는 키 하나씩이었고 지금은 "sweep:3"처럼 킷 ID가 붙습니다.
KIT_STATE_KEYS = ("sweep", "category_sweep")


def _columns(conn: sqlite3.Connection, table: str) -> list:
    return [row["name"] for row in conn.execute(f"pragma table_info({table})")]


def _migrate(conn: sqlite3.Connection) -> None:
    for table, columns in _ADDED_COLUMNS.items():
        existing = set(_columns(conn, table))
        for name, decl in columns.items():
            if name not in existing:
                conn.execute(f"alter table {table} add column {name} {decl}")
                print(f"[db] migrated: {table}.{name} 컬럼 추가")
    for ddl in _ADDED_INDEXES:
        conn.execute(ddl)
    _migrate_single_brand_kit(conn)


def _migrate_single_brand_kit(conn: sqlite3.Connection) -> None:
    """예전 한 줄짜리 brand_kit(id = 1 고정)을 여러 킷 구조로 옮깁니다.

    - 그 한 줄은 '기본' 킷이 되고(ID 1 유지), 기존 글은 전부 그 킷에 연결됩니다.
    - 회사 공통 값(계정·금기어·가드레일)은 company_profile로, 앱 설정은 app_settings로 옮깁니다.
    - 키워드 화면 진행 상태(app_state의 "sweep" 등)는 '기본' 킷의 것이 됩니다.

    예전 구조인지는 brand_kit에 blacklist_map 컬럼이 있는지로 판단하므로, 한 번
    옮긴 뒤에는 아무것도 하지 않습니다. 중간에 실패하면 전부 되돌립니다.
    """
    old_columns = _columns(conn, "brand_kit")
    if "blacklist_map" not in old_columns:
        return

    conn.commit()  # 앞의 alter table까지 확정하고, 아래를 한 트랜잭션으로 묶습니다.
    try:
        conn.execute("begin immediate")
        old = conn.execute("select * from brand_kit order by id limit 1").fetchone()
        old = dict(old) if old else {}

        for table, names in (("company_profile", _COMPANY_COLUMNS), ("app_settings", _APP_SETTINGS_COLUMNS)):
            values = {k: old[k] for k in names if old.get(k) is not None}
            conn.execute(f"insert or ignore into {table} (id) values (1)")
            if values:
                assignments = ", ".join(f"{k} = ?" for k in values)
                conn.execute(f"update {table} set {assignments} where id = 1", tuple(values.values()))

        conn.execute("drop table if exists brand_kit_new")
        conn.execute(_brand_kit_ddl("brand_kit_new"))
        shared = [c for c in _columns(conn, "brand_kit_new") if c in old_columns]
        cols = ", ".join(shared)
        conn.execute(f"insert into brand_kit_new ({cols}) select {cols} from brand_kit")
        conn.execute("drop table brand_kit")
        conn.execute("alter table brand_kit_new rename to brand_kit")
        if conn.execute("select count(*) from brand_kit").fetchone()[0] == 0:
            conn.execute(f"insert into brand_kit (name) values ('{DEFAULT_KIT_NAME}')")

        kit = conn.execute("select id, name from brand_kit order by id limit 1").fetchone()
        conn.execute(
            "update campaigns set brand_kit_id = ?, brand_kit_name = ? where brand_kit_id is null",
            (kit["id"], kit["name"]),
        )
        for key in KIT_STATE_KEYS:
            conn.execute(
                "update or ignore app_state set key = ? where key = ?", (f"{key}:{kit['id']}", key)
            )
        conn.execute("commit")
    except Exception:
        conn.execute("rollback")
        raise
    print("[db] migrated: 브랜드 킷을 여러 킷 구조로 옮김 (기존 킷 → '기본')")


@contextmanager
def get_conn():
    """Short-lived connection per operation.

    A long-lived module-level connection would be shared across Streamlit's
    script-rerun threads *and* the publish subprocess; opening per call keeps
    thread affinity trivially correct at the cost of a few microseconds on a
    local file.
    """
    init_db()
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# --- JSON column helpers ----------------------------------------------------

def loads(raw, default):
    if raw in (None, ""):
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False)
