"""회사 로고: 브랜드 킷(회사 공통)에 올려 카드 표지·상담 안내·리포트 위 띠에 그리고, 데이터 옮기기로 함께 옮긴다."""
import io
import os

from PIL import Image

from cards import brand, design_templates, preview
from cards.paths import BRAND_ASSETS_DIR
from cards.schema import MediaAsset
from core import repo, transfer
from core.brand_seed import seed_if_empty


def _logo_bytes(color=(69, 152, 74)) -> bytes:
    im = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    from PIL import ImageDraw
    ImageDraw.Draw(im).ellipse((0, 0, 299, 299), fill=color + (255,))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def test_save_replace_and_clear_logo():
    seed_if_empty()
    first = brand.save_logo(_logo_bytes())
    assert repo.get_company_profile()["logo_file"] == first
    assert brand.from_db(None).logo_path == os.path.join(BRAND_ASSETS_DIR, first)
    second = brand.save_logo(_logo_bytes((200, 30, 30)))
    assert second != first and not os.path.exists(os.path.join(BRAND_ASSETS_DIR, first))
    brand.clear_logo()
    assert brand.from_db(None).logo_path is None and not os.path.exists(os.path.join(BRAND_ASSETS_DIR, second))


def test_unreadable_logo_is_refused():
    try:
        brand.save_logo(b"not an image")
    except ValueError as exc:
        assert "로고" in str(exc)
    else:
        raise AssertionError("읽을 수 없는 그림은 거절해야 합니다")


def _render(tmp_path, design, types):
    from flet_app.views import card_studio as cs
    ph = str(tmp_path / "ph.png")
    preview._placeholder_photo(ph)
    sb = preview._storyboard([(t, "") for t in types], design, MediaAsset(id="A1", kind="image", source="user", path=ph))
    return [Image.open(p).convert("RGB") for p in cs.render_preview_cards(sb, design, "4:5", tag=design)]


def test_logo_is_drawn_on_cover_cta_and_report_band(tmp_path, monkeypatch):
    from flet_app.views import card_studio as cs
    monkeypatch.setattr(cs, "CONTENT_PREVIEW_DIR", str(tmp_path / "pv"))
    seed_if_empty()
    before = _render(tmp_path, "editorial", ["cover", "body", "call_to_action"])
    brand.save_logo(_logo_bytes((255, 0, 255)))          # 눈에 띄는 색으로 위치 확인
    after = _render(tmp_path, "editorial", ["cover", "body", "call_to_action"])

    def magenta(im, box):
        return sum(1 for p in im.crop(box).getdata() if p[0] > 200 and p[2] > 200 and p[1] < 80)

    assert magenta(after[0], (0, 0, 300, 200)) > 500 and magenta(before[0], (0, 0, 300, 200)) == 0   # 표지 왼쪽 위
    assert magenta(after[1], (0, 0, 1080, 1350)) == 0                                                 # 가운데 카드에는 없음
    assert magenta(after[2], (540, 0, 1080, 1350)) > 500                                              # 상담 안내 전화 칸
    band = _render(tmp_path, "report", ["body"])[0]
    assert magenta(band, (0, 0, 300, 120)) > 300                                                      # 리포트 위 띠


def test_logo_palette_is_available():
    d = design_templates.get(design_templates.with_palette("editorial", "logo"))
    assert d.colors["secondary"] == "#45984A" and d.colors["primary"] == "#2E6B33"


def test_logo_moves_with_company_transfer():
    seed_if_empty()
    name = brand.save_logo(_logo_bytes())
    data = transfer._logo_b64()
    os.remove(os.path.join(BRAND_ASSETS_DIR, name))
    assert transfer._restore_logo(data, name) == name and os.path.exists(os.path.join(BRAND_ASSETS_DIR, name))
    assert transfer._restore_logo(data, "../evil.png") == ""
    assert transfer._restore_logo("", name) == ""


def test_old_transfer_file_without_logo_keeps_the_receiving_logo():
    """로고 기능 전에 만든 .osmu(로고 항목 없음)를 가져와도 받는 PC의 로고는 지워지지 않는다. 항목이 있고 비어 있으면 뺀다."""
    import json
    seed_if_empty()
    brand.save_logo(_logo_bytes())
    bundle = json.loads(transfer.export_bundle(["company"]).decode("utf-8"))
    kept = repo.get_company_profile()["logo_file"]
    old = json.loads(json.dumps(bundle))
    old["contents"]["company"].pop("logo_png")
    old["contents"]["company"]["company_profile"].pop("logo_file", None)
    transfer.import_bundle(json.dumps(old).encode("utf-8"), ["company"])
    assert repo.get_company_profile()["logo_file"] == kept and brand.from_db(None).logo_path
    bundle["contents"]["company"]["logo_png"] = ""
    transfer.import_bundle(json.dumps(bundle).encode("utf-8"), ["company"])
    assert not repo.get_company_profile()["logo_file"]


def test_card_fingerprint_follows_logo_and_contacts():
    """로고를 올리거나 전화번호를 고치면 이미 그린 카드가 '다시 그리기' 대상이 된다(글 내용은 그대로여도)."""
    from flet_app.views.card_studio import slide_fingerprint
    seed_if_empty()
    sb = preview._storyboard([("cover", "")], "editorial", MediaAsset(id="A1", kind="image", source="user", path="x.png"))
    first = slide_fingerprint(sb, 0)
    brand.save_logo(_logo_bytes((10, 20, 30)))
    second = slide_fingerprint(sb, 0)
    repo.save_company_profile(phone="055-000-0000")
    assert len({first, second, slide_fingerprint(sb, 0)}) == 3


def test_logo_setting_none_and_cover_cta(tmp_path, monkeypatch):
    """카드 묶음의 로고 넣기: none이면 어디에도, cover_cta면 리포트 가운데 카드 위 띠에 로고·임시 문구 칩 모두 없음. 쇼츠도 none을 따른다."""
    from cards.shorts_renderer import ShortsRendererService
    from flet_app.views import card_studio as cs
    monkeypatch.setattr(cs, "CONTENT_PREVIEW_DIR", str(tmp_path / "pv"))
    seed_if_empty()
    brand.save_logo(_logo_bytes((255, 0, 255)))
    ph = str(tmp_path / "ph.png")
    preview._placeholder_photo(ph)

    def render(design, types, mode):
        sb = preview._storyboard([(t, "") for t in types], design, MediaAsset(id="A1", kind="image", source="user", path=ph))
        sb.brand_elements.logo = mode
        return [Image.open(p).convert("RGB") for p in cs.render_preview_cards(sb, design, "4:5", tag=f"{design}-{mode}")]

    def magenta(im, box):
        return sum(1 for p in im.crop(box).getdata() if p[0] > 200 and p[2] > 200 and p[1] < 80)

    off = render("editorial", ["cover", "call_to_action"], "none")
    assert magenta(off[0], (0, 0, 1080, 1350)) == 0 and magenta(off[1], (0, 0, 1080, 1350)) == 0
    cover, mid = render("report", ["cover", "body"], "cover_cta")
    assert magenta(cover, (0, 0, 300, 120)) > 300 and magenta(mid, (0, 0, 1080, 120)) == 0
    every = render("report", ["body"], "all")[0]
    assert magenta(every, (0, 0, 300, 120)) > 300
    sr = ShortsRendererService(export_dir=str(tmp_path / "s"))
    sr.kit = brand.from_db(None)
    sr.elements = None
    assert sr._logo()
    sr.elements = cs.BrandElements(logo="none")
    assert sr._logo() == ""


def test_typo_shorts_draw_logo_on_first_and_contact_scene_only(tmp_path):
    """글자 중심 쇼츠: 첫 장면은 시리즈 칩 옆, 상담 안내 장면은 전화 칸 안에 로고 — 그 밖의 장면에는 없음."""
    from cards import shorts_ed, shorts_typo as st

    seed_if_empty()
    path = os.path.join(BRAND_ASSETS_DIR, brand.save_logo(_logo_bytes((255, 0, 255))))
    pal = shorts_ed.full_palette(design_templates.get("editorial"))

    def frame(content, logo=""):
        sc = st.TypoScene(content, pal, "none", (0, 0), "온자람 마음노트", "01 / 03", 30, True, False, (0, 1), logo)
        return sc.frame(29, None).convert("RGB")

    def magenta(im, box):
        return sum(1 for p in im.crop(box).getdata() if p[0] > 200 and p[2] > 200 and p[1] < 80)

    prose = st.Content(kind="prose", title="마음이 지칠 때", lines=["쉬어가도 괜찮아요"])
    assert magenta(frame(prose, path), (0, 0, 300, 400)) > 300           # 첫 장면: 왼쪽 위
    assert magenta(frame(prose), (0, 0, 1080, 1920)) == 0                 # 가운데 장면: 없음
    cta = st.Content(kind="cta", title="혼자 어렵다면", phone="055-255-1365", address="창원", logo=path)
    assert magenta(frame(cta), (540, 300, 1080, 1700)) > 300              # 상담 안내: 전화 칸 오른쪽


def test_band_and_full_shorts_draw_logo_in_head_row_and_contact_panel(tmp_path):
    """영상 띠·영상 전체 화면 쇼츠: 로고를 주면 머리줄(칩 왼쪽)과 상담 안내 패널(오른쪽 위)에 — 안 주면 없음."""
    from PIL import Image
    from cards import shorts_ed
    from cards.schema import CardSlide

    seed_if_empty()
    path = os.path.join(BRAND_ASSETS_DIR, brand.save_logo(_logo_bytes((255, 0, 255))))
    pal = shorts_ed.full_palette(design_templates.get("editorial"))

    def magenta(png, box):
        with Image.open(png) as im:
            return sum(1 for p in im.convert("RGB").crop(box).getdata() if p[0] > 200 and p[2] > 200 and p[1] < 80)

    d = str(tmp_path)
    with_logo = shorts_ed.scrim_png(os.path.join(d, "s1.png"), pal, 1080, 1920, 120, "온자람 마음노트", "01 / 03", logo=path)
    without = shorts_ed.scrim_png(os.path.join(d, "s2.png"), pal, 1080, 1920, 120, "온자람 마음노트", "02 / 03")
    assert magenta(with_logo, (0, 80, 300, 260)) > 300
    assert magenta(without, (0, 0, 1080, 1920)) == 0
    plan = shorts_ed.band_plan(d, "b", pal, 1080, 1920, 120, "온자람 마음노트", "01 / 03", "", "마음이 지칠 때", "", 300, (1080, 1920), logo=path)
    assert magenta(plan["static"], (0, 80, 300, 260)) > 300
    cta = CardSlide(slide_number=3, slide_type="call_to_action", lead_headline="혼자 어렵다면", body_content="", takeaway="")
    panels = shorts_ed.panel_layers(cta, [], pal, 1080, 1700, d, "c", "055-255-1365", "창원", logo=path)
    (png, _x, _y), = panels
    with Image.open(png) as im:
        w = im.width
    assert magenta(png, (w // 2, 0, w, 160)) > 300
    plain = shorts_ed.panel_layers(cta, [], pal, 1080, 1700, d, "c2", "055-255-1365", "창원")
    assert magenta(plain[0][0], (0, 0, w, 400)) == 0
