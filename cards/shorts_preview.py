"""쇼츠 미리보기 — 음성·AI 호출 없이(비용 0) 완성본과 같은 렌더러로 그린다.

① 모양 비교 `layout_stills`: 쇼츠 모양(타이포그래픽·카드형, 필요하면 영상 띠 등)마다 장면별 화면 한 장.
② 움직이는 미리보기 `moving`: 무음 + (고른) 배경 음악, 낮은 프레임 수의 MP4와 앱 안에서 바로 움직이는 작은 WebP.
대본이 없으면 카드에서 규칙으로 만든 임시 대본을 쓴다(`working_copy`). 원래 스토리보드·글·완성한 쇼츠 파일은 건드리지 않는다.
장면 길이는 대본 글자 수로 어림한 값이라 실제 음성으로 만든 영상과 조금 다르다.
"""
from __future__ import annotations

import asyncio
import dataclasses
import os
import subprocess
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image

from cards import ai_video, design_templates, ffmpeg_tools, shorts_script
from cards.shorts_renderer import ShortsOptions, ShortsRendererService

LAYOUTS = ("graphic", "typo", "band", "full", "card")
MAIN_LAYOUTS = ("graphic", "typo")          # 고객이 고르는 두 가지. 나머지는 choices()가 필요할 때만 보여 준다
LAYOUT_NAMES = {"graphic": "타이포그래픽", "typo": "카드형", "band": "영상 띠", "full": "영상 전체 화면", "card": "카드 모양"}
MOVE_FPS = 12                 # 움직이는 미리보기의 초당 화면 수(완성본은 30)
MOVE_PARALLEL = min(3, max(1, (os.cpu_count() or 2) // 2))      # 장면 조각을 동시에 만드는 수(PC가 버벅이지 않게 코어의 절반까지)
STILL_FPS = 6                 # 정지 화면을 뽑을 때(장면마다 1초짜리)
WEBP_SIZE = (270, 480)
MOVE_NAME = "미리보기_목소리없음.mp4"
SILENT_WARNING = "테스트 전용"      # 렌더러의 무음 안내 — 미리보기에서는 당연한 일이라 보이지 않는다


def choices(sb=None, keep: str = "", every: bool = False) -> List[str]:
    """화면에서 고를 쇼츠 모양: 타이포그래픽·카드형 + 직접 올린 동영상이 있으면 영상 띠 + 이미 고른 것(keep). every: 이전 모양도 모두."""
    own_video = sb is not None and any(a.kind == "video" and a.source == "user" for a in sb.assets)
    return [k for k in LAYOUTS if every or k in MAIN_LAYOUTS or k == keep or (k == "band" and own_video)]


def working_copy(sb, kit_id: Optional[int] = None, seconds: int = 45, renew_long: bool = False) -> Tuple[Any, bool]:
    """(미리보기용 복사본, 임시 대본인지). 대본이 있으면 그대로, 없으면 규칙으로 만든다(AI 없음, 저장하지 않음).
    renew_long: 예전의 긴 대본이면 짧은 임시 대본으로 바꾼다 — 모양 비교 창용."""
    copy = sb.model_copy(deep=True)
    temp = not any((s.narration_script or "").strip() for s in copy.shorts_scenes) or (renew_long and shorts_script.is_long_script(copy))
    if temp:
        native = design_templates.native_shorts(design_templates.get(copy.design_id).layout)
        scenes, _ = shorts_script.convert_for(native, copy, kit_id, seconds, use_llm=False)
        shorts_script.apply_to_storyboard(copy, scenes)
        ai_video.reattach(copy)
    for sc in copy.shorts_scenes:
        sc.duration_seconds = max(shorts_script.MIN_SCENE_SEC, round(len(sc.narration_script or "") / shorts_script.CHARS_PER_SEC, 1))
    return copy, temp


def _render(sb, out_dir: str, options: ShortsOptions, fps: int, progress=None, parallel: int = 1,
            stop: Optional[Callable[[], bool]] = None) -> Tuple[str, ShortsRendererService]:
    service = ShortsRendererService(export_dir=out_dir)
    service.FPS, service.PARALLEL, service.stop = fps, parallel, stop
    path = asyncio.run(service.render_shorts_video(sb, progress_callback=progress, options=dataclasses.replace(
        options, frame_style="tri", voice="silent", tts_call=None)))
    return path, service


def layout_stills(sb, out_dir: str, layout: str, stop: Optional[Callable[[], bool]] = None) -> List[str]:
    """한 모양의 장면별 화면(글자가 다 나온 상태) PNG 경로."""
    if layout in MAIN_LAYOUTS:
        return [p for p, _ in ShortsRendererService(export_dir=out_dir).preview_stills(
            sb, out_dir, ShortsOptions(frame_style="tri", video_layout=layout))]
    short = sb.model_copy(deep=True)
    for sc in short.shorts_scenes:
        sc.duration_seconds = 1.0
    path, service = _render(short, out_dir, ShortsOptions(video_layout=layout, photo_motion="none", text_motion="none", transition="none"), STILL_FPS,
                            stop=stop)
    out = []
    for n, (start, _) in enumerate(service.last_timeline):
        raw = ffmpeg_tools.extract_frame(path, start + 0.6)
        if not raw:
            raise RuntimeError(f"{n + 1}번째 장면 화면을 뽑지 못했습니다")
        png = os.path.join(out_dir, f"still_{n + 1:02d}.png")
        with open(png, "wb") as f:
            f.write(raw)
        out.append(png)
    return out


class _FrameStream(Image.Image):
    """FFmpeg가 흘려 주는 프레임을 한 장씩만 메모리에 두고 Pillow의 여러 장 저장(n_frames·seek)에 넘긴다."""

    def __init__(self, pipe, size: Tuple[int, int], count: int, stop: Optional[Callable[[], bool]] = None):
        super().__init__()
        self._pipe, self._count, self._at, self._stop = pipe, count, -1, stop
        self._mode, self._size = "RGB", size
        self.seek(0)

    @property
    def n_frames(self) -> int:
        return self._count

    def tell(self) -> int:
        return max(0, self._at)

    def seek(self, frame: int) -> None:
        while self._at < frame:
            if self._stop is not None and self._stop():
                raise ffmpeg_tools.Cancelled
            raw = self._pipe.read(self._size[0] * self._size[1] * 3)
            if len(raw) == self._size[0] * self._size[1] * 3:      # 끝에서 한두 장 모자라면 마지막 화면을 그대로 둔다
                self.im = Image.frombytes("RGB", self._size, raw).im
            elif self._at < 0:
                raise RuntimeError("미리보기 영상을 읽지 못했습니다")
            self._at += 1


def to_webp(mp4: str, out: str, fps: int = MOVE_FPS, size: Tuple[int, int] = WEBP_SIZE,
            stop: Optional[Callable[[], bool]] = None) -> str:
    """MP4 → 앱 안에서 바로 움직이는 WebP(소리 없음, 계속 반복)."""
    count = max(1, int(ffmpeg_tools.probe_duration(mp4) * fps))
    proc = subprocess.Popen([ffmpeg_tools.ffmpeg(), "-v", "error", "-i", mp4, "-an", "-vf", f"fps={fps},scale={size[0]}:{size[1]}",
                             "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            **ffmpeg_tools.no_window())
    try:
        _FrameStream(proc.stdout, size, count, stop).save(out, "WEBP", save_all=True, duration=round(1000 / fps), loop=0, quality=62, method=0)
    finally:
        proc.stdout.close()
        proc.kill()
        proc.wait()
    return out


def moving(sb, out_dir: str, options: ShortsOptions, progress: Optional[Callable[[str], None]] = None,
           stop: Optional[Callable[[], bool]] = None) -> Dict[str, Any]:
    """움직이는 미리보기 → {mp4, webp, seconds, notes, warnings}. 목소리는 만들지 않고, 고른 배경 음악은 MP4에 넣는다.
    stop()이 참이 되면 바로 멈춘다(ffmpeg_tools.Cancelled)."""
    async def cb(pct: float, msg: str) -> None:
        if progress:
            progress(f"미리보기를 만드는 중… {int(pct * 90)}%")

    made, service = _render(sb, out_dir, options, MOVE_FPS, cb, MOVE_PARALLEL, stop)
    path = os.path.join(out_dir, MOVE_NAME)         # 완성본(final_shorts.mp4)과 같은 이름이면 플레이어에서 헷갈린다
    os.replace(made, path)
    if progress:
        progress("미리보기를 만드는 중… 95%")
    return {"mp4": path, "webp": to_webp(path, os.path.join(out_dir, "preview.webp"), stop=stop), "seconds": ffmpeg_tools.probe_duration(path),
            "notes": list(service.last_notes), "warnings": [w for w in service.last_warnings if not w.startswith(SILENT_WARNING)]}
