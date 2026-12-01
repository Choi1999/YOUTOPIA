# 메인 DB 작업과 로컬 모델 연결

`run_review_analysis_job.py`는 메인 PostgreSQL에서 내보낸 고정 작업 폴더의 `manifest.json`·`inputs.jsonl`·`READY.json`을 읽고, 명시적으로 선택한 로컬 모델로 판독한다. 결과는 새 비공개 폴더의 `manifest.json`·`results.jsonl`에 저장하고 마지막에 `READY.json`을 작성하여 메인 DB 반입 도구로 전달한다. GPU에서 Steam을 다시 수집하거나 별도 리뷰 DB를 만들지 않는다. OpenAI·Gemini 호출과 모델 학습 단계는 없다.

## 모델 선택은 명시적으로 한다

| family | 실제 실행 | 출력 | outputPolicy |
|---|---|---|---|
| `STEAMGAUGE_NATIVE` | 공개 standard ONNX, CPU 2threads | 상위24개만 | `NATIVE_PARENT_UNION_V1` |
| `STEAMGAUGE_HUMAN_HEAD` | 고정 ONNX feature와 완료된 사람 학습 분류층 | 세부146개 | `SIGMOID_GLOBAL_THRESHOLD_V1` |
| `QWEN_PUBLIC` | 공개 Qwen3-4B BF16, GPU | 세부146개 | `STRICT_CANONICAL_V1` 또는 `FORMAT_ADAPTER_V1` |
| `QWEN_QLORA` | BF16 원본과 완료된 adapter, GPU | 세부146개 | `STRICT_CANONICAL_V1` 또는 `FORMAT_ADAPTER_V1` |

원본 SteamGauge의 부모 항목을 임의의 세부 `UNSPECIFIED`로 바꾸지 않는다. 형식 adapter는 정확한 등록 라벨만 보존하는 별도 정책이다. unknown·빈 `{}`·중립·중복·fence·추론 한도 초과를 정답으로 바꾸지 않는다. 정책이 바뀌면 settings SHA와 modelKey가 달라져 별도 작업이 된다.

`--runtime-tools`는 기존 NLP 실행기의 `tools` 폴더다. 공개 Python 파일의 고정 SHA와 R3 분류표를 먼저 검사하고, 임의 Python이나 pickle을 불러오지 않는다. 실제 리뷰·사람 정답·가중치를 소스 저장소에 복사하지 않는다. 모델 준비 검사는 저장된 config·prompt·분류표·가중치·완료 보고서만 읽으며 학습794·검증99·시험99 본문을 읽지 않는다.

## 프로필 생성 예시

GPU 서버에서 **선택한 모델 한 가지**의 프로필을 생성한다. 모델을 자동으로 고르지 않는다. 아래 경로는 기존 공개 모델 실행 코드를 보관한 위치로 바꾼다.

```bash
/data/youtopia-open-models-venv/bin/python -B tools/run_review_analysis_job.py \
  --stage profile --family STEAMGAUGE_NATIVE \
  --runtime-tools /data/youtopia-upload/YOUTOPIA_Open_Models_TrainCompare_20261201/tools \
  --model-cache /data/youtopia-private/open-models/steamgauge-standard-c50298ec \
  --output-policy NATIVE_PARENT_UNION_V1 \
  --out /data/youtopia-private/selected-review-model.json
```

학습된 SteamGauge는 `--family STEAMGAUGE_HUMAN_HEAD --model-run /data/youtopia-private/run-steamgauge-head-human-20261201 --output-policy SIGMOID_GLOBAL_THRESHOLD_V1`을 사용한다. 이때 `--model-cache`는 빼고 나머지 인자는 동일하다.

공개 Qwen은 `--family QWEN_PUBLIC --model-run /data/youtopia-private/run-qwen3-4b-validation-20261201`을, 완료된 QLoRA는 `--family QWEN_QLORA --model-run /data/youtopia-private/run-qwen3-4b-lora-human-20261201`을 지정한다. QLoRA가 아직 학습 중이면 완료된 모델로 등록할 수 없다. Qwen은 선택한 출력 정책도 반드시 명시한다. QLoRA 평가용 실행에는 PEFT가 있는 별도 학습 가상환경을 쓰지만 worker가 학습을 시작하지는 않는다.

프로필 파일을 메인에 전달하여 DB 작업 생성에 사용한다. `modelKey`는 프로필 전체의 canonical SHA이며 가중치 버전, label schema, 실제 threshold와 settings SHA를 함께 묶는다. settings에는 worker 자체와 외부 NLP 실행기 코드 SHA도 포함하므로 코드가 바뀌면 기존 작업을 다른 구현으로 실행하지 않는다. threshold는 학습 보고서의 값을 그대로 쓰고 운영 중 임의로 조정하지 않는다.

## 고정 작업 실행

메인 DB가 만든 job 폴더를 GPU 서버 비공개 위치로 전송한 뒤 실행한다.

```bash
/data/youtopia-open-models-venv/bin/python -B tools/run_review_analysis_job.py \
  --stage check --job /data/youtopia-private/jobs/JOB_UUID

/data/youtopia-open-models-venv/bin/python -B tools/run_review_analysis_job.py \
  --stage run --job /data/youtopia-private/jobs/JOB_UUID \
  --out /data/youtopia-private/results/JOB_UUID
```

Qwen은 기존 `/data/youtopia-private/review-training.lock`을 사용하므로 진행 중인 QLoRA 학습과 겹치면 모델을 불러오기 전에 멈춘다. CPU SteamGauge는 별도 `/data/youtopia-private/steamgauge-production-inference.lock`과2threads를 사용한다. 모델 파일은 다시 다운로드하지 않는다.

job ID, 선택 app ID, 고정 ordinal, 리뷰 ID, revision SHA, 본문 SHA, 원래 작성·수정·수집·조회 시각을 검사한다. 리뷰 수정본 SHA는 기존 collector의 `REVISION_FIELDS`와 같은 방식으로 재계산한다. 모델에 전달하는 값은 **원문 text 하나**이며 게임명·추천값·플레이시간·날짜는 feature로 넣지 않는다. metadata는 고정 job/source observation에서 보존하고 메인 결과 반입 시 다시 결합한다. 날짜별 집계는 원래 작성일을 사용하고 추론 시간을 대신 쓰지 않는다.

출력은 `ANALYZED`, `NO_ASPECT_PREDICTED`, `FAILED`, `ABSTAINED`를 구분한다. 실패는 빈 labels와 오류 코드로 남기며 내용 없음으로 집계하지 않는다. SteamGauge native의 neutral·기준 미달·미대응 결과가 전부 비어 있으면 `ABSTAINED`이며 확정된 내용 없음이 아니다. 성공한 leaf 출력의 `parentLabels`는 정확한 상위 항목·감성 투영이어야 한다. 한 분야의 긍정과 부정은 둘 다 보존한다.

빈 작업도 선택된 app 범위와 modelKey를 유지한 빈 결과로 반환하되 실제 모델은 불러오지 않는다. 결과 폴더는 재사용하지 않으며 실패 중간의 CLAIM을 지워 완료로 덮어쓰지 않는다. `worker-report.json`의 합성 runtime 표시는 테스트 결과와 실제 추론을 구분한다. 모델 선택·평가가 끝나지 않았는데 서비스의 정확도가 확정됐다고 표현하지 않는다.
