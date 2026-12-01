#!/usr/bin/env bash
# Launch one isolated condition, optionally completing task fine-tuning and comparison.
set -euo pipefail

aux_worker=0
if [[ "${1:-}" == "--worker" ]]; then
  aux_worker=1
  shift
fi
aux_task="${1:-nli}"
aux_mode="${2:-auxiliary}"
if [[ ( "$aux_task" != "nli" && "$aux_task" != "steam" ) ||
      ( "$aux_mode" != "auxiliary" && "$aux_mode" != "all" ) || "$#" -gt 2 ]]; then
  printf '사용법: bash tools/start_review_auxiliary.sh [nli|steam] [auxiliary|all]\n' >&2
  exit 2
fi
aux_code_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
aux_python=/data/youtopia-venv/bin/python
aux_run_dir="/data/youtopia-private/run-r3-aux-${aux_task}-20261129"
aux_reference=/data/youtopia-private/run-r3-sparse-e10-20261129
aux_base=/data/youtopia-private/safe-base
aux_source="/data/youtopia-private/YOUTOPIA_Public_Auxiliary_Sources_20261129/$aux_task"
aux_launch="$aux_run_dir/auxiliary-launch"
aux_stages=(auxiliary)
if [[ "$aux_mode" == "all" ]]; then
  aux_launch="$aux_run_dir/pipeline-launch"
  aux_stages=(auxiliary downstream compare)
fi
aux_lock=/data/youtopia-private/review-training.lock
cd "$aux_code_dir"

if [[ "$aux_worker" == 1 ]]; then
  set +e
  flock -n "$aux_lock" bash -c '
    set -e
    stage_python=$1
    stage_out=$2
    shift 2
    for stage in "$@"; do
      "$stage_python" -u tools/run_review_auxiliary.py --stage "$stage" --out "$stage_out"
    done
  ' _ "$aux_python" "$aux_run_dir" "${aux_stages[@]}"
  aux_status=$?
  set -e
  printf '%s\n' "$aux_status" > "$aux_launch/exit_code"
  exit "$aux_status"
fi

[[ -x "$aux_python" ]] || { printf 'Python 가상환경을 찾을 수 없습니다: %s\n' "$aux_python" >&2; exit 2; }
command -v flock >/dev/null || { printf 'flock 명령이 필요합니다.\n' >&2; exit 2; }
if [[ ! -e "$aux_run_dir" ]]; then
  "$aux_python" tools/run_review_auxiliary.py --stage prepare \
    --reference-run "$aux_reference" --base "$aux_base" --source "$aux_source" \
    --task "$aux_task" --out "$aux_run_dir"
fi
"$aux_python" tools/run_review_auxiliary.py --stage check --out "$aux_run_dir"
if [[ -e "$aux_run_dir/auxiliary" || -e "$aux_run_dir/auxiliary-launch" ||
      -e "$aux_run_dir/pipeline-launch" ]]; then
  printf '기존 학습/실행 기록을 보존합니다. 로그와 exit_code를 확인해주세요: %s\n' "$aux_run_dir" >&2
  exit 2
fi
mkdir "$aux_launch"
nohup bash "$aux_code_dir/tools/start_review_auxiliary.sh" --worker "$aux_task" "$aux_mode" \
  > "$aux_launch/output.log" 2>&1 < /dev/null &
aux_pid=$!
printf '%s\n' "$aux_pid" > "$aux_launch/pid"
printf '보조 학습 조건: %s\n실행 모드: %s\nPID: %s\n로그: %s/output.log\n' "$aux_task" "$aux_mode" "$aux_pid" "$aux_launch"
if [[ "$aux_mode" == "all" ]]; then
  printf '보조 학습 → 기존 학습794건 미세조정 → 검증 비교를 순서대로 실행합니다. 오류 시 중단합니다.\n'
else
  printf '이 명령은 기존 검수 데이터의 최종 미세조정을 시작하지 않습니다.\n'
fi
