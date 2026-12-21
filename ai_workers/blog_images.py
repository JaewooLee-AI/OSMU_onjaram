"""블로그 '사진 자리'를 AI 이미지로 채우기 — 사용자가 직접 누를 때만 동작하는 선택 기능입니다.

사진을 올리지 않고 글을 만들면 본문에 '📷 사진 자리'(어떤 사진을 넣으면 좋은지 설명) 표시가 남습니다. 이 표시는 그대로 두고,
사용자가 [AI 이미지로 채우기]를 고르면 자리 설명으로 그림을 만들어 그 자리에 `[IMAGE: 경로]`로 넣습니다(사진을 올렸을 때와 같은 경로).

- 모델: 설정의 '이미지 생성' 슬롯(`repo.resolve_slot_model("image")`) — 카드 이미지와 같은 어댑터(`cards.images._generate_gemini`).
- 비용: 실행 전 `plan`으로 장수·예상 금액을 보여 주고 확인을 받습니다. 한 번에 `MAX_IMAGES`장까지.
- 개인정보·윤리: 실존·식별 가능한 인물, 글자·로고를 그리지 않는다는 규칙(`images.SAFETY_RULE`)을 항상 붙입니다.
- 앞 자리부터 차례로 만들고, 한 장이 실패하면 거기서 멈춥니다(만든 것까지만 넣고 나머지 자리 표시는 그대로 남음). 만든 장마다 사용 기록(kind='image')을 남깁니다.
"""
from __future__ import annotations

import random
from typing import Any, Callable, Dict, Optional

from ai_workers import formatting
from cards import image_variety, images
from core import repo, storage

MAX_IMAGES = 4
ASPECT = "4:3"
Progress = Optional[Callable[[str], None]]


def plan(campaign: Dict[str, Any]) -> Dict[str, Any]:
    """실행 전 예상: 채울 수 있는 사진 자리 수, 만들 장수, 모델, 단가·합계(미등록이면 None)."""
    slots = formatting.open_photo_hints(campaign.get("content") or "", campaign.get("content_format"))
    count = min(len(slots), MAX_IMAGES)
    model = repo.resolve_slot_model("image")
    size = images.current_image_size()
    per = repo.image_unit_price(model, size)
    return {"slots": len(slots), "count": count, "model": model, "per_image": per, "size": size,
            "total_usd": (per * count) if per is not None else None}


def upfront(campaign: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """글을 만들기 전에 물어볼지: 올린 사진이 없고 이미지 모델이 있으면 {model, per_image, max_usd, max_count}. 아니면 None.
    사진 자리 수는 글을 써 봐야 알므로 최대 MAX_IMAGES장 기준 금액을 보인다."""
    if campaign.get("storage_file_paths"):
        return None
    model = repo.resolve_slot_model("image")
    if model is None:
        return None
    per = repo.image_unit_price(model, images.current_image_size())
    return {"model": model, "per_image": per, "max_count": MAX_IMAGES,
            "max_usd": (per * MAX_IMAGES) if per is not None else None}


def describe_upfront(info: Dict[str, Any]) -> str:
    cost = (f"예상 최대 ${info['max_usd']:.2f} (약 {info['max_usd'] * repo.get_usd_krw():,.0f}원, 장당 ${info['per_image']:g})"
            if info.get("max_usd") is not None else "단가 미등록")
    return f"글을 다 쓴 뒤 사진 자리(최대 {info['max_count']}곳)를 AI 이미지로 바로 채웁니다 · 모델 {info['model']['display_name']} · {cost}"


def describe(est: Dict[str, Any]) -> str:
    if est["slots"] == 0:
        return "AI 이미지를 넣을 '사진 자리'가 없습니다(사진을 이미 넣었거나 서식 강도가 '없음'입니다)."
    if est["model"] is None:
        return "'이미지 생성' 모델이 없거나 꺼져 있습니다(⚙️ 설정 → 🤖 AI 연결·모델에서 지정하고 '사용'을 켜세요)."
    name = est["model"]["display_name"]
    more = f" (사진 자리 {est['slots']}곳 중 앞의 {est['count']}곳)" if est["slots"] > est["count"] else ""
    if est["total_usd"] is None:
        return f"AI 이미지 {est['count']}장{more} · 모델 {name} · {images.unpriced_note(est)}"
    return f"AI 이미지 {est['count']}장{more} · 모델 {name} · 예상 ${est['total_usd']:.3f} (장당 {est.get('size', '1K')} ${est['per_image']:g})"


def build_prompt(caption: str, slot_index: int = 0, variation: Optional[image_variety.Variation] = None) -> str:
    """사진 자리 설명 + 장소·빛·시점(장마다 다르게). `slot_index`는 예전 호출과의 호환용."""
    scene = (caption or "").strip() or "차분하고 따뜻한 분위기의 장면"
    variation = variation or image_variety.Picker().next()
    return image_variety.compose(scene, variation, images.DEFAULT_STYLE, images.SAFETY_RULE)


def caption_for(hint_caption: str) -> str:
    """AI 이미지의 사진 설명. 사진 자리 설명(무엇을 그렸는지) + 'AI로 만든 그림'임을 밝히는 꼬리표."""
    base = (hint_caption or "").strip().rstrip(".")
    return f"{base} (AI로 만든 이미지)" if base else "AI로 만든 이미지"


def slot_captions(campaign: Dict[str, Any]) -> list:
    """AI로 채울 사진 자리의 설명(앞에서부터 MAX_IMAGES곳) — 확인 창에서 사용자가 고쳐 쓸 수 있게 보여 준다."""
    slots = formatting.open_photo_hints(campaign.get("content") or "", campaign.get("content_format"))
    return [(h.get("caption") or "").strip() for h in slots[:MAX_IMAGES]]


def generate(campaign_id: str, generate_fn: Optional[images.GenerateFn] = None, progress: Progress = None,
             rng: Optional[random.Random] = None, scenes: Optional[Dict[int, str]] = None) -> Dict[str, Any]:
    """사진 자리에 AI 이미지를 만들어 넣고 글에 저장합니다. 반환: {"made": n, "failed": [(번호, 오류)]}.
    `scenes`: {자리 순서(0부터): 사용자가 직접 쓴 장면 설명} — 그 자리는 자동 장소·빛·시점 없이 쓴 그대로(안전 규칙은 붙임)."""
    scenes = {int(k): v.strip() for k, v in (scenes or {}).items() if (v or "").strip()}
    campaign = repo.get_campaign(campaign_id) or {}
    est = plan(campaign)
    result: Dict[str, Any] = {"made": 0, "failed": []}
    if not est["count"]:
        return result
    model = est["model"]
    if model is None:
        raise RuntimeError("'이미지 생성' 모델이 지정되지 않았습니다. ⚙️ 설정 → 🤖 AI 연결·모델에서 지정하세요.")
    if generate_fn is None:
        if model["vendor"] != "google":
            raise RuntimeError(f"이미지 생성은 현재 Google(Gemini) 모델만 지원합니다(지정된 모델: {model['vendor']}).")
        generate_fn = images._generate_gemini

    slots = formatting.open_photo_hints(campaign.get("content") or "", campaign.get("content_format"))[:est["count"]]
    made_paths = []
    captions = []
    # 최근에 만든 AI 그림의 장소·빛·시점은 피하고, 이번 글의 사진 자리끼리도 겹치지 않게 고른다.
    picker = image_variety.Picker(rng=rng, avoid=images.recent_ai_prompts())
    with repo.usage_scope(campaign_id):
        for n, hint in enumerate(slots, 1):
            if progress:
                progress(f"AI 이미지 만드는 중… ({n}/{len(slots)})")
            own = scenes.get(n - 1)
            try:
                variation = picker.next()
                prompt = (image_variety.compose_custom(own, images.DEFAULT_STYLE, images.SAFETY_RULE) if own
                          else build_prompt(hint.get("caption", ""), variation=variation))
                data, ext, usage = generate_fn(model["model_id"], prompt, ASPECT)
            except Exception as exc:  # noqa: BLE001
                result["failed"].append((n, f"{type(exc).__name__}: {str(exc)[:120]}"))
                break   # 앞 자리부터 차례로 채우므로, 한 장이 실패하면 거기서 멈춰 그림과 자리 설명이 어긋나지 않게 한다
            made_paths.append(
                storage.save_upload(
                    data,
                    f"AI_blog_{n}{ext}",
                    source="ai",
                    category="블로그",
                    tags=["블로그", "AI"],
                    prompt=(image_variety.custom_summary(own) if own else image_variety.summary(hint.get("caption") or "", variation))[:240],
                    model_id=model["model_id"],
                    cost_usd=est["per_image"],
                )
            )
            captions.append(caption_for(own[:80] if own else hint.get("caption", "")))
            repo.log_usage("image", vendor=model["vendor"], model=model["model_id"], image_count=1,
                           est_input_tokens=int(usage.get("in", 0)), est_output_tokens=int(usage.get("out", 0)), note="blog-image",
                           image_size=est.get("size", "1K"))
            result["made"] += 1
    if not made_paths:
        return result

    fresh = repo.get_campaign(campaign_id) or {}
    attached = list(fresh.get("storage_file_paths") or [])
    attached += [p for p in made_paths if p not in attached]
    content, fmt, placed = formatting.fill_photo_hints(fresh.get("content") or "", fresh.get("content_format"), made_paths)
    repo.update_campaign(campaign_id, storage_file_paths=attached, content=content, content_format=fmt)
    # 사진을 올렸을 때처럼 '사진 설명'도 넣는다(시뮬레이터·게시 화면의 설명 칸). 실제 사진이 아님을 설명에 밝힌다.
    fmt = dict(fmt or {})
    fmt["items"] = list(fmt.get("items") or []) + [
        {"type": "photo_caption", "path": path, "caption": cap} for path, cap in zip(made_paths[:placed], captions)]
    repo.update_campaign(campaign_id, content_format=fmt)
    result["placed"] = placed
    return result
