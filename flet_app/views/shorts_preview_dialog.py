"""③ 쇼츠 모양 고르기 창 — 왼쪽 휴대폰 크기 화면(장면 넘겨 보기·움직이는 미리보기), 오른쪽 모양마다 [이 모양 선택].

AI·음성 호출이 없어 비용이 없고, 글·대본·완성한 쇼츠 파일은 바꾸지 않는다(그림은 데이터 폴더 previews/shorts/).
"""
from __future__ import annotations

import base64
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

import flet as ft

from cards import ffmpeg_tools, preview, shorts_ed, shorts_preview, shorts_script
from cards.shorts_renderer import ShortsOptions
from flet_app.image_src import b64_src
from flet_app.theme import BRAND_COLORS, FONT_SEMIBOLD, SURFACE, fs
from flet_app.views.card_studio import compare_indexes, open_folder

BIG = (243, 432)
THUMB = (81, 144)


def _u(control) -> None:
    try:
        control.update()
    except RuntimeError:      # 아직 붙기 전이거나 이미 닫은 창
        pass


def thumb_scenes(sb, limit: int = 3) -> list[int]:
    """비교 줄에 작게 보일 대표 장면 번호(0부터): 대표 카드(표지·글·목록)를 보여 주는 장면."""
    spoken = [s for s in sb.shorts_scenes if (s.narration_script or "").strip()]
    of_card: dict[int, int] = {}
    for n, sc in enumerate(spoken):
        of_card.setdefault((sc.source_cards or [1])[0] - 1, n)
    picks = sorted({of_card[i] for i in compare_indexes(sb, limit) if i in of_card})
    return picks or list(range(min(limit, len(spoken))))


def open_shorts_preview(page: ft.Page, scale: float, sb, campaign: dict, seconds: int, options: Callable[[str], ShortsOptions],
                        current: str, on_choose: Callable[[str], None], on_close: Callable[[], None] = lambda: None,
                        layouts=shorts_preview.MAIN_LAYOUTS, recommended: str = "") -> ft.AlertDialog:
    """sb는 읽기만 한다. options(모양) = 지금 화면에서 고른 움직임·음악 옵션, on_choose(모양) = [이 모양 선택](지금 고른 모양도 다시 고를 수 있다), on_close = 창을 닫은 뒤,
    layouts = 견줄 모양들, recommended = 이 글에 추천하는 모양."""
    layouts = [*layouts, *([current] if current not in layouts else [])]
    muted = BRAND_COLORS["text_muted"]
    base = os.path.join(preview.PREVIEW_DIR, "shorts", campaign["id"])
    shutil.rmtree(base, ignore_errors=True)
    out_dir = os.path.join(base, time.strftime("%H%M%S"))
    V: dict = {"layout": current, "n": 0, "stills": {}, "errors": {}, "movies": {}, "playing": False, "closed": False, "busy": False, "cancel": False,
               "sbs": {}, "thumbs": {}}

    screen = ft.Container(width=BIG[0], height=BIG[1], border_radius=10, clip_behavior=ft.ClipBehavior.HARD_EDGE,
                          bgcolor="#20302A", alignment=ft.Alignment.CENTER)
    phone = ft.Container(content=screen, padding=8, border_radius=20, bgcolor="#1B1B1B")
    where = ft.Text("", size=fs(11, scale), text_align=ft.TextAlign.CENTER, width=170)
    prev_btn = ft.IconButton(ft.Icons.CHEVRON_LEFT, tooltip="앞 장면")
    next_btn = ft.IconButton(ft.Icons.CHEVRON_RIGHT, tooltip="다음 장면")
    move_btn = ft.FilledButton("움직이는 미리보기", icon=ft.Icons.PLAY_ARROW)
    sound_btn = ft.OutlinedButton("크게 보기 (목소리 없음)", icon=ft.Icons.OPEN_IN_NEW, visible=False,
                                  tooltip="미리보기를 PC의 동영상 플레이어로 엽니다. 목소리는 없고, 고른 배경 음악만 들립니다.")
    status = ft.Text("", size=fs(10, scale), color=muted, width=290)
    note = ft.Text("⏳ 미리보기를 준비하는 중…", size=fs(11, scale), color=muted)
    rows = {k: ft.Container(padding=10, border_radius=10) for k in layouts}

    def big(src: str) -> ft.Control:
        return ft.Image(src=src, width=BIG[0], height=BIG[1], fit=ft.BoxFit.CONTAIN, gapless_playback=True)

    def show_screen() -> None:
        k, n = V["layout"], V["n"]
        stills, movie = V["stills"].get(k), V["movies"].get(k)
        name = shorts_preview.LAYOUT_NAMES[k]
        if V["playing"] and movie:
            screen.content = big(movie["b64"])
            where.value = f"{name} · 약 {movie['seconds']:.0f}초"
        elif stills:
            screen.content = big(b64_src(stills[min(n, len(stills) - 1)], BIG[0] * 2) or "")
            where.value = f"{name} · {n + 1} / {len(stills)} 장면"
        else:
            screen.content = (ft.Text("이 모양은 그리지 못했습니다", color="#FFFFFF", size=fs(11, scale)) if k in V["errors"]
                              else ft.ProgressRing(width=26, height=26, color="#FFFFFF"))
            where.value = name
        if V["busy"]:
            move_btn.content, move_btn.icon = ("취소하는 중…" if V["cancel"] else "만들기 취소"), ft.Icons.CLOSE
        elif V["playing"] and movie:
            move_btn.content, move_btn.icon = "장면별로 보기", ft.Icons.PHOTO_LIBRARY_OUTLINED
        else:
            move_btn.content, move_btn.icon = "움직이는 미리보기", ft.Icons.PLAY_ARROW
        move_btn.disabled = (V["busy"] and V["cancel"]) or V["layout"] not in V["sbs"] or not ffmpeg_tools.available()
        sound_btn.visible = bool(movie)
        for c in (screen, where, move_btn, sound_btn):
            _u(c)

    def draw_row(k: str) -> None:
        on = k == V["layout"]
        stills = V["stills"].get(k)
        if stills:
            pics: ft.Control = ft.Row([ft.Container(
                ft.Image(src=b64_src(stills[i], THUMB[0] * 2) or "", width=THUMB[0], height=THUMB[1], fit=ft.BoxFit.CONTAIN, border_radius=5),
                on_click=lambda e, kk=k, i=i: select(kk, i), tooltip="왼쪽에 크게 보기") for i in V["thumbs"].get(k, []) if i < len(stills)], spacing=8)
        elif k in V["errors"]:
            pics = ft.Text(f"❌ {V['errors'][k]}", size=fs(10, scale), color="#B3261E", width=300)
        else:
            pics = ft.Container(ft.ProgressRing(width=20, height=20), height=THUMB[1], width=THUMB[0], alignment=ft.Alignment.CENTER)
        used = k == current
        rows[k].bgcolor = "#EBF3ED" if on else SURFACE["card"]
        rows[k].border = ft.Border.all(1, BRAND_COLORS["primary"] if on else SURFACE["border"])
        rows[k].content = ft.Row([
            ft.Column([ft.Text(shorts_preview.LAYOUT_NAMES[k], size=fs(12, scale), font_family=FONT_SEMIBOLD),
                       ft.Text("이 글에 추천", size=fs(10, scale), color=BRAND_COLORS["accent"], visible=k == recommended),
                       ft.Text("✓ 지금 고른 모양", size=fs(10, scale), color=BRAND_COLORS["primary"], visible=used),
                       ft.FilledButton("이 모양 선택", on_click=lambda e, kk=k: choose(kk)),
                       ft.OutlinedButton("크게 보기", on_click=lambda e, kk=k: select(kk, V["n"]))], spacing=6, width=140),
            pics], spacing=12, vertical_alignment=ft.CrossAxisAlignment.START)
        _u(rows[k])

    def select(k: str, n: int) -> None:
        V["layout"], V["n"], V["playing"] = k, min(n, max(0, len(V["stills"].get(k) or [0]) - 1)), False
        for kk in rows:
            draw_row(kk)
        show_screen()

    def step(d: int) -> None:
        count = len(V["stills"].get(V["layout"]) or [])
        if count:
            V["n"], V["playing"] = (V["n"] + d) % count, False
            show_screen()

    def closed(e=None) -> None:
        if not V["closed"]:
            V["closed"] = True
            on_close()

    def close(e=None) -> None:
        page.pop_dialog()
        closed()

    def choose(k: str) -> None:
        page.pop_dialog()
        on_choose(k)
        closed()

    def on_move(e) -> None:
        k = V["layout"]
        if V["busy"]:
            V["cancel"] = True
            return show_screen()
        if V["playing"]:
            V["playing"] = False
            return show_screen()
        if k in V["movies"]:
            V["playing"] = True
            return show_screen()
        V["busy"], V["cancel"] = True, False
        show_screen()

        def tell(msg: str) -> None:
            status.value = msg
            _u(status)

        def work() -> None:
            try:
                res = shorts_preview.moving(V["sbs"][k], os.path.join(out_dir, f"move_{k}"), options(k), lambda m: tell("⏳ " + m),
                                            stop=lambda: V["cancel"] or V["closed"])
                with open(res["webp"], "rb") as f:
                    res["b64"] = base64.b64encode(f.read()).decode()
                V["movies"][k] = res
                V["playing"] = V["layout"] == k          # 만드는 동안 다른 모양을 눌렀으면 그 화면을 빼앗지 않는다
                tell("🔇 목소리는 없습니다. 장면 길이는 글자 수로 어림해 완성본과 조금 다를 수 있습니다."
                     + "".join(f"\n⚠️ {w}" for w in res["warnings"]))
            except ffmpeg_tools.Cancelled:
                tell("미리보기 만들기를 취소했습니다.")
            except Exception as exc:  # noqa: BLE001
                tell(f"❌ 움직이는 미리보기를 만들지 못했습니다: {exc}")
            V["busy"] = False
            show_screen()

        page.run_thread(work)

    prev_btn.on_click = lambda e: step(-1)
    next_btn.on_click = lambda e: step(1)
    move_btn.on_click = on_move
    sound_btn.on_click = lambda e: open_folder(V["movies"][V["layout"]]["mp4"]) if V["layout"] in V["movies"] else None

    def prepare() -> None:
        try:
            copy, temp = shorts_preview.working_copy(sb, campaign.get("brand_kit_id"), seconds, renew_long=True)
            for k in layouts:                            # 모든 모양이 같은 대본을 쓴다
                V["sbs"][k], V["thumbs"][k] = copy, thumb_scenes(copy)
        except Exception as exc:  # noqa: BLE001
            note.value = f"❌ 미리보기를 만들지 못했습니다: {exc}"
            for k in rows:
                V["errors"][k] = "대본을 만들지 못했습니다"
                draw_row(k)
            show_screen()
            return _u(note)
        text = ("" if not temp else "지금 대본은 예전의 긴 대본이라 카드 문장으로 만든 짧은 임시 대본으로 보여 줍니다(저장하지 않음). "
                if shorts_script.is_long_script(sb) else "아직 대본이 없어 카드 문장으로 만든 임시 대본입니다(저장하지 않음). ")
        text += "모양을 바꿔도 대본은 그대로입니다. AI·음성을 쓰지 않아 비용이 없습니다. 작은 그림을 누르면 왼쪽에 크게 보입니다."
        spoken = [s for s in copy.shorts_scenes if (s.narration_script or "").strip()]
        bare = sum(1 for n, s in enumerate(spoken) if not _has_media(copy, s, n))
        if bare and {"band", "full"} & set(layouts):
            text += f" 사진·동영상이 없는 {bare}장면은 '영상 띠'·'영상 전체 화면'에서도 카드 모양으로 나옵니다."
        note.value = text
        _u(note)

        def one(k: str) -> None:
            if V["closed"]:
                return
            try:
                if k not in shorts_preview.MAIN_LAYOUTS and not ffmpeg_tools.available():
                    raise RuntimeError("FFmpeg를 찾을 수 없습니다")
                V["stills"][k] = shorts_preview.layout_stills(V["sbs"][k], os.path.join(out_dir, k), k, stop=lambda: V["closed"])
            except ffmpeg_tools.Cancelled:
                return
            except Exception as exc:  # noqa: BLE001 — 한 모양이 실패해도 나머지는 보여 준다
                V["errors"][k] = str(exc)
            draw_row(k)
            if k == V["layout"] and not V["playing"]:
                show_screen()

        with ThreadPoolExecutor(max_workers=2) as pool:       # 지금 고른 모양부터
            list(pool.map(one, [current] + [k for k in layouts if k != current]))

    for k in rows:
        draw_row(k)
    show_screen()
    dlg = ft.AlertDialog(
        title=ft.Text("쇼츠 모양 고르기"), on_dismiss=closed,
        content=ft.Container(width=860, height=650, content=ft.Column([
            ft.Text("마음에 드는 모양의 [이 모양 선택]을 누르세요. 고르면 그 모양으로 완성 영상을 만들지 이어서 여쭤봅니다.", size=fs(12, scale), font_family=FONT_SEMIBOLD),
            note,
            ft.Row([
                ft.Column([phone, ft.Row([prev_btn, where, next_btn], spacing=0, tight=True), move_btn, sound_btn, status], spacing=6, width=310,
                          horizontal_alignment=ft.CrossAxisAlignment.CENTER, scroll=ft.ScrollMode.AUTO),
                ft.Column([rows[k] for k in layouts], spacing=8, expand=True, scroll=ft.ScrollMode.AUTO,
                          horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
            ], spacing=16, expand=True, vertical_alignment=ft.CrossAxisAlignment.START)], spacing=10)),
        actions=[ft.TextButton("닫기", on_click=close)],
    )
    page.show_dialog(dlg)
    page.run_thread(prepare)
    return dlg


def _has_media(sb, scene, n: int) -> bool:
    if shorts_ed.relay_videos(sb):
        return True
    slide = sb.card_slides[max(0, min((scene.source_cards or [1])[0], len(sb.card_slides)) - 1)]
    media = shorts_ed.media_for(sb, scene, slide, {}, n)
    return media is not None and media.usable()
