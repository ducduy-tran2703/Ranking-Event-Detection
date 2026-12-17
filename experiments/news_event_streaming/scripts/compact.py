import re, sys
rows = {}
for l in open(sys.argv[1], encoding="utf8"):
    if l.startswith("run ") and "v" in l: names = l.split()[1:]; continue
    k = l[:19].strip()
    if k in ("clusters>=2","unassigned","singleton","max","dur_med_d","share>7d","J=rec2-fm0"):
        rows[k] = l[19:].split()
    elif k in ("cocl_lab2","cocl_lab0"):
        rows[k] = re.findall(r"(\d\.\d+) \[", l)
print(f"{'run':18s} rec2  fm0   J      max  unassg  single  clust  dur_med >7d")
for i, n in enumerate(names):
    g = lambda k: rows[k][i]
    print(f"{n:18s} {g('cocl_lab2'):5s} {g('cocl_lab0'):5s} {g('J=rec2-fm0'):6s} {g('max'):5s} {g('unassigned'):7s} {g('singleton'):7s} {g('clusters>=2'):6s} {g('dur_med_d'):7s} {g('share>7d')}")
