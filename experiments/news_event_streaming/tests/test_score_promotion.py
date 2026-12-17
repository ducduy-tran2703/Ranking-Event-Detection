"""Chạy thử đầu-cuối scripts/score_promotion.py trên dữ liệu tổng hợp: chỉnh trên ngày chọn, đo trên ngày đo."""
import csv
import importlib.util
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/score_promotion.py"
SOURCES = ["vnexpress", "tuoitre", "nhandan", "qdnd", "thanhnien"]


def _load():
    spec = importlib.util.spec_from_file_location("score_promotion", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _day(tmp, day: str, dataset: list, history: list, cycle_of):
    """Một ngày: sự kiện lớn (5 báo, mức 2), cụm 2 bài cùng báo (mức 0), 6 bài lẻ."""
    d0 = datetime.fromisoformat(f"{day}T00:00:00+07:00")
    arts, labels = [], []
    for i, s in enumerate(SOURCES):
        arts.append((f"{day}-big-{i}", d0 + timedelta(hours=9, minutes=20 * i), s, f"big-{day}", "2"))
    for i in range(2):
        arts.append((f"{day}-routine-{i}", d0 + timedelta(hours=14 + i), "vnexpress", f"routine-{day}", "0"))
    for i in range(6):
        arts.append((f"{day}-single-{i}", d0 + timedelta(hours=8 + 2 * i), SOURCES[i % 5], f"single-{day}-{i}", ""))
    folder = tmp / f"ts_{day}"
    folder.mkdir()
    with open(folder / "articles.jsonl", "w", encoding="utf-8") as f:
        for aid, t, s, _, _ in arts:
            f.write(json.dumps({"article_id": aid, "published_at": t.isoformat(), "source": s, "title": aid}) + "\n")
    with open(folder / "labels.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, ["article_id", "cluster_id", "status", "newsworthy"])
        w.writeheader()
        for aid, _, _, cid, nw in arts:
            labels.append(cid)
            w.writerow({"article_id": aid, "cluster_id": cid, "status": "", "newsworthy": nw})
    for aid, t, s, cid, _ in arts:
        dataset.append({"article_id": aid, "published_at": t.isoformat(), "source": s, "title": aid})
        history.append((aid, cycle_of(t), f"p-{cid}", "assigned"))
    return folder


def _replay(tmp_path):
    """Lần phát lại tổng hợp 'r' (04/12 khởi động, 05/12 ngày chọn, 06/12 ngày đo) → (db, dataset, tune, meas)."""
    start = datetime.fromisoformat("2026-12-04T00:00:00+07:00")
    cycles = [start + timedelta(hours=h) for h in range(80)]

    def cycle_of(t):
        return next(i for i, c in enumerate(cycles) if c >= t)

    dataset, history = [], []
    for h in range(0, 24, 3):                                   # ngày khởi động 04/12 → mức nền
        t = start + timedelta(hours=h, minutes=10)
        dataset.append({"article_id": f"w{h}", "published_at": t.isoformat(), "source": "nhandan", "title": f"w{h}"})
        history.append((f"w{h}", cycle_of(t), f"p-w{h}", "assigned"))
    tune = _day(tmp_path, "2026-12-05", dataset, history, cycle_of)
    meas = _day(tmp_path, "2026-12-06", dataset, history, cycle_of)
    with open(tmp_path / "ds.jsonl", "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r) + "\n" for r in dataset)
    db = tmp_path / "replay.sqlite"
    con = sqlite3.connect(db)
    con.execute("create table article_history (run_id, article_id, cycle, cluster_id, status)")
    con.execute("create table cycles (run_id, cycle, at)")
    con.executemany("insert into article_history values ('r', ?, ?, ?, ?)", history)
    con.executemany("insert into cycles values ('r', ?, ?)", [(i, c.isoformat()) for i, c in enumerate(cycles)])
    con.commit()
    con.close()
    return db, tmp_path / "ds.jsonl", tune, meas


def test_chi_chinh_nguong_khi_khong_co_ngay_do(tmp_path):
    # Ngày đo chưa được người duyệt: chỉ chọn ngưỡng trên ngày chọn, không đọc và không chấm ngày đo.
    db, ds, tune, meas = _replay(tmp_path)
    (meas / "labels.csv").unlink()                              # ngày đo không được đụng tới
    out = tmp_path / "out"
    _load().main(["--db", str(db), "--run", "r", "--dataset", str(ds), "--tune", str(tune), "--k", "3",
                  "--out", str(out)])

    chosen = json.loads((out / "nguong_r.json").read_text(encoding="utf-8"))
    assert chosen["ngay_chon"] == "2026-12-05" and chosen["rule"]["score_down"] < chosen["rule"]["score_up"]
    assert (out / "chinh_nguong_r.csv").is_file()
    assert not (out / "do_r.csv").exists()


def test_chinh_tren_ngay_chon_do_tren_ngay_do_va_so_voi_baseline(tmp_path):
    db, ds, tune, meas = _replay(tmp_path)
    out = tmp_path / "out"
    _load().main(["--db", str(db), "--run", "r", "--dataset", str(ds), "--tune", str(tune),
                  "--measure", str(meas), "--k", "3", "--out", str(out)])

    chosen = json.loads((out / "nguong_r.json").read_text(encoding="utf-8"))
    assert chosen["ngay_chon"] == "2026-12-05" and chosen["rule"]["score_down"] < chosen["rule"]["score_up"]
    res = pd.read_csv(out / "do_r.csv").set_index("he_thong")
    assert set(res.index) == {"luat_nang_hang", "min2_bai", "min5_bai", "min2_bao", "tang_nhanh_nhat", "t2_topk"}
    assert res.loc["luat_nang_hang", "len_top_muc2"] == "1/1"      # sự kiện lớn ngày đo được đưa lên top-k
    assert res.loc["luat_nang_hang", "ndcg_at_k"] > 0
    assert "luat_tru_ndcg_at_k" in res.columns and pd.isna(res.loc["luat_nang_hang", "luat_tru_ndcg_at_k"])
