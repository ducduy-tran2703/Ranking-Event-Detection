"""Lấy mẫu mù 50 cặp cùng cụm / phương pháp từ run v4 (model cũ L84) đã chọn (chọn cặp theo bài: bài ngẫu nhiên trong cụm>=2, bạn ngẫu nhiên cùng cụm).
Dùng: sample_v2.py DB OUT_DIR P1=run P2=run P3=run P4=run"""
import sqlite3, sys, json, random
import pandas as pd
db, out = sys.argv[1], sys.argv[2]; runs = dict(a.split("=") for a in sys.argv[3:])
c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
rng = random.Random(20261204)
art = None; pairs = []
for m, run in runs.items():
    if art is None:
        art = pd.read_sql("select article_id,source,title,sapo,published_at from articles where dataset=(select dataset from runs where run_id=?)", c, params=(run,)).set_index("article_id")
    h = pd.read_sql("select article_id,cycle,cluster_id,status from article_history where run_id=?", c, params=(run,))
    fin = h.sort_values("cycle").groupby("article_id").tail(1)
    fin = fin[fin.status == "assigned"]
    groups = {k: list(v) for k, v in fin.groupby("cluster_id").article_id}
    multi = sorted(a for a in fin.article_id if len(groups[fin.set_index("article_id").cluster_id[a]]) >= 2) if False else None
    cl = fin.set_index("article_id").cluster_id
    elig = sorted(a for a, k in cl.items() if len(groups[k]) >= 2)
    seen = set()
    while len([p for p in pairs if p["method"] == m]) < 50:
        a = rng.choice(elig); k = cl[a]; b = rng.choice([x for x in groups[k] if x != a])
        key = tuple(sorted((a, b)))
        if key in seen: continue
        seen.add(key); pairs.append({"method": m, "run": run, "cluster": k, "size": len(groups[k]), "a": key[0], "b": key[1]})
rng.shuffle(pairs)
for i, p in enumerate(pairs): p["pair"] = i
pd.DataFrame(pairs).to_csv(f"{out}/v4_pairs_key.csv", index=False)
with open(f"{out}/v4_blind.txt", "w", encoding="utf-8") as f:
    for p in pairs:
        f.write(f"## {p['pair']}\n")
        for x in (p["a"], p["b"]):
            r = art.loc[x]
            f.write(f"- [{r.published_at[:16]} {r.source}] {r.title} | {str(r.sapo)[:260]}\n")
print(len(pairs))
