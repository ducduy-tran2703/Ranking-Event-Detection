#!/bin/sh
# Lưới ngưỡng cho tuananh_model + proj_head (ReLU / GELU) trên silver_demo
cd "$(dirname "$0")/../../.." || exit 1   # gốc repo
PY=.venv/Scripts/python.exe
OUT=outputs/news_event_streaming/v2
for act in relu gelu; do
  if [ $act = relu ]; then LEVELS="70 74 78 82 86"; else LEVELS="62 66 70 74 78 82"; fi
  for spec in p1:p1_ustory p2:p2_newslens p3:p3_dbstream p4:p4_cambi; do
    m=${spec%%:*}; f=${spec#*:}
    for L in $LEVELS; do
      id="v3-$act-$m-L$L"
      echo "=== $id $(date +%T)"
      $PY -W ignore -X utf8 -m experiments.news_event_streaming run --method $m --run-id $id \
        --config experiments/news_event_streaming/configs/tuananh_v3_proj/${f}_L$L.yaml \
        --dataset data/legacy/clean_silver/silver_demo.jsonl --model $OUT/../models/tuananh_st_proj_$act \
        --cache $OUT/embeddings_proj.sqlite3 --db $OUT/replay_v3_proj.sqlite > $OUT/run_$id.log 2>&1
      echo "exit=$? $(date +%T)"; tail -2 $OUT/run_$id.log | cut -c1-200
    done
  done
done
