#!/usr/bin/env bash
# Separate runtime probe, then persistent full training and validation comparison.
set -euo pipefail

pair_worker=0
if [[ "${1:-}" == "--worker" ]]; then
  pair_worker=1
  shift
fi
pair_mode="${1:-smoke}"
if [[ "$#" -gt 1 || ( "$pair_mode" != "smoke" && "$pair_mode" != "train" && "$pair_mode" != "status" ) ]]; then
  printf '사용법: bash start_review_label_pair.sh [smoke|train|status]\n' >&2
  exit 2
fi
pair_tools="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
pair_runner="$pair_tools/run_review_label_pair.py"
pair_python="${YOUTOPIA_PAIR_PYTHON:-/data/youtopia-venv/bin/python}"
pair_code="${YOUTOPIA_PAIR_CODE:-/data/youtopia-code/YOUTOPIA_Review_Auxiliary_20261129}"
pair_run="${YOUTOPIA_PAIR_RUN:-/data/youtopia-private/run-r3-label-pair-20261129}"
pair_reference="${YOUTOPIA_PAIR_REFERENCE:-/data/youtopia-private/run-r3-sparse-e10-20261129}"
pair_base="${YOUTOPIA_PAIR_BASE:-/data/youtopia-private/safe-base}"
pair_lock="${YOUTOPIA_PAIR_LOCK:-/data/youtopia-private/review-training.lock}"
pair_launch="$pair_run/train-launch"

if [[ "$pair_mode" == "status" ]]; then
  if [[ -f "$pair_launch/exit_code" ]]; then
    printf '학습·비교 종료 코드: '
    cat "$pair_launch/exit_code"
  elif [[ -f "$pair_launch/pid" ]]; then
    printf '학습·비교 PID: '
    cat "$pair_launch/pid"
    printf '종료 코드는 아직 기록되지 않았습니다.\n'
  else
    printf '본 학습 실행 기록이 없습니다.\n'
  fi
  if [[ -f "$pair_launch/output.log" ]]; then
    tail -n 20 "$pair_launch/output.log"
  fi
  exit 0
fi

[[ -x "$pair_python" ]] || { printf 'Python 가상환경을 찾을 수 없습니다: %s\n' "$pair_python" >&2; exit 2; }
command -v flock >/dev/null || { printf 'flock 명령이 필요합니다.\n' >&2; exit 2; }

if [[ "$pair_worker" == 1 ]]; then
  [[ "$pair_mode" == "train" ]] || exit 2
  set +e
  (
    set -e
    exec 9>"$pair_lock"
    flock -n 9
    "$pair_python" -u "$pair_runner" --stage train --out "$pair_run"
    "$pair_python" -u "$pair_runner" --stage compare --out "$pair_run"
  )
  pair_exit=$?
  set -e
  printf '%s\n' "$pair_exit" > "$pair_launch/exit_code"
  exit "$pair_exit"
fi

if [[ "$pair_mode" == "smoke" ]]; then
  if [[ -e "$pair_run" ]]; then
    printf '기존 실행 폴더를 보존합니다: %s\n' "$pair_run" >&2
    printf '로그를 확인하고, 재실험에는 새 YOUTOPIA_PAIR_RUN 경로를 사용해주세요.\n' >&2
    exit 2
  fi
  exec 9>"$pair_lock"
  flock -n 9 || { printf '다른 학습이 GPU 실행 잠금을 사용 중입니다.\n' >&2; exit 2; }
  "$pair_python" -u "$pair_runner" --stage prepare --out "$pair_run" \
    --code "$pair_code" --reference-run "$pair_reference" --base "$pair_base" \
    --device cuda --epochs 10 --batch-size 4 --leaf-chunk-size 8 --pair-batch-size 8
  "$pair_python" -u "$pair_runner" --stage check --out "$pair_run"
  "$pair_python" -u "$pair_runner" --stage smoke --out "$pair_run"
  printf '작은 GPU 실행이 끝났습니다. smoke/report.json의 메모리와 시간 추정을 확인해주세요.\n'
  exit 0
fi

"$pair_python" -u "$pair_runner" --stage check --out "$pair_run"
if [[ -e "$pair_launch" || -e "$pair_run/train.CLAIM.json" || -e "$pair_run/model" ]]; then
  printf '기존 본 학습 기록을 보존합니다. status와 로그를 확인해주세요: %s\n' "$pair_run" >&2
  exit 2
fi
if [[ ! -f "$pair_run/smoke/report.json" ]]; then
  printf '먼저 작은 GPU 실행을 완료해야 합니다: bash start_review_label_pair.sh smoke\n' >&2
  exit 2
fi
mkdir "$pair_launch"
nohup bash "$pair_tools/start_review_label_pair.sh" --worker train \
  > "$pair_launch/output.log" 2>&1 < /dev/null &
pair_pid=$!
printf '%s\n' "$pair_pid" > "$pair_launch/pid"
printf '항목 설명 조건 본 학습 PID: %s\n로그: %s/output.log\n' "$pair_pid" "$pair_launch"
printf '원래 기반 모델에서 새로 학습한 뒤 검증 비교를 실행합니다. 오류가 나면 중단합니다.\n'
