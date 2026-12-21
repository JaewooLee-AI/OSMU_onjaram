"""브랜드 킷.

킷은 사업 분야별로 여러 개를 둘 수 있습니다(개수 제한 없음). 화면은 세 부분입니다:
- 킷 목록: 새로 만들기(기본 킷 복사) · 복제 · 이름 변경 · 삭제 · 되살리기.
  삭제는 보관(숨김)이라 글에 남은 킷 연결이 끊기지 않습니다 — core/repo.archive_brand_kit.
- 고른 킷 편집: 페르소나·톤·팩트·용어집·SEO 키워드처럼 킷마다 다른 값.
- 회사 공통: 계정·금기어·가드레일처럼 어느 킷으로 쓰든 같은 값.

Business rules (carried over from the original Streamlit screen):
- a blank SEO-keyword weight cell means "no opinion yet" -> neutral 1.0, not 0
- a blank "검색 타깃" checkbox means still included, not excluded
- a keyword-competitiveness freshness warning must stay visible, since
  expiry silently turns off conversion weighting (ai_workers.keyword_research)
- the brand kit is pre-seeded on first launch (core/brand_seed.py), so this
  view never actually starts from an empty state
"""
from __future__ import annotations

import flet as ft

from ai_workers import content_mode, keyword_research, formatting
from core import repo
from core.brand_seed import KIT_PRESETS

from flet_app.components.editable_table import ColumnSpec, EditableTable
from flet_app.dialogs import ask_save_before_leave, confirm
from flet_app.state import AppState
from flet_app.theme import BRAND_COLORS, FONT_BOLD, FONT_SEMIBOLD, SURFACE, fs, page_header, palette_row

FEW_SHOT_DELIMITER = "\n---\n"


def build(page: ft.Page, state: AppState) -> ft.Control:
    root = ft.Container(expand=True)

    def render() -> None:
        root.content = _build_screen(page, state, render)
        root.update()

    root.content = _build_screen(page, state, render)
    return root


def _snack(page: ft.Page, text: str) -> None:
    page.show_dialog(ft.SnackBar(ft.Text(text)))


def _name_dialog(page: ft.Page, title: str, initial: str, ok_label: str, on_ok, note: str = "") -> None:
    """이름 하나를 받는 대화상자. `on_ok(name)`이 repo.BrandKitError를 내면 창을 닫지 않고 그 문장을 보여줍니다."""
    field = ft.TextField(label="킷 이름", value=initial, autofocus=True, width=360)
    error = ft.Text("", color="#B3261E", size=12)

    def submit(e: ft.Event) -> None:
        try:
            on_ok(field.value or "")
        except repo.BrandKitError as exc:
            error.value = str(exc)
            error.update()
            return
        page.pop_dialog()

    field.on_submit = submit
    page.show_dialog(ft.AlertDialog(
        modal=True,
        title=ft.Text(title),
        content=ft.Column(
            [*([ft.Text(note, size=12, color=BRAND_COLORS["text_muted"])] if note else []), field, error],
            tight=True, spacing=8,
        ),
        actions=[
            ft.TextButton("취소", on_click=lambda e: page.pop_dialog()),
            ft.FilledButton(ok_label, on_click=submit),
        ],
    ))


def _archive_dialog(page: ft.Page, kit: dict, others: list[dict], on_done) -> None:
    """킷 삭제(보관) 확인. 아직 게시하지 않은 글이 이 킷을 쓰면, 다른 킷으로 옮길지 고르게 합니다."""
    unpublished = repo.count_campaigns_using_kit(kit["id"])
    move_choice = [None]
    body: list[ft.Control] = [ft.Text(
        f"'{kit['name']}' 킷을 삭제할까요? 삭제한 킷은 이 화면 아래 '삭제한 킷'에서 언제든 되살릴 수 있습니다. "
        "이미 쓴 글에는 킷 이름이 그대로 남습니다.",
        size=13,
    )]
    confirm = ft.FilledButton("삭제", bgcolor="#B3261E", color=ft.Colors.WHITE)

    if unpublished:
        keep_key = "keep"
        choice = ft.Dropdown(
            label="아직 게시하지 않은 글을…",
            width=360,
            options=[ft.DropdownOption(key=str(k["id"]), text=f"'{k['name']}' 킷으로 옮기기") for k in others]
            + [ft.DropdownOption(key=keep_key, text="옮기지 않기 (이 킷으로 계속 다시 생성할 수 있음)")],
        )

        def on_choice(e: ft.Event) -> None:
            move_choice[0] = None if choice.value == keep_key else int(choice.value)
            confirm.disabled = not choice.value
            confirm.update()

        choice.on_select = on_choice
        confirm.disabled = True
        body += [
            ft.Text(
                f"⚠️ 아직 게시하지 않은 글 {unpublished}개가 이 킷을 씁니다. 다른 킷으로 옮길지 골라주세요. "
                "옮긴 글은 다음에 생성할 때부터 새 킷을 씁니다(이미 만든 초안은 그대로).",
                size=12, color="#8A6D3B",
            ),
            choice,
        ]
    error = ft.Text("", color="#B3261E", size=12)
    body.append(error)

    def do_archive(e: ft.Event) -> None:
        try:
            moved = repo.archive_brand_kit(kit["id"], move_unpublished_to=move_choice[0])
        except repo.BrandKitError as exc:
            error.value = str(exc)
            error.update()
            return
        page.pop_dialog()
        on_done(moved)

    confirm.on_click = do_archive
    page.show_dialog(ft.AlertDialog(
        modal=True,
        title=ft.Text("브랜드 킷 삭제"),
        content=ft.Column(body, tight=True, spacing=8, width=420),
        actions=[ft.TextButton("취소", on_click=lambda e: page.pop_dialog()), confirm],
    ))


def _build_kit_list(page: ft.Page, state: AppState, render, scale: float, kits: list[dict],
                    archived: list[dict], kit_id: int) -> ft.Control:
    def select(target: int) -> None:
        def go() -> None:
            state.editing_brand_kit_id = target
            render()
        if state.before_leave:   # 다른 킷으로 바꾸기 전에도 저장 안 한 수정을 묻는다
            state.before_leave(go)
        else:
            go()

    def on_new(e: ft.Event) -> None:
        base = kits[0]
        template_dd = ft.Dropdown(
            label="시작 템플릿 (분야별 분리 프리셋 권장)",
            width=380,
            value="track_a",
            options=[
                ft.DropdownOption(key=pk, text=f"✨ 분야 프리셋: {p['name']} ({p['industry']})")
                for pk, p in KIT_PRESETS.items()
            ]
            + [ft.DropdownOption(key="_copy", text=f"📄 '{base['name']}' 킷 그대로 복사")],
        )
        name_field = ft.TextField(
            label="킷 이름",
            value=repo.unique_kit_name(KIT_PRESETS["track_a"]["name"]),
            autofocus=True,
            width=380,
        )
        error = ft.Text("", color="#B3261E", size=12)

        def on_template_change(ev: ft.Event) -> None:
            chosen = template_dd.value
            if chosen in KIT_PRESETS:
                name_field.value = repo.unique_kit_name(KIT_PRESETS[chosen]["name"])
                name_field.update()

        template_dd.on_select = on_template_change

        def submit(ev: ft.Event) -> None:
            chosen = template_dd.value
            pkey = chosen if chosen in KIT_PRESETS else None
            try:
                new_id = repo.create_brand_kit(name_field.value or "", copy_from=base["id"], preset_key=pkey)
            except repo.BrandKitError as exc:
                error.value = str(exc)
                error.update()
                return
            page.pop_dialog()
            select(new_id)
            if pkey:
                _snack(page, f"'{name_field.value.strip()}' 분야 전용 킷을 만들었습니다.")
            else:
                _snack(
                    page,
                    f"'{name_field.value.strip()}' 킷을 만들었습니다. 내용은 '{base['name']}' 킷을 복사한 것이니 이 분야에 맞게 고쳐주세요.",
                )

        name_field.on_submit = submit
        page.show_dialog(ft.AlertDialog(
            modal=True,
            title=ft.Text("새 브랜드 킷"),
            content=ft.Column(
                [
                    ft.Text(
                        "사업 분야별로 페르소나·팩트·SEO 키워드가 분리된 프리셋으로 시작하거나, 기존 킷을 복사할 수 있습니다.",
                        size=12, color=BRAND_COLORS["text_muted"],
                    ),
                    template_dd,
                    name_field,
                    error,
                ],
                tight=True, spacing=8, width=400,
            ),
            actions=[
                ft.TextButton("취소", on_click=lambda ev: page.pop_dialog()),
                ft.FilledButton("만들기", on_click=submit),
            ],
        ))

    def on_duplicate(kit: dict) -> None:
        def create(name: str) -> None:
            select(repo.create_brand_kit(name, copy_from=kit["id"]))
            _snack(page, f"'{kit['name']}' 킷을 복제했습니다.")

        _name_dialog(page, f"'{kit['name']}' 킷 복제", repo.unique_kit_name(f"{kit['name']} 복사본"), "복제", create)

    def on_rename(kit: dict) -> None:
        def rename(name: str) -> None:
            repo.save_brand_kit(kit["id"], name=name)
            render()

        _name_dialog(
            page, "킷 이름 변경", kit["name"], "변경", rename,
            note="이미 쓴 글에는 그 글을 생성할 때의 이름이 남습니다.",
        )

    def on_archive(kit: dict) -> None:
        if len(kits) <= 1:
            _snack(page, "마지막 남은 브랜드 킷은 삭제할 수 없습니다. 새 킷을 먼저 만들어주세요.")
            return

        def done(moved: int) -> None:
            if state.editing_brand_kit_id == kit["id"]:
                state.editing_brand_kit_id = None
            render()
            _snack(page, f"'{kit['name']}' 킷을 삭제했습니다." + (f" 글 {moved}개를 옮겼습니다." if moved else ""))

        _archive_dialog(page, kit, [k for k in kits if k["id"] != kit["id"]], done)

    def on_restore(kit: dict) -> None:
        name = repo.restore_brand_kit(kit["id"])
        state.editing_brand_kit_id = kit["id"]
        render()
        _snack(page, f"'{name}' 킷을 되살렸습니다.")

    rows: list[ft.Control] = []
    for i, kit in enumerate(kits):
        selected = kit["id"] == kit_id
        rows.append(ft.Container(
            content=ft.Row(
                [
                    ft.Text(kit["name"], weight=ft.FontWeight.BOLD, size=fs(14, scale), expand=True),
                    *([ft.Text("기본 · 새 킷은 이 킷을 복사", size=fs(11, scale), color=BRAND_COLORS["text_muted"])] if i == 0 else []),
                    ft.Row([ft.Icon(ft.Icons.EDIT_OUTLINED, size=14, color=BRAND_COLORS["primary"]),
                            ft.Text("편집 중", size=fs(12, scale), font_family=FONT_SEMIBOLD, color=BRAND_COLORS["primary"])], spacing=4) if selected
                    else ft.TextButton("편집", on_click=lambda e, k=kit: select(k["id"])),
                    ft.TextButton("복제", icon=ft.Icons.CONTENT_COPY_OUTLINED, on_click=lambda e, k=kit: on_duplicate(k)),
                    ft.TextButton("이름 변경", on_click=lambda e, k=kit: on_rename(k)),
                    ft.TextButton("삭제", icon=ft.Icons.DELETE_OUTLINE, on_click=lambda e, k=kit: on_archive(k)),
                ],
            ),
            bgcolor="#EDE6DD" if selected else SURFACE["card"],
            border=ft.Border.all(1, BRAND_COLORS["primary"] if selected else SURFACE["border"]),
            border_radius=10,
            padding=ft.Padding.symmetric(horizontal=12, vertical=6),
        ))

    controls: list[ft.Control] = [
        ft.Row([ft.Icon(ft.Icons.STYLE_OUTLINED, size=18, color=BRAND_COLORS["primary"]),
                ft.Text("킷 목록", font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD, size=fs(15, scale))], spacing=6),
        ft.Text(
            "사업 분야마다 킷을 두고, 워크벤치에서 글마다 어느 킷으로 쓸지 고릅니다. "
            "분야에 맞지 않는 킷을 고르면 다른 분야 내용이 섞이니, 글의 주제에 맞는 킷을 골라주세요.",
            size=fs(12, scale), color=BRAND_COLORS["text_muted"],
        ),
        *rows,
        ft.Row([ft.FilledButton("새 킷 만들기", icon=ft.Icons.ADD, on_click=on_new)]),
    ]
    if archived:
        controls.append(ft.ExpansionTile(
            title=ft.Text(f"삭제한 킷 {len(archived)}개", size=fs(13, scale)),
            controls=[
                ft.Row([
                    ft.Text(k["name"], expand=True, size=fs(13, scale)),
                    ft.TextButton("되살리기", icon=ft.Icons.RESTORE, on_click=lambda e, k=k: on_restore(k)),
                ])
                for k in archived
            ],
        ))
    return ft.Column(controls, spacing=6)


def _build_screen(page: ft.Page, state: AppState, render) -> ft.Control:
    scale = state.font_scale
    kits = repo.list_brand_kits()
    archived = [k for k in repo.list_brand_kits(include_archived=True) if k.get("is_archived")]
    active_ids = {k["id"] for k in kits}
    kit_id = state.editing_brand_kit_id if state.editing_brand_kit_id in active_ids else kits[0]["id"]
    state.editing_brand_kit_id = kit_id
    existing = repo.get_brand_kit(kit_id)
    kit_name = existing.get("name") or ""

    # --- 회사 로고 (카드 표지·상담 안내·리포트 위 띠) ------------------------------
    # wrap 줄에는 expand 자식을 두면 화면이 회색으로 깨진다(Flutter Wrap 안의 Flexible) — 폭을 정해 둔다
    logo_row = ft.Row(spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER, wrap=True)
    logo_status = ft.Text("", size=fs(11, scale), color=BRAND_COLORS["text_muted"])

    def render_logo() -> None:
        from cards import brand as card_brand
        from flet_app.image_src import b64_src

        path = card_brand.from_db(None).logo_path
        thumb: ft.Control = (ft.Image(src=b64_src(path, 160) or "", width=72, height=72, fit=ft.BoxFit.CONTAIN)
                             if path else ft.Container(width=72, height=72, border_radius=36, bgcolor=SURFACE["border"],
                                                       alignment=ft.Alignment.CENTER,
                                                       content=ft.Text("없음", size=fs(10, scale), color=BRAND_COLORS["text_muted"])))
        logo_row.controls = [
            thumb,
            ft.OutlinedButton("로고 바꾸기" if path else "로고 올리기", icon=ft.Icons.UPLOAD_FILE, on_click=on_pick_logo),
            *([ft.TextButton("로고 빼기", on_click=on_clear_logo)] if path else []),
            ft.Column([ft.Text("카드뉴스 표지 왼쪽 위·상담 안내 카드·전문·신뢰(리포트) 위 띠, 쇼츠 첫 장면·상담 안내 장면에 들어갑니다 "
                               "(글마다 스튜디오 ①의 '회사 로고'에서 끌 수 있음). 투명 배경 PNG나 원형 로고, 가로세로 500px 이상을 권장합니다"
                               "(이 PC 데이터 폴더에만 저장 — 다른 PC에는 📦 데이터 옮기기 '회사'로).",
                               size=fs(11, scale), color=BRAND_COLORS["text_muted"]), logo_status], spacing=2, width=520),
        ]
        try:
            logo_row.update()
        except RuntimeError:        # 화면에 붙기 전(처음 그릴 때)
            pass

    async def on_pick_logo(e: ft.Event) -> None:
        from cards import brand as card_brand

        files = await ft.FilePicker().pick_files(allow_multiple=False, with_data=True, file_type=ft.FilePickerFileType.CUSTOM,
                                                 allowed_extensions=["png", "jpg", "jpeg", "webp"])
        if not files:
            return
        f = files[0]
        try:
            card_brand.save_logo(f.bytes if f.bytes else f.path)
            logo_status.value = "✅ 로고를 저장했습니다. 카드를 다시 그리면 들어갑니다."
        except (ValueError, OSError) as exc:
            logo_status.value = f"❌ {exc}"
        render_logo()

    def card_palette_row() -> ft.Control:
        """카드·쇼츠가 실제로 쓰는 기본 색(로고에서 뽑은 배색). 위 '브랜드 컬러'는 앱 화면과 브랜드 문서의 색이라 다를 수 있어 따로 보여 준다."""
        from cards import design_templates as dt
        names = {"primary": "진한 초록 (제목·면)", "secondary": "로고 초록 (포인트)", "accent": "코랄 (강조)",
                 "background": "옅은 크림 (바탕)", "dark_bg": "어두운 바탕"}
        sw = [ft.Column([ft.Container(width=40, height=40, bgcolor=dt.LOGO_COLORS[k], border_radius=8,
                                      border=ft.Border.all(1, SURFACE["border"])),
                         ft.Text(label, size=fs(10, scale)),
                         ft.Text(dt.LOGO_COLORS[k], size=fs(10, scale), color=BRAND_COLORS["text_muted"])],
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=2)
              for k, label in names.items() if k in dt.LOGO_COLORS]
        note = ft.Text("온자람 에디토리얼 카드와 쇼츠의 기본 색입니다(로고의 잎 초록·크림에서). 전문·신뢰(리포트) 디자인은 네이비를 씁니다. "
                       "글마다 카드·쇼츠 스튜디오 ①의 '배색'에서 다른 색(세이지 그린·네이비 등)으로 바꿀 수 있습니다.",
                       size=fs(11, scale), color=BRAND_COLORS["text_muted"], width=520)
        return ft.Row([*sw, note], spacing=14, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def on_clear_logo(e: ft.Event) -> None:
        from cards import brand as card_brand

        def go() -> None:
            card_brand.clear_logo()
            logo_status.value = "로고를 뺐습니다. 카드는 로고 없이 그립니다."
            render_logo()

        confirm(page, "로고 빼기", "회사 로고를 빼고 파일을 지울까요? 이미 그린 카드 그림은 그대로이고, 다시 그릴 때부터 로고가 빠집니다.",
                go, ok_label="로고 빼기")

    render_logo()

    # --- 기업 · 채널 ---------------------------------------------------------
    brand_name = ft.TextField(label="기업명", value=existing.get("brand_name") or "", expand=True)
    sub_brand = ft.TextField(label="브랜드명", value=existing.get("sub_brand") or "", expand=True)
    industry = ft.TextField(
        label="업종 · 사업 분야",
        value=existing.get("industry") or "",
        helper="이 킷이 다루는 분야. 키워드 추천과 글의 배경 설명에 쓰입니다.",
        expand=True,
    )
    homepage = ft.TextField(label="홈페이지", value=existing.get("homepage") or "", expand=True)
    phone = ft.TextField(label="대표 전화", value=existing.get("phone") or "", expand=True,
                         helper="카드뉴스·쇼츠 마지막 안내(상담 문의)에 그대로 들어갑니다.")
    email = ft.TextField(label="이메일", value=existing.get("email") or "", expand=True)
    address = ft.TextField(label="주소", value=existing.get("address") or "", expand=True)
    naver_blog_id = ft.TextField(
        label="네이버 블로그 아이디",
        value=existing.get("naver_blog_id") or "",
        helper="blog.naver.com/<아이디>. 반자동 게시가 이 블로그로 글을 올립니다.",
        expand=True,
    )
    instagram_handle = ft.TextField(
        label="인스타그램 핸들", value=existing.get("instagram_handle") or "", expand=True
    )

    guardrail_enabled = ft.Switch(
        label="의료법·표시광고법 컴플라이언스 가드레일",
        value=bool(existing.get("guardrail_enabled", True)),
    )

    persona = ft.TextField(
        label="브랜드 페르소나",
        value=existing.get("persona") or "",
        multiline=True,
        min_lines=4,
        max_lines=8,
        expand=True,
    )
    tone_and_manner = ft.TextField(
        label="톤앤매너 가이드",
        value=existing.get("tone_and_manner") or "",
        multiline=True,
        min_lines=6,
        max_lines=12,
        expand=True,
    )

    # --- 핵심 팩트 ------------------------------------------------------------
    core_facts_field = ft.TextField(
        label="핵심 팩트 (한 줄에 하나씩)",
        value="\n".join(existing.get("core_facts") or []),
        multiline=True,
        min_lines=8,
        max_lines=16,
        expand=True,
    )

    # --- 용어집 ---------------------------------------------------------------
    terminology = existing.get("terminology") or {}
    terminology_table = EditableTable(
        columns=[
            ColumnSpec("term", "용어", "text"),
            ColumnSpec("desc", "설명/올바른 표기", "text"),
        ],
        rows=[{"term": k, "desc": v} for k, v in terminology.items()],
    )

    # --- 원고 서식 (요청 4) ------------------------------------------------------
    design_template = ft.Dropdown(
        label="서식 템플릿", width=220,
        value=existing.get("design_template") if existing.get("design_template") in formatting.TEMPLATES else formatting.DEFAULT_TEMPLATE,
        options=[ft.DropdownOption(key=k, text=formatting.TEMPLATES[k]["label"]) for k in formatting.TEMPLATE_ORDER],
    )
    design_strength = ft.Dropdown(
        label="서식 강도 (기본값)", width=220,
        value=existing.get("design_strength") if existing.get("design_strength") in formatting.STRENGTHS else formatting.DEFAULT_STRENGTH,
        options=[ft.DropdownOption(key=k, text=formatting.STRENGTHS[k]["label"]) for k in formatting.STRENGTH_ORDER],
    )
    design_captions = ft.Column(
        [ft.Text(f"· {formatting.TEMPLATES[k]['label']} — {formatting.TEMPLATES[k]['desc']}", size=fs(12, scale),
                 color=BRAND_COLORS["text_muted"]) for k in formatting.TEMPLATE_ORDER]
        + [ft.Text("· 강도: " + " / ".join(f"{formatting.STRENGTHS[k]['label']} — {formatting.STRENGTHS[k]['desc']}"
                                          for k in formatting.STRENGTH_ORDER), size=fs(12, scale), color=BRAND_COLORS["text_muted"]),
           ft.Text("서식은 초안을 쓰는 같은 호출에서 함께 만들어져 비용이 거의 늘지 않습니다. 글마다 워크벤치에서 강도를 바꿀 수 있습니다.",
                   size=fs(11, scale), color=BRAND_COLORS["text_muted"])],
        spacing=2,
    )

    # --- 기본 콘텐츠 모드 -------------------------------------------------------
    mode_keys = content_mode.ORDER
    saved_mode = existing.get("default_content_mode") or content_mode.DEFAULT_MODE
    mode_dropdown = ft.Dropdown(
        label="기본 콘텐츠 모드",
        expand=True,
        value=saved_mode if saved_mode in mode_keys else content_mode.DEFAULT_MODE,
        options=[
            ft.DropdownOption(key=k, text=f"{content_mode.MODES[k]['icon']} {content_mode.MODES[k]['label']}")
            for k in mode_keys
        ],
    )
    mode_captions = ft.Column(
        [
            ft.Text(
                f"· {content_mode.MODES[k]['icon']} {content_mode.MODES[k]['label']} — "
                f"{content_mode.describe(k)}",
                size=fs(12, scale),
                color=BRAND_COLORS["text_muted"],
            )
            for k in mode_keys
        ]
    )

    # --- SEO 키워드 -----------------------------------------------------------
    keyword_weights = existing.get("keyword_weights") or {}
    non_target = set(existing.get("non_target_keywords") or [])
    keywords_table = EditableTable(
        columns=[
            ColumnSpec("keyword", "키워드", "text"),
            ColumnSpec("weight", "전환 가중치", "number", default=1.0, width=90),
            ColumnSpec("target", "검색 타깃", "checkbox", default=True),
        ],
        rows=[
            {
                "keyword": k,
                "weight": float(keyword_weights.get(k, 1.0)),
                "target": k not in non_target,
            }
            for k in (existing.get("seo_keywords") or [])
        ],
    )

    # 만료는 조용히 일어나고, 조용히 가중치 체계를 끕니다 — keyword_research.pool_freshness 참고.
    freshness = keyword_research.pool_freshness(existing.get("seo_keywords") or [])
    freshness_banner: ft.Control | None = None
    if freshness["stale"]:
        stale = freshness["stale"]
        freshness_banner = ft.Container(
            content=ft.Text(
                f"📉 경쟁도 측정이 만료된 키워드 {len(stale)}개: "
                f"{', '.join(stale[:6])}{'…' if len(stale) > 6 else ''}\n"
                "만료된 키워드는 전환 가중치가 적용되지 않고, 초안에 몇 번 나왔는지로만 순위가 "
                "정해집니다. ⚙️ 설정 페이지에서 재측정하세요.",
                color="#B3261E",
                size=fs(12, scale),
            ),
            bgcolor="#FDECEA",
            padding=10,
            border_radius=8,
        )
    elif freshness["days_left"] is not None:
        freshness_banner = ft.Text(
            f"📈 경쟁도 측정: 가장 오래된 것이 {freshness['oldest_document_age']:.0f}일 전 · "
            f"{freshness['days_left']:.0f}일 후 만료됩니다. 만료되면 전환 가중치가 조용히 꺼지므로, "
            "그 전에 ⚙️ 설정에서 재측정하세요.",
            size=fs(12, scale),
            color=BRAND_COLORS["text_muted"],
        )

    # --- 금기어 사전 -----------------------------------------------------------
    blacklist_map = existing.get("blacklist_map") or {}
    blacklist_table = EditableTable(
        columns=[
            ColumnSpec("bad", "금기어", "text"),
            ColumnSpec("good", "치환어", "text"),
        ],
        rows=[{"bad": k, "good": v} for k, v in blacklist_map.items()],
    )

    # --- Few-shot 샘플 ----------------------------------------------------------
    few_shot_field = ft.TextField(
        label="우수 포스팅 샘플 (여러 개면 빈 줄에 --- 로 구분)",
        value=FEW_SHOT_DELIMITER.join(existing.get("few_shot_samples") or []),
        multiline=True,
        min_lines=8,
        max_lines=16,
        expand=True,
    )

    # --- 저장 --------------------------------------------------------------
    save_status = ft.Text("", size=fs(12, scale), color="#1B6E3C")
    guardrail_warning_box = ft.Container(visible=not bool(existing.get("guardrail_enabled", True)))
    guardrail_warning_box.content = ft.Text(
        "가드레일이 꺼져 있습니다. 치료·완치 약속 같은 위반 표현이 검수 없이 발행될 수 있습니다.",
        color="#B3261E",
        size=fs(12, scale),
    )
    guardrail_warning_box.bgcolor = "#FDECEA"
    guardrail_warning_box.padding = 10
    guardrail_warning_box.border_radius = 8

    def on_save(e: ft.Event) -> None:
        core_facts = [line.strip() for line in (core_facts_field.value or "").splitlines() if line.strip()]
        few_shot_samples = [
            s.strip() for s in (few_shot_field.value or "").split(FEW_SHOT_DELIMITER.strip()) if s.strip()
        ]

        new_terminology = {
            row["term"]: row["desc"] for row in terminology_table.get_rows() if row["term"]
        }

        new_keywords: list[str] = []
        new_weights: dict[str, float] = {}
        new_non_targets: list[str] = []
        for row in keywords_table.get_rows():
            kw = row["keyword"]
            if not kw or kw in new_weights:
                continue
            new_keywords.append(kw)
            new_weights[kw] = row["weight"]
            if not row["target"]:
                new_non_targets.append(kw)

        repo.save_brand_kit(
            kit_id,
            industry=industry.value,
            persona=persona.value,
            tone_and_manner=tone_and_manner.value,
            core_facts=core_facts,
            terminology=new_terminology,
            seo_keywords=new_keywords,
            keyword_weights=new_weights,
            non_target_keywords=new_non_targets,
            default_content_mode=mode_dropdown.value,
            design_template=design_template.value,
            design_strength=design_strength.value,
            few_shot_samples=few_shot_samples,
        )

        save_status.value = (
            f"✅ '{kit_name}' 킷을 저장했습니다. (핵심 팩트 {len(core_facts)} · 용어 {len(new_terminology)} · "
            f"SEO 키워드 {len(new_keywords)} · 샘플 {len(few_shot_samples)})"
        )
        page.update()

    common_status = ft.Text("", size=fs(12, scale), color="#1B6E3C")

    def on_save_common(e: ft.Event) -> None:
        new_blacklist = {
            row["bad"]: row["good"] for row in blacklist_table.get_rows() if row["bad"]
        }
        repo.save_company_profile(
            brand_name=brand_name.value,
            sub_brand=sub_brand.value,
            homepage=homepage.value,
            phone=phone.value,
            email=email.value,
            address=address.value,
            naver_blog_id=naver_blog_id.value,
            instagram_handle=instagram_handle.value,
            guardrail_enabled=guardrail_enabled.value,
            blacklist_map=new_blacklist,
        )
        guardrail_warning_box.visible = not guardrail_enabled.value
        common_status.value = f"✅ 회사 공통 값을 저장했습니다. (금기어 {len(new_blacklist)}) 모든 킷에 적용됩니다."
        page.update()

    # --- 저장 안 한 수정 보호: 화면을 연 순간의 값과 비교해, 메뉴·킷을 바꿀 때 저장할지 묻는다 -------------
    def _kit_snapshot():
        return (industry.value, persona.value, tone_and_manner.value, core_facts_field.value, few_shot_field.value,
                mode_dropdown.value, design_template.value, design_strength.value,
                repr(terminology_table.get_rows()), repr(keywords_table.get_rows()))

    def _common_snapshot():
        return (brand_name.value, sub_brand.value, homepage.value, phone.value, email.value, address.value,
                naver_blog_id.value, instagram_handle.value, guardrail_enabled.value, repr(blacklist_table.get_rows()))

    base = {"kit": _kit_snapshot(), "common": _common_snapshot()}

    def save_kit(e=None) -> None:
        on_save(e)
        base["kit"] = _kit_snapshot()

    def save_common(e=None) -> None:
        on_save_common(e)
        base["common"] = _common_snapshot()

    def before_leave(proceed) -> None:
        names, saves = [], []
        try:
            if _kit_snapshot() != base["kit"]:
                names.append(f"'{kit_name}' 킷")
                saves.append(save_kit)
            if _common_snapshot() != base["common"]:
                names.append("회사 공통 값")
                saves.append(save_common)
        except Exception:  # noqa: BLE001 — 비교가 안 되면 묻지 않고 보낸다
            names = []
        if not names:
            proceed()
            return
        ask_save_before_leave(page, names, saves, proceed)

    state.before_leave = before_leave

    save_button = ft.FilledButton(f"'{kit_name}' 킷 저장", icon=ft.Icons.SAVE, on_click=save_kit)
    common_save_button = ft.FilledButton("회사 공통 저장", icon=ft.Icons.SAVE, on_click=save_common)

    # --- 제목 반복 방지 (Streamlit에선 "폼 밖" 제약이 있었지만 Flet엔 없음) -------
    history_count = repo.title_history_count()
    history_list = ft.Column(
        [ft.Text(f"• {t}", size=fs(12, scale)) for t in repo.recent_titles(50)],
        scroll=ft.ScrollMode.AUTO,
        height=200,
        visible=False,
    )

    def toggle_history(e: ft.Event) -> None:
        history_list.visible = not history_list.visible
        page.update()

    def clear_history(e: ft.Event) -> None:
        repo.clear_title_history()
        history_list.controls = []
        save_status.value = "제목 이력을 삭제했습니다."
        page.update()

    history_section = ft.Column(
        [
            ft.Row([ft.Icon(ft.Icons.HISTORY, size=18, color=BRAND_COLORS["primary"]),
                    ft.Text("제목 반복 방지", font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD)], spacing=6),
            ft.Text(
                f"지금까지 생성한 제목 {history_count}건을 기억해, 새 제목이 과거 제목과 문장 구조까지 "
                "겹치면 자동으로 다시 짓습니다. 이 이력은 캠페인을 삭제해도 남습니다.",
                size=fs(12, scale),
                color=BRAND_COLORS["text_muted"],
            ),
            ft.Row(
                [
                    ft.TextButton(f"이력 {history_count}건 보기/숨기기", on_click=toggle_history),
                    ft.TextButton("제목 이력 전체 삭제", icon=ft.Icons.DELETE_OUTLINE, on_click=lambda e: confirm(
                        page, "제목 이력을 모두 지울까요?", "지금까지 만든 제목 기억이 사라져, 예전 제목과 비슷한 제목이 다시 나올 수 있습니다. 되돌릴 수 없습니다.",
                        lambda: clear_history(e))),
                ]
            ),
            history_list,
        ]
    )

    return ft.Column(
        [
            page_header(
                "브랜드 킷",
                "여기 등록한 내용은 매 생성마다 프롬프트에 그대로 주입됩니다 (유사도 검색이 아니라 전체 주입).",
                icon=ft.Icons.STYLE_OUTLINED,
                scale=scale,
            ),
            ft.Divider(color=SURFACE["border"]),
            _build_kit_list(page, state, render, scale, kits, archived, kit_id),
            ft.Divider(color=SURFACE["border"]),
            ft.Row([ft.Icon(ft.Icons.EDIT_OUTLINED, size=18, color=BRAND_COLORS["primary"]),
                    ft.Text(f"'{kit_name}' 킷 편집", size=fs(18, scale), font_family=FONT_BOLD, weight=ft.FontWeight.BOLD)], spacing=6),
            ft.Text(
                "아래 값은 이 킷으로 쓰는 글에만 쓰입니다. 저장하지 않고 다른 킷이나 메뉴로 가려 하면 저장할지 묻습니다.",
                size=fs(12, scale),
                color=BRAND_COLORS["text_muted"],
            ),
            industry,
            persona,
            tone_and_manner,
            ft.Divider(color=SURFACE["border"]),
            ft.Row([ft.Icon(ft.Icons.FACT_CHECK_OUTLINED, size=16, color=BRAND_COLORS["primary"]),
                    ft.Text("핵심 팩트", font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD)], spacing=6),
            core_facts_field,
            ft.Divider(color=SURFACE["border"]),
            ft.Row([ft.Icon(ft.Icons.MENU_BOOK_OUTLINED, size=16, color=BRAND_COLORS["primary"]),
                    ft.Text("용어집", font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD)], spacing=6),
            terminology_table.build(),
            ft.Divider(color=SURFACE["border"]),
            mode_dropdown,
            mode_captions,
            ft.Divider(color=SURFACE["border"]),
            ft.Row([ft.Icon(ft.Icons.FORMAT_PAINT_OUTLINED, size=16, color=BRAND_COLORS["primary"]),
                    ft.Text("원고 서식", font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD)], spacing=6),
            ft.Row([design_template, design_strength], spacing=10, wrap=True),
            design_captions,
            ft.Divider(color=SURFACE["border"]),
            ft.Row([ft.Icon(ft.Icons.SEARCH, size=16, color=BRAND_COLORS["primary"]),
                    ft.Text("SEO 키워드 (네이버 블로그 전용)", font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD)], spacing=6),
            ft.Text(
                "이 킷의 분야 키워드만 넣어주세요. 키워드를 새로 고르거나 분야를 더하는 작업은 "
                "설정 → 네이버 API에서 대상 킷을 고른 뒤 합니다.",
                size=fs(12, scale), color=BRAND_COLORS["text_muted"],
            ),
            keywords_table.build(),
            *([freshness_banner] if freshness_banner else []),
            ft.Divider(color=SURFACE["border"]),
            few_shot_field,
            ft.Row([save_button, save_status]),
            ft.Divider(thickness=2, color=SURFACE["border_strong"]),
            ft.Row([ft.Icon(ft.Icons.APARTMENT_OUTLINED, size=18, color=BRAND_COLORS["primary"]),
                    ft.Text("회사 공통 (모든 킷에 적용)", size=fs(18, scale), font_family=FONT_BOLD, weight=ft.FontWeight.BOLD)], spacing=6),
            ft.Text("브랜드 컬러", font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD),
            palette_row(scale=scale),
            ft.Text("카드뉴스·쇼츠 기본 배색 (로고 배색)", font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD),
            card_palette_row(),
            ft.Text("회사 로고", font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD),
            logo_row,
            ft.Text("기업 · 채널", font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD),
            ft.Row([brand_name, sub_brand]),
            ft.Row([homepage, naver_blog_id, instagram_handle]),
            ft.Row([phone, email, address]),
            ft.Divider(color=SURFACE["border"]),
            guardrail_enabled,
            ft.Row([ft.Icon(ft.Icons.BLOCK_OUTLINED, size=16, color="#B3261E"),
                    ft.Text("금기어 치환 사전 (의료법·표시광고법)", font_family=FONT_SEMIBOLD, weight=ft.FontWeight.BOLD)], spacing=6),
            blacklist_table.build(),
            ft.Row([common_save_button, common_status]),
            guardrail_warning_box,
            ft.Divider(color=SURFACE["border"]),
            history_section,
        ],
        scroll=ft.ScrollMode.AUTO,
        expand=True,
        spacing=10,
    )
