"""Chấm các run trên VIMS theo nhãn vàng cluster_label. Bài chưa gán cụm = cụm 1 bài.
B-Cubed P/R/F1 (chính), ARI, NMI; CI 95% bootstrap theo cụm vàng (resample 300 cụm, 1000 lần)."""
import sqlite3, sys, numpy as np, pandas as pd
from sklearn.metrics import adjusted_rand_score, normalized_mutual_info_score
OUT = "outputs/news_event_streaming/vims/"
gold = pd.read_csv(OUT + "vims_gold.csv").set_index("article_id")
c = sqlite3.connect(f"file:{OUT}replay_vims.sqlite?mode=ro", uri=True)
def bc(pred, true):
    ct = pd.crosstab(pred, true).to_numpy().astype(float); n = ct.sum()
    P = (ct**2 / ct.sum(1, keepdims=True)).sum() / n; R = (ct**2 / ct.sum(0, keepdims=True)).sum() / n
    return P, R, 2*P*R/(P+R)
def labels(run):
    h = pd.read_sql("select article_id,cycle,cluster_id,status from article_history where run_id=?", c, params=(run,))
    fin = h.sort_values("cycle").groupby("article_id").tail(1).set_index("article_id")
    g = gold.loc[fin.index]
    pred = fin.cluster_id.where(fin.status == "assigned")
    pred = pred.fillna(pd.Series("single-" + fin.index, index=fin.index))
    return pred.values, g.cluster_label.values, (fin.status == "assigned").mean()
rng = np.random.default_rng(3)
def boot(pred, true, B=1000):
    cl = np.unique(true); idx = {k: np.where(true == k)[0] for k in cl}; f = []
    for _ in range(B):
        pick = rng.choice(cl, len(cl)); rows = np.concatenate([idx[k] for k in pick])
        # bản sao cụm vàng được đổi tên để không gộp vào nhau
        tag = np.concatenate([[j]*len(idx[k]) for j, k in enumerate(pick)])
        p = np.array([f"{a}|{b}" if False else a for a, b in zip(pred[rows], tag)], dtype=object)
        t = tag
        # bản sao của cùng một bài dự đoán giữ nguyên nhãn dự đoán; đổi tên dự đoán theo bản sao để tránh gộp chéo
        p = np.array([f"{a}#{b}" for a, b in zip(pred[rows], tag)], dtype=object)
        f.append(bc(p, t)[2])
    return np.percentile(f, [2.5, 97.5])
runs = sys.argv[1:] or [r for (r,) in c.execute("select run_id from runs order by run_id")]
print(f"{'run':18s} {'cover':5s} {'nclu':5s} {'maxsz':5s} {'BcP':5s} {'BcR':5s} {'BcF1':5s} {'CI95':13s} {'ARI':5s} {'NMI':5s}")
for r in runs:
    p, t, cov = labels(r)
    P, R, F = bc(p, t); lo, hi = boot(p, t, 300)
    sz = pd.Series(p).value_counts()
    print(f"{r:18s} {cov:.2f}  {int((sz>=2).sum()):5d} {sz.max():5d} {P:.3f} {R:.3f} {F:.3f} [{lo:.3f},{hi:.3f}] {adjusted_rand_score(t,p):.3f} {normalized_mutual_info_score(t,p):.3f}")
