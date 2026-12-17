"""Lưới phần B trên bộ tháng 12: 5 phương pháp (P0–P4) × 2 mô hình, mức ngưỡng KHÔNG chỉnh trên tháng 12.

    .venv/Scripts/python.exe -X utf8 experiments/news_event_streaming/scripts/run_grid_thang12.py \
        --dataset data/backfill/window_2026-11-28_2026-12-08.jsonl --init-before 2026-12-05

Mức của mỗi (mô hình, phương pháp):
- quy trình A: mức chung cũ L84 / mới L78 (như phần A); P0 cũ = 0,83 (đang triển khai);
- quy trình B: mức J cao nhất trên tập chọn chon_340 (docs/ket-qua-thu-nghiem/luoi_nguong_tap_chon.csv, hoà → mức chặt hơn).
INIT = mọi bài trước `--init-before` (giờ VN) trong một lô, phần còn lại phát lại theo chu kỳ của cấu hình (1 giờ), để ngày
đo 06/12 nằm trọn trong phần phát lại. Lần chạy đã có trong DB (cùng run_id) thì bỏ qua → chạy lại để làm tiếp.

`--cadence 5 15 30`: thêm lưới nhịp chu kỳ (phút) cho mô hình cũ và các phương pháp `--cadence-methods` (mặc định P0, P3 —
cặp quyết định), cùng mức như trên, run_id thêm đuôi `-c<phút>`; nhịp 60 phút là lần chạy gốc.
Mỗi lần chạy ghi `res_<run_id>.json`: mã thoát, đỉnh RAM (MB, cây tiến trình — cần psutil:
`uv run --group embed --with psutil python ...`, thiếu thì null), thời gian chạy tường.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from experiments.news_event_streaming.resources import run_measured

HERE = ROOT / "experiments/news_event_streaming"
OUT = ROOT / "outputs/news_event_streaming/thang12"
GRID = ROOT / "docs/ket-qua-thu-nghiem/luoi_nguong_tap_chon.csv"
FILES = {"p1": "p1_ustory", "p2": "p2_newslens", "p3": "p3_dbstream", "p4": "p4_cambi"}
LABEL = {"P1 USTORY": "p1", "P2 NewsLens": "p2", "P3 DBSTREAM": "p3", "P4 Cambi": "p4", "P0 Agglo-48h (dev)": "p0"}
MODELS = {"cu": ("old", ROOT / "data/models/bkai_ft_v1_s44", HERE / "configs/oldmodel_v4"),
          "moi": ("new", ROOT / "outputs/news_event_streaming/models/tuananh_st", HERE / "configs/tuananh_v2")}
VN = ZoneInfo("Asia/Ho_Chi_Minh")


def specs(cadences: tuple[int, ...] = (), cadence_methods: tuple[str, ...] = ("p0", "p3")) -> list[tuple[str, str, str, str, int]]:
    """(run_id, mô hình, phương pháp, mức, nhịp phút) — mức dạng L84 (P1–P4) hoặc T83 (P0, ngưỡng trực tiếp)."""
    grid = pd.read_csv(GRID)
    best = grid.sort_values(["J", "muc"], ascending=[False, False]).groupby(["mo_hinh", "phuong_phap"]).head(1)
    chosen = {(r.mo_hinh, LABEL[r.phuong_phap]): r.muc for r in best.itertuples() if r.mo_hinh in MODELS}
    out = []
    for model, (short, _, _) in MODELS.items():
        for m in ("p0", "p1", "p2", "p3", "p4"):
            levels = {"T83" if model == "cu" else None} if m == "p0" else {"L84" if model == "cu" else "L78"}
            levels |= {chosen.get((model, m))}
            out += [(f"t12-{short}-{m}-{lv}", model, m, lv, 60) for lv in sorted(x for x in levels if x)]
    extra = [(f"{rid}-c{c}", model, m, lv, c) for c in cadences if c != 60
             for rid, model, m, lv, _ in list(out) if model == "cu" and m in cadence_methods]
    return out + extra


def init_size(dataset: Path, before: datetime) -> int:
    n = 0
    with open(dataset, encoding="utf-8") as f:
        for line in f:
            t = datetime.fromisoformat(json.loads(line)["published_at"])
            n += (t if t.tzinfo else t.replace(tzinfo=VN)) < before
    return n


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dataset", type=Path, required=True)
    ap.add_argument("--init-before", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--cadence", type=int, nargs="*", default=[], help="nhịp chu kỳ thêm, phút (vd 5 15 30)")
    ap.add_argument("--cadence-methods", nargs="*", default=["p0", "p3"])
    a = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    db = OUT / "replay_thang12.sqlite"
    done = set()
    if db.is_file():
        done = {r for (r,) in sqlite3.connect(db).execute("select run_id from runs")}
    init = init_size(a.dataset, datetime.fromisoformat(a.init_before).replace(tzinfo=VN))
    todo = [s for s in specs(tuple(a.cadence), tuple(a.cadence_methods)) if s[0] not in done]
    print(f"INIT {init} bài (trước {a.init_before}); {len(todo)} lần chạy cần làm, {len(done)} đã có")
    for run_id, model, m, lv, cadence in todo:
        short, model_path, cfg_dir = MODELS[model]
        if m == "p0":
            extra = ["--config", str(HERE / "configs/p0_agglo_window.yaml"), "--set", f"threshold=0.{lv[1:]}"]
        else:
            extra = ["--config", str(cfg_dir / f"{FILES[m]}_{lv}.yaml")]
        cmd = [sys.executable, "-W", "ignore", "-X", "utf8", "-m", "experiments.news_event_streaming", "run", "--method", m,
               "--run-id", run_id, *extra, "--init-size", str(init), "--dataset", str(a.dataset), "--model", str(model_path),
               "--cache", str(OUT / f"emb_{short}.sqlite3"), "--db", str(db)]
        if cadence != 60:
            cmd += ["--set", f"cycle_hours={cadence / 60:.6g}"]
        print(f"=== {run_id} {datetime.now(VN):%H:%M:%S}", flush=True)
        if a.dry_run:
            print(" ".join(cmd))
            continue
        started = time.perf_counter()
        code, peak = run_measured(cmd, ROOT, OUT / f"run_{run_id}.log")
        wall = round(time.perf_counter() - started, 1)
        (OUT / f"res_{run_id}.json").write_text(json.dumps(
            {"run_id": run_id, "exit": code, "peak_ram_mb": peak, "wall_s": wall, "cadence_min": cadence}), encoding="utf-8")
        print(f"exit={code} RAM={peak} MB {wall} s {datetime.now(VN):%H:%M:%S}", flush=True)


if __name__ == "__main__":
    main()
