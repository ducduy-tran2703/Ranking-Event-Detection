"""Read local Silver exports and cache article embeddings by model and article ID."""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
import unicodedata
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from importlib import metadata
from pathlib import Path

import numpy as np

LOG = logging.getLogger(__name__)
VN_TZ = timezone(timedelta(hours=7))
DIMENSION = 768
PREPROCESS = "nfc(title + '. ' + sapo) | pyvi.ViTokenizer.tokenize | l2:v1"
FIELDS = (
    "article_id", "url", "source", "category", "title", "sapo", "author",
    "published_at", "content_text", "dup_group_id",
)
MODEL_SUFFIXES = {".bin", ".codes", ".json", ".model", ".safetensors", ".txt"}
MODEL_PACKAGES = (
    "pyvi", "scikit-learn", "python-crfsuite", "sentence-transformers", "transformers", "torch",
)


@dataclass(frozen=True, slots=True)
class Article:
    article_id: str
    published_at: datetime
    title: str
    sapo: str = ""
    source: str = ""
    url: str = ""
    category: str = ""
    author: str | None = None
    content_text: str = ""
    dup_group_id: str | None = None


def discover_datasets(root: Path) -> list[Path]:
    paths = [
        *sorted((root / "data" / "lake" / "silver").rglob("*.jsonl")),
    ]
    if paths:
        return paths
    clean = root / "data" / "legacy" / "clean_silver"   # 4 báo đã làm sạch (bản cũ ở ./clean_silver)
    by_source = sorted(p for p in clean.glob("silver_*.jsonl") if p.name != "silver_demo.jsonl")
    if by_source:
        return by_source
    if (clean / "silver_demo.jsonl").is_file():
        return [clean / "silver_demo.jsonl"]
    raise FileNotFoundError("Không tìm thấy Silver cục bộ. Chỉ định đường dẫn dataset JSONL.")


def _text(row: dict, key: str) -> str:
    value = row.get(key)
    return value if isinstance(value, str) else ""


def _parse_article(row: dict) -> tuple[Article, str]:
    article_id = _text(row, "article_id")
    url = _text(row, "url")
    if not url.startswith("https://") or article_id != hashlib.sha256(url.encode()).hexdigest():
        raise ValueError("article_id/URL sai hợp đồng Silver")
    source = _text(row, "source").strip().lower()
    title = _text(row, "title")
    if not source or not title.strip():
        raise ValueError("thiếu source hoặc title")
    try:
        ts = datetime.fromisoformat(_text(row, "published_at").strip())
    except ValueError as exc:
        raise ValueError("published_at không hợp lệ") from exc
    if ts.utcoffset() is None:
        raise ValueError("published_at thiếu offset múi giờ")
    return Article(
        article_id=article_id,
        published_at=ts.astimezone(timezone.utc),
        title=title,
        sapo=_text(row, "sapo"),
        source=source,
        url=url,
        category=_text(row, "category"),
        author=_text(row, "author").strip() or None,
        content_text=_text(row, "content_text"),
        dup_group_id=_text(row, "dup_group_id").strip() or None,
    ), ts.strftime("%z")


def load_articles(paths: list[Path]) -> tuple[list[Article], dict]:
    """Validate Silver; surface rejected rows and retain unique articles chronologically."""
    if not paths:
        raise ValueError("Cần ít nhất một dataset JSONL.")
    articles: dict[str, Article] = {}
    counts, missing, offsets, rejected = (Counter() for _ in range(4))
    files: dict[str, int] = {}
    for path in map(Path, paths):
        rows = 0
        with path.open("rb") as source:
            for line_number, line in enumerate(source, start=1):
                if not line.strip():
                    continue
                rows += 1
                try:
                    row = json.loads(line.decode("utf-8-sig"))
                    if not isinstance(row, dict):
                        raise ValueError("JSON không phải object")
                    missing.update(key for key in FIELDS if not _text(row, key).strip())
                    article, offset = _parse_article(row)
                except (ValueError, OverflowError) as exc:
                    reason = str(exc)
                    if isinstance(exc, (UnicodeDecodeError, json.JSONDecodeError)):
                        reason = type(exc).__name__
                    rejected[reason] += 1
                    LOG.warning("Bỏ dòng Silver %s:%d (%s)", path, line_number, reason)
                    continue
                offsets[offset] += 1
                prior = articles.get(article.article_id)
                if prior is not None:
                    counts["duplicate_id_rows"] += 1
                    LOG.warning(
                        "Trùng article_id ở %s:%d (%s)", path, line_number, article.article_id,
                    )
                    if prior.published_at <= article.published_at:
                        continue
                articles[article.article_id] = article
        files[str(path)] = rows
        counts["input_rows"] += rows
    ordered = sorted(articles.values(), key=lambda a: (a.published_at, a.article_id))
    first, last = (ordered[0], ordered[-1]) if ordered else (None, None)
    report = {
        "files": files,
        "input_rows": counts["input_rows"],
        "valid_articles": len(ordered),
        "duplicate_id_rows": counts["duplicate_id_rows"],
        "rejected_rows": sum(rejected.values()),
        "rejected_by_reason": dict(rejected),
        "missing_fields": {key: missing[key] for key in FIELDS},
        "by_source": dict(sorted(Counter(a.source for a in ordered).items())),
        "input_timezone_offsets": dict(offsets),
        "published_min_vn": first.published_at.astimezone(VN_TZ).isoformat() if first else None,
        "published_max_vn": last.published_at.astimezone(VN_TZ).isoformat() if last else None,
    }
    return ordered, report


def discover_model(root: Path) -> Path:
    model_root = root / "embedding_model"
    candidates = [
        root / "data" / "models" / "bkai_ft_v1_s44",   # = embedding_model/st_model cũ (configs/clustering.yaml)
        model_root / "st_model", model_root,
        *sorted(model_root.glob("**/modules.json")),
        *sorted((root / "models").glob("**/modules.json")),
    ]
    for candidate in candidates:
        directory = candidate.parent if candidate.name == "modules.json" else candidate
        if (directory / "modules.json").is_file() and (directory / "model.safetensors").is_file():
            return directory
    raise FileNotFoundError(
        "Không tìm thấy SentenceTransformer cục bộ. Chỉ định đường dẫn model đã giải nén."
    )


def _package_version(package: str) -> str | None:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return None


def inspect_model(model_path: Path) -> dict:
    model_path = Path(model_path)
    for name in ("modules.json", "model.safetensors", "config.json", "tokenizer_config.json"):
        if not (model_path / name).is_file():
            raise FileNotFoundError(f"Thiếu tệp cấu hình hoặc weights {model_path / name}")
    config = json.loads((model_path / "config.json").read_text(encoding="utf-8"))
    tokenizer = json.loads((model_path / "tokenizer_config.json").read_text(encoding="utf-8"))
    artifacts = {}
    for path in sorted(model_path.rglob("*")):
        if path.is_file() and path.suffix.lower() in MODEL_SUFFIXES:
            name = path.relative_to(model_path).as_posix()
            with path.open("rb") as stream:
                artifacts[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    provenance = {
        "files_sha256": artifacts,
        "preprocessing": PREPROCESS,
        "dependency_versions": {package: _package_version(package) for package in MODEL_PACKAGES},
    }
    readme = model_path / "README.md"
    preprocessing = model_path / "PREPROCESS.md"
    return {
        **provenance,
        "model_path": str(model_path),
        "readme": str(readme) if readme.is_file() else None,
        "preprocess_doc": str(preprocessing) if preprocessing.is_file() else None,
        "hidden_size": config.get("hidden_size"),
        "tokenizer_max_length": tokenizer.get("model_max_length"),
        "fingerprint": hashlib.sha256(json.dumps(provenance, sort_keys=True).encode()).hexdigest(),
    }


def _embedding_text(article: Article) -> str:
    return unicodedata.normalize("NFC", f"{article.title}. {article.sapo}")


def _valid_vectors(vectors: np.ndarray, rows: int) -> bool:
    return (
        vectors.shape == (rows, DIMENSION)
        and vectors.dtype == np.float32
        and bool(np.isfinite(vectors).all())
        and bool(np.allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=1e-4, rtol=0))
    )


class _Encoder:
    def __init__(self, path: Path, device: str, batch_size: int, max_tokens: int | None):
        import torch
        from sentence_transformers import SentenceTransformer

        self.torch = torch
        self.batch_size = batch_size
        self.auto = device == "auto"
        chosen = ("cuda" if torch.cuda.is_available() else "cpu") if self.auto else device
        try:
            self.model = SentenceTransformer(str(path), device=chosen, local_files_only=True)
        except RuntimeError as exc:
            if not (self.auto and chosen == "cuda" and self._cuda_error(exc)):
                raise
            LOG.warning("CUDA không tải được model; chuyển sang CPU (%s)", exc)
            torch.cuda.empty_cache()
            self.model = SentenceTransformer(str(path), device="cpu", local_files_only=True)
        observed_tokens = self.model.max_seq_length
        if observed_tokens != 256 or (max_tokens is not None and observed_tokens != max_tokens):
            raise ValueError(f"Cấu hình chuỗi không khớp checkpoint 256 token: {observed_tokens}")
        dimension = self.model.get_embedding_dimension()
        if dimension != DIMENSION:
            raise ValueError(f"Checkpoint phải xuất {DIMENSION} chiều, nhận được {dimension}.")
        LOG.info(
            "Đã tải SentenceTransformer trên %s (%d chiều, %d token)",
            self.model.device, dimension, observed_tokens,
        )

    def _cuda_error(self, exc: RuntimeError) -> bool:
        message = str(exc).lower()
        return isinstance(exc, self.torch.OutOfMemoryError) or any(
            marker in message for marker in ("cuda", "cudnn", "cublas", "gpu kernel")
        )

    def encode(self, texts: list[str]) -> np.ndarray:
        from pyvi import ViTokenizer

        tokens = [ViTokenizer.tokenize(text) for text in texts]
        while True:
            try:
                vectors = self.model.encode(
                    tokens, batch_size=self.batch_size, normalize_embeddings=True,
                    convert_to_numpy=True, show_progress_bar=False,
                )
                return np.asarray(vectors, dtype=np.float32)
            except RuntimeError as exc:
                if self.model.device.type != "cuda" or not self._cuda_error(exc):
                    raise
                oom = (
                    isinstance(exc, self.torch.OutOfMemoryError)
                    or "out of memory" in str(exc).lower()
                )
                if not (oom and self.batch_size > 1) and not self.auto:
                    raise
            # The caught exception and its CUDA tensors can be freed before retrying.
            self.torch.cuda.empty_cache()
            if oom and self.batch_size > 1:
                self.batch_size = max(1, self.batch_size // 2)
                LOG.warning("GPU đầy bộ nhớ; thử batch size %d", self.batch_size)
            else:
                LOG.warning("GPU không chạy được inference; chuyển sang CPU")
                self.model.to("cpu")


_CACHE_SCHEMA = """
CREATE TABLE IF NOT EXISTS model_versions (
    model_key TEXT PRIMARY KEY, metadata_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS embeddings (
    model_key TEXT NOT NULL, article_id TEXT NOT NULL, text_sha256 TEXT NOT NULL,
    vector BLOB NOT NULL, device TEXT NOT NULL,
    PRIMARY KEY (model_key, article_id, text_sha256),
    FOREIGN KEY (model_key) REFERENCES model_versions(model_key)
) WITHOUT ROWID;
"""


def build_embeddings(
    articles: list[Article], model_path: Path, cache_path: Path, *, batch_size: int = 32,
    device: str = "auto", build: bool = True, limit: int | None = None,
) -> tuple[np.ndarray, dict]:
    """Return float32 embeddings in input order and persist completed chunks."""
    if batch_size <= 0 or (limit is not None and limit <= 0):
        raise ValueError("batch_size và limit phải dương.")
    if device not in {"auto", "cuda", "cpu"}:
        raise ValueError("device phải là auto, cuda hoặc cpu.")
    articles = articles[:limit] if limit is not None else articles
    if not articles:
        raise ValueError("Dataset không có bài hợp lệ để tạo embedding.")
    started = time.perf_counter()
    model = inspect_model(model_path)
    key = model["fingerprint"]
    cache_path = Path(cache_path)
    if not build and not cache_path.is_file():
        raise FileNotFoundError(
            f"Chưa có embedding cache {cache_path}. Chạy build-embeddings trước."
        )
    if build:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
    mode = "rwc" if build else "ro"
    connection = sqlite3.connect(f"{cache_path.resolve().as_uri()}?mode={mode}", uri=True, timeout=30)
    vectors = np.empty((len(articles), DIMENSION), dtype=np.float32)
    devices: Counter = Counter()
    fingerprint = hashlib.sha256(key.encode())
    encoder = None
    encoded = 0
    with closing(connection) as db:
        if build:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(_CACHE_SCHEMA)
            with db:
                db.execute(
                    "INSERT OR IGNORE INTO model_versions VALUES (?, ?)", (key, json.dumps(model)),
                )
        for start in range(0, len(articles), 512):
            chunk = articles[start:start + 512]
            texts = [_embedding_text(article) for article in chunk]
            hashes = [hashlib.sha256(raw.encode()).hexdigest() for raw in texts]
            ids = [article.article_id for article in chunk]
            placeholders = ",".join("?" for _ in chunk)
            cached = {
                (article_id, text_sha): (vector, origin)
                for article_id, text_sha, vector, origin in db.execute(
                    f"SELECT article_id, text_sha256, vector, device FROM embeddings "
                    f"WHERE model_key = ? AND article_id IN ({placeholders})", (key, *ids),
                )
            }
            missing = []
            for i, item in enumerate(zip(ids, hashes, strict=True)):
                blob, origin = cached.get(item, (b"", ""))
                if len(blob) == DIMENSION * 4:
                    row = np.frombuffer(blob, dtype="<f4").reshape(1, -1)
                    if _valid_vectors(row, 1):
                        vectors[start + i] = row[0]
                        devices[origin] += 1
                        continue
                missing.append(i)
            if missing:
                if not build:
                    raise ValueError(
                        "Embedding cache thiếu hoặc không hợp lệ tại "
                        f"article_id={ids[missing[0]]}. Chạy build-embeddings trước."
                    )
                if encoder is None:
                    encoder = _Encoder(
                        Path(model_path), device, batch_size, model["tokenizer_max_length"],
                    )
                batch = encoder.encode([texts[i] for i in missing])
                if not _valid_vectors(batch, len(missing)):
                    raise ValueError(
                        "Model trả embedding sai kích thước, không hữu hạn hoặc chưa L2-normalize."
                    )
                origin = str(encoder.model.device)
                with db:
                    db.executemany("INSERT OR REPLACE INTO embeddings VALUES (?, ?, ?, ?, ?)", [
                        (key, ids[i], hashes[i], row.astype("<f4", copy=False).tobytes(), origin)
                        for i, row in zip(missing, batch, strict=True)
                    ])
                vectors[start + np.asarray(missing)] = batch
                encoded += len(missing)
                devices[origin] += len(missing)
                LOG.info("Embedding %d/%d bài (%d mới)", start + len(chunk), len(articles), encoded)
            for article_id, text_hash in zip(ids, hashes, strict=True):
                identity = json.dumps([article_id, text_hash], separators=(",", ":"))
                fingerprint.update(identity.encode())
    fingerprint.update(memoryview(vectors.astype("<f4", copy=False)).cast("B"))
    norms = np.linalg.norm(vectors, axis=1)
    return vectors, {
        "model": model,
        "fingerprint": fingerprint.hexdigest(),
        "shape": list(vectors.shape),
        "dtype": str(vectors.dtype),
        "norm_min": float(norms.min()),
        "norm_max": float(norms.max()),
        "encoded": encoded,
        "reused": len(articles) - encoded,
        "devices": dict(devices),
        "elapsed_s": round(time.perf_counter() - started, 3),
    }
