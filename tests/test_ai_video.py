"""쇼츠 표지 장면 AI 영상(cards/ai_video.py): 가격표 읽기·예상 비용·만들기(가짜 호출)·장면 지정·자동 이어 재생 제외·대본 재생성 후 다시 붙이기.
실제 Gemini Omni 호출은 하지 않는다(로컬 검증 필요)."""
import datetime as dt

import pytest

from cards import ai_video, ffmpeg_tools, image_variety, shorts_ed, shorts_script
from core import google_catalog as g, repo, storage
from test_shorts_ed import _sb, seeded  # noqa: F401 — seeded는 자동 적용 픽스처
from test_video_upload import _clip

needs_ffmpeg = pytest.mark.skipif(not ffmpeg_tools.available(), reason="FFmpeg 없음")

OMNI_SECTION = """
## Gemini Omni 9.2 Flash {#gemini-omni-9.2-flash}

*[`gemini-omni-9.2-flash`](/docs/models/gemini-omni-flash)*

Our video model.

Standard

<table>
<thead><tr><th>Feature</th><th>Free Tier</th><th>Paid Tier, per 1M tokens in USD</th></tr></thead>
<tbody>
<tr><th>Input price</th><th>Not available</th><th>$1.50 (text / image / video)</th></tr>
<tr><td>Output price (including thinking tokens)</td><td>Not available</td><td>$9.00 (text)
$12.00 (video)*</td></tr>
</tbody>
</table>

* Billing is based on total output token consumption,
calculated at a rate of 5,792 tokens per second of 720p video. Under Standard
pricing ($12.00 per 1M tokens), this equates to an effective price of
approximately $0.07 per second ($0.023/s for 360p at 1,931 tokens/s; $0.104/s for 1080p with upsampling at 8,688
tokens/s; and $0.209/s for 4K with upsampling at 17,376 tokens/s).
"""


def test_pricing_reads_video_price_per_second_by_resolution():
    p = g.parse_pricing(OMNI_SECTION, dt.date(2026, 12, 21))["gemini-omni-9.2-flash"]
    assert p["per_second"] == pytest.approx(0.0695, abs=1e-4)
    assert p["per_second_res"] == {"360p": pytest.approx(0.0232, abs=1e-4), "720p": pytest.approx(0.0695, abs=1e-4),
                                   "1080p": pytest.approx(0.1043, abs=1e-4)}
    assert g.recommend({"gemini-omni-9.2-flash": p}, None)["video"] == "gemini-omni-9.2-flash"
    assert "720p $0.0695" in g.price_line(p) and "100만 토큰" not in g.price_line(p)


def test_pricing_without_token_footnote_leaves_video_unpriced():
    text = OMNI_SECTION.split("* Billing")[0]          # 각주가 없으면 초당 단가를 지어내지 않는다
    p = g.parse_pricing(text, dt.date(2026, 12, 21))["gemini-omni-9.2-flash"]
    assert p.get("per_second") is None and g.format_problems({"gemini-omni-9.2-flash": p}, previous=None)


def test_apply_registers_video_model_with_resolution_prices():
    priced = g.parse_pricing(OMNI_SECTION, dt.date(2026, 12, 21))
    g.apply({"video": "gemini-omni-9.2-flash"}, priced, dt.date(2026, 12, 21))
    m = repo.resolve_slot_model("video")
    assert m["model_id"] == "gemini-omni-9.2-flash" and m["per_second"] == pytest.approx(0.0695, abs=1e-4)
    est = ai_video.estimate(6, "1080p")
    assert est["total_usd"] == pytest.approx(6 * 0.1043, abs=1e-3)
    assert "예상 $" in ai_video.describe_estimate(est) and "원" in ai_video.describe_estimate(est)


def test_estimate_without_model_or_price_says_so():
    assert ai_video.estimate()["model"] is None
    assert "AI 영상' 모델이 없" in ai_video.describe_estimate(ai_video.estimate())
    repo.set_slot("video", repo.upsert_model("google", "omni-x", "O", ["video"]))
    est = ai_video.estimate(4, "360p")
    assert est["total_usd"] is None and "단가 미등록" in ai_video.describe_estimate(est)


def _video_model():
    repo.set_slot("video", repo.upsert_model("google", "omni-test", "Omni 시험", ["video"], per_second=0.07,
                                             options={"per_second_res": {"360p": 0.023, "720p": 0.07, "1080p": 0.104}}))


@needs_ffmpeg
def test_make_cover_video_puts_clip_on_first_scene_and_logs_cost(tmp_path):
    _video_model()
    sb = _sb(tmp_path)
    clip = open(_clip(tmp_path / "omni.mp4", 4), "rb").read()
    seen = {}

    def fake(model_id, prompt, seconds, resolution):
        seen.update(model=model_id, prompt=prompt, seconds=seconds, res=resolution)
        return clip

    res = ai_video.make_cover_video(sb, 4, "720p", generate=fake)
    asset = sb.asset(res["asset_id"])
    assert asset.kind == "video" and asset.source == "ai" and 3.5 < asset.duration < 4.5
    assert sb.shorts_scenes[0].asset_id == asset.id and ai_video.current_cover_video(sb) is asset
    assert seen["seconds"] == 4 and seen["res"] == "720p" and "NO TEXT" in seen["prompt"] and "face" in seen["prompt"]
    row = repo.find_asset_by_rel_path(storage.rel_of(asset.path)) if hasattr(storage, "rel_of") else None
    if row:
        assert row["source"] == "ai"
    log = [u for u in repo.recent_usage(5) if u["kind"] == "video"][0]
    assert log["cost_usd"] == pytest.approx(0.28) and log["media_seconds"] == 4


@needs_ffmpeg
def test_ai_clip_is_not_relayed_to_other_scenes_and_survives_new_script(tmp_path):
    _video_model()
    sb = _sb(tmp_path)
    ai_video.make_cover_video(sb, 4, "360p", generate=lambda *a: open(_clip(tmp_path / "o.mp4", 4), "rb").read())
    ai_id = sb.shorts_scenes[0].asset_id
    # 자동 이어 재생·속도 계산은 올린 영상만 본다
    assert shorts_ed.relay_videos(sb) == []
    assert shorts_ed.auto_video_media(sb, [4.0] * len(sb.shorts_scenes), {}) == {}
    assert shorts_ed.assign_video_relay(sb, overwrite=True) == 0
    # 대본을 다시 만들면 첫 장면에 다시 붙는다
    scenes, _ = shorts_script.convert(sb, seconds=20)
    shorts_script.apply_to_storyboard(sb, scenes)
    assert sb.shorts_scenes[0].asset_id != ai_id
    assert ai_video.reattach(sb) and sb.shorts_scenes[0].asset_id == ai_id


def test_make_cover_video_needs_script_and_model(tmp_path):
    sb = _sb(tmp_path)
    with pytest.raises(RuntimeError, match="AI 영상"):
        ai_video.make_cover_video(sb, generate=lambda *a: b"x" * 5000)
    sb.shorts_scenes = []
    with pytest.raises(RuntimeError, match="대본"):
        ai_video.make_cover_video(sb, generate=lambda *a: b"x" * 5000)


@needs_ffmpeg
def test_ai_video_lands_in_vault_and_can_be_reused_in_another_post(tmp_path):
    _video_model()
    first = _sb(tmp_path)
    ai_video.make_cover_video(first, 4, "720p", generate=lambda *a: open(_clip(tmp_path / "o.mp4", 4), "rb").read())
    vids = ai_video.vault_videos()
    assert len(vids) == 1 and vids[0]["source"] == "ai" and vids[0]["category"] == "쇼츠" and vids[0]["cost_usd"] == pytest.approx(0.28)
    assert repo.vault_stats()["ai_video_count"] == 1 and repo.vault_stats()["total"] == 0     # 이미지 수에는 섞이지 않음
    assert repo.search_assets(kind="image")[1] == 0
    thumb = ai_video.thumbnail(str(storage.abs_path(vids[0]["rel_path"])))
    assert thumb and thumb.endswith(".png") and ai_video.thumbnail(str(storage.abs_path(vids[0]["rel_path"]))) == thumb

    other = _sb(tmp_path)                       # 다른 글의 쇼츠
    asset = ai_video.use_vault_video(other, vids[0], scene_index=2)
    assert other.shorts_scenes[2].asset_id == asset.id and asset.kind == "video" and asset.source == "ai"
    assert ai_video.use_vault_video(other, vids[0], scene_index=0).id == asset.id           # 같은 영상은 한 번만 더함
    assert sum(1 for a in other.assets if a.kind == "video") == 1
    assert repo.find_asset_by_rel_path(vids[0]["rel_path"])["used_count"] == 2
    assert shorts_ed.relay_videos(other) == []                                              # 다른 장면에 자동으로 돌려 쓰지 않음

    # 숨기면 고르기 목록에서 빠지고, '숨긴 항목'(kind any)에서 다시 보인다
    repo.hide_asset(vids[0]["id"], True)
    assert ai_video.vault_videos() == [] and repo.search_assets(kind="any", hidden=True)[1] == 1


def test_vault_video_missing_file_is_refused(tmp_path):
    sb = _sb(tmp_path)
    with pytest.raises(RuntimeError, match="파일이 없"):
        ai_video.use_vault_video(sb, {"rel_path": "202612/없는영상.mp4"})


def test_user_written_video_scene_is_used_as_is(tmp_path):
    sb = _sb(tmp_path)
    auto = ai_video.build_prompt(sb)
    own = ai_video.build_prompt(sb, user_prompt="이른 아침 강가 산책로의 물안개")
    assert "Setting:" in auto and "Setting:" not in own
    assert "이른 아침 강가 산책로의 물안개" in own and "NO TEXT" in own and "9:16" in own


def test_user_written_card_scene_skips_variation_and_marks_vault(tmp_path):
    from cards import images
    sb = _sb(tmp_path)
    i = next(k for k, s in enumerate(sb.card_slides) if s.slide_type == "cover")
    assert "Setting:" in images.build_prompt(sb, i)
    sb.card_slides[i].image_prompt, sb.card_slides[i].image_prompt_user = "눈 덮인 숲길의 작은 오두막", True
    p = images.build_prompt(sb, i)
    assert "Setting:" not in p and "눈 덮인 숲길의 작은 오두막" in p and "face" in p
    repo.set_slot("image", repo.upsert_model("google", "img-x", "이미지", ["image"], per_image=0.04))
    res = images.generate_missing(sb, str(tmp_path), generate=lambda m, pr, a: (b"\x89PNG" + b"0" * 2000, ".png", {}), only=[i])
    assert res["made"] == 1
    asset = sb.asset(sb.card_slides[i].asset_id)
    assert "직접 쓴 설명" in asset.description


# --- 그림 느낌: 카드 그림을 따르기 ---

def _card_image(sb, tmp_path, description, path=None):
    from cards.schema import MediaAsset
    sb.assets.append(MediaAsset(id="G90", kind="image", source="ai", path=path or str(tmp_path / "x.png"), description=description))
    sb.card_slides[0].asset_id = "G90"


def test_auto_look_follows_card_illustration(tmp_path):
    sb = _sb(tmp_path)
    for s in sb.card_slides:
        s.asset_id = None
    assert ai_video.resolve_look(sb) is None                      # 따를 그림이 없으면 예전 실사 느낌
    assert ai_video.VIDEO_STYLE in ai_video.build_prompt(sb) and "실사" in ai_video.describe_look(sb)
    _card_image(sb, tmp_path, "겨울 숲길 | 수채화 · 겨울빛")
    look = ai_video.resolve_look(sb)
    p = ai_video.build_prompt(sb, look=look)
    assert look.label == "수채화 · 겨울빛" and look.label in ai_video.describe_look(sb)
    assert "watercolor" in p and "do not turn photorealistic" in p and "documentary footage" not in p and "NO TEXT" in p


def test_auto_look_reads_vault_record_of_blog_image(tmp_path):
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), "white").save(buf, "PNG")
    rel = storage.save_upload(buf.getvalue(), "그림.png", source="ai", prompt="바닷가 | 판화 느낌 · 노을")
    rel = rel if isinstance(rel, str) else rel["rel_path"]
    sb = _sb(tmp_path)
    for s in sb.card_slides:
        s.asset_id = None
    _card_image(sb, tmp_path, "", path=str(storage.abs_path(rel)))
    assert ai_video.card_look(sb).label == "판화 느낌 · 노을"


def test_chosen_look_wins_but_keeps_card_palette(tmp_path):
    sb = _sb(tmp_path)
    _card_image(sb, tmp_path, "숲 | 수채화 · 겨울빛")
    look = ai_video.resolve_look(sb, "film")
    assert look.label == "필름 사진 · 겨울빛"
    p = ai_video.build_prompt(sb, look=look)
    assert "Live-action footage" in p and "photorealistic" not in p
    own = ai_video.build_prompt(sb, user_prompt="종이 공예 느낌의 작은 마을", look=look)
    assert "35mm" not in own and "Follow the medium" in own       # 직접 쓴 그림 방식이 우선


@needs_ffmpeg
def test_video_records_its_look(tmp_path):
    _video_model()
    sb = _sb(tmp_path)
    seen = []
    clip = open(_clip(tmp_path / "o.mp4", 4), "rb").read()
    res = ai_video.make_cover_video(sb, 4, "360p", generate=lambda m, p, *a: seen.append(p) or clip, look="paper")
    assert "cut-paper" in seen[0] and image_variety.style_in(sb.asset(res["asset_id"]).description) == "paper"


def test_subject_is_kept_clear_of_text_for_each_shorts_layout(tmp_path):
    sb = _sb(tmp_path)
    assert "upper half" in ai_video.build_prompt(sb) and "upper half" in ai_video.build_prompt(sb, user_prompt="강가의 두 사람")
    assert "upper third calm" in ai_video.build_prompt(sb, layout="full")
    assert "center of the frame" in ai_video.build_prompt(sb, layout="band")
