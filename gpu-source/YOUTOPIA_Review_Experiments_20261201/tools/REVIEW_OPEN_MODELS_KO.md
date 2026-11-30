# SteamGauge와 Qwen 추가 검증

완화한 채점 기준인 **상위 12개 분야 × 긍정·부정 = 24출력**을 두 후보와 기존 7조건에 동일하게 적용한다. 전체 리뷰를 단일 긍부정으로 바꾸지 않는다. 같은 분야의 서로 다른 세부 항목은 채점 때 합치고 중복 제거하며, 긍정과 부정이 함께 있으면 둘 다 보존한다.

| 추가 조건 | 가져오는 모델 | 실행과 판독 | 비교할 때의 한계 |
|---|---|---|---|
| Qwen guided | Qwen/Qwen3-4B-Instruct-2507 | L4 GPU, BF16, batch 1. 기존 API guided 지시문으로 146개 세부 항목·감성을 출력 | 일반 지시 학습 모델이며 이 프로젝트의 정답으로 추가 학습하지 않음. API와 생성 방식이 다름 |
| SteamGauge transfer | Aureliolo/game-review-reader, standard 559M | CPU ONNX, 2threads. 원래의 26개 평가 대상과 감성을 상위 분야에 대응 | 세부 73항목을 출력하는 모델이 아님. 불명확한 대응은 보류하며 CHARACTER 미지원도 정답 분모에 포함 |

공개 모델의 고정 revision과 가중치 해시를 검증한다. 공개 파일 약 **9.2GB**를 서버에서 내려받으며, 유료 API 호출·모델 학습·최종 시험 개봉은 없다. 기존 KcELECTRA 학습 환경과 모델, API 결과를 덮어쓰지 않는다. 새 환경은 기존 PyTorch·Transformers·NumPy를 읽어 재사용하고 CPU ONNX Runtime만 별도로 설치한다.

## GPU 서버에서 실행

배포 ZIP을 `/data/youtopia-upload`에 검증·해제한 다음 코드 디렉터리에서 실행한다.

```bash
bash tools/start_review_open_models.sh start
bash tools/start_review_open_models.sh status
```

`start`는 백그라운드에서 다음을 순서대로 수행한다.

1. 별도 실행 환경을 만들고 기존 패키지가 그대로인지 검사한다.
2. Hugging Face의 고정 공개 revision에서 가중치를 다운로드하고 검사한다.
3. 기존 고정 validation99와 원문·정답·분류표를 대조한다.
4. 긴 리뷰를 포함한 작은 실제 추론을 수행한다. 원문을 자동으로 자르지 않는다.
5. 작은 실행에 성공한 모델만 동일99건 전체를 판독한다. Qwen은 GPU 잠금, SteamGauge는 별도 CPU 잠금을 사용하여 병렬 실행한다.
6. 저장된 기존 7조건과 함께 상위24출력 비교표를 만든다.

일부 출력이 실패하면 해당 실패를 빈 예측으로 바꾸지 않는다. 완성된 결과의 coverage와 실패를 보존하고 모든 조건이 성공한 **같은 리뷰의 교집합**을 다시 채점한다. 원래 API 공통98건도 참고 결과로 남긴다. 새 조건의 전체99건 점수를 기존98건 점수와 직접 비교하지 않는다.

실행 로그는 `/data/youtopia-private/open-model-validation-20261201/launch/`에 있다. `output.log`는 환경·다운로드·비교, `qwen.log`와 `steamgauge.log`는 각각의 추론 진행률이다. 최종 종료 코드0은 파이프라인 완료, 2는 일부 추론 실패 또는 미완료를 뜻한다. 오류를 남긴 실험은 자동 덮어쓰기·재학습·반복 호출하지 않는다.

## 결과와 시간

Qwen 결과: `/data/youtopia-private/run-qwen3-4b-validation-20261201/run/`.
SteamGauge 결과: `/data/youtopia-private/run-steamgauge-validation-20261201/run/`.
최종 비교 위치는 `output.log`의 `REPORT:`에 출력되며 JSON·CSV와 봉인 파일을 저장한다. 모델별 원문 및 리뷰 키는 공개 비교표에 넣지 않는다.

다운로드 속도와 CPU·GPU 실제 성능은 아직 확인하지 않았다. 작은 실행 보고서에 실제 메모리·처리 시간과 전체99건의 거친 예상 시간을 기록한다. 긴 리뷰 두 건으로 추정한 시간은 보장치가 아니다. 두 모델을 실행하면 정확도가 오르거나 새벽 안에 끝난다고 미리 단정하지 않는다.

Qwen은 JSON 형식과 등록 라벨을 엄격히 검사한다. SteamGauge는 네이티브의 neutral, 기준 미달, 매핑 불가를 각각 기록하고 빈 부모 예측은 보류 결과로 해석한다. SteamGauge의 원문 분절·긴 문장 창과 타 분류표 대응은 새로운 전이 실험 조건이므로, 이 차이를 지운 채 모델 크기만의 효과로 설명하지 않는다.

검증99건은 이미 개발에 사용한 자료다. 결과를 최종 시험 성능·통계적 유의성·실서비스 완성으로 주장하지 않는다. 난도 등 주관적 평가는 이용자층과 상황에 따라 달라질 수 있다는 기존 해석 원칙을 유지한다.

공식 출처: [Qwen 모델](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507), [SteamGauge 모델](https://huggingface.co/Aureliolo/game-review-reader), [SteamGauge 코드](https://github.com/Aureliolo/steamgauge). 공개 모델 가중치는 제출 ZIP에 포함하지 않고 고정 다운로드 정보와 실행 코드를 제공한다.
