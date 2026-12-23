"""설명서 그림 준비: 캡처(shots/*.png) → img/*.jpg, 시범 글의 카드 PNG → 카드 예시 띠, 쇼츠 장면 예시(docs/design/v9_*).

사용: OSMU_DATA_DIR=/tmp/osmu_manual_data python make_img.py   (seed_demo.py·cap*.py 다음에)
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

for src, name in (("v9_쇼츠_글자중심_공감.png", "shorts_typo_ed"), ("v9_쇼츠_글자중심_신뢰.png", "shorts_typo_rp")):
    Image.open(os.path.join(ROOT, "docs", "design", src)).convert("RGB").save(os.path.join(IMG, name + ".jpg"), quality=90)
print("ok", len(os.listdir(IMG)))
