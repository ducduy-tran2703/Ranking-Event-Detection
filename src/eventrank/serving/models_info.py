"""Tổng hợp thông tin cấu hình và thống kê vận hành của 7 mô hình trong hệ thống.

Đọc các tệp YAML trong `configs/` (không đọc `.env`, không trả đường dẫn tuyệt đối của máy chủ hay bí mật)
và kết hợp số liệu trực tiếp từ Postgres khi có kết nối. Thiếu tệp cấu hình hoặc bảng DB chưa áp migration
đều được xử lý an toàn, không gây lỗi cho API.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import psycopg
import yaml

ROOT = Path(__file__).resolve().parents[3]
VN_TZ = timezone(timedelta(hours=7))

_DEFAULT_CLUSTERING_CFG = "configs/clustering_pstar_agglo.yaml"
_ALTERNATIVE_CFGS = (
    ("clustering_pstar_sp", "Gom cụm tuần tự dự phòng", "configs/clustering_pstar_sp.yaml"),
    ("clustering_offline", "Gom cụm pipeline offline", "configs/clustering.yaml"),
)


def _fmt_int(value: Any) -> str:
    return f"{int(value):,}".replace(",", ".")


def _fmt_val(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "Bật" if value else "Tắt"
    if isinstance(value, list):
        return " / ".join(str(v) for v in value) if value else "—"
    return str(value)


def _fmt_vn_dt(dt: datetime | None) -> str:
    if dt is None:
        return "Chưa có"
    if dt.tzinfo is None:
        return dt.strftime("%Y-%m-%d %H:%M")
    return dt.astimezone(VN_TZ).strftime("%Y-%m-%d %H:%M")


def _kv(key: str, label: str, value: Any) -> dict[str, str]:
    return {"key": key, "label": label, "value": _fmt_val(value)}


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, yaml.YAMLError):
        return {}


def _safe_rel(path_str: Any) -> str | None:
    """Giữ đường dẫn tương đối kiểu POSIX; tuyệt đối hoá thành None/tên file để không lộ thư mục máy."""
    if not path_str:
        return None
    s = str(path_str).strip().replace("\\", "/")
    if not s:
        return None
    p = Path(s)
    if p.is_absolute() or (len(s) >= 2 and s[1] == ":"):
        return p.name
    return s


def _local_model_status(root: Path, rel_path: str | None) -> str:
    if not rel_path:
        return "missing_local"
    try:
        target = (root / rel_path).resolve()
        root_resolved = root.resolve()
        target.relative_to(root_resolved)
    except (OSError, ValueError):
        return "missing_local"
    return "active" if target.exists() else "missing_local"


def _probe_db(conn: Any) -> bool:
    if conn is None:
        return False
    try:
        conn.execute("SELECT 1")
        return True
    except Exception:  # noqa: BLE001 — kết nối đóng/hỏng không được làm sập endpoint
        return False


def _safe_query(
    conn: Any,
    sql: str,
    params: tuple[Any, ...] | None = None,
    *,
    fetch_all: bool = False,
) -> Any:
    if conn is None:
        return None
    use_sp = isinstance(conn, psycopg.Connection) and not conn.autocommit
    try:
        if use_sp:
            with conn.transaction():
                cur = conn.execute(sql, params) if params is not None else conn.execute(sql)
                return cur.fetchall() if fetch_all else cur.fetchone()
        cur = conn.execute(sql, params) if params is not None else conn.execute(sql)
        return cur.fetchall() if fetch_all else cur.fetchone()
    except (psycopg.Error, OSError, RuntimeError):
        return None


def _add_params(cfg: dict[str, Any], specs: list[tuple[str, str]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for key, label in specs:
        if key in cfg and cfg[key] is not None:
            out.append(_kv(key, label, cfg[key]))
    return out


def _build_embedding(
    root: Path,
    clust_cfg: dict[str, Any],
    clust_cfg_rel: str,
    conn: Any,
) -> dict[str, Any]:
    artifact = _safe_rel(clust_cfg.get("model"))
    model_version = str(clust_cfg.get("model_version") or "chưa rõ")
    prep = clust_cfg.get("prep")
    model_name = Path(artifact).name if artifact else "Chưa cấu hình"
    status = _local_model_status(root, artifact)

    params = _add_params(
        clust_cfg,
        [
            ("model_version", "Phiên bản vector"),
            ("prep", "Tiền xử lý văn bản"),
            ("model", "Thư mục mô hình"),
        ],
    )
    metrics: list[dict[str, str]] = []
    if conn is not None:
        row = _safe_query(
            conn,
            """
            SELECT
                count(*) FILTER (WHERE model_version = %s)::bigint AS active_n,
                count(*)::bigint AS total_n
            FROM article_embeddings
            """,
            (model_version,),
        )
        if row is not None:
            metrics.append(_kv("active_vectors", f"Bài đã vector hóa ({model_version})", _fmt_int(row[0] or 0)))
            metrics.append(_kv("total_vectors", "Tổng vector trong DB", _fmt_int(row[1] or 0)))

    note = (
        f"Tiền xử lý `{prep}` và lưu vector L2 vào bảng `article_embeddings`."
        if prep
        else "Lưu vector bài báo vào bảng `article_embeddings` theo `model_version`."
    )
    return {
        "id": "embedding",
        "group": "event_pipeline",
        "name": "Biểu diễn ngữ nghĩa bài báo (Embedding)",
        "role": "Mã hóa bài báo tiếng Việt thành vector ngữ nghĩa để tính độ tương đồng khi gom cụm sự kiện.",
        "model_name": model_name,
        "version": model_version,
        "runtime": "Local PyTorch / SentenceTransformers",
        "status": status,
        "config_file": clust_cfg_rel,
        "artifact_path": artifact,
        "params": params,
        "metrics": metrics,
        "note": note,
    }


def _build_clustering(
    clust_cfg: dict[str, Any],
    clust_cfg_rel: str,
    conn: Any,
) -> dict[str, Any]:
    algo = str(clust_cfg.get("algo") or "pstar_agglo")
    algo_version = str(clust_cfg.get("algo_version") or "chưa rõ")

    params = _add_params(
        clust_cfg,
        [
            ("algo", "Thuật toán"),
            ("algo_version", "Phiên bản thuật toán"),
            ("tau", "Ngưỡng gộp (tau)"),
            ("threshold", "Ngưỡng gộp (threshold)"),
            ("beta", "Trọng số TF-IDF (beta)"),
            ("gamma", "Trọng số thời gian (gamma)"),
            ("sigma_hours", "Độ rộng thời gian (sigma_hours)"),
            ("window_days", "Cửa sổ gom cụm (ngày)"),
            ("expire_days", "Thời hạn đóng sự kiện (ngày)"),
            ("window_hours", "Cửa sổ gom cụm (giờ)"),
            ("price_series", "Tách bản tin giá hằng ngày"),
            ("lexical_version", "Phiên bản từ vựng TF-IDF"),
            ("idf_days", "Cửa sổ tính IDF (ngày)"),
            ("max_df", "Ngưỡng bỏ từ quá phổ biến (max_df)"),
        ],
    )
    metrics: list[dict[str, str]] = []
    if conn is not None:
        row = _safe_query(
            conn,
            """
            SELECT
                count(*) FILTER (WHERE status NOT IN ('merged', 'hidden'))::bigint AS total_events,
                count(*) FILTER (WHERE status = 'open')::bigint AS open_events,
                count(*) FILTER (WHERE status NOT IN ('merged', 'hidden') AND size >= 2)::bigint AS multi_events
            FROM events
            """,
        )
        if row is not None:
            metrics.append(_kv("total_events", "Tổng sự kiện", _fmt_int(row[0] or 0)))
            metrics.append(_kv("open_events", "Sự kiện đang mở", _fmt_int(row[1] or 0)))
            metrics.append(_kv("multi_article_events", "Sự kiện từ 2 bài trở lên", _fmt_int(row[2] or 0)))

    return {
        "id": "clustering",
        "group": "event_pipeline",
        "name": "Gom cụm sự kiện (Clustering)",
        "role": "Gom các bài báo cùng đưa một sự kiện vào cụm ổn định `event_id` dựa trên ngữ nghĩa, TF-IDF và thời gian.",
        "model_name": algo,
        "version": algo_version,
        "runtime": "Local Python / NumPy (Worker)",
        "status": "active",
        "config_file": clust_cfg_rel,
        "artifact_path": None,
        "params": params,
        "metrics": metrics,
        "note": "Kết hợp cos(embedding) + beta·cos(TF-IDF) + gamma·hàm thời gian; đối chiếu giữ nguyên `event_id` giữa các vòng.",
    }


def _build_naming(
    root: Path,
    pipeline_cfg: dict[str, Any],
    conn: Any,
) -> dict[str, Any]:
    cfg = pipeline_cfg.get("naming") if isinstance(pipeline_cfg.get("naming"), dict) else {}
    artifact = _safe_rel(cfg.get("model"))
    naming_version = str(cfg.get("naming_version") or "chưa rõ")
    device = str(cfg.get("device") or "auto")
    model_name = Path(artifact).name if artifact else "Chưa cấu hình"
    status = _local_model_status(root, artifact)

    params = _add_params(
        cfg,
        [
            ("naming_version", "Phiên bản đặt tên"),
            ("device", "Thiết bị suy luận"),
            ("batch_size", "Kích thước lô (batch_size)"),
            ("num_beams", "Số nhánh beam (num_beams)"),
            ("max_new_tokens", "Độ dài sinh tối đa (tokens)"),
            ("max_titles", "Số tiêu đề đầu vào tối đa"),
            ("max_sapos", "Số sapo đầu vào tối đa"),
            ("max_syllables", "Giới hạn số âm tiết"),
            ("recency_half_life_hours", "Nửa đời ưu tiên bài mới (giờ)"),
        ],
    )
    metrics: list[dict[str, str]] = []
    if conn is not None:
        rows = _safe_query(
            conn,
            """
            SELECT name_source, count(*)::bigint AS n
            FROM events
            WHERE status NOT IN ('merged', 'hidden')
            GROUP BY name_source
            """,
            fetch_all=True,
        )
        if rows is not None:
            by_src = {str(r[0]): int(r[1] or 0) for r in rows}
            metrics.append(_kv("name_model", "Đặt tên bằng ViT5 (model)", _fmt_int(by_src.get("model", 0))))
            metrics.append(_kv("name_medoid", "Rơi về bài đại diện (medoid)", _fmt_int(by_src.get("medoid", 0))))
            metrics.append(_kv("name_title", "Sự kiện 1 bài (title)", _fmt_int(by_src.get("title", 0))))
            metrics.append(_kv("name_editor", "Biên tập viên chỉnh sửa (editor)", _fmt_int(by_src.get("editor", 0))))

    return {
        "id": "naming",
        "group": "event_pipeline",
        "name": "Đặt tên sự kiện (ViT5 Naming)",
        "role": "Sinh tên sự kiện ngắn gọn (5–10 từ) từ các tiêu đề và sapo đại diện, có hậu kiểm rơi về medoid.",
        "model_name": model_name,
        "version": naming_version,
        "runtime": f"Local Transformers ({device})",
        "status": status,
        "config_file": "configs/pipeline.yaml",
        "artifact_path": artifact,
        "params": params,
        "metrics": metrics,
        "note": "Ưu tiên bài mới theo trọng số nửa đời; tên vượt ngưỡng âm tiết hoặc không qua hậu kiểm sẽ rơi về tiêu đề bài medoid.",
    }


def _build_trending(
    pipeline_cfg: dict[str, Any],
    conn: Any,
) -> dict[str, Any]:
    cfg = pipeline_cfg.get("trending") if isinstance(pipeline_cfg.get("trending"), dict) else {}
    trend_version = str(cfg.get("trend_version") or "chưa rõ")
    formula = str(cfg.get("formula") or "aging")

    params = _add_params(
        cfg,
        [
            ("trend_version", "Phiên bản xếp hạng"),
            ("formula", "Công thức tính điểm"),
            ("h0_hours", "Nửa đời ban đầu h0 (giờ)"),
            ("aging_hours", "Chu kỳ lão hóa aging (giờ)"),
            ("rho", "Trọng số tốc độ (rho)"),
            ("mu", "Trọng số quy mô bài (mu)"),
            ("velocity_half_life_hours", "Nửa đời vận tốc (giờ)"),
            ("repeat_weight", "Trọng số bài lặp cùng báo"),
            ("dup_weight", "Trọng số bài trùng tiêu đề"),
            ("step_hours", "Bước mốc thời gian (giờ)"),
            ("top_k", "Số sự kiện top-K mỗi mốc"),
            ("min_so_bai", "Số bài tối thiểu để xếp hạng"),
        ],
    )
    metrics: list[dict[str, str]] = []
    if conn is not None:
        row = _safe_query(
            conn,
            "SELECT count(*)::bigint AS n_rows, max(t) AS latest_t FROM trend_scores WHERE trend_version = %s",
            (trend_version,),
        )
        if row is not None:
            metrics.append(_kv("trend_rows", f"Số dòng điểm ({trend_version})", _fmt_int(row[0] or 0)))
            metrics.append(_kv("latest_t", "Mốc tính điểm mới nhất (giờ VN)", _fmt_vn_dt(row[1])))

    return {
        "id": "trending",
        "group": "event_pipeline",
        "name": "Xếp hạng xu hướng (Trending Score)",
        "role": "Tính điểm độ nóng cho từng sự kiện theo tốc độ ra bài, đa dạng nguồn báo và suy giảm khi im lặng.",
        "model_name": f"Công thức {formula}",
        "version": trend_version,
        "runtime": "Local Python (Công thức tất định)",
        "status": "formula",
        "config_file": "configs/pipeline.yaml",
        "artifact_path": None,
        "params": params,
        "metrics": metrics,
        "note": "Công thức tất định không cần trọng số học máy; giảm điểm theo thời gian im lặng và chống thiên lệch báo đăng lặp.",
    }


def _build_ner(
    root: Path,
    rag_cfg: dict[str, Any],
    conn: Any,
) -> dict[str, Any]:
    cfg = rag_cfg.get("ner") if isinstance(rag_cfg.get("ner"), dict) else {}
    artifact = _safe_rel(cfg.get("model_dir"))
    ner_version = str(cfg.get("ner_version") or "chưa rõ")
    device = str(cfg.get("device") or "auto")
    if artifact:
        p = Path(artifact)
        model_name = p.parent.name if p.name == "best" and p.parent.name else p.name
    else:
        model_name = "Chưa cấu hình"
    status = _local_model_status(root, artifact)

    params = _add_params(
        cfg,
        [
            ("ner_version", "Phiên bản NER"),
            ("max_length", "Độ dài cửa sổ tối đa (tokens)"),
            ("window_overlap", "Độ chồng lấp cửa sổ (tokens)"),
            ("batch_size", "Kích thước lô (batch_size)"),
            ("device", "Thiết bị suy luận"),
        ],
    )
    metrics: list[dict[str, str]] = []
    if conn is not None:
        row = _safe_query(
            conn,
            """
            SELECT
                count(*)::bigint AS total_ner,
                count(*) FILTER (WHERE ner_version = %s)::bigint AS current_ner
            FROM article_ner
            """,
            (ner_version,),
        )
        if row is not None:
            metrics.append(_kv("total_ner", "Bài đã gán nhãn NER", _fmt_int(row[0] or 0)))
            metrics.append(_kv("current_ner", f"Khớp phiên bản ({ner_version})", _fmt_int(row[1] or 0)))

    return {
        "id": "ner",
        "group": "rag_pipeline",
        "name": "Nhận diện thực thể (NER)",
        "role": "Trích xuất thực thể có tên từ bài báo và câu hỏi để tăng điểm truy xuất đúng đối tượng trong RAG.",
        "model_name": model_name,
        "version": ner_version,
        "runtime": f"Local Transformers ({device})",
        "status": status,
        "config_file": "configs/rag.yaml",
        "artifact_path": artifact,
        "params": params,
        "metrics": metrics,
        "note": "Lưu kết quả vào bảng `article_ner` với offset tính trên văn bản chuẩn NFC.",
    }


def _build_rag_embedding(
    rag_cfg: dict[str, Any],
    conn: Any,
) -> dict[str, Any]:
    models_cfg = rag_cfg.get("models") if isinstance(rag_cfg.get("models"), dict) else {}
    emb_cfg = models_cfg.get("embedding") if isinstance(models_cfg.get("embedding"), dict) else {}
    dense_cfg = rag_cfg.get("dense") if isinstance(rag_cfg.get("dense"), dict) else {}
    index_version = str(rag_cfg.get("index_version") or "rag_v1")
    model_name = str(emb_cfg.get("model") or "Chưa cấu hình")
    gpu_val = _fmt_val(emb_cfg.get("gpu") or "L4")

    combined = {
        "model": emb_cfg.get("model"),
        "revision": emb_cfg.get("revision"),
        "dimension": emb_cfg.get("dimension"),
        "max_length": emb_cfg.get("max_length"),
        "gpu": emb_cfg.get("gpu"),
        "collection": dense_cfg.get("collection"),
        "index_version": index_version,
    }
    params = _add_params(
        combined,
        [
            ("model", "Mô hình Hugging Face"),
            ("revision", "Phiên bản commit (revision)"),
            ("dimension", "Số chiều vector"),
            ("max_length", "Độ dài đầu vào tối đa"),
            ("gpu", "GPU triển khai"),
            ("collection", "Qdrant collection"),
            ("index_version", "Phiên bản chỉ mục"),
        ],
    )
    metrics: list[dict[str, str]] = []
    if conn is not None:
        row = _safe_query(
            conn,
            """
            SELECT
                (SELECT count(*)::bigint FROM rag_chunks) AS total_chunks,
                (SELECT count(*)::bigint FROM rag_index_status WHERE qdrant_status = 'ready') AS qdrant_ready
            """,
        )
        if row is not None:
            metrics.append(_kv("total_chunks", "Tổng số đoạn văn (rag_chunks)", _fmt_int(row[0] or 0)))
            metrics.append(_kv("qdrant_ready", "Đoạn sẵn sàng trên Qdrant", _fmt_int(row[1] or 0)))

    return {
        "id": "rag_embedding",
        "group": "rag_pipeline",
        "name": "Embedding truy xuất hỏi đáp (RAG Dense)",
        "role": "Mã hóa đoạn bài báo và câu hỏi thành vector dày để truy xuất ngữ nghĩa trên Qdrant, kết hợp BM25 theo RRF.",
        "model_name": model_name,
        "version": index_version,
        "runtime": f"Modal GPU ({gpu_val})",
        "status": "remote",
        "config_file": "configs/rag.yaml",
        "artifact_path": None,
        "params": params,
        "metrics": metrics,
        "note": "Chạy dịch vụ từ xa trên Modal GPU và đồng bộ vector vào Qdrant; tự tắt khi nhàn rỗi.",
    }


def _build_rag_llm(
    rag_cfg: dict[str, Any],
    conn: Any,
) -> dict[str, Any]:
    models_cfg = rag_cfg.get("models") if isinstance(rag_cfg.get("models"), dict) else {}
    llm_cfg = models_cfg.get("llm") if isinstance(models_cfg.get("llm"), dict) else {}
    tc_cfg = rag_cfg.get("tool_calling") if isinstance(rag_cfg.get("tool_calling"), dict) else {}
    model_name = str(llm_cfg.get("model") or "Chưa cấu hình")
    revision = str(llm_cfg.get("revision") or "")
    version = revision[:12] if revision else str(rag_cfg.get("index_version") or "chưa rõ")
    gpu_val = _fmt_val(llm_cfg.get("gpu") or "L4")

    combined = {
        "model": llm_cfg.get("model"),
        "revision": llm_cfg.get("revision"),
        "gpu": llm_cfg.get("gpu"),
        "max_model_len": llm_cfg.get("max_model_len"),
        "max_output_tokens": llm_cfg.get("max_output_tokens"),
        "tool_calling": tc_cfg.get("enabled", llm_cfg.get("tool_calling")),
        "history_turns": tc_cfg.get("history_turns"),
        "max_rounds": tc_cfg.get("max_rounds"),
    }
    params = _add_params(
        combined,
        [
            ("model", "Mô hình Hugging Face"),
            ("revision", "Phiên bản commit (revision)"),
            ("gpu", "GPU triển khai"),
            ("max_model_len", "Ngữ cảnh tối đa (tokens)"),
            ("max_output_tokens", "Độ dài trả lời tối đa (tokens)"),
            ("tool_calling", "Gọi tool (tool calling)"),
            ("history_turns", "Số lượt nhớ hội thoại"),
            ("max_rounds", "Số vòng gọi tool tối đa"),
        ],
    )
    metrics: list[dict[str, str]] = []
    if conn is not None:
        conv_row = _safe_query(conn, "SELECT count(*)::bigint FROM rag_conversations")
        msg_row = _safe_query(conn, "SELECT count(*)::bigint FROM rag_messages")
        if conv_row is not None:
            metrics.append(_kv("rag_conversations", "Cuộc hội thoại hỏi đáp", _fmt_int(conv_row[0] or 0)))
        if msg_row is not None:
            metrics.append(_kv("rag_messages", "Tổng lượt hỏi đáp", _fmt_int(msg_row[0] or 0)))

    return {
        "id": "rag_llm",
        "group": "rag_pipeline",
        "name": "Mô hình ngôn ngữ hỏi đáp (RAG LLM)",
        "role": "Tổng hợp câu trả lời tiếng Việt kèm trích dẫn nguyên văn, gọi tool tra cứu tin tức và nhớ lịch sử hội thoại.",
        "model_name": model_name,
        "version": version,
        "runtime": f"Modal GPU ({gpu_val})",
        "status": "remote",
        "config_file": "configs/rag.yaml",
        "artifact_path": None,
        "params": params,
        "metrics": metrics,
        "note": "Phục vụ qua vLLM trên Modal GPU với tool calling bật mặc định và cá nhân hóa theo hồ sơ người dùng.",
    }


def _build_alternatives(root: Path) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for key, label, rel_path in _ALTERNATIVE_CFGS:
        cfg = _load_yaml(root / rel_path)
        if not cfg:
            continue
        parts: list[str] = []
        algo = cfg.get("algo")
        algo_ver = cfg.get("algo_version")
        if algo:
            parts.append(f"{algo} ({algo_ver})" if algo_ver else str(algo))
        if cfg.get("model_version"):
            parts.append(f"model={cfg['model_version']}")
        if cfg.get("tau") is not None:
            parts.append(f"tau={cfg['tau']}")
        elif cfg.get("threshold") is not None:
            parts.append(f"threshold={cfg['threshold']}")
        if cfg.get("expire_days") is not None:
            parts.append(f"expire_days={cfg['expire_days']}")
        elif cfg.get("window_hours") is not None:
            parts.append(f"window_hours={cfg['window_hours']}")
        value = " · ".join(parts) if parts else rel_path
        out.append({"key": key, "label": f"{label} ({rel_path})", "value": value})
    return out


def collect_models_info(
    conn: psycopg.Connection | None = None,
    *,
    root: Path | None = None,
) -> dict[str, Any]:
    """Thu thập thông tin 7 mô hình (nhóm sự kiện + nhóm RAG) và các cấu hình dự phòng."""
    base_root = Path(root) if root is not None else ROOT
    pipeline_cfg = _load_yaml(base_root / "configs/pipeline.yaml")
    rag_cfg = _load_yaml(base_root / "configs/rag.yaml")

    worker_cfg = pipeline_cfg.get("worker") if isinstance(pipeline_cfg.get("worker"), dict) else {}
    clust_cfg_rel = _safe_rel(worker_cfg.get("clustering_config")) or _DEFAULT_CLUSTERING_CFG
    clust_cfg = _load_yaml(base_root / clust_cfg_rel)

    db_connected = _probe_db(conn)
    active_conn = conn if db_connected else None

    models = [
        _build_embedding(base_root, clust_cfg, clust_cfg_rel, active_conn),
        _build_clustering(clust_cfg, clust_cfg_rel, active_conn),
        _build_naming(base_root, pipeline_cfg, active_conn),
        _build_trending(pipeline_cfg, active_conn),
        _build_ner(base_root, rag_cfg, active_conn),
        _build_rag_embedding(rag_cfg, active_conn),
        _build_rag_llm(rag_cfg, active_conn),
    ]

    return {
        "generated_at": datetime.now(UTC),
        "db_connected": db_connected,
        "models": models,
        "alternatives": _build_alternatives(base_root),
    }
