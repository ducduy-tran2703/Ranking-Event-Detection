"""So sánh model cũ/mới trên VIMS: điểm của mọi run, CI basic-bootstrap cho cấu hình chính, hiệu ghép cặp, baseline."""
import sys, sqlite3, numpy as np, pandas as pd
sys.path.insert(0, "outputs/news_event_streaming/v2/audit/scripts")
from score_vims2 import labels, bc, boot, gold, c
from sklearn.metrics import adjusted_rand_score, roc_auc_score, average_precision_score
from scipy.cluster.hierarchy import linkage, fcluster
from scipy.spatial.distance import pdist
runs = [r for (r,) in c.execute("select run_id from runs order by run_id")]
pt = {}
for r in runs:
    p, t, cov = labels(r); pt[r] = (p, t); P, R, F = bc(p, t)
    pt[r] += (P, R, F, cov, adjusted_rand_score(t, p))
best = {}
for m in ["p1", "p2", "p3", "p4"]:
    for mod in ["old", "new"]:
        cand = [r for r in runs if r.startswith(f"vims-{mod}-{m}-")]
        best[(mod, m)] = max(cand, key=lambda r: pt[r][4])
def basic(F, bs): lo, hi = np.percentile(bs, [2.5, 97.5]); return 2*F-hi, 2*F-lo
print("### Cấu hình chọn trước (mới L78, cũ L84) và cấu hình tốt nhất trên chính VIMS (oracle)")
for m in ["p1", "p2", "p3", "p4"]:
    for tag, (a, b) in {"chon truoc": (f"vims-old-{m}-L84", f"vims-new-{m}-L78"), "oracle": (best[("old", m)], best[("new", m)])}.items():
        ba, bb = boot(*pt[a][:2]), boot(*pt[b][:2]); Fa, Fb = pt[a][4], pt[b][4]
        la, ha = basic(Fa, ba); lb, hb = basic(Fb, bb); d = Fa - Fb; dl, dh = basic(d, ba - bb)
        print(f"{m} {tag:10s} cũ {a[-3:]} F1={Fa:.3f} [{la:.3f},{ha:.3f}] P={pt[a][2]:.3f} R={pt[a][3]:.3f} ARI={pt[a][6]:.3f} | "
              f"mới {b[-3:]} F1={Fb:.3f} [{lb:.3f},{hb:.3f}] P={pt[b][2]:.3f} R={pt[b][3]:.3f} ARI={pt[b][6]:.3f} | cũ-mới={d:+.3f} [{dl:+.3f},{dh:+.3f}]")
print("### Baseline")
t = gold.cluster_label.values
print(f"mỗi bài một cụm: F1={bc(np.arange(len(t)).astype(str), t)[2]:.3f}")
for mod in ["old", "new"]:
    con = sqlite3.connect(f"outputs/news_event_streaming/vims/emb_{mod}.sqlite3")
    V = {a: np.frombuffer(v, np.float32) for a, v in con.execute("select article_id, vector from embeddings")}
    ids = [a for a in gold.index if a in V]; E = np.stack([V[a] for a in ids]); y = gold.loc[ids].cluster_label.values
    Z = linkage(pdist(E, "cosine"), "average"); pred = fcluster(Z, len(np.unique(y)), "maxclust").astype(str)
    S = E @ E.T; iu = np.triu_indices(len(y), 1); s = S[iu]; lab = (y[iu[0]] == y[iu[1]])
    print(f"{mod}: agglomerative average-link biết trước K=300: F1={bc(pred, y)[2]:.3f} ARI={adjusted_rand_score(y, pred):.3f} | "
          f"cặp: AUC={roc_auc_score(lab, s):.4f} AP={average_precision_score(lab, s):.3f} cos cùng/khác={s[lab].mean():.3f}/{s[~lab].mean():.3f}")
