"""편집 패널 + 오른쪽 채널 시뮬레이터.

오른쪽 패널은 `simulators/*.py`가 만드는 HTML을 `st.components.v1.html`
iframe에 그리던 원본과 달리, Flet의 WebView가 Windows를 지원하지 않아
`flet_app/simulators/`(네이티브 컨트롤 트리를 반환하는 별도 패키지)를 쓴다.
어떤 사진이 어디 오는지, 캡션이 어디서 잘리는지 같은 계산 로직은
`simulators.base`/`ai_workers.photo_placement`에서 그대로 재사용하고, 그
결과를 HTML 대신 네이티브로 그리는 부분만 새로 짰다.

Streamlit 버전은 위젯 값이 `session_state`에 남아 있어서, 파이프라인이 DB를
바꿔도 편집창이 옛날 값을 계속 보여주는 문제(`refresh_editor_state`)가 있었다.
Flet은 화면을 다시 그릴 때마다 `repo.get_campaign()`을 새로 읽어 컨트롤을
새로 만들기 때문에 이 문제 자체가 없다 — 별도의 "캐시 무효화" 코드가 필요 없다.
"""
from __future__ import annotations

import asyncio

import time

import flet as ft

from flet_app import image_look, video_upload

from ai_workers import blog_images, content_mode, factsheet, formatting, post_types, vision, web_research, write_quality
from ai_workers.content_writer import (
    LENGTH_MODES,
    apply_format,
    enabled_channels,
    regenerate_sns,
    revise_content,
    run_pipeline,
)
import os

from cards import ffmpeg_tools
from core import repo, storage

import flet_app.simulators as sim
from flet_app.components.collapsible import collapsible
from flet_app import outputs
from flet_app.image_src import image_or_placeholder
from flet_app.kit_picker import kit_dropdown
from flet_app.dialogs import ask_save_before_leave, confirm, confirm_delete_campaign
from flet_app.state import AppState
from flet_app.views.asset_vault_view import open_vault_picker
from flet_app.theme import BRAND_COLORS, FONT_BOLD, FONT_SEMIBOLD, STATUS_LABELS, SURFACE, display_title, fs, page_header

_STATUS_STYLES = {
    "success": ("#1B6E3C", "#E8F5E9"),
    "warning": ("#8A6D3B", "#FFF6E5"),
    "error": ("#B3261E", "#FDECEA"),
    "info": ("#2F6B7A", "#E7F1F3"),
}


RECENT_LIMIT = 15     # 글 선택 목록에 보여 줄 최근 글 수(나머지는 📚 보관함)


def _guard(page: ft.Page, name: str, dirty, save) -> None:
    """저장하지 않은 수정 감시 등록. 메뉴를 떠날 때 dirty()가 참인 것을 모아 저장할지 묻는다(build의 before_leave)."""
    getattr(page, "_wb_guards", []).append((name, dirty, save))


def _status_box(text: str, scale: float, kind: str = "info") -> ft.Container:
    color, bg = _STATUS_STYLES[kind]
    return ft.Container(
        content=ft.Text(text, size=fs(12, scale), color=color),
        bgcolor=bg, padding=10, border_radius=8,
    )


def _label(c: dict) -> str:
    icon = "📰" if c["source_type"] == "news" else "✍️"
    title = display_title(c, 40)
    kit = f" · 🧵{c['brand_kit_name']}" if c.get("brand_kit_name") else ""
    return f"{icon} {title}{kit} · {STATUS_LABELS.get(c['status'], c['status'])}"


def _safe_dirty(fn) -> bool:
    try:
        return bool(fn())
    except Exception:  # noqa: BLE001 — 칸이 이미 화면에서 빠졌으면 수정 없음으로 본다
        return False


def _is_untouched_draft(c: dict) -> bool:
    return (
        c["source_type"] == "manual"
        and c["status"] == "awaiting_media"
        and not (c.get("title") or "").strip()
        and not (c.get("memo") or "").strip()
        and not c.get("storage_file_paths")
    )


def _copy_field(label: str, text: str, page: ft.Page, scale: float, help_text: str = "") -> ft.Control:
    # page.set_clipboard()는 이 Flet 버전(1.0)에 없는 메서드다 — 클립보드는
    # 이제 서비스(flet.Clipboard)를 통한 비동기 호출이거나, 여기처럼 클릭
    # 제스처 안에서 클라이언트가 직접 처리하는 action=ft.CopyToClipboard(...)
    # 로 붙인다. page 인자는 다른 호출부와의 시그니처 호환을 위해 남겨둔다.
    return ft.Column(
        [
            ft.Row([
                ft.Text(label, weight=ft.FontWeight.BOLD, size=fs(12, scale)),
                ft.IconButton(
                    icon=ft.Icons.COPY, icon_size=16, tooltip="복사",
                    action=ft.CopyToClipboard(text or ""),
                ),
            ]),
            ft.Container(
                content=ft.Text(text or "(비어 있음)", size=fs(11, scale), selectable=True),
                bgcolor="#F3F1EC", padding=8, border_radius=6,
            ),
            *([ft.Text(help_text, size=fs(10, scale), color=BRAND_COLORS["text_muted"])] if help_text else []),
        ],
        spacing=4,
    )


def _build_sim_panel(campaign_id: str, scale: float, sim_state: dict, refresh_sim) -> ft.Control:
    campaign = repo.get_campaign(campaign_id)
    if not campaign:
        return ft.Text("작업할 콘텐츠를 선택하세요.", size=fs(12, scale), color=BRAND_COLORS["text_muted"])

    brand_kit = repo.get_campaign_brand_kit(campaign)
    # 꺼진 채널은 미리보기에서도 뺍니다 (⚙️ 설정 → 📣 생성 채널). 네이버 블로그는 항상 있습니다.
    active = set(enabled_channels(brand_kit)) | {"naver"}
    if sim_state["channel"] not in active:
        sim_state["channel"] = "naver"

    channel_group = ft.RadioGroup(
        value=sim_state["channel"],
        content=ft.Row(
            [ft.Radio(value=k, label=f"{v['icon']} {v['label']}") for k, v in sim.CHANNELS.items() if k in active],
            wrap=True,
        ),
    )

    def on_channel_change(e: ft.Event) -> None:
        sim_state["channel"] = channel_group.value
        refresh_sim()

    channel_group.on_change = on_channel_change

    toggles: list[ft.Control] = []
    if sim_state["channel"] == "naver":
        mobile_toggle = ft.Switch(label="모바일 뷰 (390px)", value=sim_state["is_mobile"])

        def on_mobile_change(e: ft.Event) -> None:
            sim_state["is_mobile"] = mobile_toggle.value
            refresh_sim()

        mobile_toggle.on_change = on_mobile_change
        toggles.append(mobile_toggle)
    elif sim_state["channel"] == "shorts":
        dz_toggle = ft.Switch(label="데드존 가이드", value=sim_state["show_dead_zone"])

        def on_dz_change(e: ft.Event) -> None:
            sim_state["show_dead_zone"] = dz_toggle.value
            refresh_sim()

        dz_toggle.on_change = on_dz_change
        toggles.append(dz_toggle)

    preview = sim.render(
        sim_state["channel"], campaign,
        is_mobile=sim_state["is_mobile"], brand_kit=brand_kit, show_dead_zone=sim_state["show_dead_zone"],
    )

    return _scroll_pane(
        [
            ft.Row([ft.Icon(ft.Icons.DEVICES_OUTLINED, size=18, color=BRAND_COLORS["primary"]),
                    ft.Text("채널 시뮬레이터", font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD, size=fs(14, scale))], spacing=6),
            channel_group,
            *toggles,
            ft.Container(content=preview, padding=ft.Padding.only(top=8)),
        ],
        spacing=8,
    )


def build(page: ft.Page, state: AppState) -> ft.Control:
    scale = state.font_scale
    # top=8: 뉴스 큐레이션에서 온 콘텐츠는 title_field 위에 "📰 원문 ..." 텍스트가
    # 먼저 오지만, 일반(수동) 콘텐츠는 title_field가 스크롤 영역 맨 위 첫
    # 컨트롤이 된다 — Material 텍스트필드의 라벨은 값이 있을 때 테두리
    # 위쪽으로 떠오르는데, 위에 여백이 전혀 없으면 그 라벨 글자가 컨테이너
    # 위 경계에 잘려 반만 보인다(실제로 재현됨). 약간의 위쪽 패딩만으로
    # 라벨이 뜰 공간을 확보한다.
    content_box = ft.Container(expand=True, padding=ft.Padding(top=8))
    sim_box = ft.Container(expand=True)
    sim_state = {"channel": "naver", "is_mobile": False, "show_dead_zone": True}
    selector = ft.Dropdown(expand=True, label="작업할 콘텐츠")
    empty_notice = ft.Text(
        "작업 중인 콘텐츠가 없습니다. 아래 [➕ 새 콘텐츠]로 시작하세요.",
        size=fs(12, scale), color=BRAND_COLORS["text_muted"],
    )

    def load_editor(campaign_id: str | None, live: bool) -> None:
        page._wb_guards = []      # 이 글의 편집 칸들이 다시 등록한다
        if campaign_id:
            state.current_campaign_id = campaign_id
        if not campaign_id:
            content_box.content = empty_notice
            sim_box.content = ft.Text(
                "작업할 콘텐츠를 선택하세요.", size=fs(12, scale), color=BRAND_COLORS["text_muted"],
            )
        else:
            def reload() -> None:
                load_editor(campaign_id, live=True)

            def refresh_sim() -> None:
                sim_box.content = _build_sim_panel(campaign_id, scale, sim_state, refresh_sim)
                sim_box.update()

            def refresh_selector_label() -> None:
                updated_camp = repo.get_campaign(campaign_id)
                if not updated_camp:
                    return
                for opt in selector.options or []:
                    if opt.key == campaign_id:
                        opt.text = _label(updated_camp)
                        break
                selector.update()

            def open_studio() -> None:
                state.studio_campaign_id = campaign_id
                if state.navigate_to_studio:
                    state.navigate_to_studio()

            content_box.content = _build_campaign_editor(
                page, campaign_id, scale, reload, refresh_sim, refresh_selector_label, open_studio, state
            )
            sim_box.content = _build_sim_panel(campaign_id, scale, sim_state, refresh_sim)
        if live:
            content_box.update()
            sim_box.update()

    def refresh_list(preferred_id: str | None = None, live: bool = True) -> None:
        # 글이 많아져도 목록이 길어지지 않게 최근 글만 보여 주고(진행 중인 글 먼저, 게시 완료 글은 뒤), 나머지는 📚 보관함에서 찾는다.
        editable = repo.recent_campaigns(RECENT_LIMIT, include=preferred_id or selector.value)
        lookup = {c["id"]: c for c in editable}
        options = list(lookup.keys())

        selector.options = [ft.DropdownOption(key=cid, text=_label(lookup[cid])) for cid in options]
        if preferred_id in lookup:
            selector.value = preferred_id
        elif options:
            selector.value = options[0]
        else:
            selector.value = None
        if live:
            selector.update()
        load_editor(selector.value, live=live)

    def on_select(e: ft.Event) -> None:
        load_editor(selector.value, live=True)

    def on_delete(e: ft.Event) -> None:
        c = repo.get_campaign(selector.value) if selector.value else None
        if c:
            confirm_delete_campaign(page, c, lambda: refresh_list())

    def on_new(e: ft.Event) -> None:
        campaigns = repo.list_campaigns()
        editable = [c for c in campaigns if c["status"] != "published"]
        reusable = next((c for c in editable if _is_untouched_draft(c)), None)
        if reusable:
            refresh_list(reusable["id"])
        else:
            created = repo.insert_campaign(source_type="manual", status="awaiting_media")
            refresh_list(created["id"])

    # 이 Flet 버전의 Dropdown에는 on_change가 없다 — 이벤트 이름은 on_select다.
    # (on_change로 지정하면 존재하지 않는 속성이라 조용히 무시되고 콜백이 아예
    # 호출되지 않는다 — 드롭다운에서 골라도 편집 화면이 안 바뀌던 원인.)
    selector.on_select = on_select

    def before_leave(proceed) -> None:
        """다른 메뉴로 가기 전: 저장하지 않은 수정이 있으면 저장할지 묻는다."""
        dirty = [(n, save) for n, is_dirty, save in getattr(page, "_wb_guards", []) if _safe_dirty(is_dirty)]
        if not dirty:
            proceed()
            return

        ask_save_before_leave(page, [n for n, _ in dirty], [lambda save=save: save(None) for _, save in dirty], proceed)

    state.before_leave = before_leave

    def guarded_select(e: ft.Event) -> None:
        """글을 바꿀 때도 같은 보호(고른 값은 잠시 되돌려 두고, 결정한 뒤에 바꾼다)."""
        target = selector.value
        prev = state.current_campaign_id
        if prev and prev != target and any(_safe_dirty(d) for _, d, _ in getattr(page, "_wb_guards", [])):
            selector.value = prev
            selector.update()

            def go() -> None:
                selector.value = target
                selector.update()
                load_editor(target, live=True)
            before_leave(go)
            return
        on_select(e)

    selector.on_select = guarded_select

    initial_id = state.pending_workbench_campaign_id or state.current_campaign_id
    state.pending_workbench_campaign_id = None
    refresh_list(initial_id, live=False)

    return ft.Column(
        [
            page_header(
                "워크벤치",
                icon=ft.Icons.EDIT_OUTLINED,
                actions=[
                    ft.OutlinedButton("보관함", icon=ft.Icons.FOLDER_OUTLINED,
                                      on_click=lambda e: state.navigate_to_library() if state.navigate_to_library else None,
                                      tooltip=f"최근 {RECENT_LIMIT}개만 목록에 보입니다. 더 많은 글은 보관함에서 검색하세요"),
                    ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, on_click=on_delete, tooltip="삭제"),
                    ft.FilledButton("새 콘텐츠", icon=ft.Icons.ADD, on_click=on_new),
                ],
                scale=scale,
            ),
            ft.Row([selector]),
            ft.Divider(color=SURFACE["border"]),
            ft.Row(
                [content_box, ft.VerticalDivider(width=1, color=SURFACE["border"]), sim_box],
                expand=True,
                vertical_alignment=ft.CrossAxisAlignment.START,
            ),
        ],
        expand=True,
        spacing=10,
    )


def _build_campaign_editor(
    page: ft.Page,
    campaign_id: str,
    scale: float,
    reload,
    refresh_sim,
    refresh_selector_label=None,
    open_studio=None,
    state: AppState | None = None,
) -> ft.Control:
    campaign = repo.get_campaign(campaign_id)
    if not campaign:
        return ft.Text("이 콘텐츠를 찾을 수 없습니다.", color="#B3261E")

    brand_kit = repo.get_campaign_brand_kit(campaign)
    current_kit = [brand_kit.get("id")]
    controls: list[ft.Control] = [
        # 스크롤 영역의 첫 컨트롤(지금은 아래 브랜드 킷 선택)은 라벨이 위쪽에 잘린다 —
        # 컨테이너에 top padding을 줘도 (Container(expand=True, padding=...) 안의 스크롤
        # 가능한 Column이 그 padding을 반영하지 않는 것으로 라이브에서 확인됨) 그대로였다.
        # 그래서 padding에 기대는 대신, 실제로 자리를 차지하는 빈 컨트롤을 맨 앞에 둔다.
        ft.Container(height=4),
    ]

    # --- 브랜드 킷 ------------------------------------------------------------
    # 글마다 고릅니다. 킷을 잘못 고르면 다른 사업 분야의 페르소나·팩트·키워드로 쓰여
    # 내용이 섞이므로, 메모의 주제에 맞는 킷을 고르게 안내합니다.
    kit_notice = ft.Text("", size=fs(11, scale), color="#8A6D3B", visible=False)
    mode_keys = content_mode.ORDER
    brand_default = content_mode.resolve(None, brand_kit)
    current_mode = campaign.get("content_mode")

    def _mode_radios(default_key: str) -> list[ft.Control]:
        return [
            ft.Radio(
                value=k,
                label=f"{content_mode.MODES[k]['icon']} {content_mode.MODES[k]['label']}"
                + (" (기본)" if k == default_key else ""),
            )
            for k in mode_keys
        ]

    mode_group = ft.RadioGroup(
        value=current_mode if current_mode in mode_keys else brand_default["key"],
        content=ft.Row(_mode_radios(brand_default["key"])),
    )
    mode_caption = ft.Text(
        content_mode.describe(mode_group.value), size=fs(11, scale), color=BRAND_COLORS["text_muted"],
    )

    def on_kit(new_id: int) -> None:
        if new_id == current_kit[0]:
            return
        current_kit[0] = new_id
        repo.set_campaign_brand_kit(campaign_id, new_id)
        new_kit = repo.get_brand_kit(new_id)
        new_default = content_mode.resolve(None, new_kit)["key"]
        mode_group.content = ft.Row(_mode_radios(new_default))
        if not (campaign.get("content") or "").strip() and not campaign.get("content_mode"):
            mode_group.value = new_default
            mode_caption.value = content_mode.describe(new_default)
            mode_caption.update()
        mode_group.update()
        if (campaign.get("content") or "").strip():
            kit_notice.value = (
                "킷을 바꿨습니다. 지금 보이는 초안은 이전 킷으로 쓴 것이라, 새 킷을 반영하려면 "
                "[🪄 초안 생성]을 다시 눌러주세요."
            )
        else:
            kit_notice.value = "킷을 바꿨습니다. 초안을 생성할 때 이 킷을 씁니다."
        kit_notice.visible = True
        kit_notice.update()
        if refresh_selector_label:
            refresh_selector_label()
        refresh_sim()

    controls.append(ft.Row([
        kit_dropdown(
            current_kit[0], on_kit, label="브랜드 킷 (이 글의 사업 분야)", width=320,
            disabled=campaign.get("status") == "processing",
        ),
        ft.Text("메모의 주제에 맞는 킷을 고르세요. 다른 분야 킷을 고르면 그 분야 내용이 섞입니다.",
                size=fs(11, scale), color=BRAND_COLORS["text_muted"], expand=True),
    ]))
    controls.append(kit_notice)

    if campaign.get("source_url"):
        controls.append(ft.Text(f"📰 원문: {campaign['source_url']}", size=fs(11, scale), color=BRAND_COLORS["text_muted"]))
    if campaign.get("source_title"):
        controls.append(ft.Text(
            f"🗞️ 원 기사 제목: {campaign['source_title']} — 참고용입니다. 그대로 쓰면 네이버 유사문서 "
            "판정으로 검색에서 빠집니다.",
            size=fs(11, scale), color=BRAND_COLORS["text_muted"],
        ))

    title_field = ft.TextField(
        label="제목", value=campaign.get("title") or "",
        hint_text="비워두면 AI가 25자 이내로 지어줍니다", expand=True,
    )
    memo_field = ft.TextField(
        label="담당자 메모 (초안의 씨앗)", value=campaign.get("memo") or "",
        multiline=True, min_lines=5, expand=True,
        hint_text="예: 청년 마음돌봄 특강 모집. 네이버 예약 후 참여.",
    )
    controls += [title_field, memo_field]

    # --- 공지/서비스·신청 팩트시트 ---------------------------------------------------
    sheet_fields: dict[str, dict[str, ft.TextField]] = {}
    for sheet, column in ((factsheet.NOTICE, "notice_fields"), (factsheet.PRODUCT, "product_fields")):
        saved = campaign.get(column) or {}
        filled_n = len(factsheet.clean(sheet, saved))
        field_map: dict[str, ft.TextField] = {}
        rows = []
        for i in range(0, len(sheet.fields), 2):
            pair = sheet.fields[i:i + 2]
            row_fields = []
            for fkey, flabel, fplaceholder in pair:
                tf = ft.TextField(label=flabel, value=saved.get(fkey) or "", hint_text=fplaceholder, expand=True)
                field_map[fkey] = tf
                row_fields.append(tf)
            rows.append(ft.Row(row_fields))
        sheet_fields[column] = field_map

        label = sheet.title + (f" ({filled_n}개 입력됨)" if filled_n else "")
        body = ft.Column(
            [ft.Text(sheet.hint + " 채운 항목은 본문에 반드시 들어가고, 비워둔 항목은 AI가 지어내지 않습니다.",
                     size=fs(11, scale), color=BRAND_COLORS["text_muted"])] + rows,
            spacing=8,
        )
        controls += collapsible(label, body, initially_open=bool(filled_n))

    # --- 콘텐츠 모드 -----------------------------------------------------------
    def on_mode_change(e: ft.Event) -> None:
        mode_caption.value = content_mode.describe(mode_group.value)
        mode_caption.update()

    mode_group.on_change = on_mode_change

    controls += [
        ft.Row([ft.Icon(ft.Icons.TUNE, size=16, color=BRAND_COLORS["primary"]),
                ft.Text("콘텐츠 모드", font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD, size=fs(13, scale))], spacing=6),
        mode_group,
        mode_caption,
    ]

    # --- 글 유형 ---------------------------------------------------------------
    type_caption = ft.Text(
        post_types.TYPES[campaign["post_type"]]["caption"] if campaign.get("post_type") in post_types.TYPES
        else "정하지 않으면 글 구조를 AI에게 맡기고, 문의 푸터(전화·주소)도 붙이지 않습니다.",
        size=fs(11, scale), color=BRAND_COLORS["text_muted"])
    type_group = ft.RadioGroup(
        value=post_types.normalize(campaign.get("post_type")),
        content=ft.Row(
            [ft.Radio(value=post_types.AUTO, label="자동")]
            + [ft.Radio(value=k, label=post_types.TYPES[k]["label"]) for k in post_types.ORDER], wrap=True),
    )

    def on_type_change(e: ft.Event) -> None:
        type_caption.value = (post_types.TYPES[type_group.value]["caption"] if type_group.value in post_types.TYPES
                              else "정하지 않으면 글 구조를 AI에게 맡기고, 문의 푸터(전화·주소)도 붙이지 않습니다.")
        type_caption.update()

    type_group.on_change = on_type_change
    controls += [
        ft.Row([ft.Icon(ft.Icons.CATEGORY_OUTLINED, size=16, color=BRAND_COLORS["primary"]),
                ft.Text("글 유형", font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD, size=fs(13, scale))], spacing=6),
        type_group,
        type_caption,
    ]

    # --- 웹 검색 자료 보강(선택) ----------------------------------------------
    # 글마다 켜고 끈다. 처음 값은 ⚙️ 설정 → 📣 생성 채널의 기본값(ai_workers/web_research.py).
    web_ok, web_why = web_research.available()
    web_switch = ft.Switch(label="웹 검색으로 자료 보강", value=web_ok and web_research.enabled_for(campaign),
                           disabled=not web_ok)
    controls += [
        web_switch,
        ft.Text(("만들기 전에 구글 검색으로 주제의 최근 통계·공공 제도·심리교육 자료를 찾아 글에 근거로 녹입니다. "
                 "출처는 결과에 표시되니 숫자·기관 이름을 확인하세요. 비용: 글자 토큰 + " + web_research.PRICE_NOTE + ".")
                if web_ok else web_why,
                size=fs(11, scale), color=BRAND_COLORS["text_muted"]),
    ]

    # --- 글 품질(블로그 초안의 모델·생각) ----------------------------------------
    # 글마다 고른다. 처음 값은 ⚙️ 설정 → 📣 생성 채널의 기본값(ai_workers/write_quality.py). 고르면 바로 저장 —
    # [수정 요청해서 다시 쓰기]도 이 값을 쓰므로 [저장]을 누르지 않아도 같은 값이어야 한다.
    quality_note = ft.Column(spacing=2)

    def fill_quality_note(level: str) -> None:
        quality_note.controls = [ft.Text("⚠️ " + w, size=fs(11, scale), color="#B3261E") for w in write_quality.warnings(level)]
        quality_note.controls.append(ft.Text(write_quality.summary(level), size=fs(11, scale), color=BRAND_COLORS["text_muted"]))

    fill_quality_note(write_quality.level_for(campaign))
    quality_dd = ft.Dropdown(
        label="글 품질 (블로그 초안)", width=320, dense=True, value=write_quality.level_for(campaign),
        options=[ft.DropdownOption(key=k, text=t) for k, t in write_quality.options()],
    )

    def on_quality(e: ft.Event) -> None:
        level = quality_dd.value or write_quality.DEFAULT
        repo.update_campaign(campaign_id, write_quality=level)
        fill_quality_note(level)
        quality_note.update()

    quality_dd.on_select = on_quality
    controls += [
        quality_dd,
        quality_note,
        ft.Text("검수·태그·사진 설명·카드뉴스·쇼츠는 글 품질과 관계없이 기본 모델로 만듭니다. 단계마다 쓰는 모델은 "
                "⚙️ 설정 → 📣 생성 채널에서 바꿉니다.",
                size=fs(10, scale), color=BRAND_COLORS["text_muted"]),
    ]

    # --- 원고 서식 강도 (요청 4) ------------------------------------------------
    kit_design = formatting.resolve(None, brand_kit)
    strength_group = ft.RadioGroup(
        value=campaign.get("design_strength") or "",
        content=ft.Row(
            [ft.Radio(value="", label=f"킷 기본 ({formatting.STRENGTHS[kit_design['strength']]['label']})")]
            + [ft.Radio(value=k, label=formatting.STRENGTHS[k]["label"]) for k in formatting.STRENGTH_ORDER],
            wrap=True,
        ),
    )
    controls += [
        ft.Row([ft.Icon(ft.Icons.FORMAT_PAINT_OUTLINED, size=16, color=BRAND_COLORS["primary"]),
                ft.Text(f"원고 서식 — 템플릿 {formatting.TEMPLATES[kit_design['template']]['label']} (브랜드 킷에서 변경)",
                        font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD, size=fs(13, scale))], spacing=6),
        strength_group,
        ft.Text("소제목·굵게·형광·인용구·구분선·요약 박스를 초안과 같은 호출에서 함께 만듭니다. "
                "컴플라이언스 검수는 서식 없는 본문 그대로 합니다.", size=fs(10, scale), color=BRAND_COLORS["text_muted"]),
    ]

    # --- 사진 업로드 -----------------------------------------------------------
    attached = list(campaign.get("storage_file_paths") or [])
    photo_row = ft.Row(wrap=True, spacing=8)
    cost_box = ft.Container()
    upload_status = ft.Text("", size=fs(11, scale), color="#B3261E")

    def _render_photos() -> None:
        photo_row.controls = []
        for idx, rel in enumerate(attached):
            def on_remove(e: ft.Event, rel=rel) -> None:
                attached.remove(rel)
                repo.update_campaign(campaign_id, storage_file_paths=attached)
                _render_photos()
                _render_cost()
                photo_row.update()
                cost_box.update()

            photo_row.controls.append(
                ft.Column(
                    [
                        ft.Container(
                            content=image_or_placeholder(str(storage.abs_path(rel)), 90, 90, fit=ft.BoxFit.COVER),
                            width=90, height=90, border_radius=8, clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                            border=ft.Border.all(1, "#E8DFD4"),
                        ),
                        ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, icon_size=16, on_click=on_remove),
                    ],
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=2,
                )
            )
        if not attached:
            photo_row.controls.append(ft.Text("첨부된 사진이 없습니다.", size=fs(11, scale), color=BRAND_COLORS["text_muted"]))

    def _render_cost() -> None:
        if not attached:
            cost_box.content = None
            return
        est = vision.preview_cost(attached)
        preset = vision.QUALITY_PRESETS.get(est["quality"], {})
        cost_box.content = ft.Container(
            content=ft.Text(
                f"🪙 이미지 분석 예상 비용 — 사진 {est['images']}장 중 {est['cached']}장은 캐시 적중(비용 0), "
                f"{est['to_analyze']}장만 분석. 예상 입력 토큰 약 {est['est_tokens']:,} "
                f"(화질 {preset.get('label', est['quality'])}, 장당 {est.get('per_image', 0)}토큰)",
                size=fs(11, scale), color=BRAND_COLORS["text_muted"],
            ),
            bgcolor="#F3F1EC", padding=8, border_radius=6,
        )

    async def on_pick_photos(e: ft.Event) -> None:
        files = await ft.FilePicker().pick_files(
            allow_multiple=True,
            with_data=True,
            file_type=ft.FilePickerFileType.CUSTOM,
            allowed_extensions=["jpg", "jpeg", "png", "webp", "heic"],
        )
        if not files:
            return
        added = False
        for f in files:
            if not f.bytes:
                continue
            rel = storage.save_upload(f.bytes, f.name)
            if rel not in attached:
                attached.append(rel)
                added = True
        if added:
            _after_added(f"{len(files)}장 업로드했습니다.")

    def _after_added(done_msg: str) -> None:
        """새로 붙은 사진을 저장하고, 초안이 있으면 '사진 자리'에 넣은 뒤 화면을 갱신한다."""
        repo.update_campaign(campaign_id, storage_file_paths=attached)
        # 초안을 만든 뒤 올린 사진은 '📷 사진 자리' 표시가 있던 곳에 차례로 넣습니다(AI 호출 없음).
        fresh = repo.get_campaign(campaign_id) or {}
        if (fresh.get("content") or "").strip():
            new_content, new_fmt, placed = formatting.fill_photo_hints(
                fresh["content"], fresh.get("content_format"), attached,
            )
            if placed:
                repo.update_campaign(campaign_id, content=new_content, content_format=new_fmt)
                left = len(formatting.unplaced_photos(new_content, attached))
                page.show_dialog(ft.SnackBar(ft.Text(
                    f"📷 사진 {placed}장을 '사진 자리'에 넣고 그 표시를 지웠습니다."
                    + (f" 자리가 없는 사진 {left}장은 게시할 때 글 끝에 붙습니다." if left else "")
                )))
                reload()
                return
        upload_status.color = "#1B6E3C"
        upload_status.value = done_msg
        _render_photos()
        _render_cost()
        photo_row.update()
        cost_box.update()
        upload_status.update()

    VIDEO_NOTICE = ("동영상 한 편에서 대표 장면 한 컷을 뽑아 블로그 사진으로 쓰고, 영상 원본은 쇼츠용으로 저장합니다"
                    "(원래 소리는 쓰지 않습니다).\n\n올리기 전에 확인하세요.\n"
                    "· 내담자가 나오거나 내담자를 알아볼 수 있는 영상은 쓰지 않습니다.\n"
                    "· 얼굴·이름표·차량 번호판이 보이는 사람에게 게시 동의를 받았습니다.\n"
                    f"· 한 편은 {storage.MAX_VIDEO_MB}MB까지 올릴 수 있습니다.")

    async def pick_videos() -> None:
        prog = video_upload.UploadProgress(page, "동영상 올리기")
        frames_new: list[str] = []
        frame_fail: list[str] = []

        def frame_of(p, rel) -> None:      # 영상마다 대표 장면 1컷 → 블로그 사진
            frame = ffmpeg_tools.extract_frame(str(storage.abs_path(rel)))
            if frame:
                frames_new.append(storage.save_upload(frame, f"{os.path.splitext(p.name)[0]}_장면.jpg"))
            else:
                frame_fail.append(f"{p.name}: 대표 장면을 뽑지 못했습니다(FFmpeg 확인). 영상은 쇼츠용으로만 저장했습니다")

        try:
            picked = await video_upload.pick_videos(page, prog)
            if not picked:
                return
            saved, problems = await asyncio.to_thread(video_upload.save_all, picked, prog, frame_of)
        finally:
            prog.close()
        problems += frame_fail
        card_paths = list((repo.get_campaign(campaign_id) or {}).get("card_photo_paths") or [])
        videos = 0
        for rel in saved:
            if rel not in card_paths:
                card_paths.append(rel)
                videos += 1
        frames = 0
        for thumb in frames_new:
            if thumb not in attached:
                attached.append(thumb)
                frames += 1
        if videos:
            repo.update_campaign(campaign_id, card_photo_paths=card_paths)
        if videos or frames:
            _after_added(f"✅ 동영상 {videos}편을 올리고 대표 장면 {frames}컷을 블로그 사진으로 넣었습니다. 영상은 🃏 카드·쇼츠의 쇼츠 장면에서 고릅니다."
                         + "".join(f" ⚠️ {p}" for p in problems))
        else:
            upload_status.color = "#B3261E"
            upload_status.value = "새로 올린 동영상이 없습니다(이미 올린 영상이면 다시 넣지 않습니다). " + " ".join(problems)
            upload_status.update()

    def on_pick_videos(e: ft.Event) -> None:
        confirm(page, "동영상 올리기", VIDEO_NOTICE, lambda: page.run_task(pick_videos), ok_label="확인하고 올리기", danger=False)

    def on_pick_from_vault(e: ft.Event) -> None:
        def _apply(items: list[dict]) -> None:
            added = 0
            for it in items:
                rel = it.get("rel_path") or ""
                if rel and rel not in attached:
                    attached.append(rel)
                    repo.increment_asset_usage(rel)
                    added += 1
            if added:
                _after_added(f"보관함에서 {added}장을 불러왔습니다.")

        open_vault_picker(page, state, multi=True, title="이미지 보관함에서 블로그 사진 고르기", on_pick=_apply,
                          campaign_id=campaign_id)

    _render_photos()
    _render_cost()

    controls += [
        ft.Row([
            ft.Icon(ft.Icons.PHOTO_LIBRARY_OUTLINED, size=16, color=BRAND_COLORS["primary"]),
            ft.Text("사진", font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD, size=fs(13, scale)),
            ft.OutlinedButton("사진 추가 (1280px JPEG로 자동 축소 저장)", icon=ft.Icons.UPLOAD_FILE, on_click=on_pick_photos),
            ft.OutlinedButton("보관함에서 고르기", icon=ft.Icons.COLLECTIONS_OUTLINED, on_click=on_pick_from_vault),
            ft.OutlinedButton("동영상 추가 (대표 장면 → 블로그 사진)", icon=ft.Icons.VIDEO_CALL, on_click=on_pick_videos),
        ], wrap=True, spacing=6),
        photo_row,
        upload_status,
        cost_box,
    ]

    # --- AI 이미지로 사진 자리 채우기(선택) --------------------------------------
    # 사진을 올리지 않으면 본문에 '사진 자리'(어떤 사진을 넣으면 좋은지) 표시가 남는다. 그건 그대로 두고,
    # 사용자가 원할 때만 그 설명으로 AI 이미지를 만들어 넣는다(비용 확인 창을 거침).
    has_body = bool((campaign.get("content") or "").strip())
    ai_est = blog_images.plan(campaign) if has_body else None
    ai_status = ft.Text("", size=fs(11, scale))
    ai_spinner = ft.ProgressRing(width=16, height=16, stroke_width=2, visible=False)
    ai_button = ft.OutlinedButton(
        "사진 자리를 AI 이미지로 채우기", icon=ft.Icons.AUTO_AWESOME,
        disabled=not (ai_est and ai_est["count"] and ai_est["model"] is not None),
    )

    def _run_ai_images(scenes: "dict | None" = None, look: "str | None" = None) -> None:
        ai_button.disabled = True
        ai_button.update()
        ai_spinner.visible = True
        ai_spinner.update()
        ai_status.value = "⏳ AI 이미지를 만드는 중입니다… (장당 10~30초)"
        ai_status.color = BRAND_COLORS["text_muted"]
        ai_status.update()

        def _work() -> None:
            try:
                res = blog_images.generate(campaign_id, scenes=scenes, look=look)
            except Exception as exc:  # noqa: BLE001
                ai_status.value = f"❌ 실패: {exc}"
                ai_status.color = "#B3261E"
                ai_spinner.visible = False
                ai_button.disabled = False
                ai_spinner.update()
                ai_button.update()
                ai_status.update()
                return
            msg = f"✅ AI 이미지 {res['made']}장을 사진 자리에 넣었습니다."
            if res["failed"]:
                msg += f" (실패: {res['failed'][0][1]} — 만든 장까지만 넣었고 남은 자리 표시는 그대로입니다)"
            if res["made"]:
                msg += " 네이버에 게시할 때 'AI 활용 콘텐츠' 표시가 필요한지 확인하세요."
            ai_status.value = msg
            ai_status.color = "#1B6E3C" if res["made"] else "#B3261E"
            ai_spinner.visible = False
            ai_spinner.update()
            ai_status.update()
            if res["made"]:
                time.sleep(0.8)
                reload()
            else:
                ai_button.disabled = False
                ai_button.update()

        page.run_thread(_work)

    def on_ai_images(e: ft.Event) -> None:
        cur = repo.get_campaign(campaign_id) or {}
        est = blog_images.plan(cur)
        # 사진 자리마다 장면 설명을 보여 주고 고쳐 쓸 수 있게 한다(고친 자리는 쓴 그대로 그림).
        fields = [ft.TextField(label=f"{n}번째 사진 자리", value=cap, dense=True, multiline=True, max_lines=3, width=520)
                  for n, cap in enumerate(blog_images.slot_captions(cur), 1)]

        look_dd = image_look.dropdown()

        def go(_e: ft.Event) -> None:
            originals = blog_images.slot_captions(repo.get_campaign(campaign_id) or {})
            scenes = {k: (f.value or "").strip() for k, f in enumerate(fields)
                      if (f.value or "").strip() and (f.value or "").strip() != (originals[k] if k < len(originals) else "")}
            page.pop_dialog()
            _run_ai_images(scenes, image_look.take(look_dd))

        page.show_dialog(ft.AlertDialog(
            modal=True, title=ft.Text("AI 이미지를 만들까요?"),
            content=ft.Column([
                ft.Text(blog_images.describe(est) + "\n실행하면 사용 기록에 남고 비용이 발생할 수 있습니다. "
                        "사람 얼굴·글자는 그리지 않는 그림이며, 실제 현장 사진이 아닙니다."),
                look_dd,
                ft.Text(image_look.NOTE, size=fs(11, scale), color=BRAND_COLORS["text_muted"]),
                ft.Text("장면 설명 (고쳐 쓴 자리는 쓴 그대로 그리고, 그대로 둔 자리는 글 내용에 맞춰 새 장면을 정합니다)",
                        size=fs(11, scale), weight=ft.FontWeight.BOLD),
                *fields,
            ], tight=True, spacing=8, width=520, height=(215 + 72 * len(fields)) * max(1.0, scale), scroll=ft.ScrollMode.AUTO),
            actions=[ft.TextButton("취소", on_click=lambda _e: page.pop_dialog()), ft.FilledButton("만들기", on_click=go)],
        ))

    ai_button.on_click = on_ai_images
    controls += [
        ft.Row([ai_button, ai_spinner]),
        ft.Text(blog_images.describe(ai_est) if ai_est else "글을 만들고 나면, 사진 자리에 AI 이미지를 넣을 수 있습니다(선택 · 비용 발생).",
                size=fs(10, scale), color=BRAND_COLORS["text_muted"]),
        ai_status,
    ]

    # --- 저장 / 생성 ------------------------------------------------------------
    gen_status = ft.Text("", size=fs(12, scale))
    # run_pipeline 도중 gen_status.value를 계속 갱신해도 이 Flet 버전은
    # page.run_thread 안에서 부른 control.update()를 제때 화면에 반영하지
    # 못한다(다른 창을 클릭해야 밀린 게 한꺼번에 나타나는 것까지 확인됨 —
    # flet-dev/flet#6847과 같은 부류의 버그). ProgressRing의 회전 애니메이션은
    # 일단 화면에 뜨고 나면 Flutter 쪽에서 자체적으로 계속 도는 것이라 이
    # 문제를 아예 타지 않는다 — 그래서 "지금 뭔가 진행 중이다"는 스피너로,
    # 어떤 단계인지는(라이브로는 안 되니) 끝났을 때 한 번에 보여주는 로그로
    # 나눠서 알려준다.
    gen_spinner = ft.ProgressRing(width=16, height=16, stroke_width=2, visible=False)

    def _collect_sheet_values() -> dict:
        out = {}
        for column, field_map in sheet_fields.items():
            sheet = factsheet.NOTICE if column == "notice_fields" else factsheet.PRODUCT
            out[column] = factsheet.clean(sheet, {k: tf.value for k, tf in field_map.items()})
        return out

    def on_save(e: ft.Event) -> None:
        repo.update_campaign(
            campaign_id, title=title_field.value.strip() or None, memo=memo_field.value,
            content_mode=mode_group.value, post_type=type_group.value or None,
            design_strength=strength_group.value or None, **_collect_sheet_values(),
            **({"web_research": bool(web_switch.value)} if web_ok else {}),
        )
        gen_status.value = "💾 저장했습니다."
        gen_status.color = "#1B6E3C"
        gen_status.update()
        refresh_sim()

    _guard(page, "제목·메모",
           lambda: ((title_field.value or "").strip() != (campaign.get("title") or "").strip()
                    or (memo_field.value or "") != (campaign.get("memo") or "")),
           on_save)

    # 다른 화면에 갔다 돌아오면 이 편집기는 새로 만들어지므로, "생성 중 버튼 비활성"은 화면 상태가
    # 아니라 DB의 status로 판단한다 — 그러지 않으면 같은 글에 생성이 두 번 돈다
    # (content_writer도 repo.begin_processing으로 한 번 더 막는다).
    is_processing = campaign.get("status") == "processing"
    can_generate = bool(memo_field.value.strip() or campaign.get("source_url")) and not is_processing
    generate_button = ft.FilledButton("만들기", icon=ft.Icons.AUTO_AWESOME, disabled=not can_generate, expand=True)
    # 이번에 만들 것 — 기본값은 ⚙️ 설정 → 📣 생성 채널의 '기본 생성 대상'. 글마다 바꿔서 만들 수 있다.
    out_defaults = set(outputs.default_outputs())
    out_checks = {key: ft.Checkbox(label=label, value=key in out_defaults) for key, label in outputs.OUTPUT_LABELS.items()}
    one_card_switch = ft.Switch(label="카드뉴스는 1장만 (한 장 카드)", value=False)
    generate_hint = ft.Text(
        "⏳ 이 콘텐츠는 지금 생성·수정 중입니다. 끝난 뒤 다시 열면 결과가 보입니다."
        if is_processing
        else "메모를 입력하거나 뉴스 기사를 연결해야 초안을 생성할 수 있습니다.",
        size=fs(11, scale), color=BRAND_COLORS["text_muted"], visible=not can_generate,
    )

    def on_memo_change(e: ft.Event) -> None:
        # generate_button은 이 화면을 처음 열 때의 memo_field 값으로 딱 한 번만
        # disabled가 정해진다 — on_change 없이는 메모를 입력해도 버튼이 계속
        # 비활성 상태로 굳어 있어 클릭할 수 없는 것처럼 보인다.
        now_can_generate = bool(memo_field.value.strip() or campaign.get("source_url")) and not is_processing
        generate_button.disabled = not now_can_generate
        generate_hint.visible = not now_can_generate
        generate_button.update()
        generate_hint.update()

    memo_field.on_change = on_memo_change

    def fill_photo_slots(cid: str, result: dict, on_progress) -> None:
        """만들기 전에 'AI 이미지로 채우기'를 골랐을 때: 블로그를 쓴 뒤·카드를 만들기 전에 사진 자리를 채운다
        (카드도 그 그림을 쓰게). 그림이 실패해도 글·카드는 계속 만든다."""
        on_progress("사진 자리를 AI 이미지로 채우는 중…")
        try:
            res = blog_images.generate(cid)
        except Exception as exc:  # noqa: BLE001 — 그림 실패가 글을 막지 않게
            result["notes"].append(f"AI 이미지를 만들지 못했습니다: {exc}")
            return
        if res["made"]:
            result["notes"].append(f"AI 이미지 {res['made']}장을 사진 자리에 넣었습니다(네이버 게시 때 'AI 활용' 표시 확인).")
        elif not res["failed"]:
            result["notes"].append("본문에 사진 자리가 없어 AI 이미지를 만들지 않았습니다.")
        if res["failed"]:
            result["notes"].append(f"AI 이미지 일부 실패: {res['failed'][0][1]} — 남은 사진 자리는 [사진 자리를 AI 이미지로 채우기]로 다시 시도하세요.")

    def on_generate(e: ft.Event, ai_fill: bool = False) -> None:
        repo.update_campaign(
            campaign_id, title=title_field.value.strip() or None, memo=memo_field.value,
            content_mode=mode_group.value, post_type=type_group.value or None,
            design_strength=strength_group.value or None, **_collect_sheet_values(),
            **({"web_research": bool(web_switch.value)} if web_ok else {}),
        )

        # LLM 호출은 몇 초~수십 초가 걸린다 — on_click은 Flet의 이벤트 루프
        # 위에서 그대로 실행되므로, 여기서 직접 블로킹 호출을 하면 그동안 앱
        # 전체가 멈춘 것처럼 보인다(다른 클릭도 안 먹고 진행 표시도 안 뜬다).
        # page.run_thread로 실제 작업을 별도 스레드로 돌려야 이벤트 루프가
        # 자유로워 화면이 계속 반응하고 progress도 실시간으로 반영된다.
        generate_button.disabled = True
        generate_button.update()
        gen_spinner.visible = True
        gen_spinner.update()
        gen_status.value = "⏳ 생성 중입니다… (수십 초 정도 걸릴 수 있어요)"
        gen_status.color = BRAND_COLORS["text_muted"]
        gen_status.update()

        # 단계별 메시지는 여기 담아뒀다가 끝났을 때(성공/실패 어느 쪽이든
        # 한 번은 확실히 반영되는 시점에) 한 번에 보여준다 — 위 스피너 주석
        # 참고.
        progress_log = ["⏳ 시작하는 중…"]

        def on_progress(msg: str) -> None:
            progress_log.append(f"⏳ {msg}")

        chosen = {k for k, cb in out_checks.items() if cb.value}

        def _work() -> None:
            try:
                made = outputs.run_outputs(
                    campaign_id, [k for k, cb in out_checks.items() if cb.value],
                    one_card=bool(one_card_switch.value and out_checks["cards"].value), progress=on_progress,
                    after_blog=(lambda result: fill_photo_slots(campaign_id, result, on_progress)) if ai_fill else None,
                )
            except Exception as exc:  # noqa: BLE001
                # reload()를 부르지 않는다 — 곧바로 부르면 지금 막 띄운 이
                # 실패 메시지가 눈에 보이기도 전에 화면 전체가 새로 그려지며
                # 사라진다(이 화면을 처음 열 때의 빈 상태로). 실패했을 때는
                # 새로 보여줄 콘텐츠도 없으니 다시 그릴 이유도 없다.
                progress_log.append(f"❌ 실패: {exc}")
                if state is not None and state.current_view != "워크벤치":   # 다른 메뉴에 있으면 돌아왔을 때 보이게
                    state.notices[campaign_id] = {"text": f"❌ 만들기 실패: {exc}", "cards": False}
                gen_status.value = "\n".join(progress_log)
                gen_status.color = "#B3261E"
                gen_spinner.visible = False
                generate_button.disabled = not (memo_field.value.strip() or campaign.get("source_url"))
                try:
                    gen_spinner.update()
                    generate_button.update()
                    gen_status.update()
                except Exception:  # noqa: BLE001 — 화면을 떠났으면 무시
                    pass
                return
            summary = "✅ 만들었습니다: " + ", ".join(made["made"]) + "".join(f"\n· {n}" for n in made["notes"])
            if state is not None:   # 화면을 다시 그려도(또는 다른 메뉴에 갔다 와도) 완료 안내가 남게
                state.notices[campaign_id] = {"text": summary, "cards": bool(chosen & {"cards", "shorts"})}
            gen_status.value = summary
            gen_status.color = "#1B6E3C"
            gen_spinner.visible = False
            try:
                gen_spinner.update()
                gen_status.update()
            except Exception:  # noqa: BLE001 — 그사이 다른 메뉴로 갔으면 화면이 없다
                pass
            # 성공 경로에서는 버튼을 다시 활성화하지 않는다(비활성 상태 그대로
            # 둔다) — 곧바로 reload()가 이 버튼 자체를 새로 만든 것으로
            # 통째로 갈아 끼우므로, 여기서 활성화했다가 아래 sleep 동안
            # 사용자가 한 번 더 눌러버리면 reload()가 그 두 번째 실행이 쓰던
            # 컨트롤을 화면에서 떼어내며 조용히 죽는 레이스가 생긴다.
            # 성공했을 때는 새로 생성된 콘텐츠 섹션을 보여주기 위해 화면
            # 전체를 다시 그려야 한다 — 그 전에 위 완료 메시지가 잠깐이라도
            # 눈에 보일 시간을 준다.
            # 사용자가 그사이 다른 메뉴로 갔으면 끌고 오지 않는다(완료 안내는 워크벤치에 돌아오면 보인다).
            on_workbench = state is None or state.current_view == "워크벤치"
            if not on_workbench or (state is not None and state.current_campaign_id != campaign_id):
                return
            time.sleep(0.8)
            if open_studio and "blog" not in chosen and chosen & {"cards", "shorts"}:
                open_studio()    # 카드·쇼츠만 만들었으면 워크벤치에 볼 것이 없으니 그림을 크게 보는 화면으로
            else:
                reload()         # 블로그를 만들었으면 여기 남아 결과(맨 위 완료 안내)를 보여 준다

        page.run_thread(_work)

    def on_generate_guarded(e: ft.Event) -> None:
        """이미 만든 결과가 있으면, 덮어쓰기 전에 무엇이 바뀌는지 알리고 묻는다(직접 고친 본문·카드 문구를 잃지 않게)."""
        cur = repo.get_campaign(campaign_id) or {}
        chosen = {k for k, cb in out_checks.items() if cb.value}
        lost = []
        if "blog" in chosen and (cur.get("content") or "").strip():
            lost.append("블로그 본문(직접 고친 내용 포함)·인스타 캡션·발행 태그")
        if chosen & {"cards", "shorts"} and cur.get("card_storyboard"):
            lost.append("카드 문구(다듬은 내용 포함)·쇼츠 대본")
        if not lost:
            ask_photos(e)
            return
        confirm(page, "다시 만들까요?", "이미 만든 아래 내용이 새로 만든 것으로 바뀝니다.\n· " + "\n· ".join(lost)
                + "\n\n일부만 다시 만들려면 '이번에 만들 것'에서 체크를 조정하세요.",
                lambda: ask_photos(e), ok_label="다시 만들기")

    def ask_photos(e: ft.Event) -> None:
        """블로그를 사진 없이 만들 때: 글을 쓴 뒤 사진 자리를 AI 이미지로 채울지 먼저 묻는다(이미지 모델이 없으면 묻지 않음)."""
        cur = repo.get_campaign(campaign_id) or {}
        info = blog_images.upfront(cur) if out_checks["blog"].value else None
        if info is None:
            on_generate(e)
            return

        look_dd = image_look.dropdown()

        def pick(fill: bool) -> None:
            if fill:
                image_look.take(look_dd)    # 만들 때는 저장한 값을 쓴다(blog_images.generate)
            page.pop_dialog()
            on_generate(e, ai_fill=fill)

        page.show_dialog(ft.AlertDialog(
            modal=True, title=ft.Text("사진 없이 만들까요?"),
            content=ft.Column([ft.Text("올린 사진이 없습니다. 그대로 만들면 본문에 '📷 사진 자리'(어떤 사진을 넣으면 좋은지) 표시가 남고, "
                            "나중에 사진을 올리거나 AI 이미지로 채울 수 있습니다.\n\n"
                            "• AI 이미지로 채우기: " + blog_images.describe_upfront(info)
                            + "\n  사람 얼굴·글자는 그리지 않는 그림이며 실제 현장 사진이 아닙니다.\n"
                            "• 현장 후기라면 실제 사진을 먼저 올리는 것을 권합니다(위 사진 영역)."),
                look_dd,
                ft.Text(image_look.NOTE, size=fs(11, scale), color=BRAND_COLORS["text_muted"]),
            ], tight=True, spacing=8, width=520, height=290 * max(1.0, scale), scroll=ft.ScrollMode.AUTO),
            actions=[ft.TextButton("사진 먼저 올리기", on_click=lambda _e: page.pop_dialog()),
                     ft.OutlinedButton("사진 자리 안내만", on_click=lambda _e: pick(False)),
                     ft.FilledButton("AI 이미지로 채우기", on_click=lambda _e: pick(True))],
        ))

    generate_button.on_click = on_generate_guarded
    budget_warning = repo.budget_message()
    if budget_warning:
        controls.append(_status_box(budget_warning, scale, "warning"))
    controls += [
        ft.Text("이번에 만들 것", weight=ft.FontWeight.BOLD, size=fs(13, scale)),
        ft.Row([*out_checks.values(), one_card_switch], spacing=12, wrap=True),
        ft.Text("블로그를 함께 만들면 그 본문으로 카드·쇼츠를 만들고, 블로그 없이 만들면 메모로 만듭니다. 쇼츠는 카드에서 대본을 "
                "만들며(카드뉴스를 끄면 카드는 이미지 없이 기획만), 영상 만들기·AI 이미지는 비용 확인을 거쳐 각 탭에서 합니다.",
                size=fs(10, scale), color=BRAND_COLORS["text_muted"]),
        ft.Row([
            ft.OutlinedButton("저장", icon=ft.Icons.SAVE_OUTLINED, on_click=on_save, expand=True),
            generate_button,
        ]),
        ft.Row([gen_spinner, gen_status], spacing=8),
        generate_hint,
    ]

    # --- 생성된 콘텐츠 -----------------------------------------------------------
    split = len(controls)       # 여기까지가 '입력·설정', 이 아래가 '결과'
    studio_row = ft.Row([
        ft.FilledButton("카드·쇼츠 열기", icon=ft.Icons.COLLECTIONS_OUTLINED, on_click=lambda e: open_studio() if open_studio else None),
        ft.Text("카드뉴스·쇼츠는 왼쪽 메뉴의 카드·쇼츠 화면에서 그림을 크게 보며 만듭니다.", size=fs(11, scale), color=BRAND_COLORS["text_muted"]),
    ], spacing=10, wrap=True)
    if campaign.get("content"):
        controls.append(ft.Divider(color=SURFACE["border"]))
        controls.append(ft.Row([ft.Icon(ft.Icons.ARTICLE_OUTLINED, size=18, color=BRAND_COLORS["primary"]),
                                ft.Text("생성된 콘텐츠", font_family=FONT_BOLD, weight=ft.FontWeight.BOLD, size=fs(14, scale))], spacing=6))
        controls += _publish_check_box(campaign, scale)
        controls.append(_build_channel_tabs(page, campaign, title_field, scale, reload, refresh_sim))
        controls += _build_format_section(page, campaign, scale, reload, refresh_sim, strength_group)

        controls.append(ft.Divider())

        def do_queue() -> None:
            repo.update_campaign(campaign_id, status="ready_to_publish")
            queue_status.value = "🚀 게시 대기열에 넣었습니다. [네이버 게시] 화면에서 진행하세요."
            queue_status.update()

        def on_queue(e: ft.Event) -> None:
            warn = [t for lv, t in publish_checks(repo.get_campaign(campaign_id) or campaign) if lv == "warn"]
            if not warn:
                do_queue()
                return
            confirm(page, "확인할 것이 남아 있습니다", "· " + "\n· ".join(warn) + "\n\n그래도 게시 대기열에 넣을까요?",
                    do_queue, ok_label="그래도 넣기", danger=False)

        def on_regenerate_guarded(e: ft.Event) -> None:
            confirm(page, "블로그만 다시 만들까요?",
                    "지금 본문(직접 고친 내용 포함)·인스타 캡션·발행 태그가 새로 만든 것으로 바뀝니다. 카드·쇼츠는 그대로입니다.",
                    lambda: on_regenerate(e), ok_label="다시 만들기")

        def on_regenerate(e: ft.Event) -> None:
            # on_generate와 같은 이유로 별도 스레드에서 돌린다 — 그러지 않으면
            # LLM 호출이 끝날 때까지 앱 전체가 멈춘 것처럼 보인다.
            regenerate_button.disabled = True
            regenerate_button.update()
            queue_spinner.visible = True
            queue_spinner.update()
            queue_status.value = "⏳ 생성 중입니다… (수십 초 정도 걸릴 수 있어요)"
            queue_status.update()

            progress_log = ["⏳ 시작하는 중…"]

            def on_progress(msg: str) -> None:
                progress_log.append(f"⏳ {msg}")

            def _work() -> None:
                try:
                    run_pipeline(campaign_id, progress=on_progress)
                except Exception as exc:  # noqa: BLE001
                    # 바로 reload()하면 이 실패 메시지가 보이기도 전에 화면이
                    # 다시 그려지며 사라진다 — on_generate와 같은 이유.
                    progress_log.append(f"❌ 실패: {exc}")
                    queue_status.value = "\n".join(progress_log)
                    queue_status.color = "#B3261E"
                    queue_spinner.visible = False
                    queue_spinner.update()
                    regenerate_button.disabled = False
                    regenerate_button.update()
                    queue_status.update()
                    return
                queue_status.value = "✅ 완료"
                queue_status.color = "#1B6E3C"
                queue_spinner.visible = False
                queue_spinner.update()
                queue_status.update()
                # on_generate와 같은 이유로 성공 경로에서는 버튼을 다시
                # 활성화하지 않는다 — 곧 reload()가 이 버튼을 통째로 새로
                # 만든 것으로 갈아 끼운다.
                time.sleep(0.8)
                reload()

            page.run_thread(_work)

        queue_status = ft.Text("", size=fs(12, scale), color="#1B6E3C")
        queue_spinner = ft.ProgressRing(width=16, height=16, stroke_width=2, visible=False)
        regenerate_button = ft.OutlinedButton(
            "블로그만 다시 만들기", icon=ft.Icons.REFRESH, on_click=on_regenerate_guarded, expand=True, disabled=is_processing
        )
        controls += [
            ft.Row([
                ft.FilledButton("네이버 게시 대기열로", icon=ft.Icons.SEND_OUTLINED, on_click=on_queue, expand=True),
                regenerate_button,
            ]),
            ft.Row([queue_spinner, queue_status], spacing=8),
        ]

        # 본문을 고친 뒤(수정 반영·직접 편집) 인스타·X·쇼츠는 예전 본문 기준으로
        # 남는다. 예전엔 아무 표시가 없어서, 본문에서 고친 가격·날짜가 SNS에는
        # 옛 값 그대로 나갈 수 있었다.
        if (campaign.get("guardrail_report") or {}).get("sns_stale"):
            sns_status = ft.Text("", size=fs(12, scale))
            sns_spinner = ft.ProgressRing(width=16, height=16, stroke_width=2, visible=False)
            sns_button = ft.FilledButton("📣 SNS 채널 다시 만들기 (현재 본문 기준)", disabled=is_processing)

            def on_regen_sns(e: ft.Event) -> None:
                sns_button.disabled = True
                sns_button.update()
                sns_spinner.visible = True
                sns_spinner.update()
                sns_status.value = "⏳ 켜 둔 SNS 채널과 발행 태그를 다시 만드는 중…"
                sns_status.color = BRAND_COLORS["text_muted"]
                sns_status.update()

                def _work() -> None:
                    try:
                        regenerate_sns(campaign_id)
                    except Exception as exc:  # noqa: BLE001
                        sns_status.value = f"❌ 실패: {exc}"
                        sns_status.color = "#B3261E"
                        sns_spinner.visible = False
                        sns_button.disabled = False
                        sns_spinner.update()
                        sns_button.update()
                        sns_status.update()
                        return
                    sns_status.value = "✅ 다시 만들었습니다."
                    sns_status.color = "#1B6E3C"
                    sns_spinner.visible = False
                    sns_spinner.update()
                    sns_status.update()
                    time.sleep(0.8)
                    reload()

                page.run_thread(_work)

            sns_button.on_click = on_regen_sns
            controls += [
                _status_box(
                    "📣 SNS 글이 수정 전 본문 기준입니다 — 본문에서 바꾼 날짜·가격·내용이 SNS에는 "
                    "반영돼 있지 않습니다. 게시 전에 다시 만드세요.",
                    scale, "warning",
                ),
                ft.Row([sns_button, sns_spinner, sns_status], spacing=8, wrap=True),
            ]

        controls += _build_report_controls(campaign, scale)

    # 방금 끝난 생성의 완료 안내(만든 것·주의 사항) — 다시 그려도 한 번은 맨 위에 보이게 하고, 보여 준 뒤 지운다.
    notice = (state.notices.pop(campaign_id, None) if state is not None else None)
    notice_box: list[ft.Control] = []
    if notice:
        failed = notice["text"].startswith("❌")
        row = [ft.Text(notice["text"], size=fs(12, scale), color="#B3261E" if failed else "#1B6E3C", expand=True)]
        if notice.get("cards") and open_studio and not failed:
            row.append(ft.FilledButton("카드·쇼츠에서 보기", icon=ft.Icons.COLLECTIONS_OUTLINED, on_click=lambda e: open_studio()))
        notice_box = [ft.Container(content=ft.Row(row, spacing=12, vertical_alignment=ft.CrossAxisAlignment.START),
                                   bgcolor="#FDECEA" if failed else "#E8F3EC", padding=12, border_radius=8)]

    if campaign.get("content"):
        # 글을 다 쓴 뒤에는 결과를 맨 위에 보여 주고, 메모·설정·다시 만들기는 접어 둔다(스크롤로 내려가지 않게).
        controls = (controls[:1]
                    + [_memo_panel(campaign, ft.Column(controls[1:split], spacing=10), scale, state)]
                    + [studio_row] + controls[split:])
    else:
        controls = controls[:split] + [studio_row] + controls[split:]
    controls = notice_box + controls
    return _scroll_pane(controls, spacing=10)


def _scroll_pane(controls: list, spacing: int) -> ft.Control:
    """세로로 내려가는 칸 하나. 더 내려갈 수 있다는 것이 보이게 스크롤 막대를 늘 띄우고, 막대가 버튼을 덮지 않게 오른쪽을 비운다."""
    return ft.Column([ft.Container(ft.Column(controls, spacing=spacing), padding=ft.Padding.only(right=16))],
                     scroll=ft.ScrollMode.ALWAYS, expand=True)


MEMO_HINT_KEY = "workbench_memo_hint_seen"


def memo_summary(campaign: dict) -> str:
    """접힌 메모 칸에 보여 줄 한 줄: 메모 앞부분 · 글 유형 · 사진 수 · 웹 검색."""
    memo = " ".join((campaign.get("memo") or "").split())
    parts = [f"“{memo[:46]}{'…' if len(memo) > 46 else ''}”" if memo else "메모 없음"]
    if campaign.get("post_type"):
        parts.append(post_types.label_of(campaign["post_type"]))
    n = len(campaign.get("storage_file_paths") or [])
    if n:
        parts.append(f"사진 {n}장")
    if web_research.enabled_for(campaign):
        parts.append("웹 검색 켬")
    return " · ".join(parts)


def _memo_panel(campaign: dict, body: ft.Control, scale: float, state: AppState | None) -> ft.Control:
    """글을 다 쓴 뒤 메모·설정을 접어 두는 칸. 예전에는 글자 버튼 한 줄이라 처음 쓰는 사람에게 메모가 사라진 것처럼
    보여서, 테두리 있는 카드로 메모 앞부분을 보여 주고 [고쳐서 다시 만들기] 버튼으로 펼친다. 펼친 상태는 글마다 기억한다."""
    cid = campaign["id"]
    opened = bool(state.memo_open.get(cid)) if state is not None else False
    hint_seen = bool(repo.get_app_state(MEMO_HINT_KEY, False))
    box = ft.Container(content=body, visible=opened, padding=ft.Padding.only(top=10))
    toggle_btn = ft.FilledButton("", icon=ft.Icons.EDIT_NOTE)
    hint = ft.Text("💡 글을 만들면 메모와 설정은 이 칸에 접어 둡니다. 메모를 고쳐 다시 만들려면 오른쪽 버튼을 누르세요.",
                   size=fs(11, scale), color="#8A5A2B", visible=not hint_seen and not opened)

    def paint() -> None:
        toggle_btn.content = "접기" if box.visible else "고쳐서 다시 만들기"
        toggle_btn.icon = ft.Icons.EXPAND_LESS if box.visible else ft.Icons.EDIT_NOTE
        # 접혀 있을 때는 눈에 띄는 브랜드 색(찾아야 하는 버튼), 펼쳤을 때는 흰 바탕에 테두리(닫기는 덜 중요)
        toggle_btn.bgcolor = SURFACE["card"] if box.visible else BRAND_COLORS["primary"]
        toggle_btn.color = BRAND_COLORS["primary"] if box.visible else ft.Colors.WHITE
        toggle_btn.icon_color = toggle_btn.color

    def toggle(e: ft.Event) -> None:
        box.visible = not box.visible
        if state is not None:
            state.memo_open[cid] = box.visible
        if box.visible and hint.visible:
            hint.visible = False
            repo.set_app_state(MEMO_HINT_KEY, True)
        paint()
        panel.update()

    toggle_btn.on_click = toggle
    paint()
    header = ft.Container(
        content=ft.Row([
            ft.Icon(ft.Icons.STICKY_NOTE_2_OUTLINED, color=BRAND_COLORS["primary"], size=22),
            ft.Column([
                ft.Text("내가 쓴 메모·설정", font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD, size=fs(13, scale)),
                ft.Text(memo_summary(campaign), size=fs(11, scale), color=BRAND_COLORS["text_muted"],
                        max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            ], spacing=2, expand=True),
            toggle_btn,
        ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        on_click=toggle, ink=True, border_radius=8,
    )
    panel = ft.Container(
        content=ft.Column([header, hint, box], spacing=6),
        bgcolor=SURFACE["subtle"], border=ft.Border.all(1, SURFACE["border_strong"]), border_radius=12,
        padding=ft.Padding.symmetric(horizontal=14, vertical=10),
    )
    return panel


def _tab_view(tabs: list) -> ft.Control:
    """탭 줄 + 고른 탭의 내용. 높이를 고정하지 않고 내용만큼 늘어나, 스크롤은 바깥 편집 화면 하나로만 한다
    (예전에는 높이 560의 탭 안에서 따로 스크롤돼 커서가 본문 위에 있으면 화면이 내려가지 않았다)."""
    panes = [ft.Container(content=tab, padding=10, visible=i == 0) for i, (_, tab) in enumerate(tabs)]
    body = ft.Column(panes, spacing=0)

    def on_change(e: ft.Event) -> None:
        picked = int(e.data)
        for i, pane in enumerate(panes):
            pane.visible = i == picked
        body.update()

    return ft.Tabs(
        length=len(tabs), on_change=on_change,
        content=ft.Column([ft.TabBar(tabs=[ft.Tab(label=label) for label, _ in tabs]), body], spacing=0),
    )


def _build_channel_tabs(page: ft.Page, campaign: dict, title_field: ft.TextField, scale: float, reload, refresh_sim) -> ft.Control:
    campaign_id = campaign["id"]

    # --- 네이버 본문 --------------------------------------------------------
    body_field = ft.TextField(
        label="본문",
        helper="[IMAGE: 경로] 줄을 옮기면 사진 위치가 바뀝니다 · **굵게** ==형광== ## 소제목 > 인용 --- 구분선을 직접 써도 됩니다",
        value=campaign.get("content") or "", multiline=True, min_lines=10, expand=True,
    )
    naver_tags_field = ft.TextField(label="발행 태그", value=" ".join(campaign.get("naver_hashtags") or []), expand=True)
    naver_status = ft.Text("", size=fs(12, scale), color="#1B6E3C")

    def on_save_naver(e: ft.Event) -> None:
        body = body_field.value or ""
        extra: dict = {}
        if formatting.has_markup(body):
            # 편집창에 직접 쓴 **굵게**·==형광==·## 소제목·> 인용·--- 은 서식 목록으로 옮기고 본문은 평문으로 둡니다.
            body, typed = formatting.extract(body)
            fmt = campaign.get("content_format") or {}
            design = formatting.resolve(campaign.get("design_strength"), repo.get_campaign_brand_kit(campaign))
            extra["content_format"] = formatting.finalize(
                body, list(fmt.get("items") or []) + typed, fmt.get("strength") or design["strength"],
                fmt.get("template") or design["template"], source=fmt.get("source") or "manual",
            )
            body_field.value = body
            body_field.update()
        body_changed = body.strip() != (campaign.get("content") or "").strip()
        repo.update_campaign(
            campaign_id, title=title_field.value.strip() or None, content=body,
            naver_hashtags=[t for t in naver_tags_field.value.split() if t.strip()], **extra,
        )
        if body_changed:
            repo.mark_sns_stale(campaign_id)
        naver_status.value = "저장했습니다."
        naver_status.update()
        refresh_sim()

    _guard(page, "블로그 본문·태그",
           lambda: ((body_field.value or "").strip() != (campaign.get("content") or "").strip()
                    or naver_tags_field.value.split() != list(campaign.get("naver_hashtags") or [])),
           on_save_naver)

    revise_field = ft.TextField(
        label="수정 요청", hint_text="예: 도입부를 더 친근한 말투로 바꾸고, 가격 이야기는 빼주세요.",
        multiline=True, min_lines=2, expand=True,
    )
    length_group = ft.RadioGroup(
        value="keep",
        content=ft.Row([ft.Radio(value=k, label=v["label"]) for k, v in LENGTH_MODES.items()]),
    )
    revise_status = ft.Text("", size=fs(12, scale))
    revise_spinner = ft.ProgressRing(width=16, height=16, stroke_width=2, visible=False)
    revise_button = ft.FilledButton("수정 반영", icon=ft.Icons.EDIT_OUTLINED, disabled=campaign.get("status") == "processing")

    def on_revise(e: ft.Event) -> None:
        repo.update_campaign(campaign_id, content=body_field.value)

        # on_generate와 같은 이유로 별도 스레드에서 돌린다.
        revise_button.disabled = True
        revise_button.update()
        revise_spinner.visible = True
        revise_spinner.update()
        revise_status.value = "⏳ 수정하고 있습니다…"
        revise_status.color = BRAND_COLORS["text_muted"]
        revise_status.update()

        progress_log = ["⏳ 시작하는 중…"]

        def on_progress(msg: str) -> None:
            progress_log.append(f"⏳ {msg}")

        def _work() -> None:
            try:
                revise_content(campaign_id, instruction=revise_field.value, length_mode=length_group.value, progress=on_progress)
            except Exception as exc:  # noqa: BLE001
                # 바로 reload()하면 이 실패 메시지가 보이기도 전에 화면이
                # 다시 그려지며 사라진다 — on_generate와 같은 이유.
                progress_log.append(f"❌ 실패: {exc}")
                revise_status.value = "\n".join(progress_log)
                revise_status.color = "#B3261E"
                revise_spinner.visible = False
                revise_spinner.update()
                revise_button.disabled = False
                revise_button.update()
                revise_status.update()
                return
            revise_status.value = "✅ 수정 완료"
            revise_status.color = "#1B6E3C"
            revise_spinner.visible = False
            revise_spinner.update()
            revise_status.update()
            # on_generate와 같은 이유로 성공 경로에서는 버튼을 다시
            # 활성화하지 않는다 — 곧 reload()가 이 버튼을 통째로 새로
            # 만든 것으로 갈아 끼운다.
            time.sleep(0.8)
            reload()

        page.run_thread(_work)

    revise_button.on_click = on_revise

    # 수정 요청은 그 글 한 편에만 적용된다 — 다음 초안은 브랜드 킷의 톤앤매너로 처음부터
    # 쓰기 때문에, "문장 짧게" 같은 요청을 매번 다시 적어야 했다(고객 문의로 확인된
    # 불편). 같은 요청을 버튼 하나로 톤앤매너 가이드에 영구 규칙으로 추가한다.
    save_rule_status = ft.Text("", size=fs(11, scale))

    def on_save_rule(e: ft.Event) -> None:
        rule = " ".join((revise_field.value or "").split())
        if not rule:
            save_rule_status.value = "위 [수정 요청] 칸에 남길 규칙을 먼저 적어주세요."
            save_rule_status.color = "#B3261E"
            save_rule_status.update()
            return
        # 위 편집기에서 킷을 바꿨을 수 있으므로 지금 연결된 킷을 다시 읽습니다.
        kit = repo.get_campaign_brand_kit(repo.get_campaign(campaign["id"]))
        added = repo.append_tone_rule(rule, kit_id=kit.get("id"))
        kit_name = kit.get("name") or ""
        save_rule_status.value = (
            f"✅ '{kit_name}' 킷의 톤앤매너 가이드에 추가했습니다. 이 킷으로 쓰는 다음 초안부터 항상 적용됩니다. "
            "(브랜드 킷 화면에서 고치거나 지울 수 있어요)"
            if added else "이미 톤앤매너 가이드에 있는 규칙입니다."
        )
        save_rule_status.color = "#1B6E3C"
        save_rule_status.update()

    save_rule_button = ft.OutlinedButton(
        "📌 이 요청을 브랜드 킷에 저장", on_click=on_save_rule,
        tooltip="이 글만이 아니라 같은 킷으로 만들 모든 초안에 이 요청을 적용합니다.",
    )

    naver_tab = ft.Column(
        [
            ft.Text(f"제목 · {len(title_field.value)}자", size=fs(11, scale), color=BRAND_COLORS["text_muted"]),
            ft.Text(title_field.value or "(제목 없음)", size=fs(18, scale), weight=ft.FontWeight.BOLD),
            ft.Row([body_field]),
            ft.Row([naver_tags_field]),
            ft.Row([ft.FilledButton("본문 저장", on_click=on_save_naver), naver_status]),
            *collapsible("📋 복사해서 네이버에 직접 붙여넣기", ft.Column([
                _copy_field("제목", title_field.value, page, scale),
                _rich_copy_button(campaign, scale),
                _copy_field("본문", body_field.value, page, scale, "[IMAGE: …] 자리에 해당 순서의 사진을 넣으면 됩니다"),
                _copy_field("발행 태그", naver_tags_field.value, page, scale),
            ], spacing=8)),
            ft.Divider(),
            ft.Text("✏️ 수정 요청해서 다시 쓰기", weight=ft.FontWeight.BOLD, size=fs(13, scale)),
            ft.Text(
                f"현재 {len(body_field.value)}자. 편집창 내용을 그대로 이어받아 고쳐 씁니다.",
                size=fs(11, scale), color=BRAND_COLORS["text_muted"],
            ),
            ft.Row([revise_field]),
            length_group,
            ft.Row([revise_button, save_rule_button], spacing=8, wrap=True),
            save_rule_status,
            ft.Text(
                "[✏️ 수정 반영]은 이 글 한 편에만 적용됩니다. 매번 같은 요청을 하고 있다면 "
                "[📌 브랜드 킷에 저장]으로 앞으로의 모든 초안에 적용하세요.",
                size=fs(10, scale), color=BRAND_COLORS["text_muted"],
            ),
            ft.Text("요청 없이 눌러도 맞춤법·오탈자 교정은 항상 실행됩니다.", size=fs(10, scale), color=BRAND_COLORS["text_muted"]),
            ft.Row([revise_spinner, revise_status], spacing=8),
        ],
        spacing=8,
    )

    # --- 인스타그램 --------------------------------------------------------
    ig_caption_field = ft.TextField(
        label="캡션 (첫 125자가 '더보기' 앞에 노출됩니다)",
        value=campaign.get("instagram_caption") or "", multiline=True, min_lines=8, expand=True,
    )
    ig_tags_field = ft.TextField(label="해시태그", value=" ".join(campaign.get("instagram_hashtags") or []), expand=True)
    ig_status = ft.Text("", size=fs(12, scale), color="#1B6E3C")

    def on_save_ig(e: ft.Event) -> None:
        repo.update_campaign(
            campaign_id, instagram_caption=ig_caption_field.value,
            instagram_hashtags=[t for t in ig_tags_field.value.split() if t.strip()],
        )
        ig_status.value = "저장했습니다."
        ig_status.update()
        refresh_sim()

    _guard(page, "인스타 캡션",
           lambda: ((ig_caption_field.value or "") != (campaign.get("instagram_caption") or "")
                    or ig_tags_field.value.split() != list(campaign.get("instagram_hashtags") or [])),
           on_save_ig)

    ig_tab = ft.Column(
        [
            ft.Row([ig_caption_field]),
            ft.Text(f"현재 {len(ig_caption_field.value)}자 — 훅은 앞 125자 안에 들어가야 합니다.", size=fs(11, scale), color=BRAND_COLORS["text_muted"]),
            ft.Row([ig_tags_field]),
            ft.Row([ft.FilledButton("캡션 저장", on_click=on_save_ig), ig_status]),
            *collapsible("📋 복사해서 인스타그램에 직접 붙여넣기", ft.Column([
                _copy_field("캡션", ig_caption_field.value, page, scale),
                _copy_field("해시태그", ig_tags_field.value, page, scale),
                _copy_field("캡션 + 해시태그 (한 번에)", f"{ig_caption_field.value}\n\n{ig_tags_field.value}".strip(), page, scale),
            ], spacing=8)),
        ],
        spacing=8,
    )

    # --- 쇼츠 --------------------------------------------------------
    script = campaign.get("shorts_script") or {}
    if script.get("scenes"):
        scene_controls: list[ft.Control] = [ft.Text(script.get("title", ""), weight=ft.FontWeight.BOLD, size=fs(13, scale))]
        for i, scene in enumerate(script["scenes"], start=1):
            scene_controls.append(ft.Text(f"CUT {i} — {scene.get('caption', '')}", size=fs(12, scale)))
            scene_controls.append(ft.Text(scene.get("shot", ""), size=fs(10, scale), color=BRAND_COLORS["text_muted"]))
        copy_children = [_copy_field("제목", script.get("title", ""), page, scale)]
        if script.get("hook"):
            copy_children.append(_copy_field("훅 (첫 3초)", script["hook"], page, scale))
        copy_children.append(_copy_field(
            "자막 전체",
            "\n".join(f"CUT {i}. {s.get('caption', '')}" for i, s in enumerate(script["scenes"], start=1)),
            page, scale,
        ))
        if script.get("hashtags"):
            copy_children.append(_copy_field("해시태그", " ".join(script["hashtags"]), page, scale))
        shorts_tab = ft.Column(
            scene_controls + collapsible("📋 복사해서 영상 편집기에 붙여넣기", ft.Column(copy_children, spacing=8)),
            spacing=8,
        )
    else:
        shorts_tab = ft.Text("쇼츠 구성안이 아직 없습니다.", size=fs(12, scale), color=BRAND_COLORS["text_muted"])

    # 꺼진 채널은 탭에서도 뺍니다 (⚙️ 설정 → 📣 생성 채널).
    active = set(enabled_channels(repo.get_app_settings()))
    tabs = [("네이버 본문", naver_tab)]
    for key, label, tab in (
        ("instagram", "인스타 캡션", ig_tab),
        ("shorts", "쇼츠 자막", shorts_tab),
    ):
        if key in active:
            tabs.append((label, tab))
    return _tab_view(tabs)


def _rich_copy_button(campaign: dict, scale: float) -> ft.Control:
    """서식 포함 본문을 HTML로 클립보드에 넣습니다(Windows 전용 CF_HTML — core/clipboard_utils)."""
    status = ft.Text("", size=fs(10, scale), color=BRAND_COLORS["text_muted"])

    def on_copy(e: ft.Event) -> None:
        from core.clipboard_utils import copy_html_to_clipboard

        fresh = repo.get_campaign(campaign["id"]) or campaign
        mode = (repo.get_app_state(formatting.NAVER_FORMAT_STATE_KEY) or {}).get("value") or formatting.DEFAULT_NAVER_FORMAT_MODE
        ok = copy_html_to_clipboard(formatting.naver_full_html(fresh.get("content") or "", fresh.get("content_format"), mode))
        status.value = ("✅ 서식 포함 본문을 복사했습니다. 네이버 에디터 본문에 붙여 넣고, [사진: …] 줄 자리에 사진을 넣으세요."
                        if ok else "이 PC에서는 서식 포함 복사를 할 수 없어 글자만 복사됐을 수 있습니다(Windows에서 동작).")
        status.update()

    return ft.Column([
        ft.OutlinedButton("🎨 서식 포함 본문 복사 (HTML)", icon=ft.Icons.CONTENT_COPY, on_click=on_copy),
        status,
    ], spacing=2)


def _build_format_section(page: ft.Page, campaign: dict, scale: float, reload, refresh_sim, strength_group) -> list[ft.Control]:
    """🎨 서식 — 붙은 서식 목록(지우기·굵게↔형광·인용구/구분선 모양), [서식 적용], [서식 모두 지우기]."""
    campaign_id = campaign["id"]
    content = campaign.get("content") or ""
    fmt = campaign.get("content_format") or {}
    items = fmt.get("items") or []
    _blocks, unmatched = formatting.bind(content, fmt)
    unmatched_ids = {i.get("id") for i in unmatched}
    status = ft.Text("", size=fs(12, scale))
    spinner = ft.ProgressRing(width=16, height=16, stroke_width=2, visible=False)

    def save(new_fmt: dict) -> None:
        repo.update_campaign(campaign_id, content_format=new_fmt)
        reload()

    rows: list[ft.Control] = []
    for item in items:
        iid = item.get("id")
        kind = item.get("type")
        text = item.get("text") or item.get("before") or item.get("caption") or item.get("start") or ""
        if kind == "divider":
            text = f"「{text[:30]}」 앞"
        elif kind == "box":
            text = f"「{(item.get('start') or '')[:20]}」 ~ 「{(item.get('end') or '')[:20]}」"
        elif kind == "photo_hint":
            text = f"{item.get('caption', '')}"
        extras: list[ft.Control] = []
        if kind in ("bold", "highlight"):
            other = "highlight" if kind == "bold" else "bold"
            extras.append(ft.TextButton(f"→ {formatting.type_label(other)}",
                                        on_click=lambda e, iid=iid, other=other: save(formatting.update_item(fmt, iid, type=other))))
        elif kind == "quote":
            dd = ft.Dropdown(value=item.get("style") or "quote", width=130, dense=True,
                             options=[ft.DropdownOption(key=k, text=v) for k, v in formatting.QUOTE_STYLES.items()])
            dd.on_select = lambda e, iid=iid, dd=dd: save(formatting.update_item(fmt, iid, style=dd.value))
            extras.append(dd)
        elif kind == "divider":
            dd = ft.Dropdown(value=item.get("style") or "line", width=120, dense=True,
                             options=[ft.DropdownOption(key=k, text=v) for k, v in formatting.DIVIDER_STYLES.items()])
            dd.on_select = lambda e, iid=iid, dd=dd: save(formatting.update_item(fmt, iid, style=dd.value))
            extras.append(dd)
        elif kind == "heading":
            other = 3 if int(item.get("level") or 2) == 2 else 2
            extras.append(ft.TextButton(f"→ H{other}", on_click=lambda e, iid=iid, other=other: save(formatting.update_item(fmt, iid, level=other))))
        missing = iid in unmatched_ids
        rows.append(ft.Row([
            ft.Text(f"{formatting.type_label(kind)}" + (f" H{item.get('level')}" if kind == "heading" else ""),
                    width=80, size=fs(11, scale), weight=ft.FontWeight.BOLD),
            ft.Text(text[:60] + (" (본문에서 못 찾음 — 적용 안 됨)" if missing else ""), size=fs(11, scale), expand=True,
                    color="#B3261E" if missing else None),
            *extras,
            ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, icon_size=16, tooltip="이 서식 지우기",
                          on_click=lambda e, iid=iid: save(formatting.remove_item(fmt, iid))),
        ], spacing=6))

    def on_apply(e: ft.Event) -> None:
        apply_button.disabled = True
        apply_button.update()
        spinner.visible = True
        spinner.update()
        status.value = "⏳ 본문은 그대로 두고 서식만 고르는 중… (AI 호출 1회)"
        status.color = BRAND_COLORS["text_muted"]
        status.update()

        def _work() -> None:
            try:
                apply_format(campaign_id, strength=strength_group.value or None)
            except Exception as exc:  # noqa: BLE001
                status.value = f"❌ 서식 적용 실패: {exc}"
                status.color = "#B3261E"
                spinner.visible = False
                apply_button.disabled = False
                spinner.update()
                apply_button.update()
                status.update()
                return
            status.value = "✅ 서식을 입혔습니다."
            status.color = "#1B6E3C"
            spinner.visible = False
            spinner.update()
            status.update()
            time.sleep(0.8)
            reload()

        page.run_thread(_work)

    def on_clear(e: ft.Event) -> None:
        save({**fmt, "items": []})

    busy = campaign.get("status") == "processing"
    apply_button = ft.FilledButton("서식 다시 입히기" if items else "서식 적용 (재생성 없이)",
                                   icon=ft.Icons.FORMAT_PAINT_OUTLINED,
                                   on_click=on_apply, disabled=busy,
                                   tooltip="본문 글자는 바꾸지 않고 서식만 고릅니다. 위 '원고 서식' 강도를 씁니다.")
    head = f"서식 {len(items)}개" + (f" · 적용 안 됨 {len(unmatched)}개" if unmatched else "")
    body = ft.Column(
        [
            ft.Text("오른쪽 네이버 미리보기에 서식이 입혀져 보입니다. 여기서 서식을 지우거나 바꿀 수 있습니다. "
                    "인용구·구분선 모양은 미리보기용이며, 네이버에서는 에디터에서 한 번 눌러 바꿉니다.",
                    size=fs(10, scale), color=BRAND_COLORS["text_muted"]),
            *(rows or [ft.Text("아직 서식이 없습니다.", size=fs(11, scale), color=BRAND_COLORS["text_muted"])]),
            ft.Row([apply_button, *([ft.OutlinedButton("서식 모두 지우기", on_click=on_clear)] if items else []),
                    spinner, status],
                   spacing=8, wrap=True),
        ],
        spacing=6,
    )
    return [ft.Divider()] + collapsible(head, body, initially_open=not items)


def publish_checks(campaign: dict) -> list[tuple[str, str]]:
    """게시 전에 사람이 확인해야 할 것을 한곳에 모은다. [(수준 'warn'|'info', 문구)].
    warn이 있으면 게시 대기열에 넣을 때 한 번 더 묻는다."""
    from ai_workers import consent
    report = campaign.get("guardrail_report") or {}
    out: list[tuple[str, str]] = []
    if not (campaign.get("content") or "").strip():
        return out
    passed = report.get("compliance_pass")
    if passed is False:
        n = len(report.get("llm_issues") or [])
        out.append(("warn", f"상담 윤리·표현 검수를 통과하지 못했습니다 (점수 {report.get('score', '-')}/100"
                            + (f", 지적 {n}건" if n else "") + ") — 아래 검수 결과를 보고 본문을 고치세요."))
    elif passed is None:
        out.append(("warn", "검수(가드레일)를 건너뛰고 만든 글입니다 — 치료·효과 보장·낙인 표현이 없는지 직접 확인하세요."))
    for key, sheet in (("notice", factsheet.NOTICE), ("product", factsheet.PRODUCT)):
        sec = report.get(key) or {}
        if sec.get("checked") and sec.get("missing_labels"):
            out.append(("warn", f"{sheet.title}에 넣은 {', '.join(sec['missing_labels'])}이(가) 본문에 없습니다."))
    for ch, label in (("instagram", "인스타 캡션"),):
        comp = (report.get("sns_compliance") or {}).get(ch) or {}
        if comp.get("checked") and comp.get("compliance_pass") is False:
            out.append(("warn", f"{label} 검수 미해결 — " + " / ".join(comp.get("issues") or [])))
    if report.get("sns_stale"):
        out.append(("warn", "본문을 고친 뒤 인스타 캡션을 다시 만들지 않았습니다(예전 본문 기준)."))
    if consent.required(campaign) and consent.missing(campaign):
        out.append(("info", "현장 후기 + 사진 — 네이버 게시 화면에서 동의 확인 3항목을 체크해야 게시됩니다."))
    if report.get("photo_people"):
        out.append(("info", f"사람이 보이는 사진 {report['photo_people']}장 — 얼굴·동의를 확인하세요."))
    for rel in (report.get("related_posts") or [])[:2]:
        out.append(("info", f"비슷한 기존 글: {rel['title']} ({rel['date']})"))
    out += web_research.check_lines(report)
    return out


def _publish_check_box(campaign: dict, scale: float) -> list[ft.Control]:
    checks = publish_checks(campaign)
    if not checks:
        return [_status_box("✅ 게시 전 확인: 검수 통과 · 누락된 정보 없음", scale, "info")]
    warn = [t for lv, t in checks if lv == "warn"]
    lines = [ft.Text(("⚠️ " if lv == "warn" else "• ") + t, size=fs(12, scale),
                     color="#8A3B12" if lv == "warn" else BRAND_COLORS["text_muted"]) for lv, t in checks]
    head = ft.Text(f"게시 전 확인 — 고칠 것 {len(warn)}건" if warn else "게시 전 확인 — 참고",
                   weight=ft.FontWeight.BOLD, size=fs(13, scale))
    return [ft.Container(content=ft.Column([head, *lines], spacing=4), bgcolor="#FFF6E5" if warn else "#F2F4F1",
                         padding=12, border_radius=8)]


def cost_summary_text(cost: dict | None) -> str | None:
    """'이 글 생성 비용 약 ○○원' 한 줄 (요청 3). 단가가 없는 호출이 섞이면 그렇다고 밝힙니다."""
    if not cost or not cost.get("calls"):
        return None
    what = "이번 수정 비용" if cost.get("kind") == "revise" else ("서식 적용 비용" if cost.get("kind") == "format" else "이 글 생성 비용")
    if cost.get("unpriced_calls") == cost.get("calls"):
        return (f"💰 {what}: 단가 미등록 — AI 호출 {cost['calls']}회 · 토큰 {cost.get('input_tokens', 0) + cost.get('output_tokens', 0):,}개. "
                "⚙️ 설정 → 📈 사용량에서 단가를 넣으면 금액으로 보입니다.")
    text = f"💰 {what} 약 {cost.get('cost_krw', 0):,.0f}원 (${cost.get('cost_usd', 0):.4f}, AI 호출 {cost['calls']}회)"
    if cost.get("unpriced_calls"):
        text += f" — 단가 미등록 호출 {cost['unpriced_calls']}회는 빠져 있습니다"
    return text + ". 예산 참고용 추정값입니다."


def _build_report_controls(campaign: dict, scale: float) -> list[ft.Control]:
    report = campaign.get("guardrail_report")
    controls: list[ft.Control] = []

    for key, sheet in (("notice", factsheet.NOTICE), ("product", factsheet.PRODUCT)):
        section = (report or {}).get(key) or {}
        if section.get("checked") and section.get("missing_labels"):
            controls.append(_status_box(
                f"{sheet.title} 누락 — {', '.join(section['missing_labels'])} 이(가) 본문에 반영되지 않았습니다. "
                "본문에서 직접 넣고 저장하세요.",
                scale, "warning",
            ))

    sns_labels = {"instagram": "📸 인스타그램 캡션", "shorts": "🎬 쇼츠 자막"}
    for ch_key, ch_label in sns_labels.items():
        compliance = ((report or {}).get("sns_compliance") or {}).get(ch_key) or {}
        if compliance.get("checked") and compliance.get("compliance_pass") is False:
            controls.append(_status_box(
                f"{ch_label} 컴플라이언스 미해결 — " + " / ".join(compliance.get("issues") or []), scale, "warning",
            ))
        # 자동으로 지운 것은 담당자가 알아야 합니다 — 문장이 빠져 흐름이 어색할 수 있고,
        # 인증 품목을 정확히 짚는 문장으로 직접 되살리고 싶을 수도 있습니다.
        removed = compliance.get("auto_removed") or []
        dropped_tags = compliance.get("tags_removed") or []
        if removed or dropped_tags:
            parts = []
            if removed:
                parts.append("인증 범위를 넓힌 문장을 삭제했습니다: " + " / ".join(f"「{s}」" for s in removed))
            if dropped_tags:
                parts.append("본문에 인증 언급이 없어 해시태그를 뺐습니다: " + " ".join(dropped_tags))
            controls.append(_status_box(f"{ch_label} 자동 정리 — " + " · ".join(parts), scale, "info"))

    if not report:
        return controls

    for key in ("cost", "format_cost"):
        cost_line = cost_summary_text(report.get(key))
        if cost_line:
            controls.append(_status_box(cost_line, scale, "info"))

    body: list[ft.Control] = []
    if report.get("compliance_pass") is None:
        body.append(ft.Text("가드레일이 꺼진 상태로 생성되어 검수를 건너뛰었습니다.", size=fs(12, scale)))
    else:
        icon = "✅" if report.get("compliance_pass") else "⚠️"
        body.append(ft.Text(f"{icon} 컴플라이언스 검수 점수: {report.get('score') if report.get('score') is not None else '-'}/100", weight=ft.FontWeight.BOLD, size=fs(13, scale)))
        for strength in report.get("strengths") or []:
            body.append(ft.Text(f"👍 {strength}", size=fs(11, scale)))
        for hit in report.get("dictionary_hits") or []:
            body.append(ft.Text(f"🚫 자동 치환(이미 반영됨): {hit['forbidden']} → {hit['replacement']}", size=fs(11, scale)))
        for issue in report.get("llm_issues") or []:
            body.append(ft.Text(f"🤖 {issue}", size=fs(11, scale)))
        for issue in report.get("resolved_issues") or []:
            body.append(ft.Text(f"✅ (교정되어 이미 해결됨) {issue}", size=fs(11, scale)))
        for issue in report.get("unverified_issues") or []:
            body.append(ft.Text(f"❓ (검증 안 됨, 참고용) {issue}", size=fs(11, scale)))
        for tip in report.get("suggestions") or []:
            body.append(ft.Text(f"💡 (위반 아님 · 보완 제안) {tip}", size=fs(11, scale)))

    fmt_report = report.get("format")
    if fmt_report and fmt_report.get("items"):
        parts = ", ".join(f"{formatting.type_label(k)} {v}" for k, v in (fmt_report.get("counts") or {}).items())
        body.append(ft.Text(
            f"🎨 서식 {fmt_report['items']}개 ({parts})"
            + (f" · 교정으로 자리를 잃어 뺀 서식 {fmt_report['dropped']}개" if fmt_report.get("dropped") else ""),
            size=fs(11, scale),
        ))
    web = report.get("web_research") or {}
    if web.get("used") and web.get("ok"):
        body.append(ft.Text(f"🔎 웹 검색 자료 보강 — 검색어: {', '.join(web.get('queries') or []) or '(기록 없음)'}",
                            size=fs(11, scale)))
        for src in web.get("sources") or []:
            body.append(ft.Text(spans=[ft.TextSpan("   · "), ft.TextSpan(
                src.get("title") or src.get("url"), url=src.get("url"),
                style=ft.TextStyle(color="#2F6DB5", decoration=ft.TextDecoration.UNDERLINE))], size=fs(11, scale)))
    elif web.get("used"):
        body.append(ft.Text(f"🔎 웹 검색을 켰지만 자료 없이 썼습니다 — {web.get('error')}", size=fs(11, scale), color="#8A6D3B"))
    for rel in report.get("related_posts") or []:
        body.append(ft.Text(f"♻️ 비슷한 주제의 기존 글: {rel['title']} ({rel['date']}) — 같은 내용을 반복하지 않는지 확인하세요.",
                            size=fs(11, scale), color="#8A6D3B"))
    if report.get("photo_people"):
        body.append(ft.Text(f"🧑‍🤝‍🧑 사람이 보이는 사진 {report['photo_people']}장 — 발행 전 얼굴·동의를 확인하세요(후기 글은 게시 화면에서 확인 체크가 필요합니다).",
                            size=fs(11, scale), color="#8A6D3B"))
    used_mode = report.get("content_mode")
    if used_mode:
        body.append(ft.Text(f"🎚️ 생성 모드: {content_mode.label_of(used_mode)}", size=fs(11, scale)))
    for hit in report.get("title_dictionary_hits") or []:
        body.append(ft.Text(f"🛡️ 제목 금기어 치환: '{hit['forbidden']}' → '{hit['replacement']}'", size=fs(11, scale)))

    density = report.get("seo_density")
    if density and density.get("enforced") is False:
        counts = density.get("counts") or {}
        body.append(ft.Text(
            "📖 내용 우선 모드 — 키워드 밀도를 강제하지 않았습니다. "
            + (f"자연스럽게 등장한 횟수: {counts}" if counts else "이 글에는 브랜드 키워드가 등장하지 않았습니다."),
            size=fs(11, scale),
        ))
    elif report.get("seo_targets") == [] and (report.get("seo_pool") or []) and used_mode != "rich":
        body.append(ft.Text(
            "🎯 SEO 타깃 없음 — 이 글의 소재에 맞는 키워드가 브랜드 킷 목록에 없습니다. "
            "이 주제로 검색 노출을 노리려면 🧵 브랜드 킷에 해당 분야 키워드를 추가하세요.",
            size=fs(11, scale),
        ))
    if density and density.get("status") != "no_keywords" and density.get("enforced") is not False:
        icon = {"optimal": "✅", "low": "📉", "high": "📈"}.get(density["status"], "•")
        targets = report.get("seo_targets") or []
        label = f" — 이번 글 타깃: {', '.join(targets)}" if targets else ""
        body.append(ft.Text(f"{icon} SEO 키워드 밀도: {density['status']}{label}", size=fs(11, scale)))
        counts = density.get("counts") or {}
        if counts:
            body.append(ft.Text("  " + ", ".join(f"{k}: {v}" for k, v in counts.items()), size=fs(10, scale), color=BRAND_COLORS["text_muted"]))
        skipped = report.get("seo_skipped") or []
        if skipped:
            body.append(ft.Text("· 이번 글 주제와 맞지 않아 제외한 키워드: " + ", ".join(skipped), size=fs(10, scale), color=BRAND_COLORS["text_muted"]))

    intent = report.get("search_intent")
    if intent and intent.get("checked"):
        coverage, missing = intent.get("coverage"), intent.get("missing") or []
        icon = "✅" if not missing else ("⚠️" if (coverage or 0) >= 50 else "🔴")
        body.append(ft.Text(f"{icon} 검색 의도 충족도: {coverage}% ('{intent.get('keyword')}'로 검색한 사람 기준)", size=fs(11, scale)))
        if missing:
            body.append(ft.Text("· 아래 정보를 본문에 직접 채우면 노출 순위가 올라갑니다:", size=fs(10, scale)))
            for item in missing:
                body.append(ft.Text(f"　🔸 {item.get('item')} — {item.get('why', '')}", size=fs(10, scale)))

    regressed = report.get("seo_regression_fixed")
    if regressed:
        body.append(ft.Text("🔒 SEO 보정이 되살린 컴플라이언스 문구를 다시 교정했습니다: " + ", ".join(regressed), size=fs(11, scale)))

    title_seo = report.get("title_seo")
    if title_seo and title_seo.get("checked"):
        body.append(ft.Text(
            "✏️ 제목에 타깃 키워드가 없어 자동 보강했습니다." if title_seo.get("fixed") else "✅ 제목에 타깃 키워드가 이미 포함되어 있습니다.",
            size=fs(11, scale),
        ))

    sns = report.get("sns_checks")
    if sns:
        all_issues = []
        for key in ("instagram", "shorts", "naver_tags"):
            all_issues += sns.get(key) or []
        if all_issues:
            for issue in all_issues:
                icon = {"fixed": "🔧", "warn": "⚠️", "blocked": "⛔"}.get(issue["level"], "•")
                body.append(ft.Text(f"{icon} SNS 형식: {issue['message']}", size=fs(11, scale)))
        else:
            body.append(ft.Text("✅ SNS 형식(해시태그·훅·쇼츠 자막·발행 태그): 문제 없음", size=fs(11, scale)))

    sns_pf = report.get("sns_proofread")
    if sns_pf:
        body.append(ft.Text(f"🔤 SNS 맞춤법·오탈자 {len(sns_pf)}건 교정", size=fs(11, scale)))
        for fix in sns_pf:
            body.append(ft.Text(f"　• [{fix.get('kind', '교정')}] {fix['before']} → {fix['after']}", size=fs(10, scale)))

    gap_labels = {"instagram": "인스타 캡션"}
    for ch_key, missing in (report.get("sns_fact_gaps") or {}).items():
        body.append(ft.Text(
            f"📋 {gap_labels.get(ch_key, ch_key)}에 없는 입력값 — {', '.join(missing)} "
            "(짧은 글이라 빠질 수 있지만, 날짜·가격이 필요한 글이면 직접 넣으세요)",
            size=fs(11, scale),
        ))

    pf = report.get("proofread")
    if pf is not None:
        applied, rejected = pf.get("applied") or [], pf.get("rejected") or []
        if applied:
            body.append(ft.Text(f"🔤 맞춤법·오탈자 {len(applied)}건 교정", size=fs(11, scale)))
            for fix in applied:
                times = f" ×{fix['count']}" if fix.get("count", 1) > 1 else ""
                body.append(ft.Text(f"　• [{fix.get('kind', '교정')}] {fix['before']} → {fix['after']}{times}", size=fs(10, scale)))
        else:
            body.append(ft.Text("🔤 맞춤법·오탈자: 발견된 오류 없음", size=fs(11, scale)))
        for bad in rejected:
            body.append(ft.Text(f"　• ⛔ 교정 보류 ({bad['reason']}): {bad['before']} → {bad['after']}", size=fs(10, scale)))

    revision = report.get("revision")
    if revision:
        before, after = revision["before_chars"], revision["after_chars"]
        delta = f"{(after - before) / before:+.0%}" if before else "-"
        mode_label = LENGTH_MODES.get(revision["length_mode"], {}).get("label", "")
        body.append(ft.Text(f"✏️ 수정 반영: {before:,}자 → {after:,}자 ({delta}, 요청 '{mode_label}')", size=fs(11, scale)))

    variety = report.get("title_variety")
    if variety and variety.get("checked"):
        if variety.get("rewritten"):
            body.append(ft.Text(
                f"🎲 과거 제목과 유사도 {variety.get('score', 0):.0%} — 다른 제목으로 다시 지었습니다.", size=fs(11, scale),
            ))
        else:
            body.append(ft.Text(f"✅ 과거 제목과 충분히 다릅니다 (최대 유사도 {variety.get('score', 0):.0%}).", size=fs(11, scale)))

    length = report.get("length")
    if length:
        target = length.get("target")
        target_text = f" · 목표 {target[0]:,}~{target[1]:,}자" if target else " · 짧은 공지라 분량 목표 없음"
        icon = "📏" if not length.get("short") else "🔸"
        body.append(ft.Text(
            f"{icon} 본문 {length.get('chars', 0):,}자(공백 제외){target_text} · 평균 문장 {length.get('avg_sentence', 0)}자",
            size=fs(11, scale),
        ))

    body_var = report.get("body_variety")
    if body_var and body_var.get("checked"):
        if body_var.get("similar_to"):
            body.append(ft.Text(
                f"📑 최근 글 「{body_var['similar_to']}」과 본문이 {body_var.get('score', 0):.0%} 겹칩니다.",
                size=fs(11, scale),
            ))
        else:
            body.append(ft.Text(
                f"✅ 최근 글 {body_var.get('compared', 0)}편과 본문이 충분히 다릅니다 (최대 겹침 {body_var.get('score', 0):.0%}).",
                size=fs(11, scale),
            ))

    recommendation = report.get("recommendation")
    if recommendation:
        body.append(ft.Divider())
        verdict = recommendation["verdict"]
        if verdict == "ok":
            body.append(_status_box("✅ 종합 판정: 그대로 게시해도 좋습니다.", scale, "success"))
        elif verdict == "regenerate":
            body.append(_status_box("🔁 종합 판정: 다시 생성을 고려하세요 — " + " / ".join(recommendation["reasons"]), scale, "warning"))
        else:
            body.append(_status_box("📝 종합 판정: 본문 자체는 게시해도 좋습니다. 다만 아래를 채우면 검색 노출이 달라집니다.", scale, "info"))

        if recommendation.get("intent_gap"):
            body.append(ft.Text(
                f"🔴 검색 의도 충족도 {recommendation.get('intent_coverage')}% — 아래 항목을 🧾 서비스·신청 정보에 채우고 다시 생성하세요:",
                size=fs(11, scale),
            ))
            for item in recommendation.get("intent_missing") or []:
                body.append(ft.Text(f"　🔸 {item if isinstance(item, str) else str(item)}", size=fs(10, scale)))

        if recommendation.get("too_short"):
            target = recommendation.get("length_target") or [0, 0]
            body.append(ft.Text(
                f"🔸 본문이 {recommendation.get('length_chars') or 0:,}자로 목표({target[0]:,}~{target[1]:,}자)보다 "
                "짧습니다. 서비스를 잘 모르는 독자는 사진보다 설명을 읽습니다. 메모에 설명할 재료 — 어떻게 "
                "진행되는지, 시간·구성, 누구에게 도움이 되는지 — 를 더하거나 "
                "🧾 서비스·신청 정보를 채운 뒤 다시 생성하세요.",
                size=fs(11, scale),
            ))

        if recommendation.get("body_similar_to"):
            body.append(ft.Text(
                f"📑 최근 글 「{recommendation['body_similar_to']}」과 본문이 "
                f"{recommendation.get('body_similarity') or 0:.0%} 겹칩니다. 네이버는 같은 블로그의 비슷한 글을 "
                "유사문서로 보고 노출을 낮출 수 있습니다. 메모에 이 글만의 디테일(진행 방식·참여 후기 "
                "등 — 개인이 드러나지 않게)을 한 줄이라도 더한 뒤 다시 생성하세요 — 같은 메모로는 같은 글이 나옵니다.",
                size=fs(11, scale),
            ))

        for gap in recommendation.get("fact_gaps") or []:
            body.append(ft.Text(f"📋 입력했지만 본문에 안 들어간 항목 — {gap}", size=fs(11, scale)))

        if recommendation.get("no_targets"):
            body.append(ft.Text(
                "🎯 이 글에 맞는 SEO 키워드가 브랜드 킷에 없어 타깃 없이 발행됩니다. 키워드를 추가해야 해결됩니다.",
                size=fs(11, scale),
            ))

        conflicts = recommendation.get("conflicts") or []
        if conflicts:
            body.append(ft.Text(
                f"⚖️ 타깃 키워드 {', '.join(conflicts)}는 컴플라이언스 검수에서 제거되는 표현이라 다시 생성해도 채워지지 않습니다.",
                size=fs(11, scale),
            ))

    controls += collapsible("🛡️ 컴플라이언스 / SEO 리포트", ft.Column(body, spacing=6))
    return controls
