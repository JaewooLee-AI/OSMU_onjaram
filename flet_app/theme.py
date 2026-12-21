"""Flet-native replacement for core/theme.py's CSS injection.

The Streamlit version injects assets/custom.css and returns HTML-string
helpers (`stat_card`, `status_chip`, `palette_html`) fed to
`st.markdown(unsafe_allow_html=True)`. Flet desktop has no CSS/HTML layer for
native controls, so the same visual language (brand colors, stat cards,
status chips, the color palette swatches) is rebuilt here as small
Container/Text control trees instead of HTML strings.

Also owns font-size scaling for the ⚙️ 설정 화면의 글자 크기 조정 기능. Flet/
Flutter doesn't expose a single "scale every Text control, including ones
with an explicit size=" knob, so scaling has two halves: `build_theme(scale)`
sets the *default* sizes controls fall back to when they don't set their own
size (TextField labels/input text, etc.), and `fs()` is applied by callers at
every explicit `size=NN` literal for everything else (captions, headers,
stat cards). Both must be driven by the same `scale` value.
"""
from __future__ import annotations

import flet as ft

from core.brand_seed import BRAND_COLORS

SURFACE = {
    "canvas": "#FAF8F5",
    "rail": "#F3EFE7",
    "card": "#FFFFFF",
    "subtle": "#F6F3EC",
    "border": "#E5E0D6",
    "border_strong": "#D5CEC0",
}

STATUS_LABELS = {
    "awaiting_media": "소재 대기",
    "queued": "대기열",
    "processing": "생성 중",
    "draft": "초안 완료",
    "ready_to_publish": "게시 대기",
    "published": "게시 완료",
    "failed": "실패",
}

STATUS_STYLES = {
    "awaiting_media": {"bg": "#EFECE6", "fg": "#57534E", "border": "#DDD7CC", "dot": "#78716C"},
    "queued": {"bg": "#FFF5E6", "fg": "#9A5B13", "border": "#F2D8B3", "dot": "#D97706"},
    "processing": {"bg": "#FEF3C7", "fg": "#92400E", "border": "#F6D68B", "dot": "#D97706"},
    "draft": {"bg": "#EBF3ED", "fg": "#2E5A3C", "border": "#C5DFCD", "dot": "#4A7C59"},
    "ready_to_publish": {"bg": "#FDEEE9", "fg": "#B54A2E", "border": "#F3C8BA", "dot": "#E07A5F"},
    "published": {"bg": "#E6F4EA", "fg": "#1E6B38", "border": "#B8DEC3", "dot": "#1E8E3E"},
    "failed": {"bg": "#FDECEA", "fg": "#B3261E", "border": "#F3C1BC", "dot": "#D93025"},
}

# 설정 화면의 글자 크기 슬라이더가 고르는 값 — Slider(min=0.8, max=1.5)와 짝을 이룸.
DEFAULT_FONT_SCALE = 1.0
MIN_FONT_SCALE = 0.8
MAX_FONT_SCALE = 1.5


def fs(base: int, scale: float) -> int:
    """base 크기(디자인 기준 14pt 시절 값)에 사용자가 고른 배율을 적용한다."""
    return round(base * scale)


# 앱 글꼴: Pretendard 4종 웨이트(OFL, flet_app/assets/fonts) 정식 등록 — 합성 볼드 없이 선명한 위계를 만든다.
APP_FONT = "Pretendard"
FONT_MEDIUM = "PretendardMedium"
FONT_SEMIBOLD = "PretendardSemiBold"
FONT_BOLD = "PretendardBold"
APP_FONTS = {
    APP_FONT: "fonts/Pretendard-Regular.otf",
    FONT_MEDIUM: "fonts/Pretendard-Medium.otf",
    FONT_SEMIBOLD: "fonts/Pretendard-SemiBold.otf",
    FONT_BOLD: "fonts/Pretendard-Bold.otf",
}


def build_theme(scale: float = DEFAULT_FONT_SCALE) -> ft.Theme:
    return ft.Theme(
        font_family=APP_FONT,
        color_scheme=ft.ColorScheme(
            primary=BRAND_COLORS["primary"],
            on_primary=ft.Colors.WHITE,
            secondary=BRAND_COLORS["secondary"],
            on_secondary=ft.Colors.WHITE,
            tertiary=BRAND_COLORS["accent"],
            surface=SURFACE["canvas"],
            on_surface=BRAND_COLORS["text"],
            outline=SURFACE["border"],
        ),
        filled_button_theme=ft.FilledButtonTheme(
            style=ft.ButtonStyle(
                color=ft.Colors.WHITE,
                icon_color=ft.Colors.WHITE,
                shape=ft.RoundedRectangleBorder(radius=8),
            )
        ),
        outlined_button_theme=ft.OutlinedButtonTheme(
            style=ft.ButtonStyle(
                shape=ft.RoundedRectangleBorder(radius=8),
                side=ft.BorderSide(1, SURFACE["border_strong"]),
            )
        ),
        # 명시적 size=를 지정하지 않은 컨트롤(TextField 라벨·입력 글자 등)이
        # 기본값으로 삼는 크기. Material 기본값(body_medium=14 등)에 배율을
        # 곱해서 앱 전역 기본 글자 크기가 함께 커지고 작아지게 만든다.
        #
        # color를 반드시 명시한다 — 비워두면 Flutter의 기본 다크/라이트 테마
        # 색상 계산이 이 커스텀 TextTheme과 어긋나, 시스템이 다크 모드일 때
        # (이 맥이 다크 모드였음) 밝은 배경에 밝은 글자가 나와 텍스트가
        # 전부 안 보이는 문제가 실제로 발생했다.
        text_theme=ft.TextTheme(
            body_small=ft.TextStyle(size=fs(12, scale), color=BRAND_COLORS["text"], font_family=APP_FONT),
            body_medium=ft.TextStyle(size=fs(14, scale), color=BRAND_COLORS["text"], font_family=APP_FONT),
            body_large=ft.TextStyle(size=fs(16, scale), color=BRAND_COLORS["text"], font_family=APP_FONT),
            label_medium=ft.TextStyle(size=fs(12, scale), color=BRAND_COLORS["text"], font_family=FONT_MEDIUM),
            label_large=ft.TextStyle(size=fs(14, scale), color=BRAND_COLORS["text"], font_family=FONT_MEDIUM),
            title_medium=ft.TextStyle(size=fs(16, scale), color=BRAND_COLORS["text"], font_family=FONT_SEMIBOLD),
            title_large=ft.TextStyle(size=fs(22, scale), color=BRAND_COLORS["text"], font_family=FONT_BOLD),
            headline_small=ft.TextStyle(size=fs(24, scale), color=BRAND_COLORS["text"], font_family=FONT_BOLD),
        ),
    )


def page_header(
    title: str,
    subtitle: str = "",
    icon: str | None = None,
    actions: list[ft.Control] | None = None,
    scale: float = DEFAULT_FONT_SCALE,
) -> ft.Control:
    """화면 상단 공통 헤더 — 단색 아이콘 + 굵은 제목 + 우측 액션 + 선택적 부제."""
    left_parts: list[ft.Control] = []
    if icon:
        left_parts.append(
            ft.Container(
                content=ft.Icon(icon, size=20, color=BRAND_COLORS["primary"]),
                width=36,
                height=36,
                bgcolor="#EBF3ED",
                border_radius=10,
                alignment=ft.Alignment.CENTER,
            )
        )
    left_parts.append(
        ft.Text(title, size=fs(22, scale), font_family=FONT_BOLD, weight=ft.FontWeight.BOLD, color=BRAND_COLORS["text"])
    )
    top_row = ft.Row(
        [
            ft.Row(left_parts, spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER, expand=True),
            *(actions or []),
        ],
        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        spacing=12,
    )
    if not subtitle:
        return top_row
    return ft.Column(
        [
            top_row,
            ft.Text(subtitle, size=fs(12, scale), color=BRAND_COLORS["text_muted"]),
        ],
        spacing=4,
    )


def section_card(
    title: str,
    *controls: ft.Control,
    icon: str | None = None,
    step: str | None = None,
    scale: float = DEFAULT_FONT_SCALE,
    padding: int = 16,
) -> ft.Container:
    """화면 내 공통 섹션 카드 — 흰 배경 + 1px 웜 보더 + 일관된 헤더."""
    header_items: list[ft.Control] = []
    if step:
        header_items.append(
            ft.Container(
                content=ft.Text(step, size=fs(11, scale), font_family=FONT_BOLD, color=BRAND_COLORS["primary"]),
                bgcolor="#EBF3ED",
                border_radius=6,
                padding=ft.Padding.symmetric(horizontal=8, vertical=2),
            )
        )
    elif icon:
        header_items.append(ft.Icon(icon, size=18, color=BRAND_COLORS["primary"]))
    header_items.append(
        ft.Text(title, size=fs(14, scale), font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD, color=BRAND_COLORS["text"])
    )
    return ft.Container(
        content=ft.Column(
            [ft.Row(header_items, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER), *controls],
            spacing=10,
        ),
        bgcolor=SURFACE["card"],
        border=ft.Border.all(1, SURFACE["border"]),
        border_radius=12,
        padding=padding,
    )


def soft_badge(
    text: str,
    on: bool = True,
    bg: str | None = None,
    fg: str | None = None,
    scale: float = DEFAULT_FONT_SCALE,
) -> ft.Container:
    """저채도 파스텔 배지."""
    fill = bg or ("#EBF3ED" if on else "#F1F0EC")
    ink = fg or (BRAND_COLORS["primary_dark"] if on else BRAND_COLORS["text_muted"])
    return ft.Container(
        content=ft.Text(text, size=fs(10, scale), font_family=FONT_MEDIUM, color=ink),
        bgcolor=fill,
        padding=ft.Padding.symmetric(horizontal=8, vertical=3),
        border_radius=10,
    )


def stat_card(label: str, value: str, note: str = "", scale: float = DEFAULT_FONT_SCALE) -> ft.Container:
    controls = [
        ft.Text(label, size=fs(12, scale), font_family=FONT_MEDIUM, color=BRAND_COLORS["text_muted"]),
        ft.Text(value, size=fs(22, scale), font_family=FONT_BOLD, weight=ft.FontWeight.BOLD, color=BRAND_COLORS["primary_dark"]),
    ]
    if note:
        controls.append(ft.Text(note, size=fs(11, scale), color=BRAND_COLORS["text_muted"]))
    return ft.Container(
        content=ft.Column(controls, spacing=3, tight=True),
        bgcolor=SURFACE["card"],
        border_radius=12,
        padding=14,
        border=ft.Border.all(1, SURFACE["border"]),
    )


def status_chip(status: str, scale: float = DEFAULT_FONT_SCALE) -> ft.Container:
    st = STATUS_STYLES.get(status, {"bg": "#EFECE6", "fg": "#57534E", "border": "#DDD7CC", "dot": "#78716C"})
    return ft.Container(
        content=ft.Row(
            [
                ft.Container(width=6, height=6, border_radius=3, bgcolor=st["dot"]),
                ft.Text(STATUS_LABELS.get(status, status), size=fs(11, scale), font_family=FONT_SEMIBOLD, color=st["fg"]),
            ],
            spacing=5,
            tight=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        bgcolor=st["bg"],
        border=ft.Border.all(1, st["border"]),
        border_radius=20,
        padding=ft.Padding.symmetric(horizontal=9, vertical=3),
    )


def palette_row(scale: float = DEFAULT_FONT_SCALE) -> ft.Control:
    # 온자람 공식 브랜드 컬러 팔레트.
    names = {
        "primary": "세이지 그린",
        "secondary": "트러스트 네이비",
        "accent": "마인드 코랄",
        "mint": "소프트 오트",
        "bg": "웜 크림",
        "text": "차콜",
    }
    swatches = [
        ft.Column(
            [
                ft.Container(
                    width=48,
                    height=48,
                    bgcolor=BRAND_COLORS[key],
                    border_radius=10,
                    border=ft.Border.all(1, SURFACE["border"]),
                ),
                ft.Text(label, size=fs(11, scale), font_family=FONT_MEDIUM),
                ft.Text(BRAND_COLORS[key], size=fs(10, scale), color=BRAND_COLORS["text_muted"]),
            ],
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            spacing=3,
        )
        for key, label in names.items()
    ]
    return ft.Row(swatches, spacing=16, wrap=True)


def display_title(c: dict, limit: int = 40) -> str:
    """글을 목록에 보일 이름. 제목 → 원문 제목 → 메모 첫 줄 → '(제목 없음 · 만든 날)' 순(내부 id는 보여 주지 않음)."""
    title = (c.get("title") or c.get("source_title") or "").strip()
    if not title:
        memo = next((ln.strip() for ln in (c.get("memo") or "").splitlines() if ln.strip()), "")
        title = f"✎ {memo}" if memo else f"(제목 없음 · {(c.get('created_at') or '')[:10]})".replace(" · )", ")")
    return title if len(title) <= limit else title[:limit - 1] + "…"
