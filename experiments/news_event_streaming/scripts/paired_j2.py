"""Bootstrap ghép cặp: J(run A) - J(run B) trên cùng tập cặp. Dùng: paired_j2.py PAIRS DB_A RUN_A DB_B RUN_B [...lặp bộ 4]"""
import sqlite3, sys, numpy as np, pandas as pd
pairs = pd.read_csv(sys.argv[1]); pairs = pairs.rename(columns={"a": "article_a", "b": "article_b"})
def same(db, run):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    h = pd.read_sql("select article_id,cycle,cluster_id,status from article_history where run_id=?", c, params=(run,))
    fin = h.sort_values("cycle").groupby("article_id").tail(1).set_index("article_id")
    cl = fin.cluster_id.where(fin.status == "assigned")
    ca, cb = pairs.article_a.map(cl), pairs.article_b.map(cl)
    return ((ca == cb) & ca.notna()).values.astype(float), (pairs.article_a.isin(fin.index) & pairs.article_b.isin(fin.index)).values
rng = np.random.default_rng(11); a = sys.argv[2:]
for k in range(0, len(a), 4):
    sa, ka = same(a[k], a[k+1]); sb, kb = same(a[k+2], a[k+3]); m = ka & kb
    y = pairs.label.values[m]; x1, x2 = sa[m], sb[m]
    st = lambda s, yy: (s[yy == 2].mean(), s[yy == 0].mean())
    r1, f1 = st(x1, y); r2, f2 = st(x2, y); ds = []
    for _ in range(4000):
        i = rng.integers(0, len(y), len(y)); p1, q1 = st(x1[i], y[i]); p2, q2 = st(x2[i], y[i]); ds.append((p1-q1)-(p2-q2))
    lo, hi = np.percentile(ds, [2.5, 97.5])
    print(f"{a[k+1]:15s} rec2={r1:.2f} fm0={f1:.2f} J={r1-f1:.3f} | {a[k+3]:11s} rec2={r2:.2f} fm0={f2:.2f} J={r2-f2:.3f} | diff={r1-f1-(r2-f2):+.3f} [{lo:+.3f},{hi:+.3f}] n={len(y)}")
