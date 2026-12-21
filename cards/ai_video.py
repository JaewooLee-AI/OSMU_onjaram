"""쇼츠 표지 장면 AI 영상(선택) — '영상 생성' 슬롯의 Gemini Omni 모델로 첫 장면에 깔 짧은 세로 영상을 만듭니다.

- 비용이 드는 기능이라 화면은 실행 전에 `estimate`(등록 단가 × 초, 해상도별)를 보이고 확인을 받은 뒤 `make_cover_video`를 부릅니다.
  단가가 없으면 지어내지 않고 '단가 미등록'.
- 만든 영상은 이미지 보관함과 같은 저장소에 한 벌(출처 ai)만 두고, 스토리보드에 동영상 에셋(G번호, source ai)으로 더해
  첫 장면(`shorts_scenes[0].asset_id`)에 지정합니다. 올린 동영상 자동 이어 재생은 AI 영상을 쓰지 않습니다(그 장면에만).
- 영상의 소리는 쓰지 않습니다(쇼츠 소리는 내레이션 + 배경 음악). 프롬프트에 실존 인물·얼굴 클로즈업·글자 금지를 항상 붙입니다.
- 호출: google-genai `client.interactions.create(model, input, response_format={type: video, aspect_ratio 9:16, resolution, duration})`
  (aistudio.google.com/docs/omni). **로컬 검증 필요**: 실제 호출·생성 시간·품질·청구 금액.
"""
from __future__ import annotations

import base64
from typing import Any, Callable, Dict, Optional

from cards import ffmpeg_tools, image_variety, images
from cards.schema import EditableStoryboard, MediaAsset
from core import repo, storage

RESOLUTIONS = {"360p": "360p (가장 저렴)", "720p": "720p (권장)", "1080p": "1080p (선명, 비쌈)"}
DEFAULT_RESOLUTION = "720p"
SECONDS_CHOICES = (4, 6, 8)
DEFAULT_SECONDS = 6
MIN_SECONDS, MAX_SECONDS = 3, 15            # Omni가 만들 수 있는 길이
VIDEO_STYLE = (
    "Calm, warm, authentic Korean documentary footage. Slow, gentle camera movement (slow push-in or soft pan), "
    "natural light, soft focus depth, steady and unhurried."
)
VIDEO_SAFETY = (
    "Do NOT show any identifiable real person or close-up face; people may appear only as hands, backs, silhouettes "
    "or from far away. No hospital, clinic or therapy-session imagery, no tears or distress. "
    "ABSOLUTELY NO TEXT of any kind: no letters, numbers, signs, captions, logos or watermarks. "
    "No speech or dialogue; only soft ambient sound."
)
COVER_SPACE = "Vertical 9:16 frame. Keep the upper third calm and uncluttered so a title can sit there."
GenerateFn = Callable[[str, str, int, str], bytes]      # (모델 ID, 프롬프트, 초, 해상도) → MP4 바이트


def model() -> Optional[Dict[str, Any]]:
    return repo.resolve_slot_model("video")


def unit_price(entry: Optional[Dict[str, Any]], resolution: str = DEFAULT_RESOLUTION) -> Optional[float]:
    """해상도별 영상 1초 단가. 모델 옵션 `per_second_res`(공식 가격표에서 읽은 값) → 720p는 `per_second`.
    그 해상도 단가를 모르면 None — 다른 해상도 단가로 대신 셈하지 않는다."""
    if not entry:
        return None
    by_res = (entry.get("options") or {}).get("per_second_res") or {}
    if resolution in by_res:
        return float(by_res[resolution])
    if resolution == "720p" and entry.get("per_second") is not None:
        return float(entry["per_second"])
    return None


def estimate(seconds: int = DEFAULT_SECONDS, resolution: str = DEFAULT_RESOLUTION) -> Dict[str, Any]:
    seconds = max(MIN_SECONDS, min(MAX_SECONDS, int(seconds)))
    m = model()
    per = unit_price(m, resolution)
    return {"model": m, "seconds": seconds, "resolution": resolution, "per_second": per,
            "total_usd": round(per * seconds, 4) if per is not None else None}


def describe_estimate(est: Dict[str, Any]) -> str:
    if est["model"] is None:
        return ("'AI 영상' 모델이 없거나 꺼져 있습니다 — ⚙️ 설정 → 🤖 AI 연결·모델의 간편 설정에서 가격표를 읽고 "
                "영상 모델(Gemini Omni)을 적용하세요.")
    name = est["model"]["display_name"]
    head = f"표지 장면 AI 영상 {est['seconds']}초 · {est['resolution']} · 모델 {name}"
    if est["total_usd"] is None:
        return head + f" · 단가 미등록({est['resolution']} 1초 단가를 모릅니다 — 간편 설정에서 가격표를 다시 읽으세요)"
    won = est["total_usd"] * repo.get_usd_krw()
    return head + f" · 예상 ${est['total_usd']:.2f} (약 {won:,.0f}원, 1초 ${est['per_second']:g})"


def cover_card_index(sb: EditableStoryboard) -> int:
    """첫 장면이 보여 주는 카드(0부터)."""
    scenes = sb.shorts_scenes or []
    first = (scenes[0].source_cards or [1])[0] if scenes else 1
    return max(0, min(first, len(sb.card_slides)) - 1)


def current_cover_video(sb: EditableStoryboard) -> Optional[MediaAsset]:
    if not sb.shorts_scenes:
        return None
    a = sb.asset(sb.shorts_scenes[0].asset_id) if sb.shorts_scenes[0].asset_id else None
    return a if (a is not None and a.kind == "video" and a.source == "ai") else None


def build_prompt(sb: EditableStoryboard, variation: Optional[image_variety.Variation] = None, previous: str = "",
                 user_prompt: str = "") -> str:
    """표지 카드 장면(또는 사용자가 직접 쓴 장면) + 영상 스타일 + 안전 규칙."""
    if (user_prompt or "").strip():
        return image_variety.compose_custom(user_prompt, VIDEO_STYLE, VIDEO_SAFETY, previous=previous, extra=COVER_SPACE)
    scene = images.scene_of(sb, cover_card_index(sb)) if sb.card_slides else "차분하고 따뜻한 마음 돌봄의 분위기"
    if variation is None:
        variation = image_variety.Picker().next(view=images.COVER_VIEW)
    return image_variety.compose(scene, variation, VIDEO_STYLE, VIDEO_SAFETY, previous=previous, extra=COVER_SPACE)


def _generate_omni(model_id: str, prompt: str, seconds: int, resolution: str) -> bytes:
    from google import genai

    client = genai.Client(api_key=images._gemini_key())
    if not hasattr(client, "interactions"):
        raise RuntimeError("설치된 google-genai 판이 낮아 영상 생성(Interactions API)을 쓸 수 없습니다 — 앱을 새 판으로 업데이트하세요.")
    interaction = client.interactions.create(
        model=model_id, input=prompt,
        response_format={"type": "video", "aspect_ratio": "9:16", "resolution": resolution, "duration": f"{int(seconds)}s"},
    )
    video = getattr(interaction, "output_video", None)
    data = getattr(video, "data", None) if video is not None else None
    if not data:
        raise RuntimeError("영상 결과가 비어 있습니다(안전 기준에 걸렸을 수 있습니다 — 카드 문구를 바꿔 다시 시도하세요).")
    return base64.b64decode(data) if isinstance(data, str) else bytes(data)


def make_cover_video(sb: EditableStoryboard, seconds: int = DEFAULT_SECONDS, resolution: str = DEFAULT_RESOLUTION,
                     generate: Optional[GenerateFn] = None, progress: Optional[Callable[[str], None]] = None,
                     user_prompt: str = "") -> Dict[str, Any]:
    """표지 장면 AI 영상을 만들어 첫 장면에 지정합니다. 반환: {"asset_id", "path", "estimate"}. 실패하면 예외(비용 기록 없음)."""
    if not sb.shorts_scenes:
        raise RuntimeError("먼저 [카드에서 대본 만들기]로 쇼츠 대본을 만드세요.")
    est = estimate(seconds, resolution)
    m = est["model"]
    if m is None:
        raise RuntimeError(describe_estimate(est))
    if generate is None:
        if m["vendor"] != "google":
            raise RuntimeError(f"AI 영상은 현재 Google(Gemini Omni) 모델만 지원합니다(지정된 모델: {m['vendor']}).")
        generate = _generate_omni
    prev = current_cover_video(sb)
    picker = image_variety.Picker(avoid=[a.description for a in sb.assets if a.source == "ai"])
    variation = picker.next(view=images.COVER_VIEW)
    prompt = build_prompt(sb, variation, previous=prev.description if prev else "", user_prompt=user_prompt)
    if progress:
        progress(f"AI 영상을 만드는 중… ({est['seconds']}초 · {est['resolution']}, 1~3분 걸릴 수 있어요)")
    data = generate(m["model_id"], prompt, est["seconds"], est["resolution"])
    if not data or len(data) < 1000:
        raise RuntimeError("받은 영상이 너무 작습니다 — 다시 시도하세요.")
    desc = (image_variety.custom_summary(user_prompt) if (user_prompt or "").strip() else
            image_variety.summary(images.scene_of(sb, cover_card_index(sb)) if sb.card_slides else "표지", variation))
    asset_id = f"G{images._next_g(sb)}"
    rel = storage.save_video(f"AI_쇼츠표지_{asset_id}.mp4", raw=data, source="ai", category="쇼츠", tags=["쇼츠", "AI 영상"],
                             prompt=desc[:240], model_id=m["model_id"], cost_usd=est["total_usd"])
    path = str(storage.abs_path(rel))
    sb.assets.append(MediaAsset(id=asset_id, kind="video", source="ai", path=path, duration=ffmpeg_tools.probe_duration(path),
                                original_name=f"AI 영상 {asset_id}", description=desc))
    sb.shorts_scenes[0].asset_id = asset_id
    sb.shorts_scenes[0].clip_start = 0.0
    repo.log_usage("video", vendor=m["vendor"], model=m["model_id"], seconds=est["seconds"],
                   note=f"shorts-cover-video {est['resolution']}", cost_usd=est["total_usd"])
    return {"asset_id": asset_id, "path": path, "estimate": est}


def reattach(sb: EditableStoryboard) -> bool:
    """대본을 다시 만들면 장면별 미디어가 지워진다 — 마지막으로 만든 AI 표지 영상을 첫 장면에 다시 붙인다(돈 들여 만든 것을 잃지 않게)."""
    if not sb.shorts_scenes:
        return False
    cur = sb.asset(sb.shorts_scenes[0].asset_id) if sb.shorts_scenes[0].asset_id else None
    if cur is not None and cur.kind == "video":       # 사용자가 이 장면에 영상을 직접 골랐으면 그대로
        return False
    vids = [a for a in sb.assets if a.kind == "video" and a.source == "ai" and a.path]
    if not vids:
        return False
    sb.shorts_scenes[0].asset_id = vids[-1].id
    sb.shorts_scenes[0].clip_start = 0.0
    return True


# --- 보관함의 AI 영상 다시 쓰기 ---------------------------------------------------

def vault_videos(query: str = "", favorite_only: bool = False, limit: int = 60) -> list:
    """보관함에 쌓인 AI 영상(숨긴 것 제외, 즐겨찾기 먼저). 내 동영상(올린 현장 영상)은 글마다 동의를 받은 것이라 넣지 않는다."""
    rows, _ = repo.search_assets(query=query, source="ai", favorite_only=favorite_only, kind="video", limit=limit)
    return rows


def thumbnail(path: str) -> Optional[str]:
    """영상의 대표 장면 그림(데이터 폴더 previews/video_thumbs에 한 번만 만듦). 못 만들면 None."""
    import hashlib
    import os

    from cards.preview import PREVIEW_DIR
    if not path or not os.path.exists(path):
        return None
    out = os.path.join(PREVIEW_DIR, "video_thumbs", hashlib.sha1(path.encode("utf-8")).hexdigest()[:16] + ".png")
    if os.path.exists(out):
        return out
    data = ffmpeg_tools.extract_frame(path)
    if not data:
        return None
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "wb") as f:
        f.write(data)
    return out


def use_vault_video(sb: EditableStoryboard, item: Dict[str, Any], scene_index: int = 0) -> MediaAsset:
    """보관함의 AI 영상(`assets` 행)을 이 글의 쇼츠 장면에 넣는다(추가 비용 없음). 이미 이 글에 있는 영상이면 그것을 다시 쓴다."""
    if not sb.shorts_scenes:
        raise RuntimeError("먼저 [카드에서 대본 만들기]로 쇼츠 대본을 만드세요.")
    path = str(storage.abs_path(item["rel_path"]))
    import os
    if not os.path.exists(path):
        raise RuntimeError("보관함에 영상 파일이 없습니다(지워졌을 수 있습니다).")
    asset = next((a for a in sb.assets if a.kind == "video" and a.path == path), None)
    if asset is None:
        asset = MediaAsset(id=f"G{images._next_g(sb)}", kind="video", source="ai", path=path,
                           duration=ffmpeg_tools.probe_duration(path), original_name="AI 영상 · 보관함",
                           description=(item.get("prompt") or "")[:240])
        sb.assets.append(asset)
    scene_index = max(0, min(int(scene_index), len(sb.shorts_scenes) - 1))
    sb.shorts_scenes[scene_index].asset_id = asset.id
    sb.shorts_scenes[scene_index].clip_start = 0.0
    repo.increment_asset_usage(item["rel_path"])
    return asset
