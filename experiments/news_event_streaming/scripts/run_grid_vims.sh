#!/bin/sh
# 4 phương pháp x 2 model x 7 ngưỡng trên VIMS (thời gian giả, INIT 1000)
cd "$(dirname "$0")/../../.." || exit 1   # gốc repo
PY=.venv/Scripts/python.exe; OUT=outputs/news_event_streaming/vims
for spec in old:data/models/bkai_ft_v1_s44 new:outputs/news_event_streaming/models/tuananh_st; do
  n=${spec%%:*}; model=${spec#*:}
  for ms in p1:p1_ustory p2:p2_newslens p3:p3_dbstream p4:p4_cambi; do
    m=${ms%%:*}; f=${ms#*:}
    for L in 66 70 74 78 82 86 90; do
      id="vims-$n-$m-L$L"
      $PY -W ignore -X utf8 -m experiments.news_event_streaming run --method $m --run-id $id --init-size 1000 \
        --config experiments/news_event_streaming/configs/vims_test/${f}_L$L.yaml \
        --dataset $OUT/vims_silver.jsonl --model $model --cache $OUT/emb_$n.sqlite3 --db $OUT/replay_vims.sqlite > $OUT/run_$id.log 2>&1
      echo "$id exit=$?"
    done
  done
done
