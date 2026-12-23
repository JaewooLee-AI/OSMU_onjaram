"""🃏 카드·쇼츠 스튜디오 — 워크벤치(글)와 따로 쓰는 화면. 그림을 크게 보면서 만들고 고칩니다.

왼쪽은 **미리보기**(큰 카드 + 넘겨 보기 + 저장, 3 쇼츠 탭에서는 쇼츠 장면·움직이는 미리보기), 오른쪽은 **순서대로 따라 하는 단계**입니다.
  1 만들기  — 카드 종류·디자인만 고르고 [카드 만들기] 한 번(기획+그리기). 사진·AI·원고는 '고급'에 접어 둠.
  2 다듬기  — 왼쪽에서 고른 카드 한 장의 문구·사진을 고치고 고치면 그 카드만 바로 다시 그립니다([지금 다시 그리기]도 있음).
  3 쇼츠    — [대본 만들기] → 확인 → [쇼츠 영상 만들기](음성 비용 확인 창).
긴 작업(기획·그리기·AI 이미지·영상)은 진행 창을 띄워 앱이 멈춘 것처럼 보이지 않게 합니다.
로직은 outputs.plan_for_campaign / card_studio.render_* / images / shorts_script 를 그대로 씁니다(화면만 새로).
"""
from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import os
import shutil
import threading
import time
from types import SimpleNamespace

import flet as ft

from flet_app import image_look, video_upload

from flet_app.save_dialog import is_web, save_bytes, zip_files

from cards.schema import CARD_ASPECT_LABELS, CARD_ASPECTS
from cards import ai_video, bgm, card_types, design_templates, edit as card_edit, ffmpeg_tools, images, photo_layout, preview, shorts_ed, shorts_preview, shorts_script, tts
from cards.paths import EXPORTS_DIR
from cards.shorts_renderer import ShortsOptions
from core import repo, storage

from flet_app import outputs
from flet_app.components.collapsible import collapsible
from flet_app.state import AppState
from flet_app.theme import BRAND_COLORS, FONT_BOLD, FONT_MEDIUM, FONT_SEMIBOLD, SURFACE, fs, page_header
from flet_app.dialogs import confirm
from flet_app.views.card_studio import (
    _asset_label, _assets_of, _existing_paths, blog_only_extras, clip_note, load_storyboard, move_to_card_only, open_folder, render_one,
    render_storyboard,
    card_look, save_storyboard, stale_cards, sync_assets, clear_content_previews, compare_indexes, preview_storyboard,
    render_preview_cards,
)
from flet_app.views.card_types_view import _src
from flet_app.views.shorts_panel import ShortsPanel
from flet_app.views.shorts_preview_dialog import open_shorts_preview
from flet_app.views.shorts_studio import (
    MOTION_OPTIONS, TEXT_MOTION_OPTIONS, TRANSITION_OPTIONS, describe_voice_estimate, estimate_voice, finished_video, render_video, voice_is_ready,
    sample_is_free, sample_text, voice_note, voice_sample,
)
from flet_app.views.workbench_view import _label
from flet_app.views.asset_vault_view import open_vault_picker

PHOTO_TYPES = images.PHOTO_TYPES

def _u(control) -> None:
    try:
        control.update()
    except RuntimeError:  # 아직 화면에 붙기 전(시험에서 직접 부를 때)
        pass

def _section(title: str, step: str, *controls: ft.Control) -> ft.Container:
    return ft.Container(
        content=ft.Column([
            ft.Row([
                ft.Container(
                    content=ft.Text(step, size=11, font_family=FONT_BOLD, color=BRAND_COLORS["primary"]),
                    bgcolor="#EBF3ED",
                    border_radius=6,
                    padding=ft.Padding.symmetric(horizontal=8, vertical=2),
                ),
                ft.Text(title, font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD, size=14),
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            *controls,
        ], spacing=8),
        border=ft.Border.all(1, SURFACE["border"]),
        border_radius=12,
        padding=14,
        bgcolor=SURFACE["card"],
    )


def build(page: ft.Page, state: AppState) -> ft.Control:
    scale = state.font_scale
    S: dict = {"cid": None, "sb": None, "idx": 0, "paths": [], "report": None, "tab": "plan", "phone": False}

    # ------------------------------------------------------------------ 위쪽: 글 고르기 · 알림
    selector = ft.Dropdown(expand=True, label="카드·쇼츠를 만들 글", dense=True)
    status = ft.Text("", size=fs(12, scale), visible=False)
    left_box, right_box = ft.Container(), ft.Container(expand=True)

    def say(msg: str, ok: bool = True) -> None:
        status.value = msg
        status.color = "#1B6E3C" if ok else "#B3261E"
        status.visible = bool(msg)
        _u(status)

    def run_job(title: str, job, ok_message: str | None = None, after=None) -> None:
        """진행 창을 띄우고 백그라운드로 job(step)을 돌린 뒤 결과를 상단에 알립니다. job은 결과 문구를 돌려줍니다."""
        step = ft.Text("준비 중…", size=fs(12, scale))
        page.show_dialog(ft.AlertDialog(
            modal=True, title=ft.Text(title),
            content=ft.Column([ft.Row([ft.ProgressRing(width=22, height=22, stroke_width=3), step], spacing=12),
                               ft.Text("끝날 때까지 창을 닫지 말고 기다려 주세요.", size=fs(11, scale),
                                       color=BRAND_COLORS["text_muted"])], tight=True, spacing=10),
        ))

        def progress(msg: str) -> None:
            step.value = msg
            _u(step)

        def _work() -> None:
            ok, msg = True, ok_message or ""
            try:
                with repo.usage_scope(S["cid"]):
                    msg = job(progress) or msg
            except Exception as exc:  # noqa: BLE001 — 스레드에서 조용히 사라지지 않게 화면에 보인다
                ok, msg = False, f"❌ {exc}"
            page.pop_dialog()
            reload_state()
            draw()
            say(msg, ok)
            if ok and after:
                after()

        page.run_thread(_work)

    # ------------------------------------------------------------------ 상태 읽기·쓰기
    def reload_state() -> None:
        campaign = repo.get_campaign(S["cid"]) or {}
        S["campaign"] = campaign
        S["sb"] = load_storyboard(campaign)
        if S["sb"] is not None:
            sync_assets(S["sb"], campaign)
            S["paths"] = _existing_paths(S["cid"], S["sb"])
            S["idx"] = max(0, min(S["idx"], len(S["sb"].card_slides) - 1))
        else:
            S["paths"], S["idx"] = [], 0

    def source_note() -> str:
        c = S.get("campaign") or {}
        if (source_field.value or "").strip():
            return "원고: 아래 '고급 설정'에 직접 넣은 글을 씁니다."
        if (c.get("content") or "").strip():
            return "원고: 이 글의 블로그 본문을 씁니다."
        if (c.get("memo") or "").strip():
            return "원고: 이 글의 메모를 씁니다(블로그 본문이 아직 없어요)."
        return "⚠️ 원고가 없습니다. 워크벤치에서 메모를 쓰거나 '고급 설정'에 글을 넣으세요."

    # ------------------------------------------------------------------ 1단계: 만들기 (한 번 만들고 계속 재사용하는 컨트롤)
    types = card_types.available()
    packs = {p["id"]: p for p in types}
    first_multi = next((p["id"] for p in types if p["id"] != outputs.ONE_CARD_TYPE), types[0]["id"] if types else None)
    type_dd = ft.Dropdown(label="카드 종류", width=300, dense=True, value=first_multi,
                          options=[ft.DropdownOption(key=p["id"], text=p["name"]) for p in types if p["id"] != outputs.ONE_CARD_TYPE])
    design_dd = ft.Dropdown(label="디자인", width=300, dense=True,
                            options=[ft.DropdownOption(key=d.id, text=d.name) for d in design_templates.choices()])
    count_dd = ft.Dropdown(label="카드 장수", width=170, dense=True)
    aspect_dd = ft.Dropdown(label="카드 크기", width=300, dense=True, value="4:5",
                            options=[ft.DropdownOption(key=k, text=v) for k, v in CARD_ASPECT_LABELS.items()])
    aspect_note = ft.Text("", size=fs(10, scale), color=BRAND_COLORS["text_muted"])

    def move_extras(e: ft.Event) -> None:
        n = move_to_card_only(S["cid"], list(extras_box.data or []))
        reload_state()
        draw()
        say(f"✅ 사진 {n}장을 카드 전용으로 옮겼습니다. 이제 네이버 게시에는 붙지 않습니다(카드에서는 그대로 쓰입니다).")

    extras_text = ft.Text("", size=fs(11, scale), color="#8A6D3B", expand=True)
    extras_box = ft.Container(
        content=ft.Row([extras_text, ft.FilledButton("카드 전용으로 옮기기", on_click=move_extras)], spacing=8),
        bgcolor="#FFF6E5", padding=8, border_radius=8, visible=False)
    palette_dd = ft.Dropdown(label="배색 (브랜드 컬러)", width=300, dense=True, value="",
                             options=[ft.DropdownOption(key="", text="브랜드 기본 (선택한 브랜드 킷 색)")]
                             + [ft.DropdownOption(key=k, text=v["name"]) for k, v in design_templates.BRAND_PALETTES.items()])
    logo_dd = ft.Dropdown(label="회사 로고", width=230, dense=True, value="all",
                          options=[ft.DropdownOption(key="all", text="넣기 (디자인 기본 자리)"),
                                   ft.DropdownOption(key="cover_cta", text="표지·상담 안내 카드만"),
                                   ft.DropdownOption(key="none", text="넣지 않음")])

    def on_logo(e: ft.Event | None = None) -> None:
        """이미 만든 카드에도 바로 반영할 수 있게 카드 묶음에 저장한다(그림은 '다시 그리기' 안내를 따라 다시 그림)."""
        if S["sb"] is not None and S["sb"].brand_elements.logo != logo_dd.value:
            S["sb"].brand_elements.logo = logo_dd.value
            save_storyboard(S["cid"], S["sb"])
            draw_left()
            _u(left_box)

    logo_dd.on_select = on_logo
    cover_dd = ft.Dropdown(label="표지 모양", width=270, dense=True, value="auto",
                           options=[ft.DropdownOption(key=k, text=v) for k, v in photo_layout.COVER_CHOICES.items()])
    fit_dd = ft.Dropdown(label="카드 속 사진", width=300, dense=True, value="auto",
                         options=[ft.DropdownOption(key=k, text=v) for k, v in photo_layout.PHOTO_FITS.items()])
    look_note = ft.Text("", size=fs(10, scale), color=BRAND_COLORS["text_muted"])

    def show_look_note() -> None:
        """고른 표지·사진 모양에서 알아야 할 점 한 줄."""
        on = photo_layout.supported(design_dd.value or design_templates.DEFAULT_ID)
        cover_dd.disabled = fit_dd.disabled = not on
        notes = []
        if not on:
            notes.append("표지 모양·카드 속 사진 크기는 온자람 디자인에서만 고를 수 있습니다.")
        else:
            if cover_dd.value == "quote":
                notes.append("⚠️ 따옴표가 붙으면 실제 내담자의 말처럼 보일 수 있습니다. 누구나 느낄 법한 보편적인 문장만 쓰세요.")
            elif cover_dd.value == "type":
                notes.append("'큰 글자만' 표지에는 사진이 보이지 않습니다. 이미 넣은 표지 사진은 상담 안내 카드와 쇼츠에 쓰입니다.")
            elif cover_dd.value == "auto" and S["sb"] is not None and S["sb"].brand_elements.cover_style:
                notes.append(f"이 글의 표지: {photo_layout.COVER_STYLES.get(S['sb'].brand_elements.cover_style, '')}")
            if fit_dd.value == "fill":
                notes.append("⚠️ 내 사진도 화면에 꽉 채워 가장자리가 잘립니다. 사람 얼굴이 잘리지 않았는지 확인하세요.")
        look_note.value = " ".join(notes)

    def on_look(e: ft.Event | None = None) -> None:
        """표지 모양·사진 크기를 이미 만든 카드에도 저장한다(그림은 '다시 그리기'로)."""
        sb = S["sb"]
        if sb is not None:
            el = sb.brand_elements
            if el.cover_choice != cover_dd.value or not el.cover_style:
                el.cover_choice = cover_dd.value
                el.cover_style = outputs.cover_style(S["cid"], cover_dd.value, [a for a in sb.assets if a.source == "user"], sb.design_id)
            el.photo_fit = fit_dd.value
            save_storyboard(S["cid"], sb)
            draw_left()
            _u(left_box)
        refresh_photo_note()
        for c in (look_note, photo_note):
            _u(c)

    cover_dd.on_select = fit_dd.on_select = on_look
    type_hint = ft.Text("", size=fs(11, scale), color=BRAND_COLORS["text_muted"])
    mode_dd = ft.Dropdown(label="이미지", width=330, dense=True, value="own_first",
                          options=[ft.DropdownOption(key=k, text=v) for k, v in images.IMAGE_MODES.items()])
    ai_switch = ft.Switch(label="AI로 카드 기획 (끄면 AI 호출 없이 문장을 나눠 담습니다)", value=outputs.has_ai_planner())
    source_field = ft.TextField(label="카드로 만들 원고 (비우면 블로그 본문, 없으면 메모)", multiline=True, min_lines=3, max_lines=8)
    photo_note = ft.Text("", size=fs(11, scale), color=BRAND_COLORS["text_muted"])
    note = ft.Text("", size=fs(11, scale), color=BRAND_COLORS["text_muted"])

    def follows_aspect() -> bool:
        return design_templates.get(design_dd.value or design_templates.DEFAULT_ID).layout in ("tri", "ed", "rp")

    preset_row = ft.Row(spacing=8, wrap=True)

    def _preset_colors(d) -> tuple[str, str, str]:
        cols = dict(d.colors or {})
        if palette_dd.value and palette_dd.value in design_templates.BRAND_PALETTES:
            cols = dict(design_templates.BRAND_PALETTES[palette_dd.value]["colors"])
        bg = cols.get("dark_bg") if d.variant == "dark" else cols.get("background", "#FAF8F5")
        pri = cols.get("primary", "#35593F")
        acc = cols.get("accent", "#E07A5F")
        return bg or "#FAF8F5", pri, acc

    def render_presets() -> None:
        cur = design_dd.value or design_templates.DEFAULT_ID
        cards: list[ft.Control] = []
        for d in design_templates.choices(keep=[cur]):
            if design_templates.is_legacy(d):
                continue
            selected = d.id == cur
            bg, pri, acc = _preset_colors(d)
            short_name = d.name.replace("온자람 ", "").replace(" (공감·회복)", "").replace(" (전문·신뢰)", "")
            swatches = ft.Row([
                ft.Container(width=12, height=12, border_radius=6, bgcolor=bg, border=ft.Border.all(1, SURFACE["border_strong"])),
                ft.Container(width=12, height=12, border_radius=6, bgcolor=pri),
                ft.Container(width=12, height=12, border_radius=6, bgcolor=acc),
            ], spacing=4)
            cards.append(
                ft.Container(
                    content=ft.Column([
                        ft.Row([swatches], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                        ft.Text(short_name, size=fs(11, scale),
                                font_family=FONT_SEMIBOLD if selected else FONT_MEDIUM,
                                color=BRAND_COLORS["primary_dark"] if selected else BRAND_COLORS["text"],
                                max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ], spacing=5, tight=True),
                    width=168,
                    padding=8,
                    border_radius=10,
                    bgcolor="#F3F8F4" if selected else SURFACE["card"],
                    border=ft.Border.all(2 if selected else 1, BRAND_COLORS["primary"] if selected else SURFACE["border"]),
                    ink=True,
                    tooltip=d.description,
                    on_click=lambda e, did=d.id: _pick_preset(did),
                )
            )
        preset_row.controls = cards

    def _pick_preset(did: str) -> None:
        design_dd.value = did
        _u(design_dd)
        render_presets()
        _u(preset_row)
        refresh_photo_note()

    def refresh_photo_note() -> None:
        """사진을 올렸는데 카드에 안 들어가는 이유(디자인·종류별 사진 칸 수)를 미리 알려 준다."""
        have = len(_assets_of(S.get("campaign") or {}))
        if not have:
            photo_note.value = "올린 사진 없음 (블로그 글과 같이 씁니다)"
        else:
            pack = packs.get(outputs.ONE_CARD_TYPE if count_dd.value == "1" else type_dd.value) or {}
            n = int(count_dd.value or 0) or None
            seq = (card_types.free_sequence(pack, n) if (pack and n) else card_types.expand_sequence(pack, None)) if pack else []
            design = design_templates.get(design_templates.with_palette(design_dd.value, palette_dd.value) or design_templates.DEFAULT_ID)
            no_cover = cover_dd.value == "type" and photo_layout.supported(design.id)      # '큰 글자만' 표지에는 사진 칸이 없다
            slots = sum(1 for s in seq if s["archetype"] in images.PHOTO_TYPES and design.uses_photo(s["archetype"])
                        and not (no_cover and s["archetype"] == "cover"))
            cp = S.get("campaign") or {}
            photo_note.value = (f"쓸 수 있는 사진 {have}장(블로그 {len(cp.get('storage_file_paths') or [])} + 카드 전용 {len(cp.get('card_photo_paths') or [])}) "
                                f"· 이 설정에서 사진이 들어가는 카드 {slots}장")
            if have > slots:
                photo_note.value += " — 나머지 사진은 ② 다듬기에서 카드마다 고르거나, 카드 장수를 늘려 보세요"
        extras = blog_only_extras(S.get("campaign") or {})
        extras_box.visible = bool(extras)
        extras_text.value = (f"⚠️ 블로그 사진 목록에 본문에 쓰이지 않은 사진이 {len(extras)}장 있습니다. 네이버 게시 때 글 맨 뒤에 붙을 수 있어요. "
                             "카드를 위해 올린 사진이라면 카드 전용으로 옮기세요.") if extras else ""
        extras_box.data = extras
        show_look_note()
        aspect_dd.disabled = not follows_aspect()
        aspect_note.value = "" if follows_aspect() else "카드 크기는 온자람 디자인·3단 디자인에서만 바꿀 수 있습니다(지금 디자인은 4:5로 그립니다)."
        render_presets()
        for c in (photo_note, look_note, cover_dd, fit_dd, aspect_dd, aspect_note, extras_box, preset_row):
            _u(c)

    def sync_type() -> None:
        pack = packs.get(type_dd.value)
        if pack:
            if not design_dd.value or S["sb"] is None:
                design_dd.value = pack.get("layout_default") or design_dd.value
            type_hint.value = f"{pack.get('desc', '')} — {pack.get('fit', '')}"
        # 이전 디자인은 설정에서 켰을 때만 목록에 — 이미 그 디자인으로 만든 글을 열었으면 그 디자인은 남긴다.
        design_dd.options = [ft.DropdownOption(key=d.id, text=d.name)
                             for d in design_templates.choices(keep=[design_dd.value])]
        sync_count()
        for c in (design_dd, type_hint, type_dd, count_dd):
            _u(c)
        refresh_photo_note()

    def sync_count() -> None:
        """장수 선택지: 1장(한 장 카드) + 이 종류가 허용하는 범위. 이미 만든 카드가 있으면 그 장수를 고른 채로 둡니다."""
        pack = packs.get(type_dd.value) or {}
        keys = [str(n) for n in range(1, card_types.MAX_FREE_COUNT + 1)]      # 어떤 종류든 1~8장
        count_dd.options = [ft.DropdownOption(key=k, text="1장 (한 장 카드)" if k == "1" else f"{k}장") for k in keys]
        if count_dd.value not in keys:
            count_dd.value = str(card_types.default_count(pack) if pack else 5)

    def on_type_change(e: ft.Event) -> None:
        pack = packs.get(type_dd.value) or {}
        design_dd.value = pack.get("layout_default") or design_dd.value
        sync_type()

    type_dd.on_select = on_type_change
    for dd in (design_dd, palette_dd, count_dd):
        dd.on_select = lambda e: refresh_photo_note()

    def on_preview(e: ft.Event) -> None:
        """미리보기: 이 글의 원고·사진으로(없으면 샘플로) 고른 디자인을 모두 그리고, 다른 디자인과 나란히 비교한다.
        AI를 부르지 않는 규칙 기반 기획이라 비용이 없고, 글의 카드는 바꾸지 않는다."""
        pack_id = outputs.ONE_CARD_TYPE if count_dd.value == "1" else type_dd.value
        pack = packs.get(pack_id)
        if not pack:
            return
        chosen = design_templates.with_palette(design_dd.value, palette_dd.value)
        aspect = aspect_dd.value if follows_aspect() else "4:5"
        say("⏳ 미리보기를 그리는 중…")

        def _work() -> None:
            mine: list[tuple[str, str]] = []
            others: list[tuple] = []
            own = False
            try:
                clear_content_previews()
                campaign = S.get("campaign") or {}
                n = int(count_dd.value or 0) or None
                sb = (preview_storyboard(campaign, pack_id, n, (source_field.value or "").strip() or None)
                      if campaign else None)
                if sb is not None:
                    own = True
                    sb.brand_elements.logo = logo_dd.value
                    sb.brand_elements.cover_style = outputs.cover_style(S["cid"], cover_dd.value, sb.assets, chosen)
                    sb.brand_elements.photo_fit = fit_dd.value
                    images.apply_mode(sb)          # 표지 모양에 따라 사진 칸이 달라진다
                    mine = list(zip([c.slide_type for c in sb.card_slides], render_preview_cards(sb, chosen, aspect)))
                    idx = compare_indexes(sb)
                    for d in design_templates.choices():
                        if design_templates.is_legacy(d) or d.id == design_dd.value:
                            continue
                        did = design_templates.with_palette(d.id, palette_dd.value)
                        others.append((d, render_preview_cards(sb, did, aspect, idx, tag="cmp")))
                else:
                    mine = preview.render_type_preview(pack, chosen, aspect)
            except Exception as exc:  # noqa: BLE001
                say(f"❌ 미리보기를 만들지 못했습니다: {exc}", ok=False)
                return
            say("")
            ratio = CARD_ASPECTS.get(aspect, 1350) / 1080

            def card_img(path: str, w: int) -> ft.Control:
                return ft.Image(src=_src(path, w * 2), width=w, height=int(w * ratio), fit=ft.BoxFit.CONTAIN, border_radius=6)

            def choose(did: str, name: str) -> None:
                page.pop_dialog()
                _pick_preset(did)
                say(f"✅ 디자인을 '{name}'(으)로 바꿨습니다. [카드 만들기]를 누르면 이 디자인으로 그립니다.")

            note = ("이 글의 내용과 올린 사진으로 그린 미리보기입니다. AI 없이 규칙으로 나눈 것이라 [카드 만들기] 결과와 문장은 다를 수 있습니다(비용 없음)."
                    if own else "아직 메모·본문이 없어 샘플 문구와 가짜 사진으로 그린 예시입니다.")
            body: list[ft.Control] = [
                ft.Text(note, size=fs(11, scale), color=BRAND_COLORS["text_muted"]),
                ft.Row([ft.Column([card_img(path, 240), ft.Text(f"{i}. {preview.archetype_name(arche)}", size=fs(10, scale))],
                                  spacing=2, horizontal_alignment=ft.CrossAxisAlignment.CENTER)
                        for i, (arche, path) in enumerate(mine, 1)], scroll=ft.ScrollMode.AUTO, spacing=12),
            ]
            if others:
                body.append(ft.Divider())
                body.append(ft.Text("다른 디자인과 비교 (같은 내용 · 대표 카드 3장)", size=fs(13, scale), font_family=FONT_SEMIBOLD))
                for d, paths in others:
                    short = d.name.replace("온자람 ", "")
                    body.append(ft.Row([
                        ft.Column([ft.Text(short, size=fs(12, scale), font_family=FONT_SEMIBOLD, width=170),
                                   ft.Text(d.description or "", size=fs(10, scale), color=BRAND_COLORS["text_muted"], width=170,
                                           max_lines=3, overflow=ft.TextOverflow.ELLIPSIS),
                                   ft.OutlinedButton("이 디자인으로", on_click=lambda e, did=d.id, nm=short: choose(did, nm))],
                                  spacing=6, width=180),
                        *[card_img(p_, 150) for p_ in paths],
                    ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.START))
            page.show_dialog(ft.AlertDialog(
                title=ft.Text(f"미리보기 — {pack['name']} · {design_templates.get(chosen).name}"),
                content=ft.Container(width=900, height=min(760, 420 + 260 * min(2, len(others))) if others else None,
                                     content=ft.Column(body, tight=True, spacing=10, scroll=ft.ScrollMode.AUTO)),
                actions=[ft.TextButton("닫기", on_click=lambda e: page.pop_dialog())],
            ))

        page.run_thread(_work)

    async def on_pick_photos(e: ft.Event) -> None:
        files = await ft.FilePicker().pick_files(
            allow_multiple=True, with_data=True, file_type=ft.FilePickerFileType.CUSTOM,
            allowed_extensions=["jpg", "jpeg", "png", "webp"],
        )
        if not files:
            return
        # 카드 전용 사진으로 저장한다 — 블로그 사진 목록에 넣으면 네이버 게시 때 글 뒤에 붙는다.
        current = repo.get_campaign(S["cid"]) or {}
        paths = list(current.get("card_photo_paths") or [])
        blog = set(current.get("storage_file_paths") or [])
        for f in files:
            if f.bytes:
                rel = storage.save_upload(f.bytes, f.name)
                if rel not in paths and rel not in blog:
                    paths.append(rel)
        repo.update_campaign(S["cid"], card_photo_paths=paths)
        reload_state()
        msg = f"✅ 카드용 사진을 올렸습니다(블로그 글에는 들어가지 않습니다). 카드에 쓸 수 있는 사진은 모두 {len(_assets_of(S['campaign']))}장입니다."
        if S["sb"] is not None:
            def user_placed(sb) -> int:
                return sum(1 for c in sb.card_slides if (sb.asset(c.asset_id) is not None and sb.asset(c.asset_id).source == "user"))
            before = user_placed(S["sb"])
            images.apply_mode(S["sb"])
            save_storyboard(S["cid"], S["sb"])
            added = user_placed(S["sb"]) - before
            msg += (f" 빈 사진 칸 {added}곳에 넣었습니다. [지금 다시 그리기]나 [모두 다시 그리기]로 반영하세요." if added else
                    " 카드의 사진 칸이 이미 채워져 있거나 이 디자인에는 더 넣을 칸이 없어 카드에는 넣지 못했습니다 — "
                    "② 다듬기의 '사진'에서 카드마다 고르세요.")
        draw()
        say(msg)

    def on_pick_from_vault(e: ft.Event) -> None:
        def _apply(items: list[dict]) -> None:
            current = repo.get_campaign(S["cid"]) or {}
            paths = list(current.get("card_photo_paths") or [])
            blog = set(current.get("storage_file_paths") or [])
            added = 0
            for it in items:
                rel = it.get("rel_path") or ""
                if rel and rel not in paths and rel not in blog:
                    paths.append(rel)
                    repo.increment_asset_usage(rel)
                    added += 1
            repo.update_campaign(S["cid"], card_photo_paths=paths)
            reload_state()
            if S["sb"] is not None:
                images.apply_mode(S["sb"])
                save_storyboard(S["cid"], S["sb"])
            draw()
            say(f"✅ 보관함에서 사진 {added}장을 불러와 카드에 연결했습니다." if added else "이미 이 글에 연결된 사진입니다.")

        open_vault_picker(page, state, multi=True, title="이미지 보관함에서 카드 사진 고르기", on_pick=_apply,
                          campaign_id=S["cid"])

    VIDEO_NOTICE = ("동영상은 쇼츠의 사진 칸에 들어갑니다(원래 소리는 쓰지 않고 내레이션만 나옵니다).\n\n"
                    "올리기 전에 확인하세요.\n"
                    "· 내담자가 나오거나 내담자를 알아볼 수 있는 영상은 쓰지 않습니다.\n"
                    "· 얼굴·이름표·차량 번호판이 보이는 사람에게 게시 동의를 받았습니다.\n"
                    f"· 한 편은 {storage.MAX_VIDEO_MB}MB까지 올릴 수 있습니다.")

    async def pick_videos() -> None:
        prog = video_upload.UploadProgress(page, "쇼츠용 동영상 올리기")
        try:
            picked = await video_upload.pick_videos(page, prog)
            if not picked:
                return
            saved, problems = await asyncio.to_thread(video_upload.save_all, picked, prog)
            added = 0
            if saved:
                prog.set("동영상 길이를 읽는 중…", None)
                current = repo.get_campaign(S["cid"]) or {}
                paths = list(current.get("card_photo_paths") or [])
                for rel in saved:
                    if rel not in paths:
                        paths.append(rel)
                        added += 1
                if added:
                    repo.update_campaign(S["cid"], card_photo_paths=paths)
                    await asyncio.to_thread(reload_state)          # 영상 길이(ffprobe)를 읽으므로 화면 스레드 밖에서
                    if S["sb"] is not None:
                        save_storyboard(S["cid"], S["sb"])
        finally:
            prog.close()
        draw()
        msg = (f"✅ 동영상 {added}편을 올렸습니다. ③ 쇼츠의 대본에서 장면마다 고르거나 [올린 동영상을 장면에 이어 넣기]를 누르세요."
               if added else "새로 올린 동영상이 없습니다(이미 올린 영상이면 다시 넣지 않습니다).")
        say(msg + "".join(f"\n⚠️ {p}" for p in problems), ok=bool(added) and not problems)

    def on_pick_videos(e: ft.Event) -> None:
        confirm(page, "쇼츠용 동영상 올리기", VIDEO_NOTICE, lambda: page.run_task(pick_videos), ok_label="확인하고 올리기", danger=False)

    def offer_ai_fill() -> None:
        """3단 카드의 가운데는 사진 칸입니다. 비어 있는 사진 칸이 있으면 바로 채울 방법을 묻습니다(AI는 비용 확인 후에만)."""
        sb = S["sb"]
        if sb is None:
            return
        empty = images.ai_targets(sb)
        if not empty:
            return
        est = images.estimate(sb)
        body = [ft.Text(f"사진을 넣을 칸이 {len(empty)}개 비어 있어 지금은 글씨만 보입니다. 가운데에 사진이 들어가게 할까요?")]
        actions = [ft.TextButton("나중에", on_click=lambda e: page.pop_dialog())]
        if est["model"] is not None:
            look_dd = image_look.dropdown()
            body += [ft.Text(images.describe_estimate(est) + "\n장당 10~30초 걸립니다."), look_dd,
                     ft.Text(image_look.NOTE + " 한 묶음의 카드는 같은 스타일로 맞춥니다.", size=fs(11, scale), color=BRAND_COLORS["text_muted"])]

            def go(e: ft.Event) -> None:
                look = image_look.take(look_dd)
                page.pop_dialog()
                run_job("AI 이미지를 만드는 중입니다", lambda progress: ai_job(progress, None, look))
            actions.append(ft.FilledButton(f"AI 이미지 {est['count']}장으로 채우기", on_click=go))
        else:
            body.append(ft.Text("AI 이미지를 쓰려면 ⚙️ 설정 → 🤖 AI 연결·모델에서 'AI 이미지 생성 모델'을 지정하세요. 또는 [사진 올리기]로 내 사진을 넣으세요.",
                                size=fs(11, scale), color=BRAND_COLORS["text_muted"]))
        page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text("가운데 사진 칸이 비어 있어요"),
                                        content=ft.Column(body, tight=True, spacing=8, width=480), actions=actions))

    def make_cards(e: ft.Event | None = None) -> None:
        def job(progress) -> str:
            progress("카드를 기획하는 중…")
            one = count_dd.value == "1"
            sb, report = outputs.plan_for_campaign(
                S["cid"], type_id=outputs.ONE_CARD_TYPE if one else type_dd.value,
                design_id=design_templates.with_palette(design_dd.value, palette_dd.value),
                aspect=aspect_dd.value if follows_aspect() else "4:5",
                use_ai=ai_switch.value, image_mode=mode_dd.value, source=source_field.value or None,
                count=None if one else int(count_dd.value or 0) or None, logo=logo_dd.value,
                cover=cover_dd.value, photo_fit=fit_dd.value,
            )
            progress("카드를 그리는 중…")
            paths = render_storyboard(S["cid"], sb)
            warn = list(report.get("warnings") or [])
            mine = [a for a in sb.assets if a.source == "user"]
            placed = sum(1 for c in sb.card_slides if (sb.asset(c.asset_id) is not None and sb.asset(c.asset_id).source == "user"))
            photo_msg = ""
            if len(mine) > placed and (sb.image_mode != "ai_first"):
                photo_msg = (f"\n📷 올린 사진 {len(mine)}장 중 {placed}장을 넣었습니다 — 이 디자인·카드 종류에서 사진이 들어가는 카드가 "
                             f"{len(images.photo_slot_indexes(sb))}장뿐입니다. 나머지 사진은 ② 다듬기의 '사진'에서 카드마다 골라 넣거나, "
                             "카드 장수를 늘려 보세요.")
            return f"✅ 카드 {len(paths)}장을 만들었습니다. 왼쪽에서 확인하고, 고칠 곳은 아래 ② 다듬기에서 고치세요." + \
                   (f" (⚠️ {len(warn)}건 확인 필요)" if warn else "") + photo_msg + clip_note(S["cid"])

        if S["sb"] is not None:
            def go(ev: ft.Event) -> None:
                page.pop_dialog()
                run_job("카드를 만드는 중입니다", job, after=offer_ai_fill)

            page.show_dialog(ft.AlertDialog(
                modal=True, title=ft.Text("카드를 새로 만들까요?"),
                content=ft.Text("지금 카드에서 고친 내용과 쇼츠 대본이 새로 만든 카드로 바뀝니다."),
                actions=[ft.TextButton("취소", on_click=lambda e: page.pop_dialog()), ft.FilledButton("새로 만들기", on_click=go)],
            ))
        else:
            run_job("카드를 만드는 중입니다", job, after=offer_ai_fill)

    make_button = ft.FilledButton("카드 만들기", icon=ft.Icons.AUTO_AWESOME, on_click=make_cards, height=44)
    section_a = _section("카드 만들기", "①",
                         ft.Text("디자인 스타일 빠른 선택", size=fs(11, scale), font_family=FONT_SEMIBOLD, color=BRAND_COLORS["text_muted"]),
                         preset_row,
                         ft.Row([type_dd, design_dd, palette_dd, aspect_dd, logo_dd, ft.OutlinedButton("미리보기·디자인 비교", icon=ft.Icons.IMAGE_OUTLINED, on_click=on_preview)],
                                spacing=8, wrap=True), aspect_note,
                         ft.Row([cover_dd, fit_dd], spacing=8, wrap=True), look_note,
                         type_hint, extras_box, ft.Row([count_dd, ft.OutlinedButton("카드용 사진 올리기", icon=ft.Icons.ADD_PHOTO_ALTERNATE, on_click=on_pick_photos),
                                                         ft.OutlinedButton("보관함에서 고르기", icon=ft.Icons.COLLECTIONS_OUTLINED, on_click=on_pick_from_vault),
                                                         ft.OutlinedButton("쇼츠용 동영상 올리기", icon=ft.Icons.VIDEO_CALL, on_click=on_pick_videos),
                                            photo_note], spacing=10, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                         *collapsible("고급 설정 (이미지 모드 · AI 기획 · 원고 직접 넣기)", ft.Column([mode_dd, ai_switch, source_field], spacing=8)),
                         make_button, note)

    # ------------------------------------------------------------------ 왼쪽: 큰 미리보기
    def select(i: int) -> None:
        apply_edits(save_only=True)
        S["idx"] = i
        if S["sb"] is not None and S["tab"] == "plan":
            S["tab"] = "edit"
        draw()

    def draw_left() -> None:
        sb, paths = S["sb"], S["paths"]
        if sb is None:
            left_box.content = ft.Container(
                width=400, height=500, bgcolor="#F3F1EC", border_radius=12, alignment=ft.Alignment.CENTER,
                content=ft.Text("오른쪽 ①에서 [카드 만들기]를 누르면\n여기에 카드가 크게 보입니다.", text_align=ft.TextAlign.CENTER,
                                color=BRAND_COLORS["text_muted"], size=fs(12, scale)))
            return
        if S["tab"] == "shorts" and shorts_native(sb):       # ③ 탭에서는 같은 자리에 쇼츠 화면을 보여 준다
            left_box.content = shorts_panel.view
            shorts_panel.open(sb, paths)
            return
        shorts_panel.stop()
        n, i = len(sb.card_slides), S["idx"]
        stale = set(stale_cards(sb))
        banner: list[ft.Control] = []
        if stale and paths:
            banner = [ft.Container(
                content=ft.Row([ft.Text(f"⚠️ 그린 뒤 바뀐 카드가 {len(stale)}장 있습니다(글·디자인 색·로고·연락처) — 그림이 옛 모습입니다.",
                                        size=fs(11, scale), color="#8A6D3B", expand=True),
                                ft.FilledButton("모두 다시 그리기", on_click=lambda e: redraw_all())], spacing=8),
                bgcolor="#FFF6E5", padding=8, border_radius=8)]
        big: ft.Control
        if paths and os.path.exists(paths[i]):
            big = ft.Image(src=_src(paths[i], 800), width=400, height=min(640, int(400 * CARD_ASPECTS.get(sb.aspect, 1350) / 1080)),
                           fit=ft.BoxFit.CONTAIN, border_radius=10)
        else:
            big = ft.Container(width=400, height=500, bgcolor="#F3F1EC", border_radius=12, alignment=ft.Alignment.CENTER,
                               content=ft.Text("아직 그리지 않았습니다.\n② 다듬기의 [지금 다시 그리기]를 누르세요.", text_align=ft.TextAlign.CENTER))
        if S["phone"] and paths and os.path.exists(paths[i]):
            big = phone_frame(paths[i], CARD_ASPECTS.get(sb.aspect, 1350) / 1080)
        phone_sw = ft.Switch(label="📱 실제 휴대폰 크기로 보기", value=S["phone"], scale=0.9,
                             on_change=lambda e: (S.__setitem__("phone", bool(e.control.value)), draw_left(), _u(left_box)))
        # 작은 그림은 한 줄에 모두 들어가게 크기를 맞춘다(카드 최대 8장 — 옆으로 넘기거나 줄을 바꾸면 아래 저장 버튼이 밀려 안 보임).
        count = len(paths) if paths else n
        tw = max(36, min(70, (404 - (count - 1) * 6) // max(1, count) - 6))
        th = int(tw * 88 / 70)

        def thumb(k: int, p: str) -> ft.Control:
            img = (ft.Image(src=_src(p, 160), width=tw, height=th, fit=ft.BoxFit.CONTAIN, border_radius=4) if p and os.path.exists(p)
                   else ft.Container(width=tw, height=th, bgcolor="#F3F1EC", border_radius=4))
            border_color = BRAND_COLORS["primary"] if k == i else ("#E0A030" if k in stale else SURFACE["border"])
            frame = ft.Container(
                content=img,
                border=ft.Border.all(2 if (k == i or k in stale) else 1, border_color),
                border_radius=6,
                padding=1,
            )
            label_txt = f"{k + 1:02d}" + (" *" if k in stale else "")
            caption = ft.Text(
                label_txt,
                size=fs(10, scale),
                font_family=FONT_BOLD if k == i else FONT_MEDIUM,
                color=BRAND_COLORS["primary_dark"] if k == i else ("#B25E09" if k in stale else BRAND_COLORS["text_muted"]),
            )
            return ft.GestureDetector(
                on_tap=lambda e, k=k: select(k),
                mouse_cursor=ft.MouseCursor.CLICK,
                content=ft.Column(
                    [frame, caption],
                    spacing=3,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    tight=True,
                ),
                tooltip=f"{k + 1}번 · {preview.archetype_name(sb.card_slides[k].slide_type)}" if k < n else None,
            )

        thumbs = ft.Row([thumb(k, p) for k, p in enumerate(paths or [""] * n)], spacing=6, width=404)
        save_row: list[ft.Control] = []
        if paths:
            folder = os.path.dirname(paths[0])

            async def on_copy(e: ft.Event) -> None:
                if is_web(page):    # 브라우저에서는 폴더를 고를 수 없으므로 zip 한 파일로 내려받는다
                    name, _how = await save_bytes(page, zip_files(paths), f"{S['cid'][:6]}_cards.zip",
                                                  None, "카드 이미지 저장")
                    say(f"✅ 카드 {len(paths)}장을 zip으로 내려받았습니다(브라우저 다운로드 폴더).")
                    return
                dest = await ft.FilePicker().get_directory_path(dialog_title="카드 이미지를 저장할 폴더")
                if not dest:
                    return
                try:
                    for p_ in paths:
                        shutil.copy2(p_, os.path.join(dest, f"{S['cid'][:6]}_{os.path.basename(p_)}"))
                    say(f"✅ 카드 {len(paths)}장을 {dest} 에 저장했습니다.")
                except OSError as exc:
                    say(f"❌ 저장하지 못했습니다: {exc}", ok=False)

            save_row = [ft.Row([ft.FilledButton("폴더 열기", icon=ft.Icons.FOLDER_OPEN, on_click=lambda e: open_folder(folder)),
                                ft.OutlinedButton("다른 곳에 저장…", icon=ft.Icons.DOWNLOAD, on_click=on_copy)], spacing=8, wrap=True),
                        ft.Text(f"PNG {len(paths)}장 · {folder}", size=fs(10, scale), color=BRAND_COLORS["text_muted"], selectable=True)]
        left_box.content = ft.Column([
            *banner,
            *([phone_sw] if paths else []),
            big,
            ft.Row([ft.IconButton(ft.Icons.CHEVRON_LEFT, on_click=lambda e: select(max(0, i - 1)), disabled=i == 0),
                    ft.Text(f"{i + 1} / {n} · {preview.archetype_name(sb.card_slides[i].slide_type)}", size=fs(12, scale)),
                    ft.IconButton(ft.Icons.CHEVRON_RIGHT, on_click=lambda e: select(min(n - 1, i + 1)), disabled=i >= n - 1)],
                   alignment=ft.MainAxisAlignment.CENTER),
            thumbs, *save_row,
        ], spacing=8, width=410, scroll=ft.ScrollMode.AUTO)      # 창이 낮아도 아래 저장 버튼까지 내려 볼 수 있게

    def phone_frame(path: str, ratio: float) -> ft.Control:
        """휴대폰 피드에서 보이는 크기에 가깝게(폭 약 270px) 휴대폰 틀 안에 카드를 보여 준다 — 작은 글자가 읽히는지 확인용."""
        w = 270
        brand = (repo.get_brand_kit((S.get("campaign") or {}).get("brand_kit_id")) or {}).get("brand_name") or ""
        muted = BRAND_COLORS["text_muted"]
        screen = ft.Column([
            ft.Row([ft.Text("9:41", size=10, font_family=FONT_SEMIBOLD), ft.Text("▮▮▮ ◔", size=9, color=muted)],
                   alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
            ft.Row([ft.Container(width=24, height=24, border_radius=12, bgcolor=BRAND_COLORS["primary"]),
                    ft.Text(brand.replace("주식회사 ", ""), size=11, font_family=FONT_SEMIBOLD, expand=True),
                    ft.Text("•••", size=11, color=muted)], spacing=6),
            ft.Image(src=_src(path, w * 2), width=w, height=int(w * ratio), fit=ft.BoxFit.CONTAIN),
            ft.Row([ft.Icon(ft.Icons.FAVORITE_BORDER, size=18), ft.Icon(ft.Icons.CHAT_BUBBLE_OUTLINE, size=17),
                    ft.Icon(ft.Icons.SEND_OUTLINED, size=17)], spacing=10),
        ], spacing=6, tight=True)
        return ft.Column([
            ft.Container(content=ft.Container(content=screen, bgcolor="#FFFFFF", border_radius=22, padding=ft.Padding(0, 10, 0, 12)),
                         bgcolor="#1C1C1E", border_radius=34, padding=10, width=w + 20),
            ft.Text("휴대폰 피드에서 보이는 크기에 가깝습니다(화면 배율에 따라 조금 다름). 여기서 안 읽히는 글자는 줄이거나 키우세요.",
                    size=fs(10, scale), color=muted, width=400),
        ], spacing=6, horizontal_alignment=ft.CrossAxisAlignment.CENTER, width=404)

    # ------------------------------------------------------------------ 2단계: 다듬기
    edit_refs: dict = {}
    live = {"gen": 0}
    live_lock = threading.Lock()
    live_sw = ft.Switch(label="고치면 바로 다시 그리기", value=True, scale=0.9)

    def schedule_live(e: ft.Event | None = None) -> None:
        """② 다듬기 칸을 고치고 0.6초 쉬면 그 카드만 다시 그린다([적용]을 누르지 않아도 왼쪽 그림이 따라옴).
        카드 한 장은 0.1초 안팎이라 입력을 막지 않는다. 마지막 입력만 그리도록 세대 번호로 앞선 요청은 버린다."""
        if not live_sw.value or S["sb"] is None or not S["paths"]:
            return
        live["gen"] += 1
        gen = live["gen"]

        def _work() -> None:
            time.sleep(0.6)
            if gen != live["gen"]:
                return
            with live_lock:
                if gen != live["gen"] or not edit_refs:
                    return
                try:
                    apply_edits(save_only=True)
                    i = edit_refs["i"]
                    S["paths"] = render_one(S["cid"], S["sb"], i)
                except Exception as exc:  # noqa: BLE001
                    say(f"❌ 다시 그리지 못했습니다: {exc}", ok=False)
                    return
            draw_left()
            _u(left_box)
            note = clip_note(S["cid"], i)
            if note:
                say(note.strip(), ok=False)
            elif S.get("live_clip"):
                say("")                # 고쳐서 더 이상 잘리지 않으면 경고를 거둔다
            S["live_clip"] = bool(note)

        page.run_thread(_work)

    def apply_edits(save_only: bool = False) -> None:
        """지금 보이는 카드 칸의 값을 스토리보드에 넣고 저장합니다(다른 카드로 넘길 때도 잃지 않게)."""
        sb = S["sb"]
        if sb is None or not edit_refs:
            return
        slide = sb.card_slides[edit_refs["i"]]
        slide.lead_headline, slide.body_content, slide.takeaway = edit_refs["head"].value or "", edit_refs["text"].value or "", edit_refs["take"].value or ""
        if edit_refs.get("sv") is not None:
            slide.stat_value, slide.stat_label = edit_refs["sv"].value or "", edit_refs["sl"].value or ""
        tf = edit_refs.get("img_prompt")
        if tf is not None and (tf.value or "") != edit_refs.get("img_prompt_initial", ""):
            own = (tf.value or "").strip()
            if own:
                slide.image_prompt, slide.image_prompt_user = own, True
            elif slide.image_prompt_user:          # 직접 쓴 설명을 지우면 카드 내용으로 자동 설명
                slide.image_prompt, slide.image_prompt_user = "", False
            edit_refs["img_prompt_initial"] = tf.value or ""
        if edit_refs.get("promo") is not None:
            slide.promo_badge = (edit_refs["promo"].value or "").strip()
            slide.qr_caption = (edit_refs["qr_cap"].value or "").strip()
        dd = edit_refs.get("photo")
        if dd is not None and dd.value != edit_refs["photo_initial"]:     # 바꾼 칸만 '직접 고름'으로 굳힌다
            if dd.value == "none":
                slide.asset_id, slide.asset_locked = None, True
            elif dd.value:
                slide.asset_id, slide.asset_locked = dd.value, True
            else:
                slide.asset_id, slide.asset_locked = None, False
            edit_refs["photo_initial"] = dd.value
        save_storyboard(S["cid"], sb)

    def redraw_all() -> None:
        apply_edits()
        run_job("카드를 다시 그리는 중입니다",
                lambda progress: f"✅ 카드 {len(render_storyboard(S['cid'], S['sb']))}장을 다시 그렸습니다." + clip_note(S["cid"]))

    def on_request(instruction: str) -> None:
        """말로 카드 한 장 고치기: 글 모델이 바꿀 칸만 돌려주고, 그림 요청이면 새 장면 설명을 넣은 뒤 비용 확인으로 이어간다."""
        if not instruction.strip():
            say("고칠 내용을 입력하세요.", ok=False)
            return
        apply_edits()
        i = S["idx"]
        S["pending_image"] = None

        def job(progress) -> str:
            progress("요청을 카드에 반영하는 중…")
            r = card_edit.edit_card(S["sb"], i, instruction, S["campaign"].get("brand_kit_id"))
            save_storyboard(S["cid"], S["sb"])
            names = {"lead_headline": "제목", "body_content": "내용", "takeaway": "아래 한 줄", "image_prompt": "그림 장면",
                     "style": "모양(색·글자 크기)"}
            if not r["changed"]:
                return "ℹ️ 바뀐 내용이 없습니다. 요청을 더 구체적으로 써 보세요."
            msg = f"✅ {i + 1}번 카드의 {', '.join(names[c] for c in r['changed'])}을(를) 바꿨습니다."
            if r.get("style_scope") == "all":
                progress("모든 카드를 다시 그리는 중…")
                render_storyboard(S["cid"], S["sb"])
            elif any(c != "image_prompt" for c in r["changed"]):
                progress("카드를 다시 그리는 중…")
                render_one(S["cid"], S["sb"], i)
            if "style" in r["changed"]:
                msg += "\n글자는 칸에 들어가는 크기까지만 커집니다(넘치면 자동으로 줄어듭니다)."
            if r["image_changed"]:
                S["pending_image"] = i
                msg += " 새 그림은 아래 확인 창에서 만들 수 있습니다."
            return msg + "".join(f"\n⚠️ {w}" for w in r["warnings"]) + clip_note(S["cid"], None if r.get("style_scope") == "all" else i)

        run_job("요청을 처리하는 중입니다", job, after=lambda: S.get("pending_image") is not None and confirm_ai([S["pending_image"]], keep_scenes=True))

    def on_apply(e: ft.Event) -> None:
        apply_edits()
        i = S["idx"]
        run_job(f"{i + 1}번 카드를 다시 그리는 중", lambda progress: (render_one(S["cid"], S["sb"], i), f"✅ {i + 1}번 카드를 다시 그렸습니다." + clip_note(S["cid"], i))[1])

    def confirm_ai(only: list[int] | None, keep_scenes: bool = False) -> None:
        """`keep_scenes`: '말로 고치기'로 바꾼 그림 장면을 새로 기획하지 않고 그대로 그린다."""
        sb = S["sb"]
        est = images.estimate(sb, only)
        look_dd = image_look.dropdown()

        def go(e: ft.Event) -> None:
            look = image_look.take(look_dd)
            page.pop_dialog()
            apply_edits()
            run_job("AI 이미지를 만드는 중입니다", lambda progress: ai_job(progress, only, look, keep_scenes))

        page.show_dialog(ft.AlertDialog(
            modal=True, title=ft.Text("AI 이미지를 만들까요?"),
            content=ft.Column([
                ft.Text(images.describe_estimate(est) + "\n장당 10~30초 걸립니다. 실행하면 사용 기록에 남고 비용이 발생할 수 있습니다.\n"
                        "만든 뒤 카드 그림도 자동으로 다시 그립니다."),
                look_dd,
                ft.Text("요청하신 그림 장면을 그대로 그립니다." if keep_scenes else image_look.NOTE + " 한 묶음의 카드는 같은 스타일로 맞춥니다.",
                        size=fs(11, scale), color=BRAND_COLORS["text_muted"]),
            ], tight=True, spacing=8, width=480),
            actions=[ft.TextButton("취소", on_click=lambda e: page.pop_dialog()), ft.FilledButton("만들기", on_click=go)],
        ))

    def ai_job(progress, only, look=None, keep_scenes=False) -> str:
        sb = S["sb"]
        result = images.generate_missing(sb, os.path.join(EXPORTS_DIR, "cards", S["cid"], "assets"), progress=progress, only=only,
                                         look=look, keep_scenes=keep_scenes, source=outputs.source_text(S["campaign"]) or "")
        save_storyboard(S["cid"], sb)
        msg = f"✅ AI 이미지 {result['made']}장을 만들어 카드에 넣었습니다."
        if result["made"]:
            progress("카드를 다시 그리는 중…")
            paths = render_storyboard(S["cid"], sb)
            msg += f" 카드 {len(paths)}장을 다시 그렸습니다."
        if result["failed"]:
            msg += f" (실패 {len(result['failed'])}장: {result['failed'][0][1]})"
        return msg

    async def on_pick_qr(e: ft.Event) -> None:
        """QR 코드 이미지 한 장을 이 카드(마지막 안내)에 붙입니다. 이미지는 그대로(재압축 없이) 이 글의 카드 폴더에 PNG로 저장합니다."""
        files = await ft.FilePicker().pick_files(allow_multiple=False, with_data=True, file_type=ft.FilePickerFileType.CUSTOM,
                                                allowed_extensions=["png", "jpg", "jpeg", "webp"])
        if not files or not files[0].bytes:
            return
        try:
            import io
            import time
            from PIL import Image
            im = Image.open(io.BytesIO(files[0].bytes))
            im.load()
            folder = os.path.join(EXPORTS_DIR, "cards", S["cid"], "assets")
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, f"qr_{S['idx'] + 1}_{time.strftime('%H%M%S')}.png")
            im.save(path, "PNG")
        except Exception as exc:  # noqa: BLE001
            say(f"QR 이미지를 읽지 못했습니다: {exc}", ok=False)
            return
        apply_edits()
        S["sb"].card_slides[S["idx"]].qr_image = path
        save_storyboard(S["cid"], S["sb"])
        say("✅ QR 이미지를 붙였습니다. [지금 다시 그리기]를 누르면 카드에 그려집니다.")
        draw()

    def on_clear_qr(e: ft.Event) -> None:
        apply_edits()
        S["sb"].card_slides[S["idx"]].qr_image = ""
        save_storyboard(S["cid"], S["sb"])
        draw()

    def section_b() -> ft.Control:
        sb, i = S["sb"], S["idx"]
        slide = sb.card_slides[i]
        head = ft.TextField(label="제목 (*강조*로 감싸면 눈에 띕니다)", value=slide.lead_headline, dense=True)
        text = ft.TextField(label="내용 (줄바꿈으로 항목 구분)", value=slide.body_content, multiline=True, min_lines=2, max_lines=6, dense=True)
        take = ft.TextField(label="아래 한 줄", value=slide.takeaway, dense=True)
        for f in (head, text, take):
            f.on_change = schedule_live
        edit_refs.clear()
        edit_refs.update({"i": i, "head": head, "text": text, "take": take, "sv": None, "sl": None, "photo": None, "photo_initial": ""})
        extra: list[ft.Control] = []
        if slide.slide_type == "big_number":
            sv = ft.TextField(label="큰 숫자", value=slide.stat_value, width=160, dense=True)
            sl = ft.TextField(label="숫자 설명", value=slide.stat_label, expand=True, dense=True)
            sv.on_change = sl.on_change = schedule_live
            edit_refs.update({"sv": sv, "sl": sl})
            extra.append(ft.Row([sv, sl], spacing=8))
        if slide.slide_type not in ("big_number", "comparison_table", "event_info"):
            is_slot = i in set(images.photo_slot_indexes(sb))
            value = "none" if (slide.asset_locked and not slide.asset_id) else (slide.asset_id or "")
            dd = ft.Dropdown(label="사진", dense=True, width=330, value=value,
                             options=[ft.DropdownOption(key="", text="(자동)"), ft.DropdownOption(key="none", text="사진 없음 (글만)")]
                             + [ft.DropdownOption(key=a.id, text=_asset_label(a)) for a in sb.assets
                                if not (a.kind == "video" and a.source == "ai")])     # AI 표지 영상은 쇼츠 장면에서만
            dd.on_select = schedule_live
            edit_refs.update({"photo": dd, "photo_initial": value})
            cur = sb.asset(slide.asset_id)

            def on_replace_from_vault(e: ft.Event) -> None:
                def _pick_one(items: list[dict]) -> None:
                    if not items:
                        return
                    rel = items[0].get("rel_path") or ""
                    if not rel:
                        return
                    current = repo.get_campaign(S["cid"]) or {}
                    paths = list(current.get("card_photo_paths") or [])
                    blog = set(current.get("storage_file_paths") or [])
                    if rel not in paths and rel not in blog:
                        paths.append(rel)
                        repo.update_campaign(S["cid"], card_photo_paths=paths)
                    repo.increment_asset_usage(rel)
                    reload_state()
                    target_path = str(storage.abs_path(rel))
                    matched = next((a for a in S["sb"].assets if a.path == target_path), None)
                    if matched is not None:
                        S["sb"].card_slides[i].asset_id = matched.id
                        S["sb"].card_slides[i].asset_locked = True
                        save_storyboard(S["cid"], S["sb"])
                        run_job(f"{i + 1}번 카드를 다시 그리는 중",
                                lambda progress: (render_one(S["cid"], S["sb"], i), f"✅ {i + 1}번 카드 사진을 보관함 이미지로 바꿨습니다.")[1])

                open_vault_picker(page, state, multi=False, title=f"{i + 1}번 카드 사진 교체", on_pick=_pick_one,
                                  campaign_id=S["cid"])

            ai_btn = ft.OutlinedButton("AI 이미지 다시 만들기" if cur and cur.source == "ai" else "이 칸을 AI 이미지로", icon=ft.Icons.AUTO_AWESOME,
                                       on_click=lambda e: confirm_ai([i]), disabled=images.estimate(sb, [i])["model"] is None)
            vault_btn = ft.OutlinedButton("보관함에서 교체", icon=ft.Icons.COLLECTIONS_OUTLINED, on_click=on_replace_from_vault)
            extra.append(ft.Row([dd, vault_btn, ai_btn], spacing=8, wrap=True))
            img_tf = ft.TextField(
                label="AI 그림 장면 (직접 쓰기 · 선택)", value=slide.image_prompt if slide.image_prompt_user else "", dense=True,
                multiline=True, max_lines=3, hint_text=(slide.image_prompt or images.scene_of(sb, i))[:80],
                helper="비우면 카드 내용으로 자동 설명(장소·빛을 매번 다르게). 쓰면 쓴 그대로 그립니다 — 얼굴·글자 금지 규칙은 항상 붙습니다.",
                helper_max_lines=3)
            edit_refs.update({"img_prompt": img_tf, "img_prompt_initial": img_tf.value})
            extra.append(img_tf)
            if not is_slot:
                extra.append(ft.Text("이 카드는 보통 사진 없이 가운데에 목록·안내를 그립니다. 사진을 고르면 그 목록 대신 사진이 들어갑니다.",
                                     size=fs(10, scale), color=BRAND_COLORS["text_muted"]))
        if slide.slide_type == "call_to_action":
            promo = ft.TextField(label="할인·혜택 배지 (예: 청년 5회기 할인 — 비우면 배지 없음)", value=slide.promo_badge, dense=True)
            qr_cap = ft.TextField(label="QR 옆 안내 문구 (비우면 기본 문구)", value=slide.qr_caption, dense=True)
            promo.on_change = qr_cap.on_change = schedule_live
            edit_refs.update({"promo": promo, "qr_cap": qr_cap})
            qr_ok = bool(slide.qr_image and os.path.exists(slide.qr_image))
            qr_row = ft.Row([
                ft.OutlinedButton("QR 이미지 바꾸기" if qr_ok else "QR 이미지 올리기", icon=ft.Icons.QR_CODE_2, on_click=on_pick_qr),
                *([ft.TextButton("QR 지우기", on_click=on_clear_qr)] if qr_ok else []),
                ft.Text("QR 이미지가 붙어 있습니다" if qr_ok else "QR이 필요할 때 만들어서 올리세요(없으면 QR 없이 그립니다)",
                        size=fs(10, scale), color=BRAND_COLORS["text_muted"]),
            ], spacing=8, wrap=True)
            extra.extend([promo, qr_row, qr_cap])
            if design_templates.get(sb.design_id).layout not in ("oj", "ed", "rp"):
                extra.append(ft.Text("배지·QR은 온자람 디자인(에디토리얼·리포트)에서 그려집니다. 다른 디자인에서는 보이지 않습니다.",
                                     size=fs(10, scale), color=BRAND_COLORS["text_muted"]))
        req = ft.TextField(label="말로 고치기", helper="예: 제목을 더 짧게 / 이미지를 숲 느낌으로 / 배경을 연한 파란색으로 / 모든 카드 글자를 크게", multiline=True,
                           min_lines=1, max_lines=3, dense=True)
        req_btn = ft.FilledButton("요청 실행", icon=ft.Icons.AUTO_AWESOME, disabled=not outputs.has_ai_planner(),
                                  on_click=lambda e: on_request(req.value or ""))
        extra.append(ft.Column([req, ft.Row([req_btn, ft.Text("글 모델 1회 호출 · 이미지는 비용 확인 후에 만듭니다" if outputs.has_ai_planner()
                                                              else "AI 키와 글쓰기 모델이 있어야 합니다(설정)", size=fs(10, scale),
                                                              color=BRAND_COLORS["text_muted"])], spacing=8)], spacing=4))
        warns = [ft.Text(f"⚠️ {w}", size=fs(11, scale), color="#8A6D3B") for w in ((S.get("report") or {}).get("warnings") or sb.fact_check_log)]
        est = images.estimate(sb)
        bulk = ft.Row([ft.Text("🖼️ " + images.describe_estimate(est), size=fs(11, scale), expand=True),
                       *([ft.FilledButton(f"AI 이미지 {est['count']}장 한꺼번에", icon=ft.Icons.AUTO_AWESOME, on_click=lambda e: confirm_ai(None))]
                         if est["count"] and est["model"] else [])], spacing=8)
        return _section(f"{i + 1}번 카드 다듬기", "②", *warns, head, text, take, *extra,
                        ft.Row([ft.FilledButton("지금 다시 그리기", icon=ft.Icons.REFRESH, on_click=on_apply), live_sw,
                                ft.Text("켜 두면 고친 뒤 잠깐 쉬면 왼쪽 그림이 바뀝니다", size=fs(10, scale), color=BRAND_COLORS["text_muted"])],
                               spacing=8, wrap=True), ft.Divider(), bulk)

    # ------------------------------------------------------------------ 3단계: 쇼츠
    seconds_dd = ft.Dropdown(label="목표 길이", width=120, dense=True, value=str(outputs.default_shorts_seconds()),
                             options=[ft.DropdownOption(key=str(n), text=f"{n}초") for n in outputs.SHORTS_SECONDS])
    voice_dd = ft.Dropdown(label="목소리", width=300, dense=True, value="auto",
                           options=[ft.DropdownOption(key=v, text=l) for l, v in tts.VOICE_OPTIONS.items()])
    motion_dd = ft.Dropdown(label="사진 움직임", width=260, dense=True, value="dynamic",
                            options=[ft.DropdownOption(key=k, text=v) for k, v in MOTION_OPTIONS.items()])
    text_motion_dd = ft.Dropdown(label="글자 움직임", width=200, dense=True, value="slide",
                                 options=[ft.DropdownOption(key=k, text=v) for k, v in TEXT_MOTION_OPTIONS.items()])
    transition_dd = ft.Dropdown(label="장면 전환", width=220, dense=True, value="auto",
                                options=[ft.DropdownOption(key=k, text=v) for k, v in TRANSITION_OPTIONS.items()])
    short_ai = ft.Switch(label="AI로 내레이션 다듬기", value=outputs.has_ai_planner(),
                         tooltip="켜면 [카드에서 대본 만들기] 때 글쓰기 모델을 한 번 불러 카드 문장을 듣기 좋은 말투로 풀어 씁니다(카드에 없는 사실은 쓰지 않음). 글쓰기 모델이 없으면 꺼진 채로 시작합니다.")
    LAYOUT_NOTE = {
        "graphic": "글자가 화면을 가득 채우고, 목소리가 쉬는 곳에서 다음 문장으로 바뀝니다. 장면마다 배치가 달라집니다(사진 위 큰 글자 · 글자 속으로 보이는 사진 · "
                   "두 색으로 갈라지는 화면 · 흩어졌다 모이는 글자). 배치와 색의 순서는 최근에 만든 글과 겹치지 않게 앱이 고릅니다.",
        "typo": "카드처럼 제목·항목·요약을 한 화면에 모아 보여 주고, 사진은 크게 깝니다. 장면 시작에 차례로 나타난 뒤 멈춰서 읽을 수 있어 일정·비용·방법을 알리는 글에 좋습니다.",
        "band": "위 띠에 시리즈 이름과 제목, 가운데 영상 창, 아래 띠에 지금 읽는 문장(큰 자막)이 나옵니다. 올린 영상은 장면 순서대로 이어서 재생되고(없으면 사진이 확대·축소로 움직임), "
                "영상 전체가 보이도록 맞추고 양옆은 같은 영상을 흐리게 깝니다. 특정 장면만 다른 영상·사진을 쓰려면 아래 대본에서 고르세요. "
                "단계·체크·안내·숫자 장면은 아래 띠에 내용 패널이 음성에 맞춰 나타나고(자막은 생략), 비교표는 카드 모양입니다.",
        "full": "올린 영상(없으면 사진)을 화면 전체에 깔고 위에 시리즈 이름과 제목, 아래에 자막을 얹습니다. 단계·체크·안내·숫자 장면은 영상 위 반투명 패널로 나옵니다. 비교표는 카드 모양입니다.",
        "card": "예전 모양: 카드 디자인을 그대로 9:16으로 그리고 사진 칸 안에서만 사진·영상이 움직입니다. 목록 칸이 음성에 맞춰 하나씩 나타납니다.",
    }
    LAYOUT_LABELS = {"graphic": "타이포그래픽 (글자가 화면을 채움)", "typo": "카드형 (제목·항목·사진을 한눈에)",
                     "band": "영상 띠 (위 제목·가운데 동영상·아래 자막)", "full": "영상 전체 화면 (이전 모양)", "card": "카드 모양 (이전 모양)"}
    layout_dd = ft.Dropdown(label="쇼츠 모양", width=390, dense=True, value="graphic")
    layout_note = ft.Text("", size=fs(10, scale), color=BRAND_COLORS["text_muted"])
    kind_note = ft.Text("", size=fs(11, scale), color="#8A6D3B", visible=False)

    def recommended() -> tuple[str, str]:
        return shorts_script.recommend_layout(S["sb"], (S.get("campaign") or {}).get("post_type") or "")

    def layout_now() -> str:
        """이 글에서 고른 쇼츠 모양. 고르지 않았으면 글에 맞는 추천 모양."""
        sb = S["sb"]
        picked = sb.shorts_layout if sb is not None else ""
        return picked if picked in shorts_ed.VIDEO_LAYOUTS else recommended()[0]

    def layout_choices() -> list[str]:
        return shorts_preview.choices(S["sb"], keep=layout_now(), every=design_templates.show_legacy())

    def draw_layout() -> None:
        best, why = recommended()
        layout_dd.options = [ft.DropdownOption(key=k, text=LAYOUT_LABELS[k] + (" — 추천" if k == best else "")) for k in layout_choices()]
        layout_dd.value = layout_now()
        transition_dd.visible = not shorts_native(S["sb"]) or layout_now() not in shorts_preview.MAIN_LAYOUTS      # 두 모양은 저마다의 넘김이 있다
        layout_note.value = LAYOUT_NOTE[layout_now()] + (f"\n{why} {shorts_preview.LAYOUT_NAMES[best]}을 추천합니다. 모양은 언제든 바꿀 수 있고, 바꿔도 대본은 그대로입니다."
                                                         if best == layout_now() else f"\n이 글에는 {shorts_preview.LAYOUT_NAMES[best]}을 추천합니다({why}).")

    def draw_kind_note() -> None:
        """예전의 긴 대본이면 짧은 대본으로 다시 만들라고 알린다."""
        sb = S["sb"]
        kind_note.visible = sb is not None and shorts_native(sb) and shorts_script.is_long_script(sb)
        kind_note.value = "⚠️ 지금 대본은 예전의 긴 대본(1분 이상)입니다. [카드에서 대본 만들기]를 누르면 30~45초로 짧아집니다."
    speed_dd = ft.Dropdown(label="동영상 재생 속도", width=250, dense=True, value="auto",
                           options=[ft.DropdownOption(key="auto", text="자동 (짧으면 천천히)"), ft.DropdownOption(key="0.5", text="0.5배 (느리게)"),
                                    ft.DropdownOption(key="0.75", text="0.75배"), ft.DropdownOption(key="1", text="1배 (보통)"),
                                    ft.DropdownOption(key="1.5", text="1.5배"), ft.DropdownOption(key="2", text="2배 (빠르게)")])
    music_now = outputs.default_music()
    music_dd = ft.Dropdown(label="배경 음악", width=300, dense=True, value=music_now["track"],
                           options=[ft.DropdownOption(key="", text="음악 없음")] + [ft.DropdownOption(key=t["id"], text=bgm.label(t)) for t in bgm.tracks()],
                           tooltip="말하는 동안에는 음악이 자동으로 작아집니다. 음원 추가·기본값은 설정 → 📣 생성 채널.")
    music_vol_dd = ft.Dropdown(label="음악 크기", width=140, dense=True, value=music_now["volume"],
                               options=[ft.DropdownOption(key=k, text=v) for k, v in bgm.VOLUME_LABELS.items()])
    scene_refs: list = []

    def shorts_native(sb) -> bool:
        return design_templates.native_shorts(design_templates.get(sb.design_id or design_templates.DEFAULT_ID).layout)

    def shorts_options(layout: str) -> ShortsOptions:
        return ShortsOptions(photo_motion=motion_dd.value, text_motion=text_motion_dd.value, transition=transition_dd.value, video_layout=layout,
                             video_speed=speed_dd.value or "auto", music=music_dd.value or "", music_volume=music_vol_dd.value or "mid")

    def shorts_request() -> dict | None:
        """왼쪽 쇼츠 화면이 그릴 지금 값(대본 칸의 수정도 저장). key가 그대로면 다시 그리지 않는다."""
        sb = S["sb"]
        if sb is None or S["tab"] != "shorts" or not shorts_native(sb):
            return None
        apply_scenes(mark_fresh=False)
        options, seconds = shorts_options(layout_now()), int(seconds_dd.value)
        parts = [S["cid"], sb.model_dump(), card_look(sb), dataclasses.asdict(options), None if sb.shorts_scenes else seconds]
        return {"sb": sb, "campaign": S["campaign"], "seconds": seconds, "options": options,
                "key": hashlib.sha256(json.dumps(parts, ensure_ascii=False, default=str).encode()).hexdigest()}

    def finished_now() -> dict | None:
        """만들어 둔 완성 영상 — 지금 고른 모양·대본과 같은지도 함께."""
        return finished_video(S["campaign"], S["sb"], layout_now() if shorts_native(S["sb"]) else "") if S["sb"] is not None else None

    shorts_panel = ShortsPanel(page, scale, shorts_request, finished_now, lambda: ask_video())

    def shorts_changed(e: ft.Event | None = None) -> None:
        if S["tab"] == "shorts" and S["sb"] is not None and shorts_native(S["sb"]):
            shorts_panel.refresh()

    def on_layout(e: ft.Event | None = None) -> None:
        if S["sb"] is not None and layout_dd.value and layout_dd.value != S["sb"].shorts_layout:
            S["sb"].shorts_layout = layout_dd.value              # 글마다 고른 모양을 기억한다
            save_storyboard(S["cid"], S["sb"])
        draw_layout()
        _u(layout_dd)
        _u(transition_dd)
        _u(layout_note)
        draw_kind_note()
        _u(kind_note)
        draw_made()
        _u(made_row)
        shorts_changed()

    layout_dd.on_select = on_layout
    for dd in (seconds_dd, motion_dd, text_motion_dd, transition_dd, speed_dd, music_dd, music_vol_dd):
        dd.on_select = shorts_changed

    def apply_scenes(mark_fresh: bool = True) -> None:
        """대본 칸의 값을 저장. mark_fresh=False(메뉴를 떠날 때 자동 저장)면 '카드가 바뀌었다' 표시는 그대로 둔다."""
        sb = S["sb"]
        if sb is None:
            return
        for scene, cap, nar, media_dd, start_tf, small in scene_refs:
            scene.narration_script = nar.value or ""
            if small is None:
                scene.display_caption = cap.value or ""
            else:                                                   # 짧은 대본: 한 줄이 화면 문장 하나
                scene.screen = [x.strip() for x in (cap.value or "").splitlines() if x.strip()]
                scene.screen_note = (small.value or "").strip()
                scene.display_caption = (scene.screen[0] if scene.screen else "").replace("*", "")[:30]
            scene.asset_id = media_dd.value or None
            try:
                scene.clip_start = max(0.0, float(start_tf.value or 0.0))
            except ValueError:
                scene.clip_start = 0.0
            scene.duration_seconds = max(shorts_script.MIN_SCENE_SEC, round(len(scene.narration_script) / shorts_script.CHARS_PER_SEC, 1))
        if scene_refs:
            if mark_fresh:
                sb.shorts_source_hash = shorts_script.card_hash(sb)
            save_storyboard(S["cid"], sb)

    def on_video_relay(e: ft.Event) -> None:
        sb = S["sb"]
        if sb is None:
            return
        apply_scenes(mark_fresh=False)
        sync_assets(sb, S["campaign"])
        count = shorts_ed.assign_video_relay(sb, overwrite=True)
        if not count:
            say("올린 동영상이 없습니다. ① 카드 만들기의 [쇼츠용 동영상 올리기]로 먼저 올려 주세요.", ok=False)
            return
        save_storyboard(S["cid"], sb)
        draw()
        say(f"✅ 올린 동영상을 {count}장면에 순서대로 이어 넣었습니다(장면 길이만큼씩 이어서). 대본에서 장면별 시작 초를 고칠 수 있습니다.")

    def on_script(e: ft.Event) -> None:
        apply_edits()

        def job(progress) -> str:
            progress("쇼츠 대본을 만드는 중…")
            scenes, report = shorts_script.convert_for(shorts_native(S["sb"]), S["sb"], S["campaign"].get("brand_kit_id"),
                                                       int(seconds_dd.value), use_llm=short_ai.value)
            shorts_script.apply_to_storyboard(S["sb"], scenes)
            ai_video.reattach(S["sb"])         # 돈 들여 만든 AI 표지 영상은 새 대본의 첫 장면에 다시 붙인다
            save_storyboard(S["cid"], S["sb"])
            S["report"] = report
            return f"✅ 대본 {len(scenes)}장면을 만들었습니다. 내용을 확인하고 [쇼츠 영상 만들기]를 누르세요." + \
                   "".join(f"\n⚠️ {w}" for w in report.get("warnings") or [])

        run_job("쇼츠 대본을 만드는 중입니다", job)

    def ask_video(picked: bool = False) -> None:
        """영상 만들기 확인 창. picked: 모양을 막 고른 참 — 미리보기만 바뀌었고 [지금 만들기]를 눌러야 완성 영상이 바뀐다고 먼저 알린다."""
        apply_scenes()
        est, done = estimate_voice(S["sb"]), finished_now()
        name = shorts_preview.LAYOUT_NAMES[layout_now()] if shorts_native(S["sb"]) else ""
        lines = []
        if picked:
            lines.append(f"'{name}' 모양을 골랐습니다. 지금은 미리보기만 바뀌었습니다.")
        if done is not None:
            lines.append("[지금 만들기]를 누르면 완성 영상이 이 모양으로 바뀝니다(예전 영상은 새 영상으로 바뀜)." if picked else "예전 완성 영상은 새 영상으로 바뀝니다.")
        elif picked:
            lines.append("[지금 만들기]를 누르면 이 모양으로 완성 영상을 만듭니다.")
        if kind_note.visible:
            lines.append(kind_note.value)
        if voice_dd.value != "silent" and est["model"] is not None and voice_is_ready(S["cid"], S["sb"], voice_dd.value or "auto"):
            lines.append(f"목소리는 만들어 둔 것을 그대로 써서 추가 비용이 없습니다(약 {est['seconds']:.0f}초).")
        else:
            lines.append(voice_note(voice_dd.value, est) + ("" if voice_dd.value == "silent" else "\n음성 합성은 사용 기록에 남고 비용이 발생할 수 있습니다."))

        def go(ev: ft.Event) -> None:
            page.pop_dialog()

            def job(progress) -> str:

                async def cb(pct: float, msg: str) -> None:
                    progress(msg)
                result = render_video(S["cid"], S["sb"], voice_dd.value, "tri", progress=cb, photo_motion=motion_dd.value,
                                      text_motion=text_motion_dd.value, transition=transition_dd.value, video_layout=layout_now(), video_speed=speed_dd.value or "auto",
                                      music=music_dd.value or "", music_volume=music_vol_dd.value or "mid")
                made.append(result.partition("\n")[2])
                return "✅ 쇼츠 영상을 만들었습니다. 왼쪽 위 [완성 영상 보기]로 확인하세요." + (f"\n{made[-1]}" if made[-1] else "")

            made: list[str] = []
            run_job("쇼츠 영상을 만드는 중입니다 (수 분 걸릴 수 있어요)", job, after=lambda: show_finished(made[-1]))

        page.show_dialog(ft.AlertDialog(
            modal=True, title=ft.Text(f"'{name}' 모양으로 완성 영상을 만들까요?" if name else "쇼츠 영상을 만들까요?"),
            content=ft.Container(ft.Text("\n\n".join(lines)), width=460),
            actions=[ft.TextButton("나중에" if picked else "취소", on_click=lambda e: page.pop_dialog()), ft.FilledButton("지금 만들기", icon=ft.Icons.MOVIE, on_click=go)],
        ))

    def show_finished(notes: str) -> None:
        """다 만든 뒤: 완성 영상을 바로 열 수 있게 창으로 알린다(왼쪽의 목소리 없는 미리보기와 헷갈리지 않게)."""
        done = finished_video(S["campaign"], S["sb"])
        if done is None:
            return
        page.show_dialog(ft.AlertDialog(
            title=ft.Text("쇼츠 영상을 만들었습니다"),
            content=ft.Column([ft.Text(done["title"], size=fs(12, scale), font_family=FONT_SEMIBOLD)]
                              + ([ft.Text(notes, size=fs(11, scale), color=BRAND_COLORS["text_muted"])] if notes else []), tight=True, spacing=8, width=420),
            actions=[ft.TextButton("닫기", on_click=lambda e: page.pop_dialog()),
                     ft.FilledButton("완성 영상 보기", icon=ft.Icons.PLAY_CIRCLE_OUTLINE,
                                     on_click=lambda e: (page.pop_dialog(), open_folder(done["path"])))]))

    def on_voice_sample(e: ft.Event) -> None:
        """[목소리 미리 듣기]: 첫 장면 대본을 고른 목소리로 만들어 PC 플레이어로 연다. 비용이 들면 먼저 묻는다."""
        apply_scenes(mark_fresh=False)
        voice = voice_dd.value or "auto"
        if voice == "silent":
            say("'음성 없음'을 골랐습니다. 들어 볼 목소리를 먼저 고르세요.", ok=False)
            return

        def go(ev=None) -> None:
            if ev is not None:
                page.pop_dialog()
            out: list[str] = []

            def job(progress) -> str:
                progress("첫 장면 대본을 소리로 바꾸는 중…")
                out.append(voice_sample(S["cid"], S["sb"], voice))
                return "✅ 목소리를 만들어 PC 플레이어로 열었습니다. 영상을 만들 때 이 음성을 다시 씁니다."

            run_job("목소리를 만드는 중입니다", job, after=lambda: open_folder(out[-1]))

        if sample_is_free(S["cid"], S["sb"], voice):
            go()
            return
        text = sample_text(S["sb"])
        est = estimate_voice(SimpleNamespace(shorts_scenes=[SimpleNamespace(narration_script=text)]))
        page.show_dialog(ft.AlertDialog(
            modal=True, title=ft.Text("목소리를 들어 볼까요?"),
            content=ft.Text(f"“{text}”\n\n{describe_voice_estimate(est)}\n같은 목소리로 다시 듣거나 영상을 만들 때는 이 음성을 다시 써서 비용이 더 들지 않습니다.", width=420),
            actions=[ft.TextButton("취소", on_click=lambda ev: page.pop_dialog()), ft.FilledButton("들어 보기", on_click=go)]))

    ai_res_dd = ft.Dropdown(label="AI 영상 화질", width=200, dense=True, value=ai_video.DEFAULT_RESOLUTION,
                            options=[ft.DropdownOption(key=k, text=v) for k, v in ai_video.RESOLUTIONS.items()])
    ai_sec_dd = ft.Dropdown(label="길이", width=110, dense=True, value=str(ai_video.DEFAULT_SECONDS),
                            options=[ft.DropdownOption(key=str(n), text=f"{n}초") for n in ai_video.SECONDS_CHOICES])
    ai_est_text = ft.Text("", size=fs(10, scale), color=BRAND_COLORS["text_muted"])
    ai_prompt_tf = ft.TextField(label="영상 장면 직접 쓰기 (선택)", dense=True, multiline=True, max_lines=3,
                                hint_text="예: 이른 아침 강가 산책로, 물안개 사이로 천천히 걷는 두 사람의 뒷모습",
                                helper="비우면 표지 카드 내용으로 자동 설명. 쓰면 쓴 그대로 만듭니다 — 얼굴·글자 금지 규칙은 항상 붙습니다.",
                                helper_max_lines=3)

    def _ai_est() -> dict:
        return ai_video.estimate(int(ai_sec_dd.value or ai_video.DEFAULT_SECONDS), ai_res_dd.value or ai_video.DEFAULT_RESOLUTION)

    def _ai_est_changed(e=None) -> None:
        ai_est_text.value = "💰 " + ai_video.describe_estimate(_ai_est())
        _u(ai_est_text)

    ai_res_dd.on_select = ai_sec_dd.on_select = _ai_est_changed

    def ai_video_controls(sb) -> list:
        """③ 쇼츠: 표지(첫) 장면에 깔 AI 영상(선택, 비용 확인 후). 이미 있으면 [다시 만들기]."""
        cur = ai_video.current_cover_video(sb)
        ai_est_text.value = "💰 " + ai_video.describe_estimate(_ai_est())
        label = "표지 장면 AI 영상 다시 만들기" if cur else "표지 장면 AI 영상 만들기 (선택)"
        btn = ft.OutlinedButton(label, icon=ft.Icons.VIDEO_CAMERA_BACK_OUTLINED, on_click=on_ai_video,
                                tooltip="첫 장면에만 깔 짧은 세로 영상을 Gemini Omni로 만듭니다. 만들기 전에 예상 비용을 보여 줍니다. 영상의 소리는 쓰지 않습니다.")
        n_vault = len(ai_video.vault_videos(limit=200))
        reuse = ft.OutlinedButton(f"보관함의 AI 영상 쓰기 ({n_vault}편)", icon=ft.Icons.VIDEO_LIBRARY_OUTLINED, on_click=on_vault_video,
                                  disabled=not n_vault,
                                  tooltip="예전에 만든 AI 영상을 이 글의 장면에 다시 씁니다(추가 비용 없음). 마음에 드는 영상은 보관함에서 ★로 표시해 두세요.")
        out = [ft.Row([ai_res_dd, ai_sec_dd, btn], spacing=8, wrap=True), ai_prompt_tf, ai_est_text, ft.Row([reuse], wrap=True)]
        if cur:
            out.append(ft.Text(f"🎥 1장면에 AI 영상 {cur.id}({cur.duration:.0f}초)이 들어가 있습니다. 빼려면 아래 대본의 1장면 사진·동영상을 바꾸세요.",
                               size=fs(10, scale), color=BRAND_COLORS["text_muted"]))
        return out

    def on_vault_video(e: ft.Event) -> None:
        """보관함의 AI 영상 고르기 창: 장면을 고르고 영상 카드를 누르면 그 장면에 넣는다(비용 없음)."""
        apply_scenes(mark_fresh=False)
        sb = S["sb"]
        if sb is None or not sb.shorts_scenes:
            say("먼저 [카드에서 대본 만들기]로 쇼츠 대본을 만드세요.", ok=False)
            return
        scene_dd = ft.Dropdown(label="넣을 장면", width=260, dense=True, value="0",
                               options=[ft.DropdownOption(key=str(k), text=f"{k + 1}장면" + (" (표지)" if k == 0 else "")
                                                          + f" · {sc.narration_script.strip()[:14]}…")
                                        for k, sc in enumerate(sb.shorts_scenes)])
        fav_only = ft.Checkbox(label="★ 즐겨찾기만", value=False)
        grid = ft.Row(spacing=10, run_spacing=10, wrap=True)

        def pick(item: dict) -> None:
            k = int(scene_dd.value or 0)
            asset = ai_video.use_vault_video(S["sb"], item, k)
            save_storyboard(S["cid"], S["sb"])
            page.pop_dialog()
            draw()
            say(f"✅ 보관함의 AI 영상({asset.duration:.0f}초)을 {k + 1}장면에 넣었습니다 — 추가 비용 없음. 왼쪽 화면이나 [쇼츠 영상 만들기]로 확인하세요.")

        def fill() -> None:
            cells = []
            for it in ai_video.vault_videos(favorite_only=bool(fav_only.value)):
                path = str(storage.abs_path(it["rel_path"]))
                th = ai_video.thumbnail(path)
                secs = ffmpeg_tools.probe_duration(path)
                desc = (it.get("prompt") or it.get("filename") or "").replace("Scene:", "").strip()
                cells.append(ft.Container(
                    width=150, padding=6, border_radius=8, bgcolor=SURFACE["card"], border=ft.Border.all(1, SURFACE["border"]), ink=True,
                    on_click=lambda e, i=it: pick(i), tooltip=desc[:200] or None,
                    content=ft.Column([
                        ft.Image(src=_src(th, 300), width=138, height=246, fit=ft.BoxFit.COVER, border_radius=6) if th else
                        ft.Container(width=138, height=246, bgcolor="#ECE9E2", border_radius=6),
                        ft.Text(("★ " if it.get("is_favorite") else "") + f"{secs:.0f}초 · 사용 {int(it.get('used_count') or 0)}회",
                                size=fs(10, scale), font_family=FONT_SEMIBOLD),
                        ft.Text(desc[:40] or "AI 영상", size=fs(9, scale), max_lines=2, overflow=ft.TextOverflow.ELLIPSIS,
                                color=BRAND_COLORS["text_muted"]),
                    ], spacing=3)))
            grid.controls = cells or [ft.Text("조건에 맞는 AI 영상이 없습니다.", size=fs(11, scale), color=BRAND_COLORS["text_muted"])]
            _u(grid)

        fav_only.on_change = lambda e: fill()
        page.show_dialog(ft.AlertDialog(
            title=ft.Text("보관함의 AI 영상 쓰기"),
            content=ft.Column([ft.Row([scene_dd, fav_only], spacing=12, wrap=True),
                               ft.Text("영상을 누르면 고른 장면에 들어갑니다(추가 비용 없음). 소리는 쓰지 않습니다.", size=fs(10, scale),
                                       color=BRAND_COLORS["text_muted"]),
                               ft.Container(ft.Column([grid], scroll=ft.ScrollMode.AUTO), height=430)],
                              tight=True, spacing=8, width=680),
            actions=[ft.TextButton("닫기", on_click=lambda e: page.pop_dialog())],
        ))
        fill()

    def on_ai_video(e: ft.Event) -> None:
        apply_scenes(mark_fresh=False)
        est = _ai_est()
        if est["model"] is None:
            say(ai_video.describe_estimate(est), ok=False)
            return
        own_prompt = (ai_prompt_tf.value or "").strip()
        look_dd = ft.Dropdown(label="그림 느낌", width=320, dense=True, value="auto",
                              options=[ft.DropdownOption(key=k, text=t) for k, t in ai_video.look_choices()])

        def go(ev: ft.Event) -> None:
            look = look_dd.value or "auto"
            page.pop_dialog()

            def job(progress) -> str:
                res = ai_video.make_cover_video(S["sb"], est["seconds"], est["resolution"], progress=progress,
                                                user_prompt=own_prompt, look=look, layout=layout_now())
                save_storyboard(S["cid"], S["sb"])
                return (f"✅ 표지 장면 AI 영상({est['seconds']}초)을 만들어 1장면에 넣었습니다. 왼쪽 화면이나 [쇼츠 영상 만들기]로 확인하세요."
                        f"\n파일: {res['path']}")

            run_job("AI 영상을 만드는 중입니다 (1~3분 걸릴 수 있어요)", job)

        page.show_dialog(ft.AlertDialog(
            modal=True, title=ft.Text("표지 장면 AI 영상을 만들까요?"),
            content=ft.Column([
                ft.Text(ai_video.describe_estimate(est)
                        + (f"\n\n🖊️ 직접 쓴 장면: {own_prompt[:120]}" if own_prompt else "\n\n🖊️ 장면: 표지 카드 내용으로 자동 설명")),
                look_dd,
                ft.Text(ai_video.describe_look(S["sb"]) + (" 직접 쓴 장면에 그림 방식(수채화·사진 등)을 적었으면 그 말을 따릅니다." if own_prompt else ""),
                        size=fs(11, scale), color=BRAND_COLORS["text_muted"]),
                ft.Text("• 쇼츠 첫 장면(제목 화면)에만 깔리고, 영상의 소리는 쓰지 않습니다(내레이션·배경 음악 그대로)."
                        "\n• 실제 사람 얼굴·글자는 넣지 않도록 지시합니다. 마음에 안 들면 다시 만들 수 있지만 만들 때마다 비용이 듭니다."
                        "\n• AI로 만든 영상이므로 유튜브·인스타그램에 올릴 때 'AI로 만든 콘텐츠' 표시를 켜 주세요."),
            ], tight=True, spacing=8, width=520),
            actions=[ft.TextButton("취소", on_click=lambda e: page.pop_dialog()), ft.FilledButton("만들기", on_click=go)],
        ))

    made_row = ft.Row(spacing=8, wrap=True)

    def draw_made() -> None:
        """[쇼츠 영상 만들기] 줄. 만들어 둔 영상이 지금 고른 모양·대본과 다르면 '예전 영상'이라고 적는다."""
        done = finished_now()
        made_row.controls = [ft.FilledButton("쇼츠 영상 만들기", icon=ft.Icons.MOVIE, on_click=lambda e: ask_video(), disabled=not ffmpeg_tools.available())]
        if done is not None:
            old = done["relook"] or done["changed"]
            made_row.controls += [ft.OutlinedButton("예전 영상 보기" if old else "완성 영상 보기", icon=ft.Icons.PLAY_CIRCLE_OUTLINE, on_click=lambda e: open_folder(done["path"])),
                                  ft.OutlinedButton("영상 폴더 열기", icon=ft.Icons.FOLDER_OPEN, on_click=lambda e: open_folder(os.path.dirname(done["path"])))]

    def on_shorts_compare(e: ft.Event) -> None:
        """쇼츠 모양들을 나란히(AI·음성 없음, 비용 없음). 창이 떠 있는 동안 왼쪽 화면은 쉬게 한다."""
        apply_scenes(mark_fresh=False)
        shorts_panel.stop()

        def choose(k: str) -> None:
            layout_dd.value = k
            if S["sb"].shorts_layout != k:
                on_layout()
            done, name = finished_now(), shorts_preview.LAYOUT_NAMES[k]
            if done is not None and not done["relook"] and not done["changed"]:
                say(f"✅ '{name}' 모양입니다. 완성 영상도 이 모양이라 다시 만들지 않아도 됩니다.")
            elif not S["sb"].shorts_scenes:
                say(f"✅ '{name}' 모양을 골랐습니다. 다음 순서: [카드에서 대본 만들기] → [쇼츠 영상 만들기]")
            else:
                say(f"✅ '{name}' 모양을 골랐습니다. 완성 영상은 [쇼츠 영상 만들기]를 눌러야 이 모양으로 바뀝니다.")
                if ffmpeg_tools.available():
                    ask_video(picked=True)

        open_shorts_preview(page, scale, S["sb"], S["campaign"], int(seconds_dd.value), shorts_options, layout_now(), choose,
                            on_close=shorts_changed, layouts=layout_choices(), recommended=recommended()[0])

    def section_c() -> ft.Control:
        sb = S["sb"]
        scene_refs.clear()
        items: list[ft.Control] = []
        if shorts_script.is_stale(sb):
            items.append(ft.Text("⚠️ 카드가 바뀌었습니다. [카드에서 대본 만들기]로 다시 만드세요.", size=fs(11, scale), color="#8A6D3B"))
        if not ffmpeg_tools.available():
            items.append(ft.Text("⚠️ FFmpeg를 찾을 수 없어 영상을 만들 수 없습니다.", size=fs(11, scale), color="#B3261E"))
        items.append(ft.Row([seconds_dd, voice_dd, ft.OutlinedButton(
            "목소리 미리 듣기", icon=ft.Icons.VOLUME_UP_OUTLINED, on_click=on_voice_sample,
            tooltip="첫 장면 대본을 고른 목소리로 들어 봅니다. 처음 만들 때만 음성 비용이 들고, 만들기 전에 예상 금액을 보여 줍니다."),
            motion_dd, text_motion_dd, transition_dd], spacing=8, wrap=True))
        cur_design = design_templates.get(sb.design_id or design_templates.DEFAULT_ID)
        can_layout = design_templates.native_shorts(cur_design.layout)
        layout_dd.disabled = speed_dd.disabled = not can_layout
        items.append(ft.Row([layout_dd, speed_dd], wrap=True))
        items.append(ft.Row([ft.OutlinedButton(
            "쇼츠 모양 비교하고 고르기 (비용 없음)", icon=ft.Icons.PREVIEW, on_click=on_shorts_compare, disabled=not can_layout,
            tooltip="타이포그래픽과 카드형을 나란히 보고 고릅니다. 고르면 그 모양으로 완성 영상을 만들지 이어서 묻습니다.")], wrap=True))
        draw_layout()
        if can_layout:
            layout_note.color = BRAND_COLORS["text_muted"]
        else:
            layout_note.value = (f"⚠️ 지금 카드 디자인 '{cur_design.name.split(' (')[0]}'은(는) 예전 디자인이라 쇼츠 모양·동영상 재생 속도를 고를 수 없고 "
                                 "3단 프레임 쇼츠로 만들어집니다. ① 카드 만들기에서 디자인을 온자람 에디토리얼·리포트로 바꿔 카드를 다시 만들면 고를 수 있습니다.")
            layout_note.color = "#8A6D3B"
        items.append(layout_note)
        items.append(ft.Row([music_dd, music_vol_dd], spacing=8, wrap=True))
        items.append(ft.Row([short_ai], wrap=True))
        draw_kind_note()
        items.append(kind_note)
        videos = shorts_ed.relay_videos(sb)
        native = design_templates.native_shorts(design_templates.get(sb.design_id or design_templates.DEFAULT_ID).layout)
        top_btns = [ft.FilledButton("카드에서 대본 만들기", icon=ft.Icons.AUTO_AWESOME, on_click=on_script)]
        if videos and sb.shorts_scenes:
            top_btns.append(ft.OutlinedButton("올린 동영상을 장면에 이어 넣기", icon=ft.Icons.THEATERS, on_click=on_video_relay,
                                              tooltip="동영상 한 편을 1장면(0초~)·2장면(이어서)…처럼 모든 장면의 사진 칸에 차례로 넣습니다."))
        items.append(ft.Row(top_btns, spacing=8, wrap=True))
        if videos:
            items.append(ft.Text(f"🎬 올린 동영상 {len(videos)}편 — 원래 소리는 쓰지 않습니다. 대본을 다시 만들면 장면별 미디어 지정은 지워집니다."
                                 + ("" if native else " 지금 디자인은 사진 칸에 영상을 넣지 못합니다(온자람 에디토리얼·리포트 디자인에서 됩니다)."),
                                 size=fs(10, scale), color=BRAND_COLORS["text_muted"]))
        if sb.shorts_scenes and native:
            items += ai_video_controls(sb)
        if sb.shorts_scenes:
            asset_opts = [ft.DropdownOption(key="", text="(자동: 올린 동영상 → 없으면 카드 사진)")] + [
                ft.DropdownOption(key=a.id, text=_asset_label(a)) for a in sb.assets]
            rows = []
            short_script = shorts_script.script_kind(sb) == "short"
            if short_script:
                rows.append(ft.Text("화면 문장은 위에서부터 읽는 차례대로 하나씩 보입니다. 화면 문장을 고치면 내레이션도 같은 내용으로 고쳐 주세요.",
                                    size=fs(10, scale), color=BRAND_COLORS["text_muted"]))
            for k, scene in enumerate(sb.shorts_scenes):
                small = None
                if short_script:
                    cap = ft.TextField(label=f"{k + 1}장면 · 화면 문장 (한 줄에 하나씩, *강조*)", value="\n".join(scene.screen), multiline=True, min_lines=1,
                                       max_lines=6, dense=True)
                    small = ft.TextField(label="화면 문장 위 작은 글 (선택)", value=scene.screen_note, dense=True)
                    small.on_change = shorts_changed
                else:
                    cap = ft.TextField(label=f"{k + 1}장면 · 화면 문구(30자)", value=scene.display_caption, dense=True)
                nar = ft.TextField(label="내레이션 (소리 내어 읽습니다)", value=scene.narration_script, multiline=True, min_lines=2, max_lines=5, dense=True)
                picked = scene.asset_id if (scene.asset_id and sb.asset(scene.asset_id)) else ""
                media_dd = ft.Dropdown(label="이 장면의 사진·동영상", width=300, dense=True, value=picked, options=asset_opts)
                start_tf = ft.TextField(label="동영상 시작(초)", width=130, dense=True, value=f"{float(scene.clip_start or 0.0):g}")
                cap.on_change = nar.on_change = start_tf.on_change = media_dd.on_select = shorts_changed
                scene_refs.append((scene, cap, nar, media_dd, start_tf, small))
                rows += [cap, *([small] if small else []), nar, ft.Row([media_dd, start_tf], spacing=8, wrap=True), ft.Divider(height=6)]
            items += collapsible(f"대본 {len(sb.shorts_scenes)}장면 보기·고치기 (장면별 사진·동영상)", ft.Column(rows, spacing=6), button=True)
            items.append(ft.Text("🔊 " + describe_voice_estimate(estimate_voice(sb)), size=fs(11, scale)))
            draw_made()
            items.append(made_row)
        return _section("쇼츠 영상", "③", *items)

    # ------------------------------------------------------------------ 그리기
    def _switch_tab(tab_key: str) -> None:
        if tab_key != "plan" and S["sb"] is None:
            say("먼저 ① 카드 기획에서 카드를 만들어 주세요.", ok=False)
            return
        apply_edits(save_only=True)
        S["tab"] = tab_key
        draw()

    def _tab_bar() -> ft.Control:
        has_sb = S["sb"] is not None
        specs = [
            ("plan", "① 카드 기획", ft.Icons.AUTO_AWESOME, False),
            ("edit", "② 한 장 다듬기", ft.Icons.TUNE, not has_sb),
            ("shorts", "③ 쇼츠 제작", ft.Icons.MOVIE_OUTLINED, not has_sb),
        ]
        pills: list[ft.Control] = []
        for key, label, icon_name, disabled in specs:
            active = S["tab"] == key
            pills.append(
                ft.Container(
                    content=ft.Row(
                        [
                            ft.Icon(icon_name, size=15,
                                    color=ft.Colors.WHITE if active else (BRAND_COLORS["text_muted"] if disabled else BRAND_COLORS["text"])),
                            ft.Text(
                                label,
                                size=fs(12, scale),
                                font_family=FONT_SEMIBOLD if active else FONT_MEDIUM,
                                color=ft.Colors.WHITE if active else (BRAND_COLORS["text_muted"] if disabled else BRAND_COLORS["text"]),
                            ),
                        ],
                        spacing=6,
                        tight=True,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    bgcolor=BRAND_COLORS["primary"] if active else (SURFACE["subtle"] if disabled else SURFACE["card"]),
                    border=ft.Border.all(1, BRAND_COLORS["primary"] if active else SURFACE["border"]),
                    border_radius=8,
                    padding=ft.Padding.symmetric(horizontal=14, vertical=8),
                    ink=not disabled,
                    opacity=0.5 if disabled else 1.0,
                    on_click=(None if disabled else (lambda e, k=key: _switch_tab(k))),
                )
            )
        return ft.Row(pills, spacing=8, wrap=True)

    def draw() -> None:
        note.value = source_note()
        from_sb = S.pop("sync_from_sb", False) and S["sb"] is not None
        if from_sb:    # 글을 처음 열었을 때만 이미 만든 카드의 설정을 고른 채로 보여 준다(그 뒤에는 사용자가 고른 값을 지키지 않고 덮어쓰지 않는다)
            sb = S["sb"]
            if sb.card_format in packs:
                type_dd.value = sb.card_format
            base_did, pal_did = design_templates.split_id(sb.design_id)
            valid_dids = {o.key for o in design_dd.options}
            design_dd.value = base_did if base_did in valid_dids else design_templates.DEFAULT_ID
            palette_dd.value = pal_did
            aspect_dd.value = sb.aspect if sb.aspect in CARD_ASPECTS else "4:5"
            logo_dd.value = sb.brand_elements.logo if sb.brand_elements.logo in ("all", "cover_cta", "none") else "all"
            # 예전 글(표지 모양을 정하지 않은 글)은 지금 모양인 '사진 가득'으로 보여 준다
            cover_dd.value = sb.brand_elements.cover_choice if sb.brand_elements.cover_style in photo_layout.COVER_STYLES else "full"
            fit_dd.value = sb.brand_elements.photo_fit if sb.brand_elements.photo_fit in photo_layout.PHOTO_FITS else "auto"
        if S["sb"] is None:
            S["tab"] = "plan"
        sync_type()
        if from_sb and str(len(S["sb"].card_slides)) in [o.key for o in count_dd.options]:
            count_dd.value = str(len(S["sb"].card_slides))
        refresh_photo_note()
        draw_left()
        sec_a_wrap = ft.Container(content=section_a, visible=(S["tab"] == "plan"))
        panel_controls: list[ft.Control] = [_tab_bar(), sec_a_wrap]
        if S["sb"] is not None:
            panel_controls.append(ft.Container(content=section_b(), visible=(S["tab"] == "edit")))
            panel_controls.append(ft.Container(content=section_c(), visible=(S["tab"] == "shorts")))
        right_box.content = ft.Column(panel_controls, spacing=12, scroll=ft.ScrollMode.AUTO, expand=True)
        for c in (left_box, right_box, photo_note, note):
            _u(c)

    # ------------------------------------------------------------------ 글 고르기
    def refresh_selector(preferred: str | None) -> None:
        campaigns = repo.recent_campaigns(15, include=preferred or selector.value)   # 최근 글만(게시 완료 글도 뒤쪽에 포함) — 나머지는 📚 보관함
        selector.options = [ft.DropdownOption(key=c["id"], text=_label(c)) for c in campaigns]
        ids = [c["id"] for c in campaigns]
        pick = preferred if preferred in ids else next((c["id"] for c in campaigns if c.get("card_storyboard")), ids[0] if ids else None)
        selector.value = pick
        if pick:
            S["cid"] = pick
            state.current_campaign_id = pick
            S["sync_from_sb"] = True
            reload_state()
            draw()

    def on_pick(e: ft.Event) -> None:
        apply_edits(save_only=True)
        shorts_panel.reset()
        S["cid"], S["idx"] = selector.value, 0
        state.current_campaign_id = selector.value
        S["report"] = None
        S["sync_from_sb"] = True
        reload_state()
        draw()

    selector.on_select = on_pick

    def before_leave(proceed) -> None:
        """다른 메뉴로 가기 전에 ② 다듬기·쇼츠 대본 칸의 수정을 조용히 저장한다([적용]을 안 눌러도 잃지 않게)."""
        try:
            apply_edits(save_only=True)
            apply_scenes(mark_fresh=False)
            shorts_panel.stop()
        except Exception as exc:  # noqa: BLE001
            print(f"[studio] 떠나기 전 저장 실패: {exc}")
        proceed()

    state.before_leave = before_leave
    preferred = state.studio_campaign_id or state.current_campaign_id
    state.studio_campaign_id = None
    refresh_selector(preferred)
    if not S["cid"]:
        return ft.Column([
            page_header("카드·쇼츠", icon=ft.Icons.COLLECTIONS_OUTLINED, scale=scale),
            ft.Text("만들 글이 없습니다. 워크벤치에서 [새 콘텐츠]로 메모를 쓰고 오세요.", color=BRAND_COLORS["text_muted"]),
        ])

    return ft.Column([
        page_header(
            "카드·쇼츠",
            icon=ft.Icons.COLLECTIONS_OUTLINED,
            actions=[
                ft.OutlinedButton(
                    "보관함",
                    icon=ft.Icons.FOLDER_OUTLINED,
                    on_click=lambda e: state.navigate_to_library() if state.navigate_to_library else None,
                    tooltip="최근 15개만 목록에 보입니다. 더 많은 글은 보관함에서 검색하세요",
                ),
            ],
            scale=scale,
        ),
        ft.Row([selector]),
        status,
        ft.Row([left_box, right_box], expand=True, vertical_alignment=ft.CrossAxisAlignment.START, spacing=16),
    ], expand=True, spacing=8)
