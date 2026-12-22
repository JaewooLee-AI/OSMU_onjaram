"""Google 가격표 읽기·추천·적용 (네트워크 없이, 공식 페이지 형식을 줄인 예시로)."""
import datetime as dt

from core import google_catalog as g
from core import repo

SAMPLE = """
# Gemini Developer API pricing

## Gemini 9.1 Flash  {% id="gemini-9.1-flash" %}

{% two-column-layout %}
  {% left-column class="center-vertically" %}
  *[`gemini-9.1-flash`](/docs/models/gemini-9.1-flash)*
  {% /left-column %}
{% /two-column-layout %}

{% hr /%}

{% tabs %}
  {% tab title="Standard" %}
  {% table %}
  * Feature
  * Free Tier
  * Paid Tier, per 1M tokens in USD

  ---

  * Input price
  * Free of charge
  * $0.75 through December 31, 2026.
  $1.50 starting January 1, 2027.

  ---

  * Output price (including thinking tokens)
  * Free of charge
  * $3.75 through December 31, 2026.
  $7.50 starting January 1, 2027.

  ---

  * Context caching price
  * Free of charge
  * $0.075 through December 31, 2026.
  $0.15 starting January 1, 2027.
  $0.50 / 1,000,000 tokens per hour (storage price) through December 31, 2026.
  {% /table %}
  {% /tab %}

  {% tab title="Batch" %}
  {% table %}
  * Feature
  * Free Tier
  * Paid Tier, per 1M tokens in USD

  ---

  * Input price
  * Not available
  * $0.375
  {% /table %}
  {% /tab %}
{% /tabs %}

## Gemini 8.0 Flash Preview  {% id="gemini-8.0-flash-preview" %}

  *[`gemini-8.0-flash-preview`](/docs/models/gemini-8.0-flash-preview)*

{% hr /%}

{% table %}
  * Feature
  * Free Tier
  * Paid Tier, per 1M tokens in USD

  ---

  * Input price
  * Free of charge
  * $1.25, prompts <= 200k tokens
  $2.50, prompts > 200k tokens

  ---

  * Output price (including thinking tokens)
  * Free of charge
  * $10.00, prompts <= 200k tokens
  $15.00, prompts > 200k
{% /table %}

## Gemini 9.1 Flash Image (Nano)  {% id="gemini-9.1-flash-image" %}

  *[`gemini-9.1-flash-image`](/docs/models/gemini-9.1-flash-image)*

{% hr /%}

{% tabs %}
  {% tab title="Standard" %}
  {% table %}
  * Feature
  * Free Tier
  * Paid Tier, per 1M tokens in USD

  ---

  * Input price
  * Not available
  * $0.50 (text/image)

  ---

  * Output price
  * Not available
  * $3 (text and thinking)
  $60.00 (images)
  Equivalent to $0.045 per 0.5K image{% sup /%}
  $0.067 per 1K image{% sup /%},
  $0.101 per 2K image{% sup /%}
  {% /table %}
  {% /tab %}
{% /tabs %}

## Gemini 7 Flash Image  {% id="gemini-7-flash-image" %}

  *[`gemini-7-flash-image`](/docs/models/gemini-7-flash-image)*

{% hr /%}

{% callout type="warning" %}
   **Warning:** Gemini 7 Flash Image
  (`gemini-7-flash-image`) is [deprecated](/docs/deprecations) and will be shut
  down on March 15, 2027.
{% /callout %}

{% table %}
  * Feature
  * Free Tier
  * Paid Tier, per 1M tokens in USD

  ---

  * Input price
  * Not available
  * $0.30 (text / image)

  ---

  * Output price
  * Not available
  * $0.039 per image
{% /table %}

## Gemini 9.1 Flash TTS  {% id="gemini-9.1-flash-tts" %}

  *[`gemini-9.1-flash-tts`](/docs/models/gemini-9.1-flash-tts)*

{% hr /%}

{% table %}
  * Feature
  * Free Tier
  * Paid Tier, per 1M tokens in USD

  ---

  * Input price
  * Free of charge
  * $0.50 (text)

  ---

  * Output price
  * Free of charge
  * $9.00 (audio)
  Equivalent to $0.00225 per 10s audio
{% /table %}
"""

TODAY = dt.date(2026, 11, 9)


def test_parse_current_and_scheduled_prices():
    p = g.parse_pricing(SAMPLE, TODAY)
    f = p["gemini-9.1-flash"]
    assert (f["input"], f["output"], f["cache"]) == (0.75, 3.75, 0.075)
    assert f["schedule"] == [{"from": "2027-01-01", "input": 1.5, "output": 7.5, "cache": 0.15}]
    # 2027년이 되면 새 단가가 현재 단가
    assert g.parse_pricing(SAMPLE, dt.date(2027, 2, 1))["gemini-9.1-flash"]["input"] == 1.5


def test_parse_tiers_image_and_tts():
    p = g.parse_pricing(SAMPLE, TODAY)
    assert (p["gemini-8.0-flash-preview"]["input"], p["gemini-8.0-flash-preview"]["output"]) == (1.25, 10.0)
    img = p["gemini-9.1-flash-image"]
    assert (img["input"], img["output"], img["per_image"]) == (0.5, 3.0, 0.067)
    assert p["gemini-7-flash-image"]["per_image"] == 0.039
    assert p["gemini-7-flash-image"]["shutdown"] == "2027-03-15"
    assert (p["gemini-9.1-flash-tts"]["input"], p["gemini-9.1-flash-tts"]["output"]) == (0.5, 9.0)


def test_recommend_prefers_stable_and_skips_shutdown():
    p = g.parse_pricing(SAMPLE, TODAY)
    rec = g.recommend(p, None)
    assert rec == {"text": "gemini-9.1-flash", "text_premium": None, "image": "gemini-9.1-flash-image", "tts": "gemini-9.1-flash-tts", "video": None}
    assert "gemini-7-flash-image" not in g.candidates("image", p, None)
    # 키로 쓸 수 없는 모델은 고르지 않는다
    assert g.recommend(p, ["gemini-8.0-flash-preview"])["text"] == "gemini-8.0-flash-preview"


def test_apply_saves_models_prices_slots_and_due_change():
    p = g.parse_pricing(SAMPLE, TODAY)
    g.apply(g.recommend(p, None), p, TODAY)
    text = repo.resolve_slot_model("text")
    assert text["model_id"] == "gemini-9.1-flash"
    assert repo.get_model_price("google", "gemini-9.1-flash")["input_per_mtok"] == 0.75
    img = repo.resolve_slot_model("image")
    assert img["per_image"] == 0.067
    assert repo.resolve_slot_model("tts")["model_id"] == "gemini-9.1-flash-tts"
    assert g.apply_due_prices(TODAY) == []
    assert g.apply_due_prices(dt.date(2027, 1, 1)) == ["Gemini 9.1 Flash"]
    price = repo.get_model_price("google", "gemini-9.1-flash")
    assert (price["input_per_mtok"], price["output_per_mtok"], price["cached_input_per_mtok"]) == (1.5, 7.5, 0.15)
    assert repo.find_model("google", "gemini-9.1-flash")["options"]["price_schedule"] == []


def test_unreadable_page_gives_nothing():
    assert g.parse_pricing("<html>바뀐 형식</html>", TODAY) == {}
    assert "단가 미등록" in g.price_line(None)


def test_format_problems_detects_broken_prices():
    p = g.parse_pricing(SAMPLE, TODAY)
    assert g.format_problems(p) == []
    assert g.format_problems({}) != []
    broken = {k: dict(v, input=None, output=None, per_image=None) for k, v in p.items()}
    assert len(g.format_problems(broken)) == 3
    assert "관리자" in g.FORMAT_MESSAGE


def test_tts_still_recommended_when_key_list_omits_tts_models():
    p = g.parse_pricing(SAMPLE, TODAY)
    # 키의 모델 목록에 글쓰기·이미지 모델만 있고 TTS 모델이 빠진 계정
    rec = g.recommend(p, ["gemini-9.1-flash", "gemini-9.1-flash-image"])
    assert rec["tts"] == "gemini-9.1-flash-tts"
    assert rec["text"] == "gemini-9.1-flash"


def test_latest_preview_pro_and_unpriced_image_models():
    p = g.parse_pricing(SAMPLE, TODAY)
    avail = ["gemini-9.1-flash", "gemini-9.1-flash-image", "gemini-10.0-flash-image-preview", "gemini-9.0-pro-image"]
    # 기본(안정 우선)은 가격표의 정식 Flash가 우선
    assert g.recommend(p, avail)["image"] == "gemini-9.1-flash-image"
    # include_unpriced + prefer_latest_preview면 API 키의 신규 프리뷰(10.0-flash-image-preview)가 1순위
    rec_new = g.recommend(p, avail, include_unpriced=True, prefer_latest_preview=True)
    assert rec_new["image"] == "gemini-10.0-flash-image-preview"
    # prefer_pro면 priced에 있는 pro-image 추가 시 pro가 우선
    p_with_pro = dict(p)
    p_with_pro["gemini-9.0-pro-image"] = {"name": "Gemini 9 Pro Image", "input": 1.0, "output": 5.0, "per_image": 0.134, "schedule": []}
    rec_pro = g.recommend(p_with_pro, avail, include_unpriced=True, prefer_latest_preview=True, prefer_pro=True)
    assert rec_pro["image"] == "gemini-9.0-pro-image"
    assert "고화질 Pro" in g.image_model_badge("gemini-9.0-pro-image", p_with_pro)
    assert "프리뷰" in g.image_model_badge("gemini-10.0-flash-image-preview", p)
    assert "단가 미등록" in g.image_model_badge("gemini-10.0-flash-image-preview", p)
    # 가격표에 없는 신규 모델도 apply()로 등록·슬롯 저장 가능
    done = g.apply({"text": "gemini-9.1-flash", "image": "gemini-10.0-flash-image-preview"}, p, TODAY)
    assert any("gemini-10.0-flash-image-preview" in d for d in done)
    saved = repo.resolve_slot_model("image")
    assert saved and saved["model_id"] == "gemini-10.0-flash-image-preview" and saved["per_image"] is None


HTML_SAMPLE = """
# Gemini Developer API pricing

## Gemini 3.8 Flash {#gemini-3.8-flash}

*[`gemini-3.8-flash`](/docs/models/gemini-3.8-flash)*

Standard

<table>
<thead><tr><th>Feature</th><th>Free Tier</th><th>Paid Tier, per 1M tokens in USD</th></tr></thead>
<tbody>
<tr><th>Input price</th><th>Free of charge</th><th>$0.75 through December 31, 2026.\n$1.50 starting January 1, 2027.</th></tr>
<tr><td>Output price (including thinking tokens)</td><td>Free of charge</td><td>$3.75 through December 31, 2026.\n$7.50 starting January 1, 2027.</td></tr>
<tr><td>Context caching price</td><td>Free of charge</td><td>$0.075 through December 31, 2026.\n$0.15 starting January 1, 2027.</td></tr>
</tbody>
</table>

## Gemini Nano Banana 3 🍌 {#gemini-nano-banana-3}

*[`gemini-nano-banana-3`](/docs/models/gemini-nano-banana-3)*

Standard

<table>
<thead><tr><th>Feature</th><th>Free Tier</th><th>Paid Tier</th></tr></thead>
<tbody>
<tr><th>Input price</th><th>Not available</th><th>$1.50 (text/image/video)</th></tr>
<tr><td>Output price</td><td>Not available</td><td>$7.50 (text and thinking)\n$30.00 (images)\nEquivalent to $0.0336 per 1K image,\n$0.0504 per 2K image</td></tr>
</tbody>
</table>

Batch

<table>
<tbody>
<tr><th>Input price</th><th>Not available</th><th>$0.75 (text/image/video)</th></tr>
<tr><td>Output price</td><td>Not available</td><td>$3.75 (text and thinking)\n$15.00 (images)\nEquivalent to $0.0168 per 1K image</td></tr>
</tbody>
</table>

## Gemini 3.8 Flash TTS {#gemini-3.8-flash-tts}

*[`gemini-3.8-flash-tts`](/docs/models/gemini-3.8-flash-tts)*

Standard

<table>
<tbody>
<tr><th>Input price</th><th>Free of charge</th><th>$0.50 (text)</th></tr>
<tr><td>Output price</td><td>Free of charge</td><td>$9.00 (audio)</td></tr>
</tbody>
</table>

## Gemini 2.5 Flash Image (Nano Banana) 🍌 {#gemini-2.5-flash-image}

*[`gemini-2.5-flash-image`](/docs/models/gemini-2.5-flash-image)*

> **Warning:** Gemini 2.5 Flash Image
> (`gemini-2.5-flash-image`) is [deprecated](/docs/deprecations) and will be shut
> down on March 15, 2027; migrate to [Gemini 3.1 Flash Lite Image](/docs/models/gemini-3.1-flash-lite-image).

Standard

<table>
<tbody>
<tr><th>Input price</th><th>Not available</th><th>$0.30 (text / image)</th></tr>
<tr><td>Output price</td><td>Not available</td><td>$0.039 per image*</td></tr>
</tbody>
</table>
"""


def test_parse_new_html_table_pricing_and_nano_banana_3():
    p = g.parse_pricing(HTML_SAMPLE, TODAY)
    assert g.format_problems(p) == []
    assert (p["gemini-3.8-flash"]["input"], p["gemini-3.8-flash"]["output"], p["gemini-3.8-flash"]["cache"]) == (0.75, 3.75, 0.075)
    assert p["gemini-3.8-flash"]["schedule"] == [{"from": "2027-01-01", "input": 1.5, "output": 7.5, "cache": 0.15}]
    nb3 = p["gemini-nano-banana-3"]
    assert (nb3["input"], nb3["output"], nb3["per_image"]) == (1.5, 7.5, 0.0336)
    assert nb3["per_image_2k"] == 0.0504                       # 설정에서 2K를 고르면 쓰는 단가(Batch 칸 값이 아님)
    assert p["gemini-2.5-flash-image"]["per_image_2k"] is None   # 2K 단가가 없는 모델은 지어내지 않음
    assert p["gemini-2.5-flash-image"]["shutdown"] == "2027-03-15"
    rec = g.recommend(p, None)
    assert rec == {"text": "gemini-3.8-flash", "text_premium": None, "image": "gemini-nano-banana-3", "tts": "gemini-3.8-flash-tts", "video": None}
    assert "gemini-2.5-flash-image" not in g.candidates("image", p, None)
    assert "나노바나나" in g.image_model_badge("gemini-nano-banana-3", p)


# --- 가격표 페이지가 바뀌었을 때 버티기 --------------------------------------------------------

def test_good_read_is_remembered_and_suspicious_values_are_not_applied():
    """정상으로 읽으면 기준으로 남기고, 다음에 단가가 급변하거나 2K 단가가 사라지면 그 모델의 단가는 덮어쓰지 않는다."""
    p = g.parse_pricing(SAMPLE, TODAY)
    g.apply(g.recommend(p, None), p, TODAY)
    snap = g.last_snapshot()
    assert snap["date"] == TODAY.isoformat() and snap["models"]["gemini-9.1-flash"]["input"] == 0.75

    broken = {m: dict(v) for m, v in p.items()}
    broken["gemini-9.1-flash"]["input"] = 75.0                     # 표가 밀려 엉뚱한 칸을 읽은 경우
    problems = g.format_problems(broken)
    assert any("gemini-9.1-flash" in x and "크게 바뀌었습니다" in x for x in problems)
    assert g.refresh_registered(broken, TODAY) >= 0
    assert repo.get_model_price("google", "gemini-9.1-flash")["input_per_mtok"] == 0.75   # 예전 값 유지
    done = g.apply({"text": "gemini-9.1-flash"}, broken, TODAY)
    assert "예전 값 유지" in done[0]
    assert repo.get_model_price("google", "gemini-9.1-flash")["input_per_mtok"] == 0.75
    assert g.last_snapshot()["models"]["gemini-9.1-flash"]["input"] == 0.75                # 이상한 값은 기준으로 안 남김
    msg = g.failure_message(problems)
    assert TODAY.isoformat() in msg and "그대로 씁니다" in msg


def test_drift_catches_missing_2k_price_and_model_count_drop():
    prev = {"date": "2026-12-01", "models": {
        "img": {"input": 0.5, "per_image": 0.067, "per_image_2k": 0.101},
        **{f"m{i}": {"input": 1.0, "output": 3.0} for i in range(9)}}}
    now = {"img": {"input": 0.5, "per_image": 0.067, "per_image_2k": None}, "m0": {"input": 1.0, "output": 3.0}}
    msgs = [m for _, m in g.drift_problems(now, prev)]
    assert any("이미지(2K)" in m for m in msgs)
    assert any("크게 줄었습니다" in m for m in msgs)
    ok = {**{k: dict(v) for k, v in prev["models"].items()}}
    ok["m1"]["input"] = 1.25                                        # 보통의 가격 변경은 문제 아님
    assert g.drift_problems(ok, prev) == []
    assert g.drift_problems(now, None) == []                       # 기준이 없으면(처음) 견주지 않음


def test_fetch_falls_back_to_legacy_address(monkeypatch):
    tried = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"PAGE"

    def fake_open(req, timeout=0):
        tried.append(req.full_url)
        if req.full_url == g.PRICING_URL:
            raise OSError("down")
        return Resp()

    monkeypatch.setattr(g.urllib.request, "urlopen", fake_open)
    assert g.fetch_pricing_text() == "PAGE"
    assert tried == [g.PRICING_URL, g.LEGACY_PRICING_URLS[0]]
    assert g.PRICING_URL == "https://aistudio.google.com/docs/pricing"


def test_weekly_check_script_reports_changes():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent / "scripts" / "check_google_pricing.py"
    spec = importlib.util.spec_from_file_location("check_google_pricing", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = mod.changes({"models": {"a": {"input": 1}, "b": {"input": 2}}}, {"models": {"a": {"input": 1.5}, "c": {"input": 3}}})
    assert out == ["단가 바뀜: a {'input': 1} → {'input': 1.5}", "가격표에서 빠짐: b", "새 모델: c {'input': 3}"]
    import json
    base = json.loads(mod.BASELINE.read_text(encoding="utf-8"))
    assert base["models"] and all(isinstance(v, dict) for v in base["models"].values())
