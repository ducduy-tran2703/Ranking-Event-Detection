"""Xuất số liệu giai đoạn 1 (2 mô hình × 4 phương pháp) ra CSV cho docs/ket-qua-thu-nghiem-gom-cum.md.

    uv run --group embed python -X utf8 experiments/news_event_streaming/scripts/export_results.py

Đọc (chỉ đọc) các SQLite phát lại + nhãn trong outputs/news_event_streaming/ và outputs/experiments/, ghi
docs/ket-qua-thu-nghiem/*.csv. Mọi số đều kèm CI 95%:
- tỉ lệ: Wilson; J, AUC, chênh lệch: bootstrap ghép cặp theo cặp bài (seed cố định);
- VIMS: B-Cubed tính theo từng bài MỘT lần trên toàn bộ dữ liệu, bootstrap lấy lại CỤM VÀNG bằng trọng số
  (eventrank.evaluation.cluster_eval.per_item/boot_weights). Cách cũ (score_vims.py, score_vims2.py) dựng lại phân cụm
  trên mẫu có cụm lặp nên CI lệch hẳn lên trên, có khi không chứa giá trị điểm — không dùng nữa.
Phần proj (đầu chiếu) cần v2/embeddings_proj.sqlite3 và v2/replay_v3_proj.sqlite; hai file đã xoá 08/12/2026 sau khi
xuất số (CSV trong docs/ giữ kết quả) — thiếu file thì phần proj tự bỏ qua.
Cấu hình "chọn trước": mới L78, cũ L84 (chọn trên tập chọn 340 cặp, trước khi xem tập đo); proj: mức J cao nhất
trên tập chọn cho từng phương pháp.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.cluster import AgglomerativeClustering
from sklearn.metrics import adjusted_mutual_info_score, adjusted_rand_score, roc_auc_score

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from eventrank.evaluation.cluster_eval import boot_weights, f1, per_item

O = ROOT / "outputs/news_event_streaming"
OUT = ROOT / "docs/ket-qua-thu-nghiem"
METHODS = {"p1": "P1 USTORY", "p2": "P2 NewsLens", "p3": "P3 DBSTREAM", "p4": "P4 Cambi"}
P0_LABEL = "P0 Agglo-48h (dev)"                     # mốc so sánh: gom cụm đang chạy trên dev (methods/agglo_window.py)
P0_VIMS = "vims-old-p0-T83"                         # ngưỡng 0,83 của configs/clustering.yaml, mô hình cũ
DB = {"old": O / "v4_old/replay_v4_old.sqlite", "new": O / "v2/replay_v2.sqlite", "proj": O / "v2/replay_v3_proj.sqlite"}
CHOSEN = {"old": "v4-old-{m}-L84", "new": "v2-{m}-L78"}
PROJ_CHOSEN = {"relu": {"p1": "L78", "p2": "L74", "p3": "L74", "p4": "L74"},
               "gelu": {"p1": "L70", "p2": "L66", "p3": "L70", "p4": "L70"}}
B = 4000
HAS_PROJ = (O / "v2/embeddings_proj.sqlite3").is_file() and DB["proj"].is_file()


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float, float]:
    if n == 0:
        return float("nan"), float("nan"), float("nan")
    p = k / n
    d = 1 + z * z / n
    m = (p + z * z / (2 * n)) / d
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return p, m - h, m + h


def final(db: Path, run: str) -> pd.DataFrame:
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    h = pd.read_sql("select article_id,cycle,cluster_id,status from article_history where run_id=?", c, params=(run,))
    fin = h.sort_values("cycle").groupby("article_id").tail(1).set_index("article_id")
    art = pd.read_sql("select article_id,published_at from articles where dataset=(select dataset from runs where run_id=?)",
                      c, params=(run,)).set_index("article_id")
    fin["cl"] = fin.cluster_id.where(fin.status == "assigned")
    return fin.join(art)


def same_cluster(fin: pd.DataFrame, pairs: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    ca, cb = pairs.article_a.map(fin.cl), pairs.article_b.map(fin.cl)
    known = (pairs.article_a.isin(fin.index) & pairs.article_b.isin(fin.index)).values
    return ((ca == cb) & ca.notna()).values, known


def jstat(s: np.ndarray, y: np.ndarray) -> float:
    return s[y == 2].mean() - s[y == 0].mean()


def boot_idx(n: int, seed: int, b: int = B) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, n, (b, n))


# ------------------------------------------------------------------ tập cặp
def pair_sets() -> dict[str, pd.DataFrame]:
    sel = pd.read_csv(ROOT / "outputs/experiments/audit_llm_pairs.csv")
    ev = pd.read_csv(O / "audit/audit_pairs.csv")
    v2 = pd.read_csv(O / "v2/audit/v2_audit_pairs.csv").rename(columns={"a": "article_a", "b": "article_b"})
    k4 = pd.read_csv(O / "v4_old/audit/v4_pairs_key.csv")
    l4 = pd.read_csv(O / "v4_old/audit/v4_labels.txt", sep=" ", header=None, names=["pair", "label"])
    v4 = k4.merge(l4, on="pair").rename(columns={"a": "article_a", "b": "article_b"})
    return {"chon_340": sel, "do_280": ev, "do_pool_76": ev[ev.sample_set == "pool"].reset_index(drop=True),
            "mu_200_tu_cum_moi": v2, "mu_200_tu_cum_cu": v4}


def load_vectors(path: Path, must: str | None = None) -> dict[str, np.ndarray]:
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    keys = [k for k, m in c.execute("select model_key, metadata_json from model_versions") if must is None or must in m]
    out = {}
    for a, v in c.execute("select article_id, vector from embeddings where model_key=?", (keys[0],)):
        x = np.frombuffer(v, dtype=np.float32)
        out[a] = x / np.linalg.norm(x)
    return out


def auc_table(sets: dict[str, pd.DataFrame]) -> pd.DataFrame:
    vec = {"cu": load_vectors(O / "v4_old/embeddings.sqlite3"), "moi": load_vectors(O / "v2/embeddings.sqlite3")}
    if HAS_PROJ:
        vec |= {"moi_proj_relu": load_vectors(O / "v2/embeddings_proj.sqlite3", "proj_relu"),
                "moi_proj_gelu": load_vectors(O / "v2/embeddings_proj.sqlite3", "proj_gelu")}
    rows = []
    for name, df in sets.items():
        ok = np.ones(len(df), bool)
        for v in vec.values():
            ok &= df.article_a.isin(v).values & df.article_b.isin(v).values
        d = df[ok]
        y = (d.label == 2).values
        cos = {k: np.array([v[a] @ v[b] for a, b in zip(d.article_a, d.article_b, strict=True)]) for k, v in vec.items()}
        auc = {k: roc_auc_score(y, s) for k, s in cos.items()}
        idx = [i for i in boot_idx(len(y), 1, 2000) if 0 < y[i].sum() < len(i)]
        r = {"tap_cap": name, "n_cap": len(y), "n_cung_su_kien": int(y.sum())}
        for k in vec:
            r[f"auc_{k}"] = round(auc[k], 3)
        for k in [k for k in vec if k != "cu"]:
            ds = [roc_auc_score(y[i], cos[k][i]) - roc_auc_score(y[i], cos["cu"][i]) for i in idx]
            lo, hi = np.percentile(ds, [2.5, 97.5])
            r[f"{k}_tru_cu"] = round(auc[k] - auc["cu"], 3)
            r[f"{k}_tru_cu_ci95"] = f"[{lo:+.3f}; {hi:+.3f}]"
        rows.append(r)
    return pd.DataFrame(rows)


def runs_of(db: Path) -> list[str]:
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    return [r for (r,) in c.execute("select run_id from runs order by run_id")]


def structure(fin: pd.DataFrame) -> dict:
    a = fin[fin.cl.notna()].copy()
    a["t"] = pd.to_datetime(a.published_at, format="ISO8601", utc=True)
    g = a.groupby("cl").t.agg(["size", "min", "max"])
    multi = g[g["size"] >= 2]
    dur = (multi["max"] - multi["min"]).dt.total_seconds() / 86400
    return {"so_cum_ge2": len(multi), "cum_lon_nhat": int(g["size"].max()), "p90_kich_thuoc": float(multi["size"].quantile(.9)),
            "thoi_gian_trung_vi_ngay": round(float(dur.median()), 2), "ti_le_cum_gt7_ngay": round(float((dur > 7).mean()), 3),
            "so_cum_gt30_ngay": int((dur > 30).sum()), "bai_chua_gan": int(fin.cl.isna().sum())}


def selection_grid(sel: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for model, db in DB.items():
        if model == "proj" and not HAS_PROJ:
            continue
        for run in runs_of(db):
            parts = run.split("-")
            m, level = parts[-2], parts[-1]
            fin = final(db, run)
            s, known = same_cluster(fin, sel)
            y = sel.label.values[known]
            x = s[known].astype(float)
            idx = boot_idx(len(y), 7, 2000)
            bj = np.array([jstat(x[i], y[i]) for i in idx])
            r2, lo2, hi2 = wilson(int(x[y == 2].sum()), int((y == 2).sum()))
            r0, lo0, hi0 = wilson(int(x[y == 0].sum()), int((y == 0).sum()))
            variant = parts[1] if model == "proj" else model
            rows.append({"mo_hinh": {"old": "cu", "new": "moi"}.get(variant, f"moi_proj_{variant}"),
                         "phuong_phap": METHODS.get(m, P0_LABEL if m == "p0" else m),
                         "muc": level, "run": run, "n_cap": len(y), "recall_cung_su_kien": round(r2, 3),
                         "recall_ci95": f"[{lo2:.2f}; {hi2:.2f}]", "gop_nham_khac_su_kien": round(r0, 3),
                         "gop_nham_ci95": f"[{lo0:.2f}; {hi0:.2f}]", "J": round(r2 - r0, 3),
                         "J_ci95": f"[{np.percentile(bj, 2.5):.3f}; {np.percentile(bj, 97.5):.3f}]", **structure(fin)})
    return pd.DataFrame(rows)


def paired(sets: dict[str, pd.DataFrame], a: tuple[Path, str], b: tuple[Path, str], name: str, seed: int) -> dict:
    df = sets[name]
    sa, ka = same_cluster(final(*a), df)
    sb, kb = same_cluster(final(*b), df)
    m = ka & kb
    y, xa, xb = df.label.values[m], sa[m].astype(float), sb[m].astype(float)
    ds = [jstat(xa[i], y[i]) - jstat(xb[i], y[i]) for i in boot_idx(len(y), seed)]
    lo, hi = np.percentile(ds, [2.5, 97.5])
    return {"tap_cap": name, "n_cap": len(y), "J_a": round(jstat(xa, y), 3), "J_b": round(jstat(xb, y), 3),
            "a_tru_b": round(jstat(xa, y) - jstat(xb, y), 3), "ci95": f"[{lo:+.3f}; {hi:+.3f}]"}


def eval_pairs(sets: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows = []
    for k, m in enumerate(METHODS):
        old = (DB["old"], CHOSEN["old"].format(m=m))
        new = (DB["new"], CHOSEN["new"].format(m=m))
        for name in ("do_280", "do_pool_76"):
            rows.append({"so_sanh": "cu L84 − moi L78", "phuong_phap": METHODS[m], **paired(sets, old, new, name, 11 + k)})
        for act, lv in (PROJ_CHOSEN.items() if HAS_PROJ else ()):
            pr = (DB["proj"], f"v3-{act}-{m}-{lv[m]}")
            rows.append({"so_sanh": f"moi proj {act} {lv[m]} − moi L78", "phuong_phap": METHODS[m],
                         **paired(sets, pr, new, "do_280", 21 + k)})
    return pd.DataFrame(rows)


def blind() -> pd.DataFrame:
    def load(key: Path, lab: Path) -> pd.DataFrame:
        return pd.read_csv(key).merge(pd.read_csv(lab, sep=" ", header=None, names=["pair", "label"]), on="pair")
    A = load(O / "v4_old/audit/v4_pairs_key.csv", O / "v4_old/audit/v4_labels.txt")
    Bn = load(O / "v2/audit/v2_pairs_key.csv", O / "v2/audit/v2_labels_from_csv.txt")
    rng = np.random.default_rng(5)
    rows = []
    for m, name in METHODS.items():
        a, b = A[A.method == m.upper()].label.values, Bn[Bn.method == m.upper()].label.values
        r = {"phuong_phap": name, "n_cu": len(a), "n_moi": len(b)}
        for tag, f in (("chat", lambda v: v == 2), ("khac_su_kien", lambda v: v == 0)):
            pa, la, ha = wilson(int(f(a).sum()), len(a))
            pb, lb, hb = wilson(int(f(b).sum()), len(b))
            ds = [rng.choice(f(a), len(a)).mean() - rng.choice(f(b), len(b)).mean() for _ in range(B)]
            lo, hi = np.percentile(ds, [2.5, 97.5])
            r |= {f"{tag}_cu": round(pa, 2), f"{tag}_cu_ci95": f"[{la:.2f}; {ha:.2f}]", f"{tag}_moi": round(pb, 2),
                  f"{tag}_moi_ci95": f"[{lb:.2f}; {hb:.2f}]", f"{tag}_cu_tru_moi": round(pa - pb, 2),
                  f"{tag}_cu_tru_moi_ci95": f"[{lo:+.2f}; {hi:+.2f}]"}
        r["long_cu"] = round(float((a >= 1).mean()), 2)
        r["long_moi"] = round(float((b >= 1).mean()), 2)
        rows.append(r)
    return pd.DataFrame(rows)


def best_on_selection(sets: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Phương án B (công bằng hơn): mỗi mô hình × phương pháp lấy mức J cao nhất trên tập chọn 340 cặp (hoà → mức chặt
    hơn), rồi đo MỘT lần trên tập đo. Chỉ dùng tập chọn để chọn, nên vẫn hợp lệ dù tập đo đã được xem ở phương án A."""
    grid = pd.read_csv(OUT / "luoi_nguong_tap_chon.csv")
    best = (grid.sort_values(["J", "muc"], ascending=[False, False])
                .groupby(["mo_hinh", "phuong_phap"]).head(1).set_index(["mo_hinh", "phuong_phap"]))
    db_of = {"cu": DB["old"], "moi": DB["new"], "moi_proj_relu": DB["proj"], "moi_proj_gelu": DB["proj"]}
    rows = []
    for k, (m, name) in enumerate(METHODS.items()):
        ref = ("moi", name)
        for other in ("cu", "moi_proj_relu", "moi_proj_gelu") if HAS_PROJ else ("cu",):
            a = (db_of[other], best.loc[(other, name), "run"])
            b = (db_of["moi"], best.loc[ref, "run"])
            for tap in (("do_280", "do_pool_76") if other == "cu" else ("do_280",)):
                rows.append({"so_sanh": f"{other} {best.loc[(other, name), 'muc']} − moi {best.loc[ref, 'muc']}",
                             "phuong_phap": name, "J_chon_a": best.loc[(other, name), "J"], "J_chon_b": best.loc[ref, "J"],
                             **paired(sets, a, b, tap, 31 + k)})
    return pd.DataFrame(rows)


def p0_compare(sets: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Mỗi phương pháp P1–P4 so với mốc P0 (agglo-48h của dev), CÙNG mô hình, mỗi bên lấy mức J cao nhất trên tập chọn
    (quy trình B), đo ghép cặp trên tập đo. Thêm một dòng cho P0 đúng như đang triển khai (mô hình cũ, 0,83)."""
    grid = pd.read_csv(OUT / "luoi_nguong_tap_chon.csv")
    best = (grid.sort_values(["J", "muc"], ascending=[False, False])
                .groupby(["mo_hinh", "phuong_phap"]).head(1).set_index(["mo_hinh", "phuong_phap"]))
    db_of = {"cu": DB["old"], "moi": DB["new"]}
    rows = []
    for model in ("cu", "moi"):
        p0 = (db_of[model], best.loc[(model, P0_LABEL), "run"])
        refs = [(f"P0 {best.loc[(model, P0_LABEL), 'muc']}", p0)]
        if model == "cu":
            refs.append(("P0 T83 (đang triển khai)", (DB["old"], "v4-old-p0-T83")))
        for k, (m, name) in enumerate(METHODS.items()):
            a = (db_of[model], best.loc[(model, name), "run"])
            for label, ref in refs:
                for tap in ("do_280", "do_pool_76"):
                    rows.append({"mo_hinh": model, "so_sanh": f"{name} {best.loc[(model, name), 'muc']} − {label}",
                                 "J_chon_a": best.loc[(model, name), "J"], **paired(sets, a, ref, tap, 51 + k)})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ VIMS
def vims() -> tuple[pd.DataFrame, pd.DataFrame]:
    V = O / "vims"
    gold = pd.read_csv(V / "vims_gold.csv").set_index("article_id").cluster_label
    vecs = {"cu": load_vectors(V / "emb_old.sqlite3"), "moi": load_vectors(V / "emb_new.sqlite3")}
    gold = gold[[a in vecs["cu"] and a in vecs["moi"] for a in gold.index]]   # 1.944/1.945: 1 bài không có tiêu đề
    ids = gold.index.to_numpy()
    g = gold.to_numpy().astype(str)
    idx = np.arange(len(ids))
    W = boot_weights(g, idx, 2000, seed=0)

    def scored(pred: np.ndarray, label: str) -> dict:
        P, R = per_item(pred, g, idx)
        boot = np.array([f1(P, R, w) for w in W])
        return {"cau_hinh": label, "precision": round(float(P.mean()), 3), "recall": round(float(R.mean()), 3),
                "f1": round(f1(P, R), 3), "f1_ci95": f"[{np.percentile(boot, 2.5):.3f}; {np.percentile(boot, 97.5):.3f}]",
                "ari": round(adjusted_rand_score(g, pred), 3), "ami": round(adjusted_mutual_info_score(g, pred), 3),
                "so_cum_du_doan": len(set(pred)), "_boot": boot}

    rows = [scored(ids.astype(str), "moi bai mot cum (baseline)")]
    for model, v in vecs.items():
        X = np.stack([v[a] for a in ids])
        lab = AgglomerativeClustering(n_clusters=len(set(g)), metric="cosine", linkage="average").fit_predict(X)
        rows.append(scored(lab.astype(str), f"{model}: agglo average, biet truoc K={len(set(g))} (tham chieu tran)"))
    db = V / "replay_vims.sqlite"
    for run in runs_of(db):
        fin = final(db, run)
        pred = fin.cl.reindex(ids)
        pred = pred.where(pred.notna(), pd.Series("s-" + ids, index=ids)).to_numpy().astype(str)
        _, model, m, level = run.split("-")
        rows.append(scored(pred, run) | {"mo_hinh": {"old": "cu", "new": "moi"}[model],
                                         "phuong_phap": METHODS.get(m, P0_LABEL if m == "p0" else m), "muc": level})
    df = pd.DataFrame(rows)
    by = {r["cau_hinh"]: r["_boot"] for r in rows}
    f1s = dict(zip(df.cau_hinh, df.f1, strict=True))
    diffs = []
    for m, name in METHODS.items():
        a, b = f"vims-old-{m}-L84", f"vims-new-{m}-L78"
        d = by[a] - by[b]
        diffs.append({"phuong_phap": name, "so_sanh": "cu L84 − moi L78 (chon truoc)", "f1_cu": f1s[a], "f1_moi": f1s[b],
                      "cu_tru_moi": round(f1s[a] - f1s[b], 3),
                      "ci95": f"[{np.percentile(d, 2.5):+.3f}; {np.percentile(d, 97.5):+.3f}]"})
    if P0_VIMS in by:                                   # mỗi phương pháp (mô hình cũ, L84) so với mốc P0, ghép cặp
        for m, name in METHODS.items():
            a = f"vims-old-{m}-L84"
            d = by[a] - by[P0_VIMS]
            diffs.append({"phuong_phap": name, "so_sanh": "cu L84 − P0 (agglo-48h, 0,83)", "f1_cu": f1s[a],
                          "f1_moi": f1s[P0_VIMS], "cu_tru_moi": round(f1s[a] - f1s[P0_VIMS], 3),
                          "ci95": f"[{np.percentile(d, 2.5):+.3f}; {np.percentile(d, 97.5):+.3f}]"})
    return df.drop(columns="_boot"), pd.DataFrame(diffs)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    if "--p0" in sys.argv:                              # sau khi có run P0 (scripts/run_grid_p0.sh)
        sets = pair_sets()
        grid = selection_grid(sets["chon_340"])
        grid.to_csv(OUT / "luoi_nguong_tap_chon.csv", index=False, encoding="utf-8-sig")
        df = p0_compare(sets)
        df.to_csv(OUT / "j_so_sanh_voi_p0.csv", index=False, encoding="utf-8-sig")
        print(grid[grid.phuong_phap == P0_LABEL].to_string())
        print(df.to_string())
        return
    if "--best" in sys.argv:
        df = best_on_selection(pair_sets())
        df.to_csv(OUT / "j_tap_do_chon_tot_nhat.csv", index=False, encoding="utf-8-sig")
        print(df.to_string())
        return
    only_vims = "--vims" in sys.argv
    sets = pair_sets()
    jobs = [("auc_cap.csv", lambda: auc_table(sets)), ("luoi_nguong_tap_chon.csv", lambda: selection_grid(sets["chon_340"])),
            ("j_tap_do_ghep_cap.csv", lambda: eval_pairs(sets)), ("nhan_mu_trong_cum.csv", blind)]
    for name, fn in ([] if only_vims else jobs):
        df = fn()
        df.to_csv(OUT / name, index=False, encoding="utf-8-sig")
        print(f"{name}: {len(df)} dòng", flush=True)
    v, d = vims()
    v.to_csv(OUT / "vims_bcubed.csv", index=False, encoding="utf-8-sig")
    d.to_csv(OUT / "vims_chenh_lech.csv", index=False, encoding="utf-8-sig")
    print(f"vims_bcubed.csv: {len(v)} dòng; vims_chenh_lech.csv: {len(d)} dòng")


if __name__ == "__main__":
    main()
