import sqlite3, numpy as np, pandas as pd
from sklearn.metrics import roc_auc_score
def load(p):
    c=sqlite3.connect(p); d={}
    for a,v in c.execute("select article_id, vector from embeddings"):
        x=np.frombuffer(v,dtype=np.float32); d[a]=x/np.linalg.norm(x)
    return d
old=load("outputs/news_event_streaming/embeddings.sqlite3"); new=load("outputs/news_event_streaming/v2/embeddings.sqlite3")
print("dims", len(next(iter(old.values()))), len(next(iter(new.values()))))
A="outputs/news_event_streaming/"
sets={}
e=pd.read_csv(A+"audit/audit_pairs.csv"); e=e.rename(columns={"article_a":"a","article_b":"b"})
sets["eval280 (all)"]=e; sets["eval pool (neutral)"]=e[e.sample_set=="pool"]
sets["eval non-pool (from OLD clusters)"]=e[e.sample_set!="pool"]
sets["v2 blind 200 (from NEW clusters)"]=pd.read_csv(A+"v2/audit/v2_audit_pairs.csv")
s=pd.read_csv(A+"v2/audit/select_pairs_cos.csv").rename(columns={"article_a":"a","article_b":"b"})
sets["select340 (tuning)"]=s
rng=np.random.default_rng(1)
for name,df in sets.items():
    df=df[df.a.isin(old)&df.a.isin(new)&df.b.isin(old)&df.b.isin(new)]
    y=(df.label==2).values
    co=np.array([old[a]@old[b] for a,b in zip(df.a,df.b)]); cn=np.array([new[a]@new[b] for a,b in zip(df.a,df.b)])
    ao,an=roc_auc_score(y,co),roc_auc_score(y,cn); ds=[]
    for _ in range(2000):
        i=rng.integers(0,len(y),len(y))
        if y[i].all() or (~y[i]).all(): continue
        ds.append(roc_auc_score(y[i],cn[i])-roc_auc_score(y[i],co[i]))
    lo,hi=np.percentile(ds,[2.5,97.5])
    print(f"{name:36s} n={len(y):3d} pos={y.sum():3d}  AUC old={ao:.3f} new={an:.3f}  new-old={an-ao:+.3f} [{lo:+.3f},{hi:+.3f}]")
