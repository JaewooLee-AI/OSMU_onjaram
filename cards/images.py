"""카드 이미지 — 내 사진 우선, 부족한 칸만 AI로 채우기(비용 절감).

이미지 모드(스토리보드의 `image_mode`):
- own_only : 내 사진만. AI 이미지 호출 0회. 사진이 없는 칸은 인포그래픽·글 카드로 그립니다.
- own_first: 내 사진 우선(기본). 사진이 없는 칸만 AI로 채웁니다.
- ai_first : AI 이미지 우선. 사용자가 직접 고르지 않은(asset_locked가 아닌) 사진 칸에 내 사진 대신 AI 이미지를 만듭니다(이미 AI 이미지가 있는 칸은 다시 만들지 않습니다).

사진 칸 = 디자인이 사진을 쓰는 카드(`DesignTemplate.uses_photo`). 사용자가 카드에 사진을 직접 고르거나 '사진 없음'을
고른 카드(`asset_locked`)는 자동 배치·AI 생성이 건드리지 않습니다. AI 이미지는 **실행 전 예상 비용**을 보여 주고
(`estimate`), 모델은 설정의 '이미지 생성' 슬롯(repo.resolve_slot_model("image"))에서 가져옵니다 — 코드에 모델 이름이 없고,
고른 모델이 실패하면 다른 모델로 몰래 바꾸지 않습니다. 현재는 Gemini 어댑터만 있습니다.

개인정보: 심리상담 콘텐츠이므로 AI 그림 프롬프트에는 실존·식별 가능한 인물을 그리지 않고 글자·로고를 넣지 않는다는 규칙을
항상 붙입니다.
"""
from __future__ import annotations

import functools
import io
import os
import random
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageOps

from cards import design_templates, image_planner, image_variety
from cards.schema import EditableStoryboard, MediaAsset
from core import repo, storage
from core.crypto_utils import decrypt_api_key

IMAGE_MODES = {
    "own_only": "내 사진만 (AI 이미지 없음 · 비용 0)",
    "own_first": "내 사진 우선, 부족한 칸만 AI",
    "vault_first": "보관함의 AI 이미지 우선(★ 먼저), 부족한 칸만 새 AI",
    "ai_first": "AI 이미지 우선 (직접 고른 카드 제외)",
}
# 사진·그림을 쓸 수 있는 카드 종류(안내·번호·표 카드는 인포그래픽/글로 그려 AI 이미지 비용을 아낀다)
PHOTO_TYPES = ("cover", "body", "single", "quote")
DEFAULT_STYLE = (
    "Authentic Korean editorial photography, realistic natural light, rich tonal depth, cinematic yet understated mood, "
    "crisp focus with gentle background separation, clean composition with breathing room."
)
SAFETY_RULE = (
    "Do NOT depict any identifiable real person or close-up face. ABSOLUTELY NO TEXT of any kind in the image: "
    "no letters, words, numbers, wall signs, clinic plaques, nameplates, book covers with readable titles, "
    "captions, logos, or watermarks."
)
_ASPECTS = (("16:9", 16 / 9), ("3:2", 3 / 2), ("4:3", 4 / 3), ("1:1", 1.0), ("4:5", 0.8), ("3:4", 0.75), ("9:16", 9 / 16))

GenerateFn = Callable[[str, str, str], Tuple[bytes, str, Dict[str, Any]]]  # (모델 ID, 프롬프트, 화면비) → (바이트, 확장자, 사용량)


def photo_slot_indexes(sb: EditableStoryboard) -> List[int]:
    """디자인이 사진을 쓰는 카드 번호(0부터)."""
    design = design_templates.get(sb.design_id)
    from cards.photo_layout import cover_hides_photo
    hidden = cover_hides_photo(sb)       # '큰 글자만' 표지에는 사진이 안 보이므로 배치·AI 생성을 하지 않는다
    return [i for i, s in enumerate(sb.card_slides) if s.slide_type in PHOTO_TYPES and design.uses_photo(s.slide_type)
            and not (hidden and s.slide_type == "cover")]


def slot_aspect(sb: EditableStoryboard) -> str:
    """사진 칸의 화면비에 가장 가까운 Gemini 지원 화면비."""
    design = design_templates.get(sb.design_id)
    if design.layout == "tri":
        parts = [max(1, int(x)) for x in (design.ratio or [2, 5, 3])[:3]]
        from cards.schema import CARD_ASPECTS
        ratio = 1080 / (CARD_ASPECTS.get(getattr(sb, "aspect", "4:5"), 1350) * parts[1] / sum(parts))
    elif design.layout == "oj":    # 온자람 전용: 표지·본문의 사진 칸은 폭 940 x 높이 약 450의 가로로 넓은 모양
        ratio = 940 / 450
    else:
        w, _, h = (design.image_aspect or "4:5").partition(":")
        ratio = float(w) / float(h or 1)
    return min(_ASPECTS, key=lambda a: abs(a[1] - ratio))[0]


def _asset(sb: EditableStoryboard, asset_id: Optional[str]) -> Optional[MediaAsset]:
    return sb.asset(asset_id)


def vault_candidates(limit: int = 12) -> List[MediaAsset]:
    """보관함에서 재사용할 이미지 후보(스타일 기준·★ 즐겨찾기·최신 순)를 돌려줍니다.
    자동 배치는 AI로 만든 그림만 쓴다 — '내 사진'은 다른 글에서 그 글의 동의를 받고 올린 사람 사진일 수 있어서,
    사용자가 보관함 고르기 창에서 직접 골라(다른 글 사진이면 확인 창을 거쳐) 넣을 때만 쓴다."""
    rows, _ = repo.search_assets(kind="image", source="ai", limit=limit)
    out: List[MediaAsset] = []
    for idx, row in enumerate(rows, 1):
        rel = row.get("rel_path") or ""
        if not rel:
            continue
        p = str(storage.abs_path(rel))
        if not os.path.exists(p):
            continue
        out.append(MediaAsset(
            id=f"V{idx}",
            kind="image",
            source="vault",
            path=p,
            original_name=row.get("filename") or os.path.basename(rel),
            width=int(row.get("width") or 0),
            height=int(row.get("height") or 0),
            description=row.get("prompt") or "",
        ))
    return out


def apply_mode(sb: EditableStoryboard, user_assets: Optional[List[MediaAsset]] = None) -> None:
    """모드에 맞게 내 사진(또는 보관함)을 사진 칸에 자동 배치합니다(직접 고른 카드는 그대로).
    own_only·own_first는 올린 사진을, vault_first는 올린 사진 + 보관함 자산을 차례로 배치합니다."""
    users = [a for a in (user_assets if user_assets is not None else sb.assets) if a.source == "user" and a.kind == "image"]   # 동영상은 쇼츠 장면에서만 직접 고른다
    for s in sb.card_slides:
        cur = _asset(sb, s.asset_id)
        if not s.asset_locked and (cur is None or cur.source in ("user", "vault")):
            s.asset_id = None
    if sb.image_mode == "ai_first":
        return
    queue: List[MediaAsset] = list(users)
    if sb.image_mode == "vault_first":
        known_paths = {a.path for a in sb.assets} | {a.path for a in queue}
        used_v = {int(a.id[1:]) for a in sb.assets if a.id.startswith("V") and a.id[1:].isdigit()}
        for cand in vault_candidates():
            if cand.path in known_paths:
                continue
            nxt = max(used_v, default=0) + 1
            used_v.add(nxt)
            v_asset = cand.model_copy(update={"id": f"V{nxt}"})
            sb.assets.append(v_asset)
            queue.append(v_asset)
            known_paths.add(v_asset.path)
    for i in photo_slot_indexes(sb):
        s = sb.card_slides[i]
        if s.asset_locked or s.asset_id:
            if s.asset_id and _asset(sb, s.asset_id) in queue:
                queue.remove(_asset(sb, s.asset_id))
            continue
        if queue:
            s.asset_id = queue.pop(0).id


def ai_targets(sb: EditableStoryboard) -> List[int]:
    """AI 이미지를 만들 카드 번호."""
    if sb.image_mode == "own_only":
        return []
    out = []
    for i in photo_slot_indexes(sb):
        s = sb.card_slides[i]
        if s.asset_locked:
            continue
        asset = _asset(sb, s.asset_id)
        # 이미 AI 이미지가 있는 칸은 다시 만들지 않는다(같은 비용을 두 번 쓰지 않게). 다시 만들려면 카드에서 사진을 '자동'으로 바꾼다.
        if asset is None or (sb.image_mode == "ai_first" and asset.source in ("user", "vault")):
            out.append(i)
    return out


def estimate(sb: EditableStoryboard, only: Optional[List[int]] = None) -> Dict[str, Any]:
    """실행 전 예상: AI로 만들 장수, 모델, 장당·합계 단가(미등록이면 None).
    `only`를 주면 그 카드(0부터)만 새로 만듭니다 — 이미 AI 이미지가 있어도 다시 만드는 경우."""
    targets = list(only) if only is not None else ai_targets(sb)
    existing_ai = sum(1 for s in sb.card_slides if (_asset(sb, s.asset_id) is not None and _asset(sb, s.asset_id).source == "ai"))
    model = repo.resolve_slot_model("image")
    size = current_image_size()
    per = repo.image_unit_price(model, size)
    return {"count": len(targets), "targets": targets, "model": model, "per_image": per, "existing_ai": existing_ai,
            "total_usd": (per * len(targets)) if per is not None else None, "aspect": slot_aspect(sb), "size": size}


def unpriced_note(est: Dict[str, Any]) -> str:
    """단가를 모를 때의 안내. 2K인데 1K 단가만 있으면 1K로 대신 셈하지 않고 그렇다고 알린다."""
    model = est.get("model") or {}
    if est.get("size") == "2K" and model.get("per_image") is not None:
        return (f"2K 단가 미등록(1K 단가 ${model['per_image']:g}보다 비쌉니다 — 설정 → 🤖 AI 연결·모델의 간편 설정에서 "
                "가격표를 다시 읽거나 해상도를 1K로 바꾸면 예상 금액이 보입니다)")
    return "단가 미등록(⚙️ 설정 → 🤖 AI 연결·모델에서 이미지 단가를 입력하면 예상 금액이 보입니다)"


def describe_estimate(est: Dict[str, Any]) -> str:
    if est["count"] == 0:
        if est.get("existing_ai"):
            return (f"AI 이미지 {est['existing_ai']}장이 이미 카드에 들어 있습니다 — 더 만들 칸이 없습니다. "
                    "다시 만들려면 카드별 [AI 이미지 다시 만들기]를 누르세요.")
        return "AI로 만들 칸이 없습니다(사진 칸이 모두 내 사진이거나 이미지 모드가 '내 사진만'입니다) — 비용이 들지 않습니다."
    if est["model"] is None:
        return (f"AI 이미지 {est['count']}장이 필요하지만 '이미지 생성' 모델이 없거나 꺼져 있습니다"
                "(⚙️ 설정 → 🤖 AI 연결·모델에서 지정하고 '사용'을 켜세요).")
    name = est["model"]["display_name"]
    if est["total_usd"] is None:
        return f"AI 이미지 {est['count']}장 · 모델 {name} · {unpriced_note(est)}"
    return f"AI 이미지 {est['count']}장 · 모델 {name} · 예상 ${est['total_usd']:.3f} (장당 {est.get('size', '1K')} ${est['per_image']:g})"


def recent_ai_prompts(limit: int = 8) -> List[str]:
    """보관함에 최근 쌓인 AI 그림 설명(최신부터) — 새로 만들 때 같은 장면·축·느낌을 피하는 데 쓴다."""
    try:
        rows, _ = repo.search_assets(kind="image", source="ai", limit=200)
    except Exception:  # noqa: BLE001
        return []
    rows.sort(key=lambda r: r.get("created_at") or "", reverse=True)   # 검색은 ★를 앞에 두므로 만든 순서로 다시
    return [r.get("prompt") or "" for r in rows[:limit]]


def scene_of(sb: EditableStoryboard, index: int) -> str:
    slide = sb.card_slides[index]
    return (slide.image_prompt or "").strip() or f"{slide.lead_headline.replace('*', '')}의 분위기를 상징하는 차분한 장면"


def build_prompt(sb: EditableStoryboard, index: int, variation: Optional[image_variety.Variation] = None,
                 previous: str = "", look: Optional[image_variety.Look] = None, planned: str = "") -> str:
    """카드 한 장의 그림 프롬프트. `planned`(cards/image_planner.py가 정한 장면)가 있으면 그 장면을, 없으면 카드의 장면 설명에
    장소·빛·시점(`variation`)을 붙인다(장면과 부딪히는 축은 뺌). 표지는 제목 자리를 비운 넓은 장면.
    `previous`(다시 만들 때 이전 그림 설명)가 있으면 그것과 다르게. `look`은 스타일·색감."""
    slide = sb.card_slides[index]
    design = design_templates.get(sb.design_id)
    style = design.style_prompt.strip() or DEFAULT_STYLE
    extra = COVER_SPACE if slide.slide_type == "cover" else ""
    if slide.image_prompt_user and slide.image_prompt.strip():
        return image_variety.compose_custom(slide.image_prompt, look.prompt(slide.image_prompt) if look else style, SAFETY_RULE,
                                            previous=previous, extra=extra)
    if look:
        style = look.prompt()
    if planned:
        return image_variety.compose(planned, None, style, SAFETY_RULE, previous=previous, extra=extra)
    if variation is None:
        variation = image_variety.Picker().next(view=COVER_VIEW if slide.slide_type == "cover" else None)
    scene = scene_of(sb, index)
    return image_variety.compose(scene, image_variety.fit(scene, variation, keep_light=look is None), style, SAFETY_RULE,
                                 previous=previous, extra=extra)


def card_looks(sb: EditableStoryboard, count: int, choice: str, recent: List[str], rng: random.Random,
               redo: bool = False) -> List[image_variety.Look]:
    """카드 묶음의 그림 느낌: 스타일은 묶음 전체에서 하나(이미 있는 AI 그림을 따름), 색감은 처음 만들 때 하나로 통일하고
    한 장만 다시 만들 때는 새로 고른다."""
    mine = [a.description for a in sb.assets if a.source == "ai" and a.kind == "image"][::-1]
    style = image_variety.valid_choice(choice)
    if style not in image_variety.STYLES:
        in_use = {s.asset_id for s in sb.card_slides if s.asset_id}
        kept = [image_variety.style_in(a.description) for a in sb.assets if a.id in in_use and a.source == "ai"]
        kept = [k for k in kept if k and (style == image_variety.AUTO or image_variety.STYLES[k][1] == style)]
        others = len([a for a in sb.assets if a.id in in_use and a.source == "ai"]) > 1
        style = kept[0] if kept and (others or not redo) else image_variety.pick_style(style, mine + recent, rng)
    palette = image_variety.pick_palettes(1, mine + recent, rng)[0]
    return [image_variety.Look(style, palette)] * count


COVER_VIEW = "wide establishing shot with lots of space"
COVER_SPACE = "Leave a calm, uncluttered area in the lower third for the title."


def _gemini_key() -> str:
    setting = repo.get_llm_setting("google")
    if not setting or not setting.get("is_active"):
        raise RuntimeError("Gemini API 키가 없습니다. ⚙️ 설정 → 🤖 AI 연결·모델의 간편 설정에서 Google 키를 넣으세요.")
    return decrypt_api_key(setting["encrypted_api_key"])


# 단가(장당 1K 기준)와 같은 해상도로 요청한다. 설정에서 1K / 2K 선택 가능.
IMAGE_SIZE = "1K"
_UNSET = object()


def current_image_size() -> str:
    val = (repo.get_app_settings().get("image_resolution") or IMAGE_SIZE).strip().upper()
    return val if val in ("1K", "2K") else IMAGE_SIZE


def current_style_ref_path() -> Optional[str]:
    rel = (repo.get_app_settings().get("image_style_ref_path") or "").strip()
    if not rel:
        return None
    path = str(storage.abs_path(rel))
    return path if os.path.exists(path) else None


def _ref_part(ref_image_path: Optional[str]):
    if not ref_image_path or not os.path.exists(ref_image_path):
        return None
    from google.genai import types

    im = ImageOps.exif_transpose(Image.open(ref_image_path)).convert("RGB")
    im.thumbnail((1024, 1024), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return types.Part.from_bytes(data=buf.getvalue(), mime_type="image/jpeg")


def _generate_gemini(
    model_id: str,
    prompt: str,
    aspect: str,
    *,
    image_size: Optional[str] = None,
    ref_image_path: Any = _UNSET,
) -> Tuple[bytes, str, Dict[str, Any]]:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=_gemini_key())
    target_size = image_size or current_image_size()
    resolved_ref = current_style_ref_path() if ref_image_path is _UNSET else ref_image_path
    ref_part = None
    try:
        ref_part = _ref_part(resolved_ref)
    except Exception:  # noqa: BLE001 — 참조 이미지 로딩 실패 시 텍스트만으로 생성
        ref_part = None

    def call(size, with_ref: bool):
        cfg = types.ImageConfig(aspect_ratio=aspect, **({"image_size": size} if size else {}))
        contents: Any = prompt
        if with_ref and ref_part is not None:
            contents = [
                ref_part,
                "ONLY borrow the color temperature and lighting mood from the reference image. "
                "Use a COMPLETELY DIFFERENT subject, setting, props, and camera angle as described below:\n" + prompt,
            ]
        return client.models.generate_content(
            model=model_id, contents=contents,
            config=types.GenerateContentConfig(response_modalities=["IMAGE"], image_config=cfg))

    try:
        response = call(target_size, True)
    except Exception as exc:  # noqa: BLE001
        text = str(exc).lower()
        if ref_part is not None and ("image" in text or "part" in text or "multimodal" in text or "unsupported" in text):
            try:
                response = call(target_size, False)
            except Exception as exc2:  # noqa: BLE001
                t2 = str(exc2).lower()
                if "image_size" in t2 or "imagesize" in t2 or ("invalid" in t2 and "size" in t2):
                    response = call(None, False)
                else:
                    raise
        elif "image_size" in text or "imagesize" in text or ("invalid" in text and "size" in text):
            response = call(None, True)
        else:
            raise
    usage = getattr(response, "usage_metadata", None)
    info = {"in": getattr(usage, "prompt_token_count", 0) or 0,
            "out": (getattr(usage, "candidates_token_count", 0) or 0) + (getattr(usage, "thoughts_token_count", 0) or 0)}
    for part in response.parts or []:
        if part.inline_data and part.inline_data.data:
            mime = part.inline_data.mime_type or "image/png"
            return part.inline_data.data, (".jpg" if "jpeg" in mime else ".png"), info
    raise RuntimeError("응답에 이미지가 없습니다(안전 필터 또는 프롬프트 문제).")


def test_generate_sample(model_id: str, image_size: Optional[str] = None) -> Tuple[bytes, str, Dict[str, Any]]:
    """설정 화면 시범 테스트용 1장 생성(장소·시점·그림 느낌은 매번 다르게)."""
    rng = random.Random()
    look = image_variety.Look(image_variety.pick_style(image_variety.saved_choice(), [], rng), image_variety.pick_palettes(1, [], rng)[0])
    scene = "A calm everyday scene that feels safe and hopeful"
    prompt = image_variety.compose(scene, image_variety.fit(scene, image_variety.Picker().next(), keep_light=False),
                                   look.prompt(), SAFETY_RULE)
    return _generate_gemini(model_id, prompt, "4:5", image_size=image_size, ref_image_path=current_style_ref_path())


def _next_g(sb: EditableStoryboard) -> int:
    nums = [int(a.id[1:]) for a in sb.assets if a.id.startswith("G") and a.id[1:].isdigit()]
    return max(nums, default=0) + 1


def generate_missing(
    sb: EditableStoryboard,
    out_dir: str,
    generate: Optional[GenerateFn] = None,
    progress: Optional[Callable[[str], None]] = None,
    only: Optional[List[int]] = None,
    rng: Optional[random.Random] = None,
    look: Optional[str] = None,
    keep_scenes: bool = False,
    source: str = "",
    ask: Optional[Callable[[str, str, int], str]] = None,
) -> Dict[str, Any]:
    """AI로 만들 카드의 이미지를 만들어 배치합니다. 반환: {"made": n, "failed": [(번호, 오류)], "estimate": …}.

    장면은 카드 내용으로 한꺼번에 기획합니다(cards/image_planner.py). `keep_scenes=True`면 카드의 장면 설명을 그대로 씁니다
    ('말로 고치기'로 그림을 바꿔 달라고 한 경우). `look`: 그림 느낌(image_variety.look_choices의 키, 비우면 마지막에 고른 값).

    '이미지 생성' 슬롯의 모델만 씁니다(없으면 오류). 한 장이 실패해도 나머지는 계속하지만, 인증·권한 오류면 즉시 멈춰
    불필요한 호출을 막습니다. 만든 장마다 사용량을 기록합니다(등록 단가가 있으면 금액 계산)."""
    est = estimate(sb, only)
    result: Dict[str, Any] = {"made": 0, "failed": [], "estimate": est}
    if not est["targets"]:
        return result
    model = est["model"]
    if model is None:
        raise RuntimeError("'이미지 생성' 모델이 지정되지 않았습니다. ⚙️ 설정 → 🤖 AI 연결·모델에서 지정하세요.")
    if generate is None:
        if model["vendor"] != "google":
            raise RuntimeError(f"이미지 생성은 현재 Google(Gemini) 모델만 지원합니다(지정된 모델: {model['vendor']}).")
        generate = _generate_gemini
    os.makedirs(os.path.join(out_dir, "ai"), exist_ok=True)
    # 이 카드 묶음에 이미 있는 AI 그림의 장소·빛·시점은 피하고, 이번에 만드는 장끼리도 겹치지 않게 고른다.
    rng = rng or random.Random()
    recent = recent_ai_prompts(16)
    picker = image_variety.Picker(rng=rng, avoid=[a.description for a in sb.assets if a.source == "ai"] + recent[:8])

    def prev_of(index: int) -> str:
        cur = _asset(sb, sb.card_slides[index].asset_id)
        return cur.description if (cur is not None and cur.source == "ai") else ""

    choice = image_variety.saved_choice() if look is None else look
    own_style = bool(design_templates.get(sb.design_id).style_prompt.strip()) and image_variety.valid_choice(choice) == image_variety.AUTO
    looks: Dict[int, image_variety.Look] = {}
    if not own_style:      # 디자인에 그림 스타일이 정해져 있으면(이전 일러스트형 등) 자동일 때는 그 스타일을 따른다
        looks = dict(zip(est["targets"], card_looks(sb, len(est["targets"]), choice, recent, rng, redo=only is not None)))
    planned: Dict[int, image_planner.Planned] = {}
    auto = [i for i in est["targets"] if not (sb.card_slides[i].image_prompt_user and sb.card_slides[i].image_prompt.strip())]
    if looks and auto and not keep_scenes:
        if progress:
            progress("그림 장면을 정하는 중…")
        spots = [image_planner.Spot(" / ".join(t for t in (sb.card_slides[i].lead_headline.replace("*", ""),
                                                             sb.card_slides[i].body_content.replace("\n", " "),
                                                             sb.card_slides[i].takeaway) if t),
                                    cover=sb.card_slides[i].slide_type == "cover", previous=prev_of(i)) for i in auto]
        text = source or "\n".join(f"{s.lead_headline}: {s.body_content}".replace("*", "") for s in sb.card_slides)
        mine = [a.description for a in sb.assets if a.source == "ai" and a.kind == "image"][::-1]
        result_plan = image_planner.plan(text, spots, [looks[i] for i in auto], list(dict.fromkeys(mine + recent)), rng, ask=ask)
        planned = {auto[k]: v for k, v in result_plan.items()}
    for n, index in enumerate(est["targets"], 1):
        if progress:
            progress(f"AI 이미지 만드는 중… ({n}/{len(est['targets'])})")
        slide = sb.card_slides[index]
        previous = prev_of(index)
        variation = picker.next(view=COVER_VIEW if slide.slide_type == "cover" else None)
        scene = planned.get(index)
        prompt = build_prompt(sb, index, variation, previous=previous, look=looks.get(index), planned=scene.scene if scene else "")
        custom = bool(slide.image_prompt_user and slide.image_prompt.strip())
        if custom:
            desc = image_variety.custom_summary(slide.image_prompt, looks.get(index))
        elif scene:
            desc = image_variety.summary(scene.caption, None, looks.get(index))
        else:
            own = scene_of(sb, index)
            desc = image_variety.summary(own, image_variety.fit(own, variation, keep_light=index not in looks), looks.get(index))
        call = generate
        if previous and generate is _generate_gemini:
            # 다시 만들 때는 스타일 기준 이미지를 붙이지 않는다 — 참조 그림이 구도·소재까지 끌어당겨 비슷해지는 것을 막는다.
            call = functools.partial(_generate_gemini, ref_image_path=None)
        try:
            data, ext, usage = call(model["model_id"], prompt, est["aspect"])
        except Exception as exc:  # noqa: BLE001 — 한 장 실패가 전체를 막지 않게(인증 오류는 아래에서 멈춤)
            result["failed"].append((index + 1, f"{type(exc).__name__}: {str(exc)[:120]}"))
            if any(w in str(exc).lower() for w in ("api key", "api_key", "permission", "unauthorized", "403", "401")):
                break
            continue
        asset_id = f"G{_next_g(sb)}"
        # 만든 그림은 이미지 보관함 한 곳에만 원본 그대로 둔다(카드 폴더에 한 벌 더 두지 않음 — 지울 때는 보관함이
        # 이 카드가 쓰는지 확인한다). 보관함에 못 넣으면 예전처럼 카드 폴더에 둔다.
        try:
            rel = storage.save_upload(
                data, f"AI_card_{asset_id}{ext}", source="ai", category="카드뉴스", tags=["카드뉴스", "AI"],
                prompt=desc[:400], model_id=model["model_id"],
                cost_usd=est["per_image"],
                keep_original=True,
            )
            path = str(storage.abs_path(rel))
        except Exception:  # noqa: BLE001 — 보관함 적재 실패가 카드 생성을 막지 않게
            path = os.path.join(out_dir, "ai", f"{asset_id}{ext}")
            with open(path, "wb") as f:
                f.write(data)
        sb.assets.append(MediaAsset(id=asset_id, kind="image", source="ai", path=path, original_name=f"AI_{asset_id}{ext}",
                                    description=desc))
        sb.card_slides[index].asset_id = asset_id
        if only is not None:   # 카드에서 직접 'AI로 다시 만들기'를 고른 칸은 자동 배치·다른 AI 실행이 건드리지 않게 한다
            sb.card_slides[index].asset_locked = True
        repo.log_usage("image", vendor=model["vendor"], model=model["model_id"], image_count=1,
                       est_input_tokens=int(usage.get("in", 0)), est_output_tokens=int(usage.get("out", 0)), note="card-image",
                       image_size=est.get("size", "1K"))
        result["made"] += 1
    return result
