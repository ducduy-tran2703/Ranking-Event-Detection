"""Cluster/prepare_testsets.py: dựng thư mục tập test cho app duyệt từ dữ liệu nguồn."""
import csv
import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "Cluster/prepare_testsets.py"


def _load():
    spec = importlib.util.spec_from_file_location("prepare_testsets", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_gold_1415_cot_confidence_thap_thanh_status_u_va_cum_x_bi_loai(tmp_path, monkeypatch):
    # Đúng định dạng file thật trên R2 gold_clusters_NguyenDinhHieu/v1/gold_clusters_v2.csv: không có cột `unsure`,
    # độ chắc nằm ở cột `confidence` ("cao" / "thấp", bỏ trống với bài loại `x`).
    src = tmp_path / "data/gold_clusters/v1"
    src.mkdir(parents=True)
    with open(src / "articles.jsonl", "w", encoding="utf-8") as f:
        f.writelines(json.dumps({"id": a, "title": a, "t": "2026-09-14T08:00:00+07:00", "source": "tuoitre"}) + "\n"
                     for a in ("a1", "a2", "a3"))
    with open(src / "gold_clusters_v2.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, ["cluster_id", "cluster_name", "confidence", "cluster_size", "article_id"])
        w.writeheader()
        w.writerow({"cluster_id": "E0001", "cluster_name": "n", "confidence": "cao", "cluster_size": 1, "article_id": "a1"})
        w.writerow({"cluster_id": "E0002", "cluster_name": "n", "confidence": "thấp", "cluster_size": 1, "article_id": "a2"})
        w.writerow({"cluster_id": "x", "cluster_name": "", "confidence": "", "cluster_size": "", "article_id": "a3"})
    mod = _load()
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    monkeypatch.setattr(mod, "OUT", tmp_path / "data/test_sets")

    out = mod.gold_1415()

    with open(out / "labels.csv", encoding="utf-8-sig") as f:
        rows = {r["article_id"]: r for r in csv.DictReader(f)}
    assert {a: r["status"] for a, r in rows.items()} == {"a1": "", "a2": "u", "a3": "x"}
    assert rows["a2"]["cluster_id"] == "E0002" and rows["a3"]["cluster_id"].startswith("x-")
