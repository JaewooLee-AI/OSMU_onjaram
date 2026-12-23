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
