# SteamGauge 별도 검증 실험

검증 99건에 이미 학습된 SteamGauge를 적용하고, 동일한 상위 12분야 × 긍정·부정 24개 출력으로 채점한다. 재학습·외부 API 호출·최종 시험 개봉은 하지 않는다. 기존 KcELECTRA 실험, API 예산, 서비스 코드를 변경하지 않는다.

SteamGauge는 자체 26개 subject와 3개 polarity를 판독한다. 우리 73개 세부 항목을 판독하는 모델은 아니므로 **상위 분류로 대응한 별도 전이 실험**으로 보고한다. 기존 세부 모델의 146개 출력 성능으로 표시하지 않는다.

## 모델과 입력

- 기본: `Aureliolo/game-review-reader`, revision `c50298ecb7bc5dd5be74fe5af9f0a5a7daf9c696`, 약 559M, ONNX 파일 약 1.12 GB.
- 선택 가능한 별도 조건: `Aureliolo/game-review-reader-small`, revision `cdaef258b8a2d848e131a5d355f676d11d8b34b4`. 작은 모델을 쓰려면 새 run 폴더와 해당 모델 ID·revision을 모두 지정한다.
- 두 모델 모두 공개된 ONNX·reader·tokenizer의 SHA256을 코드에 고정했다. 로컬 파일이 정확히 일치해야 한다. 실행기는 모델을 다운로드하지 않는다.
- 기본 실행: ONNX Runtime CPU, CPU 스레드 2개, 배치 8개. GPU에서 Qwen을 실행하는 작업과 분리할 수 있다. 실제 소요 시간은 smoke 결과로 확인한다.
- `reader.json`의 subject 순서와 polarity 순서 `praise/complaint/neutral`, 공개 subject·한국어 임계값을 유지한다. subject의 softmax 확률이 두 임계값을 모두 넘어야 답한다. 검증 정답에 맞춰 임계값을 조정하지 않는다.
- Steam 추천값·게임명·플레이시간·정답은 모델 입력에 제공하지 않는다. VR 전용 여부도 제공하지 않아 `Played in a VR headset.` 문구를 추가하지 않는다.

리뷰를 문장부호·줄바꿈으로 기계 분할한다. 긴 조각은 원문을 빠뜨리지 않도록 최대 48토큰, 8토큰 중첩으로 나눈다. 원래 claim과 그 위치를 중심으로 잡은 리뷰 문맥을 pair로 입력한다. 공개 Rust reader의 중심 문맥 계산과 small-capitals 치환을 따른다. 최대 입력은 128토큰이며 주 평가 구절을 자르지 않는다. 입력 예산을 넘으면 선택적인 주변 문맥만 줄이고, 그래도 넘으면 실패로 중단한다. 모든 오프셋은 원문 Unicode 코드포인트 `[start,end)`다.

이는 사람이 구분한 atomic claim이나 원래 SteamGauge 수집기의 분할과 동일하다는 뜻은 아니다. 한국어 문장 내부의 대조·비유·복수 평가를 기계 분할이 완전히 해결하지는 않는다. 원문과 평가 구절의 범위를 보존하고 이 차이를 결과에 기록한다.

## 고정 대응표

| SteamGauge subject | 우리 상위 분야 |
|---|---|
| accessibility, controls, tutorial | USABILITY |
| audio | SOUND |
| bugs, compatibility, performance | TECHNICAL |
| community, multiplayer | SOCIAL |
| content, mods | CONTENT |
| difficulty | BALANCE |
| gameplay | GAMEPLAY |
| graphics | GRAPHICS |
| language, policy, updates | OPERATIONS |
| monetisation, price | MONETIZATION |
| story | STORY |
| atmosphere, genre, licensing, offtopic, verdict, vr | UNMAPPED |

`CHARACTER`에 대응하는 subject가 없다. 해당 정답도 **24개 전체 채점 분모에 유지**하여 놓친 예측으로 평가한다. 애매한 subject를 임의로 세부 코드에 배정하지 않는다. 긍정·부정을 리뷰별 집합 합집합으로 보존하고 상쇄하거나 다수결하지 않는다.

임계값 미달, 중립, 미대응 subject는 native audit에서 각각 `ABSTAIN_CONFIDENCE`, `NEUTRAL`, `UNMAPPED_SUBJECT`로 구분한다. 부모 출력이 빈 경우 `NO_MAPPED_PREDICTION_ABSTENTION`으로 남긴다. 이를 확정적인 ‘평가 없음’으로 선언하지 않는다. 채점에는 빈 예측으로 포함되므로 실제 긍부정 정답을 놓치면 FN으로 계산한다. 개별 리뷰의 입력·출력 검증 오류는 `predicted=null, ok=false` 실패 행으로 남기고 나머지 리뷰를 계속 처리한다. 모델 로드·ONNX 실행 환경 오류는 중단한다. 실패가 있으면 99건 전체 F1을 확정하지 않고 성공률과 공통 성공 부분집합 결과를 표시한다.

## 실행 순서

공식 모델 파일과 별도 실행 환경은 배포 패키지의 준비 명령으로 먼저 준비한다. 기존 학습 venv의 PyTorch를 교체할 필요가 없다. 이 도구의 추가 런타임은 `onnxruntime`, `tokenizers`, `numpy`다. CPU ONNX만 사용할 때 CUDA ONNX 패키지는 필요하지 않다.

서버 SSH에서 도구가 있는 폴더로 이동한 후 실행한다. `score_review_parent_polarity.py`와 고정 `taxonomy.json`도 같은 배포 묶음에 있어야 한다.

```bash
YOUTOPIA_STEAM_RUN=/data/youtopia-private/run-steamgauge-standard-20261201
YOUTOPIA_OPEN_PY=/data/youtopia-open-models-venv/bin/python

"$YOUTOPIA_OPEN_PY" run_review_steamgauge_validation.py \
  --stage prepare --out "$YOUTOPIA_STEAM_RUN" \
  --model-dir /data/youtopia-private/open-models/steamgauge-standard-c50298ec

"$YOUTOPIA_OPEN_PY" run_review_steamgauge_validation.py \
  --stage check --out "$YOUTOPIA_STEAM_RUN"

"$YOUTOPIA_OPEN_PY" run_review_steamgauge_validation.py \
  --stage smoke --out "$YOUTOPIA_STEAM_RUN"
```

smoke는 검증 본문 중 가장 짧은 리뷰와 가장 긴 리뷰에 실제 ONNX 추론을 실행한다. 품질에 따라 임계값·모델·설정을 선택하지 않는다. 초기 로드 시간, 두 리뷰의 처리 시간, 토큰 창 수와 99건 예상 시간을 기록한다. 예상 시간은 확정 소요 시간이 아니다. ONNX의 실제 공급자가 CPU인지 함께 확인한다. GPU 최대 메모리를 측정했다고 주장하지 않는다.

smoke 성공 후 전체 실행과 채점:

```bash
"$YOUTOPIA_OPEN_PY" run_review_steamgauge_validation.py \
  --stage run --out "$YOUTOPIA_STEAM_RUN"

"$YOUTOPIA_OPEN_PY" run_review_steamgauge_validation.py \
  --stage score --out "$YOUTOPIA_STEAM_RUN"
```

모든 실제 추론 단계는 기존 `/data/youtopia-private/review-training.lock`을 사용한다. 다른 자체 모델 학습·추론이 잠금을 갖고 있으면 중단한다. Qwen도 동일 잠금을 쓴다면 순서대로 실행한다. 기존 잠금 파일을 삭제하지 않는다.

## 저장·검증

- `run.json`, `READY.json`: 설정·코드·모델·분류 대응·원본 identity 고정.
- `smoke/report.json`: 실제 실행 시간과 99건 처리 예상.
- `run/validation_predictions.jsonl`: 리뷰 키·본문 해시·원래 V1의 leaf gold 순서·부모 예측·정상 처리 여부·abstention 상태. 정답은 저장과 채점에만 사용한다.
- `run/native_predictions.jsonl`: 구절·문맥 원문 오프셋, native subject·polarity·확률·적용 임계값·대응 여부. 원문 문자열은 출력하지 않는다.
- `run/report.json`, `run/READY.json`: 실제 추론·runtime·파일 무결성·출력 공간과 고정 identity.
- `score/report.json`: 전체 99건의 Precision·Recall·Micro/Macro F1·Exact Match·TP/FP/FN·지원 표본 수와 한계.

각 단계는 기존 결과를 덮어쓰지 않는다. 실패한 단계의 claim도 보존한다. 재시도는 원인을 수정하고 새 run 이름으로 시작한다. 원래 데이터의 train/test/inventory/merged gold는 열지 않는다. 검증 99건은 고정된 원본 manifest와 V1 봉인 결과를 서로 대조한다.

다른 조건과 비교할 때 Gemini 기본 조건의 실패 1건을 제외한 **공통 성공 98건**의 결과도 같은 도구로 따로 비교한다. 99건 값과 98건 값을 섞지 않는다. 이 검증셋은 여러 차례 개발에 사용했으므로 최종 시험 성능이나 통계적 유의성으로 표현하지 않는다. SteamGauge 공개 점수는 별도 코퍼스·분류·분모의 결과이므로 우리 검증 F1로 옮기지 않는다.

## 검증과 출처

```bash
python3 -m unittest discover -s tools/tests \
  -p test_run_review_steamgauge_validation.py -v
```

합성 회귀 검증은 실제 모델 정확도·서버 속도·GPU 실행 성공을 증명하지 않는다.

- [공식 SteamGauge](https://github.com/Aureliolo/steamgauge), Apache-2.0.
- 공개 reader 구현의 `Encoder::prepare`, `centred`, `Provenance::bar`와 `small-capitals.json`을 참조했다.
- [표준 모델](https://huggingface.co/Aureliolo/game-review-reader).
- [작은 모델](https://huggingface.co/Aureliolo/game-review-reader-small).
- [공식 평가 방법](https://github.com/Aureliolo/steamgauge/blob/main/docs/accuracy.md).

이 어댑터는 공개 reader의 임계값·중심 문맥·small-capitals 로직을 참조한다. 원 프로젝트와 모델의 라이선스 고지는 배포 묶음의 NOTICE에 보존한다.
