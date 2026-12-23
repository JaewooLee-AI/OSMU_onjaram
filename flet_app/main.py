"""Flet desktop entry point for the OSMU workbench — the app's only UI.

core/ (data, storage, crypto), ai_workers/ (LLM pipeline, Naver automation)
and flet_app/ (views, simulators) are the whole application. Every view's
`build(page, state)` rebuilds its screen from `core.repo` each time it is
selected in the navigation rail.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Windows에서 콘솔(터미널)이 없거나(예: 더블클릭 실행, 빌드된 exe) 로케일이
# 영어가 아니면, sys.stdout/stderr의 기본 인코딩이 UTF-8이 아닌 legacy
# 코드페이지(한국어 환경은 cp949)로 잡힌다. 이 앱과 ai_workers/*의 print()들은
# 이모지 등 그 코드페이지에 없는 문자를 자주 찍는데, 인코딩 못 하면
# UnicodeEncodeError가 그 print() 호출부를 그대로 깨뜨린다 — 콘솔 로그 하나
# 때문에 실제 생성 파이프라인 전체가 조용히 실패하는 식으로 나타났다
# (ai_workers/content_writer.py의 _report()에서 실제로 재현됨). errors="replace"로
# 재설정해 두면 문자가 안 예쁘게 나올 수는 있어도 여기서 예외가 나는 일은
# 없다. reconfigure()가 없는 극히 오래된 스트림 대비 hasattr로 방어.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

import flet as ft

# flet_app/ sits next to core/ and ai_workers/ at the project root, so make
# sure that root is importable regardless of the CWD `flet run`/`python` is
# invoked from.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# .env must be loaded *before* core is imported: core.db resolves
# OSMU_DATA_DIR at import time, and core.crypto_utils reads
# ENCRYPTION_MASTER_KEY_BASE64. Without this, a master key moved into .env
# (as HANDOFF.md recommends) was invisible to this app, which then generated a
# fresh key and could no longer decrypt any stored API key.
#
# Explicit paths only. A bare load_dotenv() makes python-dotenv search from the
# *calling file*, found by walking the stack for a frame whose file exists on
# disk; inside the packaged exe every frame is virtual (e.g. '<sp_script>'),
# the walk runs off the top of the stack, and it dies on an internal assert —
# the exe crashed at startup. And .env is optional, so nothing about loading
# it is allowed to stop the app.
from dotenv import load_dotenv  # noqa: E402

for _env_path in (PROJECT_ROOT / ".env", Path.cwd() / ".env"):
    try:
        if _env_path.is_file():
            load_dotenv(_env_path)  # the first file found wins; never overrides
    except Exception as _exc:  # noqa: BLE001
        print(f"[main] .env 로드 건너뜀 ({_env_path}): {_exc}")

from core import repo  # noqa: E402
from core.brand_seed import apply_seed_fixes, seed_if_empty  # noqa: E402
from core.db import init_db  # noqa: E402

from flet_app.state import FONT_SCALE_STATE_KEY, AppState  # noqa: E402
from flet_app.theme import (  # noqa: E402
    APP_FONT,
    APP_FONTS,
    BRAND_COLORS,
    DEFAULT_FONT_SCALE,
    FONT_BOLD,
    FONT_SEMIBOLD,
    SURFACE,
    build_theme,
)
from flet_app.views import (  # noqa: E402
    brand_kit_view,
    dashboard_view,
    library_view,
    naver_publish_view,
    settings_view,
    studio_view,
    workbench_view,
)

# (아이콘, 선택됐을 때 아이콘, 라벨, 뷰 모듈 — None이면 플레이스홀더)
DESTINATIONS = [
    (ft.Icons.DASHBOARD_OUTLINED, ft.Icons.DASHBOARD, "대시보드", dashboard_view),
    (ft.Icons.EDIT_OUTLINED, ft.Icons.EDIT, "워크벤치", workbench_view),
    (ft.Icons.COLLECTIONS_OUTLINED, ft.Icons.COLLECTIONS, "카드·쇼츠", studio_view),
    (ft.Icons.FOLDER_OUTLINED, ft.Icons.FOLDER, "보관함", library_view),
    (ft.Icons.STYLE_OUTLINED, ft.Icons.STYLE, "브랜드 킷", brand_kit_view),
    (ft.Icons.SEND_OUTLINED, ft.Icons.SEND, "네이버 게시", naver_publish_view),
    (ft.Icons.SETTINGS_OUTLINED, ft.Icons.SETTINGS, "설정 · 토큰", settings_view),
]
DEFAULT_INDEX = 0  # 대시보드(시작 점검)
WORKBENCH_INDEX = 1  # DESTINATIONS 안 "워크벤치" 위치 — state.navigate_to_workbench가 씀


def _placeholder(label: str) -> ft.Control:
    return ft.Container(
        content=ft.Column(
            [
                ft.Text(label, size=20, weight=ft.FontWeight.BOLD),
                ft.Text("다음 작업에서 포팅될 화면입니다.", color=ft.Colors.GREY),
            ]
        ),
        padding=24,
    )


def main(page: ft.Page) -> None:
    init_db()
    # Generation runs in this process, so anything still 'processing' at
    # startup was cut off when the app last closed — see the repo docstring.
    interrupted = repo.recover_interrupted_processing()
    if interrupted:
        print(f"[main] {interrupted}개 콘텐츠가 이전 실행에서 생성 도중 중단되어 '실패'로 표시했습니다.")
    seeded = seed_if_empty()
    apply_seed_fixes()  # see core/brand_seed.SEED_FIXES
    try:  # 공식 가격표에서 미리 받아 둔 '날짜가 정해진 단가 변경'을 그날이 되면 적용(네트워크 안 씀)
        from core import google_catalog
        changed = google_catalog.apply_due_prices()
        if changed:
            print(f"[main] 예정된 단가 변경 적용: {', '.join(changed)}")
    except Exception as exc:  # noqa: BLE001 — 단가 갱신 실패가 앱 시작을 막지 않게
        print(f"[main] 예정 단가 적용 실패: {exc}")

    saved_scale = (repo.get_app_state(FONT_SCALE_STATE_KEY) or {}).get("value")
    state = AppState(font_scale=float(saved_scale) if saved_scale else DEFAULT_FONT_SCALE)

    page.title = "온자람 OSMU"
    # 브랜드 팔레트가 밝은 배경 기준이라 시스템이 다크 모드여도 항상 라이트로
    # 고정한다 — 안 그러면 커스텀 텍스트 테마 색상이 다크 모드 기본값과 어긋나
    # 글자가 안 보이는 문제가 생긴다.
    page.theme_mode = ft.ThemeMode.LIGHT
    page.bgcolor = SURFACE["canvas"]
    page.fonts = APP_FONTS                 # 한글 글꼴을 앱에 담아 씀(theme.APP_FONT)
    page.theme = build_theme(state.font_scale)
    page.window.width = 1280
    page.window.height = 860

    body = ft.Container(expand=True, padding=24, bgcolor=SURFACE["canvas"], content=ft.Text(""))
    current_index = [DEFAULT_INDEX]

    def show(index: int) -> None:
        current_index[0] = index
        _, _, label, module = DESTINATIONS[index]
        state.current_view = label
        state.before_leave = None   # 새 화면이 필요하면 다시 넣는다
        body.content = module.build(page, state) if module else _placeholder(label)
        body.update()

    def rerender() -> None:
        # 글자 크기가 바뀌면 기본 스타일(page.theme)과 지금 보고 있는 화면 둘 다
        # 다시 만들어야 한다 — 이미 만들어진 컨트롤들의 size=는 소급 적용되지 않는다.
        page.theme = build_theme(state.font_scale)
        show(current_index[0])
        page.update()

    state.request_rerender = rerender

    rail_brand = ft.Container(
        content=ft.Column(
            [
                ft.Container(
                    content=ft.Text("온", size=16, font_family=FONT_BOLD, color=ft.Colors.WHITE),
                    width=36,
                    height=36,
                    border_radius=10,
                    bgcolor=BRAND_COLORS["primary"],
                    alignment=ft.Alignment.CENTER,
                ),
                ft.Text("온자람", size=11, font_family=FONT_SEMIBOLD, color=BRAND_COLORS["primary_dark"]),
            ],
            spacing=4,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding.only(top=10, bottom=12),
    )

    rail = ft.NavigationRail(
        selected_index=DEFAULT_INDEX,
        label_type=ft.NavigationRailLabelType.ALL,
        min_width=92,
        bgcolor=SURFACE["rail"],
        indicator_color="#DCE9DF",
        leading=rail_brand,
        selected_label_text_style=ft.TextStyle(size=11, font_family=FONT_SEMIBOLD, color=BRAND_COLORS["primary_dark"]),
        unselected_label_text_style=ft.TextStyle(size=11, font_family=APP_FONT, color=BRAND_COLORS["text_muted"]),
        destinations=[
            ft.NavigationRailDestination(icon=icon, selected_icon=selected_icon, label=label)
            for icon, selected_icon, label, _ in DESTINATIONS
        ],
        on_change=lambda e: request_show(e.control.selected_index),
    )

    def request_show(index: int) -> None:
        """메뉴 이동. 지금 화면이 저장 안 한 수정을 갖고 있으면(before_leave) 먼저 묻고, 취소하면 그대로 머문다."""
        guard = state.before_leave
        if guard is None or index == current_index[0]:
            rail.selected_index = index
            rail.update()                     # 화면 안의 버튼으로 옮겨 온 경우에도 메뉴 표시가 따라오게
            show(index)
            return
        stay = current_index[0]
        rail.selected_index = stay            # 결정하기 전까지는 지금 메뉴에 표시를 둔다
        rail.update()

        def proceed() -> None:
            rail.selected_index = index
            rail.update()
            show(index)
        try:
            guard(proceed)
        except Exception as exc:  # noqa: BLE001 — 보호 장치가 고장 나도 이동은 막지 않는다
            print(f"[main] before_leave 실패: {exc}")
            proceed()

    def go_to_workbench() -> None:
        request_show(WORKBENCH_INDEX)

    state.navigate_to_workbench = go_to_workbench

    def go_to_studio() -> None:
        request_show(next(i for i, d in enumerate(DESTINATIONS) if d[3] is studio_view))

    state.navigate_to_studio = go_to_studio

    def go_to_library() -> None:
        request_show(next(i for i, d in enumerate(DESTINATIONS) if d[3] is library_view))

    state.navigate_to_library = go_to_library

    def go_to_settings() -> None:
        request_show(next(i for i, d in enumerate(DESTINATIONS) if d[3] is settings_view))

    state.navigate_to_settings = go_to_settings

    page.add(
        ft.Row(
            [rail, ft.VerticalDivider(width=1, color=SURFACE["border"]), body],
            expand=True,
            spacing=0,
        )
    )

    if seeded:
        page.show_dialog(ft.SnackBar(ft.Text("회사 자료 기반 Brand Kit을 초기 세팅했습니다.")))

    company = repo.get_company_profile()
    page.window.title = f"{company.get('sub_brand') or ''} OSMU 워크벤치".strip()

    show(DEFAULT_INDEX)


if __name__ == "__main__":
    from flet_app import video_upload
    # upload_dir: 브라우저 실행에서 큰 동영상을 진행률과 함께 받는 내장 업로드 자리(데스크톱에서는 쓰지 않음)
    ft.run(main, upload_dir=video_upload.prepare_server())
