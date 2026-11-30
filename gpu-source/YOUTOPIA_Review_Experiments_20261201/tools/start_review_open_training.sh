#!/usr/bin/env bash
# Keep the original inference experiment; train into different run directories.
set -euo pipefail
umask 077
TOOLS=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
SUITE=/data/youtopia-private/open-model-training-20261201
INFER_PY=/data/youtopia-open-models-venv/bin/python
TRAIN_PY=/data/youtopia-open-training-venv/bin/python
QWEN=/data/youtopia-private/run-qwen3-4b-lora-human-20261201
STEAM=/data/youtopia-private/run-steamgauge-head-human-20261201
QWEN_BASE=/data/youtopia-private/run-qwen3-4b-validation-20261201
STEAM_BASE=/data/youtopia-private/run-steamgauge-validation-20261201
export OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 TOKENIZERS_PARALLELISM=false
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export PYTHONDONTWRITEBYTECODE=1

require_baselines() {
  test -f "$QWEN_BASE/run/READY.json" && test -f "$STEAM_BASE/run/READY.json" || {
    printf '먼저 baseline을 완료해주세요. 추가 학습 전 결과를 보존한 뒤 학습을 준비합니다.\n'
    return 1
  }
}

run_smoke() {
  local model=$1 python=$2 runner=$3 run=$4 result=0
  "$python" -B "$TOOLS/$runner" --stage smoke --out "$run" || result=$?
  printf '%s\n' "$result" > "$SUITE/smoke/$model.exit"
  return "$result"
}

smoke_pipeline() {
  require_baselines
  "$INFER_PY" -B "$TOOLS/run_review_qwen_lora.py" --stage prepare --baseline "$QWEN_BASE" --out "$QWEN" --epochs 1
  "$INFER_PY" -B "$TOOLS/run_review_qwen_lora.py" --stage check --out "$QWEN"
  "$INFER_PY" -B "$TOOLS/run_review_steamgauge_head.py" --stage prepare --baseline-run "$STEAM_BASE" --out "$STEAM" \
    --lock /data/youtopia-private/steamgauge-validation.lock
  "$INFER_PY" -B "$TOOLS/run_review_steamgauge_head.py" --stage check --out "$STEAM"
  run_smoke steamgauge "$INFER_PY" run_review_steamgauge_head.py "$STEAM" > "$SUITE/smoke/steamgauge.log" 2>&1 &
  local steam_pid=$! steam_rc=0 qwen_rc=0
  printf '%s\n' "$steam_pid" > "$SUITE/smoke/steamgauge.pid"
  if bash "$TOOLS/setup_review_open_training.sh"; then
    source /data/youtopia-open-training-venv/runtime.env
    run_smoke qwen "$TRAIN_PY" run_review_qwen_lora.py "$QWEN" > "$SUITE/smoke/qwen.log" 2>&1 || qwen_rc=$?
  else
    qwen_rc=$?
    printf '%s\n' "$qwen_rc" > "$SUITE/smoke/qwen.exit"
  fi
  wait "$steam_pid" || steam_rc=$?
  printf '학습 작은 실행 종료: SteamGauge=%s Qwen=%s\n' "$steam_rc" "$qwen_rc"
  printf 'smoke 보고서의 실제 메모리와 예상 학습 시간을 확인해주세요. 본 학습은 시작하지 않았습니다.\n'
  if [ "$steam_rc" -ne 0 ] || [ "$qwen_rc" -ne 0 ]; then return 2; fi
}

train_one() {
  local model=$1 python=$2 runner=$3 run=$4 result=0
  if "$python" -B "$TOOLS/$runner" --stage train --out "$run"; then
    "$python" -B "$TOOLS/$runner" --stage evaluate --out "$run" || result=$?
  else
    result=$?
  fi
  printf '%s\n' "$result" > "$SUITE/train/$model.exit"
  return "$result"
}

train_pipeline() {
  require_baselines
  test -f "$QWEN/smoke/READY.json" && test -f "$STEAM/smoke/READY.json" || {
    printf '먼저 smoke를 완료해주세요. 각 실행기가 통과 상태와 입력을 다시 검사합니다.\n'
    return 1
  }
  source /data/youtopia-open-training-venv/runtime.env
  train_one steamgauge "$INFER_PY" run_review_steamgauge_head.py "$STEAM" > "$SUITE/train/steamgauge.log" 2>&1 &
  local steam_pid=$! steam_rc=0 qwen_rc=0
  printf '%s\n' "$steam_pid" > "$SUITE/train/steamgauge.pid"
  train_one qwen "$TRAIN_PY" run_review_qwen_lora.py "$QWEN" > "$SUITE/train/qwen.log" 2>&1 &
  local qwen_pid=$!
  printf '%s\n' "$qwen_pid" > "$SUITE/train/qwen.pid"
  wait "$steam_pid" || steam_rc=$?
  wait "$qwen_pid" || qwen_rc=$?
  printf '학습·검증 종료: SteamGauge=%s Qwen=%s\n' "$steam_rc" "$qwen_rc"
  if [ -f "$QWEN/evaluation/READY.json" ] && [ -f "$STEAM/evaluation/READY.json" ]; then
    "$INFER_PY" -B "$TOOLS/compare_review_trained_open_models.py"
  else
    printf '일부 학습·평가가 미완료입니다. 기존 모델과 완료된 결과는 그대로 보존합니다.\n'
    return 2
  fi
  if [ "$steam_rc" -ne 0 ] || [ "$qwen_rc" -ne 0 ]; then return 2; fi
}

launch() {
  local stage=$1
  mkdir -p "$SUITE"
  mkdir "$SUITE/$stage" || { printf '해당 단계의 기존 실행 기록이 있습니다. status로 확인해주세요.\n'; return 1; }
  nohup bash "$TOOLS/start_review_open_training.sh" "_$stage" > "$SUITE/$stage/output.log" 2>&1 < /dev/null &
  printf '%s\n' "$!" > "$SUITE/$stage/pid"
  printf '%s PID: %s\n로그: %s/%s/output.log\n' "$stage" "$!" "$SUITE" "$stage"
}

case "${1:-status}" in
  baseline) bash "$TOOLS/start_review_open_models.sh" start ;;
  baseline-status) bash "$TOOLS/start_review_open_models.sh" status ;;
  smoke) require_baselines; launch smoke ;;
  train) require_baselines; launch train ;;
  _smoke|_train)
    stage=${1#_}
    trap 'rc=$?; printf "%s\n" "$rc" > "$SUITE/$stage/exit-code"' EXIT
    exec 8>"$SUITE/pipeline.lock"
    flock -n 8 || { printf '다른 학습 준비·실행 단계가 진행 중입니다.\n'; exit 1; }
    if [ "$stage" = smoke ]; then smoke_pipeline; else train_pipeline; fi
    ;;
  status)
    for stage in smoke train; do
      if [ -d "$SUITE/$stage" ]; then
        printf '\n%s 상태\n' "$stage"
        if [ -f "$SUITE/$stage/pid" ]; then ps -p "$(cat "$SUITE/$stage/pid")" -o pid,stat,etime,%cpu,%mem,args || true; fi
        if [ -f "$SUITE/$stage/exit-code" ]; then printf '종료 코드: '; cat "$SUITE/$stage/exit-code"; fi
        for name in output steamgauge qwen; do
          if [ -f "$SUITE/$stage/$name.log" ]; then printf '\n%s 로그\n' "$name"; tail -n 10 "$SUITE/$stage/$name.log"; fi
        done
      fi
    done
    ;;
  compare) "$INFER_PY" -B "$TOOLS/compare_review_trained_open_models.py" ;;
  *) printf '사용법: bash tools/start_review_open_training.sh {baseline|baseline-status|smoke|train|status|compare}\n'; exit 2 ;;
esac
