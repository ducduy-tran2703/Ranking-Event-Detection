"""Cluster/export_window.py: gom clean_silver trong một cửa sổ giờ VN thành một JSONL cho khung phát lại."""
import importlib.util
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

SCRIPT = Path(__file__).resolve().parents[2] / "Cluster/export_window.py"
VN = ZoneInfo("Asia/Ho_Chi_Minh")


def _load():
    spec = importlib.util.spec_from_file_location("export_window", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write(d: Path, source: str, aid: str, t: str):
    (d / source).mkdir(parents=True, exist_ok=True)
    (d / source / f"{aid}.json").write_text(json.dumps({"article_id": aid, "source": source, "published_at": t}),
                                            encoding="utf-8")


def test_ten_bao_viet_thuong_trong_cua_so_va_khong_trung(tmp_path):
    _write(tmp_path, "QDND", "a1", "2026-12-06T08:00:00+07:00")           # crawler ghi tên báo viết hoa
    _write(tmp_path, "tuoitre", "a2", "2026-12-05T23:59:00+07:00")
    _write(tmp_path, "tuoitre", "a3", "2026-12-07T00:00:00+07:00")        # ngoài cửa sổ (cận trên loại trừ)
    rows = _load().collect(tmp_path, datetime(2026, 12, 6, tzinfo=VN), datetime(2026, 12, 7, tzinfo=VN))
    assert [(r["article_id"], r["source"]) for r in rows] == [("a1", "qdnd")]
