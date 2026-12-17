"""Chấm các run trên một tập cặp có nhãn (2 cùng SK, 1 liên quan, 0 khác) + thống kê cấu trúc.
Dùng: score_runs.py DB PAIRS_CSV RUN_ID [RUN_ID ...]"""
import sqlite3, sys
import numpy as np, pandas as pd
db, pairs_csv, runs = sys.argv[1], sys.argv[2], sys.argv[3:]
c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
pairs = pd.read_csv(pairs_csv)
def wilson(k, n, z=1.96):
    if n == 0: return (float("nan"),)*3
    p = k/n; d = 1+z*z/n; m = (p+z*z/(2*n))/d; h = z*np.sqrt(p*(1-p)/n+z*z/(4*n*n))/d
    return p, m-h, m+h
rows = []
for run in runs:
    h = pd.read_sql("select article_id,cycle,cluster_id,status from article_history where run_id=?", c, params=(run,))
    fin = h.sort_values("cycle").groupby("article_id").tail(1).set_index("article_id")
    art = pd.read_sql("select article_id,published_at from articles where dataset=(select dataset from runs where run_id=?)", c, params=(run,))
    a = fin[fin.status == "assigned"].join(art.set_index("article_id"))
    a["t"] = pd.to_datetime(a.published_at, format="ISO8601", utc=True)
    g = a.groupby("cluster_id").t.agg(["size", "min", "max"])
    multi = g[g["size"] >= 2]; dur = (multi["max"]-multi["min"]).dt.total_seconds()/86400
    cl = fin.cluster_id.where(fin.status == "assigned")
    ca = pairs.article_a.map(cl); cb = pairs.article_b.map(cl)
    known = pairs.article_a.isin(fin.index) & pairs.article_b.isin(fin.index)
    same = (ca == cb) & ca.notna()
    r = {"run": run, "clusters>=2": len(multi), "singleton": int((g["size"] == 1).sum()),
         "unassigned": int((fin.status != "assigned").sum()), "status": fin.status.value_counts().to_dict(),
         "max": int(g["size"].max()), "p90_size": float(multi["size"].quantile(.9)),
         "dur_med_d": round(float(dur.median()), 2), "share>7d": round(float((dur > 7).mean()), 3),
         "pairs_known": int(known.sum())}
    for lab in (2, 1, 0):
        m = known & (pairs.label == lab); k = int((same & m).sum()); n = int(m.sum())
        p, lo, hi = wilson(k, n); r[f"cocl_lab{lab}"] = f"{p:.2f} [{lo:.2f}-{hi:.2f}] ({k}/{n})"
    m = known & same; k = int((pairs.label[m] == 2).sum()); n = int(m.sum())
    p, lo, hi = wilson(k, n); r["prec2_coclustered"] = f"{p:.2f} [{lo:.2f}-{hi:.2f}] ({k}/{n})"
    rec = (same & known & (pairs.label == 2)).sum()/max(1, (known & (pairs.label == 2)).sum())
    fm = (same & known & (pairs.label == 0)).sum()/max(1, (known & (pairs.label == 0)).sum())
    r["J=rec2-fm0"] = round(float(rec-fm), 3)
    rows.append(r)
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 30); pd.set_option("display.max_colwidth", 60)
df = pd.DataFrame(rows).set_index("run")
print(df.drop(columns=["status"]).T.to_string())
print(df["status"].to_string())
