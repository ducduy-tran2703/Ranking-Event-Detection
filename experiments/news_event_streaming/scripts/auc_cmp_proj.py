import sqlite3, numpy as np, pandas as pd
from sklearn.metrics import roc_auc_score
def load(p):
    c=sqlite3.connect(p); d={}
    for a,v in c.execute("select article_id, vector from embeddings"):
        x=np.frombuffer(v,dtype=np.float32); d[a]=x/np.linalg.norm(x)
    return d
old=load("outputs/news_event_streaming/embeddings.sqlite3"); new=load("outputs/news_event_streaming/v2/embeddings.sqlite3")
import sqlite3 as _s
def loadk(p,act):
    c=_s.connect(p); d={}
    keys=[k for k,m in c.execute("select model_key,metadata_json from model_versions") if "proj_"+act in m]
    for a,v in c.execute("select article_id,vector from embeddings where model_key=?",(keys[0],)): d[a]=np.frombuffer(v,dtype=np.float32)
    return d
relu=loadk("outputs/news_event_streaming/v2/embeddings_proj.sqlite3","relu"); gelu=loadk("outputs/news_event_streaming/v2/embeddings_proj.sqlite3","gelu")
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
print("---- 4 biểu diễn, AUC (cặp cùng sự kiện vs còn lại); hiệu so với backbone [CI 95%]")
reps={"old":old,"backbone":new,"proj_relu":relu,"proj_gelu":gelu}
for name,df in sets.items():
    df=df[df.a.isin(old)&df.b.isin(old)&df.a.isin(new)&df.b.isin(new)]
    y=(df.label==2).values
    cs={k:np.array([r[a]@r[b] for a,b in zip(df.a,df.b)]) for k,r in reps.items()}
    line=f"{name:36s} n={len(y)} "
    for k in reps:
        line+=f"{k}={roc_auc_score(y,cs[k]):.3f} "
    for k in ("proj_relu","proj_gelu"):
        ds=[]
        for _ in range(2000):
            i=rng.integers(0,len(y),len(y))
            if y[i].all() or (~y[i]).all(): continue
            ds.append(roc_auc_score(y[i],cs[k][i])-roc_auc_score(y[i],cs["backbone"][i]))
        lo,hi=np.percentile(ds,[2.5,97.5]); line+=f"| {k}-bb={np.mean(ds):+.3f}[{lo:+.3f},{hi:+.3f}] "
    print(line)
# thang cosine: cặp ngẫu nhiên
ids=list(relu); r=np.random.default_rng(0); ia=r.integers(0,len(ids),20000); ib=r.integers(0,len(ids),20000)
for k,rep in reps.items():
    c=np.array([rep[ids[i]]@rep[ids[j]] for i,j in zip(ia,ib) if ids[i] in rep and ids[j] in rep])
    print(k,"random median",round(float(np.median(c)),3),"share>=0.78",round(float((c>=0.78).mean()*100),3),"%")
