"""Chấm các lần phát lại trên MỘT bộ test gán nhãn theo cụm (phần B, giai đoạn 4).

    .venv/Scripts/python.exe -X utf8 experiments/news_event_streaming/scripts/score_testset.py \
        --db outputs/news_event_streaming/thang12/replay_thang12.sqlite --testset data/test_sets/thang12_0612 \
        --baseline t12-old-p0-T83 --out docs/ket-qua-thu-nghiem/thang12_bcubed.csv

Nhãn: labels_reviewed.csv nếu có (người đã duyệt), không thì labels.csv (đề xuất) — cột `nhan` của kết quả ghi rõ dùng bản
nào. Bài "x" (tổng hợp nhiều tin) bị bỏ khỏi phần chấm. Mọi lần chạy được chấm trên CÙNG tập bài (giao của các lần chạy) và
CÙNG trọng số bootstrap, nên chênh lệch so với `--baseline` là ghép cặp. Số đo: eventrank.evaluation.streaming_eval;
đỉnh RAM và thời gian tường đọc từ res_<run>.json cạnh DB (run_grid_thang12.py ghi).
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from eventrank.evaluation import streaming_eval as SE
from eventrank.evaluation import testset_review as TR


def load_run(con: sqlite3.Connection, run: str) -> tuple[SE.Timeline, list[dict], dict[int, datetime]]:
    rows = con.execute("select article_id, cycle, cluster_id, status from article_history where run_id = ?", (run,))
    cyc = [dict(zip(("cycle", "kind", "at", "elapsed_seconds"), r, strict=True)) for r in
           con.execute("select cycle, kind, at, elapsed_seconds from cycles where run_id = ? order by cycle", (run,))]
    return SE.timelines(rows), cyc, {c["cycle"]: datetime.fromisoformat(c["at"]) for c in cyc}


def resources(folder: Path, run: str) -> dict:
    """Đỉnh RAM và thời gian tường từ res_<run>.json do run_grid_thang12.py ghi (thiếu thì để trống)."""
    f = folder / f"res_{run}.json"
    r = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    return {"dinh_ram_mb": r.get("peak_ram_mb"), "giay_tuong": r.get("wall_s")}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", type=Path, required=True)
    ap.add_argument("--testset", type=Path, required=True)
    ap.add_argument("--runs", nargs="*", help="mặc định: mọi lần chạy trong DB")
    ap.add_argument("--baseline", help="run_id để so ghép cặp (thường là P0)")
    ap.add_argument("--n-boot", type=int, default=2000)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)

    state = TR.load(a.testset)
    which = "đã duyệt" if (a.testset / TR.REVIEWED).is_file() else "đề xuất (chưa duyệt)"
    gold = {aid: cid for aid, cid in state.assign.items() if state.status.get(aid) != "x"}
    published = {aid: datetime.fromisoformat(str(x["published_at"])) for aid, x in state.articles.items()}
    source = {aid: x["source"] for aid, x in state.articles.items()}

    con = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    runs = a.runs or [r for (r,) in con.execute("select run_id from runs where status = 'complete' order by run_id")]
    loaded = {r: load_run(con, r) for r in runs}
    ids = sorted(set(gold).intersection(*(tl.keys() for tl, _, _ in loaded.values())))
    if not ids:
        sys.exit("Không có bài nào của bộ test nằm trong các lần chạy (sai --db/--testset?)")
    print(f"Bộ test {a.testset.name} ({which}): {len(gold)} bài được chấm, {len(ids)} bài có trong mọi lần chạy")

    results, rows = {}, []
    for run, (tl, cyc, at) in loaded.items():
        pred = SE.final_assignment(tl)
        res = SE.score(pred, gold, ids, a.n_boot, seed=0)
        results[run] = res
        ch_all, ch_test = SE.churn(tl), SE.churn({k: tl[k] for k in ids})
        lat = SE.detection_latency({k: tl[k] for k in ids}, {k: gold[k] for k in ids}, published, source, at)
        rt = SE.runtime(cyc)
        aa = SE.ami_ari(pred, gold, ids)
        rows.append({"run": run, "nhan": which, "n_bai": res["n"], "precision": round(res["precision"], 3),
                     "recall": round(res["recall"], 3), "f1": round(res["f1"], 3),
                     "f1_ci95": f"[{res['ci'][0]:.3f}; {res['ci'][1]:.3f}]",
                     "ami_phu_khong_ci": round(aa["ami"], 3), "ari_phu_khong_ci": round(aa["ari"], 3),
                     "so_cum_du_doan": len({pred.get(k, f"s-{k}") for k in ids}),
                     "doi_su_kien_bo_test": ch_test["n_moves"], "doi_su_kien_ca_luong": ch_all["n_moves"],
                     "phat_hien": f"{lat['n_detected']}/{lat['n']}",
                     "do_tre_trung_vi_gio": None if lat["median"] is None else round(lat["median"], 2),
                     "do_tre_p90_gio": None if lat["p90"] is None else round(lat["p90"], 2),
                     "giay_moi_chu_ky_trung_vi": None if rt["median_s"] is None else round(rt["median_s"], 3),
                     "giay_moi_chu_ky_p95": None if rt["p95_s"] is None else round(rt["p95_s"], 3),
                     "tong_giay_phat_lai": round(rt["total_s"], 1), **resources(a.db.parent, run)})
    df = pd.DataFrame(rows)
    if a.baseline:
        diffs = [SE.paired(results[r], results[a.baseline]) if r != a.baseline else (0.0, 0.0, 0.0) for r in df.run]
        df["f1_tru_baseline"] = [round(d, 3) for d, _, _ in diffs]
        df["chenh_ci95"] = [f"[{lo:+.3f}; {hi:+.3f}]" for _, lo, hi in diffs]
        df["baseline"] = a.baseline
    print(df.drop(columns=["nhan"]).to_string(index=False))
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(a.out, index=False, encoding="utf-8-sig")
        (a.out.with_suffix(".json")).write_text(json.dumps({"testset": str(a.testset), "nhan": which, "ids": len(ids)},
                                                           ensure_ascii=False), encoding="utf-8")
        print(f"→ {a.out}")


if __name__ == "__main__":
    main()
