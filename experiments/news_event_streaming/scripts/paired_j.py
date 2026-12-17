"""Bootstrap ghép cặp hiệu J giữa run proj_head và run backbone trên cùng tập cặp."""
import sqlite3, sys, numpy as np, pandas as pd
pairs = pd.read_csv(sys.argv[1])
def same(db, run):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    h = pd.read_sql("select article_id,cycle,cluster_id,status from article_history where run_id=?", c, params=(run,))
    fin = h.sort_values("cycle").groupby("article_id").tail(1).set_index("article_id")
    cl = fin.cluster_id.where(fin.status == "assigned")
    ca, cb = pairs.article_a.map(cl), pairs.article_b.map(cl)
    known = pairs.article_a.isin(fin.index) & pairs.article_b.isin(fin.index)
    return ((ca == cb) & ca.notna()).values, known.values
def J(s, y):
    return s[y == 2].mean() - s[y == 0].mean()
B = "outputs/news_event_streaming/v2/replay_v2.sqlite"; P = "outputs/news_event_streaming/v2/replay_v3_proj.sqlite"
comp = [("p1", "v3-relu-p1-L78", "v3-gelu-p1-L70"), ("p2", "v3-relu-p2-L74", "v3-gelu-p2-L66"),
        ("p3", "v3-relu-p3-L74", "v3-gelu-p3-L70"), ("p4", "v3-relu-p4-L74", "v3-gelu-p4-L70")]
rng = np.random.default_rng(7)
for m, r, g in comp:
    sb, kb = same(B, f"v2-{m}-L78")
    for run in (r, g):
        sp, kp = same(P, run); k = kb & kp; y = pairs.label.values[k]; a, b = sp[k].astype(float), sb[k].astype(float)
        ds = []
        for _ in range(4000):
            i = rng.integers(0, len(y), len(y)); ds.append(J(a[i], y[i]) - J(b[i], y[i]))
        lo, hi = np.percentile(ds, [2.5, 97.5])
        print(f"{m} {run:16s} J proj={J(a,y):.3f} backbone={J(b,y):.3f} diff={J(a,y)-J(b,y):+.3f} [{lo:+.3f},{hi:+.3f}] n={len(y)}")
