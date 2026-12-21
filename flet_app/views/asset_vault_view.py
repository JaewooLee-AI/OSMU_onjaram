"""🖼️ 이미지 보관함(Asset Vault) — 내 사진과 비용을 들여 만든 AI 이미지를 함께 관리·재사용."""
from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, Optional, Tuple

import flet as ft

from core import repo, storage
from flet_app.dialogs import confirm
from flet_app.image_src import b64_src
from flet_app.state import AppState
from flet_app.theme import (
    BRAND_COLORS,
    FONT_MEDIUM,
    FONT_SEMIBOLD,
    SURFACE,
    display_title,
    fs,
    soft_badge,
)

VAULT_CATEGORIES = ("상담실", "감성 오브제", "블로그", "카드뉴스", "쇼츠", "기타")


def _u(control) -> None:
    try:
        control.update()
    except RuntimeError:
        pass


UPLOAD_EXTS = ["jpg", "jpeg", "png", "webp"]


async def pick_and_store_photos(page: ft.Page) -> Tuple[List[str], List[str]]:
    """사진을 골라 보관함에 '내 사진'으로 넣는다. 반환: (넣은 rel_path들, 읽지 못한 파일 이름들). 고르지 않으면 ([], [])."""
    files = await ft.FilePicker().pick_files(
        allow_multiple=True, with_data=True, file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=UPLOAD_EXTS,
    )
    added: List[str] = []
    failed: List[str] = []
    for f in files or []:
        if not f.bytes:
            continue
        try:
            storage.normalize_image(f.bytes)      # 그림으로 읽히지 않는 파일은 보관함에 넣지 않는다
        except Exception:  # noqa: BLE001
            failed.append(f.name)
            continue
        added.append(storage.save_upload(f.bytes, f.name, source="user"))
    return added, failed


def upload_message(added: List[str], failed: List[str]) -> str:
    msg = f"✅ 사진 {len(added)}장을 이미지 보관함에 추가했습니다."
    if failed:
        msg += f" 읽을 수 없는 파일 {len(failed)}개는 건너뛰었습니다({', '.join(failed[:3])})."
    return msg


def ask_remove(page: ft.Page, item: Dict[str, Any], on_done: Callable[[str], None]) -> None:
    """보관함 이미지 빼기 창(고르기 창·보관함 탭 공용).
    · 목록에서 숨기기: 파일·그 그림을 쓰는 글은 그대로, 보관함의 '숨긴 이미지'에서 다시 보이게 할 수 있음(기본).
    · 완전히 삭제: 쓰는 글이 없을 때만 — 파일까지 지우고 되돌릴 수 없음. 쓰는 글이 있으면 글이 깨지지 않게 막는다."""
    name = item.get("filename") or item["rel_path"]
    users = repo.asset_users(item["rel_path"])
    if users:
        shown = ", ".join(f"'{display_title(u, 24)}'" for u in users[:3]) + (f" 외 {len(users) - 3}개" if len(users) > 3 else "")
        body = (f"'{name}'은(는) 글 {len(users)}개({shown})에서 쓰고 있어 완전히 지울 수 없습니다.\n\n"
                "목록에서 숨기면 고르기 창·보관함에 보이지 않고, 그 글의 블로그·카드·쇼츠는 그대로 보입니다.")
    else:
        body = (f"'{name}'을(를) 어떻게 뺄까요?\n\n"
                "· 목록에서 숨기기 — 보관함의 '숨긴 이미지'에서 다시 보이게 할 수 있습니다.\n"
                "· 완전히 삭제 — 그림 파일까지 지우며 되돌릴 수 없습니다(쓰는 글은 없습니다).")

    def hide(e: ft.Event) -> None:
        page.pop_dialog()
        repo.hide_asset(item["id"], True)
        on_done("🙈 목록에서 숨겼습니다 — 보관함의 '숨긴 이미지'에서 다시 보이게 할 수 있습니다.")

    def delete(e: ft.Event) -> None:
        page.pop_dialog()
        repo.delete_asset(item["id"], remove_file=True)
        on_done("🗑️ 이미지를 완전히 삭제했습니다.")

    actions: List[ft.Control] = [ft.TextButton("취소", on_click=lambda e: page.pop_dialog())]
    if not users:
        actions.append(ft.TextButton("완전히 삭제", on_click=delete, style=ft.ButtonStyle(color="#B3261E")))
    actions.append(ft.FilledButton("목록에서 숨기기", icon=ft.Icons.VISIBILITY_OFF_OUTLINED, on_click=hide))
    page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text("이미지를 목록에서 뺄까요?"),
                                    content=ft.Text(body), actions=actions))


def _play(path: str) -> None:
    from flet_app.views.card_studio import open_folder
    open_folder(path)


def build_vault_panel(page: ft.Page, state: AppState) -> ft.Control:
    """이미지 보관함 전체 관리 패널 (📚 보관함 내 '이미지 보관함' 탭)."""
    scale = state.font_scale
    flt: Dict[str, Any] = {"source": "", "category": "", "fav": False, "query": "", "hidden": False, "kind": "image"}
    stats_row = ft.Row(spacing=8, wrap=True)
    chip_row = ft.Row(spacing=6, wrap=True)
    grid_box = ft.Row(spacing=12, run_spacing=12, wrap=True)
    status_line = ft.Text("", size=fs(11, scale))

    def say(msg: str, ok: bool = True) -> None:
        status_line.value = msg
        status_line.color = "#1B6E3C" if ok else "#B3261E"
        _u(status_line)

    def render_stats() -> None:
        st = repo.vault_stats()
        ref = repo.get_style_ref_asset()
        badges = [
            soft_badge(f"전체 {st['total']}장", bg=SURFACE["card"], fg=BRAND_COLORS["text"], scale=scale),
            soft_badge(f"내 사진 {st['user_count']}장", bg="#EDF5EE", fg=BRAND_COLORS["primary"], scale=scale),
            soft_badge(f"AI 생성 {st['ai_count']}장", bg="#EDF2F8", fg=BRAND_COLORS["secondary"], scale=scale),
            soft_badge(f"★ 즐겨찾기 {st['favorite_count']}장", bg="#FFF5EB", fg="#A8551E", scale=scale),
            soft_badge(f"AI 영상 {st['ai_video_count']}편", bg="#EDF2F8", fg=BRAND_COLORS["secondary"], scale=scale),
        ]
        if st["total_ai_cost_usd"] > 0:
            badges.append(
                soft_badge(
                    f"누적 AI 생성 ${st['total_ai_cost_usd']:.2f}",
                    bg=SURFACE["card"], fg=BRAND_COLORS["text"], scale=scale,
                )
            )
        if ref:
            badges.append(
                soft_badge(
                    f"🎨 스타일 기준: {(ref.get('filename') or ref['rel_path'])[:18]}",
                    bg="#E4F1E7", fg=BRAND_COLORS["primary"], scale=scale,
                )
            )
        stats_row.controls = badges

    def render_chips() -> None:
        defs = [
            ("전체", {"source": "", "fav": False, "hidden": False, "kind": "image"}),
            ("내 사진", {"source": "user", "fav": False, "hidden": False, "kind": "image"}),
            ("AI 생성", {"source": "ai", "fav": False, "hidden": False, "kind": "image"}),
            ("AI 영상", {"source": "ai", "fav": False, "hidden": False, "kind": "video"}),
            ("★ 즐겨찾기", {"source": "", "fav": True, "hidden": False, "kind": "image"}),
            ("숨긴 항목", {"source": "", "fav": False, "hidden": True, "kind": "any"}),
        ]
        ctrls = []
        hidden_n = repo.vault_stats()["hidden_count"]
        for label, vals in defs:
            if vals["hidden"]:
                label = f"{label} {hidden_n}" if hidden_n else label
            active = all(flt[k] == v for k, v in vals.items())
            ctrls.append(
                ft.Container(
                    content=ft.Text(
                        label,
                        size=fs(11, scale),
                        font_family=FONT_SEMIBOLD if active else FONT_MEDIUM,
                        color=ft.Colors.WHITE if active else BRAND_COLORS["text"],
                    ),
                    bgcolor=BRAND_COLORS["primary"] if active else SURFACE["card"],
                    border=ft.Border.all(1, BRAND_COLORS["primary"] if active else SURFACE["border"]),
                    border_radius=18,
                    padding=ft.Padding.symmetric(horizontal=12, vertical=5),
                    ink=True,
                    on_click=lambda e, v=vals: (flt.update(v), reload()),
                )
            )
        chip_row.controls = ctrls

    def edit_meta(item: Dict[str, Any]) -> None:
        cat_dd = ft.Dropdown(
            label="카테고리", width=260, dense=True, value=item.get("category") or "",
            options=[ft.DropdownOption(key="", text="(미분류)")] + [ft.DropdownOption(key=c, text=c) for c in VAULT_CATEGORIES],
        )
        tags_tf = ft.TextField(
            label="태그 (쉼표 구분)", value=", ".join(item.get("tags") or []), width=360, dense=True,
            hint_text="예: 창가, 찻잔, 위로, 새해",
        )
        name_tf = ft.TextField(label="이름", value=item.get("filename") or "", width=360, dense=True)

        def save_meta(e: ft.Event) -> None:
            tags = [t.strip() for t in (tags_tf.value or "").replace("，", ",").split(",") if t.strip()]
            repo.update_asset(
                item["id"],
                filename=(name_tf.value or "").strip() or item.get("filename") or "",
                category=cat_dd.value or "",
                tags=tags,
            )
            page.pop_dialog()
            reload("✅ 이미지 정보를 저장했습니다.")

        page.show_dialog(ft.AlertDialog(
            modal=True,
            title=ft.Text("이미지 분류 · 태그 편집"),
            content=ft.Column([name_tf, cat_dd, tags_tf], tight=True, spacing=8, width=380),
            actions=[ft.TextButton("취소", on_click=lambda e: page.pop_dialog()), ft.FilledButton("저장", on_click=save_meta)],
        ))

    def confirm_delete(item: Dict[str, Any]) -> None:
        ask_remove(page, item, reload)

    def unhide(item: Dict[str, Any]) -> None:
        repo.hide_asset(item["id"], False)
        reload("👁️ 다시 보이게 했습니다.")

    def toggle_fav(item: Dict[str, Any]) -> None:
        repo.update_asset(item["id"], is_favorite=not bool(item.get("is_favorite")))
        reload()

    def toggle_style_ref(item: Dict[str, Any]) -> None:
        if item.get("is_style_ref"):
            repo.set_style_ref_asset(None)
            reload("🎨 스타일 기준 이미지를 해제했습니다.")
        else:
            repo.set_style_ref_asset(item["id"])
            reload(f"🎨 '{(item.get('filename') or item['rel_path'])[:24]}'을(를) AI 생성 스타일 기준으로 지정했습니다.")

    def _card(item: Dict[str, Any]) -> ft.Control:
        path = str(storage.abs_path(item["rel_path"]))
        exists = os.path.exists(path)
        is_video = storage.is_video(item["rel_path"])
        shown = path
        if is_video and exists:
            from cards import ai_video
            shown = ai_video.thumbnail(path) or ""
            exists = bool(shown)
        thumb = (
            ft.Image(src=b64_src(shown, 360), width=220, height=154, fit=ft.BoxFit.COVER, border_radius=8)
            if exists
            else ft.Container(
                width=220, height=154, bgcolor="#ECE9E2", border_radius=8, alignment=ft.Alignment.CENTER,
                content=ft.Text("파일 없음", size=fs(11, scale), color=BRAND_COLORS["text_muted"]),
            )
        )
        is_ai = item.get("source") == "ai"
        if is_video:
            from cards import ffmpeg_tools
            secs = ffmpeg_tools.probe_duration(path) if os.path.exists(path) else 0
            thumb = ft.Stack([thumb, ft.Container(ft.Icon(ft.Icons.PLAY_CIRCLE_FILL, color=ft.Colors.WHITE, size=40),
                                                  width=220, height=154, alignment=ft.Alignment.CENTER)])
        src_badge = soft_badge(
            (f"AI 영상 · {secs:.0f}초" if is_video else "AI") if is_ai else ("내 동영상" if is_video else "내 사진"),
            bg="#EDF2F8" if is_ai else "#EDF5EE",
            fg=BRAND_COLORS["secondary"] if is_ai else BRAND_COLORS["primary"],
            scale=scale,
        )
        is_ref = bool(item.get("is_style_ref"))
        is_fav = bool(item.get("is_favorite"))
        title_txt = (item.get("prompt") or item.get("filename") or item["rel_path"]).replace("Scene:", "").strip()
        meta_parts = [f"사용 {int(item.get('used_count') or 0)}회"]
        if item.get("category"):
            meta_parts.append(item["category"])
        if is_ai and item.get("cost_usd"):
            meta_parts.append(f"${item['cost_usd']:g}")
        tags_txt = " ".join(f"#{t}" for t in (item.get("tags") or [])[:4])
        actions = ft.Row(
            [
                ft.IconButton(
                    icon=ft.Icons.STAR if is_fav else ft.Icons.STAR_BORDER,
                    icon_color="#D97706" if is_fav else BRAND_COLORS["text_muted"],
                    icon_size=18,
                    tooltip="즐겨찾기",
                    on_click=lambda e, it=item: toggle_fav(it),
                ),
                ft.IconButton(
                    icon=ft.Icons.PLAY_ARROW,
                    icon_color=BRAND_COLORS["primary"],
                    icon_size=18,
                    tooltip="재생 (PC의 동영상 플레이어로 엽니다)",
                    on_click=lambda e, p=path: _play(p),
                ) if is_video else ft.IconButton(
                    icon=ft.Icons.PALETTE if is_ref else ft.Icons.PALETTE_OUTLINED,
                    icon_color=BRAND_COLORS["primary"] if is_ref else BRAND_COLORS["text_muted"],
                    icon_size=18,
                    tooltip="AI 생성 스타일 기준 이미지로 지정",
                    on_click=lambda e, it=item: toggle_style_ref(it),
                ),
                ft.IconButton(
                    icon=ft.Icons.EDIT_OUTLINED,
                    icon_color=BRAND_COLORS["text_muted"],
                    icon_size=18,
                    tooltip="카테고리 · 태그 편집",
                    on_click=lambda e, it=item: edit_meta(it),
                ),
                ft.IconButton(
                    icon=ft.Icons.VISIBILITY_OUTLINED,
                    icon_color=BRAND_COLORS["primary"],
                    icon_size=18,
                    tooltip="다시 보이기",
                    on_click=lambda e, it=item: unhide(it),
                ) if item.get("is_hidden") else ft.IconButton(
                    icon=ft.Icons.DELETE_OUTLINE,
                    icon_color="#B3261E",
                    icon_size=18,
                    tooltip="빼기 (숨기기·삭제)",
                    on_click=lambda e, it=item: confirm_delete(it),
                ),
            ],
            spacing=0,
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        )
        badges_top = [src_badge]
        if is_ref:
            badges_top.append(soft_badge("스타일 기준", bg="#E4F1E7", fg=BRAND_COLORS["primary"], scale=scale))
        return ft.Container(
            width=242,
            bgcolor=SURFACE["card"],
            border=ft.Border.all(1.5 if is_ref else 1, BRAND_COLORS["primary"] if is_ref else SURFACE["border"]),
            border_radius=12,
            padding=10,
            content=ft.Column(
                [
                    thumb,
                    ft.Row(badges_top, spacing=4, wrap=True),
                    ft.Text(title_txt[:42], size=fs(11, scale), font_family=FONT_SEMIBOLD, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Text(" · ".join(meta_parts), size=fs(10, scale), color=BRAND_COLORS["text_muted"], max_lines=1),
                    ft.Text(tags_txt or " ", size=fs(10, scale), color=BRAND_COLORS["primary"], max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    actions,
                ],
                spacing=4,
            ),
        )

    def reload(msg: str = "", ok: bool = True) -> None:
        render_stats()
        render_chips()          # '숨긴 이미지 N' 수가 숨기기·다시 보이기 뒤에 바로 맞게
        _u(chip_row)
        rows, total = repo.search_assets(
            query=flt["query"],
            source=flt["source"],
            category=flt["category"],
            favorite_only=flt["fav"],
            kind=flt["kind"],
            limit=120,
            hidden=flt["hidden"],
        )
        if not rows:
            grid_box.controls = [
                ft.Container(
                    padding=32,
                    content=ft.Text(
                        "숨긴 항목이 없습니다." if flt["hidden"] else
                        "AI 영상이 없습니다. 카드·쇼츠 ③ 쇼츠에서 [표지 장면 AI 영상 만들기]로 만들면 여기에 쌓이고, "
                        "마음에 드는 영상은 ★로 표시해 다른 글의 쇼츠에서 [보관함의 AI 영상 쓰기]로 다시 쓸 수 있습니다." if flt["kind"] == "video" else
                        "조건에 맞는 이미지가 없습니다. 상단 [사진 올리기]로 내 사진을 추가하거나 글·카드에서 AI 이미지를 만들어 보세요.",
                        size=fs(12, scale),
                        color=BRAND_COLORS["text_muted"],
                    ),
                )
            ]
        else:
            grid_box.controls = [_card(r) for r in rows]
        if msg:
            say(msg, ok=ok)
        else:
            say(f"표시 중: {len(rows)}{'편' if flt['kind'] == 'video' else '장'} (전체 {total}{'편' if flt['kind'] == 'video' else '장'})")
        _u(stats_row)
        _u(grid_box)

    async def on_upload(e: ft.Event) -> None:
        added, failed = await pick_and_store_photos(page)
        if added or failed:
            reload(upload_message(added, failed), ok=not failed)

    search = ft.TextField(
        label="검색 (이름 · 태그 · AI 프롬프트)",
        width=280,
        dense=True,
        prefix_icon=ft.Icons.SEARCH,
        on_submit=lambda e: (flt.update({"query": search.value or ""}), reload()),
    )
    cat_dd = ft.Dropdown(
        label="카테고리", width=165, dense=True, value="",
        options=[ft.DropdownOption(key="", text="전체")] + [ft.DropdownOption(key=c, text=c) for c in VAULT_CATEGORIES],
    )
    cat_dd.on_select = lambda e: (flt.update({"category": cat_dd.value or ""}), reload())

    render_chips()
    reload()

    return ft.Column(
        [
            ft.Container(
                content=ft.Column(
                    [
                        ft.Row(
                            [
                                search,
                                cat_dd,
                                ft.OutlinedButton("찾기", icon=ft.Icons.SEARCH, on_click=lambda e: (flt.update({"query": search.value or ""}), reload())),
                                ft.FilledButton("사진 올리기", icon=ft.Icons.ADD_PHOTO_ALTERNATE, on_click=on_upload),
                            ],
                            spacing=8,
                            wrap=True,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        chip_row,
                        stats_row,
                    ],
                    spacing=8,
                ),
                bgcolor=SURFACE["subtle"],
                border=ft.Border.all(1, SURFACE["border"]),
                border_radius=12,
                padding=12,
            ),
            status_line,
            ft.Container(content=ft.Column([grid_box], scroll=ft.ScrollMode.AUTO), expand=True),
        ],
        expand=True,
        spacing=10,
    )


def other_post_photos(items: List[Dict[str, Any]], campaign_id: Optional[str]) -> List[Dict[str, Any]]:
    """고른 '내 사진' 가운데 다른 글에서 쓰고 있는 사진(그 글의 동의를 받고 올렸을 수 있는 사진)."""
    out = []
    for it in items:
        if it.get("source") == "ai":
            continue
        users = [u for u in repo.asset_users(it.get("rel_path") or "") if u["id"] != campaign_id]
        if users:
            out.append({**it, "users": users})
    return out


def reuse_notice(others: List[Dict[str, Any]]) -> str:
    names = []
    for it in others:
        for u in it["users"]:
            t = display_title(u, 24)
            if t not in names:
                names.append(t)
    shown = ", ".join(f"'{n}'" for n in names[:3]) + (f" 외 {len(names) - 3}개" if len(names) > 3 else "")
    return (f"고른 사진 가운데 {len(others)}장은 다른 글({shown})에서 올린 사진입니다.\n\n"
            "· 사람이 나오는 사진이면, 그 동의는 처음 올린 글에 대한 것입니다. 이 글에 써도 되는지 당사자에게 다시 확인하세요.\n"
            "· 내담자가 나오거나 내담자를 알아볼 수 있는 사진은 쓰지 않습니다.")


def open_vault_picker(
    page: ft.Page,
    state: AppState,
    *,
    multi: bool = True,
    title: str = "이미지 보관함에서 고르기",
    on_pick: Callable[[List[Dict[str, Any]]], None],
    campaign_id: Optional[str] = None,
) -> None:
    """워크벤치 · 카드 스튜디오에서 보관함 이미지를 고르는 모달."""
    scale = state.font_scale
    flt: Dict[str, Any] = {"source": "", "fav": False, "query": ""}
    selected: Dict[str, Dict[str, Any]] = {}
    grid = ft.Row(spacing=10, run_spacing=10, wrap=True)
    chips = ft.Row(spacing=6, wrap=True)
    pick_btn = ft.FilledButton("선택한 이미지 넣기 (0장)", icon=ft.Icons.CHECK, disabled=True)

    def refresh_pick_btn() -> None:
        n = len(selected)
        pick_btn.text = f"선택한 이미지 넣기 ({n}장)" if multi else "이 이미지로 넣기"
        pick_btn.disabled = n == 0
        _u(pick_btn)

    def render_chips() -> None:
        defs = [("전체", "", False), ("내 사진", "user", False), ("AI 생성", "ai", False), ("★ 즐겨찾기", "", True)]
        chips.controls = [
            ft.Container(
                content=ft.Text(
                    lbl, size=fs(11, scale),
                    font_family=FONT_SEMIBOLD if (flt["source"] == s and flt["fav"] == fv) else FONT_MEDIUM,
                    color=ft.Colors.WHITE if (flt["source"] == s and flt["fav"] == fv) else BRAND_COLORS["text"],
                ),
                bgcolor=BRAND_COLORS["primary"] if (flt["source"] == s and flt["fav"] == fv) else SURFACE["card"],
                border=ft.Border.all(1, BRAND_COLORS["primary"] if (flt["source"] == s and flt["fav"] == fv) else SURFACE["border"]),
                border_radius=16,
                padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                ink=True,
                on_click=lambda e, s=s, fv=fv: (flt.update({"source": s, "fav": fv}), render_chips(), _u(chips), reload()),
            )
            for lbl, s, fv in defs
        ]

    def toggle_select(item: Dict[str, Any]) -> None:
        aid = item["id"]
        if multi:
            if aid in selected:
                selected.pop(aid, None)
            else:
                selected[aid] = item
        else:
            selected.clear()
            selected[aid] = item
        reload()
        refresh_pick_btn()

    status = ft.Text("", size=fs(11, scale), color=BRAND_COLORS["text_muted"])

    def say(msg: str, ok: bool = True) -> None:
        status.value = msg
        status.color = "#1B6E3C" if ok else "#B3261E"
        _u(status)

    def remove(item: Dict[str, Any]) -> None:
        def done(msg: str) -> None:
            selected.pop(item["id"], None)
            reload()
            refresh_pick_btn()
            say(msg)

        ask_remove(page, item, done)

    async def on_upload(e: ft.Event) -> None:
        added, failed = await pick_and_store_photos(page)
        if not (added or failed):
            return
        flt.update({"source": "", "fav": False, "query": ""})   # 올린 사진이 보이도록 거르기를 푼다
        search.value = ""
        if not multi:
            selected.clear()
        for rel in (added if multi else added[-1:]):
            row = repo.find_asset_by_rel_path(rel)
            if row is None:
                continue
            if row.get("is_hidden"):                                # 예전에 숨긴 같은 사진을 다시 올리면 다시 보이게
                repo.hide_asset(row["id"], False)
                row = repo.find_asset_by_rel_path(rel)
            selected[row["id"]] = row                               # 올린 사진은 바로 고른 상태로
        render_chips()
        _u(chips)
        _u(search)
        reload()
        refresh_pick_btn()
        say(upload_message(added, failed) + (" 고른 상태로 표시했습니다." if added else ""), ok=not failed)

    def reload() -> None:
        rows, _ = repo.search_assets(query=flt["query"], source=flt["source"], favorite_only=flt["fav"], kind="image", limit=60)
        # 올린 사진이 목록 60장 밖으로 밀려도 고른 사진은 보이게 앞에 둔다
        shown = {r["id"] for r in rows}
        rows = [it for it in selected.values() if it["id"] not in shown] + rows
        cards: List[ft.Control] = []
        for it in rows:
            path = str(storage.abs_path(it["rel_path"]))
            if not os.path.exists(path):
                continue
            picked = it["id"] in selected
            label = (it.get("prompt") or it.get("filename") or it["rel_path"]).replace("Scene:", "").strip()[:22]
            src_txt = ("AI" if it.get("source") == "ai" else "내사진") + (" ★" if it.get("is_favorite") else "")
            cards.append(
                ft.Container(
                    width=158,
                    padding=6,
                    border_radius=10,
                    bgcolor="#EDF5EE" if picked else SURFACE["card"],
                    border=ft.Border.all(2 if picked else 1, BRAND_COLORS["primary"] if picked else SURFACE["border"]),
                    ink=True,
                    on_click=lambda e, item=it: toggle_select(item),
                    content=ft.Column(
                        [
                            ft.Stack([
                                ft.Image(src=b64_src(path, 260), width=144, height=106, fit=ft.BoxFit.COVER, border_radius=6),
                                ft.Container(
                                    content=ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, icon_size=16, icon_color="#B3261E",
                                                          tooltip="빼기 (숨기기·삭제)", on_click=lambda e, item=it: remove(item),
                                                          style=ft.ButtonStyle(padding=4)),
                                    right=2, top=2, bgcolor="#F2FFFFFF", border_radius=16, width=30, height=30,
                                ),
                            ], width=144, height=106),
                            ft.Text(f"{src_txt} · {label}", size=fs(10, scale), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                        ],
                        spacing=4,
                    ),
                )
            )
        grid.controls = cards or [ft.Text("보관함에 선택할 수 있는 이미지가 없습니다.", size=fs(12, scale), color=BRAND_COLORS["text_muted"])]
        _u(grid)

    search = ft.TextField(
        label="검색", width=260, dense=True, prefix_icon=ft.Icons.SEARCH,
        on_submit=lambda e: (flt.update({"query": search.value or ""}), reload()),
    )

    def confirm_pick(e: ft.Event) -> None:
        chosen = list(selected.values())
        page.pop_dialog()
        if not chosen:
            return
        others = other_post_photos(chosen, campaign_id)
        if not others:
            on_pick(chosen)
            return
        confirm(page, "다른 글에서 올린 사진입니다", reuse_notice(others),
                lambda: on_pick(chosen), ok_label="확인하고 넣기", danger=False)

    pick_btn.on_click = confirm_pick
    render_chips()
    reload()

    page.show_dialog(ft.AlertDialog(
        modal=True,
        title=ft.Text(title),
        content=ft.Container(
            width=720,
            height=480,
            content=ft.Column(
                [
                    ft.Row([search, ft.OutlinedButton("찾기", on_click=lambda e: (flt.update({"query": search.value or ""}), reload())),
                            ft.FilledButton("사진 올리기", icon=ft.Icons.ADD_PHOTO_ALTERNATE, on_click=on_upload), chips],
                           spacing=8, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    status,
                    ft.Container(content=ft.Column([grid], scroll=ft.ScrollMode.AUTO), expand=True),
                ],
                spacing=10,
            ),
        ),
        actions=[ft.TextButton("취소", on_click=lambda e: page.pop_dialog()), pick_btn],
    ))
