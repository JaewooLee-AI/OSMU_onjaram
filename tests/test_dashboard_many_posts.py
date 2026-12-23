"""대시보드 — 글이 많이 쌓여도 한 화면에 들어오고, 나머지는 걸러진 보관함으로 이어지는지."""
import flet as ft
import pytest

from core import repo
from core.brand_seed import seed_if_empty
from core.db import get_conn
from flet_app.state import AppState
from flet_app.views import dashboard_view, library_view


class Page:
    web = True

    def __getattr__(self, name):
        return lambda *a, **k: None


def collect(control, kind, out=None):
    out = [] if out is None else out
    if isinstance(control, kind):
        out.append(control)
    for attr in ("content", "controls", "items", "actions"):
        child = getattr(control, attr, None)
        for c in (child if isinstance(child, list) else [child]):
            if isinstance(c, ft.BaseControl):
                collect(c, kind, out)
    return out


def texts(root):
    return [t.value or "" for t in collect(root, ft.Text)]


def clickable(root, text):
    """그 글자를 담은 가장 안쪽의 누를 수 있는 칸."""
    return [c for c in collect(root, ft.Container) if c.on_click and any(text in t for t in texts(c))][-1]


def add(status, n, days=0):
    ids = [repo.insert_campaign(source_type="manual", status=status, title=f"{status} {i}", memo="m")["id"] for i in range(n)]
    with get_conn() as conn:
        conn.executemany("update campaigns set created_at = datetime('now', ?), updated_at = datetime('now', ?) where id = ?",
                         [(f"-{days} days", f"-{days} days", i) for i in ids])
    return ids


@pytest.fixture
def many(monkeypatch):
    seed_if_empty()
    monkeypatch.setattr(ft.Container, "update", lambda self: None)
    return {"draft": add("draft", 9), "old": add("draft", 3, days=20), "ready": add("ready_to_publish", 7),
            "queued": add("queued", 1), "published": add("published", 8, days=40), "failed": add("failed", 7, days=30)}


def board(state=None):
    state = state or AppState()
    opened = []
    state.navigate_to_library = lambda: opened.append(state.library_filter)
    return dashboard_view.build(Page(), state), state, opened


def test_columns_show_five_and_link_to_the_filtered_library(many):
    root, state, opened = board()
    shown = texts(root)
    assert sum(t.startswith("draft ") for t in shown) == dashboard_view.COLUMN_LIMIT
    assert sum(t.startswith("published ") for t in shown) == dashboard_view.COLUMN_LIMIT
    links = {b.content: b for b in collect(root, ft.TextButton) if str(b.content).startswith("모두 보기")}
    assert set(links) == {"모두 보기 (12건)", "모두 보기 (7건)", "모두 보기 (8건)"}
    links["모두 보기 (12건)"].on_click(None)
    assert opened == [{"status": "draft", "sort": "new"}]

    lib = library_view.build(Page(), state)
    assert any("조건에 맞는 글 12건" in t for t in texts(lib))
    assert state.library_filter is None                                    # 한 번 쓰고 비운다
    assert any("조건에 맞는 글 35건" in t for t in texts(library_view.build(Page(), state)))


def test_every_column_has_a_library_filter_that_counts_the_same(many):
    assert set(dashboard_view.LIBRARY_STATUS) == {k for k, _ in dashboard_view.BOARD_COLUMNS}
    counts = repo.campaign_status_counts()
    for column, key in dashboard_view.LIBRARY_STATUS.items():
        assert key in library_view._STATUS_OPTIONS
        assert repo.search_campaigns(status=key)[1] == sum(counts.get(s, 0) for s in dashboard_view._column_statuses(column))


def test_waiting_card_filters_the_board(many):
    root, _, _ = board()
    clickable(root, "네이버 게시 화면에서 진행").on_click(None)
    shown = texts(root)
    assert "'게시 대기' 글만 보는 중" in shown
    assert sum(t.startswith("ready_to_publish ") for t in shown) == 7       # 한 상태만 볼 때는 더 많이
    assert not any(t.startswith("draft ") for t in shown)


def test_stale_notice_opens_the_oldest_first(many):
    root, state, opened = board()
    clickable(root, "넘게 멈춘 글 3건 (초안 완료 3)").on_click(None)
    assert opened == [{"stale": True, "sort": "touched"}]
    rows, total = repo.search_campaigns(stale=True, sort="touched")
    assert total == 3 and {r["id"] for r in rows} == set(many["old"])       # 게시 완료·실패 글은 세지 않는다
    repo.update_campaign(many["old"][0], memo="다시 손댐")
    repo.set_archived([many["old"][1]], True)
    assert repo.stale_campaign_counts() == {"draft": 1}
    lib = library_view.build(Page(), state)
    assert any("조건에 맞는 글 1건" in t for t in texts(lib)) and any("마지막 작업" in t for t in texts(lib))
    clickable(lib, "실패").on_click(None)                                    # 끝난 글을 고르면 '멈춘 글'은 풀린다
    assert any("조건에 맞는 글 7건" in t for t in texts(lib))


def test_no_stale_notice_when_nothing_is_stuck():
    seed_if_empty()
    add("draft", 2, days=3)
    root, _, _ = board()
    assert not any("넘게 멈춘 글" in t for t in texts(root)) and not any("실패한 작업" in t for t in texts(root))


def test_failed_jobs_are_folded_and_stay_open_after_retry(many):
    root, _, opened = board()

    def failed_box():
        head = clickable(root, "실패한 작업")
        section = next(c for c in collect(root, ft.Container) if isinstance(c.content, ft.Column) and head in c.content.controls)
        return head, section.content.controls[1]

    head, box = failed_box()
    assert not box.visible
    head.on_click(None)
    assert box.visible
    retry = [b for b in collect(box, ft.OutlinedButton) if b.content == "다시 시도"]
    assert len(retry) == dashboard_view.FAILED_LIMIT
    next(b for b in collect(box, ft.TextButton)).on_click(None)
    assert opened == [{"status": "failed"}]
    retry[0].on_click(None)
    head, box = failed_box()
    assert box.visible and any("실패한 작업 6건" in t for t in texts(head))
