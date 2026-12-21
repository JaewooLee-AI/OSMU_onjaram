"""이미지 자산 보관함(Asset Vault) · 자동 적재 · 스타일 기준 · vault_first · UI 빌드 테스트."""
from __future__ import annotations

import io
import os

import flet as ft
from PIL import Image

from ai_workers import blog_images
from cards import images as card_images
from cards.director import plan_cards
from core import repo, storage
from core.brand_seed import seed_if_empty
from flet_app.state import AppState


def _img_bytes(color=(120, 160, 130)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (120, 90), color).save(buf, "PNG")
    return buf.getvalue()


def test_vault_metadata_filters_style_ref_and_safe_delete():
    seed_if_empty()
    rel_user = storage.save_upload(
        _img_bytes((110, 150, 120)),
        "room.jpg",
        source="user",
        category="상담실",
        tags=["창가", "초록"],
    )
    rel_ai = storage.save_upload(
        _img_bytes((210, 150, 120)),
        "ai_cup.png",
        source="ai",
        category="감성 오브제",
        tags=["찻잔", "AI"],
        prompt="Warm tea cup on wooden table",
        model_id="gemini-3.1-flash-image",
        cost_usd=0.067,
    )
    assert repo.find_asset_by_rel_path(rel_user)["source"] == "user"
    ai_row = repo.find_asset_by_rel_path(rel_ai)
    assert ai_row["source"] == "ai" and ai_row["cost_usd"] == 0.067

    rows_ai, total_ai = repo.search_assets(source="ai", query="tea cup")
    assert total_ai == 1 and rows_ai[0]["rel_path"] == rel_ai

    repo.update_asset(ai_row["id"], is_favorite=True, category="블로그", tags=["찻잔", "저장용"])
    favs, fav_total = repo.search_assets(favorite_only=True)
    assert fav_total == 1 and favs[0]["category"] == "블로그"

    # 스타일 기준 지정 및 app_settings.image_style_ref_path 동기화
    picked = repo.set_style_ref_asset(ai_row["id"])
    assert picked == rel_ai
    assert repo.get_app_settings()["image_style_ref_path"] == rel_ai
    assert repo.get_style_ref_asset()["id"] == ai_row["id"]
    assert card_images.current_style_ref_path() == str(storage.abs_path(rel_ai))

    repo.increment_asset_usage(rel_ai)
    assert repo.find_asset_by_rel_path(rel_ai)["used_count"] == 1
    st = repo.vault_stats()
    assert st["total"] == 2 and st["user_count"] == 1 and st["ai_count"] == 1 and st["favorite_count"] == 1
    assert abs(st["total_ai_cost_usd"] - 0.067) < 1e-6

    # 캠페인에 연결된 user 사진은 DB 행만 삭제하고 디스크 파일은 보존
    cid = repo.insert_campaign("manual", memo="사진 보존 테스트")["id"]
    repo.update_campaign(cid, storage_file_paths=[rel_user])
    user_row = repo.find_asset_by_rel_path(rel_user)
    assert repo.delete_asset(user_row["id"], remove_file=True) is True
    assert os.path.exists(storage.abs_path(rel_user))

    # 미참조 스타일 기준 AI 이미지 삭제 시 파일과 스타일 기준 설정도 함께 정리
    assert repo.delete_asset(ai_row["id"], remove_file=True) is True
    assert not os.path.exists(storage.abs_path(rel_ai))
    assert repo.get_app_settings().get("image_style_ref_path") is None


def test_blog_and_card_ai_generation_auto_archive_and_vault_first(tmp_path, monkeypatch):
    seed_if_empty()
    ref = repo.upsert_model("google", "img-m", "Img M", ["image"], per_image=0.05)
    repo.set_slot("image", ref)

    # 1) 블로그 AI 생성 → 보관함 자동 저장 (source='ai', category='블로그')
    cid = repo.insert_campaign("manual", memo="m")["id"]
    repo.update_campaign(
        cid,
        content="첫 문단\n\n둘째 문단",
        content_format={"items": [{"id": 1, "type": "photo_hint", "after": "첫 문단", "caption": "따뜻한 창가"}]},
    )
    res_b = blog_images.generate(cid, generate_fn=lambda *a: (_img_bytes((90, 120, 180)), ".png", {"in": 1, "out": 2}))
    assert res_b["made"] == 1
    ai_rows, _ = repo.search_assets(source="ai", category="블로그")
    assert len(ai_rows) == 1 and ai_rows[0]["model_id"] == "img-m" and ai_rows[0]["cost_usd"] == 0.05

    # 2) 카드뉴스 AI 생성 → 보관함 자동 저장 (source='ai', category='카드뉴스')
    sb, _ = plan_cards(
        "마음이 지칠 땐 잠시 쉬어도 됩니다. 1. 호흡 2. 산책 3. 대화",
        "empathy",
        use_llm=False,
        image_mode="ai_first",
    )
    res_c = card_images.generate_missing(
        sb,
        str(tmp_path / "cards"),
        generate=lambda *a: (_img_bytes((200, 100 + len(a[1]) % 90, 80)), ".png", {"in": 2, "out": 3}),
        only=[0],
    )
    assert res_c["made"] == 1
    card_ai_rows, _ = repo.search_assets(source="ai", category="카드뉴스")
    assert len(card_ai_rows) == 1

    # 3) vault_first 모드 → 보관함에 쌓인 이미지가 사진 칸에 자동 배치됨
    sb_v, _ = plan_cards(
        "새 글입니다. 마음이 지칠 땐 보관함 이미지를 재사용해요.",
        "empathy",
        use_llm=False,
        image_mode="vault_first",
    )
    slots = card_images.photo_slot_indexes(sb_v)
    assert any(sb_v.card_slides[i].asset_id and sb_v.card_slides[i].asset_id.startswith("V") for i in slots)
    assert len(card_images.ai_targets(sb_v)) < len(slots)


def test_vault_ui_and_library_tab_build_headless():
    seed_if_empty()
    storage.save_upload(_img_bytes((100, 140, 120)), "ui_test.jpg", source="user", category="상담실")
    page = type("P", (), {"web": True, "__getattr__": lambda self, n: (lambda *a, **k: None)})()
    state = AppState()

    from flet_app.views import asset_vault_view, library_view

    panel = asset_vault_view.build_vault_panel(page, state)
    assert isinstance(panel, ft.Control)

    lib_root = library_view.build(page, state)
    assert isinstance(lib_root, ft.Column)
    # 기본은 콘텐츠 보관함 표시, 이미지 보관함 탭 클릭 시 전환
    tabs = [
        c for c in lib_root.controls[1].controls
        if isinstance(c, ft.Container)
    ]
    assert len(tabs) == 2
    tabs[1].on_click(None)
    assert lib_root.controls[2].visible is False and lib_root.controls[3].visible is True


def test_delete_keeps_file_used_only_by_a_card_storyboard():
    """보관함에서 바로 카드에 배치한 그림(글의 사진 목록에는 없음)도 '쓰는 중'으로 보고 파일을 남긴다."""
    seed_if_empty()
    rel = storage.save_upload(_img_bytes((10, 200, 30)), "ai_card.png", source="ai", keep_original=True)
    cid = repo.insert_campaign("manual", memo="카드만 쓰는 글")["id"]
    repo.update_campaign(cid, title="카드 글", card_storyboard={
        "title": "t", "card_slides": [], "assets": [{"id": "V1", "kind": "image", "source": "vault",
                                                     "path": str(storage.abs_path(rel))}]})
    users = repo.asset_users(rel)
    assert [u["id"] for u in users] == [cid]
    assert repo.delete_asset(repo.find_asset_by_rel_path(rel)["id"]) is True
    assert os.path.exists(storage.abs_path(rel))                     # 카드가 깨지지 않게 파일은 남김
    assert repo.find_asset_by_rel_path(rel) is None                  # 보관함 목록에서는 빠짐


def test_keep_original_stores_ai_image_without_shrinking():
    seed_if_empty()
    buf = io.BytesIO()
    Image.new("RGB", (2048, 2048), (40, 90, 60)).save(buf, "PNG")
    rel = storage.save_upload(buf.getvalue(), "big.png", source="ai", keep_original=True)
    assert rel.endswith(".png")
    row = repo.find_asset_by_rel_path(rel)
    assert (row["width"], row["height"]) == (2048, 2048)


def test_vault_first_places_only_ai_images_not_other_posts_photos():
    """'내 사진'은 다른 글의 동의를 받고 올린 사람 사진일 수 있어 자동 배치하지 않는다."""
    seed_if_empty()
    storage.save_upload(_img_bytes((1, 2, 3)), "people.jpg", source="user")
    sb, _ = plan_cards("마음이 지칠 땐 잠시 쉬어도 됩니다.", "empathy", use_llm=False, image_mode="vault_first")
    assert not any(a.source == "vault" for a in sb.assets)
    rel_ai = storage.save_upload(_img_bytes((4, 5, 6)), "ai.png", source="ai")
    card_images.apply_mode(sb)
    vault = [a for a in sb.assets if a.source == "vault"]
    assert [a.path for a in vault] == [str(storage.abs_path(rel_ai))]


def test_picker_flags_photos_from_other_posts():
    from flet_app.views.asset_vault_view import other_post_photos, reuse_notice

    seed_if_empty()
    rel = storage.save_upload(_img_bytes((7, 8, 9)), "site.jpg", source="user")
    other = repo.insert_campaign("manual", memo="현장 후기")["id"]
    repo.update_campaign(other, title="봄 집단상담 후기", storage_file_paths=[rel])
    mine = repo.insert_campaign("manual", memo="새 글")["id"]
    item = repo.find_asset_by_rel_path(rel)
    flagged = other_post_photos([item], mine)
    assert len(flagged) == 1 and "봄 집단상담 후기" in reuse_notice(flagged)
    assert other_post_photos([item], other) == []                    # 그 사진을 올린 글에서는 묻지 않음
    ai_item = repo.find_asset_by_rel_path(storage.save_upload(_img_bytes((9, 9, 9)), "a.png", source="ai"))
    assert other_post_photos([ai_item], mine) == []


def test_2k_price_is_used_and_missing_2k_price_is_not_guessed():
    seed_if_empty()
    ref = repo.upsert_model("google", "img-2k", "Img 2K", ["image"], per_image=0.067)
    repo.set_slot("image", ref)
    repo.save_app_settings(image_resolution="2K")
    sb, _ = plan_cards("마음이 지칠 땐 잠시 쉬어도 됩니다.", "empathy", use_llm=False, image_mode="ai_first")
    est = card_images.estimate(sb)
    assert est["size"] == "2K" and est["per_image"] is None and est["total_usd"] is None
    assert "2K 단가 미등록" in card_images.describe_estimate(est)    # 1K 단가로 적게 보이지 않게

    repo.upsert_model("google", "img-2k", "Img 2K", ["image"], per_image=0.067, options={"per_image_2k": 0.101},
                      model_ref=ref)
    est = card_images.estimate(sb)
    assert est["per_image"] == 0.101 and abs(est["total_usd"] - 0.101 * est["count"]) < 1e-9
    repo.log_usage("image", vendor="google", model="img-2k", image_count=1, est_output_tokens=1680, image_size="2K")
    assert abs(repo.recent_usage(1)[0]["cost_usd"] - 0.101) < 1e-9
    repo.save_app_settings(image_resolution="1K")
    assert card_images.estimate(sb)["per_image"] == 0.067



def test_hide_and_unhide_keep_file_and_drop_from_lists_and_auto_placement():
    seed_if_empty()
    rel = storage.save_upload(_img_bytes((33, 66, 99)), "ai_hide.png", source="ai")
    aid = repo.find_asset_by_rel_path(rel)["id"]
    repo.set_style_ref_asset(aid)
    repo.hide_asset(aid, True)
    rows, total = repo.search_assets(kind="image")
    assert aid not in [r["id"] for r in rows]
    assert [r["id"] for r in repo.search_assets(kind="image", hidden=True)[0]] == [aid]
    assert repo.vault_stats()["hidden_count"] == 1 and repo.vault_stats()["total"] == total
    assert repo.get_style_ref_asset() is None                       # 숨긴 그림이 몰래 스타일 기준으로 남지 않음
    assert str(storage.abs_path(rel)) not in [a.path for a in card_images.vault_candidates()]
    assert os.path.exists(storage.abs_path(rel))                    # 파일은 그대로
    repo.hide_asset(aid, False)
    assert aid in [r["id"] for r in repo.search_assets(kind="image")[0]]


def test_ask_remove_offers_delete_only_when_no_post_uses_the_image():
    from flet_app.views.asset_vault_view import ask_remove

    seed_if_empty()
    shown = []
    page = type("P", (), {"show_dialog": lambda self, d: shown.append(d), "pop_dialog": lambda self: None})()
    free = repo.find_asset_by_rel_path(storage.save_upload(_img_bytes((1, 1, 1)), "free.jpg", source="user"))
    used_rel = storage.save_upload(_img_bytes((2, 2, 2)), "used.jpg", source="user")
    cid = repo.insert_campaign("manual", memo="m")["id"]
    repo.update_campaign(cid, title="사진 쓰는 글", card_photo_paths=[used_rel])
    used = repo.find_asset_by_rel_path(used_rel)
    msgs = []

    ask_remove(page, used, msgs.append)
    labels = [a.content for a in shown[-1].actions]
    assert "완전히 삭제" not in labels and "목록에서 숨기기" in labels and "사진 쓰는 글" in shown[-1].content.value
    shown[-1].actions[-1].on_click(None)                             # 숨기기
    assert repo.find_asset_by_rel_path(used_rel)["is_hidden"] is True and "숨겼습니다" in msgs[-1]

    ask_remove(page, free, msgs.append)
    delete_btn = next(a for a in shown[-1].actions if a.content == "완전히 삭제")
    delete_btn.on_click(None)
    assert repo.find_asset_by_rel_path(free["rel_path"]) is None
    assert not os.path.exists(storage.abs_path(free["rel_path"]))


def test_picker_builds_with_upload_and_remove_buttons():
    from flet_app.views.asset_vault_view import open_vault_picker

    seed_if_empty()
    storage.save_upload(_img_bytes((5, 50, 5)), "p.jpg", source="user")
    shown = []
    page = type("P", (), {"show_dialog": lambda self, d: shown.append(d), "pop_dialog": lambda self: None})()
    open_vault_picker(page, AppState(), on_pick=lambda items: None)
    dialog = shown[-1]
    top_row = dialog.content.content.controls[0]
    assert any(getattr(c, "content", None) == "사진 올리기" for c in top_row.controls)
    grid = dialog.content.content.controls[2].content.controls[0]
    stack = grid.controls[0].content.controls[0]
    assert isinstance(stack, ft.Stack) and stack.controls[1].content.tooltip.startswith("빼기")
