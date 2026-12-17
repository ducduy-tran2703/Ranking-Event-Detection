from __future__ import annotations

import math
import pickle
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest
import yaml

from experiments.news_event_streaming.data import Article
from experiments.news_event_streaming.methods.agglo_window import AggloWindow
from experiments.news_event_streaming.methods.cambi import Cambi
from experiments.news_event_streaming.methods.dbstream import DBStream
from experiments.news_event_streaming.methods.newslens import NewsLens
from experiments.news_event_streaming.methods.ustory import UStory

START = datetime(2026, 1, 1, tzinfo=timezone.utc)
CONFIGS = Path(__file__).resolve().parents[1] / "configs"


def at(hours):
    return START + timedelta(hours=hours)


def make(method, data, **options):
    articles = {aid: Article(aid, at(hour), aid) for aid, hour, _ in data}
    vectors = {}
    for aid, _, degrees in data:
        radians = math.radians(degrees)
        vectors[aid] = np.zeros(768, dtype=np.float32)
        vectors[aid][:2] = math.cos(radians), math.sin(radians)
    config_path, = CONFIGS.glob(f"{method.key}_*.yaml")
    defaults = yaml.safe_load(config_path.read_text(encoding="utf-8"))["adapted_default"]
    return method(articles, vectors, defaults | options)


def cycle(method, hours, *ids):
    method.begin_cycle()
    method.process_cycle([method.articles[a] for a in ids], at(hours))
    method.expire(at(hours))


def test_cambi_uses_average_cosine_and_never_reopens_closed_id():
    model = make(Cambi, [("a", 0, 0), ("b", 1, 40), ("c", 2, -23), ("d", 170, 0)])
    cycle(model, 1, "a", "b")
    event = model.assignments["a"]
    assert model.assignments["b"] == event
    member_vectors = [model.vectors[k] for k in ("a", "b")]
    average = np.mean([model.vectors["c"] @ v for v in member_vectors])
    mean = model.active[event].vector_sum / 2
    assert model.vectors["c"] @ mean == pytest.approx(average)
    assert average < 0.72 < model.vectors["c"] @ (mean / np.linalg.norm(mean))
    cycle(model, 2, "c")
    assert model.assignments["c"] != event
    cycle(model, 169)
    assert event in model.active
    cycle(model, 170, "d")
    assert model.assignments["d"] != event
    assert model.clusters[event].close_reason == "inactive"
    assert model.clusters[event].members == {"a", "b"}


def test_ustory_holds_and_reconsiders_pending_with_one_or_no_story():
    model = make(UStory, [
        ("a", 0, 0), ("b", 1, 1), ("c", 26, 2), ("d", 49, 2), ("x", 50, -90),
    ])
    cycle(model, 24, "a", "b")
    assert set(model.get_pending_articles()) == {"a", "b"}
    cycle(model, 48, "c")
    assert len(set(model.assignments.values())) == 1
    event = model.assignments["a"]
    cycle(model, 72, "d", "x")
    assert model.assignments["d"] == event
    assert set(model.get_pending_articles()) == {"x"}
    cycle(model, 218)
    assert model.unassigned["x"].status == "pending"
    cycle(model, 219)
    assert model.unassigned["x"].status == "expired"
    assert "x" not in model.get_pending_articles()


def test_ustory_does_not_assign_equally_close_stories():
    model = make(UStory, [
        ("a", 0, 0), ("b", 1, 0), ("c", 2, 0),
        ("x", 3, 60), ("y", 4, 60), ("z", 5, 60), ("ambiguous", 25, 30),
    ])
    cycle(model, 24, "a", "b", "c", "x", "y", "z")
    assert len(model.active) == 2
    cycle(model, 48, "ambiguous")
    assert model.unassigned["ambiguous"].status == "pending"


def test_newslens_louvain_overlap_links_without_counting_existing_articles_again():
    model = make(NewsLens, [
        ("a", 30, 0), ("b", 40, 0), ("x", 50, 90), ("y", 60, 90), ("c", 100, 0),
    ])
    cycle(model, 80, "a", "b", "x", "y")
    event = model.assignments["a"]
    assert model.active[event].members == {"a", "b"}
    cycle(model, 140, "c")
    assert model.diagnostics()["overlap_articles"] == 4
    assert model.assignments["c"] == event
    assert model.active[event].members == {"a", "b", "c"}


def test_newslens_supported_merge_records_lineage(monkeypatch):
    model = make(NewsLens, [("a", 1, 0), ("b", 2, 0), ("c", 3, 5), ("d", 4, 5), ("e", 61, 4)])
    monkeypatch.setattr(model, "_communities", lambda _: [["a", "b"], ["c", "d"]])
    cycle(model, 60, "a", "b", "c", "d")
    retained, merged = model.assignments["a"], model.assignments["c"]
    monkeypatch.setattr(model, "_communities", lambda _: [["a", "b", "c", "d", "e"]])
    cycle(model, 120, "e")
    assert model.lineage == [("merge", merged, retained)]
    assert model.clusters[merged].close_reason == "merged"
    assert model.active[retained].members == {"a", "b", "c", "d", "e"}


def test_newslens_small_overlap_does_not_merge(monkeypatch):
    model = make(NewsLens, [
        ("a", 30, 0), ("b", 35, 0), ("c", 40, 5), ("d", 45, 5), ("e", 61, 4),
    ])
    monkeypatch.setattr(model, "_communities", lambda _: [["a", "b"], ["c", "d"]])
    cycle(model, 60, "a", "b", "c", "d")
    first, second = model.assignments["a"], model.assignments["c"]
    monkeypatch.setattr(model, "_communities", lambda _: [["a", "b", "c", "e"], ["d"]])
    cycle(model, 120, "e")
    assert model.lineage == []
    assert model.active[first].members == {"a", "b", "e"}
    assert model.active[second].members == {"c", "d"}


def test_newslens_split_keeps_parent_id_on_larger_child(monkeypatch):
    model = make(NewsLens, [
        ("a", 1, 0), ("b", 2, 0), ("c", 3, 0),
        ("d", 4, 9), ("e", 5, 9), ("f", 61, 0),
    ])
    monkeypatch.setattr(model, "_communities", lambda _: [["a", "b", "c", "d", "e"]])
    cycle(model, 60, "a", "b", "c", "d", "e")
    parent = model.assignments["a"]
    monkeypatch.setattr(model, "_communities", lambda _: [["a", "b", "c", "f"], ["d", "e"]])
    cycle(model, 120, "f")
    child = model.assignments["d"]
    assert model.lineage == [("split", parent, child)]
    assert model.active[parent].members == {"a", "b", "c", "f"}
    assert model.active[child].members == {"d", "e"}


def test_dbstream_learns_shared_density_and_separates_micro_macro_and_event_ids():
    model = make(DBStream, [
        ("a", 0, 0), ("b", 0, 0), ("c", 0, 60), ("d", 0, 60), ("x", 2, 30),
    ])
    cycle(model, 1, "a", "b", "c", "d")
    assert model.diagnostics()["micro_clusters"] == 2
    assert model.diagnostics()["macro_clusters"] == 2
    assert len(model.active) == 2
    cycle(model, 2, "x")
    assert model.micro.shared[0, 1] == (1, 4)
    assert model.micro_to_macro == {0: 0, 1: 0}
    assert len(set(model.micro_to_event.values())) == len(model.active) == 2
    assert all(isinstance(k, int) and v.startswith("p3-") for k, v in model.micro_to_event.items())
    assert model.lineage == []
    cycle(model, 3)
    assert model.micro.step == 5


def test_dbstream_merges_episodes_when_a_shared_density_bridge_is_corroborated():
    model = make(
        DBStream, [("a", 0, 0), ("b", 0, 0), ("c", 0, 29), ("d", 0, 29), ("x", 2, 15)],
        clustering_threshold=0.35,
    )
    cycle(model, 1, "a", "b", "c", "d")
    first, second = model.assignments["a"], model.assignments["c"]
    cycle(model, 2, "x")
    assert model.micro_to_macro == {0: 0, 1: 0}
    assert model.micro_to_event == {0: second, 1: second}
    assert model.lineage == [("merge", first, second)]


def test_dbstream_daily_merge_is_separate_from_the_density_graph():
    model = make(
        DBStream, [("a", 0, 0), ("b", 0, 0), ("c", 0, 29), ("d", 0, 29)],
        clustering_threshold=0.35,
    )
    cycle(model, 1, "a", "b", "c", "d")
    first, second = model.assignments["a"], model.assignments["c"]
    assert first != second
    cycle(model, 25)
    assert model.micro.shared == {}
    assert model.diagnostics()["macro_clusters"] == 2
    assert model.micro_to_event == {0: first, 1: first}
    assert model.lineage == [("merge", second, first)]


def test_dbstream_does_not_route_or_merge_diffuse_episodes_by_normalized_mean_alone():
    model = make(DBStream, [
        ("a", 0, -60), ("b", 0, 60), ("c", 0, 0), ("d", 0, 0), ("x", 1, 0),
    ])
    diffuse = model.create(["a", "b"], at(0))
    coherent = model.create(["c", "d"], at(0))
    assert model.vectors["x"] @ model.active[diffuse].vector_sum == pytest.approx(1)
    assert not model._fits_episode("x", diffuse)
    assert model._fits_episode("x", coherent)
    model._daily_merge(at(1))
    assert set(model.active) == {diffuse, coherent}
    assert model.lineage == []


@pytest.mark.parametrize("cls", [UStory, NewsLens, DBStream, Cambi, AggloWindow])
def test_method_checkpoint_restarts_deterministically_and_rejects_future_data(cls):
    data = [("a", 0, 0), ("b", 1, 0), ("c", 2, 0), ("d", 61, 1)]
    original = make(cls, data)
    restarted = make(cls, data)
    cycle(original, 60, "a", "b", "c")
    restarted.restore_state(pickle.loads(pickle.dumps(original.export_state())))
    with pytest.raises(ValueError, match="future"):
        cycle(restarted, 60, "d")
    for model in (original, restarted):
        cycle(model, 120, "d")
    assert original.assignments == restarted.assignments
    assert original.unassigned == restarted.unassigned
    assert original.lineage == restarted.lineage
    assert original.diagnostics() == restarted.diagnostics()
