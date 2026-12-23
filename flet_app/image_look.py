"""'그림 느낌' 고르기 — AI 이미지 확인 창(워크벤치·스튜디오)이 같이 쓰는 드롭다운. 고른 값은 다음 창의 처음 값이 됩니다."""
from __future__ import annotations

import flet as ft

from cards import image_variety

NOTE = ("자동은 글마다 사진과 일러스트를 번갈아 고르고, 색감은 최근 그림과 다르게 합니다. 장면은 글 내용에 맞춰 새로 정합니다"
        "(글쓰기 모델 1회 — 그림값과 별도로 적은 글자 비용).")


def dropdown(width: int = 320) -> ft.Dropdown:
    return ft.Dropdown(label="그림 느낌", width=width, dense=True, value=image_variety.saved_choice(),
                       options=[ft.DropdownOption(key=k, text=t) for k, t in image_variety.look_choices()])


def take(dd: ft.Dropdown) -> str:
    """고른 값을 저장하고 돌려준다([만들기]를 누를 때)."""
    choice = image_variety.valid_choice(dd.value)
    image_variety.save_choice(choice)
    return choice
