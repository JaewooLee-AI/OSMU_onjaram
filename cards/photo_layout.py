"""카드 묶음 전체를 보고 정하는 배치: 표지 모양 돌려 쓰기, 글 카드 사진을 화면 끝까지 채울지, 실천·상담 안내 카드에 빌려 쓸 사진.

그리는 쪽(card_renderer)과 '다시 그리기' 지문(card_studio.slide_fingerprint)이 같은 답을 쓰도록 한곳에 둔다.
화면을 채우면 사진 가장자리가 잘리므로, 직접 올린 사진은 기본으로 전체를 보여 준다(사람이 잘리지 않게)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from cards import design_templates
from cards.schema import EditableStoryboard, MediaAsset

COVER_STYLES = {
    "full": "사진 가득 + 아래 제목",
    "split": "위 제목 + 아래 사진",
    "type": "큰 글자만 (사진 없음)",
    "quote": "속마음 인용문",
}
COVER_CHOICES = {"auto": "자동 (글마다 돌려 씀)", **COVER_STYLES}
AUTO_COVERS = ("full", "split", "type")      # 인용문은 따옴표 때문에 실제 내담자의 말로 보일 수 있어 직접 고를 때만
PHOTO_FITS = {
    "auto": "AI 그림은 크게, 내 사진은 전체",
    "fill": "모두 크게 (가장자리 잘림)",
    "whole": "모두 전체 보이게 (작게)",
}
BODY_TYPES = ("body", "single", "quote")
BAND_TYPES = ("steps", "numbered", "call_to_action")   # 체크 카드는 글자만 두어 묶음에 쉼을 준다
LAYOUTS = design_templates.CURRENT_LAYOUTS


def supported(design_id: Optional[str]) -> bool:
    return design_templates.get(design_id).layout in LAYOUTS


def is_ai(asset: Optional[MediaAsset]) -> bool:
    return asset is not None and asset.kind == "image" and (asset.source in ("ai", "vault") or asset.ai_made)


def pick_cover(recent: List[str], has_own_photo: bool = False, design_id: Optional[str] = None) -> str:
    """최근 글(최신 순)의 표지 모양과 겹치지 않게 고른다: 가장 오래 안 쓴 모양.
    직접 올린 사진이 있거나 사진이 주인공인 디자인이면 '큰 글자만'은 뺀다."""
    pool = [c for c in AUTO_COVERS if not (c == "type" and (has_own_photo or design_templates.get(design_id).variant == "photo"))]
    used = [c or "full" for c in recent]
    return max(pool, key=lambda c: (used.index(c) if c in used else len(used) + 1, -pool.index(c)))


def cover_hides_photo(sb: EditableStoryboard) -> bool:
    """표지가 '큰 글자만'이라 사진을 넣어도 보이지 않는다(AI 그림을 만들지 않는다)."""
    return sb.brand_elements.cover_style == "type" and supported(sb.design_id)


def fills(sb: EditableStoryboard, asset: Optional[MediaAsset]) -> bool:
    mode = sb.brand_elements.photo_fit
    return asset is not None and (mode == "fill" or (mode != "whole" and is_ai(asset)))


def _borrowed(sb: EditableStoryboard) -> Dict[int, str]:
    """실천·상담 안내 카드가 빌려 쓸 사진 {카드 번호: 에셋 id}. 안내는 표지 사진(처음과 끝이 이어지게), 실천은 바로 앞 카드와 다른 사진."""
    slides = sb.card_slides
    pool: List[str] = []
    for s in slides:
        if s.slide_type in ("cover",) + BODY_TYPES and s.asset_id and s.asset_id not in pool:
            a = sb.asset(s.asset_id)
            if a is not None and a.kind == "image" and fills(sb, a):
                pool.append(s.asset_id)
    out: Dict[int, str] = {}
    taken: List[str] = []
    order = sorted((i for i, s in enumerate(slides) if s.slide_type in BAND_TYPES), key=lambda i: slides[i].slide_type != "call_to_action")
    for i in order:
        s = slides[i]
        if s.asset_id or s.asset_locked:         # 직접 고른 사진·'사진 없음'은 그대로
            continue
        before = slides[i - 1].asset_id if i else None
        pick = next((p for p in pool if p not in taken and p != before), None)
        if pick:
            out[i] = pick
            taken.append(pick)
    return out


def plan(sb: EditableStoryboard, index: int) -> Dict[str, Any]:
    """카드 한 장의 배치. {} 이면 예전 모양 그대로.
    cover: 표지 모양(full이면 넣지 않음) · photo: top|bottom(글 카드 사진 가득) · band: 사진 띠에 쓸 에셋 id."""
    if not supported(sb.design_id):
        return {}
    s = sb.card_slides[index]
    if s.slide_type == "cover":
        style = sb.brand_elements.cover_style
        return {"cover": style} if style in COVER_STYLES and style != "full" else {}
    if s.slide_type in BODY_TYPES:
        if not fills(sb, sb.asset(s.asset_id)):
            return {}
        turn = sum(1 for p in sb.card_slides[:index] if p.slide_type in BODY_TYPES and fills(sb, sb.asset(p.asset_id)))
        ends = index == 0 or index >= len(sb.card_slides) - 1      # 처음·끝 카드는 바닥글에 전화번호가 들어가 위 사진 모양만
        return {"photo": "bottom" if turn % 2 and not ends else "top"}
    if s.slide_type in BAND_TYPES:
        own = sb.asset(s.asset_id)
        aid = own.id if own is not None else _borrowed(sb).get(index)
        return {"band": aid} if aid else {}
    return {}
