"""표지 모양 돌려 쓰기와 사진 크게 쓰기: 어느 카드가 어떤 배치를 쓰는지, 자리가 모자라면 예전 모양, 지문·쇼츠·AI 이미지 칸과 맞물림."""
import asyncio

import pytest
from PIL import Image, ImageChops

from cards import images, photo_layout, shorts_script
from cards.card_renderer import CardNewsRendererService
from cards.schema import BrandElements, CardSlide, EditableStoryboard, MediaAsset
from core import repo
from core.brand_seed import SLOGAN_SUB, seed_if_empty

COLORS = {"G1": "#C03030", "G2": "#3030C0", "G3": "#30A0A0"}
SEQ = ["cover", "body", "checklist", "body", "steps", "call_to_action"]


@pytest.fixture(autouse=True)
def seeded():
    seed_if_empty()


def _sb(tmp_path, design="editorial", source="ai", seq=SEQ, aspect="4:5", **el):
    assets = []
    for n, (aid, color) in enumerate(COLORS.items()):
        p = tmp_path / f"{aid}.png"
        Image.new("RGB", (1152, 864), color).save(p)
        assets.append(MediaAsset(id=aid, kind="image", source=source, path=str(p)))
    ids = iter(COLORS)
    text = {"cover": "푹 쉬어도 피로가 풀리지 않는 이유", "body": "주말 내내 누워 있어도 피로가 남아 있나요?\n비어 있을 때 찾아오는 모습입니다.",
            "checklist": "잠을 자도 무거운 날\n집중이 안 되는 날", "steps": "연락 내려놓기\n할 수 있는 일에 집중하기\n마음 표현하기",
            "call_to_action": "네이버 예약 또는 전화로 편하게 문의하세요"}
    slides = [CardSlide(slide_number=i + 1, slide_type=t, lead_headline="쉬어도 지치는 *일상의 마음*", body_content=text.get(t, "본문"),
                        takeaway=SLOGAN_SUB if t == "call_to_action" else "잠시 쉬어요",
                        asset_id=next(ids, None) if t in ("cover", "body", "single") else None) for i, t in enumerate(seq)]
    kit = repo.get_brand_kit(None)
    return EditableStoryboard(title="t", target_audience="", tone_and_manner="", visual_style="", is_anonymized=False, card_slides=slides,
                              sns_caption="", design_id=design, aspect=aspect, brand_id=str(kit["id"]), assets=assets,
                              brand_elements=BrandElements(**el))


def _render(sb, out):
    r = CardNewsRendererService(export_dir=str(out))
    paths = asyncio.run(r.render_all_slides(sb))
    assert not any(r.clips.values()), r.clips
    return [Image.open(p).convert("RGB") for p in paths]


def _share(img, color):
    """그 색(사진)이 카드에서 차지하는 비율."""
    diff = ImageChops.difference(img, Image.new("RGB", img.size, color)).convert("L")
    return sum(diff.histogram()[:12]) / (img.width * img.height)


# --- 배치 고르기 -----------------------------------------------------------------------------------
def test_cover_rotates_away_from_recent_posts():
    assert photo_layout.pick_cover([]) == "full"
    assert photo_layout.pick_cover(["full"]) == "split"
    assert photo_layout.pick_cover(["split", "full"]) == "type"
    assert photo_layout.pick_cover(["type", "split", "full"]) == "full"
    assert photo_layout.pick_cover(["", "", ""]) == "split"                       # 예전 글은 사진 가득
    assert photo_layout.pick_cover(["split", "full"], has_own_photo=True) == "full"   # 내 사진이 있으면 큰 글자만은 뺌
    seen, picks = [], []
    for _ in range(9):
        picks.append(photo_layout.pick_cover(seen))
        seen.insert(0, picks[-1])
    assert "quote" not in picks and all(a != b for a, b in zip(picks, picks[1:])) and set(picks) == {"full", "split", "type"}


def test_plan_alternates_body_photos_and_borrows_for_steps_and_cta(tmp_path):
    sb = _sb(tmp_path)
    p = [photo_layout.plan(sb, i) for i in range(6)]
    assert p[0] == {} and p[1] == {"photo": "top"} and p[2] == {} and p[3] == {"photo": "bottom"}
    assert p[5] == {"band": "G1"} and p[4] == {"band": "G2"}                      # 안내는 표지 사진, 실천은 바로 앞(G3)과 다른 사진
    sb.card_slides[4].asset_locked = True                                         # '사진 없음'을 고른 카드
    assert photo_layout.plan(sb, 4) == {}


def test_own_photos_stay_whole_unless_asked(tmp_path):
    sb = _sb(tmp_path, source="user")
    assert all(photo_layout.plan(sb, i) == {} for i in range(6))
    sb.brand_elements.photo_fit = "fill"
    assert photo_layout.plan(sb, 1) == {"photo": "top"} and photo_layout.plan(sb, 5) == {"band": "G1"}
    sb.brand_elements.photo_fit = "auto"
    for a in sb.assets:
        a.ai_made = True                                                          # 블로그에서 만든 AI 그림
    assert photo_layout.plan(sb, 1) == {"photo": "top"}
    ai = _sb(tmp_path, photo_fit="whole")
    assert all(photo_layout.plan(ai, i) == {} for i in range(6))
    assert photo_layout.plan(_sb(tmp_path, design="gov", cover_style="split"), 0) == {}      # 이전 디자인은 그대로


# --- 그림 -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("design", ["editorial", "editorial-dark", "editorial-serif", "editorial-photo", "report", "report-navy"])
@pytest.mark.parametrize("aspect", ["4:5", "9:16"])
def test_photos_are_big_and_text_is_not_clipped(tmp_path, design, aspect):
    imgs = _render(_sb(tmp_path, design, aspect=aspect, cover_style="split"), tmp_path / "o")
    assert _share(imgs[0], COLORS["G1"]) > 0.27
    assert _share(imgs[1], COLORS["G2"]) > 0.25                                    # 위쪽은 어둡게 덮여 조금 덜 세어짐
    assert _share(imgs[3], COLORS["G3"]) > 0.15
    old = _render(_sb(tmp_path, design, aspect=aspect, photo_fit="whole"), tmp_path / "w")
    assert ImageChops.difference(imgs[4], old[4]).getbbox() and ImageChops.difference(imgs[5], old[5]).getbbox()


@pytest.mark.parametrize("design", ["editorial", "report"])
def test_square_cards_fall_back_without_clipping(tmp_path, design):
    for style in ("split", "type", "quote"):
        _render(_sb(tmp_path, design, aspect="1:1", cover_style=style), tmp_path / style)


@pytest.mark.parametrize("design", ["editorial", "report"])
@pytest.mark.parametrize("style", ["split", "type", "quote"])
def test_long_cover_text_fits(tmp_path, design, style):
    sb = _sb(tmp_path, design, cover_style=style, seq=["cover", "call_to_action"])
    sb.card_slides[0].lead_headline = "한 해의 끝자락에서 돌아본 나의 마음이 유독 *무겁고 지쳐 있다면* 잠시 쉬어 가세요"
    sb.card_slides[0].body_content = "열심히 달려왔는데 아쉬움만 남은 것 같을 때, 지친 마음에 쉼표를 건넵니다. 오늘은 마음이 보내는 신호를 함께 살펴봐요."
    _render(sb, tmp_path / "o")


def test_too_much_text_uses_the_old_layout(tmp_path):
    sb = _sb(tmp_path)
    sb.card_slides[1].body_content = "\n".join(["마음이 지칠 때는 잠시 멈추고 숨을 고르는 시간이 필요합니다 그래도 괜찮습니다"] * 6)
    sb.card_slides[4].body_content = "\n".join(f"{n}번 실천을 천천히 해 보기" for n in range(6))
    big = _render(sb, tmp_path / "a")
    sb.brand_elements.photo_fit = "whole"
    old = _render(sb, tmp_path / "b")
    assert not ImageChops.difference(big[1], old[1]).getbbox() and not ImageChops.difference(big[4], old[4]).getbbox()


def test_cta_keeps_qr_and_custom_line(tmp_path):
    from PIL import ImageDraw
    qr = tmp_path / "qr.png"
    im = Image.new("RGB", (200, 200), "white")
    ImageDraw.Draw(im).rectangle([20, 20, 180, 180], fill="#FF00FF")
    im.save(qr)
    sb = _sb(tmp_path)
    a = _render(sb, tmp_path / "a")[5]
    sb.card_slides[5].qr_image = str(qr)
    sb.card_slides[5].takeaway = "예약은 화요일부터 받아요"
    b = _render(sb, tmp_path / "b")[5]
    assert _share(b, "#FF00FF") > 0.004 and ImageChops.difference(a, b).crop((0, 1100, 1080, 1240)).getbbox()


@pytest.mark.parametrize("design", ["editorial", "report"])
@pytest.mark.parametrize("body", ["네이버 예약 또는 전화로 편하게 문의하세요",
                                  "저장해 두고 마음이 지칠 때 다시 꺼내 보세요\n네이버 예약 · 상담 안내는 프로필 상단 링크에서 확인하세요\n이메일: a@b.kr",
                                  "예약: 네이버 예약\n전화: 055-000-0000\n이메일: a@b.kr\n시간: 평일 저녁\n장소: 창원"])
def test_cta_phone_box_is_never_covered(tmp_path, monkeypatch, design, body):
    """안내 글이 길어도 전화 칸이 200px 이상이고 저장 칸·바닥글과 겹치지 않는다(자리가 없으면 예전 모양)."""
    sb = _sb(tmp_path, design)
    sb.card_slides[5].body_content = body
    boxes = []
    orig = CardNewsRendererService._cta_hero

    def spy(self, img, draw, ctx, k, box, radius=12):
        rows = []
        self._ed_note = lambda **kw: rows.append(kw["row"]) if kw.get("row") else None
        out = orig(self, img, draw, ctx, k, box, radius=radius)
        del self._ed_note
        boxes.append((box, rows))
        return out
    monkeypatch.setattr(CardNewsRendererService, "_cta_hero", spy)
    _render(sb, tmp_path / "o")
    (box, rows), = boxes
    assert max(r[3] for r in rows) <= box[3] + 2 and max(r[3] - r[1] for r in rows) >= 200


# --- 맞물리는 곳 -------------------------------------------------------------------------------------
def test_text_only_cover_needs_no_image_and_shorts_use_the_next_photo(tmp_path):
    sb = _sb(tmp_path, cover_style="type")
    assert images.photo_slot_indexes(sb) == [1, 3]
    sb.card_slides[0].asset_id = None
    scenes, _ = shorts_script.convert(sb, 40, use_llm=False)
    assert scenes[0].asset_id == "G2"
    sb.brand_elements.cover_style = "full"
    assert images.photo_slot_indexes(sb) == [0, 1, 3]


def test_fingerprint_changes_only_for_cards_that_look_different(tmp_path):
    from flet_app.views.card_studio import slide_fingerprint
    sb = _sb(tmp_path)
    before = [slide_fingerprint(sb, i) for i in range(6)]
    sb.brand_elements.cover_style = "split"
    assert [i for i in range(6) if slide_fingerprint(sb, i) != before[i]] == [0]
    sb.brand_elements.cover_style, sb.brand_elements.photo_fit = "", "whole"
    assert [i for i in range(6) if slide_fingerprint(sb, i) != before[i]] == [1, 3, 4, 5]


def test_new_posts_get_different_covers_and_ai_blog_pictures_are_recognised(tmp_path):
    from core import storage
    from flet_app import outputs
    from flet_app.views.card_studio import _assets_of, load_storyboard, sync_assets
    import io
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), "#123456").save(buf, "PNG")
    rel = storage.save_upload(buf.getvalue(), "g.png", source="ai", prompt="강변")
    styles, ids = [], []
    for n in range(3):
        cid = repo.insert_campaign("manual", memo=f"지친 마음을 돌보는 방법 {n}. 숨을 고르세요. 천천히 걸어요. 마음을 적어 보세요. 쉬어 가요.")
        cid = cid["id"] if isinstance(cid, dict) else cid
        repo.update_campaign(cid, storage_file_paths=[rel])
        sb, _ = outputs.plan_for_campaign(cid, use_ai=False)
        styles.append(sb.brand_elements.cover_style)
        ids.append(cid)
    assert len(set(styles)) == 3
    camp = repo.get_campaign(ids[0])
    assert _assets_of(camp)[0].ai_made
    sb = load_storyboard(camp)
    for a in sb.assets:
        a.ai_made = False                                                         # 예전에 저장한 카드
    sync_assets(sb, camp)
    assert next(a for a in sb.assets if a.source == "user").ai_made
    again, _ = outputs.plan_for_campaign(ids[0], use_ai=False, cover="quote", photo_fit="whole")
    assert (again.brand_elements.cover_style, again.brand_elements.photo_fit) == ("quote", "whole")
    kept, _ = outputs.plan_for_campaign(ids[0], use_ai=False)
    assert kept.brand_elements.cover_style == "quote"                             # 직접 고른 모양은 다시 만들어도 유지


def test_save_line_token_matches_the_slogan():
    from cards import tokens
    assert tokens.COPY["cta_takeaway"] == SLOGAN_SUB and tokens.COPY["cta_save"]
