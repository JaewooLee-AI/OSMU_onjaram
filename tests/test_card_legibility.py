"""카드 표시 오류 막기: 본문의 *별표*가 글자로 찍히지 않음, 보조 글자(설명·라벨)의 명암비."""
import pytest

from cards import design_templates
from cards.card_renderer import CardNewsRendererService, _Ctx, contrast, muted_ink
from cards.schema import BrandElements, CardSlide
from core.brand_seed import seed_if_empty


@pytest.fixture(autouse=True)
def seeded():
    seed_if_empty()


def _ctx(design_id, **kw):
    from cards import brand
    base = dict(slide_number=1, slide_type="body", lead_headline="*강조* 제목", body_content="", takeaway="")
    base.update(kw)
    return _Ctx(brand.active_kit(), BrandElements(), 1, 3, CardSlide(**base), design_templates.get(design_id))


def test_stars_in_body_are_not_drawn(monkeypatch, tmp_path):
    r = CardNewsRendererService(export_dir=str(tmp_path))
    seen = {}
    monkeypatch.setattr(r, "_draw_card", lambda ctx, photo: seen.update(slide=ctx.slide, emph=ctx.emph))
    r._draw(_ctx("editorial", body_content="당신의 *성실한 마음*이\n쉬어 가요", takeaway="*잠시* 쉬어요", stat_label="*만족도*"), None)
    s = seen["slide"]
    assert s.body_content == "당신의 성실한 마음이\n쉬어 가요" and s.takeaway == "잠시 쉬어요" and s.stat_label == "만족도"
    assert s.lead_headline == "강조 제목" and seen["emph"] == ["강조"]      # 제목 강조는 그대로


PALETTES = [""] + ["@" + k for k in design_templates.BRAND_PALETTES]


@pytest.mark.parametrize("base", ["editorial", "editorial-dark", "editorial-serif", "editorial-photo", "report", "report-navy"])
@pytest.mark.parametrize("palette", PALETTES)
def test_secondary_text_is_readable(base, palette, tmp_path):
    r = CardNewsRendererService(export_dir=str(tmp_path))
    ctx = _ctx(base + palette)
    k = r._rp_colors(ctx) if ctx.design.layout == "rp" else r._ed_colors(ctx)
    for surface in (k["bg"], k.get("row_panel", k["panel"])):
        assert contrast(k["muted"], surface) >= 4.5, (base, palette, k["muted"], surface)
    assert k["muted"] != k["ink"]                                        # 제목보다는 연하게


def test_muted_ink_falls_back_to_the_text_color():
    assert muted_ink("#999999", ["#FFFFFF"], 0.5) == "#999999"
    assert contrast("#000000", "#FFFFFF") == pytest.approx(21, abs=0.1)
