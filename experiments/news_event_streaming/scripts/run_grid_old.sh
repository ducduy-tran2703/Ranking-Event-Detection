#!/bin/sh
# Lưới ngưỡng cho model cũ (data/models/bkai_ft_v1_s44) trên silver_demo
cd "$(dirname "$0")/../../.." || exit 1   # gốc repo
PY=.venv/Scripts/python.exe
OUT=outputs/news_event_streaming/v4_old
for spec in p1:p1_ustory p2:p2_newslens p3:p3_dbstream p4:p4_cambi; do
  m=${spec%%:*}; f=${spec#*:}
  for L in 76 78 80 82 84 86 88; do
    id="v4-old-$m-L$L"
    echo "=== $id $(date +%T)"
    $PY -W ignore -X utf8 -m experiments.news_event_streaming run --method $m --run-id $id \
      --config experiments/news_event_streaming/configs/oldmodel_v4/${f}_L$L.yaml \
      --dataset data/legacy/clean_silver/silver_demo.jsonl --model data/models/bkai_ft_v1_s44 \
      --cache $OUT/embeddings.sqlite3 --db $OUT/replay_v4_old.sqlite > $OUT/run_$id.log 2>&1
    echo "exit=$? $(date +%T)"
  done
done
