"""Chấm run trên VIMS theo nhãn vàng. Bài chưa gán = cụm 1 bài. B-Cubed P/R/F1, ARI, NMI.
CI 95%: bootstrap theo cụm vàng (resample 300 cụm). Bản sao thứ k của cùng một cụm vàng được đặt nhãn
dự đoán riêng '#k' để không tự gộp với chính nó; lần rút đầu giữ nguyên nhãn dự đoán (giữ các lần gộp nhầm thật)."""
import sqlite3, sys, numpy as np, pandas as pd
from sklearn.metrics import adjusted_rand_score, normalized_mutual_info_score
OUT = "outputs/news_event_streaming/vims/"
gold = pd.read_csv(OUT + "vims_gold.csv").set_index("article_id")
c = sqlite3.connect(f"file:{OUT}replay_vims.sqlite?mode=ro", uri=True)
def bc(p, t):
    _, pi = np.unique(p, return_inverse=True); _, ti = np.unique(t, return_inverse=True)
    ct = np.zeros((pi.max()+1, ti.max()+1)); np.add.at(ct, (pi, ti), 1); n = ct.sum()
    P = (ct**2 / ct.sum(1, keepdims=True)).sum()/n; R = (ct**2 / ct.sum(0, keepdims=True)).sum()/n
    return P, R, 2*P*R/(P+R)
def labels(run):
    h = pd.read_sql("select article_id,cycle,cluster_id,status from article_history where run_id=?", c, params=(run,))
    fin = h.sort_values("cycle").groupby("article_id").tail(1).set_index("article_id")
    pred = fin.cluster_id.where(fin.status == "assigned").fillna(pd.Series("s-" + fin.index, index=fin.index))
    return pred.loc[gold.index.intersection(fin.index)].values.astype(str), gold.loc[gold.index.intersection(fin.index)].cluster_label.values, (fin.status == "assigned").mean()
rng = np.random.default_rng(3); CL = np.unique(gold.cluster_label); B = 500
DRAWS = [rng.choice(CL, len(CL)) for _ in range(B)]
def boot(p, t):
    idx = {k: np.where(t == k)[0] for k in CL}; out = []
    for pick in DRAWS:
        seen = {}; rows, tp, pp = [], [], []
        for j, k in enumerate(pick):
            d = seen.get(k, 0); seen[k] = d + 1; r = idx[k]
            rows.append(r); tp.append(np.full(len(r), j)); pp.append(np.char.add(p[r], f"#{d}"))
        out.append(bc(np.concatenate(pp), np.concatenate(tp))[2])
    return np.array(out)
if __name__ == "__main__":
    runs = sys.argv[1:] or [r for (r,) in c.execute("select run_id from runs order by run_id")]
    print(f"{'run':18s} cover nclu  maxsz BcP   BcR   BcF1  [CI95]          ARI   NMI")
    for r in runs:
        p, t, cov = labels(r); P, R, F = bc(p, t); bs = boot(p, t); lo, hi = np.percentile(bs, [2.5, 97.5])
        sz = pd.Series(p).value_counts()
        print(f"{r:18s} {cov:.2f}  {int((sz>=2).sum()):5d} {sz.max():5d} {P:.3f} {R:.3f} {F:.3f} [{lo:.3f},{hi:.3f}] {adjusted_rand_score(t,p):.3f} {normalized_mutual_info_score(t,p):.3f}")
