#!/usr/bin/env bash
# Reuse the sealed V2 silver checkpoint; change the final human loss cap only.
set -euo pipefail
umask 077

precision_worker=0
if [[ "${1:-}" == "--worker" ]]; then
  precision_worker=1
  shift
fi
precision_mode="${1:-status}"
if [[ "$#" -gt 1 || ! "$precision_mode" =~ ^(prepare|check|smoke|train|status|diagnose|compare)$ ]]; then
  printf '사용법: bash start_review_precision_pair.sh [prepare|check|smoke|train|status|diagnose|compare]\n' >&2
  exit 2
fi
precision_tools="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
precision_python="${YOUTOPIA_PRECISION_PYTHON:-/data/youtopia-venv/bin/python}"
precision_source="${YOUTOPIA_PRECISION_SOURCE:-/data/youtopia-private/run-r3-silver-pair-v2-20261129}"
precision_run="${YOUTOPIA_PRECISION_RUN:-/data/youtopia-private/run-r3-precision-cap5-20261130}"
precision_lock="${YOUTOPIA_PRECISION_LOCK:-/data/youtopia-private/review-training.lock}"
precision_runner="$precision_tools/run_review_precision_pair.py"
precision_diagnostic="$precision_tools/diagnose_review_precision.py"
precision_launch="$precision_run/train-launch"

if [[ "$precision_mode" == "status" ]]; then
  if [[ -f "$precision_launch/exit_code" ]]; then
    printf '사람 검수본 재학습·비교·진단 종료 코드: '
    cat "$precision_launch/exit_code"
  elif [[ -f "$precision_launch/pid" ]]; then
    printf '사람 검수본 재학습 PID: '
    cat "$precision_launch/pid"
    printf '종료 코드는 아직 기록되지 않았습니다.\n'
  else
    printf '새 재학습 실행 기록이 없습니다.\n'
  fi
  if [[ -f "$precision_launch/output.log" ]]; then
    tail -n 25 "$precision_launch/output.log"
  fi
  exit 0
fi

[[ -x "$precision_python" ]] || { printf 'Python 가상환경을 찾을 수 없습니다: %s\n' "$precision_python" >&2; exit 2; }
if [[ "$precision_mode" == "diagnose" ]]; then
  # Cached scores and predictions only: no model, GPU, or final-test access.
  "$precision_python" -u "$precision_diagnostic" --run "$precision_source" --summary
  exit 0
fi
if [[ "$precision_mode" == "check" ]]; then
  "$precision_python" -u "$precision_runner" --stage check --out "$precision_run"
  exit 0
fi
if [[ "$precision_mode" == "compare" ]]; then
  "$precision_python" -u "$precision_runner" --stage compare --out "$precision_run"
  exit 0
fi

command -v flock >/dev/null || { printf 'flock 명령이 필요합니다.\n' >&2; exit 2; }
if [[ "$precision_worker" == 1 ]]; then
  [[ "$precision_mode" == "train" && -d "$precision_launch" ]] || exit 2
  flock -n 9 || { printf '상속된 GPU 실행 잠금이 없습니다.\n' >&2; exit 2; }
  trap 'precision_exit=$?; trap - EXIT; printf "%s\n" "$precision_exit" > "$precision_launch/exit_code"' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  "$precision_python" -u "$precision_runner" --stage check --out "$precision_run" --require-smoke
  "$precision_python" -u "$precision_runner" --stage train --out "$precision_run"
  "$precision_python" -u "$precision_runner" --stage compare --out "$precision_run"
  "$precision_python" -u "$precision_diagnostic" --run "$precision_source" \
    --candidate-run "$precision_run" --out "$precision_run/diagnostics" --summary
  exit 0
fi

exec 9>"$precision_lock"
flock -n 9 || { printf '다른 학습이 GPU 실행 잠금을 사용 중입니다.\n' >&2; exit 2; }
if [[ "$precision_mode" == "prepare" ]]; then
  "$precision_python" -u "$precision_runner" --stage prepare --source-run "$precision_source" \
    --out "$precision_run" --positive-weight-cap 5
  exit 0
fi
if [[ "$precision_mode" == "smoke" ]]; then
  if [[ -e "$precision_run/smoke.CLAIM.json" || -e "$precision_run/smoke" ]]; then
    printf '기존 작은 실행 기록을 보존합니다. 새 실험에는 다른 실행 경로가 필요합니다: %s\n' "$precision_run" >&2
    exit 2
  fi
  if [[ ! -e "$precision_run" ]]; then
    "$precision_python" -u "$precision_runner" --stage prepare --source-run "$precision_source" \
      --out "$precision_run" --positive-weight-cap 5
  fi
  "$precision_python" -u "$precision_runner" --stage check --out "$precision_run"
  "$precision_python" -u "$precision_runner" --stage smoke --out "$precision_run"
  printf '새 손실 가중치의 작은 GPU 실행이 끝났습니다. PASS와 실제 처리 시간을 확인해주세요.\n'
  printf '학습 시작은 별도 train 명령입니다. 작은 실행의 가중치는 저장·재사용하지 않습니다.\n'
  exit 0
fi

if [[ -e "$precision_launch" || -e "$precision_run/train.CLAIM.json" || -e "$precision_run/model" ]]; then
  printf '기존 재학습 기록을 보존합니다. status를 확인해주세요: %s\n' "$precision_run" >&2
  exit 2
fi
"$precision_python" -u "$precision_runner" --stage check --out "$precision_run" --require-smoke
mkdir "$precision_launch"
nohup bash "$precision_tools/start_review_precision_pair.sh" --worker train \
  > "$precision_launch/output.log" 2>&1 < /dev/null &
precision_pid=$!
printf '%s\n' "$precision_pid" > "$precision_launch/pid"
printf '사람 검수본 cap5 재학습 PID: %s\n로그: %s/output.log\n' "$precision_pid" "$precision_launch"
printf '완료된 AI 단계 가중치를 불러와 사람 검수본 794건만 학습하고 같은 검증 자료로 비교합니다.\n'
