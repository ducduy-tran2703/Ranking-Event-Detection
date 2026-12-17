import sqlite3, sys, re
import pandas as pd
db = sys.argv[1]; runs = dict(a.split("=") for a in sys.argv[2:])
c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
first = next(iter(runs.values()))
art = pd.read_sql("select article_id,source,title,published_at from articles where dataset=(select dataset from runs where run_id=?)", c, params=(first,)).set_index("article_id")
art["t"] = pd.to_datetime(art.published_at, format="ISO8601", utc=True).dt.tz_convert("Asia/Ho_Chi_Minh")
fin = {}
for m, r in runs.items():
    h = pd.read_sql("select article_id,cycle,cluster_id,status from article_history where run_id=?", c, params=(r,))
    fin[m] = h.sort_values("cycle").groupby("article_id").tail(1).set_index("article_id")
EV = {
 "Thăm Nga 6-11/9": (r"Liên bang Nga|LB Nga|Putin|Moscow|Mishustin|Việt Nam ?- ?Nga|Nga ?- ?Việt", "2026-09-05", "2026-09-12"),
 "Thăm Pháp 9-13/9": (r"Pháp|Macron|Paris", "2026-09-08", "2026-09-15"),
 "Vua Thái Lan": (r"Nhà vua Thái Lan|Quốc vương Thái Lan|Vua Thái|Hoàng hậu Thái Lan", "2026-01-01", "2026-12-31"),
 "Thi lại Tuyên Quang": (r"Tuyên Quang.*(thi|điểm|thí sinh)|(thi|điểm|thí sinh).*Tuyên Quang", "2026-06-01", "2026-09-30"),
 "CTQH thăm Mông Cổ": (r"Mông Cổ", "2026-09-04", "2026-09-14"),
 "ASEAN Cup 2026": (r"ASEAN Cup 2026|ASEAN Championship 2026|ASEAN Cup|ASEAN Championship", "2026-07-01", "2026-09-30"),
 "Giá vàng (định kỳ)": (r"^Giá vàng hôm nay", "2026-01-01", "2026-12-31"),
}
for name, (pat, a, b) in EV.items():
    rx = re.compile(pat)
    kw = art[art.title.str.contains(rx) & (art.t >= pd.Timestamp(a, tz="Asia/Ho_Chi_Minh")) & (art.t <= pd.Timestamp(b, tz="Asia/Ho_Chi_Minh") + pd.Timedelta(days=1))]
    print(f"\n##### {name}: {len(kw)} bài khớp từ khoá")
    for m in runs:
        f = fin[m].reindex(kw.index); asg = f[f.status == "assigned"]
        cnt = asg.cluster_id.value_counts()
        multi = [k for k in cnt.index if (fin[m].cluster_id == k).sum() >= 2]
        line = f"  {m}: chưa gán/expired/noise {int((f.status != 'assigned').sum())}, cụm chứa {len(cnt)} (cụm>=2: {len(multi)})"
        if len(cnt):
            top = cnt.index[0]; mem = fin[m].index[(fin[m].cluster_id == top) & (fin[m].status == "assigned")]
            d = art.loc[mem].sort_values("t"); off = d[~d.title.str.contains(rx)]
            line += f" | cụm lớn nhất {top}: {cnt.iloc[0]}/{len(d)} bài khớp, {d.t.min():%d/%m}→{d.t.max():%d/%m}"
            print(line)
            for aid, r in off.head(4).iterrows(): print(f"      lạc: {aid[:10]} {r.t:%d/%m} {r.title[:90]}")
            sizes = sorted(((cnt[k], (fin[m].cluster_id == k).sum()) for k in cnt.index[:6]), reverse=True)
            print(f"      6 cụm đầu (khớp/size): {sizes}")
        else: print(line)
