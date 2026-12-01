#!/usr/bin/env bash
set -euo pipefail
umask 077
HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
PY=/data/youtopia-open-models-venv/bin/python
RUN=/data/youtopia-private/run-qwen3-4b-validation-20261201
LAUNCH=/data/youtopia-private/qwen-format-adapter-launch-20261201
RECOVERY=/data/youtopia-private/open-model-recovery-20261201/launch/exit-code
export PYTHONDONTWRITEBYTECODE=1

case "${1:-status}" in
  start)
    mkdir "$LAUNCH" || { printf '기존 채점 실행 기록이 있습니다. status로 확인해주세요.\n'; exit 1; }
    nohup bash "$HERE/wait_review_qwen_format_adapter.sh" _score > "$LAUNCH/output.log" 2>&1 < /dev/null &
    printf '%s\n' "$!" > "$LAUNCH/pid"
    printf '형식 어댑터 채점 PID: %s\n로그: %s/output.log\n' "$!" "$LAUNCH"
    printf '기존 99건 결과가 봉인되면 채점합니다. 새 추론·학습·API 호출은 없습니다.\n'
    ;;
  _score)
    trap 'result=$?; printf "%s\n" "$result" > "$LAUNCH/exit-code"' EXIT
    wait_started=$SECONDS
    while [ ! -f "$RUN/run/READY.json" ]; do
      if [ -f "$RECOVERY" ]; then printf '기존 복구가 종료됐지만 Qwen99건이 봉인되지 않았습니다. 복구 status를 확인해주세요.\n'; exit 2; fi
      if [ $((SECONDS - wait_started)) -ge 2700 ]; then printf '45분 대기를 마쳤습니다. 기존 추론 진행 상태를 확인해주세요.\n'; exit 2; fi
      printf '기존 Qwen99건 추론 완료를 기다립니다. 새 GPU 작업은 시작하지 않습니다.\n'
      sleep 10
    done
    "$PY" -B "$HERE/score_review_qwen_format_adapter.py"
    ;;
  status)
    if [ ! -d "$LAUNCH" ]; then printf '채점 시작 전입니다.\n'; exit 0; fi
    if [ -f "$LAUNCH/pid" ]; then ps -p "$(cat "$LAUNCH/pid")" -o pid,stat,etime,%cpu,%mem,args || true; fi
    if [ -f "$LAUNCH/exit-code" ]; then printf '종료 코드: '; cat "$LAUNCH/exit-code"; fi
    tail -n 18 "$LAUNCH/output.log"
    ;;
  score) "$PY" -B "$HERE/score_review_qwen_format_adapter.py" ;;
  *) printf '사용법: bash wait_review_qwen_format_adapter.sh {start|status|score}\n'; exit 2 ;;
esac
