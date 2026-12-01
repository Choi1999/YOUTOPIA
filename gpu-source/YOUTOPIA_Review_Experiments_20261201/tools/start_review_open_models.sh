#!/usr/bin/env bash
set -euo pipefail
umask 077

TOOLS=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
CODE=$(dirname -- "$TOOLS")
SUITE=/data/youtopia-private/open-model-validation-20261201
PY=/data/youtopia-open-models-venv/bin/python
MODELS=/data/youtopia-private/open-models
QWEN_RUN=/data/youtopia-private/run-qwen3-4b-validation-20261201
STEAM_RUN=/data/youtopia-private/run-steamgauge-validation-20261201

export OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 TOKENIZERS_PARALLELISM=false
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export PYTHONDONTWRITEBYTECODE=1

prepare() {
  test ! -e "$QWEN_RUN" || { printf 'Qwen 실행 폴더가 이미 있습니다. 기존 결과를 보존하고 중단합니다.\n'; return 1; }
  test ! -e "$STEAM_RUN" || { printf 'SteamGauge 실행 폴더가 이미 있습니다. 기존 결과를 보존하고 중단합니다.\n'; return 1; }
  bash "$TOOLS/setup_review_open_models.sh"
  "$PY" -B "$TOOLS/prepare_review_open_models.py" --stage download --root "$MODELS"
  "$PY" -B "$TOOLS/run_review_qwen_validation.py" --stage prepare \
    --model-path "$MODELS/qwen3-4b-instruct-2507-cdbee75f" --out "$QWEN_RUN"
  "$PY" -B "$TOOLS/run_review_qwen_validation.py" --stage check --out "$QWEN_RUN"
  "$PY" -B "$TOOLS/run_review_steamgauge_validation.py" --stage prepare \
    --model-dir "$MODELS/steamgauge-standard-c50298ec" --out "$STEAM_RUN" \
    --provider CPUExecutionProvider --threads 2 \
    --lock /data/youtopia-private/steamgauge-validation.lock
  "$PY" -B "$TOOLS/run_review_steamgauge_validation.py" --stage check --out "$STEAM_RUN"
}

run_one() {
  local model=$1 runner=$2 run=$3 rc=0
  if "$PY" -B "$TOOLS/$runner" --stage smoke --out "$run"; then
    printf '%s 작은 실행 통과. 같은 설정으로 검증 99건 추론을 시작합니다.\n' "$model"
    "$PY" -B "$TOOLS/$runner" --stage run --out "$run" || rc=$?
  else
    rc=$?
    printf '%s 작은 실행 실패. 해당 모델의 99건 실행을 중단합니다.\n' "$model"
  fi
  printf '%s\n' "$rc" > "$SUITE/launch/$model.exit"
  return "$rc"
}

compare() {
  "$PY" -B "$TOOLS/compare_review_open_models.py" \
    --qwen-run "$QWEN_RUN" --steamgauge-run "$STEAM_RUN"
}

pipeline() {
  exec 8>"$SUITE/pipeline.lock"
  flock -n 8 || { printf '같은 실험이 실행 중입니다.\n'; return 1; }
  prepare
  # CPU-only ORT uses its own lock. Qwen acquires the existing GPU training lock.
  run_one steamgauge run_review_steamgauge_validation.py "$STEAM_RUN" > "$SUITE/launch/steamgauge.log" 2>&1 &
  local steam_pid=$!
  printf '%s\n' "$steam_pid" > "$SUITE/launch/steamgauge.pid"
  run_one qwen run_review_qwen_validation.py "$QWEN_RUN" > "$SUITE/launch/qwen.log" 2>&1 &
  local qwen_pid=$!
  printf '%s\n' "$qwen_pid" > "$SUITE/launch/qwen.pid"
  local steam_rc=0 qwen_rc=0
  wait "$steam_pid" || steam_rc=$?
  wait "$qwen_pid" || qwen_rc=$?
  printf '추론 종료: SteamGauge=%s Qwen=%s\n' "$steam_rc" "$qwen_rc"
  if [ -f "$QWEN_RUN/run/READY.json" ] && [ -f "$STEAM_RUN/run/READY.json" ]; then
    compare
    if [ "$steam_rc" -ne 0 ] || [ "$qwen_rc" -ne 0 ]; then return 2; fi
  else
    printf '일부 실험이 완료되지 않았습니다. status에서 해당 오류를 확인해주세요.\n'
    return 2
  fi
}

case "${1:-status}" in
  prepare) prepare ;;
  start)
    mkdir -p "$SUITE"
    mkdir "$SUITE/launch" || { printf '기존 실행 기록이 있습니다. status로 확인해주세요.\n'; exit 1; }
    nohup bash "$TOOLS/start_review_open_models.sh" _pipeline > "$SUITE/launch/output.log" 2>&1 < /dev/null &
    printf '%s\n' "$!" > "$SUITE/launch/pid"
    printf '두 공개 모델 검증 PID: %s\n로그: %s/launch/output.log\n' "$!" "$SUITE"
    printf '공개 가중치 약 9.2GB 다운로드 → 별도 환경 → 작은 실행 → 검증 99건 → 기존 결과와 비교를 실행합니다.\n'
    ;;
  _pipeline)
    trap 'result=$?; printf "%s\n" "$result" > "$SUITE/launch/exit-code"' EXIT
    pipeline
    ;;
  status)
    if [ ! -d "$SUITE/launch" ]; then printf '아직 시작하지 않았습니다.\n'; exit 0; fi
    if [ -f "$SUITE/launch/pid" ]; then
      pid=$(cat "$SUITE/launch/pid")
      ps -p "$pid" -o pid,stat,etime,%cpu,%mem,args || true
    fi
    if [ -f "$SUITE/launch/exit-code" ]; then printf '최종 종료 코드: '; cat "$SUITE/launch/exit-code"; fi
    for name in output steamgauge qwen; do
      if [ -f "$SUITE/launch/$name.log" ]; then
        printf '\n%s 로그\n' "$name"
        tail -n 12 "$SUITE/launch/$name.log"
      fi
    done
    ;;
  compare) compare ;;
  *) printf '사용법: bash tools/start_review_open_models.sh {start|status|compare|prepare}\n'; exit 2 ;;
esac
