#!/usr/bin/env bash
# Main-server CPU preparation. No DB writes, model inference, training or paid APIs.
set -euo pipefail
umask 077
TOOLS=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ROOT=/srv/youtopia-data/pubg-review-issue-v2-20261201
CORPUS="$ROOT/corpus"
SINCE=2026-08-31T15:00:00Z
BEFORE=2026-10-07T15:00:00Z
PYTHON=/usr/bin/python3

require_main() {
  if [ "$(hostname)" != youtopia-main ]; then
    printf '이 수집 명령은 메인 서버 youtopia-main에서 실행해주세요.\n' >&2
    return 1
  fi
  if [ -L "$ROOT" ] || [ -L /srv/youtopia-data ]; then
    printf '비공개 출력 경로의 symlink는 허용하지 않습니다.\n' >&2
    return 1
  fi
}

pipeline() {
  local launch=$1 resume=$2 collect_rc=0 export_rc=0
  pubg_preparation_launch="$launch"
  trap 'rc=$?; printf "%s\n" "$rc" > "$pubg_preparation_launch/exit-code"' EXIT
  exec 9>"$ROOT/preparation.lock"
  flock -n 9 || { printf '기존 수집·정제 작업이 실행 중입니다.\n'; return 1; }
  if [ "$resume" = yes ]; then
    "$PYTHON" -B "$TOOLS/collect_steam_review_corpus.py" --stage collect --resume \
      --out "$CORPUS" --max-pages-per-app 1000 --review-budget-per-app 1000000 || collect_rc=$?
  else
    "$PYTHON" -B "$TOOLS/collect_steam_review_corpus.py" --stage collect --app-ids 578080 \
      --since "$SINCE" --as-of "$BEFORE" --out "$CORPUS" \
      --max-pages-per-app 1000 --review-budget-per-app 100000 || collect_rc=$?
  fi
  if [ "$collect_rc" -ne 0 ] && [ "$collect_rc" -ne 2 ]; then return "$collect_rc"; fi
  "$PYTHON" -B "$TOOLS/collect_steam_review_corpus.py" --stage export \
    --out "$CORPUS" --export-out "$launch/source-transfer" || export_rc=$?
  if [ "$export_rc" -ne 0 ] && [ "$export_rc" -ne 2 ]; then return "$export_rc"; fi
  # Exit 2 also describes a valid PARTIAL export. The sealed corpus check
  # below must succeed before any report is generated; a failed export is
  # never accepted just because its exit code was 2.
  "$PYTHON" -B "$TOOLS/prepare_review_file_job.py" --stage corpus-check \
    --corpus "$launch/source-transfer" > "$launch/corpus-check.json"
  if [ "$export_rc" -eq 2 ]; then collect_rc=2; fi
  "$PYTHON" -B "$TOOLS/summarize_review_issue_activity.py" \
    --corpus "$launch/source-transfer" --app-id 578080 --from "$SINCE" --to "$BEFORE" \
    --event-at 2026-09-16T15:00:00Z --keyword 베트남 --keyword 방플 \
    --keyword Vietnam --keyword '아시아 스타즈' --out "$launch/timeline"
  "$PYTHON" -B "$TOOLS/summarize_review_issue_activity.py" \
    --corpus "$launch/source-transfer" --app-id 578080 \
    --from 2026-09-16T15:00:00Z --to 2026-09-23T15:00:00Z \
    --event-at 2026-09-16T15:00:00Z --keyword 베트남 --keyword 방플 \
    --keyword Vietnam --keyword '아시아 스타즈' --out "$launch/event-week"
  printf '원문 수집·검사·작성일 통계 종료. 결과: %s\n' "$launch"
  if [ "$collect_rc" -eq 2 ]; then
    printf '부분 수집입니다. 통계의 범위 표시를 확인하고 resume으로 같은 커서부터 이어갈 수 있습니다.\n'
    return 2
  fi
}

launch() {
  local resume=$1 stamp folder
  require_main
  mkdir -p "$ROOT"
  if [ "$resume" = no ] && [ -e "$CORPUS" ]; then
    printf '기존 원문 작업이 있습니다. status로 확인하고 필요한 경우 resume을 사용해주세요.\n' >&2
    return 1
  fi
  if [ "$resume" = yes ] && [ ! -f "$CORPUS/collection.json" ]; then
    printf '재개할 원문 작업이 없습니다.\n' >&2
    return 1
  fi
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  folder="$ROOT/prepare-$stamp-$$"
  mkdir "$folder"
  nohup bash "$TOOLS/start_pubg_review_preparation.sh" _collect "$folder" "$resume" \
    > "$folder/output.log" 2>&1 < /dev/null &
  printf '%s\n' "$!" > "$folder/pid"
  printf '%s\n' "$folder" > "$ROOT/last-launch"
  printf 'PUBG 원문 수집·통계 준비 PID: %s\n로그: %s/output.log\n' "$!" "$folder"
}

case "${1:-status}" in
  start) launch no ;;
  resume) launch yes ;;
  _collect) require_main; pipeline "$2" "$3" ;;
  status)
    require_main
    if [ -f "$CORPUS/collection.json" ]; then
      "$PYTHON" -B "$TOOLS/collect_steam_review_corpus.py" --stage status --out "$CORPUS"
    else printf '아직 수집이 시작되지 않았습니다.\n'; fi
    if [ -f "$ROOT/last-launch" ]; then
      folder=$(cat "$ROOT/last-launch")
      if [ -f "$folder/pid" ]; then ps -p "$(cat "$folder/pid")" -o pid,stat,etime,args || true; fi
      if [ -f "$folder/exit-code" ]; then printf '종료 코드: '; cat "$folder/exit-code"; fi
      tail -n 15 "$folder/output.log"
    fi
    ;;
  *) printf '사용법: bash tools/start_pubg_review_preparation.sh {start|resume|status}\n' >&2; exit 2 ;;
esac
