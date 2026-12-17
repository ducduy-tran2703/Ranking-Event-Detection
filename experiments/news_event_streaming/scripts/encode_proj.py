"""Mã hoá silver_demo bằng tuananh_model backbone (mean pool, chưa chuẩn hoá) rồi qua proj_head
(ReLU và GELU), L2-normalize 256 chiều, đệm 0 lên 768 và ghi cache theo đúng định dạng data.py."""
import hashlib, json, sqlite3, sys, time
from pathlib import Path
import numpy as np, torch
from pyvi import ViTokenizer
from sentence_transformers import SentenceTransformer
sys.path.insert(0, ".")
from experiments.news_event_streaming.data import load_articles, inspect_model, _embedding_text, _CACHE_SCHEMA
M = Path("outputs/news_event_streaming/models"); OUT = Path("outputs/news_event_streaming/v2")
arts, _ = load_articles([Path("data/legacy/clean_silver/silver_demo.jsonl")])
print("articles", len(arts), flush=True)
raw_path = OUT / "pooled_raw.npy"
if raw_path.exists():
    pooled = np.load(raw_path)
else:
    st = SentenceTransformer(str(M / "tuananh_st"), device="cpu", local_files_only=True)
    texts = [ViTokenizer.tokenize(_embedding_text(a)) for a in arts]
    t = time.time(); parts = []
    for s in range(0, len(texts), 512):
        parts.append(st.encode(texts[s:s+512], batch_size=32, normalize_embeddings=False, convert_to_numpy=True))
        print(f"{s+512}/{len(texts)} {time.time()-t:.0f}s", flush=True)
    pooled = np.concatenate(parts).astype(np.float32); np.save(raw_path, pooled)
sd = torch.load("tuananh_model/proj_head.pt", map_location="cpu", weights_only=True)
x = torch.from_numpy(pooled)
db = sqlite3.connect(OUT / "embeddings_proj.sqlite3"); db.execute("PRAGMA journal_mode=WAL"); db.executescript(_CACHE_SCHEMA)
hashes = [hashlib.sha256(_embedding_text(a).encode()).hexdigest() for a in arts]
for act_name, act in [("relu", torch.relu), ("gelu", torch.nn.functional.gelu)]:
    h = torch.nn.functional.linear(act(torch.nn.functional.linear(x, sd["0.weight"], sd["0.bias"])), sd["2.weight"], sd["2.bias"])
    v = torch.nn.functional.normalize(h, dim=1).numpy()
    v = np.concatenate([v, np.zeros((len(v), 512), np.float32)], 1).astype("<f4")
    meta = inspect_model(M / f"tuananh_st_proj_{act_name}"); key = meta["fingerprint"]
    with db:
        db.execute("INSERT OR REPLACE INTO model_versions VALUES (?,?)", (key, json.dumps(meta)))
        db.executemany("INSERT OR REPLACE INTO embeddings VALUES (?,?,?,?,?)",
                       [(key, a.article_id, hh, row.tobytes(), "cpu") for a, hh, row in zip(arts, hashes, v)])
    print(act_name, key[:12], "written", len(v), flush=True)
