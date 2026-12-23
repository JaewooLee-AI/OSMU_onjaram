"""AI 이미지 다양성: 장마다 다른 장소·빛·시점, 다시 만들 때 이전 그림과 다르게, 스타일 기준은 다시 만들 때 끊기.
(실제 이미지 모델은 부르지 않음)"""
import io
import json
import random

import pytest
from PIL import Image

from ai_workers import blog_images
from cards import image_planner, image_variety, images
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
        {"id": 1, "type": "photo_hint", "after": "첫 문단", "caption": "마음을 돌보는 시간"},
        {"id": 2, "type": "photo_hint", "after": "둘째 문단", "caption": "마음을 돌보는 시간"},
        {"id": 3, "type": "photo_hint", "after": "셋째 문단", "caption": "마음을 돌보는 시간"}]})
    prompts = []
    res = blog_images.generate(cid, generate_fn=lambda m, p, a: (prompts.append(p), (_png(), ".png", {}))[1],
                               rng=random.Random(5))
    assert res["made"] == 3
    settings = [next(line for line in p.splitlines() if line.startswith("Setting:")) for p in prompts]
    assert len(set(settings)) == 3                                    # 같은 설명이어도 장소가 다르다


# --- 2차: 장면 기획·그림 느낌(스타일·색감) ----------------------------------------------

def _slots_campaign(captions):
    seed_if_empty()
    repo.set_slot("image", repo.upsert_model("google", "img-b", "Img B", ["image"], per_image=0.05))
    cid = repo.insert_campaign("manual", memo="m")["id"]
    paras = [f"문단 {n}" for n in range(len(captions))]
    repo.update_campaign(cid, content="\n\n".join(paras), content_format={"items": [
        {"id": n, "type": "photo_hint", "after": paras[n], "caption": c} for n, c in enumerate(captions)]})
    return cid


def _answer(n):
    return json.dumps({"scenes": [{"n": i + 1, "scene": f"Scene number {i + 1} by a bridge", "caption": f"다리 풍경 [{i + 1}]"}
                                  for i in range(n)]})


@pytest.mark.parametrize("scene, setting, light", [
    ("따뜻한 김이 올라오는 도자기 머그잔과 목화솜", "", "L"),            # 시장 바닥의 머그잔이 나오던 사례
    ("부드러운 소파가 놓인 실내 전경", "", "L"),
    ("마음을 돌보는 시간", "S", "L"),
    ("저녁 골목길의 가로등", "", ""),
    ("A person at a quiet bus stop in the evening", "", ""),
    ("A calm season of change", "S", "L"),                              # season은 장소(sea)가 아님
])
def test_random_axes_never_fight_the_scene(scene, setting, light):
    v = image_variety.fit(scene, image_variety.Variation("S", "L", "V"))
    assert (v.setting, v.light, v.view) == (setting, light, "V")


def test_auto_look_alternates_photo_and_illustration():
    rng, recent, families = random.Random(4), [], []
    for _ in range(6):
        style = image_variety.pick_style("auto", recent, rng)
        assert style not in [image_variety.style_in(r) for r in recent[:2]]
        families.append(image_variety.STYLES[style][1])
        recent.insert(0, image_variety.summary("장면", None, image_variety.Look(style, "노을")))
    assert all(a != b for a, b in zip(families, families[1:]))
    assert image_variety.STYLES[image_variety.pick_style("auto", ["예전 그림 | 장소 · 빛"], rng)][1] == "illust"
    assert image_variety.STYLES[image_variety.pick_style("photo", recent, rng)][1] == "photo"
    assert image_variety.pick_style("paper", recent, rng) == "paper"
    assert len(set(image_variety.pick_palettes(4, recent, rng))) == 4
    assert image_variety.valid_choice("없는 값") == "auto"


def test_own_words_beat_the_fixed_style():
    look = image_variety.Look("flat", "노을")
    assert "flat editorial" not in look.prompt("강가를 걷는 두 사람, 수채화로")
    assert "flat editorial" in look.prompt("강가를 걷는 두 사람")
    assert "노을" not in image_variety.custom_summary("강가, 수채화로", look)


def test_blog_uses_planned_scenes_one_style_and_matching_captions():
    cid = _slots_campaign(["머그잔", "노트", "화분"])
    asked, prompts = [], []
    res = blog_images.generate(cid, generate_fn=lambda m, p, a: (prompts.append(p), (_png(), ".png", {}))[1], rng=random.Random(2),
                               scenes={1: "강가를 걷는 두 사람"}, look="watercolor",
                               ask=lambda system, prompt, mt: (asked.append(prompt), _answer(2))[1])
    assert res["made"] == 3 and len(asked) == 1                         # 글자 호출은 한 번
    assert "문단 0" in asked[0] and "머그잔" in asked[0] and "그림 자리 2곳" in asked[0]
    assert "Scene number 1" in prompts[0] and "강가를 걷는" in prompts[1] and "Scene number 2" in prompts[2]
    assert all("watercolor" in p and "NO TEXT" in p for p in prompts)
    assert "Setting:" not in prompts[0]                                 # 기획한 장면에는 무작위 장소를 덧붙이지 않음
    palettes = [p.split("olor palette: ")[1].split(".")[0] for p in prompts]
    assert len(set(palettes)) == 3
    caps = [i["caption"] for i in repo.get_campaign(cid)["content_format"]["items"] if i["type"] == "photo_caption"]
    assert caps[0] == "다리 풍경 1 (AI로 만든 이미지)"                   # 설명은 실제로 그린 장면(대괄호 없음)
    assert all(image_variety.style_in(p) == "watercolor" for p in images.recent_ai_prompts(3))


@pytest.mark.parametrize("answer", ["그림을 못 정하겠어요", '{"scenes": "x"}', '{"scenes": [{"n": 9, "scene": "a", "caption": "b"}]}'])
def test_bad_plan_falls_back_to_the_original_hint(answer):
    cid = _slots_campaign(["엉킨 마음을 푸는 시간"])
    prompts = []
    res = blog_images.generate(cid, generate_fn=lambda m, p, a: (prompts.append(p), (_png(), ".png", {}))[1], ask=lambda *a: answer)
    assert res["made"] == 1 and "엉킨 마음을 푸는 시간" in prompts[0]


def test_plan_gives_each_spot_its_own_kind_and_past_scenes():
    kinds = image_planner.assign_kinds(9, random.Random(1))
    assert len(set(kinds)) == 9 and len(image_planner.assign_kinds(12, random.Random(1))) == 12
    seen = []
    look = image_variety.Look("film", "겨울빛")
    image_planner.plan("글", [image_planner.Spot("내용", cover=True, previous="예전 바다")], [look], ["머그잔이 놓인 탁자"],
                       ask=lambda s, p, m: (seen.append(p), _answer(1))[1])
    assert "머그잔이 놓인 탁자" in seen[0] and "예전 바다" in seen[0] and "제목 자리" in seen[0] and "필름 사진" in seen[0]


def _cards():
    seed_if_empty()
    repo.set_slot("image", repo.upsert_model("google", "img-v", "Img V", ["image"], per_image=0.05))
    sb, _ = plan_cards("마음이 지칠 땐 잠시 쉬어도 됩니다. 산책이 도움이 됩니다. 이야기를 나눠 보세요.", "empathy",
                       use_llm=False, image_mode="ai_first")
    return sb


def test_cards_share_one_look_and_redo_keeps_the_style(tmp_path):
    sb = _cards()
    prompts = []
    gen = lambda m, p, a: (prompts.append(p), (_png(), ".png", {}))[1]  # noqa: E731
    out = images.generate_missing(sb, str(tmp_path), generate=gen, rng=random.Random(1), look="illust", ask=lambda s, p, m: _answer(9))
    assert out["made"] >= 2
    styles = {image_variety.style_in(a.description) for a in sb.assets if a.source == "ai"}
    assert len(styles) == 1 and image_variety.STYLES[next(iter(styles))][1] == "illust"
    i = images.photo_slot_indexes(sb)[0]
    images.generate_missing(sb, str(tmp_path), generate=gen, only=[i], rng=random.Random(8), look="auto", ask=lambda s, p, m: _answer(1))
    assert image_variety.style_in(sb.asset(sb.card_slides[i].asset_id).description) in styles


def test_requested_scene_is_drawn_as_asked(tmp_path):
    sb = _cards()
    i = images.photo_slot_indexes(sb)[0]
    sb.card_slides[i].image_prompt = "A wide calm sea with one small boat"      # '말로 고치기' 결과
    prompts = []
    images.generate_missing(sb, str(tmp_path), generate=lambda m, p, a: (prompts.append(p), (_png(), ".png", {}))[1], only=[i],
                            keep_scenes=True, ask=lambda *a: pytest.fail("장면을 새로 기획하면 안 됩니다"))
    assert "one small boat" in prompts[0] and "Setting:" not in prompts[0]


def test_look_choice_is_saved_and_moves_with_company_settings():
    from core import transfer
    image_variety.save_choice("film")
    assert image_variety.saved_choice() == "film"
    assert transfer.APP_STATE_PARTS[image_variety.CHOICE_KEY] == "company"


def test_photo_styles_stay_korean_and_naturally_colored():
    for key, (_name, family, text) in image_variety.STYLES.items():
        if family == "photo":
            assert "Korea" in text and "believable natural colors" in image_variety.Look(key, "햇살").prompt()
        else:
            assert "believable" not in image_variety.Look(key, "햇살").prompt()
