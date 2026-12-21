"""AI 이미지 다양성: 장마다 다른 장소·빛·시점, 다시 만들 때 이전 그림과 다르게, 스타일 기준은 다시 만들 때 끊기.
(실제 이미지 모델은 부르지 않음)"""
import io
import random

from PIL import Image

from ai_workers import blog_images
from cards import image_variety, images
from cards.director import plan_cards
from core import repo
from core.brand_seed import seed_if_empty


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (90, 140, 120)).save(buf, "PNG")
    return buf.getvalue()


def test_picker_gives_distinct_axes_and_avoids_previous():
    picker = image_variety.Picker(rng=random.Random(1))
    vs = [picker.next() for _ in range(6)]
    assert len({v.setting for v in vs}) == 6 and len({v.light for v in vs}) == 6 and len({v.view for v in vs}) == 6
    prev = image_variety.summary("a bench", vs[0])
    again = image_variety.Picker(rng=random.Random(1), avoid=[prev]).next()
    assert again.setting != vs[0].setting and again.light != vs[0].light and again.view != vs[0].view
    # 다 쓴 뒤에도 멈추지 않는다
    long = image_variety.Picker(rng=random.Random(2))
    assert len([long.next() for _ in range(40)]) == 40


def test_prompt_has_axes_and_no_named_prop_ban():
    sb, _ = plan_cards("마음이 지칠 땐 잠시 쉬어도 됩니다. 1. 호흡 2. 산책", "empathy", use_llm=False, image_mode="ai_first")
    i = images.photo_slot_indexes(sb)[0]
    prompt = images.build_prompt(sb, i)
    assert "Setting:" in prompt and "Camera:" in prompt and image_variety.PROPS_RULE in prompt
    assert "teacup" not in prompt.lower() and "potted" not in prompt.lower()   # 물건 이름을 적으면 오히려 나온다
    assert "identifiable real person" in prompt and "NO TEXT" in prompt


def test_card_generation_varies_each_image_and_regeneration_differs(tmp_path, monkeypatch):
    seed_if_empty()
    repo.set_slot("image", repo.upsert_model("google", "img-v", "Img V", ["image"], per_image=0.05))
    calls = []

    def fake(model_id, prompt, aspect, **kw):
        calls.append((prompt, kw))
        return _png(), ".png", {"in": 1, "out": 1}

    monkeypatch.setattr(images, "_generate_gemini", fake)
    sb, _ = plan_cards("마음이 지칠 땐 잠시 쉬어도 됩니다. 산책이 도움이 됩니다. 이야기를 나눠 보세요.", "empathy",
                       use_llm=False, image_mode="ai_first")
    out = images.generate_missing(sb, str(tmp_path), rng=random.Random(3))
    assert out["made"] >= 2
    settings = [line for p, _ in calls for line in p.splitlines() if line.startswith("Setting:")]
    assert len(set(settings)) == len(settings)                       # 한 번에 만드는 장끼리 장소·빛·시점이 겹치지 않음
    assert all(kw == {} for _, kw in calls)                          # 처음 만들 때는 스타일 기준(설정값)을 그대로 씀

    target = images.photo_slot_indexes(sb)[0]
    before = sb.asset(sb.card_slides[target].asset_id).description
    calls.clear()
    images.generate_missing(sb, str(tmp_path), only=[target], rng=random.Random(3))
    prompt, kw = calls[0]
    assert "clearly different from the previous image" in prompt and before[:40] in prompt
    assert kw == {"ref_image_path": None}                            # 다시 만들 때는 참조 그림을 붙이지 않음
    old_setting = before.split(" | ")[1].split(" · ")[0]
    assert f"Setting: {old_setting}." not in prompt
    # 보관함에도 어떤 장소·빛·시점으로 만들었는지 남는다(다음 생성이 피하는 데 씀)
    assert any(" | " in (p or "") for p in images.recent_ai_prompts())


def test_blog_images_vary_by_slot():
    seed_if_empty()
    repo.set_slot("image", repo.upsert_model("google", "img-b", "Img B", ["image"], per_image=0.05))
    cid = repo.insert_campaign("manual", memo="m")["id"]
    repo.update_campaign(cid, content="첫 문단\n\n둘째 문단\n\n셋째 문단", content_format={"items": [
        {"id": 1, "type": "photo_hint", "after": "첫 문단", "caption": "따뜻한 창가"},
        {"id": 2, "type": "photo_hint", "after": "둘째 문단", "caption": "따뜻한 창가"},
        {"id": 3, "type": "photo_hint", "after": "셋째 문단", "caption": "따뜻한 창가"}]})
    prompts = []
    res = blog_images.generate(cid, generate_fn=lambda m, p, a: (prompts.append(p), (_png(), ".png", {}))[1],
                               rng=random.Random(5))
    assert res["made"] == 3
    settings = [next(line for line in p.splitlines() if line.startswith("Setting:")) for p in prompts]
    assert len(set(settings)) == 3                                    # 같은 설명이어도 장소가 다르다
