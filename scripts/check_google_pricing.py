"""Google 공식 가격표를 실제로 읽어 보고, 저장해 둔 기준(docs/pricing/google_pricing_baseline.json)과 견줍니다.

앱의 설정 → 🤖 AI 연결·모델 '간편 설정'이 쓰는 해석기(core/google_catalog.py)를 그대로 씁니다. 시험(tests/)은 저장해 둔
예시 페이지만 써서 Google이 페이지 모양을 바꿔도 통과하므로, 이 스크립트를 GitHub Actions에서 매주 돌려 고객보다 먼저 알아챕니다
(.github/workflows/pricing-check.yml).

    python scripts/check_google_pricing.py            # 점검: 문제가 있으면 종료 코드 1
    python scripts/check_google_pricing.py --update   # 지금 읽은 값을 새 기준으로 저장(가격이 실제로 바뀌었을 때)

표준 라이브러리만 씁니다(DB·API 키 없음). 공개 가격 정보만 다룹니다.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import google_catalog as g  # noqa: E402

BASELINE = ROOT / "docs" / "pricing" / "google_pricing_baseline.json"


def changes(prev: dict, now: dict) -> list:
    """기준과 다른 단가(문제는 아니어도 알려 둘 것)."""
    out = []
    old_models, new_models = prev.get("models", {}), now.get("models", {})
    for m in sorted(set(old_models) | set(new_models)):
        a, b = old_models.get(m), new_models.get(m)
        if a is None:
            out.append(f"새 모델: {m} {b}")
        elif b is None:
            out.append(f"가격표에서 빠짐: {m}")
        elif a != b:
            out.append(f"단가 바뀜: {m} {a} → {b}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--update", action="store_true", help="지금 읽은 값을 기준으로 저장")
    args = ap.parse_args()

    priced = g.parse_pricing(g.fetch_pricing_text())
    now = g.snapshot(priced)
    prev = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else None
    problems = g.format_problems(priced, previous=prev)
    diff = changes(prev or {}, now)

    lines = [f"# Google 가격표 점검 ({now['date']})", "", f"- 주소: {g.PRICING_URL}",
             f"- 단가를 읽은 모델: {len(now['models'])}개" + (f" (기준 {prev['date']}: {len(prev['models'])}개)" if prev else "")]
    lines += ["", "## 문제", *(f"- ❌ {p}" for p in problems)] if problems else ["", "## 문제 없음 ✅"]
    if diff:
        lines += ["", "## 기준과 다른 점(실제 가격 변경이면 `--update`로 기준을 갱신)", *(f"- {d}" for d in diff)]
    report = "\n".join(lines)
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(report + "\n")

    if args.update:
        if problems and prev:
            print("\n문제가 있어 기준을 바꾸지 않았습니다. 해석기(core/google_catalog.py)를 먼저 고치세요.")
            return 1
        BASELINE.parent.mkdir(parents=True, exist_ok=True)
        BASELINE.write_text(json.dumps(now, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"\n기준을 저장했습니다: {BASELINE.relative_to(ROOT)}")
        return 0
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
