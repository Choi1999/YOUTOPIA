# 공개 자료 보조 학습 후 r3 최종 미세조정

기존 검수 데이터는 마지막 단계에서 사용한다. 원본1,000건을 전부 학습기에 넣지는 않는다. 고정 r3의 학습794건 / 검증99건 / 최종 시험99건과 별도 제외8건을 유지한다. 이번 도구에는 최종 시험 실행 단계가 없다.

비교 조건은 별도로 시작한다.

| 조건 | 순서 |
|---|---|
| 기존 조건 | 고정 KcELECTRA → r3 학습794건, 최대10epoch |
| NLI 보조 조건 | 같은 고정 KcELECTRA → KLUE-NLI 1epoch → 새146출력 분류층으로 r3 학습794건, 최대10epoch |
| Steam 보조 조건 | 같은 고정 KcELECTRA → 정제 Steam 표본20,000건 중 학습19,000건 1epoch → 새146출력 분류층으로 동일794건, 최대10epoch |

NLI와 Steam을 한 모델에 순서대로 모두 적용하지 않는다. 개별 자료의 효과를 먼저 비교한다. 보조 과제의 분류층은 전달하지 않고 인코더만 전달한다. 보조 단계의 선택에는 해당 공개 자료의 검증만 쓰며, 최종 과제 선택에는 기존99건 검증을 사용한다. 공개 라벨을 우리73항목 정답으로 변환하지 않는다. Steam 표본은 정제한 전체 자료에서 seed42로 고정하며, 초기20,000건 외의 자료를 후속 실행에 쓰려면 별도 실행 설정으로 기록한다.

## 기존 GPU 결과와 경로

기존 `/data/youtopia-private/run-r3-sparse-e10-20261129`를 수정하지 않는다. 새 도구는 그 폴더의 `run.json`, 고정 `dataset`, `experiment/full-42/report.json`과 봉인 파일을 읽어 비교 설정을 고정한다. 원본 모델을 새로 다운로드하거나 디스크를 포맷하지 않는다.

반드시 저장된 최선 체크포인트 보고서를 읽는다. `history.json`의 마지막 epoch10이 최선인지 추정하지 않는다. 기존 전체 미세조정이 아직 완료되지 않았거나 봉인된 보고서가 없으면 `prepare`가 실행 폴더를 만들기 전에 중단한다. 기존 원본 조건이 이미 최종 시험을 열었다면 이 도구는 같은 시험을 미관측으로 취급할 수 없어 중단한다.

새 코드 폴더는 `/data/youtopia-code/YOUTOPIA_Review_Auxiliary_20261129`다. 기존 SparseFix 코드 폴더를 덮어쓰지 않는다. 새 `ml/reviews` 코드가 추가되어 코드 지문도 달라지므로 이전 실험의 명령은 이전 코드 폴더에서만 실행한다. 기존 모델 결과는 비교용으로 읽고 다시 학습하지 않는다.

공개 원본은 별도 `YOUTOPIA_Public_Auxiliary_Sources_20261129.zip`을 `/data/youtopia-private`에 풀어 보관한다. 실제 경로는 `/data/youtopia-private/YOUTOPIA_Public_Auxiliary_Sources_20261129/nli`, `.../steam`이다. 공개 원문도 코드 저장소 안에 두지 않는다. 원본·README·고정 해시를 검사하며 학습 중 외부 다운로드·API 호출을 하지 않는다. 정제는 r3의 원본1,000건 전체 본문을 중복 제외에 참고하지만 그 정답은 사용하지 않는다. 이는 최종 시험의 예측·성능을 확인하는 단계가 아니다. Steam 자료에는 게임 ID가 없으므로 보조 학습 전체를 포함한 게임 독립성을 주장하지 않는다.

## 1. NLI 보조 학습부터 최종 미세조정까지 순서대로 실행

GPU SSH 터미널에서 실행한다. Windows PowerShell의 `scp`와 혼동하지 않는다.

```bash
cd /data/youtopia-code/YOUTOPIA_Review_Auxiliary_20261129
bash tools/start_review_auxiliary.sh nli all
```

`all` 모드는 `prepare → check` 후 nohup 작업을 시작하고 반환한다. 작업 안에서는 `auxiliary → downstream → compare`를 한 번에 순서대로 실행한다. 즉 공개 자료로 보조 학습한 뒤 마지막에 기존 학습794건으로 미세조정하고 검증 결과를 비교한다. 중간 단계가 실패하면 후속 단계는 실행하지 않는다. 전체 작업 동안 하나의 GPU 작업 잠금을 유지한다. 기본 경로는 `/data/youtopia-private/run-r3-aux-nli-20261129`다. Python은 `/data/youtopia-venv/bin/python`을 사용하며, 보조 학습은 seed42 / batch8 / 학습률0.00002 / 1epoch로 고정한다. 원본 KLUE 검증3,000쌍을 별도로 유지하고, 내부 충돌·중복·겹치는 본문을 제외한 실제 건수는 감사 보고서에 남는다.

```bash
tail -n 30 /data/youtopia-private/run-r3-aux-nli-20261129/pipeline-launch/output.log
cat /data/youtopia-private/run-r3-aux-nli-20261129/pipeline-launch/exit_code
```

`exit_code`는 프로세스가 끝난 뒤 생긴다. `all`의 0은 세 단계 모두 정상 종료했다는 뜻이며, 실제 성능 개선을 뜻하지 않는다. 오류가 생기면 폴더와 로그를 보존한다. 실행 스크립트는 과거 실패나 결과를 지우고 재실행하지 않는다. NLI·Steam 실행 스크립트는 같은 작업 잠금을 사용하므로 동시에 GPU 학습을 시작하지 않는다. 다른 방법으로 이미 실행 중인 프로세스를 중단하거나 관리하는 기능은 없다.

## 2. 단계별 실행을 선택한 경우

앞의 `all`을 실행했다면 이 절의 명령을 추가로 실행하지 않는다. 직접 보조 학습 결과를 본 뒤 다음 단계를 시작하려면 처음부터 아래 모드를 선택한다. 두 모드를 같은 실행 폴더에 중복 실행하지 않는다.

```bash
bash tools/start_review_auxiliary.sh nli auxiliary
```

두 번째 인자를 생략한 `bash tools/start_review_auxiliary.sh nli`도 기존과 같은 보조 학습 전용 모드다. `prepare → check → auxiliary`까지만 실행하며 로그·PID·종료 코드는 `auxiliary-launch`에 남는다. 이 모드에서는 보조 학습이 끝난 뒤 최종 미세조정을 별도로 실행한다. `downstream`은 기존 full-42와 동일한 학습794건·seed·batch·최대epoch·학습률·가중치·윈도·임계값 규칙을 사용한다. NLI의3출력이나 Steam의2출력을146개 게임 출력으로 재해석하지 않는다. 새 분류층으로 학습한다.

```bash
/data/youtopia-venv/bin/python -u tools/run_review_auxiliary.py \
  --stage downstream --out /data/youtopia-private/run-r3-aux-nli-20261129
```

최종 미세조정도 SSH 종료 후 유지하려면 다음처럼 로그를 남겨 실행한다. 처음에는 앞 명령과 아래 명령 중 하나만 선택한다. 동일 실행 폴더를 두 번 학습하지 않는다.

```bash
run_dir=/data/youtopia-private/run-r3-aux-nli-20261129
mkdir "$run_dir/downstream-launch"
nohup bash -c '
  flock -n /data/youtopia-private/review-training.lock \
    /data/youtopia-venv/bin/python -u tools/run_review_auxiliary.py \
    --stage downstream --out "$1"
  result=$?
  printf "%s\n" "$result" > "$1/downstream-launch/exit_code"
  exit "$result"
' _ "$run_dir" > "$run_dir/downstream-launch/output.log" 2>&1 < /dev/null &
printf '%s\n' "$!" > "$run_dir/downstream-launch/pid"
```

## 3. 검증 결과 비교

단계별 모드에서 최종 미세조정이 끝난 뒤 실행한다. `all` 모드에서는 자동으로 실행되므로 이 명령을 다시 실행하지 않는다. 새로운 추론이나 최종 시험을 실행하지 않고 저장된 검증 결과를 비교한다.

```bash
/data/youtopia-venv/bin/python tools/run_review_auxiliary.py \
  --stage compare --out /data/youtopia-private/run-r3-aux-nli-20261129
```

`comparison/comparison.json`에는 기존 full 결과와 보조 학습 후 결과의 Macro/Micro F1, Precision/Recall, TP/FP/FN, 최선epoch·임계값·시간이 남는다. 보조 과제의 점수는 별도 필드이며 73개 항목 성능과 합산하지 않는다. 단일 seed의 검증 비교이므로 최종 시험 성능·유의한 개선·일반적인 한국어 이해력 개선이라고 주장하지 않는다. 추가 데이터와 연산량도 함께 달라진 조건이다. 이 보고서는 기존 full 조건과의 비교이며, 보존된 TF-IDF·TextCNN·frozen까지 합쳐 최종 우승 모델을 다시 선정하는 보고서는 아니다.

## 4. Steam 보조 조건

NLI 실행을 완료하고 결과를 확인한 뒤 별도 조건으로 실행할 수 있다.

```bash
bash tools/start_review_auxiliary.sh steam all
```

Steam도 보조 학습 후 마지막에 같은794건으로 미세조정하고 비교한다. 단계별 모드를 원하면 `steam auxiliary`를 선택하고 위 개별 명령의 실행 경로를 `/data/youtopia-private/run-r3-aux-steam-20261129`로 바꾼다. NLI 인코더에서 이어 학습하는 방식이 아니며 동일한 원본 KcELECTRA에서 다시 시작한다.

실행 설정·코드·원본·라벨 정책·기존 기준선 해시가 달라지면 새 실행 폴더가 필요하다. 도구는 optimizer/RNG 상태로 중간 재개하지 않는다. 체크포인트·자료·로그는 GPU 작업 디스크에 저장하며 사용자 PC로 모델을 백업하는 단계는 없다. 새 결과가 기존 조건보다 낮아도 기존 결과를 보존하므로 원래 모델을 계속 사용할 수 있다.
