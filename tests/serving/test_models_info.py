from __future__ import annotations

import hashlib
import json
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

import psycopg

from eventrank.serving.models_info import collect_models_info

REQUIRED_MODEL_KEYS = {
    "id",
    "group",
    "name",
    "role",
    "model_name",
    "version",
    "runtime",
    "status",
    "config_file",
    "artifact_path",
    "params",
    "metrics",
    "note",
}
EXPECTED_IDS = [
    "embedding",
    "clustering",
    "naming",
    "trending",
    "ner",
    "rag_embedding",
    "rag_llm",
]


def _check_kv_list(items: list[dict[str, str]]) -> None:
    assert isinstance(items, list)
    for item in items:
        assert set(item.keys()) == {"key", "label", "value"}
        assert all(isinstance(v, str) for v in item.values())


def test_doc_du_7_mo_hinh_khong_can_postgres():
    info = collect_models_info(conn=None)
    assert isinstance(info["generated_at"], datetime)
    assert info["generated_at"].tzinfo is not None
    assert info["db_connected"] is False

    models = info["models"]
    assert len(models) == 7
    assert [m["id"] for m in models] == EXPECTED_IDS

    by_id = {m["id"]: m for m in models}
    for m in models:
        assert set(m.keys()) == REQUIRED_MODEL_KEYS
        _check_kv_list(m["params"])
        _check_kv_list(m["metrics"])
        assert m["metrics"] == []

    assert [m["group"] for m in models[:4]] == ["event_pipeline"] * 4
    assert [m["group"] for m in models[4:]] == ["rag_pipeline"] * 3

    assert by_id["embedding"]["version"] == "e5_v2_s43"
    assert by_id["embedding"]["config_file"] == "configs/clustering_pstar_agglo.yaml"
    assert by_id["clustering"]["model_name"] == "pstar_agglo"
    assert by_id["clustering"]["version"] == "pa2"
    assert by_id["clustering"]["status"] == "active"

    assert by_id["naming"]["version"] == "vit5_v1_s42"
    assert by_id["naming"]["config_file"] == "configs/pipeline.yaml"

    assert by_id["trending"]["version"] == "t4"
    assert by_id["trending"]["status"] == "formula"

    assert by_id["ner"]["version"] == "bamibert-qft-s44-clean-20261122"
    assert by_id["ner"]["config_file"] == "configs/rag.yaml"

    assert by_id["rag_embedding"]["model_name"] == "Qwen/Qwen3-Embedding-0.6B"
    assert by_id["rag_embedding"]["runtime"] == "Modal GPU (L4)"
    assert by_id["rag_embedding"]["status"] == "remote"

    assert by_id["rag_llm"]["model_name"] == "google/gemma-4-12B-it-qat-w4a16-ct"
    assert by_id["rag_llm"]["status"] == "remote"
    assert "L4" in by_id["rag_llm"]["runtime"]

    alts = info["alternatives"]
    _check_kv_list(alts)
    alt_keys = {a["key"] for a in alts}
    assert {"clustering_pstar_sp", "clustering_offline"}.issubset(alt_keys)


def test_khong_lo_bi_mat_hay_duong_dan_tuyet_doi():
    root = Path(__file__).resolve().parents[2]
    info = collect_models_info(conn=None, root=root)
    payload = json.dumps(info, default=str, ensure_ascii=False)
    for forbidden in (str(root), str(root).replace("\\", "/"), "postgresql://", "postgres://", "127.0.0.1:6333"):
        assert forbidden not in payload
    for m in info["models"]:
        assert not Path(m["config_file"]).is_absolute()
        if m["artifact_path"] is not None:
            assert not Path(m["artifact_path"]).is_absolute()


def test_kiem_tra_trang_thai_thu_muc_local():
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        (tmp_path / "configs").mkdir(parents=True)
        (tmp_path / "configs/pipeline.yaml").write_text(
            """
worker:
  clustering_config: configs/clustering_pstar_agglo.yaml
naming:
  naming_version: vit5_test
  model: data/models/vit5_local
  device: cpu
trending:
  trend_version: t4
  formula: aging
""",
            encoding="utf-8",
        )
        (tmp_path / "configs/clustering_pstar_agglo.yaml").write_text(
            """
algo: pstar_agglo
algo_version: pa2
model: data/models/emb_local
model_version: e5_test
prep: query
tau: 0.93
""",
            encoding="utf-8",
        )
        (tmp_path / "configs/rag.yaml").write_text(
            """
index_version: rag_v1
ner:
  model_dir: data/models/ner_local/best
  ner_version: ner_test
  device: cpu
dense:
  collection: col_test
models:
  embedding:
    model: Qwen/Test
    gpu: L4
  llm:
    model: google/gemma-test
    gpu: [L4]
""",
            encoding="utf-8",
        )
        # Chỉ tạo thư mục embedding và ner, để thiếu naming
        (tmp_path / "data/models/emb_local").mkdir(parents=True)
        (tmp_path / "data/models/ner_local/best").mkdir(parents=True)

        info = collect_models_info(conn=None, root=tmp_path)
        by_id = {m["id"]: m for m in info["models"]}
        assert by_id["embedding"]["status"] == "active"
        assert by_id["ner"]["status"] == "active"
        assert by_id["naming"]["status"] == "missing_local"


def test_thieu_yaml_khong_gay_loi():
    with tempfile.TemporaryDirectory() as td:
        info = collect_models_info(conn=None, root=Path(td))
        assert len(info["models"]) == 7
        assert info["alternatives"] == []
        by_id = {m["id"]: m for m in info["models"]}
        assert by_id["embedding"]["status"] == "missing_local"
        assert by_id["clustering"]["status"] == "active"
        assert by_id["trending"]["status"] == "formula"


class _FakeCursor:
    def __init__(self, rows):
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _FakeConn:
    def __init__(self, *, missing_chat_tables: bool = False):
        self.missing_chat_tables = missing_chat_tables

    def execute(self, sql: str, params=None):
        s = " ".join(sql.split()).lower()
        if s == "select 1":
            return _FakeCursor([(1,)])
        if "from article_embeddings" in s:
            return _FakeCursor([(1200, 1500)])
        if "from events" in s and "group by name_source" in s:
            return _FakeCursor([("model", 80), ("medoid", 15), ("title", 400), ("editor", 5)])
        if "from events" in s:
            return _FakeCursor([(500, 120, 95)])
        if "from trend_scores" in s:
            return _FakeCursor([(3200, datetime(2026, 9, 16, 10, 0, tzinfo=UTC))])
        if "from article_ner" in s:
            return _FakeCursor([(1100, 1050)])
        if "from rag_chunks" in s:
            return _FakeCursor([(4500, 4400)])
        if "from rag_conversations" in s or "from rag_messages" in s:
            if self.missing_chat_tables:
                raise psycopg.errors.UndefinedTable("relation does not exist")
            return _FakeCursor([(12,)] if "rag_conversations" in s else [(47,)])
        raise AssertionError(f"Unexpected SQL: {sql}")


def test_fake_conn_thu_thap_chi_so_va_bat_undefined_table():
    info = collect_models_info(conn=_FakeConn(missing_chat_tables=False))
    assert info["db_connected"] is True
    by_id = {m["id"]: m for m in info["models"]}
    emb_m = {x["key"]: x["value"] for x in by_id["embedding"]["metrics"]}
    assert emb_m["active_vectors"] == "1.200"
    assert emb_m["total_vectors"] == "1.500"
    clust_m = {x["key"]: x["value"] for x in by_id["clustering"]["metrics"]}
    assert clust_m["total_events"] == "500"
    assert clust_m["open_events"] == "120"
    assert clust_m["multi_article_events"] == "95"
    name_m = {x["key"]: x["value"] for x in by_id["naming"]["metrics"]}
    assert name_m["name_model"] == "80"
    assert name_m["name_editor"] == "5"
    trend_m = {x["key"]: x["value"] for x in by_id["trending"]["metrics"]}
    assert trend_m["trend_rows"] == "3.200"
    assert trend_m["latest_t"] == "2026-09-16 17:00"
    ner_m = {x["key"]: x["value"] for x in by_id["ner"]["metrics"]}
    assert ner_m["total_ner"] == "1.100"
    assert ner_m["current_ner"] == "1.050"
    rag_e = {x["key"]: x["value"] for x in by_id["rag_embedding"]["metrics"]}
    assert rag_e["total_chunks"] == "4.500"
    assert rag_e["qdrant_ready"] == "4.400"
    rag_l = {x["key"]: x["value"] for x in by_id["rag_llm"]["metrics"]}
    assert rag_l["rag_conversations"] == "12"
    assert rag_l["rag_messages"] == "47"

    # Khi bảng rag_conversations / rag_messages chưa có → không crash, các mô hình khác vẫn đủ số liệu
    info_no_chat = collect_models_info(conn=_FakeConn(missing_chat_tables=True))
    assert info_no_chat["db_connected"] is True
    by_id_nc = {m["id"]: m for m in info_no_chat["models"]}
    assert by_id_nc["rag_llm"]["metrics"] == []
    assert len(by_id_nc["embedding"]["metrics"]) == 2


def test_ket_noi_db_hong_khong_lam_sap():
    class _BrokenConn:
        def execute(self, sql, params=None):
            raise psycopg.OperationalError("connection closed")

    info = collect_models_info(conn=_BrokenConn())
    assert info["db_connected"] is False
    assert len(info["models"]) == 7
    assert all(m["metrics"] == [] for m in info["models"])


def test_collect_models_info_voi_postgres_that(pg_conn):
    pg_conn.execute(
        "INSERT INTO sources (source, display_name) VALUES ('vnexpress', 'VnExpress')"
    )
    aid = hashlib.sha256(b"https://vnexpress.net/demo-1").hexdigest()
    chash = hashlib.sha256(b"content-1").hexdigest()
    now = datetime(2026, 9, 16, 10, 0, tzinfo=UTC)
    pg_conn.execute(
        """
        INSERT INTO articles (
            article_id, url, source, category, title, sapo, author,
            published_at, content_text, ingested_via, content_hash
        ) VALUES (%s, %s, 'vnexpress', 'Thời sự', 'Tiêu đề thử nghiệm', 'Sapo', 'PV',
                  %s, 'Nội dung thử nghiệm', 'crawler:test', %s)
        """,
        (aid, "https://vnexpress.net/demo-1", now, chash),
    )
    pg_conn.execute(
        """
        INSERT INTO article_embeddings (article_id, model_version, content_hash, dim, vec)
        VALUES (%s, 'e5_v2_s43', %s, 2, %s)
        """,
        (aid, chash, b"\x00" * 8),
    )
    pg_conn.execute(
        """
        INSERT INTO events (
            event_id, status, first_seen, last_seen, size, n_sources, sources,
            medoid_article_id, medoid_title, display_name, name_source,
            algo_version, model_version, trend_version
        ) VALUES (
            'E20260916-12345678', 'open', %s, %s, 2, 1, '{"vnexpress": 2}'::jsonb,
            %s, 'Tiêu đề thử nghiệm', 'Sự kiện thử nghiệm', 'model',
            'pa2', 'e5_v2_s43', 't4'
        )
        """,
        (now, now, aid),
    )
    pg_conn.execute(
        """
        INSERT INTO trend_scores (
            trend_version, t, event_id, score, rank, n_articles, n_articles_3h,
            n_sources, n_sources_eff, velocity
        ) VALUES ('t4', %s, 'E20260916-12345678', 1.5, 1, 2, 2, 1, 1.0, 0.5)
        """,
        (now,),
    )
    pg_conn.execute(
        """
        INSERT INTO article_ner (article_id, canonical_text, text_hash, ner_version, entities)
        VALUES (%s, 'Văn bản chuẩn', %s, 'bamibert-qft-s44-clean-20261122', '[]'::jsonb)
        """,
        (aid, chash),
    )
    cid = uuid.uuid4()
    pg_conn.execute(
        """
        INSERT INTO rag_chunks (chunk_id, article_id, chunk_index, text, start_char, end_char, chunking_version)
        VALUES (%s, %s, 0, 'Văn bản chuẩn', 0, 13, 'rag_v1')
        """,
        (cid, aid),
    )
    pg_conn.execute(
        """
        INSERT INTO rag_index_status (chunk_id, index_version, bm25_status, qdrant_status)
        VALUES (%s, 'rag_v1', 'ready', 'ready')
        """,
        (cid,),
    )

    info = collect_models_info(conn=pg_conn)
    assert info["db_connected"] is True
    by_id = {m["id"]: {x["key"]: x["value"] for x in m["metrics"]} for m in info["models"]}
    assert by_id["embedding"]["active_vectors"] == "1"
    assert by_id["clustering"]["total_events"] == "1"
    assert by_id["clustering"]["multi_article_events"] == "1"
    assert by_id["naming"]["name_model"] == "1"
    assert by_id["trending"]["trend_rows"] == "1"
    assert by_id["ner"]["current_ner"] == "1"
    assert by_id["rag_embedding"]["qdrant_ready"] == "1"
    assert by_id["rag_llm"]["rag_conversations"] == "0"
    assert by_id["rag_llm"]["rag_messages"] == "0"
