"""So sánh biểu diễn trên tập CHỌN (340 cặp demo offline), không dùng tập đo 280 cặp streaming."""
import json, sys, unicodedata, warnings
warnings.filterwarnings("ignore")
import numpy as np, pandas as pd, torch
from pathlib import Path
from sklearn.metrics import roc_auc_score, average_precision_score
from transformers import AutoTokenizer, AutoModel
from pyvi import ViTokenizer
from sentence_transformers import SentenceTransformer
ROOT = Path(sys.argv[1])
pairs = pd.read_csv(ROOT/"outputs/experiments/audit_llm_pairs.csv")
ids = set(pairs.article_a) | set(pairs.article_b)
arts = {}
with open(ROOT/"data/legacy/clean_silver/silver_demo.jsonl", encoding="utf-8") as f:
    for line in f:
        r = json.loads(line)
        if r["article_id"] in ids: arts[r["article_id"]] = r
pairs = pairs[pairs.article_a.isin(arts) & pairs.article_b.isin(arts)].copy()
order = sorted(ids & arts.keys())
texts = [ViTokenizer.tokenize(unicodedata.normalize("NFC", f"{arts[i]['title']}. {arts[i]['sapo']}")) for i in order]
print("pairs", len(pairs), "labels", pairs.label.value_counts().to_dict(), "articles", len(order))
tok = AutoTokenizer.from_pretrained(str(ROOT/"outputs/news_event_streaming/models/tuananh_st"))
mod = AutoModel.from_pretrained(str(ROOT/"tuananh_model")).eval()
pooled = []
with torch.no_grad():
    for s in range(0, len(texts), 32):
        b = tok(texts[s:s+32], padding=True, truncation=True, max_length=256, return_tensors="pt")
        h = mod(**b).last_hidden_state; m = b["attention_mask"].unsqueeze(-1).float()
        pooled.append((h*m).sum(1)/m.sum(1))
pooled = torch.cat(pooled)
sd = torch.load(ROOT/"tuananh_model/proj_head.pt", map_location="cpu", weights_only=True)
def proj(x, act):
    return torch.nn.functional.linear(act(torch.nn.functional.linear(x, sd["0.weight"], sd["0.bias"])), sd["2.weight"], sd["2.bias"])
reps = {"new_backbone_mean": pooled,
        "new_proj_relu": proj(pooled, torch.relu),
        "new_proj_gelu": proj(pooled, torch.nn.functional.gelu)}
old = SentenceTransformer(str(ROOT/"data/models/bkai_ft_v1_s44"), device="cpu", local_files_only=True)
reps["old_model"] = torch.tensor(old.encode(texts, batch_size=32))
idx = {a: k for k, a in enumerate(order)}
ia = pairs.article_a.map(idx).values; ib = pairs.article_b.map(idx).values
y2 = (pairs.label == 2).values
out = {}
for name, v in reps.items():
    v = torch.nn.functional.normalize(v.float(), dim=1).numpy()
    cos = (v[ia]*v[ib]).sum(1)
    pairs[name] = cos
    print(f"{name:18s} AUC(2 vs 0/1)={roc_auc_score(y2,cos):.3f} AP={average_precision_score(y2,cos):.3f} "
          f"median cos | lab2={np.median(cos[pairs.label==2]):.3f} lab1={np.median(cos[pairs.label==1]):.3f} lab0={np.median(cos[pairs.label==0]):.3f}")
pairs.to_csv(Path(sys.argv[2]), index=False)
