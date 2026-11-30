#!/usr/bin/env bash
# New auxiliary -> AI silver -> human gold experiment; existing runs stay sealed.
set -euo pipefail
umask 077

silver_worker=0
if [[ "${1:-}" == "--worker" ]]; then
  silver_worker=1
  shift
fi
silver_mode="${1:-smoke}"
if [[ "$#" -gt 1 || ( "$silver_mode" != "smoke" && "$silver_mode" != "train" && "$silver_mode" != "status" ) ]]; then
  printf '사용법: bash start_review_silver_pair.sh [smoke|train|status]\n' >&2
  exit 2
fi
silver_tools="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
silver_runner="$silver_tools/run_review_silver_pair.py"
silver_releaser="$silver_tools/release_review_silver.py"
silver_python="${YOUTOPIA_SILVER_PYTHON:-/data/youtopia-venv/bin/python}"
silver_code="${YOUTOPIA_SILVER_CODE:-/data/youtopia-code/YOUTOPIA_Review_Auxiliary_20261129}"
silver_reference="${YOUTOPIA_SILVER_REFERENCE:-/data/youtopia-private/run-r3-sparse-e10-20261129}"
silver_prior="${YOUTOPIA_SILVER_PRIOR_PAIR:-/data/youtopia-private/run-r3-label-pair-mem1-20261129}"
silver_encoder="${YOUTOPIA_SILVER_AUX_ENCODER:-/data/youtopia-private/run-r3-aux-nli-20261129/auxiliary/encoder}"
silver_base="${YOUTOPIA_SILVER_BASE:-/data/youtopia-private/safe-base}"
silver_gold="${YOUTOPIA_SILVER_GOLD_ROOT:-/data/youtopia-private/YOUTOPIA_1000_TrainingReady_r3_20261128}"
silver_package="${YOUTOPIA_SILVER_PACKAGE:-/data/youtopia-upload/youtopia_actual_autolabel_6808}"
silver_policy="${YOUTOPIA_SILVER_RELEASE_POLICY:-$silver_tools/private_inputs/release_policy.json}"
silver_error_keys="${YOUTOPIA_SILVER_ERROR37_KEYS:-$silver_tools/private_inputs/error37_keys.txt}"
silver_error_sha="${YOUTOPIA_SILVER_ERROR37_SHA256:-de7121e2455bcbba7d34bcf9a0ebc7156e55294e3e2338a47fc2d2cbde9bdc9c}"
silver_release="${YOUTOPIA_SILVER_RELEASE:-/data/youtopia-private/silver-actual-5672-20261129}"
silver_run="${YOUTOPIA_SILVER_RUN:-/data/youtopia-private/run-r3-silver-pair-v2-20261129}"
silver_lock="${YOUTOPIA_SILVER_LOCK:-/data/youtopia-private/review-training.lock}"
silver_launch="$silver_run/train-launch"

if [[ "$silver_mode" == "status" ]]; then
  if [[ -f "$silver_launch/exit_code" ]]; then
    printf 'AI 라벨·최종 학습·비교 종료 코드: '
    cat "$silver_launch/exit_code"
  elif [[ -f "$silver_launch/pid" ]]; then
    printf '학습·비교 PID: '
    cat "$silver_launch/pid"
    printf '종료 코드는 아직 기록되지 않았습니다.\n'
  else
    printf '본 학습 실행 기록이 없습니다.\n'
  fi
  if [[ -f "$silver_launch/output.log" ]]; then
    tail -n 25 "$silver_launch/output.log"
  fi
  exit 0
fi

[[ -x "$silver_python" ]] || { printf 'Python 가상환경을 찾을 수 없습니다: %s\n' "$silver_python" >&2; exit 2; }
command -v flock >/dev/null || { printf 'flock 명령이 필요합니다.\n' >&2; exit 2; }

if [[ "$silver_worker" == 1 ]]; then
  # FD 9 is the parent's already-held flock. Reopening the lock here would
  # introduce an unlock/relock race or compete with our inherited descriptor.
  [[ "$silver_mode" == "train" && -d "$silver_launch" ]] || exit 2
  flock -n 9 || { printf '상속된 GPU 실행 잠금이 없습니다.\n' >&2; exit 2; }
  trap 'silver_exit=$?; trap - EXIT; printf "%s\n" "$silver_exit" > "$silver_launch/exit_code"' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  "$silver_python" -u "$silver_runner" --stage check --out "$silver_run" --require-smoke
  "$silver_python" -u "$silver_runner" --stage silver --out "$silver_run"
  "$silver_python" -u "$silver_runner" --stage human --out "$silver_run"
  "$silver_python" -u "$silver_runner" --stage compare --out "$silver_run"
  exit 0
fi

exec 9>"$silver_lock"
flock -n 9 || { printf '다른 학습이 GPU 실행 잠금을 사용 중입니다.\n' >&2; exit 2; }

if [[ "$silver_mode" == "smoke" ]]; then
  if [[ -e "$silver_run/smoke.CLAIM.json" || -e "$silver_run/smoke" ]]; then
    printf '기존 작은 실행을 보존합니다: %s\n새 실험에는 다른 YOUTOPIA_SILVER_RUN 경로를 사용해주세요.\n' "$silver_run" >&2
    exit 2
  fi
  if [[ ! -e "$silver_release" ]]; then
    "$silver_python" -u "$silver_releaser" --package "$silver_package" \
      --gold-root "$silver_gold" --reference-run "$silver_reference" \
      --error37-keys "$silver_error_keys" --error37-sha256 "$silver_error_sha" \
      --release-policy "$silver_policy" --output-dir "$silver_release"
  elif [[ ! -f "$silver_release/READY.json" ]]; then
    printf '미완료 릴리스 폴더를 보존합니다. 새 YOUTOPIA_SILVER_RELEASE 경로가 필요합니다: %s\n' "$silver_release" >&2
    exit 2
  fi
  if [[ ! -e "$silver_run" ]]; then
    "$silver_python" -u "$silver_runner" --stage prepare --out "$silver_run" \
      --code "$silver_code" --reference-run "$silver_reference" --prior-pair-run "$silver_prior" \
      --auxiliary-encoder "$silver_encoder" --silver "$silver_release" --base "$silver_base" \
      --device cuda --silver-epochs 1 --epochs 10 --batch-size 4 --leaf-chunk-size 1 --pair-batch-size 2
  fi
  "$silver_python" -u "$silver_runner" --stage check --out "$silver_run"
  "$silver_python" -u "$silver_runner" --stage smoke --out "$silver_run"
  printf '작은 GPU 실행이 끝났습니다. smoke/report.json의 실제 메모리와 처리 시간을 확인해주세요.\n'
  printf '본 학습은 시작하지 않았습니다. 새 실험의 train 모드가 AI 라벨 학습부터 실행합니다.\n'
  exit 0
fi

if [[ -e "$silver_launch" || -e "$silver_run/silver.CLAIM.json" || -e "$silver_run/human.CLAIM.json" \
      || -e "$silver_run/silver" || -e "$silver_run/model" ]]; then
  printf '기존 본 학습 기록을 보존합니다. status와 로그를 확인해주세요: %s\n' "$silver_run" >&2
  exit 2
fi
# This verifies the sealed PASS report, current frozen inputs, and code identity;
# a report file's mere existence is not sufficient to start a long GPU job.
"$silver_python" -u "$silver_runner" --stage check --out "$silver_run" --require-smoke
mkdir "$silver_launch"
nohup bash "$silver_tools/start_review_silver_pair.sh" --worker train \
  > "$silver_launch/output.log" 2>&1 < /dev/null &
silver_pid=$!
printf '%s\n' "$silver_pid" > "$silver_launch/pid"
printf '새 AI 라벨 조건 학습 PID: %s\n로그: %s/output.log\n' "$silver_pid" "$silver_launch"
printf '공개자료 보조학습 인코더에서 AI 라벨 1회 학습 → 직접 검수한 학습 자료 → 같은 검증 자료 비교를 실행합니다.\n'
printf '오류가 나면 다음 단계로 넘어가지 않습니다.\n'
