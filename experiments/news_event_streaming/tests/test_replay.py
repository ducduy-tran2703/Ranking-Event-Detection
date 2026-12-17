from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from experiments.news_event_streaming.data import Article
from experiments.news_event_streaming.hotness import coverage
from experiments.news_event_streaming.methods.cambi import Cambi
from experiments.news_event_streaming.replay import corpus_digest, run_replay, schedule
from experiments.news_event_streaming.storage import Reader, Writer

BASE = datetime(2026, 8, 1, 17, tzinfo=timezone(timedelta(hours=7)))
CONFIG = {
    "common": {"init_size": 2, "checkpoint_interval": 24, "half_life_hours": 24},
    "params": {"cycle_hours": 1, "assignment_threshold": 0.72},
}


def stream():
    return [Article(str(i), BASE + timedelta(hours=hours), f"Tiêu đề {i}", source="bao")
            for i, hours in enumerate((0, 0, 0, 2, 180))]


def method(articles):
    return Cambi({a.article_id: a for a in articles},
                 {a.article_id: np.array([1, 0], dtype=np.float32) for a in articles},
                 CONFIG["params"])


def start(writer, run_id, articles):
    writer.create_run(run_id, "p4", corpus_digest(articles), CONFIG, articles)


def test_init_and_causal_schedule():
    articles = stream()
    ticks = list(schedule(articles, 2, timedelta(hours=1)))
    assert (ticks[0].at, ticks[0].start, ticks[0].stop, ticks[0].cycle) == (BASE, 0, 2, 0)
    assert (ticks[1].at, ticks[1].start, ticks[1].stop) == (BASE + timedelta(hours=1), 2, 3)
    assert all(a.published_at <= t.at for t in ticks for a in articles[t.start:t.stop])
    assert any(t.start == t.stop for t in ticks)
    lens_ticks = list(schedule(articles, 2, timedelta(hours=60)))
    assert lens_ticks[1].at - lens_ticks[0].at == timedelta(days=2, hours=12)


def test_hotness_dedup_and_half_life():
    a = Article("a", BASE, "A", source="one", dup_group_id="same")
    b = Article("b", BASE + timedelta(hours=2), "B", source="two", dup_group_id="same")
    future = Article("c", BASE + timedelta(days=2), "C", source="three")
    early = coverage([a, b, future], BASE + timedelta(hours=2), 24)
    later = coverage([a, b, future], BASE + timedelta(hours=26), 24)
    assert early["article_count_total"] == 1
    assert early["unique_sources_24h"] == 2
    assert early["volume_1h"] == 0
    assert later["hotness_score"] == pytest.approx(early["hotness_score"] / 2)


def test_resume_replays_committed_cycles_without_changing_history(tmp_path, monkeypatch):
    articles = stream()
    db = tmp_path / "test.sqlite"
    with Writer(db) as writer:
        start(writer, "resumed", articles)
        original_save = writer.save_cycle

        def interrupted(run_id, summary, *args, **kwargs):
            if summary["cycle"] == 3:
                raise KeyboardInterrupt
            return original_save(run_id, summary, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(writer, "save_cycle", interrupted)
            with pytest.raises(KeyboardInterrupt):
                run_replay(writer, "resumed", method(articles), articles, CONFIG)

        init_csv = writer.export_csv("resumed", 0)
        prior = writer.cycle_info("resumed", 2)
        assert writer.last_cycle("resumed") == 2
        assert writer.cycle_at("resumed", BASE - timedelta(seconds=1)) is None
        assert writer.assignment("resumed", 0, "2") is None
        run_replay(writer, "resumed", method(articles), articles, CONFIG)
        assert writer.cycle_info("resumed", 2) == prior

        start(writer, "straight", articles)
        run_replay(writer, "straight", method(articles), articles, CONFIG)
        last = writer.last_cycle("resumed")
        assert writer.export_csv("resumed", last) == writer.export_csv("straight", last)

    with Reader(db) as reader:
        first = reader.assignment("resumed", 0, "0")["cluster_id"]
        assert reader.assignment("resumed", last, "4")["cluster_id"] != first
        assert [a["article_id"] for a in reader.members("resumed", 0, first)] == ["0", "1"]
        assert {a["article_id"] for a in reader.members("resumed", last, first)} == {"0", "1", "2", "3"}
        assert reader.clusters("resumed", 170, status="active")[0]["cluster_id"] == first
        assert reader.clusters("resumed", 171, status="closed")[0]["cluster_id"] == first
        assert reader.clusters("resumed", last, status="all", search="TIÊU ĐỀ 3")[0]["cluster_id"] == first
        assert reader.export_csv("resumed", 0) == init_csv
        assert reader.cycle_at("resumed", BASE + timedelta(minutes=30))["cycle"] == 0
