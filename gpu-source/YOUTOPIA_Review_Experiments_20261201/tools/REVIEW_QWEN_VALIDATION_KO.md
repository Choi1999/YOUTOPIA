# Qwen3-4B 추가 검증 실험

기존 모델을 덮어쓰지 않고 `Qwen/Qwen3-4B-Instruct-2507`의 검증 99건 분류를 추가한다. 모델 revision은 `cdbee75f17c01a7cc42f958dc650907174af0554`다. 별도 과제 학습 없이 공개 지시 학습 모델을 실행한다. 학습·최종 시험·외부 API 호출 단계는 없다.

기존 API 계획의 `openai_prompt` 지시문과 동일한 원문을 사용한다. 세부 73항목의 긍정·부정 146출력을 그대로 보존하고, 채점에서만 같은 상위 분야·감성으로 합쳐 24출력을 계산한다. 전체 리뷰의 단일 긍부정으로 바꾸지 않는다. API의 JSON-schema 제약 생성과 달리 Qwen은 일반 greedy 생성이므로 이 차이를 보고서에 남긴다. JSON 오류·미등록 라벨·중복 라벨·생성 한도 초과를 고쳐서 정답으로 만들지 않는다.

## 준비와 실행

코드와 함께 `score_review_parent_polarity.py`, 기존 `run_review_api_validation.py`, 고정 `ml/reviews/taxonomy.json`이 필요하다. GPU 실행 환경은 PyTorch·Transformers 4.51 이상·tokenizers·safetensors다. Accelerate·양자화·외부 API 키는 사용하지 않는다. 기존 학습용 패키지·가중치를 수정하지 않는 별도 실행 환경을 사용한다.

`bash tools/setup_review_open_models.sh`는 기존 `/data/youtopia-venv`의 NumPy 2.3.5·PyTorch 2.15.0+cu132·Transformers 4.57.6을 공유하는 새 `/data/youtopia-open-models-venv`를 만든다. 공유 경로는 새 환경의 `.pth`에 추가하고 CPU ONNX Runtime 1.23.2와 작은 필수 의존성만 새 환경에 설치한다. 설치 전후 기존 3패키지의 버전·모듈/RECORD 해시·실제 import 경로를 대조하고 기존/새 환경의 `pip check`와 import만 검사한다. GPU·모델 추론은 수행하지 않는다. 기존 환경이나 새 환경이 예상과 다르면 자동 업그레이드·덮어쓰기 없이 중단한다. `YOUTOPIA_OLD_VENV`, `YOUTOPIA_OPEN_VENV`로 별도 경로를 지정할 수 있다.

릴리스 다운로드 도구로 로컬 모델 캐시를 먼저 준비한다. 캐시에는 JSON/tokenizer/safetensors 파일과 `review-open-model-cache-v1`의 `READY.json`이 있어야 한다. 캐시의 모델 ID·고정 revision·모든 파일 SHA256을 대조하며 3개 가중치 shard는 공식 revision의 LFS SHA256·크기와도 직접 대조한다. 임의 pickle 또는 원격 코드는 읽지 않는다.

GPU SSH에서 코드 위치에 맞춰 실행한다. 아래 `python`은 준비된 별도 실행 환경의 Python이다.

```bash
python tools/run_review_qwen_validation.py --stage prepare \
  --model-path /data/youtopia-private/open-models/qwen3-4b-instruct-2507-cdbee75f \
  --out /data/youtopia-private/run-qwen3-4b-validation-20261201

python tools/run_review_qwen_validation.py --stage check \
  --out /data/youtopia-private/run-qwen3-4b-validation-20261201

python tools/run_review_qwen_validation.py --stage smoke \
  --out /data/youtopia-private/run-qwen3-4b-validation-20261201

python tools/run_review_qwen_validation.py --stage run \
  --out /data/youtopia-private/run-qwen3-4b-validation-20261201
```

`prepare`는 기존 API 계획과 V1 저장 예측의 고정 정답·키·순서·본문 해시를 검증한다. 원문은 기존 API 실행이 참조한 데이터셋의 `validation.jsonl`만 읽으며, 학습·시험·전체 인벤토리는 열지 않는다. 원문과 지시문만 모델 메시지로 전달하고 정답·리뷰 키·Steam 메타데이터는 전달하지 않는다. 검증 99건과 지시문은 새 비공개 결과 폴더에 고정한다.

`check`는 입력·코드·모델 파일 SHA를 검사한다. 이 단계의 성공은 GPU 추론 성공을 뜻하지 않는다. `smoke`는 검증 중 입력 토큰이 가장 긴 리뷰와 다른 한 리뷰, 최대 2건으로 실제 추론·메모리·시간·출력 형식을 확인한다. 모델을 BF16/SDPA로 CUDA에 올리고 batch 1로 실행한다. 최대 입력 16,384토큰·최대 출력 4,096토큰이며 입력을 자르지 않는다. 초과하면 명시적인 실패로 남긴다. 두 건의 시간으로 전체 99건 소요시간을 거칠게 추정하며 보장치로 해석하지 않는다.

같은 설정의 `smoke`가 통과해야 `run`을 실행한다. 기존 GPU 학습 잠금 `/data/youtopia-private/review-training.lock`을 획득하지 못하면 모델을 불러오기 전에 중단한다. 진행률에는 본문·키·정답을 출력하지 않는다. 중간 중단·실패를 포함해 시도한 단계는 자동 재실행하거나 덮어쓰지 않으며 새 실행 폴더로 구분한다.

## 저장 결과와 비교 범위

각 단계의 `validation_predictions.jsonl`에는 리뷰 키·본문 SHA·고정 정답·예측을 저장한다. 성공은 `status=SUCCESS`, 실패는 `status=FAILED, predicted=null`로 남긴다. 실패를 구체 평가 없음인 빈 배열로 처리하지 않는다. 원시 모델 출력은 저장하지 않고 SHA만 남긴다.

99건 모두 성공하면 `run/report.json`의 `metrics`에 세부 146출력과 상위 24출력 지표를 저장한다. 일부 실패하면 `successful_subset_metrics`와 coverage를 따로 저장한다. 기존 API·로컬 모델과 비교할 때는 **모든 비교 조건이 성공한 동일 리뷰 교집합**에서 다시 채점한다. 현재 API 한 조건에서 1건이 실패했으므로 Qwen 99건의 점수를 기존 공통 98건 점수와 바로 비교하지 않는다.

모델·데이터·지시문·코드 버전, 토큰·시간·실제 GPU 메모리, 출력 실패, 최종 시험 미개봉 상태가 보고서와 `READY.json`에 남는다. 검증 99건은 이미 개발에 반복 사용한 자료다. 이 결과를 미관측 최종 시험 성능이나 통계적으로 유의한 향상으로 표현하지 않는다. CPU의 synthetic 테스트는 실제 GPU 실행 성공과 구별한다.
