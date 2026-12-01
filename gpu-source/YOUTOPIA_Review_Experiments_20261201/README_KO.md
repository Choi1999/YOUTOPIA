# 리뷰 분석 모델 실험 소스

2026년 12월 1일 제출용 공개 소스다. 실제 GPU에 전달한 실행 파일을 내용 변경 없이 모았으며, 모델·원문·정답·키·비공개 오류 목록은 별도 자산으로 남긴다. 이 폴더를 추가한 사실이 학습 완료나 서비스 배포 완료를 뜻하지 않는다.

## 읽는 순서

1. [현행 분류·라벨 기준](../canonical-reference-v1.3.2/README_KO.md)
2. [R3 학습 분할과 기준선](ml/reviews/R3_RUN_KO.md)
3. [공개 모델의 원본·추가 학습 비교](tools/REVIEW_OPEN_TRAIN_COMPARE_KO.md)
4. [외부 API 검증 비교](tools/REVIEW_API_VALIDATION_KO.md)
5. [상위 분야·감성 재채점](tools/REVIEW_PARENT_SCORING_KO.md)
6. [추론 결과를 서비스에 전달하는 도구](../../tools/REVIEW_FILE_ANALYZER_KO.md)

## 코드 구성

| 진입점 | 용도 | 실행에 필요한 별도 자산 |
|---|---|---|
| `tools/run_review_r3.py` | TF-IDF, TextCNN, 동결 KcELECTRA, 전체 미세조정 | R3 검수 데이터와 고정 기반 모델 |
| `tools/run_review_auxiliary.py` | 공개 NLI 또는 Steam 보조 과제 후 인간 정답 학습 | 승인된 보조자료, 기존 R3 실행 |
| `tools/run_review_label_pair.py` | 73개 항목 설명과 리뷰를 함께 판독 | Auxiliary 런타임, 기존 R3 실행 |
| `tools/release_review_silver.py`, `tools/run_review_silver_pair.py` | AI 라벨 자료 학습 후 인간 train794 최종 학습 | AI 자료와 비공개 제외 정책·오류 키 영수증 |
| `tools/run_review_precision_pair.py` | V2의 인간 학습 단계 positive-weight cap 보완 | 완료된 V2와 동일 분할 |
| `tools/run_review_api_validation.py` | 동일 검증99건의 OpenAI/Gemini baseline·prompt 비교 | 검증 계획과 사용자 API 키. 실행하면 비용 발생 |
| `tools/run_review_qwen_validation.py` | 공개 Qwen의 검증 추론 | 고정 Qwen 가중치, 기존 봉인된 검증 계획 |
| `tools/run_review_qwen_lora.py` | Qwen에 인간 train794로 QLoRA 추가 학습 | 고정 Qwen, 봉인된 원본 추론·R3 실행 |
| `tools/run_review_steamgauge_validation.py` | SteamGauge 원본의 상위 분야 전이 | 고정 ONNX 모델·매핑 |
| `tools/run_review_steamgauge_head.py` | SteamGauge 인코더 동결 후 새 분류층 학습 | 원본 모델·동일 train794 |
| `tools/score_review_parent_polarity.py`, `tools/compare_review_parent_api_validation.py` | 저장된 예측의 부모24 재채점·동일 표본 비교 | 기존 완료 결과. 새 추론·API 호출 없음 |
| `tools/score_review_qwen_format_adapter.py` | 원본 strict 결과와 별도로 형식 해석 보조 평가 | 봉인된 원본 Qwen 출력 |

세부 판독은 73개 항목 × 긍정·부정 146출력이고, 부모 채점은 12개 상위 분야 × 긍정·부정 24출력이다. 부모 재채점은 모델을 개선하거나 정답을 바꾼 실험이 아니다. SteamGauge 원본의 대응 범위와 Qwen의 출력 파싱 실패도 그대로 보고한다.

## 원본 코드와 실행 지문

`SOURCE_INVENTORY.json`은 각 파일의 SHA256과 원본 ZIP 내 경로를 기록한다. OpenModels TrainCompare와 Recovery의 실행 파일은 Qwen Format Adapter 전달본과 내용이 같으므로 중복 복사 대신 한 경로에 보존했다. 겹치는 모든 공개 실행 파일의 해시가 일치해야 통합한다. 과거 README·검증 기록·전달 당시 메타데이터는 `historical-delivery/`에 둔다. 과거 문서의 ‘학습 미실행’은 해당 ZIP을 만들던 시점의 상태다. 최신 실제 실행 결과는 저장소의 [발표 근거](../../docs/submission/)에서 별도로 확인한다.

기존 `gpu-source/YOUTOPIA_Review_Auxiliary_20261129`, `YOUTOPIA_Review_LabelPair_20261129`는 이전 pair 모델의 지문 검증을 위해 유지한다. 서비스 루트의 과거 `ml/`를 덮어쓰지 않는다. GPU에서 현재 실행 중인 원본 도구도 교체하지 않는다.

## 비공개 입력 제외

Silver/API 전달 ZIP의 `private_inputs/` 7개 파일은 공개 제출 소스에서 제외했다. 이 안에는 실제 제외 키·영수증·운영 정책이 포함되어 있어 코드를 실행하기 위해 별도로 공급해야 한다. 삭제한 자료를 임의 예제로 채워 학습 승인이나 검수 이력을 만들지 않는다. `tools/review_api_validation_config.example.json`과 `review_api_cost_scenario.example.json`은 키가 없는 공개 설정 예시다. 원본 ZIP의 내부 SHA256 목록은 과거 기록이며 공개 폴더 전체 검증에는 상위 `verify_source_inventory.py`를 사용한다.

실행기의 `/data/...` 기본값과 shell 문서 경로는 당시 GPU 운영 위치다. 다른 환경에서 재현할 때는 지원하는 명령 옵션·환경변수로 경로를 지정한다. 원본 실행의 `run.json` 또는 저장된 코드 지문을 새 위치에 맞춘다는 이유로 다시 작성하지 않는다.

## 오프라인 코드 검사

Python 3.12와 `ml/reviews/requirements.txt`의 호환 CPU 환경에서 이 폴더를 작업 디렉터리로 실행한다. 공개 모델 다운로드·CUDA·실제 API 호출을 하지 않는 합성 회귀 검사다. 실제 사용자 모델의 정확도 시험과 구분한다.

```bash
python -B -m unittest discover -s ml/reviews/tests -v
python -B -m unittest discover -s tools/tests -v
```

루트에서 모든 공개 소스의 보존 해시는 다음처럼 확인한다.

```bash
python3 -B gpu-source/verify_source_inventory.py
```

가중치 취득 전에 [외부 자산과 라이선스](../THIRD_PARTY_ASSETS_KO.md)를 확인한다. 이 소스 검사를 통과해도 실제 GPU 메모리·CUDA 호환성·실제 자료 접근·API 과금·배포 성공은 별도 확인이 필요하다.
