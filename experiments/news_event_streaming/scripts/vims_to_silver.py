"""VIMS parquet -> JSONL hợp đồng Silver cho bộ replay. VIMS không có ngày đăng: xáo trộn (seed 20261204)
rồi gán published_at giả, cách nhau 2 phút từ 2020-01-01T00:00+07:00. URL giả https://vims.local/<id>."""
import hashlib, json
from datetime import datetime, timedelta, timezone
import numpy as np, pandas as pd
d = pd.read_parquet("test_set/vims_articles_vims_articles_dataset.parquet")
order = np.random.default_rng(20261204).permutation(len(d))
t0 = datetime(2020, 1, 1, tzinfo=timezone(timedelta(hours=7)))
out, gold = [], []
for k, i in enumerate(order):
    r = d.iloc[i]; url = f"https://vims.local/{int(r.article_id)}"; aid = hashlib.sha256(url.encode()).hexdigest()
    out.append({"article_id": aid, "url": url, "source": "vims", "category": "", "title": r.title, "sapo": r.sapo or "",
                "author": "", "published_at": (t0 + timedelta(minutes=2*k)).isoformat(), "content_text": "", "dup_group_id": ""})
    gold.append({"article_id": aid, "vims_id": int(r.article_id), "cluster_label": int(r.cluster_label)})
with open("outputs/news_event_streaming/vims/vims_silver.jsonl", "w", encoding="utf-8") as f:
    for o in out: f.write(json.dumps(o, ensure_ascii=False) + "\n")
pd.DataFrame(gold).to_csv("outputs/news_event_streaming/vims/vims_gold.csv", index=False)
print(len(out))
