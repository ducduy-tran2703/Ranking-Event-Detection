"""Chỉnh ngưỡng luật nâng hạng trên NGÀY CHỌN, đo trên NGÀY ĐO, so với các baseline bắt buộc (giai đoạn 4).

    .venv/Scripts/python.exe -X utf8 experiments/news_event_streaming/scripts/score_promotion.py \
        --db outputs/news_event_streaming/thang12/replay_thang12.sqlite --run t12-old-p0-T83 \
        --dataset data/backfill/window_2026-11-28_2026-12-09.jsonl \
        --tune data/test_sets/thang12_0512 --measure data/test_sets/thang12_0612 --out docs/ket-qua-thu-nghiem/nang_hang

Quy ước (đăng ký trước, docs/nghien-cuu-danh-gia-gom-cum.md mục 3):
- Mốc t: mỗi giờ từ 07:00 ngày D đến 06:00 ngày D+1 (giờ VN, 24 mốc). Thành viên sự kiện tại t = ảnh chụp phân cụm của
  lần phát lại sau chu kỳ cuối cùng có giờ ≤ t (không dùng phân cụm cuối luồng).
- Mức nền theo giờ trong ngày: bài của dataset TRƯỚC ngày chọn (không nhìn ngày chọn/ngày đo).
- Lợi ích của cụm vàng = mức đáng đưa tin 0/1/2 (cụm ≥ 2 bài); "pool" của NDCG tại t = cụm vàng có bài trong 24 giờ trước t.
- Lưới ngưỡng dựng từ phân vị điểm/vận tốc của ứng viên NGÀY CHỌN; chọn theo NDCG@k trung bình (hoà → P@k, rồi báo động
  giả thấp hơn, rồi ngưỡng chặt hơn). Ngày đo không được nhìn khi chọn.
- Mọi cụm đều là ứng viên (`min_so_bai` = 1); baseline: promotion_eval.baselines. CI 95%: bootstrap khối vòng tròn 3 giờ.
- Bỏ `--measure` = CHỈ chỉnh ngưỡng (ngày đo chưa duyệt xong): không đọc ngày đo, chỉ ghi chinh_nguong_/nguong_<run>.
"""
from __future__ import annotations

import argparse
import itertools
import json
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from eventrank.evaluation import promotion_eval as PE
from eventrank.evaluation import streaming_eval as SE
from eventrank.evaluation import testset_review as TR
from eventrank.trending import score as TS
from eventrank.trending.promote import Rule

METRICS = ("ndcg_at_k", "p_at_k", "p2_at_k", "false_alarm")


def day_of(folder: Path, articles: dict) -> datetime:
    days = {datetime.fromisoformat(str(a["published_at"])).astimezone(TS.VN).date() for a in articles.values()}
    if len(days) != 1:
        raise SystemExit(f"{folder}: bộ test phải gồm bài của đúng một ngày, thấy {sorted(days)}")
    return datetime.combine(days.pop(), datetime.min.time(), TS.VN)


def gold_of(folder: Path) -> dict:
    st = TR.load(folder)
    if not st.rates_newsworthy:
        raise SystemExit(f"{folder}: labels.csv chưa có cột newsworthy (mức đáng đưa tin)")
    gold = {a: c for a, c in st.assign.items() if st.status.get(a) != "x"}
    ts = {a: datetime.fromisoformat(str(st.articles[a]["published_at"])) for a in gold}
    first, last = {}, {}
    for a, c in gold.items():
        first[c] = min(first.get(c, ts[a]), ts[a])
        last[c] = max(last.get(c, ts[a]), ts[a])
    which = "người duyệt" if (folder / TR.REVIEWED).is_file() else "Claude đề xuất (chưa duyệt)"
    return {"day": day_of(folder, st.articles), "gold": gold, "first": first, "last": last, "nhan": which,
            "gain": {c: int(v) for c, v in st.newsworthy.items() if v in ("0", "1", "2")}}


def hours_of(day: datetime) -> list[datetime]:
    return [day + timedelta(hours=7 + h) for h in range(24)]


def snapshots(tl: SE.Timeline, cycle_at: dict[int, datetime], times: list[datetime]) -> list[tuple[datetime, dict]]:
    cycles = sorted(cycle_at, key=lambda c: (cycle_at[c], c))
    out = []
    for t in times:
        done = [c for c in cycles if cycle_at[c] <= t]
        if not done:
            raise SystemExit(f"chưa có chu kỳ nào trước {t} trong lần phát lại")
        out.append((t, SE.assignment_at(tl, done[-1])))
    return out


def pool_of(g: dict, times: list[datetime]) -> dict[datetime, set[str]]:
    return {t: {c for c in g["gain"] if g["first"][c] <= t and g["last"][c] > t - timedelta(hours=24)} for t in times}


def evaluate(snaps, meta, cfg, b, rule, g, k) -> tuple[dict, dict]:
    ranks, ev2gold = PE.streaming_rankings(snaps, meta, cfg, b, rule, g["gold"])
    pool = pool_of(g, [t for t, _ in snaps])
    per = {n: PE.surfacing(r, ev2gold, g["gain"], pool, k) for n, r in ranks.items()}
    lat = {n: {lv: PE.latency(r, ev2gold, g["gain"], g["first"], k, lv) for lv in (1, 2)} for n, r in ranks.items()}
    return per, lat


def mean_of(rows: list[dict], m: str) -> float:
    xs = [r[m] for r in rows if r[m] is not None]
    return float(np.mean(xs)) if xs else float("nan")


def grid(snaps, meta, cfg, b) -> list[Rule]:
    scores, vels = [], []
    for t, assign in snaps:
        idx = TS.EventIndex([{"event_id": e, "ts": meta[a]["ts"], "source": meta[a]["source"], "title": meta[a]["title"]}
                             for a, e in assign.items() if meta[a]["ts"] <= t.timestamp()])
        for r in TS.score_at(idx, t, cfg, b):
            scores.append(r["score"])
            vels.append(r["van_toc"])
    ups = sorted({round(float(np.percentile(scores, q)), 4) for q in (90, 95, 98, 99)})
    bursts = sorted({0.0, *(round(float(np.percentile(vels, q)), 4) for q in (50, 75, 90))})
    out = []
    for ms, bm, up, frac, quiet in itertools.product((1.5, 2.0, 2.5, 3.0), bursts, ups, (0.25, 0.5), (3.0, 6.0, 12.0)):
        out.append(Rule(min_sources_eff=ms, burst_min=bm, score_up=up, score_down=round(up * frac, 4), quiet_hours=quiet))
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", type=Path, required=True)
    ap.add_argument("--run", required=True)
    ap.add_argument("--dataset", type=Path, required=True)
    ap.add_argument("--tune", type=Path, required=True)
    ap.add_argument("--measure", type=Path, default=None, help="bỏ trống = chỉ chỉnh ngưỡng trên ngày chọn")
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)

    meta = {}
    with open(a.dataset, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            meta[r["article_id"]] = {"ts": datetime.fromisoformat(r["published_at"]).timestamp(), "source": r["source"],
                                     "title": r.get("title", "")}
    tune = gold_of(a.tune)
    meas = gold_of(a.measure) if a.measure else None
    if meas and not tune["day"] < meas["day"]:
        raise SystemExit("ngày chọn phải trước ngày đo")
    con = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    tl = SE.timelines(con.execute("select article_id, cycle, cluster_id, status from article_history where run_id = ?",
                                  (a.run,)))
    cycle_at = {c: datetime.fromisoformat(at) for c, at in con.execute("select cycle, at from cycles where run_id = ?",
                                                                        (a.run,))}
    if not tl:
        raise SystemExit(f"không có lần chạy {a.run} trong {a.db}")
    warm = [m["ts"] for m in meta.values() if m["ts"] < tune["day"].timestamp()]
    b = TS.hourly_baseline(warm, datetime.fromtimestamp(min(warm), TS.VN), tune["day"])
    cfg = {**TS.load_config(), "min_so_bai": 1}

    s_tune = snapshots(tl, cycle_at, hours_of(tune["day"]))
    rules = grid(s_tune, meta, cfg, b)
    print(f"Ngày chọn {tune['day']:%d/%m} ({tune['nhan']}): {len(rules)} bộ ngưỡng, lần phát lại {a.run}", flush=True)
    rows = []
    for i, rule in enumerate(rules, 1):
        per, _ = evaluate(s_tune, meta, cfg, b, rule, tune, a.k)
        rows.append({**rule.__dict__, **{m: mean_of(per["luat_nang_hang"], m) for m in METRICS}})
        if i % 50 == 0:
            print(f"  {i}/{len(rules)}", flush=True)
    tuning = pd.DataFrame(rows).sort_values(
        ["ndcg_at_k", "p_at_k", "false_alarm", "min_sources_eff", "score_up", "burst_min", "quiet_hours"],
        ascending=[False, False, True, False, False, False, True], na_position="last")
    best = Rule(**{k: float(tuning.iloc[0][k]) for k in Rule.__dataclass_fields__})
    print(f"Chọn: {best}", flush=True)
    a.out.mkdir(parents=True, exist_ok=True)
    tuning.to_csv(a.out / f"chinh_nguong_{a.run}.csv", index=False, encoding="utf-8-sig")
    (a.out / f"nguong_{a.run}.json").write_text(json.dumps(
        {"run": a.run, "ngay_chon": f"{tune['day']:%Y-%m-%d}", "nhan_ngay_chon": tune["nhan"], "rule": best.__dict__,
         "k": a.k, **{m: round(float(tuning.iloc[0][m]), 4) for m in METRICS}}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    if meas is None:
        print(f"Chỉ chỉnh ngưỡng (không có --measure) → {a.out}")
        return

    s_meas = snapshots(tl, cycle_at, hours_of(meas["day"]))
    per, lat = evaluate(s_meas, meta, cfg, b, best, meas, a.k)
    ref = per["luat_nang_hang"]
    out = []
    for name, series_ in per.items():
        row = {"he_thong": name, "ngay_do": f"{meas['day']:%d/%m}", "nhan": meas["nhan"], "k": a.k,
               "so_gio": sum(r["n"] > 0 for r in series_)}
        for m in METRICS:
            vals = [np.nan if r[m] is None else r[m] for r in series_]
            mean, lo, hi = PE.paired_block_bootstrap(vals, np.zeros(len(vals)))
            row[m] = round(mean, 3)
            row[f"{m}_ci95"] = f"[{lo:.3f}; {hi:.3f}]"
            if name != "luat_nang_hang":
                d, dlo, dhi = PE.paired_block_bootstrap([np.nan if r[m] is None else r[m] for r in ref], vals)
                row[f"luat_tru_{m}"] = f"{d:+.3f} [{dlo:+.3f}; {dhi:+.3f}]"
        for lv in (1, 2):
            L = lat[name][lv]
            row[f"len_top_muc{lv}"] = f"{L['n_surfaced']}/{L['n']}"
            row[f"do_tre_trung_vi_muc{lv}_gio"] = None if L["median"] is None else round(L["median"], 2)
        out.append(row)
    res = pd.DataFrame(out)
    res.to_csv(a.out / f"do_{a.run}.csv", index=False, encoding="utf-8-sig")
    cols = ["he_thong", "so_gio", "ndcg_at_k", "ndcg_at_k_ci95", "p_at_k", "false_alarm", "len_top_muc2",
            "do_tre_trung_vi_muc2_gio"]
    print(res[cols].to_string(index=False))
    print(f"→ {a.out}")


if __name__ == "__main__":
    main()
