#!/usr/bin/env bash
# Explicit live API validation; never uses the GPU-training lock or logs secrets.
set -euo pipefail
umask 077

api_worker=0
if [[ "${1:-}" == "--worker" ]]; then
  api_worker=1
  shift
fi
api_mode="${1:-check}"
if [[ "$#" -gt 1 || ( "$api_mode" != "prepare" && "$api_mode" != "check" \
      && "$api_mode" != "run" && "$api_mode" != "status" && "$api_mode" != "compare" ) ]]; then
  printf '사용법: bash start_review_api_validation.sh [prepare|check|run|status|compare]\n' >&2
  exit 2
fi
api_tools="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
api_runner="$api_tools/run_review_api_validation.py"
api_compare_runner="$api_tools/compare_review_api_validation.py"
api_python="${YOUTOPIA_API_PYTHON:-/data/youtopia-venv/bin/python}"
api_code="${YOUTOPIA_API_CODE:-/data/youtopia-code/YOUTOPIA_Review_Auxiliary_20261129}"
api_reference="${YOUTOPIA_API_REFERENCE:-/data/youtopia-private/run-r3-sparse-e10-20261129}"
api_pair="${YOUTOPIA_API_PAIR_RUN:-/data/youtopia-private/run-r3-label-pair-mem1-20261129}"
api_silver="${YOUTOPIA_API_SILVER_RUN:-/data/youtopia-private/run-r3-silver-pair-v2-20261129}"
api_config="${YOUTOPIA_API_CONFIG:-$api_tools/private_inputs/api_validation_config.json}"
api_cost_config="${YOUTOPIA_API_COST_CONFIG:-}"
api_run="${YOUTOPIA_API_RUN:-/data/youtopia-private/run-r3-api-validation-20261129}"
api_lock="${YOUTOPIA_API_LOCK:-/data/youtopia-private/review-api-validation.lock}"
api_launch="$api_run/api-launch"

# Environment changes apply to API subprocesses only. They neither select the
# GPU nor change the already-running training process's environment or lock.
api_python_call() {
  env CUDA_VISIBLE_DEVICES='' OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 YOUTOPIA_REVIEW_API_ALLOW_LIVE=0 \
    "$api_python" -u "$@"
}

if [[ "$api_mode" == "status" ]]; then
  if [[ -f "$api_launch/exit_code" ]]; then
    printf '외부 API 검증 종료 코드: '
    cat "$api_launch/exit_code"
  elif [[ -f "$api_launch/pid" ]]; then
    printf '외부 API 검증 PID: '
    cat "$api_launch/pid"
    printf '종료 코드는 아직 기록되지 않았습니다.\n'
  else
    printf '외부 API 실행 기록이 없습니다.\n'
  fi
  if [[ -f "$api_launch/output.log" ]]; then
    tail -n 25 "$api_launch/output.log"
  fi
  exit 0
fi

[[ -x "$api_python" ]] || { printf 'Python 가상환경을 찾을 수 없습니다: %s\n' "$api_python" >&2; exit 2; }
command -v flock >/dev/null || { printf 'flock 명령이 필요합니다.\n' >&2; exit 2; }

if [[ "$api_worker" == 1 ]]; then
  [[ "$api_mode" == "run" && -d "$api_launch" ]] || exit 2
  # The parent transfers the already-held API-only lock through FD 9.
  flock -n 9 || { printf '상속된 API 실행 잠금이 없습니다.\n' >&2; exit 2; }
  trap 'api_exit=$?; trap - EXIT; printf "%s\n" "$api_exit" > "$api_launch/exit_code"' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  api_python_call "$api_runner" --stage check --out "$api_run" --require-keys
  # Only this explicit run branch authorizes live billing. Credentials remain
  # inherited environment values, never command arguments or saved config.
  env CUDA_VISIBLE_DEVICES='' OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 \
    YOUTOPIA_REVIEW_API_ALLOW_LIVE=1 "$api_python" -u "$api_runner" \
      --stage run --out "$api_run" --allow-live
  exit 0
fi

exec 9>"$api_lock"
flock -n 9 || { printf '다른 외부 API 실행이 API 전용 잠금을 사용 중입니다.\n' >&2; exit 2; }

if [[ "$api_mode" == "prepare" ]]; then
  if [[ -e "$api_run" ]]; then
    printf '기존 API 실행 폴더를 보존합니다. check 또는 status로 확인해주세요: %s\n' "$api_run" >&2
    exit 2
  fi
  api_python_call "$api_runner" --stage prepare --config "$api_config" \
    --reference-run "$api_reference" --code "$api_code" --out "$api_run"
  api_python_call "$api_runner" --stage check --out "$api_run"
  api_python_call "$api_runner" --stage budget --out "$api_run"
  printf 'API 비교 조건과 예산 준비가 끝났습니다. 외부 API는 호출하지 않았습니다.\n'
  exit 0
fi

if [[ "$api_mode" == "check" ]]; then
  api_python_call "$api_runner" --stage check --out "$api_run"
  api_python_call "$api_runner" --stage budget --out "$api_run"
  printf '코드·입력·예산 검사가 끝났습니다. 외부 API는 호출하지 않았습니다.\n'
  exit 0
fi

if [[ "$api_mode" == "compare" ]]; then
  # Comparison artifacts are siblings of the sealed API run. A new destination
  # permits a later comparison after the independent GPU experiment completes.
  api_compare_out="${YOUTOPIA_API_COMPARE_OUT:-$api_run-comparison-$(date +%Y%m%d-%H%M%S)-$$}"
  api_compare_args=(--api-run "$api_run" --reference-run "$api_reference" --pair-run "$api_pair" \
                    --silver-run "$api_silver" --out "$api_compare_out")
  if [[ -n "$api_cost_config" ]]; then
    api_compare_args+=(--cost-config "$api_cost_config")
  fi
  api_python_call "$api_compare_runner" "${api_compare_args[@]}"
  printf '저장 결과 비교 위치: %s\n' "$api_compare_out"
  exit 0
fi

if [[ -e "$api_launch" ]]; then
  printf '기존 API 실행 기록을 보존합니다. status와 로그를 확인해주세요: %s\n' "$api_run" >&2
  printf '결과 미확인 요청을 자동으로 다시 보내지 않습니다.\n' >&2
  exit 2
fi
# No keys are required for prepare/check. Before detaching a paid run, validate
# both credentials' presence, frozen contracts/models, and the recorded budget.
api_python_call "$api_runner" --stage check --out "$api_run" --require-keys
api_python_call "$api_runner" --stage budget --out "$api_run"
mkdir "$api_launch"
nohup bash "$api_tools/start_review_api_validation.sh" --worker run \
  > "$api_launch/output.log" 2>&1 < /dev/null &
api_pid=$!
printf '%s\n' "$api_pid" > "$api_launch/pid"
printf '외부 API 검증 PID: %s\n로그: %s/output.log\n' "$api_pid" "$api_launch"
printf '설정된 4개 조건을 순서대로 호출합니다. 실제 API 이용 요금이 발생할 수 있습니다.\n'
printf 'GPU 학습 실행과 GPU 학습 잠금은 변경하지 않습니다.\n'
