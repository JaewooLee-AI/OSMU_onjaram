"""Windows 앱 안의 flet과 빌드 도구의 flet이 같은 버전으로 고정되어 있는지 확인합니다."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_app_and_build_tool_use_the_same_flet():
    app = re.findall(r'"flet==([\d.]+)"', (ROOT / "flet_app/pyproject.toml").read_text(encoding="utf-8"))
    tool = re.findall(r"pip install flet==([\d.]+)",
                      (ROOT / ".github/workflows/flet-windows-build.yml").read_text(encoding="utf-8"))
    assert len(app) == 1 and app == tool
