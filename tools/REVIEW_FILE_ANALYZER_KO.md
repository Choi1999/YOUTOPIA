# DB 없이 실제 리뷰를 로컬 모델에 전달

`prepare_review_file_job.py`는 수집기의 검증된 파일 묶음을 기존 로컬 worker가 읽는 작업으로 바꾼다. DB·SQL·챗봇을 사용하지 않는다. 진행 중인 학습과 기존 평가 코드를 바꾸지 않는다. 수집·입력 준비는 모델 선택 전에 해둘 수 있고, 실제 판독은 완료 모델을 선택한 뒤 실행한다.

현재 실제 분석 대상으로 준비하는 게임은 Assetto Corsa `244210`, HELLDIVERS 2 `553850`, Factorio `427520`, RimWorld `294100`, PUBG `578080`이다. 앱 ID는 리뷰를 연결하는 키다. 장르나 사건의 실제 발생을 모델 입력에 덧붙이지 않는다.

## 학습 중에 할 일

수집기는 원래 작성일, 수정일, 응답 수신일, 정제 저장일, Steam 추천 여부, 작성 당시·수집 당시 플레이시간을 구분한다. 커서 수집과 원문 내보내기를 먼저 마친다. 다음은 모델·GPU가 필요 없는 전달물 검사다. `--corpus`는 수집기가 `--stage export`로 만든 **manifest.json·READY.json과 JSONL 네 개가 있는 폴더**다.

```bash
cd /data/youtopia-upload/YOUTOPIA_Review_Analyzer_Ready_20261201
python3 -B tools/prepare_review_file_job.py --stage corpus-check \
  --corpus /data/youtopia-private/review-transfer-20261201
```

메인에서도 Python 표준 라이브러리만으로 같은 검사를 할 수 있다. 메인 코드 위치는 `/root/YOUTOPIA_Review_Analyzer_Ready_20261201`이다. 실제 리뷰 전달물과 출력 폴더는 코드·Git 밖의 비공개 위치에 둔다. 전달물 누락·해시 불일치·날짜 역전·같은 리뷰의 작성일 변경·옛 수정본의 최신 승격·중복 원문 키는 검사를 통과하지 못한다. 부분 수집은 부분 수집으로 유지한다.

## 학습·검증이 끝난 뒤 할 일

동일 검증 99건에서 형식 성공률·상위 분야 긍부정 Precision/Recall/F1·과잉 항목 예측을 비교한 다음 모델과 출력 정책을 명시적으로 선택한다. 아래는 **완료된 QLoRA를 선택한 경우의 예시**다. 이 명령이 학습 중인 모델을 완료시키거나 모델을 자동 선정하지 않는다.

```bash
cd /data/youtopia-upload/YOUTOPIA_Review_Analyzer_Ready_20261201
/data/youtopia-open-training-venv/bin/python -B tools/run_review_analysis_job.py \
  --stage profile --family QWEN_QLORA \
  --runtime-tools /data/youtopia-upload/YOUTOPIA_Open_Models_TrainCompare_20261201/tools \
  --model-run /data/youtopia-private/run-qwen3-4b-lora-human-20261201 \
  --output-policy STRICT_CANONICAL_V1 \
  --out /data/youtopia-private/selected-review-model-20261201.json
```

완료 보고서·선택 adapter·실제 가중치·분류표·코드 지문을 기존 worker가 검사한다. 이미 있는 프로필은 덮어쓰지 않는다. 모델을 바꾸면 새 프로필·새 작업·새 결과 폴더를 사용한다. 원본 SteamGauge의 출력은 상위 24개이고, 세부 항목을 출력하는 모델은 146개다. 상위 결과를 가짜 세부 항목으로 바꾸지 않는다. 형식 adapter는 별도 정책이며 엄격 평가 결과와 합쳐 향상으로 주장하지 않는다.

## 작성일로 범위를 고정하고 작업 생성

다음 예시는 PUBG의 한국 시간 **2026-09-01 00:00부터 2026-10-08 00:00 전까지**다. UTC로 저장하며 10월 7일까지 포함한다. 먼저 그 기간을 포함하도록 수집기를 실행한 전달물이 있어야 한다. 최근 30일 자료만 수집한 폴더에 과거 기간을 지정하여 자료가 있는 것처럼 만들 수 없다.

```bash
python3 -B tools/prepare_review_file_job.py --stage prepare \
  --corpus /data/youtopia-private/review-transfer-20261201 \
  --model-spec /data/youtopia-private/selected-review-model-20261201.json \
  --app-ids 578080 \
  --from 2026-08-31T15:00:00Z --to 2026-10-07T15:00:00Z \
  --out /data/youtopia-private/pubg-review-job-20261201

python3 -B tools/prepare_review_file_job.py --stage check \
  --out /data/youtopia-private/pubg-review-job-20261201
```

`prepare`는 실제 모델을 로드하지 않는다. 프로필의 계약·버전·출력 방식과 원문 입력을 고정한다. 준비 상태는 실제 GPU 판독 성공이나 정확도 인증이 아니다. 작업은 최대 10,000건·512MiB다. 한도를 넘으면 자동으로 자르지 않고 거부하므로 게임·기간을 명시해서 나누어 준비해야 한다. 실제 수집 페이지가 0인 게임은 확인된 0건으로 바꾸지 않는다.

작업의 `manifest.json`에는 파일 수집 모드, 원본 manifest·파일 SHA256, 실제 조회 범위와 앱별 수집 상태가 들어간다. `inputs.jsonl`의 `source.observationSha256`은 완전한 수집 행을 canonical JSON으로 직렬화한 SHA256이다. DB에서 만들어진 작업·관측 ID라고 주장하지 않는다. 모델 결과는 이 입력과 수정본·본문 해시로 다시 연결한다. 정답·승인 기록·학습/검증/시험 파일은 이 도구의 입력이 아니다.

## 기존 worker로 판독

```bash
/data/youtopia-open-training-venv/bin/python -B tools/run_review_analysis_job.py \
  --stage check --job /data/youtopia-private/pubg-review-job-20261201

/data/youtopia-open-training-venv/bin/python -B tools/run_review_analysis_job.py \
  --stage run --job /data/youtopia-private/pubg-review-job-20261201 \
  --out /data/youtopia-private/pubg-review-results-20261201
```

Qwen은 기존 GPU 학습 잠금을 사용한다. 학습 중에는 이 판독을 병렬 실행하지 않는다. 실제 모델 입력은 원문 하나이며 날짜·게임 ID·Steam 추천·플레이타임을 감성 정답으로 사용하지 않는다. 원문 메타데이터는 입력 작업에 보존하고 결과는 키·수정본 해시로 결합한다. `FAILED`, `ABSTAINED`, `NO_ASPECT_PREDICTED`를 구분하며 실패를 ‘평가 내용 없음’이나 부정으로 바꾸지 않는다. 성공 결과의 완료 마커는 마지막에 기록된다.

이 구성은 파일 수집·검사·명시한 로컬 모델의 실제 리뷰 판독까지다. 날짜별 통계와 사건 관련 표현은 실제 원문·원천 범위로 확인해야 하며, 특정 사건이 리뷰 변화의 원인이라는 결론은 별도 근거가 필요하다.
