# 공개 모델의 추가 학습 전·후 비교

이 패키지는 직전 추론 전용 ZIP을 포함하는 대체본이다. 예전 ZIP을 따로 업로드할 필요가 없다. 추가 학습 전 결과를 먼저 남기고, 사람 검수 학습용794건을 사용한 모델을 다른 폴더에 만들어 비교한다. **새 OpenAI·Gemini 요청과 API 키는 필요 없다.** Hugging Face 공개 가중치와 Python 패키지 다운로드에 인터넷을 사용하며, 이전에 저장한 API 비교 결과는 읽기만 한다.

| 조건 | 우리 데이터 추가 학습 | 저장·평가 방식 |
|---|---|---|
| Qwen 공개 원본 | 없음 | 기존 guided 지시문으로 validation99 판독 |
| Qwen + QLoRA | 사람 검수 train794, 기본1 epoch | 4bit 기반 모델을 고정하고 LoRA 어댑터 학습. 평가 때는 원래 BF16 모델에 어댑터를 적용 |
| SteamGauge 공개 원본 | 없음 | 기존 26개 분류를 상위 분야에 대응하는 별도 전이 기준선 |
| SteamGauge + 학습 분류층 | 사람 검수 train794, 기본30 epoch | ONNX 특징 추출기는 고정하고 리뷰별 mean/max 특징으로 새146출력 분류층만 학습 |

SteamGauge 공개본은 추론용 ONNX이므로 두 번째 조건을 전체 모델 미세조정이라고 부르지 않는다. 분류층·리뷰 집계 방식이 달라진 실험이다. Qwen은 기존 지시문·원문·생성 설정을 그대로 보존하여 추가 학습 전·후를 비교한다. 공개 모델 원본과 기존 KcELECTRA 모델을 수정하지 않으며, 어댑터·분류층은 별도로 저장한다.

## 데이터와 채점

사람 검수 자료의 고정 분할은 train794 / validation99 / final-test99다. 이번에 정답1000건을 전부 학습에 넣지 않는다. 검증99건은 모델·임계값 선택과 비교에만 사용하고 최종 시험99건은 열지 않는다. 기존 보류7건·메타 참조1건도 변경하지 않는다.

이번 첫 통제 실험에서는 **사람 검수 학습용794건만** 사용한다. AI 라벨 자료를 자동으로 섞지 않는다. 이전 AI 보조 학습 결과에서 오탐 증가가 관찰됐으므로, 새 모델에 대한 첫 추가 학습은 이 조건으로 구분한다. 정답·정의·분할을 바꾸지 않고 데이터 계보와 코드·모델 버전을 봉인한다.

판독 출력은 같은146개 세부 항목·감성을 유지하고, 핵심 채점은 사용자가 정한 상위12분야×긍부정24개로 계산한다. 같은 분야의 다른 세부 항목을 맞히면 상위 채점에서 인정한다. 없는 평가를 만들거나 감성을 틀리면 여전히 오답이며, 긍정·부정 동시 평가도 보존한다. 기존7조건+새 공개 모델2조건+추가 학습2조건=11조건에서 모두 성공한 동일 리뷰 교집합을 재채점한다. 실패를 구체 평가 없음으로 바꾸지 않는다.

## GPU SSH 실행 순서

새 ZIP을 검증·해제한 코드 폴더에서 실행한다. 각 시작 명령은 백그라운드로 실행되므로 SSH 창이 바로 돌아온다.

1. 추가 학습 전 결과부터 확보한다.

```bash
bash tools/start_review_open_training.sh baseline
bash tools/start_review_open_training.sh baseline-status
```

기존 추론 파이프라인이 공개 모델 약9.2GB를 다운로드하고 별도 추론 환경을 준비한 뒤 두 모델의 작은 실행과 validation99 판독을 수행한다. 기존7조건과의 비교도 남긴다. 원본 추론 실행기와 다운로드 명세는 직전 ZIP과 동일하다.

2. 두 기준선의99건 실행이 끝나면 학습 환경과 실제 작은 학습을 검사한다.

```bash
bash tools/start_review_open_training.sh smoke
bash tools/start_review_open_training.sh status
```

Qwen은 새로운 `/data/youtopia-open-training-venv`를 사용한다. 기존 `/data/youtopia-venv`와 `/data/youtopia-open-models-venv`를 업그레이드하지 않는다. 현재 PyTorch CUDA13.2에서 bitsandbytes의 CUDA13.0용 공개 커널을 명시해 선택한다. 이 설정의 실제 작동은 GPU 작은 학습으로 확인하며, 설치·import 성공만으로 학습 성공이라고 표시하지 않는다. 실패하면 다른 정밀도로 몰래 전환하지 않는다.

Qwen 작은 학습은 가장 긴 학습 리뷰를 포함한 실제 optimizer 한 단계를 수행하고, 가중치·옵티마이저를 버린다. 본 학습은 원본 모델과 seed에서 새로 시작한다. SteamGauge는 학습 리뷰의 ONNX 특징 추출과 실제 분류층 갱신을 검사한다. 이 단계는 본 학습을 시작하지 않는다.

3. 두 작은 학습이 통과한 뒤 본 학습과 검증을 시작한다.

```bash
bash tools/start_review_open_training.sh train
bash tools/start_review_open_training.sh status
```

SteamGauge 특징 추출·분류층 학습은 CPU, Qwen QLoRA와 평가 추론은 L4 GPU를 사용한다. GPU 작업은 기존 학습 잠금을, CPU 작업은 별도 잠금을 사용한다. 학습 후 자동으로 validation99를 평가하고11조건 비교표를 만든다. `REPORT:`에 새 비교 결과 폴더가 출력된다.

## 소요 시간과 완료 범위

Qwen은 긴 지시문·원문 전체를 학습하므로 기존 KcELECTRA보다 훨씬 오래 걸릴 수 있다. 입력을 자르거나 정답을 창마다 복사해 시간을 줄이지 않는다. 전체 프롬프트의 대형 어휘 logits를 보관하지 않고, 답변 토큰에 필요한 causal logits·손실만 계산한다.

공개 Qwen 토크나이저와 로컬 보관 학습·검증 원문, 같은 분류표·판독 지침으로 길이를 점검했다. 학습794건은 답변을 포함해 합계10,300,637토큰, 최대14,380토큰이었다. 검증99건의 최대 입력은13,518토큰이었다. 입력 제한16,384토큰 안에 들어가며, 이 점검은 모델 가중치를 내려받거나 GPU 학습·추론을 실행한 결과가 아니다. 원격 실행은 저장된 원본 API 계획의 정확한 지시문을 다시 검증한다. 여기서 토큰 수는 로컬 GPU 처리량이며 API 과금이 아니다.

실제 시간은 작은 학습 보고서에서 확인한다.

- Qwen: `/data/youtopia-private/run-qwen3-4b-lora-human-20261201/smoke/report.json`의 `projection.requested_training_seconds`. 검증·모델 로드·저장 시간은 별도다.
- SteamGauge: `/data/youtopia-private/run-steamgauge-head-human-20261201/smoke/report.json`의 `projected_feature_extraction_seconds`. 학습794+검증99의 특징 추출 예상이며, 분류층 학습 시간은 별도다.

두 값 모두 소수 표본의 처리량으로 추정한 참고치다. 새벽 안에 완료된다고 보장하지 않는다. 기본 Qwen1 epoch도 측정 전 완료 시간을 단정할 수 없다. GPU 메모리 부족·커널 미지원·출력 오류는 그대로 실패로 기록한다.

학습 실행 로그는 `/data/youtopia-private/open-model-training-20261201/{smoke,train}/`에 있다. `output.log`는 전체 단계, `qwen.log`·`steamgauge.log`는 모델별 진행률이다. 단계별 폴더를 덮어쓰지 않으므로 실패한 단계를 무작정 재실행하지 않는다.

학습·평가 결과는 다음 새 폴더에 저장한다.

- `/data/youtopia-private/run-qwen3-4b-lora-human-20261201/`
- `/data/youtopia-private/run-steamgauge-head-human-20261201/`

기존 모델을 선택하면 추가 학습 전 상태로 돌아갈 수 있고, 원본 공개 모델·이전 KcELECTRA·API 결과를 삭제하지 않는다. 학습 후 점수가 내려가면 낮아진 결과도 보존하고 기존 모델을 유지한다. 검증99건을 반복 사용한 결과를 미관측 최종 시험 정확도나 통계적으로 유의한 향상으로 표현하지 않는다. 서버 서비스·DB·RAG 배포는 이 실험에서 변경하지 않는다.
