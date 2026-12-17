"""Độ chính xác trong cụm từ nhãn mù; so sánh hai bộ (khoá cặp + nhãn). Dùng: blind_prec.py KEY_A LAB_A KEY_B LAB_B"""
import sys, numpy as np, pandas as pd
def load(k, l):
    key = pd.read_csv(k); lab = pd.read_csv(l, sep=" ", header=None, names=["pair", "label"])
    return key.merge(lab, on="pair")
def wilson(k, n, z=1.96):
    p = k/n; d = 1+z*z/n; m = (p+z*z/(2*n))/d; h = z*np.sqrt(p*(1-p)/n+z*z/(4*n*n))/d; return p, m-h, m+h
A, B = load(sys.argv[1], sys.argv[2]), load(sys.argv[3], sys.argv[4]); rng = np.random.default_rng(5)
print("method | A strict [CI] | A lenient | B strict [CI] | B lenient | A-B strict [CI] | median size A/B")
for m in ["P1", "P2", "P3", "P4"]:
    a = (A[A.method == m].label == 2).values; b = (B[B.method == m].label == 2).values
    al = (A[A.method == m].label >= 1).mean(); bl = (B[B.method == m].label >= 1).mean()
    pa, la, ha = wilson(a.sum(), len(a)); pb, lb, hb = wilson(b.sum(), len(b))
    ds = [rng.choice(a, len(a)).mean() - rng.choice(b, len(b)).mean() for _ in range(5000)]
    lo, hi = np.percentile(ds, [2.5, 97.5])
    print(f"{m} | {pa:.2f} [{la:.2f}-{ha:.2f}] | {al:.2f} | {pb:.2f} [{lb:.2f}-{hb:.2f}] | {bl:.2f} | {pa-pb:+.2f} [{lo:+.2f},{hi:+.2f}] | {A[A.method==m]['size'].median():.0f}/{B[B.method==m]['size'].median():.0f}")
for name, X in (("A", A), ("B", B)):
    print(name, "label counts by method:", X.groupby("method").label.value_counts().unstack(fill_value=0).to_dict("index"))
