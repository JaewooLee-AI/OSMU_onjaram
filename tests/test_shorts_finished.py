"""완성 영상과 목소리 없는 미리보기를 헷갈리지 않게: 완성 영상 안내, 바뀜 표시, 목소리 미리 듣기(비용·재사용·실패 안내)."""
import io
import os
import wave

import flet as ft
import pytest

from cards import ffmpeg_tools, shorts_script
from cards.director import plan_cards
from core import repo
from core.brand_seed import seed_if_empty
from flet_app.state import AppState
from flet_app.views import card_studio, shorts_panel, shorts_studio, studio_view
from test_views_build import FakePage, _collect


def _wav(seconds=3):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(b"\x10\0" * 24000 * seconds)
    return buf.getvalue()


@pytest.fixture
def post(tmp_path, monkeypatch):
    seed_if_empty()
    for mod in (shorts_studio, card_studio):
        monkeypatch.setattr(mod, "EXPORTS_DIR", str(tmp_path / "ex"))
    monkeypatch.setattr(shorts_studio.preview, "PREVIEW_DIR", str(tmp_path / "pv"))
    monkeypatch.setattr(shorts_panel.shorts_preview, "layout_stills", lambda *a, **k: (os.makedirs(a[1], exist_ok=True), [])[1])
    cid = repo.insert_campaign("manual", title="쇼츠 시험", memo="시험")["id"]
    sb, _ = plan_cards("마음이 지칠 땐 쉬어가도 괜찮아요.\n1. 눕기\n2. 쉬기\n3. 차 마시기", "howto", use_llm=False)
    sb.design_id = "editorial"
    scenes, _ = shorts_script.convert(sb)
    shorts_script.apply_to_storyboard(sb, scenes)
    card_studio.save_storyboard(cid, sb)
    return cid, sb


def _tts_model():
    repo.set_slot("tts", repo.upsert_model("google", "tts-m", "T", ["tts"], per_second=0.01))


def _studio(cid, monkeypatch):
    opened, dialogs = [], []
    for mod in (studio_view, shorts_panel):
        monkeypatch.setattr(mod, "open_folder", opened.append)
    page, state = FakePage(), AppState()
    page.run_thread = lambda fn: fn()
    page.show_dialog = dialogs.append
    page.pop_dialog = lambda: None
    state.studio_campaign_id = cid
    root = studio_view.build(page, state)
    tab = next(c for c in _collect(root, ft.Container) if c.on_click and isinstance(c.content, ft.Row)
               and any(getattr(x, "value", None) == "③ 쇼츠 제작" for x in c.content.controls))
    tab.on_click(None)

    def button(text):
        return next((b for kind in (ft.FilledButton, ft.OutlinedButton) for b in _collect(root, kind) if b.content == text), None)
    return root, button, opened, dialogs


def test_voice_sample_is_made_once_and_reused_for_the_video(post):
    cid, sb = post
    _tts_model()
    calls = []

    async def fake(model, text, voice):
        calls.append(text)
        return _wav(), {}
    assert shorts_studio.sample_text(sb) == sb.shorts_scenes[0].narration_script.strip()
    assert not shorts_studio.sample_is_free(cid, sb, "auto")
    path = shorts_studio.voice_sample(cid, sb, "auto", tts_call=fake)
    assert os.path.getsize(path) > 1000 and shorts_studio.sample_is_free(cid, sb, "auto")
    assert not shorts_studio.sample_is_free(cid, sb, "Kore")                # 목소리가 다르면 새로 만든다
    shorts_studio.voice_sample(cid, sb, "auto", tts_call=fake)
    assert len(calls) == 1
    if ffmpeg_tools.available():
        shorts_studio.render_video(cid, sb, "auto", "tri", tts_call=fake)
        assert len(calls) == len(sb.shorts_scenes)                          # 첫 장면은 다시 만들지 않는다


def test_voice_sample_tells_why_it_failed(post, monkeypatch):
    cid, sb = post
    monkeypatch.setattr(repo, "resolve_slot_model", lambda slot: None)
    with pytest.raises(Exception, match="모델이 지정되지 않았습니다"):
        shorts_studio.voice_sample(cid, sb, "auto")
    monkeypatch.undo()
    _tts_model()

    async def broken(model, text, voice):
        raise RuntimeError("429 한도 초과")
    monkeypatch.setattr(shorts_studio.tts.asyncio, "sleep", _no_wait)
    with pytest.raises(RuntimeError, match="429 한도 초과"):
        shorts_studio.voice_sample(cid, sb, "auto", tts_call=broken)


async def _no_wait(*_):
    return None


def test_finished_video_says_voice_and_whether_script_changed(post, tmp_path):
    cid, sb = post
    assert shorts_studio.finished_video(repo.get_campaign(cid), sb) is None
    video = tmp_path / "final_shorts.mp4"
    video.write_bytes(b"x")
    repo.update_campaign(cid, shorts_video_path=str(video))
    old = shorts_studio.finished_video(repo.get_campaign(cid), sb)          # 기록이 없는 예전 영상: 모르는 것은 말하지 않는다
    assert old["title"].startswith("완성 영상") and "목소리" not in old["title"] and not old["changed"]
    for voice, engine, word in (("auto", "Gemini TTS", "목소리 포함"), ("auto", "gtts", "무료 음성"), ("silent", "", "목소리 없이")):
        shorts_studio._write_info(str(video), sb, engine, voice)
        done = shorts_studio.finished_video(repo.get_campaign(cid), sb)
        assert word in done["title"] and not done["changed"]
    assert not done["relook"]                                               # 이전 디자인(모양 없음)이면 견주지 않는다
    assert shorts_studio.finished_video(repo.get_campaign(cid), sb, "typo")["relook"] == ("", "카드형")      # 모양 기록이 없는 영상: 다를 수 있다
    shorts_studio._write_info(str(video), sb, "Gemini TTS", "auto", "graphic")
    look = lambda k: shorts_studio.finished_video(repo.get_campaign(cid), sb, k)  # noqa: E731
    assert "타이포그래픽" in look("graphic")["title"] and not look("graphic")["relook"]
    assert look("typo")["relook"] == ("타이포그래픽", "카드형") and not look("typo")["changed"]
    sb.shorts_scenes[0].narration_script = "고친 대본입니다."
    assert shorts_studio.finished_video(repo.get_campaign(cid), sb)["changed"]


def test_studio_opens_the_finished_video_and_asks_before_paid_sample(post, tmp_path, monkeypatch):
    cid, sb = post
    _tts_model()
    root, button, opened, dialogs = _studio(cid, monkeypatch)
    assert button("완성 영상 보기") is None                                  # 아직 만든 영상이 없다
    made = []
    monkeypatch.setattr(studio_view, "voice_sample", lambda *a: made.append(a) or "/x/voice.wav")
    button("목소리 미리 듣기").on_click(None)
    assert not made and "예상 약 $" in dialogs[-1].content.value              # 비용을 먼저 보여 준다
    dialogs[-1].actions[1].on_click(object())
    assert len(made) == 1 and opened == ["/x/voice.wav"]

    video = tmp_path / "final_shorts.mp4"

    def render(campaign_id, *a, **k):
        video.write_bytes(b"x")
        shorts_studio._write_info(str(video), a[0], "Gemini TTS", "auto", k["video_layout"])
        repo.update_campaign(campaign_id, shorts_video_path=str(video))
        return str(video) + "\nℹ️ 안내"
    monkeypatch.setattr(studio_view, "render_video", render)
    monkeypatch.setattr(ffmpeg_tools, "available", lambda: True)
    button("쇼츠 영상 만들기").on_click(None)
    dialogs[-1].actions[1].on_click(object())
    done = dialogs[-1]
    assert done.title.value == "쇼츠 영상을 만들었습니다"
    done.actions[1].on_click(None)
    assert opened[-1] == str(video)
    button("완성 영상 보기").on_click(None)                                  # 왼쪽 맨 위 상자
    assert opened[-1] == str(video) and len(opened) == 3


def test_choosing_a_look_leads_straight_to_making_the_video(post, tmp_path, monkeypatch):
    cid, sb = post
    video = tmp_path / "final_shorts.mp4"
    video.write_bytes(b"x")
    repo.update_campaign(cid, shorts_video_path=str(video))
    shorts_studio._write_info(str(video), sb, "Gemini TTS", "auto", "graphic")
    monkeypatch.setattr(ffmpeg_tools, "available", lambda: True)
    rendered, pick = [], []

    def render(campaign_id, sb_, *a, **k):
        rendered.append(k["video_layout"])
        shorts_studio._write_info(str(video), sb_, "Gemini TTS", "auto", k["video_layout"])
        return str(video)
    monkeypatch.setattr(studio_view, "render_video", render)
    monkeypatch.setattr(studio_view, "open_shorts_preview", lambda *a, **k: pick.append(a[7]))
    root, button, opened, dialogs = _studio(cid, monkeypatch)
    said = lambda word: any(word in str(t.value) for t in _collect(root, ft.Text))  # noqa: E731
    assert button("완성 영상 보기") and not button("예전 영상 보기")

    button("쇼츠 모양 비교하고 고르기 (비용 없음)").on_click(None)
    pick[-1]("typo")                                                          # 창에서 [이 모양 선택]
    ask = dialogs[-1]
    assert ask.title.value == "'카드형' 모양으로 완성 영상을 만들까요?" and "미리보기만 바뀌었습니다" in ask.content.content.value
    ask.actions[0].on_click(None)                                             # 나중에
    assert not rendered and said("완성 영상은 아직 '카드형' 모양이 아닙니다") and button("예전 영상 보기") and not button("완성 영상 보기")
    button("'카드형' 모양으로 영상 만들기").on_click(None)                         # 왼쪽 상자의 버튼
    dialogs[-1].actions[1].on_click(object())
    assert rendered == ["typo"] and button("완성 영상 보기") and not button("예전 영상 보기")
    count = len(dialogs)
    pick[-1]("typo")                                                          # 이미 그 모양의 완성 영상이 있으면 묻지 않는다
    assert len(dialogs) == count and said("다시 만들지 않아도 됩니다")


def test_changing_only_the_look_costs_no_voice(post):
    cid, sb = post
    _tts_model()

    async def fake(model, text, voice):
        return _wav(), {}
    assert not shorts_studio.voice_is_ready(cid, sb, "auto")
    engine = shorts_studio.tts.GeminiTTS("auto", shorts_studio._tts_cache(cid), call=fake)
    for s in sb.shorts_scenes:
        with open(engine._cache_path(s.narration_script.strip()), "wb") as f:
            f.write(_wav())
    assert shorts_studio.voice_is_ready(cid, sb, "auto") and not shorts_studio.voice_is_ready(cid, sb, "Kore")
    sb.shorts_scenes[1].narration_script = "고친 대본입니다."
    assert not shorts_studio.voice_is_ready(cid, sb, "auto")
