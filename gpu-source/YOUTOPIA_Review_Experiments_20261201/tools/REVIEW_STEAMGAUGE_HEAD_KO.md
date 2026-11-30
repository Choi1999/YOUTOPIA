# SteamGauge 고정 특징 + 사람 검수 데이터 분류층

기존 `steamgauge_parent_transfer` 결과를 그대로 남기고, 같은 공개 SteamGauge ONNX 인코더에서 뽑은 특징으로 **새 146출력 분류층**을 학습한다. 공개된 ONNX 그래프 전체를 미세조정하는 구현이 아니다. 인코더 파일과 네이티브 26항목 분류기는 변경하지 않으며, 새 분류층만 PyTorch CPU에서 학습한다.

입력은 기존 동결 분할의 **사람 검수 학습794건**이다. 검증99건은 임계값·epoch 선택과 비교에만 사용하고, 최종 시험99건은 열지 않는다. AI silver 자료는 이번 통제 비교에 자동 추가하지 않는다. 모든 출력은 세부73항목의 독립적인 긍정·부정146개를 보존한다. 채점은 같은 상위12개 분야×감성24개로도 계산한다. 혼합 감성은 긍정과 부정이 함께 존재하는 형태이며, 리뷰 전체를 단일 감성으로 바꾸지 않는다.

## 방식

공개 모델의 `pooled` 출력은 공식 모델 카드에 명시돼 있다. 기존 SteamGauge 실행기의 원문 분절·긴 문장 겹침 창·claim와 주변 문맥 입력을 재사용한다. 모든 창의 벡터를 리뷰 안에서 평균과 항목별 최댓값으로 합친 뒤, **리뷰당 하나의 정답 행**으로 학습한다. 원문 전체의 정답을 각 문장 창에 복사하지 않는다. 공개 그래프에 `pooled`가 없거나 차원·값이 유효하지 않으면 중단한다.

평균·표준편차 정규화는 학습 특징으로만 적합한다. 새 선형146분류층은 가중 BCE와 학습 데이터에서만 계산한 최대5의 양성 가중치를 사용한다. 학습에 양성이 하나도 없던 라벨은 추론에서 보류하지만, 검증 정답에 해당 라벨이 있으면 FN 분모에 유지한다. 기본은 seed42, 30epoch, 리뷰 batch64다. 작은 분류층의 학습보다 CPU에서 893건의 특징을 추출하는 작업이 오래 걸릴 수 있다.

임계값 후보는0.01~0.9의 고정15개다. 이번 실험은 사용자가 정한 상위분야 채점을 반영해 검증 parent24 Micro-F1, 정밀도, Macro-F1, 낮은 학습 weighted-BCE 순으로 epoch를 선택한다. 예전 KcELECTRA의 세부항목 Macro 우선 선택과 같은 정책이라고 표현하지 않는다. 검증 자료를 반복 사용한 개발 결과이며, 최종 시험 정확도나 통계적 유의성을 뜻하지 않는다.

네이티브 SteamGauge는26항목 문장 분류를 상위분야로 대응하고, 이 실험은 리뷰 단위 특징과 새146항목 분류층을 사용한다. 출력 구조와 풀링도 달라졌으므로 차이를 모두 인코더 미세조정 효과라고 해석하지 않는다.

## 실행 순서

기존 추가 학습 없는 SteamGauge99건 실행 결과가 봉인돼 있어야 한다. 공개 모델 파일은 기존 캐시를 재사용하며 유료 OpenAI·Gemini API를 호출하지 않는다. 별도 실행 환경의 CPU ONNX Runtime, PyTorch, NumPy가 필요하다.

```bash
python tools/run_review_steamgauge_head.py --stage prepare
python tools/run_review_steamgauge_head.py --stage check
python tools/run_review_steamgauge_head.py --stage smoke
```

기본 새 실험 경로는 `/data/youtopia-private/run-steamgauge-head-human-20261201`이다. 기본 원본 기준선은 `/data/youtopia-private/run-steamgauge-validation-20261201`이며 `--out`, `--baseline-run`으로 지정할 수 있다. 기존 GPU 잠금과 충돌하지 않는 `/data/youtopia-private/steamgauge-validation.lock`을 사용한다.

작은 실행은 가장 많은 창이 생기는 학습 리뷰를 포함한2건의 실제 CPU 특징 추출과 새 분류층 optimizer step을 확인한다. 실제 head 가중치 변경·유한한 gradient·CPU 장치·원본 ONNX 파일 불변을 검사하고, 연습용 분류층과 optimizer를 버린다. 원문을 자르거나 smoke 가중치를 본 학습으로 이어가지 않는다. `smoke/report.json`의 `projected_feature_extraction_seconds`는 전체794+99건 특징 추출의 거친 예상 시간이며, 전체 학습 시간의 보장치가 아니다.

작은 실행 확인 후 아래를 별도로 실행한다.

```bash
python tools/run_review_steamgauge_head.py --stage train
python tools/run_review_steamgauge_head.py --stage evaluate
```

`train`은 먼저 전체893건의 특징을 고정하고 새 CPU 분류층을 처음부터 학습한다. 특징 추출 실패를 ‘내용 없음’이나 빈 예측으로 바꾸지 않고 중단한다. `evaluate`는 선택된 분류층과 이미 고정한 검증 특징으로 동일99건의 예측을 만든다. 정규화·분류층 학습에 검증 정답을 gradient로 사용하지 않는다.

새 `model/head.npz`는 숫자 배열만 저장하고 `allow_pickle=False`로 읽는다. 원본 ONNX 가중치·기준선 예측·사람 정답은 덮어쓰지 않는다. 단계별 실패 폴더와 CLAIM도 보존하며 재실행으로 덮어쓰지 않는다. 결과는 `evaluation/{report.json,validation_predictions.jsonl,READY.json}`에 저장하고, 기존 조건들과 같은 성공 리뷰 교집합에서 비교한다. 실제 GPU 실행·서비스 반영은 포함하지 않는다.
