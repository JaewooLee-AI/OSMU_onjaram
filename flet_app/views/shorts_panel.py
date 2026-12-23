"""③ 쇼츠 제작 탭의 왼쪽 화면 — 카드 미리보기 자리에 쇼츠 장면을 보여 주고, 움직이는 미리보기도 같은 자리에서 재생한다.

탭을 열면 이미 그려 둔 카드 그림을 기다림 없이 먼저 보여 주고(`open`), 뒤에서 쇼츠 장면 화면을 그려 다 되면 바꿔 끼운다.
설정·대본이 바뀌면 `refresh()`: 잠깐(STILL_WAIT) 쉰 뒤 장면 화면을 다시 그린다(보던 그림은 그대로 두고 구석에 표시만).
움직이는 미리보기는 버튼을 눌렀을 때만 만들고, 만드는 동안 진행률과 [취소]를 보여 준다(취소하면 FFmpeg까지 바로 멈춤).
만들어 둔 완성 영상(목소리 포함)은 맨 위 상자에서 바로 연다 — 목소리 없는 미리보기를 완성본으로 여기지 않게 화면에도 '목소리 없음'을 표시한다.
마지막 요청만 살린다(세대 번호). AI·음성 호출이 없어 비용이 없고 결과는 데이터 폴더 previews/shorts_panel/에만 둔다.
"""
from __future__ import annotations

import base64
import functools
import os
import shutil
import threading
import time
from typing import Callable

import flet as ft

from cards import ffmpeg_tools, preview, shorts_preview
from flet_app.image_src import b64_src
from flet_app.theme import BRAND_COLORS, FONT_BOLD, FONT_MEDIUM, SURFACE, fs
from flet_app.views.card_studio import open_folder

BIG = (290, 516)
WIDTH = 404
STILL_WAIT = 0.6


def _u(control) -> None:
    try:
        control.update()
    except RuntimeError:
        pass


@functools.lru_cache(maxsize=80)
def _b64(path: str, width: int, stamp: int) -> str:
    return b64_src(path, width) or ""


def _src(path: str, width: int) -> str:
    """줄인 그림(같은 파일은 다시 줄이지 않는다 — 장면을 넘길 때마다 큰 PNG를 여러 장 읽던 것을 막음)."""
    try:
        return _b64(path, width, os.stat(path).st_mtime_ns)
    except OSError:
        return ""


def scene_cards(sb, paths: list[str] | None) -> list[str]:
    """쇼츠 장면 순서대로 늘어놓은 카드 그림(대본이 없으면 카드 순서대로). 아직 그리지 않은 카드가 있으면 빈 목록."""
    if not paths or not all(os.path.exists(p) for p in paths):
        return []
    spoken = [s for s in sb.shorts_scenes if (s.narration_script or "").strip()]
    return [paths[max(0, min((s.source_cards or [1])[0], len(paths)) - 1)] for s in spoken] or list(paths)


class _Stale(Exception):
    """만드는 동안 설정이 또 바뀜(또는 화면을 떠남) — 조용히 그만둔다."""


class ShortsPanel:
    """request() → {sb, campaign, seconds, options, key} | None. 화면의 지금 값을 모아 주는 함수(칸의 수정도 이때 저장).
    key가 같으면 다시 그리지 않는다."""

    def __init__(self, page: ft.Page, scale: float, request: Callable[[], dict | None],
                 finished: Callable[[], dict | None] | None = None, make: Callable[[], None] | None = None):
        self.page, self.scale, self.request = page, scale, request
        self.finished = finished or (lambda: None)      # 만들어 둔 완성 영상 {path, title, changed, relook}
        self.make = make or (lambda: None)              # [쇼츠 영상 만들기]와 같은 일(확인 창)
        self.gen, self.key, self.n = 0, None, 0
        self.stills: list[str] = []
        self.cards: list[str] = []            # 쇼츠 화면이 준비될 때까지 먼저 보여 줄 카드 그림
        self.movie: dict | None = None
        self.playing = self.want = self.drawing = False      # want: 움직이는 미리보기를 만드는(기다리는) 중
        self.temp, self.error, self.info, self.percent, self.job = False, "", "", "", None
        self.lock = threading.Lock()
        self.screen = ft.Container(width=BIG[0], height=BIG[1], border_radius=12, bgcolor="#20302A", alignment=ft.Alignment.CENTER,
                                   clip_behavior=ft.ClipBehavior.HARD_EDGE)
        self.where = ft.Text("", size=fs(12, scale))
        self.prev_btn = ft.IconButton(ft.Icons.CHEVRON_LEFT, on_click=lambda e: self.show(self.n - 1))
        self.next_btn = ft.IconButton(ft.Icons.CHEVRON_RIGHT, on_click=lambda e: self.show(self.n + 1))
        self.strip = ft.Row(spacing=6, width=WIDTH)
        self.play_btn = ft.FilledButton("움직이는 미리보기", icon=ft.Icons.PLAY_ARROW, on_click=self.toggle)
        self.sound_btn = ft.OutlinedButton("크게 보기 (목소리 없음)", icon=ft.Icons.OPEN_IN_NEW, visible=False,
                                           on_click=lambda e: self.movie and open_folder(self.movie["mp4"]),
                                           tooltip="미리보기를 PC의 동영상 플레이어로 엽니다. 목소리는 없고, 고른 배경 음악만 들립니다.")
        self.done_box = ft.Container(visible=False, width=WIDTH)
        self.note = ft.Text("", size=fs(10, scale), color=BRAND_COLORS["text_muted"], width=WIDTH)
        self.view = ft.Column([
            self.done_box,
            ft.Row([self.screen], alignment=ft.MainAxisAlignment.CENTER, width=WIDTH),
            ft.Row([self.prev_btn, self.where, self.next_btn], alignment=ft.MainAxisAlignment.CENTER, width=WIDTH),
            self.strip, ft.Row([self.play_btn, self.sound_btn], spacing=8, wrap=True, width=WIDTH), self.note,
        ], spacing=8, width=410, scroll=ft.ScrollMode.AUTO)

    # --- 밖에서 부르는 것 ----------------------------------------------------
    def open(self, sb, paths: list[str] | None) -> None:
        """탭을 엶: 가진 그림(쇼츠 화면, 없으면 카드)을 바로 보여 주고 뒤에서 쇼츠 화면을 준비한다."""
        self.cards = scene_cards(sb, paths)
        self.draw()
        self.refresh(0)

    def refresh(self, wait: float | None = None) -> None:
        """값이 바뀌었을 수 있다. 정말 바뀌었을 때만 다시 그린다."""
        self.gen += 1
        self.page.run_thread(lambda g=self.gen: self._work(g, STILL_WAIT if wait is None else wait))

    def stop(self) -> None:
        """탭·메뉴를 떠남: 뒤에서 만들던 것을 그만둔다(이미 만든 것은 그대로)."""
        self.gen += 1
        self.want = self.drawing = False

    def reset(self) -> None:
        """다른 글로 바꿈: 앞 글의 화면을 지운다."""
        self.stop()
        self.key, self.n, self.stills, self.cards, self.movie, self.job = None, 0, [], [], None, None
        self.playing = False
        self.error = self.info = ""
        self.draw()

    # --- 만들기 --------------------------------------------------------------
    def _check(self, gen: int) -> None:
        if gen != self.gen:
            raise _Stale

    def _pause(self, gen: int, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self._check(gen)
            time.sleep(0.05)
        self._check(gen)

    def _work(self, gen: int, wait: float) -> None:
        try:
            self._pause(gen, wait)
            with self.lock:                       # 앞선 작업이 그만둘 때까지 기다렸다가 하나씩
                self._check(gen)
                job = self.request()
                if job is None:
                    return
                if job["key"] != self.key:
                    self._make_stills(gen, job)
                self._make_movie(gen)
        except (_Stale, ffmpeg_tools.Cancelled):
            pass
        except Exception as exc:  # noqa: BLE001 — 뒤에서 도는 일이라 화면에 알린다
            if gen == self.gen:
                self.error, self.want = str(exc), False
        finally:
            if gen == self.gen:
                self.drawing = False
                self.draw()

    def _make_stills(self, gen: int, job: dict) -> None:
        self.key, self.job, self.movie, self.playing, self.drawing, self.error = job["key"], None, None, False, True, ""
        self.info = ""
        self.draw()
        base = os.path.join(preview.PREVIEW_DIR, "shorts_panel")
        out = os.path.join(base, f"{time.strftime('%H%M%S')}-{gen}")
        try:
            sb, self.temp = shorts_preview.working_copy(job["sb"], job["campaign"].get("brand_kit_id"), job["seconds"])
            stills = shorts_preview.layout_stills(sb, os.path.join(out, "stills"), job["options"].video_layout,
                                                  stop=lambda: gen != self.gen)
            self._check(gen)
        except BaseException:
            self.key = None                       # 끝내지 못했으니 다음에 다시 그린다
            raise
        for old in os.listdir(base):              # 새 그림이 다 된 뒤에 지난 것을 지운다
            if old != os.path.basename(out):
                shutil.rmtree(os.path.join(base, old), ignore_errors=True)
        self.stills, self.n, self.drawing = stills, min(self.n, len(stills) - 1), False
        self.job = {**job, "sb": sb, "out": out}
        self.draw()

    def _make_movie(self, gen: int) -> None:
        """[움직이는 미리보기]를 눌렀을 때만 만든다. [취소]를 누르거나 설정이 바뀌면 바로 멈춘다."""
        if not self.want or self.job is None or self.movie is not None or not ffmpeg_tools.available():
            return
        self.percent = ""
        self.draw()
        stop = lambda: gen != self.gen or not self.want  # noqa: E731

        def progress(msg: str) -> None:
            if not stop():
                self.percent = msg
                self._draw_screen()

        folder = os.path.join(self.job["out"], f"move-{gen}")
        try:
            res = shorts_preview.moving(self.job["sb"], folder, self.job["options"], progress, stop=stop)
            if stop():
                raise ffmpeg_tools.Cancelled
        except ffmpeg_tools.Cancelled:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        with open(res["webp"], "rb") as f:
            res["b64"] = base64.b64encode(f.read()).decode()
        self._check(gen)
        self.movie = res
        self.playing, self.want = self.want, False

    # --- 보기 ----------------------------------------------------------------
    def pictures(self) -> list[str]:
        return self.stills or self.cards

    def show(self, n: int) -> None:
        if self.pictures():
            self.n, self.playing = max(0, min(n, len(self.pictures()) - 1)), False
            self.draw()

    def toggle(self, e=None) -> None:
        self.info = ""
        if self.playing:
            self.playing = False
        elif self.movie is not None:
            self.playing = True
        else:
            self.want, self.error, self.percent = True, "", ""
            self.draw()                           # 누르자마자 로딩 표시부터
            if not self.drawing:                  # 장면 화면을 그리는 중이면 끝나는 대로 이어서 만든다
                self.refresh(0)
            return
        self.draw()

    def cancel(self, e=None) -> None:
        """움직이는 미리보기 만들기를 취소한다(장면 화면은 그대로)."""
        if self.want:
            self.want, self.info = False, "미리보기 만들기를 취소했습니다."
            self.draw()

    def _draw_screen(self) -> None:
        if self.playing and self.movie:
            self.screen.content = ft.Stack([
                ft.Image(src=self.movie["b64"], width=BIG[0], height=BIG[1], fit=ft.BoxFit.CONTAIN, gapless_playback=True),
                ft.Container(ft.Text("🔇 미리보기 · 목소리 없음", color="#FFFFFF", size=fs(10, self.scale)), left=8, bottom=8,
                             bgcolor="#99000000", border_radius=12, padding=ft.Padding.symmetric(horizontal=9, vertical=5)),
            ], width=BIG[0], height=BIG[1])
            return _u(self.screen)
        pics, center = self.pictures(), dict(width=BIG[0], height=BIG[1], alignment=ft.Alignment.CENTER)
        if not pics:
            self.screen.content = (ft.Text("쇼츠 화면을 그리지 못했습니다", color="#FFFFFF", size=fs(11, self.scale)) if self.error
                                   else ft.ProgressRing(width=28, height=28, color="#FFFFFF"))
            return _u(self.screen)
        self.n = max(0, min(self.n, len(pics) - 1))
        layers: list[ft.Control] = [ft.Image(src=_src(pics[self.n], BIG[0] * 2), width=BIG[0], height=BIG[1], fit=ft.BoxFit.CONTAIN,
                                             gapless_playback=True, opacity=0.35 if self.want else 1.0)]
        if self.want:
            layers.append(ft.Container(ft.Column([
                ft.ProgressRing(width=32, height=32, color="#FFFFFF"),
                ft.Text(self.percent or "미리보기를 준비하는 중…", color="#FFFFFF", size=fs(12, self.scale), font_family=FONT_MEDIUM),
                ft.FilledButton("취소", on_click=self.cancel, bgcolor="#FFFFFF", color=BRAND_COLORS["primary_dark"]),
            ], spacing=12, tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER), **center))
        elif self.drawing:                        # 보던 그림을 가리지 않고 구석에만 알린다
            layers.append(ft.Container(ft.Row([
                ft.ProgressRing(width=12, height=12, stroke_width=2, color="#FFFFFF"),
                ft.Text("쇼츠 화면 그리는 중", color="#FFFFFF", size=fs(10, self.scale)),
            ], spacing=6, tight=True), right=8, bottom=8, bgcolor="#99000000", border_radius=12,
                padding=ft.Padding.symmetric(horizontal=9, vertical=5)))
        self.screen.content = ft.Stack(layers, width=BIG[0], height=BIG[1])
        _u(self.screen)

    def _draw_done(self) -> None:
        done = self.finished()
        self.done_box.visible = done is not None
        if done is None:
            return
        old = bool(done["relook"] or done["changed"])
        rows: list[ft.Control] = []
        if old:                                         # 완성 영상이 지금 고른 것과 다르다 → 무엇을 눌러야 바뀌는지가 먼저 보이게
            if done["relook"]:
                was, now = done["relook"]
                head = f"⚠️ 완성 영상은 아직 '{now}' 모양이 아닙니다" if was else f"⚠️ 완성 영상이 '{now}' 모양이 아닐 수 있습니다"
                why = (f"완성 영상은 '{was}' 모양이고, 미리보기만 '{now}' 모양으로 바뀌었습니다. " if was else "어떤 모양으로 만들었는지 기록이 없는 영상입니다. ")
                label = f"'{now}' 모양으로 영상 만들기"
            else:
                head, why, label = "⚠️ 완성 영상은 고치기 전 내용입니다", "영상을 만든 뒤 대본이나 카드가 바뀌었습니다. ", "바뀐 내용으로 영상 만들기"
            rows += [ft.Text(head, size=fs(13, self.scale), font_family=FONT_BOLD, color="#8A6D3B"),
                     ft.Text(why + "아래 버튼을 누르면 완성 영상이 새로 만들어집니다.", size=fs(11, self.scale)),
                     ft.FilledButton(label, icon=ft.Icons.MOVIE, on_click=lambda e: self.make(), disabled=not ffmpeg_tools.available())]
        else:
            rows.append(ft.Text(f"🎬 {done['title']}", size=fs(12, self.scale), font_family=FONT_BOLD, color=BRAND_COLORS["primary_dark"]))
        see = ft.OutlinedButton if old else ft.FilledButton
        rows.append(ft.Row([see("예전 영상 보기" if old else "완성 영상 보기", icon=ft.Icons.PLAY_CIRCLE_OUTLINE, on_click=lambda e: open_folder(done["path"]),
                                tooltip="PC의 동영상 플레이어로 만들어 둔 쇼츠를 엽니다."),
                            ft.OutlinedButton("폴더 열기", icon=ft.Icons.FOLDER_OPEN, on_click=lambda e: open_folder(os.path.dirname(done["path"])))],
                           spacing=8, wrap=True))
        if old:
            rows.append(ft.Text(done["title"].replace("완성 영상", "예전 영상", 1), size=fs(10, self.scale), color=BRAND_COLORS["text_muted"]))
        rows.append(ft.Text("아래 화면은 목소리 없는 미리보기입니다.", size=fs(10, self.scale), color=BRAND_COLORS["text_muted"]))
        self.done_box.content = ft.Column(rows, spacing=6, tight=True)
        self.done_box.padding, self.done_box.border_radius = 10, 10
        self.done_box.bgcolor, self.done_box.border = ("#FFF8E8", ft.Border.all(1, "#C9A24B")) if old else (SURFACE["card"], ft.Border.all(1, BRAND_COLORS["primary"]))

    def draw(self) -> None:
        pics = self.pictures()
        count, on_cards = len(pics), not self.stills
        self._draw_done()
        self._draw_screen()
        if self.playing and self.movie:
            self.where.value = f"움직이는 미리보기 · 약 {self.movie['seconds']:.0f}초"
        elif pics:
            self.where.value = f"{self.n + 1} / {count} " + ("카드" if on_cards else "장면")
        else:
            self.where.value = "쇼츠 화면을 그리는 중…" if not self.error else ""
        self.prev_btn.disabled, self.next_btn.disabled = self.n <= 0 or not count, self.n >= count - 1
        tw = max(26, min(56, (WIDTH - (max(1, count) - 1) * 6) // max(1, count) - 6))
        self.strip.controls = [self._thumb(k, p, tw) for k, p in enumerate(pics)]
        self.play_btn.content = "장면별로 보기" if self.playing else ("만드는 중…" if self.want else "움직이는 미리보기")
        self.play_btn.icon = ft.Icons.PHOTO_LIBRARY_OUTLINED if self.playing else ft.Icons.PLAY_ARROW
        self.play_btn.disabled = self.want or not pics or not ffmpeg_tools.available()
        self.sound_btn.visible = self.movie is not None
        self.note.color = "#B3261E" if self.error else BRAND_COLORS["text_muted"]
        if self.error:
            self.note.value = f"❌ 미리보기를 만들지 못했습니다: {self.error}"
        elif on_cards and pics:
            self.note.value = "카드 그림을 먼저 보여 드립니다. 쇼츠 화면이 준비되면 바뀝니다."
        else:
            self.note.value = ((f"{self.info} " if self.info else "")
                               + ("아직 대본이 없어 카드 문장으로 만든 임시 대본입니다(저장하지 않음). " if self.temp and self.stills else "")
                               + "목소리 없는 미리보기입니다(비용 없음). 장면 길이는 글자 수로 어림해 완성본과 조금 다를 수 있습니다."
                               + "".join(f"\n⚠️ {w}" for w in (self.movie or {}).get("warnings", [])))
        _u(self.view)

    def _thumb(self, k: int, path: str, tw: int) -> ft.Control:
        on = k == self.n and not self.playing
        return ft.GestureDetector(
            on_tap=lambda e, k=k: self.show(k), mouse_cursor=ft.MouseCursor.CLICK,
            content=ft.Column([
                ft.Container(ft.Image(src=_src(path, tw * 2), width=tw, height=int(tw * 16 / 9), fit=ft.BoxFit.CONTAIN, border_radius=4),
                             border=ft.Border.all(2 if on else 1, BRAND_COLORS["primary"] if on else SURFACE["border"]), border_radius=6, padding=1),
                ft.Text(f"{k + 1:02d}", size=fs(10, self.scale), font_family=FONT_BOLD if on else FONT_MEDIUM,
                        color=BRAND_COLORS["primary_dark"] if on else BRAND_COLORS["text_muted"]),
            ], spacing=3, tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER))
