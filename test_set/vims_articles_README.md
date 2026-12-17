# Bộ dữ liệu ViMs đã qua tiền xử lý (Preprocessed ViMs Dataset for News Event Clustering)

Tài liệu này mô tả chi tiết nguồn gốc, cấu trúc dữ liệu, quy trình trích xuất, làm sạch và tách từ tiếng Việt (Word Segmentation) đối với bộ dữ liệu **ViMs**, phục vụ cho bài toán **Gom cụm sự kiện tin tức (News Event Clustering)** và **Tóm tắt đa văn bản (Multi-Document Summarization)** trong khuôn khổ dự án **Data PBL6**.

---

## 1. Tổng quan & Nguồn gốc dữ liệu

* **Tên bộ dữ liệu gốc:** ViMs (*Vietnamese Multi-document Summarization Dataset*).
* **Tác giả & Đơn vị phát triển:** Nhóm tác giả Nghiêm Quốc Minh và cộng sự — Bộ môn Công nghệ Tri thức, Trường Đại học Khoa học Tự nhiên, ĐHQG TP.HCM (HCMUS).
* **Quy mô dữ liệu:**
  * **Tổng số cụm sự kiện (Clusters):** `300` cụm (tương ứng từ `Cluster_001` đến `Cluster_300`).
  * **Tổng số bài báo:** `1,945` văn bản tin tức tiếng Việt (mỗi cụm chứa từ 4 đến 10 bài báo cùng chủ đề/sự kiện).
  * **Lĩnh vực bao phủ:** 5 chuyên mục chính gồm Thế giới, Thời sự trong nước, Kinh doanh, Giải trí và Thể thao, được thu thập từ các đầu báo điện tử lớn tại Việt Nam (VnExpress, Dân Trí, Tuổi Trẻ, Thanh Niên, VOV, Người Lao Động, v.v.).

### Trích dẫn khoa học (Citation)
Nếu sử dụng bộ dữ liệu này trong báo cáo hoặc nghiên cứu, vui lòng trích dẫn bài báo gốc của nhóm tác giả:

```bibtex
@article{tran2020vims,
  title={ViMs: a high-quality Vietnamese dataset for abstractive multi-document summarization},
  author={Tran, Nhi-Thao and Nghiem, Minh-Quoc and Nguyen, Nhung TH and Nguyen, Ngan Luu-Thuy and Van Chi, Nam and Dinh, Dien},
  journal={Language Resources and Evaluation},
  volume={54},
  number={4},
  pages={893--920},
  year={2020},
  publisher={Springer}
}
```

---

## 2. Cấu trúc thư mục dữ liệu

### 2.1. Cấu trúc thư mục gốc (`Data PBL6/original/`)
Dữ liệu đầu vào ban đầu được phân mảnh thành 1,945 tệp văn bản thuần túy (`.txt`) nằm lồng trong các thư mục con theo từng cụm:

```text
Data PBL6/
├── original/
│   ├── Cluster_001/
│   │   └── original/
│   │       ├── 1.txt
│   │       ├── 2.txt
│   │       └── ... (đến 10.txt)
│   ├── Cluster_002/
│   │   └── original/
│   │       └── ...
│   └── Cluster_300/
│       └── original/
│           └── ...
├── summary/                  # Chứa 600 bản tóm tắt chuẩn (2 bản/cụm)
└── S3_summary/               # Chứa 600 bản tóm tắt trích xuất câu quan trọng nhất
```

Mỗi tệp bài báo `.txt` gốc bao gồm các trường metadata được phân tách theo dòng: `Title:`, `Source:`, `URL:`, `Published Date:`, `Author:`, `Tags:`, `Summary:` (Sapo), và `Content:` (Nội dung chi tiết).

### 2.2. Dữ liệu đầu ra sau chuẩn hóa ()
Toàn bộ 1,945 bài báo đã được hợp nhất thành hai tệp dữ liệu dạng bảng có cấu trúc đồng nhất:
* `vims_articles_dataset.parquet`: Định dạng nhị phân Apache Parquet tối ưu tốc độ đọc/ghi, giữ nguyên kiểu dữ liệu chuẩn và tránh lỗi vỡ cấu trúc văn bản khi huấn luyện mô hình.
* `vims_articles_dataset.csv`: Định dạng CSV chuẩn mã hóa `utf-8-sig` (hỗ trợ hiển thị đúng dấu tiếng Việt trực tiếp trên Microsoft Excel và các trình xem bảng).
---
## 4. Mô tả lược đồ dữ liệu (Data Schema)

Tệp dữ liệu kết quả (`vims_articles_dataset.parquet` và `vims_articles_dataset.csv`) bao gồm **5 cột** với đặc tả chi tiết như sau:

| Tên cột | Kiểu dữ liệu | Miền giá trị / Định dạng | Mô tả chi tiết |
| :--- | :--- | :--- | :--- |
| `article_id` | `int64` | `1` -> `1945` | Mã định danh duy nhất (ID) được tạo tự động cho mỗi bài báo. |
| `title` | `string` | Văn bản gốc (UTF-8) | Tiêu đề gốc của bài báo (chưa tách từ). |
| `sapo` | `string` | Văn bản gốc (UTF-8) | Đoạn tóm tắt mở đầu (Summary) do biên tập viên viết ở đầu bài báo. |
| `cluster_label` | `int64` | `1` -> `300` | Nhãn cụm sự kiện thực tế (Ground-truth) mà bài báo thuộc về. |
| `segmented_text` | `string` | Văn bản đã nối từ bằng `_` | Chuỗi kết hợp `title` + `sapo` đã qua xử lý tách từ bằng `VnCoreNLP`. |

### Ví dụ mẫu dữ liệu (Sample Record)
* **`article_id`:** `2`
* **`title`:** `Giải mã bí ẩn máy bay rơi của EgyptAir`
* **`sapo`:** `Vị trí chiếc máy bay xấu số MS804 đã được phát hiện tại vùng biển Địa Trung Hải...`
* **`cluster_label`:** `1`
* **`segmented_text`:** `Giải_mã bí_ẩn máy_bay rơi của EgyptAir . Vị_trí chiếc máy_bay xấu_số MS804 đã được phát_hiện tại vùng_biển Địa_Trung_Hải ...`
---
## 5. Các hàm test
import json
from scipy.cluster.hierarchy import linkage, fcluster
from scipy.spatial.distance import pdist
from sklearn.metrics import (average_precision_score, roc_auc_score, precision_recall_curve,
                             adjusted_rand_score, normalized_mutual_info_score,
                             homogeneity_completeness_v_measure)

# ======================= TEST SỰ KIỆN (VIMS): title+sapo, nhãn = cluster_label =======================
def load_events(path):
    ev = pd.read_parquet(path) if str(path).endswith(".parquet") else pd.read_csv(path, encoding="utf-8-sig")
    ev = ev.dropna(subset=["segmented_text", "cluster_label"]).reset_index(drop=True)
    ev["cluster_label"] = ev["cluster_label"].astype(int)
    return ev

@torch.no_grad()
def embed_unique_texts(net, texts):
    """Embed danh sách văn bản duy nhất theo batch nhỏ. Trả về dict text -> vector L2-normalized (trước head)."""
    net.eval()
    ids_all = tokenize_all(texts)
    order = np.argsort([len(x) for x in ids_all])               # sort theo độ dài để giảm padding
    out = {}
    for i in range(0, len(order), TEST_EMBED_BATCH):
        idx = order[i:i+TEST_EMBED_BATCH]
        ids, att = pad_batch([ids_all[j] for j in idx])
        e = F.normalize(net(ids.to(device), att.to(device)).float(), dim=-1).cpu().numpy()
        for j, v in zip(idx, e): out[texts[j]] = v
    return out

def retrieval_metrics(S, y, ks=(1, 5, 10)):
    """Mỗi bài là query, xếp hạng các bài còn lại theo cosine; 'đúng' = cùng cluster_label."""
    S = S.astype(np.float64).copy(); np.fill_diagonal(S, -np.inf)
    same = y[:, None] == y[None, :]; np.fill_diagonal(same, False)
    n_pos = same.sum(1); q = n_pos > 0                      # bỏ query không có bài nào cùng sự kiện
    S, same, n_pos = S[q], same[q], n_pos[q]
    order = np.argsort(-S, axis=1, kind="stable")[:, :-1]   # cột cuối là chính nó (-inf) -> bỏ
    rel = np.take_along_axis(same, order, axis=1)           # [n_q, N-1] True nếu cùng sự kiện
    L = rel.shape[1]
    first = rel.argmax(1)
    prec = np.cumsum(rel, 1) / np.arange(1, L + 1)
    out = {"n_queries": int(q.sum()),
           "MRR": float((1.0 / (first + 1)).mean()),
           "MAP": float(((prec * rel).sum(1) / n_pos).mean()),
           "R-precision": float(((rel & (np.arange(L)[None, :] < n_pos[:, None])).sum(1) / n_pos).mean())}
    for k in ks:
        out[f"P@{k}" if k == 1 else f"Hit@{k}"] = float(rel[:, :k].any(1).mean())
        out[f"Recall@{k}"] = float((rel[:, :k].sum(1) / n_pos).mean())
    return out

def pair_metrics(S, y):
    """Mọi cặp bài: điểm = cosine, nhãn = cùng sự kiện hay không. Trả về (metrics, scores, labels)."""
    iu = np.triu_indices(len(y), k=1)
    s = S[iu]; lab = (y[iu[0]] == y[iu[1]]).astype(int)
    p, r, t = precision_recall_curve(lab, s)
    f1 = 2 * p * r / np.clip(p + r, 1e-12, None); i = int(np.argmax(f1[:-1]))
    m = {"pair_AP": float(average_precision_score(lab, s)), "pair_AUC": float(roc_auc_score(lab, s)),
         "pair_best_F1": float(f1[i]), "pair_best_thr": float(t[i]),
         "cos_same": float(s[lab == 1].mean()), "cos_diff": float(s[lab == 0].mean()),
         "pair_pos_rate": float(lab.mean())}
    return m, s, lab

def bcubed(pred, true):
    ct = pd.crosstab(pred, true).to_numpy().astype(float)
    n = ct.sum(); P = (ct ** 2 / ct.sum(1, keepdims=True)).sum() / n; R = (ct ** 2 / ct.sum(0, keepdims=True)).sum() / n
    return float(P), float(R), float(2 * P * R / (P + R))

def cluster_metrics(E, y, thr_grid=np.linspace(0.02, 0.9, 45)):
    """Agglomerative (average linkage, cosine). Chính: cắt đúng K = số cluster thật. Phụ: quét ngưỡng (oracle)."""
    K = len(np.unique(y))
    Z = linkage(pdist(E, "cosine"), "average")
    pred = fcluster(Z, K, "maxclust")
    h, c, v = homogeneity_completeness_v_measure(y, pred)
    bp, br, bf = bcubed(pred, y)
    out = {"K_true": K, "K_pred": int(len(set(pred))), "ARI": float(adjusted_rand_score(y, pred)),
           "NMI": float(normalized_mutual_info_score(y, pred)), "homogeneity": float(h), "completeness": float(c),
           "V-measure": float(v), "BCubed_P": bp, "BCubed_R": br, "BCubed_F1": bf}
    best = (-1.0, None, None)
    for t in thr_grid:
        p = fcluster(Z, t, "distance"); a = adjusted_rand_score(y, p)
        if a > best[0]: best = (float(a), float(t), int(len(set(p))))
    out.update({"ARI@best_thr(oracle)": best[0], "best_thr(dist)": best[1], "K_pred@best_thr": best[2]})
    return out

def evaluate_events(model, ev):
    """Trả về (res, extra). extra chỉ dùng để vẽ histogram cosine cặp cùng/khác sự kiện."""
    texts = ev["segmented_text"].tolist(); y = ev["cluster_label"].to_numpy()
    d = embed_unique_texts(model, texts)
    E = np.stack([d[t] for t in texts]); S = E @ E.T
    res = {}
    res.update(retrieval_metrics(S, y))
    pm, s, lab = pair_metrics(S, y); res.update(pm)
    res.update(cluster_metrics(E, y))
    rng = np.random.default_rng(0)
    diff = s[lab == 0]; diff = diff[rng.choice(len(diff), size=min(100_000, len(diff)), replace=False)]
    return res, {"s_same": s[lab == 1], "s_diff": diff}
# =====================================================================================================

if ENABLE_TEST:
    ev = load_events(TEST_PATH)
    _sz = ev["cluster_label"].value_counts()
    print(f"test sự kiện: {len(ev)} bài | {_sz.size} cluster | cỡ cluster min/median/max = {_sz.min()}/{int(_sz.median())}/{_sz.max()} | cluster 1 bài: {(_sz == 1).sum()}")
else:
    ev = None

def moving_average(x, w):
    x = np.asarray(x, dtype=float)
    if len(x) < 2: return x
    w = min(w, len(x)); c = np.cumsum(np.insert(x, 0, 0)); ma = (c[w:] - c[:-w]) / w
    return np.concatenate([np.cumsum(x[:w-1]) / np.arange(1, w), ma])

def plot_dashboard(hist, extra, train_losses):
    h = pd.DataFrame(hist); fig, axs = plt.subplots(3, 2, figsize=(15, 13))
    def lines(ax, keys, title):
        for k in keys: ax.plot(h["step"], h[k], marker="o", label=k)
        ax.set_title(title); ax.legend(); ax.grid(alpha=.3)
    lines(axs[0, 0], ["MAP", "MRR", "P@1", "Recall@10"], "Retrieval (mỗi bài là query)")
    lines(axs[0, 1], ["ARI", "NMI", "V-measure", "BCubed_F1"], "Clustering (cắt đúng K thật)")
    lines(axs[1, 0], ["pair_AP", "pair_best_F1"], "Cặp cùng sự kiện")
    lines(axs[1, 1], ["cos_same", "cos_diff"], "Cosine trung bình: cùng vs khác sự kiện")
    ax = axs[2, 0]
    lo = min(extra["s_same"].min(), extra["s_diff"].min()); hi = max(extra["s_same"].max(), extra["s_diff"].max())
    bins = np.linspace(lo, hi, 60)
    ax.hist(extra["s_diff"], bins=bins, density=True, alpha=.55, label="khác sự kiện (mẫu 100k)")
    ax.hist(extra["s_same"], bins=bins, density=True, alpha=.55, label="cùng sự kiện")
    ax.axvline(hist[-1]["pair_best_thr"], color="red", ls="--", lw=1, label="ngưỡng F1 tối ưu")
    ax.set_title(f"Phân phối cosine (step {h['step'].iloc[-1]})"); ax.legend(); ax.grid(alpha=.3)
    ax = axs[2, 1]
    if len(train_losses): ax.plot(moving_average(train_losses, MOVING_AVG_WINDOW))
    ax.set_title(f"Train loss (MA {MOVING_AVG_WINDOW})"); ax.set_xlabel("step"); ax.grid(alpha=.3)
    plt.tight_layout(); return fig

monitor_history, train_losses, val_history = [], [], []
dashboard_handle = None

def run_test_monitor(net, step):
    global dashboard_handle
    res, extra = evaluate_events(net, ev); res["step"] = step
    w = CFG.LOSS_LOG_WINDOW
    res["train_loss_avg"] = float(np.mean(train_losses[-w:])) if len(train_losses) else float("nan")
    loss_txt = f"loss{w}={res['train_loss_avg']:.4f} " if np.isfinite(res["train_loss_avg"]) else f"loss{w}=n/a "
    monitor_history.append(res)
    fig = plot_dashboard(monitor_history, extra, train_losses)
    if dashboard_handle is None: dashboard_handle = display(fig, display_id=True)
    else: dashboard_handle.update(fig)
    fig.savefig(os.path.join(OUTPUT_DIR, "test_monitor.png"), dpi=110)
    plt.close(fig)
    pd.DataFrame(monitor_history).to_csv(os.path.join(OUTPUT_DIR, "test_monitor.csv"), index=False)
    # ngưỡng cosine "cùng sự kiện" mới nhất (fit trên chính tập test -> chỉ mang tính tham khảo)
    with open(os.path.join(OUTPUT_DIR, "event_threshold.json"), "w", encoding="utf-8") as f:
        json.dump({"step": int(step), "pair_best_thr_cosine": res["pair_best_thr"], "pair_best_F1": res["pair_best_F1"],
                   "cluster_best_thr_distance": res["best_thr(dist)"]}, f, ensure_ascii=False, indent=2)
    tqdm.write(f"[step {step}] {loss_txt}MAP={res['MAP']:.4f} MRR={res['MRR']:.4f} P@1={res['P@1']:.4f} R@10={res['Recall@10']:.4f}"
               f" | pair_AP={res['pair_AP']:.4f} pair_F1={res['pair_best_F1']:.4f} cos(same/diff)={res['cos_same']:.3f}/{res['cos_diff']:.3f}"
               f" | ARI={res['ARI']:.4f} NMI={res['NMI']:.4f} BCubed_F1={res['BCubed_F1']:.4f} K_pred={res['K_pred']}/{res['K_true']}")
    return res


