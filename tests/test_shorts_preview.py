"""쇼츠 미리보기: 모양 비교·움직이는 미리보기 — AI·음성 없이, 글과 완성본을 건드리지 않고."""

import pytest
from PIL import Image, ImageChops

from cards import ffmpeg_tools, shorts_preview
from cards.shorts_renderer import ShortsOptions, ShortsRendererService
from test_shorts_ed import _sb

pytestmark = pytest.mark.skipif(not ffmpeg_tools.available(), reason="FFmpeg 없음")


@pytest.fixture
def no_paid_calls(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("미리보기가 음성·AI를 불렀습니다")
    monkeypatch.setattr(ShortsRendererService, "_gemini_tts", boom)
    monkeypatch.setattr(ShortsRendererService, "_free_tts_scene", boom)
    monkeypatch.setattr("cards.shorts_script.generate_text", boom)


def test_working_copy_makes_a_temporary_script_only_when_missing(tmp_path, no_paid_calls):
    sb = _sb(tmp_path)
    kept, temp = shorts_preview.working_copy(sb)
    assert not temp and [s.narration_script for s in kept.shorts_scenes] == [s.narration_script for s in sb.shorts_scenes]
    sb.shorts_scenes = []
    made, temp = shorts_preview.working_copy(sb)
    assert temp and made.shorts_scenes and sb.shorts_scenes == []          # 원본에는 저장하지 않는다


@pytest.mark.parametrize("layout", shorts_preview.LAYOUTS)
def test_every_layout_gives_one_still_per_scene(tmp_path, no_paid_calls, layout):
    sb = _sb(tmp_path)
    sb.design_id = "editorial"
    before = sb.model_dump()
    stills = shorts_preview.layout_stills(sb, str(tmp_path / layout), layout)
    assert len(stills) == len(sb.shorts_scenes)
    assert all(Image.open(p).size == (1080, 1920) for p in stills)
    shots = [Image.open(p).convert("RGB").resize((108, 192)) for p in stills]
    assert all(ImageChops.difference(a, b).getbbox() for a, b in zip(shots, shots[1:]))     # 장면마다 다른 화면
    assert sb.model_dump() == before


def test_moving_preview_plays_and_estimates_length(tmp_path, no_paid_calls):
    sb, _ = shorts_preview.working_copy(_sb(tmp_path))
    sb.design_id = "editorial"
    sb.shorts_scenes = sb.shorts_scenes[:2]
    said = []
    res = shorts_preview.moving(sb, str(tmp_path / "mv"), ShortsOptions(photo_motion="dynamic", text_motion="slide"), said.append)
    assert res["seconds"] >= sum(s.duration_seconds for s in sb.shorts_scenes)
    assert said and res["warnings"] == []                                 # 무음 안내는 경고로 보이지 않는다
    im = Image.open(res["webp"])
    assert im.size == shorts_preview.WEBP_SIZE and abs(im.n_frames / shorts_preview.MOVE_FPS - res["seconds"]) < 0.3
    im.seek(0)
    first = im.convert("RGB")
    im.seek(int(shorts_preview.MOVE_FPS * 2))
    assert ImageChops.difference(first, im.convert("RGB")).getbbox()


def test_dialog_compares_chooses_and_plays(tmp_path, monkeypatch):
    """창: 고를 수 있는 모양만 그리고, 한 모양이 실패해도 나머지는 보이고, 고르면 알려 준다."""
    from flet_app.views import shorts_preview_dialog as d
    from test_views_build import FakePage

    pic = str(tmp_path / "x.png")
    Image.new("RGB", (108, 192), "#446655").save(pic)
    sb = _sb(tmp_path)

    def stills(_sb_, out, layout, stop=None):
        if layout == "full":
            raise RuntimeError("시험 오류")
        return [pic] * len(sb.shorts_scenes)

    def moving(_sb_, out, options, progress, stop=None):
        assert options.video_layout == "band"
        return {"mp4": pic, "webp": pic, "seconds": 9.0, "notes": [], "warnings": ["사진을 못 읽음"]}

    monkeypatch.setattr(d.shorts_preview, "layout_stills", stills)
    monkeypatch.setattr(d.shorts_preview, "moving", moving)
    monkeypatch.setattr(d.preview, "PREVIEW_DIR", str(tmp_path / "pv"))

    class Page(FakePage):
        def show_dialog(self, dlg):
            self.dlg = dlg

        def pop_dialog(self):
            self.dlg = None

        def run_thread(self, fn, *a):
            fn(*a)

    page, chosen = Page(), []
    d.open_shorts_preview(page, 1.0, sb, {"id": "c1", "brand_kit_id": None}, 45, lambda k: ShortsOptions(video_layout=k), "band", chosen.append,
                          layouts=["graphic", "typo", "band", "full"], recommended="typo")

    def walk(c):
        if c is None or isinstance(c, (str, int, float)):
            return
        yield c
        for x in list(getattr(c, "controls", None) or []) + [getattr(c, "content", None)]:
            yield from walk(x)

    def buttons(text):
        return [c for c in walk(page.dlg.content) if getattr(c, "content", None) == text and c.visible is not False]

    texts = [getattr(c, "value", "") or "" for c in walk(page.dlg.content)]
    assert any("시험 오류" in str(t) for t in texts) and any(str(t).startswith("영상 띠 · 1 /") for t in texts)
    assert len(buttons("이 모양 선택")) == 4                                 # 모양마다 하나씩
    buttons("움직이는 미리보기")[0].on_click(None)
    assert buttons("장면별로 보기") and buttons("크게 보기 (목소리 없음)")
    assert any("사진을 못 읽음" in str(getattr(c, "value", "")) for c in walk(page.dlg.content))
    buttons("이 모양 선택")[0].on_click(None)
    assert chosen == ["graphic"] and page.dlg is None


def test_only_the_two_looks_are_offered_unless_needed(tmp_path):
    from cards.schema import MediaAsset
    sb = _sb(tmp_path)
    sb.assets = [a for a in sb.assets if a.kind == "image"]
    assert shorts_preview.choices(sb) == ["graphic", "typo"] and shorts_preview.choices(sb, "card") == ["graphic", "typo", "card"]
    sb.assets.append(MediaAsset(id="V9", kind="video", path="v.mp4", source="user"))
    assert shorts_preview.choices(sb) == ["graphic", "typo", "band"]
    assert shorts_preview.choices(sb, every=True) == list(shorts_preview.LAYOUTS)


@pytest.fixture
def panel(tmp_path, monkeypatch):
    """왼쪽 쇼츠 화면: 그리기를 가짜로 바꾸고 기다림 없이 돌린다."""
    from flet_app.views import shorts_panel as sp
    from test_views_build import FakePage

    pic = str(tmp_path / "x.png")
    Image.new("RGB", (108, 192), "#446655").save(pic)
    calls = {"stills": 0, "moving": 0, "during": None, "fail": False}

    def stills(_sb_, out, layout, stop=None):
        import os
        os.makedirs(out)
        calls["stills"] += 1
        return [pic] * 5

    def moving(_sb_, out, options, progress, stop=None):
        calls["moving"] += 1
        if calls["during"]:
            calls["during"]()
        if stop():
            raise ffmpeg_tools.Cancelled
        progress("만드는 중")
        if calls["fail"]:
            raise RuntimeError("시험 오류")
        return {"mp4": pic, "webp": pic, "seconds": 9.0, "notes": [], "warnings": []}

    monkeypatch.setattr(sp, "STILL_WAIT", 0)
    monkeypatch.setattr(sp.shorts_preview, "layout_stills", stills)
    monkeypatch.setattr(sp.shorts_preview, "moving", moving)
    monkeypatch.setattr(sp.preview, "PREVIEW_DIR", str(tmp_path / "pv"))
    job = {"sb": _sb(tmp_path), "campaign": {"id": "c", "brand_kit_id": None}, "seconds": 45, "options": ShortsOptions(), "key": "k1"}
    page = FakePage()
    page.run_thread = lambda fn: fn()
    return sp.ShortsPanel(page, 1.0, lambda: job), job, calls


def test_panel_makes_the_movie_only_when_asked_and_redraws_only_on_change(panel):
    p, job, calls = panel
    p.refresh()
    assert calls["stills"] == 1 and calls["moving"] == 0 and p.movie is None          # 누르기 전에는 만들지 않는다
    p.toggle()
    assert calls["moving"] == 1 and p.playing and p.play_btn.content == "장면별로 보기"
    p.refresh()
    assert calls["stills"] == calls["moving"] == 1 and p.playing                      # 바뀐 것이 없으면 그대로
    p.show(3)
    job["key"] = "k2"
    p.refresh()
    assert calls["stills"] == 2 and calls["moving"] == 1 and p.n == 3 and p.movie is None     # 보던 장면은 유지


def test_panel_shows_cards_at_once_until_the_shorts_screen_is_ready(panel, tmp_path):
    p, job, calls = panel
    cards = []
    for i in range(len(job["sb"].card_slides)):
        cards.append(str(tmp_path / f"slide_{i + 1:02d}.png"))
        Image.new("RGB", (108, 135), "#886644").save(cards[-1])
    waiting = []
    p.page.run_thread = waiting.append                  # 뒤의 일이 아직 시작하지 않은 순간
    p.open(job["sb"], cards)
    assert calls["stills"] == 0 and p.pictures() and set(p.pictures()) <= set(cards)
    assert p.where.value.endswith("카드") and "카드 그림을 먼저" in p.note.value and not p.play_btn.disabled
    waiting.pop()()
    assert p.pictures() == p.stills and p.where.value.endswith("장면")
    p.open(job["sb"], cards)                            # 다시 열면 그려 둔 쇼츠 화면이 바로 나온다
    assert p.pictures() == p.stills
    p.reset()
    p.open(job["sb"], cards[:1] + ["없는 파일.png"])      # 아직 안 그린 카드가 있으면 기다리는 표시
    assert not p.pictures()


def test_panel_loading_can_be_cancelled_and_started_again(panel):
    p, job, calls = panel
    p.refresh()
    seen = []

    def press_cancel():
        import flet as ft
        from test_views_build import _collect
        button = next(b for b in _collect(p.screen.content.controls[1], ft.FilledButton) if b.content == "취소")
        seen.append(p.play_btn.content)
        button.on_click(None)

    calls["during"] = press_cancel
    p.toggle()
    assert seen == ["만드는 중…"] and p.movie is None and not p.playing and not p.want and not p.error
    assert "취소했습니다" in p.note.value and p.play_btn.content == "움직이는 미리보기" and not p.play_btn.disabled
    calls["during"] = None
    p.toggle()
    assert p.playing and calls["stills"] == 1


def test_panel_drops_outdated_work_and_recovers_from_errors(panel):
    p, job, calls = panel
    p.refresh()
    calls["during"] = p.stop                    # 만드는 도중 탭을 떠남
    p.toggle()
    assert p.movie is None and not p.error and p.stills and not p.want
    calls["during"] = None
    p.refresh()
    assert calls["moving"] == 1                 # 돌아와도 멋대로 다시 만들지 않는다
    calls["fail"] = True
    p.toggle()
    assert "시험 오류" in p.note.value and p.stills
    calls["fail"] = False
    p.toggle()                                  # 다시 누르면 다시 만들어 바로 재생
    assert p.playing and calls["stills"] == 1
    p.reset()
    assert not p.stills and p.movie is None


@pytest.mark.parametrize("layout", ["typo", "band"])
def test_cancel_really_stops_the_renderer(tmp_path, no_paid_calls, layout):
    """취소하면 장면을 대신 만들거나 끝까지 만들지 않고 바로 멈춘다."""
    import time
    sb, _ = shorts_preview.working_copy(_sb(tmp_path))
    sb.design_id = "editorial"
    for s in sb.shorts_scenes:
        s.duration_seconds = 60.0                # 끝까지 만들면 오래 걸리는 길이
    began = time.monotonic()
    with pytest.raises(ffmpeg_tools.Cancelled):
        shorts_preview.moving(sb, str(tmp_path / "mv"), ShortsOptions(video_layout=layout, photo_motion="dynamic", text_motion="slide"),
                              stop=lambda: time.monotonic() - began > 1.0)
    assert time.monotonic() - began < 8
    assert not list((tmp_path / "mv").glob("*.mp4"))


def test_studio_shows_shorts_on_the_left_only_in_shorts_tab(panel, tmp_path, monkeypatch):
    import flet as ft
    from core import repo
    from flet_app.state import AppState
    from flet_app.views import card_studio, studio_view
    from test_views_build import FakePage, _collect

    _, _, calls = panel
    monkeypatch.setattr(card_studio, "EXPORTS_DIR", str(tmp_path / "ex"))
    from core.brand_seed import seed_if_empty
    seed_if_empty()
    cid = repo.insert_campaign(source_type="manual", status="draft", title="쇼츠 화면 시험", memo="시험")["id"]
    sb = _sb(tmp_path)
    sb.design_id = "editorial"
    card_studio.save_storyboard(cid, sb)
    state, page = AppState(), FakePage()
    state.studio_campaign_id = cid
    page.run_thread = lambda fn: fn()
    root = studio_view.build(page, state)

    def tab(text):
        return next(c for c in _collect(root, ft.Container) if c.on_click and isinstance(c.content, ft.Row)
                    and any(getattr(x, "value", None) == text for x in c.content.controls))

    def shown():
        return any(getattr(b, "content", None) == "움직이는 미리보기" for b in _collect(root, ft.FilledButton))

    assert not shown() and calls["stills"] == 0
    tab("③ 쇼츠 제작").on_click(None)
    assert shown() and calls["stills"] == 1
    layout = next(d for d in _collect(root, ft.Dropdown) if d.label == "쇼츠 모양")
    layout.value = "band"
    layout.on_select(None)
    assert calls["stills"] == 2                                             # 모양을 바꾸면 왼쪽도 바뀐다
    nar = next(f for f in _collect(root, ft.TextField) if (f.label or "").startswith("내레이션"))
    nar.value = "고친 대본입니다."
    nar.on_change(None)
    assert calls["stills"] == 3 and repo.get_campaign(cid)["card_storyboard"]["shorts_scenes"][0]["narration_script"] == "고친 대본입니다."
    tab("① 카드 기획").on_click(None)
    assert not shown()
