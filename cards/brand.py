"""DB의 브랜드 킷(core.repo)을 카드 렌더러가 쓰는 BrandKit으로 바꿉니다.

렌더러가 쓰는 값은 색·연락처·한 줄 소개·로고 정도라서, 킷의 다른 값(페르소나·팩트 등)은 기획 단계(cards.director)가
repo에서 직접 읽습니다. 색은 문서 §3 토큰(core.brand_seed.BRAND_COLORS)이며 보이스 트랙에 따라 주조색이 바뀝니다:
공감·회복(B2C)은 세이지 그린, 전문·신뢰(B2B·B2G)는 트러스트 네이비.
"""
from __future__ import annotations

import os
import re
from typing import List, Optional

from pydantic import BaseModel, Field

from cards.paths import BRAND_ASSETS_DIR
from core import repo
from core.brand_seed import BRAND_COLORS, SLOGAN_SUB


class BrandColors(BaseModel):
    primary: str = "#4A7C59"      # 헤더·헤드라인·요약 바
    secondary: str = "#2C4A6F"    # 강조 정보(연락처·수치)
    accent: str = "#E07A5F"       # 라벨·형광펜
    background: str = "#FAF8F5"   # 카드 바탕


class BrandKit(BaseModel):
    id: str = ""
    brand_name: str = ""
    tagline: str = ""
    phone: str = ""
    email: str = ""
    address: str = ""
    homepage: str = ""
    sns_handle: str = ""
    footer_text: str = Field(default="", description="카드 하단 왼쪽 문구 (비우면 홈페이지 주소)")
    colors: BrandColors = Field(default_factory=BrandColors)
    logo_file: str = ""
    value_headline: str = ""
    cta_headline: str = ""
    core_facts: List[str] = Field(default_factory=list)

    @property
    def logo_path(self) -> Optional[str]:
        if not self.logo_file:
            return None
        path = os.path.join(BRAND_ASSETS_DIR, self.logo_file)
        return path if os.path.exists(path) else None

    @property
    def homepage_short(self) -> str:
        return re.sub(r"^https?://(www\.)?", "", self.homepage or "").rstrip("/")

    @property
    def contact_line(self) -> str:
        parts = [f"상담 {self.phone}" if self.phone else "", self.email, self.homepage_short]
        return "  |  ".join(p for p in parts if p)


def _is_professional_track(kit_name: str) -> bool:
    return any(token in (kit_name or "") for token in ("B2B", "B2G", "전문"))


def from_db(kit_id: Optional[int] = None) -> BrandKit:
    """kit_id 킷(None이면 기본 킷)의 값으로 BrandKit을 만듭니다."""
    kit = repo.get_brand_kit(kit_id)
    pro = _is_professional_track(kit.get("name", ""))
    green, navy = BRAND_COLORS["primary"], BRAND_COLORS["secondary"]
    colors = BrandColors(
        primary=navy if pro else green,
        secondary=green if pro else navy,
        accent=BRAND_COLORS["accent"],
        background=BRAND_COLORS["bg"],
    )
    handle = (kit.get("instagram_handle") or "").strip().lstrip("@")
    return BrandKit(
        id=str(kit.get("id") or ""),
        brand_name=kit.get("brand_name") or "",
        tagline=SLOGAN_SUB,
        phone=kit.get("phone") or "",
        email=kit.get("email") or "",
        address=kit.get("address") or "",
        homepage=kit.get("homepage") or "",
        sns_handle=f"@{handle}" if handle else "",
        footer_text=kit.get("sub_brand") or "",
        colors=colors,
        logo_file=kit.get("logo_file") or "",
        core_facts=list(kit.get("core_facts") or []),
    )


def load_kit(brand_id) -> BrandKit:
    """렌더러 호환 이름 — 스토리보드의 brand_id(킷 ID 문자열)로 불러옵니다."""
    try:
        return from_db(int(brand_id))
    except (TypeError, ValueError):
        return from_db(None)


def active_kit() -> BrandKit:
    return from_db(None)


# --- 회사 로고 -------------------------------------------------------------------
LOGO_MAX = 800      # 카드에는 100~120px로 그리므로 이 정도면 충분(큰 원본을 그대로 두지 않음)


def save_logo(src) -> str:
    """로고 그림(파일 경로 또는 bytes)을 데이터 폴더 brand/에 PNG로 저장하고 회사 정보에 등록합니다. 반환: 파일 이름.
    공개 저장소에는 넣지 않는 회사 자산이라 데이터 폴더에만 둡니다. 읽을 수 없는 그림이면 ValueError."""
    import hashlib
    import io

    from PIL import Image, ImageOps

    raw = src if isinstance(src, (bytes, bytearray)) else open(src, "rb").read()
    try:
        with Image.open(io.BytesIO(raw)) as im:
            logo = ImageOps.exif_transpose(im).convert("RGBA")
    except Exception as exc:  # noqa: BLE001
        raise ValueError("로고 그림을 읽을 수 없습니다(PNG·JPG·WEBP를 쓰세요).") from exc
    box = logo.getbbox()                     # 투명한 가장자리는 잘라 낸다
    if box:
        logo = logo.crop(box)
    logo.thumbnail((LOGO_MAX, LOGO_MAX), Image.LANCZOS)
    os.makedirs(BRAND_ASSETS_DIR, exist_ok=True)
    name = f"logo_{hashlib.sha256(raw).hexdigest()[:10]}.png"   # 바꿀 때마다 이름이 달라 그림 캐시 문제가 없다
    logo.save(os.path.join(BRAND_ASSETS_DIR, name), "PNG")
    old = repo.get_company_profile().get("logo_file") or ""
    repo.save_company_profile(logo_file=name)
    if old and old != name:
        try:
            os.remove(os.path.join(BRAND_ASSETS_DIR, old))
        except OSError:
            pass
    return name


def clear_logo() -> None:
    """로고를 빼고 파일을 지웁니다(카드는 로고 없이 예전처럼 그림)."""
    old = repo.get_company_profile().get("logo_file") or ""
    repo.save_company_profile(logo_file="")
    if old:
        try:
            os.remove(os.path.join(BRAND_ASSETS_DIR, old))
        except OSError:
            pass


def logo_image(path: Optional[str], size: int, plate: bool = False):
    """로고 그림을 size×size 안에 맞춘 RGBA(카드·쇼츠 공용). 없거나 못 읽으면 None.
    plate: 어두운 바탕·영상 위 — 둘레가 투명한 글자형 로고만 흰 둥근 판을 깐다(원·사각형처럼 꽉 찬 로고는 그대로)."""
    if not path:
        return None
    from PIL import Image, ImageDraw

    try:
        with Image.open(path) as im:
            logo = im.convert("RGBA")
    except Exception:  # noqa: BLE001 — 로고 하나 때문에 카드·쇼츠를 못 만들지 않게
        return None
    logo.thumbnail((size, size), Image.LANCZOS)
    if plate:
        w, h = logo.size
        edges = [logo.getpixel(p)[3] for p in ((w // 2, 1), (w // 2, h - 2), (1, h // 2), (w - 2, h // 2))]
        if min(edges) < 128:
            pad = max(6, size // 10)
            board = Image.new("RGBA", (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
            ImageDraw.Draw(board).rounded_rectangle([0, 0, board.width - 1, board.height - 1], radius=pad * 2,
                                                    fill=(255, 255, 255, 240))
            board.paste(logo, (pad, pad), logo)
            logo = board
    return logo
