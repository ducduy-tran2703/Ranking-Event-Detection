#!/bin/sh
# P0 (agglo-48h + reconcile của worker dev) trên silver_demo, cùng quy trình với P1–P4 ở phần A:
# mô hình cũ 0,75–0,87 (0,83 = đang triển khai), mô hình mới 0,58–0,86 (mở rộng vì cực đại J ban đầu nằm ở mép lưới); chọn ngưỡng trên tập chọn chon_340 (quy trình B).
cd "$(dirname "$0")/../../.." || exit 1   # gốc repo
PY=.venv/Scripts/python.exe
CFG=experiments/news_event_streaming/configs/p0_agglo_window.yaml
run() {  # $1 run_id  $2 ngưỡng  $3 model  $4 thư mục ra  $5 db
  echo "=== $1 $(date +%T)"
  $PY -W ignore -X utf8 -m experiments.news_event_streaming run --method p0 --run-id $1 --config $CFG --set threshold=$2 \
    --dataset data/legacy/clean_silver/silver_demo.jsonl --model $3 --cache $4/embeddings.sqlite3 --db $4/$5 > $4/run_$1.log 2>&1
  echo "exit=$? $(date +%T)"; tail -2 $4/run_$1.log | cut -c1-200
}
OLD=outputs/news_event_streaming/v4_old; NEW=outputs/news_event_streaming/v2
for T in 83 75 77 79 81 85 87; do run v4-old-p0-T$T 0.$T data/models/bkai_ft_v1_s44 $OLD replay_v4_old.sqlite; done
for T in 58 62 66 70 74 78 82 86; do run v2-p0-T$T 0.$T $NEW/../models/tuananh_st $NEW replay_v2.sqlite; done
