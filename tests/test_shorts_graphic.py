"""쇼츠 두 모양(타이포그래픽·카드형)과 함께 쓰는 짧은 대본: 규칙·AI 대본, 문장 전환 시각, 배치 고르기, 글자가 잘리지 않는지, 추천·반복 막기. AI·음성 호출 없음."""
import json

import pytest
from PIL import Image, ImageChops

from cards import ffmpeg_tools, shorts_ed, shorts_graphic, shorts_script, shorts_typo
from cards.design_templates import get
from cards.schema import BrandElements, CardSlide, EditableStoryboard, MediaAsset
from cards.shorts_renderer import ShortsOptions, ShortsRendererService


def _slide(kind, title, body="", **kw):
    return CardSlide(**{"slide_number": 1, "takeaway": "", "slide_type": kind, "lead_headline": title, "body_content": body, "image_prompt": "", **kw})


def _sb(design="editorial", **kw):
    cards = kw.pop("cards", None) or [
        _slide("cover", "주말 내내 자도 *몸이 무겁다면*?", "지친 마음이 보내는\n작은 신호입니다."),
        _slide("body", "쉬어도 지치는 *일상*", "주말 내내 누워 있어도\n피로가 남아 있나요?", takeaway="누구나 겪는 일이에요"),
        _slide("checklist", "요즘 이런 날이 있나요?", "온몸이 무거운 날\n만남이 버거운 날\n집중이 안 되는 날"),
        _slide("body", "나약함이 아닌 *쉼의 알림*", "마음이 보내는 신호예요."),
        _slide("steps", "오늘의 작은 실천", "연락 잠시 내려놓기: 저녁 30분이면 충분해요\n한 가지 일에 집중하기\n마음 표현하기"),
        _slide("call_to_action", "함께해요", "전화 055-000-0000\n이 체크리스트는 진단이 아닙니다."),
    ]
    for i, c in enumerate(cards):
        c.slide_number = i + 1
    return EditableStoryboard(title="t", target_audience="", tone_and_manner="", visual_style="", is_anonymized=False, sns_caption="",
                              card_slides=cards, design_id=design, brand_elements=BrandElements(series_label="온자람 마음노트"), **kw)


def _photo(tmp_path, name="p.jpg", size=(900, 1200)):
    p = tmp_path / name
    Image.effect_noise(size, 60).convert("RGB").save(p)
    return str(p)


def test_rule_script_pairs_one_screen_line_with_one_spoken_line():
    sb = _sb()
    scenes, report = shorts_script.convert_short(sb, seconds=45)
    assert [s.source_cards for s in scenes] == [[1], [2], [3], [4], [5], [6]] and report["engine"] == "rule-based"
    assert scenes[0].screen == ["주말 내내 자도 *몸이 무겁다면*?"]                      # 첫 장면은 한 문장만
    assert scenes[2].screen_note == "요즘 이런 날이 있나요?" and len(scenes[2].screen) == 3
    assert scenes[4].screen[0] == "연락 잠시 내려놓기"                                 # '항목: 설명'은 항목만
    assert "*" not in " ".join(s.narration_script for s in scenes)
    assert "문의" in scenes[-1].narration_script and "주식회사" not in scenes[-1].narration_script
    assert sum(s.duration_seconds for s in scenes) <= 45
    shorts_script.apply_to_storyboard(sb, scenes)
    assert shorts_script.script_kind(sb) == "short" and not shorts_script.is_long_script(sb)
    assert shorts_script.convert_for(True, sb)[0][0].screen and not shorts_script.convert_for(False, sb)[0][0].screen      # 이전 디자인은 예전 대본
    shorts_script.apply_to_storyboard(sb, shorts_script.convert(sb)[0])
    assert shorts_script.is_long_script(sb)


def test_too_many_cards_are_dropped_and_reported():
    body = [_slide("body", f"{k} 번째로 전하는 *마음 이야기*입니다", "천천히 숨을 고르며 하루를 돌아보아도 괜찮습니다.") for k in "가나다라마바사"]
    scenes, report = shorts_script.convert_short(_sb(cards=[_slide("cover", "표지")] + body + [_slide("call_to_action", "문의")]), seconds=20)
    assert len(scenes) < 9 and scenes[0].source_cards == [1] and scenes[-1].source_cards == [9]
    assert any("뺐습니다" in w for w in report["warnings"])
    many = _slide("checklist", "이런 날이 있나요?", "\n".join(f"{k} 항목이에요" for k in "가나다라마바"))
    scenes, report = shorts_script.convert_short(_sb(cards=[many]))
    assert len(scenes[0].screen) == 4 and any("6개 중" in w for w in report["warnings"])
    many.lead_headline = "여섯 가지 신호"
    assert len(shorts_script.convert_short(_sb(cards=[many]))[0][0].screen) == 6          # 개수를 말한 제목이면 빼지 않는다


def _ai(scenes):
    return lambda **kw: json.dumps({"scenes": scenes}, ensure_ascii=False)


def test_ai_script_keeps_facts_from_the_cards(monkeypatch):
    monkeypatch.setattr(shorts_script, "get_configured_vendor", lambda *a, **k: "google")
    info = _slide("event_info", "상담 안내", "시간: 1회 50분\n비용: 1회 80,000원")
    sb = _sb(cards=[_slide("cover", "표지 제목"), _slide("body", "본문"), info, _slide("call_to_action", "문의")])
    ai = _ai([{"card": 2, "lines": [{"say": "열 명 중 97명이 겪어요", "show": "*97명*이 겪어요"}]},
              {"card": 3, "lines": [{"say": "비용은 1만 원", "show": "1만 원"}]}, {"card": 99, "lines": [{"say": "없는 카드", "show": "없는 카드"}]}])
    scenes, report = shorts_script.convert_short(sb, use_llm=True, generate=ai)
    assert report["engine"] == "llm" and [s.source_cards[0] for s in scenes] == [1, 2, 3, 4]     # 표지·상담 안내는 채워 넣는다
    assert scenes[2].screen == ["시간: 1회 50분", "비용: 1회 80,000원"]                     # 가격은 AI가 고치지 못한다
    assert any("97" in w for w in report["warnings"])
    bad, report = shorts_script.convert_short(sb, use_llm=True, generate=lambda **kw: "엉뚱한 답")
    assert report["engine"] == "rule-based" and bad and any("AI 변환" in w for w in report["warnings"])


def test_ai_cannot_drop_list_items_or_leave_loose_commas(monkeypatch):
    monkeypatch.setattr(shorts_script, "get_configured_vendor", lambda *a, **k: "google")
    lists = _slide("steps", "작은 실천 *세 가지*", "숨 고르기\n산책하기\n일찍 눕기")
    sb = _sb(cards=[_slide("cover", "표지"), lists])
    two = [{"card": 2, "head": "실천", "lines": [{"say": "숨을 고르고,", "show": "숨 고르기"}, {"say": "산책해 보세요", "show": "산책"}]}]
    scenes, _ = shorts_script.convert_short(sb, use_llm=True, generate=_ai(two))
    assert scenes[1].screen == ["숨 고르기", "산책하기", "일찍 눕기"]            # '세 가지'인데 둘만 나오지 않게
    two[0]["lines"].append({"say": "일찍 누워요", "show": "일찍 눕기"})
    scenes, _ = shorts_script.convert_short(sb, use_llm=True, generate=_ai(two))
    assert scenes[1].screen_note == "실천" and scenes[1].narration_script == "숨을 고르고. 산책해 보세요. 일찍 누워요."


def test_promise_like_lines_are_flagged_and_hook_is_one_line(monkeypatch):
    monkeypatch.setattr(shorts_script, "get_configured_vendor", lambda *a, **k: "google")
    cards = [_slide("cover", "표지"), _slide("body", "평균 15회기 과정"), _slide("body", "1회 50분"), _slide("call_to_action", "문의")]
    ai = _ai([{"card": 1, "lines": [{"say": "하나", "show": "하나"}, {"say": "둘", "show": "둘"}]},
              {"card": 2, "lines": [{"say": "평균 15회기로 온전한 나를 되찾아갑니다", "show": "나를 되찾기"}]},
              {"card": 3, "lines": [{"say": "상담은 1회 50분이에요", "show": "1회 50분"}]}])
    scenes, report = shorts_script.convert_short(_sb(cards=cards), use_llm=True, generate=ai)
    assert scenes[0].screen == ["하나"]
    assert [w[:2] for w in report["warnings"] if "약속" in w] == ["2번"]


def test_lines_change_at_the_pauses_of_the_voice():
    say = "온몸이 무거운 날. 만남이 버거운 날. 집중이 안 되는 날."
    lines = ["온몸이 *무거운 날*", "만남이 버거운 날", "집중이 안 되는 날"]
    even = shorts_graphic.phrase_times(say, lines, 9.0)
    assert even[0] == 0 and 2.5 < even[1] < 3.5 and 5.5 < even[2] < 6.5
    assert shorts_graphic.phrase_times(say, lines, 9.0, [1.0, 3.4, 5.7]) == [0.0, 3.4, 5.7]
    # 화면에 없는 말이 앞에 더 있어도, 그 문장을 읽는 곳에서 바뀐다
    late = shorts_graphic.phrase_times("이런 날이 있지요. 온몸이 무거운 날. 만남이 버거운 날. 집중이 안 되는 날.", lines, 12.0)
    assert late[1] > 4.5
    assert shorts_graphic.phrase_times("한 문장", ["하나"], 3.0) == [0.0]


def test_recommended_layout_follows_the_post():
    rec = lambda sb, t="": shorts_script.recommend_layout(sb, t)[0]  # noqa: E731
    assert rec(_sb()) == rec(_sb(), "column") == "graphic"
    assert rec(_sb(), "notice") == rec(_sb(), "review") == "typo"
    assert rec(_sb(cards=[_slide("cover", "표지"), _slide("event_info", "안내", "비용: 1만 원")])) == "typo"
    clip = lambda src: [MediaAsset(id="V1", kind="video", path="v.mp4", source=src)]  # noqa: E731
    assert rec(_sb(assets=clip("user"))) == "typo" and rec(_sb(assets=clip("ai"))) == "graphic"      # AI 표지 영상은 상관없다


def test_look_is_the_one_not_used_lately(monkeypatch):
    from flet_app import outputs
    rows = [{"id": str(i), "card_storyboard": {"shorts_look": k}} for i, k in enumerate([2, 0, 1, 4, 5])]
    monkeypatch.setattr(outputs.repo, "list_campaigns", lambda *a, **k: rows)
    assert outputs.shorts_look("새 글") == 3
    rows.insert(0, {"id": "z", "card_storyboard": {"shorts_look": 3}})
    assert outputs.shorts_look("새 글") == 5 and outputs.shorts_look("z") == 3                 # 모두 썼으면 가장 오래된 것, 자기 글은 빼고
    rows[:] = [{"id": "a", "card_storyboard": None}, {"id": "b", "card_storyboard": {}}]
    assert outputs.shorts_look("새 글") == 0


@pytest.mark.parametrize("look", range(shorts_graphic.LOOKS))
def test_neighbouring_screens_never_repeat(look):
    plan, seen = shorts_graphic.Planner(look), []
    for kind, lines in (("body", ["하나를 둘"]), ("checklist", ["온몸이 무거운 날", "몸이 무거운 때", "산책하기", "쉬기", "눕기"]), ("body", ["마지막 말"])):
        seen += plan.next(kind, lines, None, (0, 0))
    assert all(a.kind != b.kind and a.field != b.field for a, b in zip(seen, seen[1:]))
    assert seen[1].kind == "echo" or seen[0].kind == "echo"                                    # '무거운'은 뜻에 맞는 배치


def test_looks_start_differently():
    lines = ["산책하기", "일찍 눕기", "물 마시기", "숨 고르기"]
    got = {tuple((s.kind, s.field) for s in shorts_graphic.Planner(k).next("checklist", lines, None, (0, 0))) for k in range(shorts_graphic.LOOKS)}
    assert len(got) == shorts_graphic.LOOKS


def test_own_photos_are_not_cropped_or_covered():
    m = shorts_ed.SceneMedia("image", ["x"])
    for look in range(shorts_graphic.LOOKS):
        nxt = lambda size, crop=False, kind="body": shorts_graphic.Planner(look).next(kind, ["나를 돌보는 *시간*"], m, size, crop)[0].kind  # noqa: E731
        assert nxt((1600, 900)) == "top" and nxt((900, 1200)) == "full"
        assert nxt((1600, 900), True) in ("full", "tint", "letters") and nxt((900, 1200), True, "steps") == "top"


def test_words_are_only_played_with_when_the_meaning_allows():
    assert shorts_graphic.letters_word("쉬어도 지치는 *일상의 마음*") == "마음"
    assert not shorts_graphic.letters_word("걸음은 사라지지 *않아요*") and not shorts_graphic.letters_word("마음")
    fades = lambda p: any("fade" == shorts_graphic.Planner(k).next("body", [p], None, (0, 0))[0].kind for k in range(shorts_graphic.LOOKS))  # noqa: E731
    assert fades("쉽게 *지치는 날*") and not fades("지친 건 잘못이 *아니에요*")              # 부정하는 말은 되풀이하지 않는다
    assert shorts_graphic._NOT.match("나약함이 아닌 쉼의 알림") and not shorts_graphic._NOT.match("당신의 잘못이 아닙니다")


LONG = ["잠을 푹 자도 아침부터 온몸이 무겁고 아무것도 하기 싫은 날이 이어질 때", "짧은 *문장*", "좋아하던 취미나 만남조차 *버겁게* 느껴지는 날이 이어질 때"]


@pytest.mark.parametrize("design", ["editorial", "editorial-dark", "report", "report-navy"])
@pytest.mark.parametrize("shot,kind", [(k, "body") for k in shorts_graphic.COLOR_SHOTS + ("full", "tint", "top")] + [("top", "steps"), ("letters", "body"),
                                       ("cta", "call_to_action"), ("info", "event_info"), ("stat", "big_number")])
def test_every_word_is_drawn_inside_the_screen(design, shot, kind):
    g = shorts_graphic
    lines = ["혼자 해결하기 *어렵다면*"] if shot in ("cta", "stat") else ([f"항목{i}: {st.replace('*', '')}" for i, st in enumerate(LONG)] if shot == "info" else LONG)
    if shot == "letters":
        lines = ["아무리 바쁜 하루라도 잊지 않고 챙기는 *마음*", "나를 돌보는 *쉼*"]
    spec = g.Spec(kind, lines, [g.Shot(shot, i % 4) for i in range(1 if shot in ("cta", "stat", "info") else len(lines))], note="요즘 이런 날이 잦아졌나요, 나를 돌아보는 시간",
                  starts=[0, 2, 4][:len(lines)] if shot != "info" else [0.0], phone="055-000-0000", caution="이 체크리스트는 진단이 아닙니다.", stat="1,234명", brand="온자람")
    sc = g.GraphicScene(spec, g.palette(get(design)), (900, 1200) if spec.box else (0, 0), 6.0, False)
    photo = Image.new("RGB", (1080, sc.box[3]), "#8899AA") if sc.box else None
    for i, d in enumerate(sc.shots):
        for ln, x, y in d.lines:
            assert x >= 0 and x + ln.w <= g.W - g.P + 24 and y >= 150 and y + ln.h <= g.BAR_Y, (shot, ln.text)
        if shot not in ("info", "stat", "letters", "fade", "split"):
            assert "".join(ln.text for ln, _, _ in d.lines).replace(" ", "") == shorts_typo.clean(lines[i]).replace(" ", "")      # 빠진 말이 없다
        im = sc.frame(spec.starts[i] + 1.9 if len(spec.starts) > i else 5.9, photo)
        assert im.size == (1080, 1920)
    if shot == "cta":
        assert sc.box_y + 290 + 46 + sum(x.height + 26 for x in sc.small) <= g.BAR_Y
    if shot == "info":
        assert sc.rows


def test_screen_rests_while_the_line_is_read_and_has_no_blank_moment():
    g = shorts_graphic
    spec = g.Spec("body", ["첫째 *항목*", "둘째 *항목*"], [g.Shot("block", 0), g.Shot("block", 2)], starts=[0.0, 3.0])
    sc = g.GraphicScene(spec, g.palette(get("editorial")), (0, 0), 6.0)
    top = (0, 0, 1080, g.BAR_Y - 5)
    a, b, c, start = (sc.frame(t, None).crop(top) for t in (2.7, 2.9, 5.9, 0.0))
    assert not ImageChops.difference(a, b).getbbox() and ImageChops.difference(b, c).getbbox()
    assert len(set(start.resize((90, 150)).getdata())) > 3                                     # 첫 순간에도 글자가 보인다


def test_card_look_shows_what_is_said_and_only_readable_extras():
    from cards.schema import ShortsScene
    c = shorts_typo.Content(kind="prose", title="카드 제목", sub="요약 한 줄", lines=["아주 긴 카드 본문 " * 12])
    sc = ShortsScene(scene_number=1, narration_script="쉬어도 지치는 날이 있어요.", screen=["쉬어도 *지치는 날*"], display_caption="", duration_seconds=3)
    out = shorts_typo.short_content(c, sc)
    assert out.title == "쉬어도 *지치는 날*" and not out.lines                                 # 읽을 수 없는 긴 본문은 덜어 낸다
    sc.screen = []
    assert shorts_typo.short_content(c, sc) is c                                               # 예전 대본은 카드 그대로


@pytest.mark.skipif(not ffmpeg_tools.available(), reason="FFmpeg 필요")
@pytest.mark.parametrize("design,layout", [("editorial", "graphic"), ("report", "graphic"), ("editorial", "typo")])
def test_both_looks_make_a_video_from_the_same_script(tmp_path, design, layout):
    import asyncio
    sb = _sb(design)
    sb.assets = [MediaAsset(id="A1", kind="image", path=_photo(tmp_path)), MediaAsset(id="A2", kind="image", path=_photo(tmp_path, "b.jpg"), source="ai")]
    for i, a in ((0, "A1"), (1, "A2"), (3, "A1"), (4, "A2")):
        sb.card_slides[i].asset_id = a
    shorts_script.apply_to_storyboard(sb, shorts_script.convert_short(sb, seconds=30)[0])
    for s in sb.shorts_scenes:
        s.duration_seconds = 1.0
    r = ShortsRendererService(export_dir=str(tmp_path / "out"))
    r.FPS = 6
    mp4 = asyncio.run(r.render_shorts_video(sb, options=ShortsOptions(voice="silent", video_layout=layout, photo_motion="dynamic", text_motion="slide")))
    assert ffmpeg_tools.probe_size(mp4) == (1080, 1920)
    assert abs(ffmpeg_tools.probe_duration(mp4) - r.last_timeline[-1][1]) < 0.5
    assert not [w for w in r.last_warnings if "테스트 전용" not in w]


@pytest.mark.skipif(not ffmpeg_tools.available(), reason="FFmpeg 필요")
def test_broken_photo_falls_back_to_text_only(tmp_path):
    import asyncio
    sb = _sb(cards=[_slide("cover", "제목 *한 줄*")])
    bad = tmp_path / "bad.jpg"
    bad.write_bytes(b"not an image")
    sb.assets = [MediaAsset(id="A1", kind="image", path=str(bad))]
    sb.card_slides[0].asset_id = "A1"
    shorts_script.apply_to_storyboard(sb, shorts_script.convert_short(sb)[0])
    r = ShortsRendererService(export_dir=str(tmp_path / "out"))
    r.FPS = 6
    assert ffmpeg_tools.probe_duration(asyncio.run(r.render_shorts_video(sb, options=ShortsOptions(voice="silent", video_layout="graphic")))) > 2


def test_old_long_script_still_draws(tmp_path):
    """예전의 긴 대본도 내레이션 문장을 하나씩 보여 준다."""
    sb = _sb()
    shorts_script.apply_to_storyboard(sb, shorts_script.convert(sb)[0])
    out = ShortsRendererService(export_dir=str(tmp_path)).preview_stills(sb, str(tmp_path / "s"), ShortsOptions(video_layout="graphic"))
    assert len(out) == len(sb.shorts_scenes)
