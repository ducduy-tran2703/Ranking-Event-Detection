"""Sinh YAML v2: dịch đồng loạt mọi ngưỡng cosine của mỗi phương pháp lên Δ = L - ngưỡng chính cũ."""
import math, sys, yaml
from pathlib import Path
ROOT = Path(sys.argv[1]); SRC = ROOT/"experiments/news_event_streaming/configs"; OUT = ROOT/"experiments/news_event_streaming/configs/oldmodel_v4"
OUT.mkdir(parents=True, exist_ok=True)
COS = {  # tham số là ngưỡng cosine; khóa chính đứng đầu
 "p1_ustory": ["assignment_threshold", "seed_threshold", "seed_novelty_threshold"],
 "p2_newslens": ["edge_threshold", "merge_centroid_threshold", "interrupted_link_threshold"],
 "p3_dbstream": ["episode_assignment_threshold", "episode_min_average_cosine", "episode_macro_merge_threshold",
                 "post_merge_threshold", "merge_min_average_cosine"],
 "p4_cambi": ["assignment_threshold"],
}
cap = lambda x: round(min(x, 0.98), 4)
for name, keys in COS.items():
    base = yaml.safe_load((SRC/f"{name}.yaml").read_text(encoding="utf-8"))
    old = base["adapted_default"]
    for level in tuple(float(x) for x in sys.argv[2:]) or (0.82, 0.86, 0.90):
        new = dict(old); delta = level - old[keys[0]]
        for k in keys: new[k] = cap(old[k] + delta)
        if name == "p3_dbstream":  # bán kính ↔ cosine: cos = 1 - r²/2
            c = cap(1 - old["clustering_threshold"]**2/2 + delta)
            new["clustering_threshold"] = round(math.sqrt(2*(1-c)), 4)
        doc = dict(base); doc["adapted_default"] = new
        doc["v2_note"] = f"data/models/bkai_ft_v1_s44 (model cũ); mọi ngưỡng cosine +{delta:.2f} so với adapted_default gốc (mức {level})"
        (OUT/f"{name}_L{round(level*100)}.yaml").write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
        print(name, level, {k: new[k] for k in keys + (["clustering_threshold"] if name=="p3_dbstream" else [])})
