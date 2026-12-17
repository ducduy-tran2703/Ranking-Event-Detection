import hashlib
import json
import unicodedata
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from experiments.news_event_streaming import data


ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "tests/fixtures/silver/baochinhphu/silver_baochinhphu.jsonl"


@pytest.fixture
def silver_rows():
    rows = [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines()]
    for row in rows:
        row["article_id"] = hashlib.sha256(row["url"].encode()).hexdigest()
    return rows


def write_dataset(tmp_path, silver_rows, extra=()):
    path = tmp_path / "silver.jsonl"
    lines = [json.dumps(row) for row in silver_rows]
    path.write_text("\n".join([*lines, *extra]), encoding="utf-8")
    return path


def test_load_reports_invalid_rows_duplicates_and_timezones(tmp_path, silver_rows, caplog):
    first, second = silver_rows
    # Equal UTC instants with different source offsets must use the article ID tiebreaker.
    first["published_at"] = "2026-09-15T20:00:00Z"
    second["published_at"] = "2026-09-16T03:00:00+07:00"
    rows = [first, second, first, {**second, "published_at": "2026-09-16T03:00:00"}]
    path = write_dataset(tmp_path, rows, extra=("{broken",))
    articles, report = data.load_articles([path])
    assert [a.article_id for a in articles] == sorted([first["article_id"], second["article_id"]])
    assert articles[0].published_at == articles[1].published_at
    assert articles[0].published_at.isoformat() == "2026-09-15T20:00:00+00:00"
    assert report["published_min_vn"] == "2026-09-16T03:00:00+07:00"
    assert report["input_timezone_offsets"] == {"+0000": 2, "+0700": 1}
    assert report["duplicate_id_rows"] == 1
    assert report["rejected_rows"] == 2
    assert "thiếu offset múi giờ" in caplog.text
    assert "JSONDecodeError" in caplog.text


def test_embeddings_cache_order_normalization_and_invalidation(tmp_path, silver_rows, monkeypatch):
    silver_rows[0]["title"] = unicodedata.normalize("NFD", "Bộ trưởng dự hội nghị")
    path = write_dataset(tmp_path, silver_rows)
    articles, _ = data.load_articles([path])
    model = tmp_path / "model"
    model.mkdir()
    (model / "modules.json").write_text("[]", encoding="utf-8")
    (model / "config.json").write_text('{"hidden_size":768}', encoding="utf-8")
    (model / "tokenizer_config.json").write_text('{"model_max_length":256}', encoding="utf-8")
    weights = model / "model.safetensors"
    weights.write_bytes(b"weights-v1")
    calls = []

    class FakeEncoder:
        model = SimpleNamespace(device="cpu")

        def __init__(self, *_args):
            pass

        def encode(self, texts):
            calls.extend(texts)
            vectors = np.zeros((len(texts), 768), dtype=np.float32)
            for vector, text in zip(vectors, texts, strict=True):
                vector[int.from_bytes(hashlib.sha256(text.encode()).digest(), "little") % 768] = 1
            return vectors

    monkeypatch.setattr(data, "_Encoder", FakeEncoder)
    cache = tmp_path / "cache.sqlite3"
    E, first = data.build_embeddings(articles, model, cache)
    assert E.shape == (2, 768) and E.dtype == np.float32
    np.testing.assert_allclose(np.linalg.norm(E, axis=1), 1)
    assert first["encoded"] == 2
    assert calls == [unicodedata.normalize("NFC", f"{a.title}. {a.sapo}") for a in articles]
    calls.clear()

    reordered, cached = data.build_embeddings(articles[::-1], model, cache, build=False)
    np.testing.assert_array_equal(reordered, E[::-1])
    assert cached["reused"] == 2 and not calls
    assert cached["fingerprint"] != first["fingerprint"]
    _, cached = data.build_embeddings(articles, model, cache)
    assert cached["fingerprint"] == first["fingerprint"] and not calls

    changed = [replace(articles[0], sapo="Sapo thay đổi."), articles[1]]
    _, revised = data.build_embeddings(changed, model, cache)
    assert revised["encoded"] == 1 and len(calls) == 1
    assert revised["fingerprint"] != first["fingerprint"]

    weights.write_bytes(b"weights-v2")
    with pytest.raises(ValueError, match="build-embeddings"):
        data.build_embeddings(articles, model, cache, build=False)
    _, newer = data.build_embeddings(articles, model, cache)
    assert newer["encoded"] == 2
    assert newer["model"]["fingerprint"] != first["model"]["fingerprint"]
