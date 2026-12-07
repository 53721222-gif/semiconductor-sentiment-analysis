#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
py="${PYTHON:-.venv/bin/python}"
case "${1:-}" in
  A) dataset=A ;;
  freeze-and-B)
    "$py" src/run_llm_eval_v2.py --dataset A --freeze-rules
    dataset=B ;;
  *) echo 'Usage: bash scripts/retest_v111.sh A|freeze-and-B' >&2; exit 2 ;;
esac
"$py" src/run_baselines_v2.py --dataset "$dataset"
for exp in full ablation_no_section ablation_no_antinoisy ablation_no_evidence b2_zero_shot; do
  "$py" src/run_llm_eval_v2.py --dataset "$dataset" --exp "$exp" --workers 2 --rpm 30
done
"$py" src/evaluate_text_v2.py --dataset "$dataset" --exp all --offline
