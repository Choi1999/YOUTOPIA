#!/usr/bin/env bash
set -euo pipefail
umask 077
HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
SOURCE=/data/youtopia-upload/YOUTOPIA_Open_Models_TrainCompare_20261201/tools
PY=/data/youtopia-open-models-venv/bin/python
SUITE=/data/youtopia-private/open-model-recovery-20261201
QWEN=/data/youtopia-private/run-qwen3-4b-validation-20261201
STEAM=/data/youtopia-private/run-steamgauge-validation-20261201
HEAD=/data/youtopia-private/run-steamgauge-head-human-20261201
export OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 TOKENIZERS_PARALLELISM=false
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export PYTHONDONTWRITEBYTECODE=1

preflight() {
  "$PY" -B - "$SOURCE" "$HERE/review_open_recovery_sources.json" <<'PY'
import hashlib,json,shutil,sys,sysconfig
from pathlib import Path
source,manifest=map(Path,sys.argv[1:])
for name,expected in json.loads(manifest.read_text()).items():
    if hashlib.sha256((source/name).read_bytes()).hexdigest()!=expected:
        raise SystemExit('ORIGINAL_RELEASE_SOURCE_CHANGED:'+name)
header=Path(sysconfig.get_paths()['include'])/'Python.h'
if not header.is_file() or not shutil.which('gcc'):
    raise SystemExit('PYTHON_DEVELOPMENT_HEADERS_AND_GCC_REQUIRED')
print('원본 코드 지문·Python 개발 헤더 확인 완료. 가중치를 다시 다운로드하지 않습니다.')
PY
}

steam_train() {
  local rc=0
  if "$PY" -B "$SOURCE/run_review_steamgauge_head.py" --stage prepare --out "$HEAD" --baseline-run "$STEAM"; then
    for stage in check smoke train evaluate; do
      "$PY" -B "$SOURCE/run_review_steamgauge_head.py" --stage "$stage" --out "$HEAD" || { rc=$?; break; }
    done
  else rc=$?; fi
  printf '%s\n' "$rc" > "$SUITE/launch/steamgauge.exit"
  return "$rc"
}

qwen_baseline() {
  local rc=0
  if "$PY" -B "$HERE/recover_review_qwen_baseline.py" --stage diagnose --run "$QWEN"; then
    "$PY" -B "$HERE/recover_review_qwen_baseline.py" --stage run --run "$QWEN" || rc=$?
  else rc=$?; fi
  printf '%s\n' "$rc" > "$SUITE/launch/qwen.exit"
  return "$rc"
}

summary() {
  "$PY" -B - "$SOURCE" "$STEAM" "$HEAD" <<'PY'
from pathlib import Path
import importlib.util,json,sys
source,baseline,head=map(Path,sys.argv[1:])
spec=importlib.util.spec_from_file_location('native_summary',source/'run_review_steamgauge_validation.py')
n=importlib.util.module_from_spec(spec);spec.loader.exec_module(n)
score=baseline/'score/report.json'
if not score.exists(): n.score(baseline)
ready=n.json_read(baseline/'score/READY.json')
if n.file_hash(score)!=ready['files']['report.json']:raise SystemExit('NATIVE_SCORE_CHANGED')
rows=[('steamgauge_original',n.json_read(score)['parent_24'])]
result=head/'evaluation/report.json'
if result.is_file():
    ready=n.json_read(head/'evaluation/READY.json')
    if n.file_hash(result)!=ready['files']['report.json']:raise SystemExit('TRAINED_SCORE_CHANGED')
    rows.append(('steamgauge_frozen_head_human',n.json_read(result)['metrics']['parent_24']))
for name,m in rows:
    print(json.dumps({'condition':name,'reviews':m['reviews'],**{k:m[k] for k in ('precision','recall','micro_f1','exact_match')}},ensure_ascii=False))
PY
}

case "${1:-status}" in
  start)
    preflight
    mkdir -p "$SUITE"
    mkdir "$SUITE/launch" || { printf '복구 실행 기록이 있습니다. status로 확인해주세요.\n'; exit 1; }
    nohup bash "$HERE/start_review_open_recovery.sh" _run > "$SUITE/launch/output.log" 2>&1 < /dev/null &
    printf '%s\n' "$!" > "$SUITE/launch/pid"
    printf '복구 PID: %s\n로그: %s/launch/output.log\n' "$!" "$SUITE"
    printf 'SteamGauge 분류층 학습과 Qwen 형식 진단·99건 기준선 실행을 병렬 진행합니다. 추가 API 호출은 없습니다.\n'
    ;;
  _run)
    trap 'result=$?; printf "%s\n" "$result" > "$SUITE/launch/exit-code"' EXIT
    exec 8>"$SUITE/recovery.lock"
    flock -n 8 || exit 1
    preflight
    steam_train > "$SUITE/launch/steamgauge.log" 2>&1 &
    steam_pid=$!; printf '%s\n' "$steam_pid" > "$SUITE/launch/steamgauge.pid"
    qwen_baseline > "$SUITE/launch/qwen.log" 2>&1 &
    qwen_pid=$!; printf '%s\n' "$qwen_pid" > "$SUITE/launch/qwen.pid"
    steam_rc=0; qwen_rc=0
    wait "$steam_pid" || steam_rc=$?
    wait "$qwen_pid" || qwen_rc=$?
    summary
    if [ -f "$QWEN/run/READY.json" ]; then
      "$PY" -B "$SOURCE/compare_review_open_models.py"
    fi
    printf '복구 종료: SteamGauge=%s Qwen=%s\n' "$steam_rc" "$qwen_rc"
    printf 'Qwen 출력 실패는 실패로 보존했습니다. Qwen 추가 학습은 아직 시작하지 않았습니다.\n'
    if [ "$steam_rc" -ne 0 ] || [ "$qwen_rc" -ne 0 ]; then exit 2; fi
    ;;
  status)
    if [ ! -d "$SUITE/launch" ]; then printf '복구 실행 전입니다.\n'; exit 0; fi
    if [ -f "$SUITE/launch/pid" ]; then ps -p "$(cat "$SUITE/launch/pid")" -o pid,stat,etime,%cpu,%mem,args || true; fi
    if [ -f "$SUITE/launch/exit-code" ]; then printf '종료 코드: '; cat "$SUITE/launch/exit-code"; fi
    for name in output steamgauge qwen; do
      if [ -f "$SUITE/launch/$name.log" ]; then printf '\n%s 로그\n' "$name"; tail -n 12 "$SUITE/launch/$name.log"; fi
    done
    ;;
  summary) summary ;;
  *) printf '사용법: bash start_review_open_recovery.sh {start|status|summary}\n'; exit 2 ;;
esac
