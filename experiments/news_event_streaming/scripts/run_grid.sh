#!/bin/sh
# Chạy 12 run (4 phương pháp × 3 mức ngưỡng) trên silver_demo + tuananh_model
cd "$(dirname "$0")/../../.." || exit 1   # gốc repo
PY=.venv/Scripts/python.exe
OUT=outputs/news_event_streaming/v2
for spec in p1:p1_ustory p2:p2_newslens p3:p3_dbstream p4:p4_cambi; do
  m=${spec%%:*}; f=${spec#*:}
  for L in 82 86 90; do
    id="v2-$m-L$L"
    echo "=== $id $(date +%T)"
    $PY -W ignore -X utf8 -m experiments.news_event_streaming run --method $m --run-id $id \
      --config experiments/news_event_streaming/configs/tuananh_v2/${f}_L$L.yaml \
      --dataset data/legacy/clean_silver/silver_demo.jsonl --model $OUT/../models/tuananh_st \
      --cache $OUT/embeddings.sqlite3 --db $OUT/replay_v2.sqlite > $OUT/run_$id.log 2>&1
    echo "exit=$? $(date +%T)"; tail -3 $OUT/run_$id.log | cut -c1-300
  done
done
