"""Exercise the Streamlit views against an actual SQLite replay history."""

from datetime import datetime, timedelta, timezone

import pytest
from streamlit.testing.v1 import AppTest

from experiments.news_event_streaming.dashboard import csv_bytes
from experiments.news_event_streaming.data import Article
from experiments.news_event_streaming.hotness import coverage
from experiments.news_event_streaming.storage import Writer, iso


@pytest.fixture
def saved_replay(tmp_path):
    path = tmp_path / "replay.sqlite"
    start = datetime(2026, 10, 4, tzinfo=timezone.utc)
    first = Article("first", start, "Bản tin đầu", "Sapo đầu", "báo A", "https://example.com/1")
    waiting = Article("waiting", start, "Tin đang chờ", source="báo B")
    later = Article("later", start + timedelta(hours=2), "Bản tin mới", source="báo B")
    articles = [first, waiting, later]
    with Writer(path) as db:
        for method in ("p1", "p2", "p3", "p4"):
            run_id, cluster_id = f"run-{method}", f"{method}-1"
            db.create_run(run_id, method, "fixture", {"common": {"half_life_hours": 24}}, articles)
            for cycle, members in enumerate(([first], [first, later])):
                now = start + timedelta(hours=2 * cycle + (1 if method == "p2" else 0))
                versions = {
                    cluster_id: (members[-1].title, iso(first.published_at),
                                 iso(members[-1].published_at), None, None),
                }
                scores = {cluster_id: coverage(members, now, 24)}
                mappings = (
                    {first.article_id: (cluster_id, "assigned", iso(now)),
                     waiting.article_id: (None, "pending", iso(now))}
                    if cycle == 0 else {later.article_id: (cluster_id, "assigned", iso(now))}
                )
                summary = {
                    "cycle": cycle, "kind": "REPLAY" if cycle else "INIT", "at": iso(now),
                    "processed": 2 + cycle, "new_articles": 1 if cycle else 2, "active_clusters": 1,
                    "new_clusters": int(cycle == 0), "closed_clusters": 0, "pending": 1, "noise": 0,
                    "expired": 0, "merges": 0, "splits": 0, "singletons": int(cycle == 0),
                    "mean_cluster_size": float(len(members)), "max_cluster_size": len(members),
                    "elapsed_seconds": 0.1, "diagnostics_json": "{}",
                }
                lineage = [("create", cluster_id, cluster_id)] if cycle == 0 else []
                db.save_cycle(run_id, summary, versions, scores, mappings, lineage)
    return path


def app_test(path):
    return AppTest.from_string(f"""
from experiments.news_event_streaming.dashboard import main
main(["--db", {str(path)!r}])
""", default_timeout=30)   # 3 s mặc định hết giờ khi chạy chung cả bộ test (máy bận)


def test_browse_members_at_selected_cycle_and_csv(saved_replay):
    app = app_test(saved_replay).run()
    assert not app.exception
    assert list(app.dataframe[1].value["Article ID"]) == ["later", "first"]

    app.selectbox(key="cycle-run-p1").select(0).run()
    assert not app.exception
    assert "INIT · 2026-10-04 07:00:00+07:00" in app.caption[0].value
    assert list(app.dataframe[1].value["Article ID"]) == ["first"]
    assert len(app.get("download_button")) == 1
    exported = csv_bytes(saved_replay, "run-p1", 0).decode("utf-8-sig")
    assert "first" in exported and "waiting" in exported and "later" not in exported


def test_unassigned_is_shown_separately(saved_replay):
    app = app_test(saved_replay)
    app.session_state["snapshot-tab"] = "Chưa gán"
    app.run()
    assert not app.exception
    assert list(app.dataframe[0].value["Article ID"]) == ["waiting"]
    assert list(app.dataframe[0].value["Trạng thái"]) == ["Pending"]


def test_compare_uses_only_snapshots_up_to_vietnam_cutoff(saved_replay):
    app = app_test(saved_replay)
    app.session_state["snapshot-tab"] = "Compare"
    app.run()
    app.text_input(key="compare-time").set_value("2026-10-04 07:30:00").run()
    assert not app.exception
    compared = app.dataframe[0].value.set_index("Chỉ số")
    assert compared.loc["Snapshot dùng", "P1"] == "2026-10-04 07:00:00+07:00"
    assert compared.loc["Snapshot dùng", "P2"] == "—"
    assert compared.loc["Kích thước cụm trung bình", "P3"] == "1.00"
    assert compared.loc["Kích thước cụm trung bình", "P4"] == "1.00"
