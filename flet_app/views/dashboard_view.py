"""파이프라인 대시보드.

원본의 `core/theme.py` HTML(`stat_card`/`status_chip`)이 아니라, 브랜드 킷
화면부터 써온 `flet_app/theme.py`의 네이티브 버전을 그대로 재사용한다.

통계 카드를 누르면 그 상태의 글만 아래 상태판에 남기고(같은 카드를 다시 누르면 전체),
글 카드를 누르면 워크벤치에서 그 글을 연다. 게시 완료 글은 저장된 네이버 글 주소가
있으면 그 주소를 브라우저로 연다.

글이 많이 쌓여도 한 화면에 들어오게 칸마다 최근 5건만 보이고, 나머지는 [모두 보기]로
그 상태로 걸러진 보관함에서 본다. 실패한 작업은 한 줄로 접고, 오래 멈춘 글은 한 줄로 알린다.
"""
from __future__ import annotations

import flet as ft

from core import repo, setup_check, storage

from flet_app.components.collapsible import collapsible
from flet_app.views import blog_panel
from flet_app.dialogs import confirm_delete_campaign
from flet_app.state import AppState
from flet_app.theme import (
    BRAND_COLORS,
    FONT_BOLD,
    FONT_SEMIBOLD,
    STATUS_STYLES,
    SURFACE,
    display_title,
    fs,
    page_header,
    stat_card,
)

BOARD_COLUMNS = [
    ("awaiting_media", "소재 대기"),
    ("processing", "생성 중"),
    ("draft", "초안 완료"),
    ("ready_to_publish", "게시 대기"),
    ("published", "게시 완료"),
]

# 통계 카드 → 상태판에 남길 상태. 'queued'(대기열)는 '생성 중' 칸에 같이 보입니다.
CARD_FILTERS = {
    "active": ("awaiting_media", "queued", "processing"),
    "draft": ("draft",),
    "ready": ("ready_to_publish",),
    "published": ("published",),
}
_COLUMN_STATUSES = {"processing": ("queued", "processing")}
# 상태판 칸 → 보관함의 상태 필터 값([모두 보기])
LIBRARY_STATUS = {"awaiting_media": "awaiting", "processing": "processing", "draft": "draft",
                  "ready_to_publish": "ready", "published": "published"}
COLUMN_LIMIT = 5       # 칸마다 보여 줄 글 수(나머지는 보관함에서)
FILTERED_LIMIT = 15    # 통계 카드로 한 상태만 볼 때
FAILED_LIMIT = 5       # 실패한 작업을 펼쳤을 때


def _column_statuses(status_key: str) -> tuple:
    return _COLUMN_STATUSES.get(status_key, (status_key,))


def _setup_panel(scale: float, state: AppState | None = None) -> ft.Control:
    """시작 점검: 필수 항목이 모두 준비되면 한 줄, 아니면 빠진 것과 해결 방법을 보여 준다(선택 항목은 접어 둔다)."""
    items = setup_check.items()
    missing = [i for i in items if i["required"] and not i["ok"]]
    optional = [i for i in items if not i["required"]]
    rows: list[ft.Control] = []
    for i in missing:
        rows.append(
            ft.Row(
                [
                    ft.Icon(ft.Icons.CANCEL_OUTLINED, size=14, color="#B3261E"),
                    ft.Text(f"{i['label']} — {i['hint']}", size=fs(12, scale), color="#B3261E", expand=True),
                ],
                spacing=6,
                vertical_alignment=ft.CrossAxisAlignment.START,
            )
        )
    head_icon = ft.Icons.WARNING_AMBER_ROUNDED if missing else ft.Icons.CHECK_CIRCLE_OUTLINE
    head_color = "#9A5B13" if missing else "#1E6B38"
    head = "먼저 준비할 것이 있습니다" if missing else "필수 준비 완료"
    head_row: list[ft.Control] = [
        ft.Icon(head_icon, size=16, color=head_color),
        ft.Text(head, size=fs(13, scale), font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD, color=head_color, expand=True),
    ]
    if missing and state and state.navigate_to_settings:
        head_row.append(
            ft.OutlinedButton(
                "설정으로 이동",
                icon=ft.Icons.SETTINGS_OUTLINED,
                on_click=lambda e: state.navigate_to_settings(),
            )
        )
    detail = [
        ft.Text(
            f"{'준비됨' if i['ok'] else '미설정'} · {i['label']}" + ("" if i["ok"] else f" — {i['hint']}"),
            size=fs(11, scale),
            color=BRAND_COLORS["text_muted"],
        )
        for i in optional
    ]
    content = ft.Column(
        [
            ft.Row(head_row, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            *rows,
            *collapsible("선택 기능 상태 (없어도 글쓰기는 됩니다)", ft.Column(detail, spacing=4)),
        ],
        spacing=6,
    )
    return ft.Container(
        content=content,
        bgcolor="#FDECEA" if missing else "#EEF6EF",
        border=ft.Border.all(1, "#F3C1BC" if missing else "#C5DFCD"),
        padding=12,
        border_radius=12,
    )


def _job_card(job: dict, scale: float, on_open, on_work=None, on_studio=None) -> ft.Control:
    """제목과 날짜만 있는 작은 카드(상태는 칸 제목이 이미 알려 준다)."""
    published = job.get("status") == "published"
    if published:
        meta = f"게시 {(job.get('published_at') or job.get('created_at') or '')[:10]}"
    else:
        meta = (job.get("created_at") or "")[:10] + (" · 차례 기다리는 중" if job.get("status") == "queued" else "")
    hint = (
        "누르면 네이버 글이 열립니다" if job.get("published_url") else "글 주소 없음 — 누르면 워크벤치"
    ) if published else "누르면 워크벤치에서 열립니다"

    async def on_click(e: ft.Event, job=job) -> None:
        await on_open(job)

    # 게시 완료 글은 url=로 열어 브라우저가 클릭을 직접 처리하게 한다(핸들러에서 launch_url을 부르면 팝업 차단에 걸릴 수 있음).
    direct_url = job.get("published_url") if published else None

    def action(icon, tooltip: str, handler) -> ft.Control:
        return ft.IconButton(icon, icon_size=16, width=28, height=28, padding=0, tooltip=tooltip,
                             icon_color=BRAND_COLORS["primary"], on_click=lambda e: handler(job))

    # 게시 완료 글은 카드를 누르면 네이버 글이 열리므로, 작업(글·카드뉴스·쇼츠)을 다시 여는 길을 따로 둔다.
    links = [
        action(ft.Icons.EDIT_OUTLINED, "작업 열기", on_work),
        action(ft.Icons.COLLECTIONS_OUTLINED, "카드·쇼츠", on_studio),
    ] if on_work and on_studio else []

    return ft.Container(
        content=ft.Column(
            [
                ft.Text(
                    display_title(job, 60),
                    size=fs(12, scale),
                    font_family=FONT_SEMIBOLD,
                    weight=ft.FontWeight.BOLD,
                    max_lines=2,
                    overflow=ft.TextOverflow.ELLIPSIS,
                    color=BRAND_COLORS["text"],
                ),
                ft.Row(
                    [ft.Text(meta, size=fs(10, scale), color=BRAND_COLORS["text_muted"], expand=True), *links],
                    spacing=0,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ],
            spacing=2,
        ),
        bgcolor=SURFACE["card"],
        border_radius=8,
        padding=ft.Padding.symmetric(horizontal=10, vertical=7),
        border=ft.Border.all(1, SURFACE["border"]),
        ink=True,
        tooltip=hint,
        **({"url": direct_url} if direct_url else {"on_click": on_click}),
    )


def _build_board(campaigns: list[dict], scale: float, on_open, active_filter: str | None, on_work=None, on_studio=None,
                 on_library=None) -> ft.Control:
    """상태별 칸 — 칸마다 최근 글 몇 건만 보이고, 나머지는 [모두 보기]로 그 상태로 걸러진 보관함에서 본다."""
    allowed = set(CARD_FILTERS[active_filter]) if active_filter else None
    limit = FILTERED_LIMIT if active_filter else COLUMN_LIMIT
    columns: list[ft.Control] = []
    for status_key, column_title in BOARD_COLUMNS:
        statuses = _column_statuses(status_key)
        if allowed is not None and not (set(statuses) & allowed):
            continue
        matching = [c for c in campaigns if c["status"] in statuses]
        is_published = status_key == "published"
        if is_published:
            matching.sort(key=lambda c: c.get("published_at") or "", reverse=True)
        st = STATUS_STYLES.get(status_key, {"dot": BRAND_COLORS["primary"], "bg": "#EFECE6", "fg": BRAND_COLORS["text"]})
        header = ft.Row(
            [
                ft.Container(width=8, height=8, border_radius=4, bgcolor=st["dot"]),
                ft.Text(column_title, size=fs(13, scale), font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD, expand=True),
                ft.Container(
                    content=ft.Text(str(len(matching)), size=fs(11, scale), font_family=FONT_BOLD, color=st["fg"]),
                    bgcolor=st["bg"],
                    border_radius=10,
                    padding=ft.Padding.symmetric(horizontal=7, vertical=1),
                ),
            ],
            spacing=6,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        col_children: list[ft.Control] = [header]
        if not matching:
            col_children.append(
                ft.Container(
                    content=ft.Text("항목 없음", size=fs(11, scale), color=BRAND_COLORS["text_muted"]),
                    padding=ft.Padding.symmetric(vertical=12),
                    alignment=ft.Alignment.CENTER,
                )
            )
        col_children += [
            _job_card(j, scale, on_open, on_work if is_published else None, on_studio if is_published else None)
            for j in matching[:limit]
        ]
        if len(matching) > limit and on_library:
            target = {"status": LIBRARY_STATUS[status_key], "sort": "published" if is_published else "new"}
            col_children.append(ft.TextButton(f"모두 보기 ({len(matching)}건)", tooltip="보관함에서 이 상태의 글을 모두 봅니다",
                                              on_click=lambda e, t=target: on_library(t)))
        columns.append(
            ft.Container(
                content=ft.Column(col_children, spacing=6),
                bgcolor=SURFACE["subtle"],
                border=ft.Border.all(1, SURFACE["border"]),
                border_radius=12,
                padding=10,
                expand=True,
            )
        )
    return ft.Row(columns, spacing=10, vertical_alignment=ft.CrossAxisAlignment.START)


def _build_stale_notice(scale: float, on_library) -> list[ft.Control]:
    """오래 손대지 않은 글이 있으면 한 줄로 알리고, 누르면 보관함에서 오래된 순으로 연다."""
    counts = repo.stale_campaign_counts()
    total = sum(counts.values())
    if not total:
        return []
    parts = [f"{name} {n}" for key, name in BOARD_COLUMNS if (n := sum(counts.get(s, 0) for s in _column_statuses(key)))]
    return [ft.Container(
        content=ft.Row([
            ft.Icon(ft.Icons.HOURGLASS_BOTTOM, size=16, color="#8A6D3B"),
            ft.Text(f"{repo.STALE_DAYS}일 넘게 멈춘 글 {total}건 ({' · '.join(parts)})", size=fs(12, scale), color="#8A6D3B", expand=True),
            ft.Text("오래된 순으로 보기", size=fs(12, scale), font_family=FONT_SEMIBOLD, color="#8A6D3B"),
            ft.Icon(ft.Icons.CHEVRON_RIGHT, size=16, color="#8A6D3B"),
        ], spacing=6),
        bgcolor="#FFF6E5", padding=10, border_radius=8, ink=True,
        tooltip="이어서 쓰거나, 필요 없으면 보관·삭제하세요",
        on_click=lambda e: on_library({"stale": True, "sort": "touched"}),
    )]


def _clickable_card(card: ft.Control, key: str, active_filter: str | None, on_filter) -> ft.Control:
    selected = key == active_filter

    def on_click(e: ft.Event) -> None:
        on_filter(None if selected else key)

    return ft.Container(
        content=card,
        expand=True,
        ink=True,
        on_click=on_click,
        border_radius=12,
        border=ft.Border.all(2, BRAND_COLORS["primary"]) if selected else None,
        tooltip="다시 누르면 전체 보기" if selected else "누르면 이 상태의 글만 봅니다",
    )


def _build_failed_section(campaigns: list[dict], scale: float, refresh, view: dict, on_library) -> list[ft.Control]:
    """실패한 작업 — 한 줄로 접어 두고, 펼치면 최근 몇 건만. 펼친 상태는 다시 시도·삭제 뒤에도 유지한다(view)."""
    failed = sorted((c for c in campaigns if c["status"] == "failed"), key=lambda c: c.get("updated_at") or "", reverse=True)
    if not failed:
        return []

    rows: list[ft.Control] = []
    for job in failed[:FAILED_LIMIT]:
        def on_retry(e: ft.Event, job_id: str = job["id"]) -> None:
            repo.update_campaign(job_id, status="awaiting_media", publish_error=None)
            refresh(True)

        def on_delete(e: ft.Event, job: dict = job) -> None:
            confirm_delete_campaign(e.control.page, job, lambda: refresh(True))

        reason = job.get("publish_error") or "원인 미기록"
        rows.append(
            ft.Container(
                content=ft.Row(
                    [
                        ft.Column(
                            [
                                ft.Text(display_title(job, 60), font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD, size=fs(12, scale)),
                                ft.Text(reason, size=fs(11, scale), color=BRAND_COLORS["text_muted"], max_lines=2,
                                        overflow=ft.TextOverflow.ELLIPSIS, tooltip=reason),
                            ],
                            spacing=2,
                            expand=True,
                        ),
                        ft.OutlinedButton("다시 시도", icon=ft.Icons.REFRESH, on_click=on_retry),
                        ft.OutlinedButton("삭제", icon=ft.Icons.DELETE_OUTLINE, on_click=on_delete),
                    ],
                    spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                bgcolor=SURFACE["card"],
                border=ft.Border.all(1, "#F3C1BC"),
                border_radius=8,
                padding=10,
            )
        )
    if len(failed) > FAILED_LIMIT:
        rows.append(ft.TextButton(f"실패한 글 모두 보기 ({len(failed)}건)", on_click=lambda e: on_library({"status": "failed"})))

    box = ft.Column(rows, spacing=6, visible=bool(view.get("failed_open")))
    arrow = ft.Icon(ft.Icons.EXPAND_LESS if box.visible else ft.Icons.EXPAND_MORE, size=18, color="#B3261E")

    def toggle(e: ft.Event) -> None:
        view["failed_open"] = box.visible = not box.visible
        arrow.icon = ft.Icons.EXPAND_LESS if box.visible else ft.Icons.EXPAND_MORE
        section.update()

    section = ft.Container(
        content=ft.Column([
            ft.Container(
                content=ft.Row([
                    ft.Icon(ft.Icons.ERROR_OUTLINE, size=16, color="#B3261E"),
                    ft.Text(f"실패한 작업 {len(failed)}건", size=fs(12, scale), font_family=FONT_SEMIBOLD, color="#B3261E", expand=True),
                    arrow,
                ], spacing=6),
                ink=True, on_click=toggle, tooltip="누르면 펼치거나 접습니다",
            ),
            box,
        ], spacing=8),
        bgcolor="#FDECEA", padding=10, border_radius=8,
    )
    return [section]


def _build_reset_section(page: ft.Page, scale: float, campaigns: list[dict], file_count: int, total_bytes: int, refresh) -> list[ft.Control]:
    confirm = {"value": False}
    action_box = ft.Container()

    def build_actions() -> ft.Control:
        if not confirm["value"]:
            def on_ask(e: ft.Event) -> None:
                confirm["value"] = True
                action_box.content = build_actions()
                action_box.update()

            return ft.FilledButton("콘텐츠 초기화", icon=ft.Icons.DELETE_SWEEP_OUTLINED, bgcolor="#B3261E", on_click=on_ask)

        def on_confirm(e: ft.Event) -> None:
            removed = repo.reset_generated_content()
            files_removed = storage.clear_all()
            from core import library
            exports_freed = library.clear_exports()
            confirm["value"] = False
            refresh(True)
            page.show_dialog(ft.SnackBar(ft.Text(
                f"초기화했습니다 — 글 {removed['campaigns']}건, 사진 {files_removed}장, "
                f"카드·쇼츠 파일 {exports_freed / 1_048_576:.1f}MB, 제목 이력 {removed['titles']}건 삭제됨."
            )))

        def on_cancel(e: ft.Event) -> None:
            confirm["value"] = False
            action_box.content = build_actions()
            action_box.update()

        return ft.Column([
            ft.Container(
                content=ft.Text(
                    "정말 삭제할까요? 되돌릴 수 없습니다. 위에 적힌 글·사진·카드·쇼츠 파일·제목 이력이 전부 사라집니다.",
                    size=fs(12, scale), color="#8A6D3B",
                ),
                bgcolor="#FFF6E5", padding=10, border_radius=8,
            ),
            ft.Row([
                ft.FilledButton("네, 초기화합니다", on_click=on_confirm),
                ft.OutlinedButton("취소", on_click=on_cancel),
            ], spacing=8),
        ], spacing=8)

    action_box.content = build_actions()

    body = ft.Column([
        ft.Text(
            "앱에서 만든 작업 내용만 지웁니다 — 글(블로그 본문·인스타 캡션·검수 결과·카드 문구·쇼츠 대본), 올린 사진, "
            "카드 그림·AI 이미지·쇼츠 영상 파일, 제목 반복 방지 이력. 브랜드 킷, API 키, 모델·단가 설정, "
            "카드 종류·디자인, 키워드·이미지 분석 캐시는 그대로 남습니다.",
            size=fs(11, scale), color=BRAND_COLORS["text_muted"],
        ),
        ft.Text(
            f"- 글 {len(campaigns)}건\n"
            f"- 업로드 사진 {file_count}장 ({total_bytes / 1_048_576:.1f}MB)\n"
            f"- 카드·쇼츠 파일 {_exports_mb():.1f}MB\n"
            f"- 제목 이력 {repo.title_history_count()}건",
            size=fs(11, scale),
        ),
        action_box,
    ], spacing=8)

    return [ft.Divider(color=SURFACE["border"])] + collapsible("콘텐츠 초기화", body)


def _exports_mb() -> float:
    try:
        from core import library
        return library.exports_usage() / 1_048_576
    except Exception:  # noqa: BLE001
        return 0.0


def _won(value: float) -> str:
    return f"{value:,.0f}원"


def _build_body(page: ft.Page, scale: float, refresh, state: AppState, view: dict) -> ft.Control:
    campaigns = repo.list_campaigns()
    counts = repo.campaign_status_counts()
    month = repo.cost_this_month()
    file_count, total_bytes = storage.storage_usage()

    active = counts.get("awaiting_media", 0) + counts.get("queued", 0) + counts.get("processing", 0)
    drafts = counts.get("draft", 0)
    published = counts.get("published", 0)
    waiting = counts.get("ready_to_publish", 0)

    def on_refresh(e: ft.Event) -> None:
        refresh(True)

    def on_filter(key: str | None) -> None:
        view["filter"] = key
        refresh(True)

    async def open_job(job: dict) -> None:
        if job.get("status") == "published" and job.get("published_url"):
            await ft.UrlLauncher().launch_url(job["published_url"])
            return
        open_work(job)

    def open_work(job: dict) -> None:
        state.pending_workbench_campaign_id = job["id"]
        if state.navigate_to_workbench:
            state.navigate_to_workbench()

    def open_studio(job: dict) -> None:
        state.studio_campaign_id = job["id"]
        if state.navigate_to_studio:
            state.navigate_to_studio()

    def open_library(preset: dict) -> None:
        state.library_filter = dict(preset)
        if state.navigate_to_library:
            state.navigate_to_library()

    cost_note = f"{month['calls']}회 호출"
    if month["unpriced_calls"]:
        cost_note += f" · 단가 미등록 {month['unpriced_calls']}회 제외"
    controls: list[ft.Control] = [
        page_header(
            "파이프라인 대시보드",
            "메모 → 초안 → 게시까지의 진행 상황과 이번 달 AI 비용을 한눈에 봅니다(토큰 절감 내역은 설정 → 사용량). "
            "카드를 누르면 그 상태의 글만, 글을 누르면 워크벤치에서 그 글이 열립니다.",
            icon=ft.Icons.DASHBOARD_OUTLINED,
            actions=[ft.OutlinedButton("새로고침", icon=ft.Icons.REFRESH, on_click=on_refresh)],
            scale=scale,
        ),
    ]
    controls.append(_setup_panel(scale, state))
    controls.append(blog_panel.build(page, scale, state, refresh))
    warning = repo.budget_message()
    if warning:
        controls.append(ft.Container(
            content=ft.Text(warning, size=fs(12, scale), color="#8A6D3B"),
            bgcolor="#FFF6E5", padding=10, border_radius=8,
        ))
    active_filter = view.get("filter")
    controls += [
        ft.Row([
            _clickable_card(stat_card("작업 중", str(active), "소재 대기 + 생성 중", scale), "active", active_filter, on_filter),
            _clickable_card(stat_card("초안 완료", str(drafts), "검수 후 게시 가능", scale), "draft", active_filter, on_filter),
            _clickable_card(stat_card("게시 대기", str(waiting), "네이버 게시 화면에서 진행", scale), "ready", active_filter, on_filter),
            _clickable_card(stat_card("게시 완료", str(published), f"사진 {file_count}장 · {total_bytes / 1_048_576:.1f}MB", scale),
                            "published", active_filter, on_filter),
            ft.Container(content=stat_card("이번 달 AI 비용(추정)", _won(month["cost_krw"]), cost_note, scale), expand=True),
        ], spacing=12),
    ]
    controls += _build_failed_section(campaigns, scale, refresh, view, open_library)
    controls += _build_stale_notice(scale, open_library)
    if active_filter:
        label = {"active": "작업 중", "draft": "초안 완료", "ready": "게시 대기", "published": "게시 완료"}[active_filter]
        controls.append(ft.Row([
            ft.Icon(ft.Icons.FILTER_ALT_OUTLINED, size=16, color=BRAND_COLORS["secondary"]),
            ft.Text(f"'{label}' 글만 보는 중", size=fs(12, scale), color=BRAND_COLORS["secondary"]),
            ft.TextButton("전체 보기", on_click=lambda e: on_filter(None)),
        ], spacing=6))
    controls.append(_build_board(campaigns, scale, open_job, active_filter, open_work, open_studio, open_library))
    controls += _build_reset_section(page, scale, campaigns, file_count, total_bytes, refresh)

    return ft.Column(controls, spacing=14, scroll=ft.ScrollMode.AUTO, expand=True)


def build(page: ft.Page, state: AppState) -> ft.Control:
    scale = state.font_scale
    root = ft.Container(expand=True)

    view: dict = {"filter": None, "failed_open": False}

    def refresh(live: bool) -> None:
        root.content = _build_body(page, scale, refresh, state, view)
        if live:
            root.update()

    refresh(False)
    return root
