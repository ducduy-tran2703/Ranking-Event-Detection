"""Kiểm thử API thông tin mô hình (`/api/models/info`), chọn kho bài báo mặc định và chặn khách trên
`/api/admin/system/event-worker/run` — KHÔNG cần Postgres, chạy hoàn toàn với fixture `store` và monkeypatch.
"""
from __future__ import annotations

import json
import re

from fastapi.testclient import TestClient

from apps.api import main as M
from apps.api import schemas
from eventrank.common import db
from eventrank.lake.reader import SilverStore
from eventrank.serving.pg_article_store import PostgresArticleStore

EXPECTED_MODEL_IDS = {
    "embedding",
    "clustering",
    "naming",
    "trending",
    "ner",
    "rag_embedding",
    "rag_llm",
}

ABS_PATH_PATTERNS = (
    re.compile(r"[A-Za-z]:[\\/]"),
    re.compile(r"(?<!https:)(?<!http:)/(?:home|Users|root|var|etc|opt)/"),
)
SECRET_MARKERS = (
    "postgresql://",
    "postgres://",
    "R2_SECRET",
    "DATABASE_URL",
    "MODAL_TOKEN",
    "API_KEY",
)


def test_models_info_tra_du_7_mo_hinh_va_khong_lo_bi_mat(store):
    app = M.create_app(store=store)
    c = TestClient(app)
    r = c.get("/api/models/info")
    assert r.status_code == 200
    payload = r.json()

    validated = schemas.SystemModelsInfo.model_validate(payload)
    assert validated.db_connected is False
    ids = {m.id for m in validated.models}
    assert ids == EXPECTED_MODEL_IDS
    assert len(validated.models) == 7

    raw_json = json.dumps(payload, ensure_ascii=False)
    for pat in ABS_PATH_PATTERNS:
        assert not pat.search(raw_json), f"Lộ đường dẫn tuyệt đối: {pat.pattern}"
    for marker in SECRET_MARKERS:
        assert marker not in raw_json, f"Lộ thông tin nhạy cảm: {marker}"
    for m in validated.models:
        if m.artifact_path is not None:
            assert not m.artifact_path.startswith("/")
            assert ":" not in m.artifact_path


def test_create_app_giu_nguyen_silver_store_cho_test(store):
    app = M.create_app(store=store)
    assert app.state.store is store
    assert isinstance(app.state.store, SilverStore)
    with TestClient(app) as c:
        assert app.state.store is store
        assert c.get("/api/health").status_code == 200


def test_default_article_store_uu_tien_postgres_khi_co_db(monkeypatch):
    monkeypatch.delenv("ARTICLES_STORE_BACKEND", raising=False)
    monkeypatch.setattr(db, "database_url", lambda: "postgresql://user@localhost:5432/testdb")

    reloaded: list[str] = []

    def fake_pg_reload(self):
        reloaded.append(self._db_url or "")
        return {"rows": 42, "seconds": 0.01}

    def fail_silver_reload(self):
        raise AssertionError("Không được rơi về SilverStore khi Postgres khả dụng")

    monkeypatch.setattr(PostgresArticleStore, "reload", fake_pg_reload)
    monkeypatch.setattr(SilverStore, "reload", fail_silver_reload)

    app = M.create_app(store=None, load_events=False, rag_auto_sync=False, article_images_db=False)
    chosen = M._default_article_store(app)
    assert isinstance(chosen, PostgresArticleStore)
    assert reloaded == ["postgresql://user@localhost:5432/testdb"]


def test_default_article_store_fallback_sang_silver_khi_khong_co_db(monkeypatch, local_cfg):
    monkeypatch.delenv("ARTICLES_STORE_BACKEND", raising=False)

    def no_db():
        raise db.DatabaseConfigError("Chưa cấu hình DATABASE_URL")

    monkeypatch.setattr(db, "database_url", no_db)
    monkeypatch.setattr(M, "load_config", lambda: local_cfg)

    app = M.create_app(store=None, load_events=False, rag_auto_sync=False, article_images_db=False)
    chosen = M._default_article_store(app)
    assert isinstance(chosen, SilverStore)
    assert chosen.count() > 0


def test_default_article_store_fallback_khi_postgres_reload_loi(monkeypatch, local_cfg):
    monkeypatch.delenv("ARTICLES_STORE_BACKEND", raising=False)
    monkeypatch.setattr(db, "database_url", lambda: "postgresql://user@localhost:5432/broken")

    def broken_reload(self):
        raise RuntimeError("không kết nối được Postgres")

    monkeypatch.setattr(PostgresArticleStore, "reload", broken_reload)
    monkeypatch.setattr(M, "load_config", lambda: local_cfg)

    app = M.create_app(store=None, load_events=False, rag_auto_sync=False, article_images_db=False)
    chosen = M._default_article_store(app)
    assert isinstance(chosen, SilverStore)
    assert chosen.count() > 0


def test_event_worker_run_tra_401_cho_khach_khong_can_db(store, monkeypatch):
    def no_db():
        raise db.DatabaseConfigError("Không cần Postgres để chặn khách chưa đăng nhập")

    monkeypatch.setattr(db, "database_url", no_db)
    app = M.create_app(store=store)
    c = TestClient(app)
    r = c.post("/api/admin/system/event-worker/run", json={})
    assert r.status_code == 401
