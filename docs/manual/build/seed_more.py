"""설명서 캡처용 '글이 많이 쌓이고 모델까지 지정된' 상태 만들기 — seed_demo.py로 만든 데이터의 **사본**에 더한다.

사용: cp -R /tmp/osmu_manual_data /tmp/osmu_manual_more && OSMU_DATA_DIR=/tmp/osmu_manual_more python seed_more.py
모델 이름·단가는 docs/pricing/google_pricing_baseline.json(공식 가격표에서 읽은 값)에서 가져온다. AI를 부르지 않는다.
"""
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
sys.path.insert(0, ROOT)
assert os.environ.get("OSMU_DATA_DIR") == "/tmp/osmu_manual_more"

from core import repo
from core.db import get_conn

with open(os.path.join(ROOT, "docs", "pricing", "google_pricing_baseline.json"), encoding="utf-8") as f:
    PRICES = json.load(f)["models"]


def model(slot, model_id, caps):
    p = PRICES[model_id]
    opts = {"per_image_2k": p["per_image_2k"]} if "per_image_2k" in p else {}
    ref = repo.upsert_model("google", model_id, model_id, caps, per_image=p.get("per_image"), per_second=p.get("per_second"), options=opts)
    if "output" in p:
        with get_conn() as conn:
            conn.execute("insert or replace into model_prices (vendor, model, input_per_mtok, output_per_mtok) values ('google', ?, ?, ?)",
                         (model_id, p["input"], p["output"]))
    repo.set_slot(slot, ref)


model("text", "gemini-3.8-flash", ["text", "vision"])
model("text_premium", "gemini-4-carbon", ["text"])
model("image", "gemini-nano-banana-3", ["image"])
model("tts", "gemini-3.8-flash-tts", ["tts"])
model("video", "gemini-omni-1.2-flash", ["video"])

# 복사한 폴더의 파일 경로를 이 폴더 기준으로 바꾼다(그대로 두면 카드의 사진 연결이 풀린다)
with get_conn() as conn:
    for (table,) in conn.execute("select name from sqlite_master where type = 'table' and name not like 'sqlite_%'").fetchall():
        for col in conn.execute(f'pragma table_info("{table}")').fetchall():
            if "TEXT" in (col[2] or "").upper() or "JSON" in (col[2] or "").upper():
                conn.execute(f'update "{table}" set "{col[1]}" = replace("{col[1]}", ?, ?) where "{col[1]}" like ?',
                             ("/tmp/osmu_manual_data", "/tmp/osmu_manual_more", "%/tmp/osmu_manual_data%"))

# 임시 로고(실제 로고 아님)·AI 영상 견본(합성 그라데이션)·완성 영상(무음)을 넣고 카드를 다시 그린다
import asyncio
import subprocess

from PIL import Image, ImageDraw

from cards import ai_video, brand, ffmpeg_tools, shorts_script
from cards.fonts import korean_font
from cards.shorts_renderer import ShortsOptions, ShortsRendererService
from cards.paths import EXPORTS_DIR
from core import storage
from flet_app.views import shorts_studio
from flet_app.views.card_studio import load_storyboard, render_storyboard, save_storyboard, sync_assets

os.makedirs("/tmp/manual_build", exist_ok=True)
logo = Image.new("RGBA", (600, 600), (0, 0, 0, 0))
d = ImageDraw.Draw(logo)
d.ellipse([10, 10, 590, 590], fill="#FBECC5", outline="#4A7C59", width=26)
d.text((300, 300), "LOGO", font=korean_font(150, "bold"), fill="#4A7C59", anchor="mm")
logo.save("/tmp/manual_build/placeholder_logo.png")
with open("/tmp/manual_build/placeholder_logo.png", "rb") as f:
    brand.save_logo(f.read())
clip = "/tmp/manual_build/soft.mp4"
if not os.path.isfile(clip):
    subprocess.run([ffmpeg_tools.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "gradients=s=720x1280:c0=#F2B79B:c1=#6E8F78:x0=0:y0=0:x1=720:y1=1280:d=4:r=24",
                    "-pix_fmt", "yuv420p", clip], check=True)
for c in repo.list_campaigns():
    c = repo.get_campaign(c["id"])
    sb = load_storyboard(c)
    if sb is None:
        continue
    sync_assets(sb, c)
    if sb.shorts_scenes:
        vault = storage.save_video("ai_cover.mp4", src_path=clip, source="ai", prompt="창가의 부드러운 아침 빛 (시범용 합성 영상)", model_id="gemini-omni-1.2-flash", cost_usd=0.28)
        asset = next(a for a in repo.search_assets(kind="any", limit=50)[0] if a["rel_path"] == vault)
        ai_video.use_vault_video(sb, asset, 0)
    save_storyboard(c["id"], sb)
    render_storyboard(c["id"], sb)
    if sb.shorts_scenes:                      # 왼쪽 '완성 영상' 상자를 찍기 위한 무음 영상 — 안내 글자만 '목소리 포함'으로 적는다
        out = os.path.join(EXPORTS_DIR, "shorts", c["id"])
        r = ShortsRendererService(export_dir=out)
        r.FPS = 12
        path = asyncio.run(r.render_shorts_video(sb, options=ShortsOptions(voice="silent", video_layout="graphic", photo_motion="dynamic", text_motion="slide")))
        repo.update_campaign(c["id"], shorts_video_path=path)
        shorts_studio._write_info(path, sb, "Gemini TTS", "auto", "graphic")

TITLES = ["직장인 번아웃 신호 알아차리기", "부모와 아이의 대화법 세 가지", "가을 숲 걷기 프로그램 후기", "감정에 이름 붙이는 연습",
          "기관 맞춤 심리교육 안내", "잠들기 전 마음 정리 습관", "청년 마음돌봄 특강 안내"]
n = 0
for status, count, gap in [("awaiting_media", 8, 4), ("queued", 1, 0), ("draft", 11, 3), ("ready_to_publish", 6, 1), ("published", 34, 3), ("failed", 7, 2)]:
    for i in range(count):
        c = repo.insert_campaign(source_type="manual", status=status, title=TITLES[n % len(TITLES)] + (f" ({n // len(TITLES) + 1})" if n >= len(TITLES) else ""),
                                 memo="시범 글")["id"]
        n += 1
        ago = f"-{i * gap + 1} days"
        with get_conn() as conn:
            conn.execute("update campaigns set created_at = datetime('now', ?), updated_at = datetime('now', ?), published_at = case when ? then datetime('now', ?) end, "
                         "published_url = ?, publish_error = ? where id = ?",
                         (ago, ago, status == "published", ago, "https://blog.naver.com/onjaram" if status == "published" else None,
                          "AI 응답이 늦어 멈췄습니다. 다시 시도해 주세요." if status == "failed" else None, c))
print("ok", repo.campaign_status_counts(), repo.stale_campaign_counts())
