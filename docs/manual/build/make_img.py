"""설명서 그림 준비: 캡처(shots/*.png) → img/*.jpg, 시범 글의 카드 PNG → 카드 예시 띠, 표지 모양·쇼츠 두 모양 예시.

사용: OSMU_DATA_DIR=/tmp/osmu_manual_more python make_img.py   (seed_demo.py·cap*.py 다음에)
"""
import glob
import json
import os
import sqlite3

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
SHOTS = "/tmp/manual_build/shots"
IMG = os.path.join(HERE, "img")
DATA = os.environ.get("OSMU_DATA_DIR", "/tmp/osmu_manual_data")
os.makedirs(IMG, exist_ok=True)

for p in sorted(glob.glob(os.path.join(SHOTS, "*.png"))):
    Image.open(p).convert("RGB").save(os.path.join(IMG, os.path.basename(p)[:-4] + ".jpg"), quality=88)

# 작은 상자를 읽을 수 있게 확대한 그림(1280×860 화면 좌표의 왼쪽 위, 폭 800)
for name, x, y in (("56_choose_make", 110, 100), ("57_old_video", 110, 110)):
    src = os.path.join(SHOTS, name + ".png")
    if os.path.exists(src):
        box = [round(v * 1.5) for v in (x, y, x + 800, y + 800 * 860 / 1280)]
        Image.open(src).convert("RGB").crop(box).save(os.path.join(IMG, name + "_zoom.jpg"), quality=90)


def strip(files, name, h=540, gap=20):
    ims = [Image.open(f).convert("RGB") for f in files]
    ims = [im.resize((round(im.width * h / im.height), h), Image.LANCZOS) for im in ims]
    out = Image.new("RGB", (sum(i.width for i in ims) + gap * (len(ims) - 1), h), "white")
    x = 0
    for im in ims:
        out.paste(im, (x, 0))
        x += im.width + gap
    out.save(os.path.join(IMG, name + ".jpg"), quality=90)
    print(name, out.size)


# 시범 글 두 개의 카드 — 디자인으로 구분하고(에디토리얼·신뢰 리포트), 글마다 가장 최근에 그린 묶음을 쓴다
con = sqlite3.connect(f"file:{os.path.join(DATA, 'osmu.db')}?mode=ro", uri=True)
for cid, raw in con.execute("SELECT id, card_storyboard FROM campaigns WHERE card_storyboard IS NOT NULL"):
    dirs = [d for d in glob.glob(os.path.join(DATA, "exports", "cards", cid, "*")) if glob.glob(d + "/slide_*.png")]
    if dirs:
        design = json.loads(raw).get("design_id") or ""
        strip(sorted(glob.glob(max(dirs, key=os.path.getmtime) + "/slide_*.png")), "cards_rp" if design.startswith("report") else "cards_ed")

# 표지 모양·카드 속 사진·쇼츠 두 모양 예시 — 시범 글로 그린다(AI 없음, 글에 저장하지 않음)
import asyncio
import sys
import tempfile

sys.path.insert(0, ROOT)
from cards import shorts_preview
from cards.card_renderer import CardNewsRendererService
from cards.schema import EditableStoryboard

posts = {}
for cid, raw in con.execute("SELECT id, card_storyboard FROM campaigns WHERE card_storyboard IS NOT NULL"):
    sb = EditableStoryboard.model_validate_json(raw)
    posts["rp" if sb.design_id.startswith("report") else "ed"] = sb
tmp = tempfile.mkdtemp(prefix="osmu_manual_")


def card(index, name, **look):
    sb = posts["ed"].model_copy(deep=True)
    for k, v in look.items():
        setattr(sb.brand_elements, k, v)
    out = os.path.join(tmp, name)
    os.makedirs(out, exist_ok=True)
    return asyncio.run(CardNewsRendererService(export_dir=out).render_all_slides(sb))[index]


strip([card(0, "cover_" + c, cover_style=c) for c in ("full", "split", "type", "quote")], "cover_styles")
strip([card(1, "fit_" + f, photo_fit=f) for f in ("whole", "fill")], "photo_fits")
for key, layout, name in (("ed", "graphic", "shorts_graphic"), ("ed", "typo", "shorts_card")):
    sb, _ = shorts_preview.working_copy(posts[key])
    out = os.path.join(tmp, name)
    os.makedirs(out, exist_ok=True)
    strip(shorts_preview.layout_stills(sb, out, layout), name, h=596)
print("ok", len(os.listdir(IMG)))
