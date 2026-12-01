# r3 학습·비교 실행 안내

현재 자료는 taxonomy v0.6 / guideline v1.3.2의 r3다. 원본1,000건을 보존하고, 이번 텍스트 전용 실험에는 학습794 / 검증99 / 시험99, 총992건을 사용한다. 승인된 보류7건과 메타 참조1건은 별도 보존한다. 이전906 후보 수치는 사용하지 않는다. 검수·AI 정리 기록을 새 인간 검수로 바꾸지 않는다.

현재 학습 실행본은 SparseFix다. 첫 GPU 실행에서 확인한 빈 예측 문제와 변경 사항은 [희소 학습 보완](SPARSE_TRAINING_FIX_KO.md)에 기록했다. 데이터 r3는 동일하며 학습 프로파일과 실행 설정이 바뀌었다. 확인된 GPU 경로에서는 새 코드 폴더에서 `bash tools/start_review_r3_sparse.sh`로 별도 `run-r3-sparse-20261129`의 prepare/check/baseline을 시작할 수 있다. 이전 실행 결과는 보존한다.

## 서버에서 먼저 확인

GPU 서버는 마지막 확인 당시 L4 VRAM24GB / 시스템RAM48GB / vCPU4였다. GPU 드라이버 인식과 PyTorch CUDA 실행은 별도다. 코드·모델·검수 자료를 옮기기 전에 SSH 접속과 저장 위치를 확인한다. 과거 추가400GB 디스크가 비어 있었더라도 현재 상태를 확인하지 않고 포맷하지 않는다.

프로젝트 폴더에서 다음 명령은 조회와 작은 CUDA 할당 검사만 한다. 설치·디스크 포맷·외부 API 요청은 하지 않는다.

```bash
python3 tools/review_gpu_probe.py
```

PyTorch가 없거나 CPU 빌드라면 GPU 런타임 준비가 필요하다. 출력된 드라이버·Python·기존 설치 상태를 기준으로 공식 PyTorch CUDA 패키지를 선택한다. 이 안내는 GPU에 특정 CUDA wheel이 설치됐다고 가정하지 않는다. 나머지 패키지는 `ml/reviews/requirements.txt`로 고정한다.

기반 모델은 `assets.py`에 고정된 beomi/KcELECTRA-base revision의 검증된 `safe-base` 전체 폴더를 사용한다. 이 환경에 이미 준비된 safetensors 모델은 약487MiB다. GPU 서버에 자동 전달되지는 않는다. 코드 ZIP과 별도로 모델 전체를 전송한 뒤 READY 해시를 검증한다. 원본 bin에서 다시 변환할 경우 `import-base`의 고정 해시·patched PyTorch 검사를 통과해야 한다. 임의 pickle 모델을 불러오지 않는다.

## 파일 배치

예시 구조다. `/data`는 실제 확인한 작업 디스크 마운트 경로로 바꾼다. 실제 리뷰·승인 기록·실험 결과는 코드 저장소 밖에 둔다.

```text
/data/youtopia-code/             코드
/data/youtopia-private/r3/       압축을 푼 r3의 CURRENT.json이 있는 폴더
/data/youtopia-private/safe-base/ READY.json이 있는 기반 모델
/data/youtopia-private/run-r3/    새 실행 결과 폴더
```

## 단계별 실행 — 기준선 분리 개정, 2026-11-29

실행 순서는 `prepare → check → baseline → train → evaluate → compare`다. `baseline`에서 멈춰 검증 결과를 확인한 뒤 별도 `train` 명령으로 전체 미세조정을 시작한다. 최초 코드 ZIP의 단일 `train` 흐름에는 이 정지 지점이 없었다. 현재 SparseFix는 실행 설정 schema v3를 쓰므로 최초 v1/StageFix v2 실행 폴더에 덮어쓰지 않는다. 이미 검증한 원본 r3 자료와 safe-base는 재사용한다.

코드 폴더에서 실행한다. `python`은 검증한 Python 가상환경의 실행 파일이다. 첫 prepare 시 학습 설정과 코드 지문을 고정한다. 이후 코드를 바꾸거나 batch/seed/모델을 변경하려면 새 실행 폴더를 사용한다. 준비 실패 폴더도 자동 삭제하거나 성공으로 덮어쓰지 않는다.

```bash
python tools/run_review_r3.py --stage prepare \
  --bundle /data/youtopia-private/r3 \
  --base /data/youtopia-private/safe-base \
  --out /data/youtopia-private/run-r3 \
  --device cuda --batch-size 4 --epochs 5 --seeds 42

python tools/run_review_r3.py --stage check --out /data/youtopia-private/run-r3
```

prepare는 r3 파일·본문·타깃·입력 범위·고정 분할·중복·정책 해시와 기반 모델을 검사한다. 기존 r3 로더의 의미를 보존해 현재 학습기 내부 형식으로 연결한다. 영어감성 POSITIVE/NEGATIVE와 내부 긍정/부정은 명시적으로 같은 순번에 매핑하며, 그 대응과 원래 스키마 해시를 저장한다. 정답·이유·게임명·메타데이터는 모델 입력에 넣지 않는다. 원 승인 계보는 비공개 source-inventory에 그대로 보존한다.

check의 READY_OFFLINE_INPUTS는 준비 자료와 의존성이 유효하다는 뜻이다. 실제 GPU 학습 성공을 뜻하지 않는다. 먼저 별도 실행 폴더에서 `--epochs 1 --kinds frozen --batch-size 2`로 prepare/check/baseline까지 작은 실행을 확인한 뒤 본 실험 설정을 고정하는 것이 좋다. 이 smoke에서도 검증 자료로 성능·프롬프트를 반복 선택한 이력은 기록하고 최종 시험을 평가하지 않는다. CUDA 행렬곱 성공만으로 모델 학습까지 성공했다고 보고하지 않는다.

### 기준선 확보

핵심 비교는 M2와 M3다. M0/M1은 보조 기준선이며 기본 실행에는 네 조건이 포함된다.

| 조건 | 원본과 학습 범위 | 실행 단계 |
|---|---|---|
| M0 `tfidf` | 문자 TF-IDF + Logistic Regression, train에서 적합 | baseline |
| M1 `textcnn` | 임베딩·CNN 무작위 초기화, train에서 학습 | baseline |
| M2 `frozen` | 고정 KcELECTRA 원본, 인코더 동결, 새 분류층만 학습 | baseline |
| M3 `full` | 동일한 KcELECTRA 원본에서 독립 초기화, 인코더와 새 분류층 학습 | train |

KcELECTRA 원본에는 이 프로젝트의 146출력 분류층이 없다. 따라서 무작위 분류층의 F1을 자연어 모델의 과제 성능으로 보고하지 않는다. M2도 분류층 학습은 필요하다. ‘학습 전 기준선’은 인코더를 게임 리뷰 정답으로 전체 미세조정하기 전의 M2를 뜻한다. M2의 학습된 가중치를 M3로 넘기지 않는다.

```bash
python tools/run_review_r3.py --stage baseline --out /data/youtopia-private/run-r3
```

이 명령은 전체 미세조정을 시작하지 않는다. `baseline/selection.json`, 모델별 `report.json`, `history.json`(신경망), `validation_comparison.png`에 검증 결과와 임계값·학습 시간·종료 epoch가 남는다. `validation_predictions.jsonl`과 `validation_errors.jsonl`에는 선택된 체크포인트의 검증 예측과 오분류를 저장한다. 학습794건으로 적합하고 검증99건으로만 선택한다. 최종 시험99건의 예측·성능 계산은 하지 않는다. 수치가 나쁘다는 이유만으로 정답이나 최종 시험 분할을 바꾸지 않는다.

### 전체 미세조정과 비교 조건 확정

```bash
python tools/run_review_r3.py --stage train --out /data/youtopia-private/run-r3
```

baseline이 없거나 분할·모델 조건·seed·epoch·batch가 달라지면 train을 차단한다. 이미 최종 시험을 평가한 baseline으로 이어가는 것도 차단한다. 기존 기준선 체크포인트는 해시를 확인해 그대로 복사하고 M3만 새로 학습한다. 마지막에 네 조건을 합쳐 검증 자료로 모델을 선택한다. 기준선 재학습으로 결과를 바꾸지 않는다. `--kinds frozen full`로 핵심 두 조건만 선택할 수 있지만 full만 지정해 M2를 생략할 수는 없다.

seed42 1회부터 시작하고 실제 실행 시간을 측정한다. 단일 seed 결과로 반복 실행의 안정성이나 유의한 향상을 주장하지 않는다. 반복 seed를 쓸 경우 prepare부터 함께 고정하고 같은 seed 목록으로 모든 조건을 실행한다. 임계값·학습 종료·모델 선택은 검증 자료만 사용한다.

현재 r3 학습은 train에서만 계산한 불균형 가중치를 사용한다. 전역 임계값 후보는0.01~0.9의 고정15개이며 검증 Macro/Micro 기준으로 선택한다. epoch 선택은 검증 Macro/Micro/낮은 weighted BCE 순서다. 최대5 epoch 기본 실행에서는5회 확인한다. 상세 수식과 제한은 희소 학습 보완 문서를 따른다. 학습 프로파일이 다른 이전 기준선을 새 full 조건에 재사용하지 않는다.

긴 리뷰40번은862토큰이다. 신경망에는 최대512토큰의 겹치는 구간을 전달하고, 구간별 로짓을 같은 리뷰 안에서 항목별 max로 합친 뒤 리뷰당 BCE 손실을 한 번 계산한다. 리뷰의 모든 정답을 각 구간의 정답으로 복제하지 않는다. TF-IDF는 전체 본문을 그대로 읽는다. 예측 때도 동일한 구간 정책을 사용한다.

### 고정 최종 시험과 종합 비교

로컬 가중치·임계값·모델 선택을 확정한 다음 최종 시험을 실행한다. OpenAI/Gemini까지 비교할 계획이면 해당 API의 모델 ID·프롬프트·요청 설정도 성능을 보기 전에 `benchmark-plan`으로 고정한다. 단계별 도구는 API 계획 파일을 검사하거나 유료 호출을 실행하지 않으므로 이 준비 완료 여부는 별도로 확인해야 한다. API가 준비되지 않은 로컬 전용 시험 결과를 8조건 전체 비교 완료로 표현하지 않는다.

```bash
python tools/run_review_r3.py --stage evaluate --out /data/youtopia-private/run-r3
python tools/run_review_r3.py --stage compare --out /data/youtopia-private/run-r3
```

최종 시험에서는 동결된 모든 로컬 조건을 동일99건에 평가하며, 기준선 결과도 이때 최종 시험 수치로 남긴다. M2의 검증 F1과 M3의 시험 F1을 전후 향상으로 비교하지 않는다. 최종 시험으로 모델·임계값·프롬프트를 다시 선택하지 않는다. 시험 중복 실행을 차단하며, 실패한 claim 파일을 지워 시험을 다시 여는 절차는 제공하지 않는다. 새 실행 폴더를 만든다는 사실만으로 이미 확인한 시험 세트가 다시 미관측 시험이 되지는 않는다.

epoch 중간 optimizer 재개는 지원하지 않으며 실패 원인을 확인한 뒤 새 실험으로 시작한다. compare에는 실행한 로컬 조건만 실제 값이 들어가고 외부 조건은 NOT_RUN/N/A다. API 최종 결과까지 준비되면 별도 `python -m ml.reviews compare --local LOCAL_FINAL --external API_FINAL --out NEW_COMPARISON` 명령으로 계보가 일치하는 보고서를 결합한다.

## API와 서비스는 다음 단계

OpenAI/Gemini는 각각 baseline/prompt 조건을 유지한다. 두 조건 모두 같은 분석 범위를 받고 prompt에 추가 판독 지침을 적용한다. 같은 고정 시험99건이므로 최초 네 조건은396회 요청이다. 모델 ID·실제 키 접근·지출 상한을 확인한 뒤 `API_BENCHMARK_KO.md`를 따른다. 위 실행 도구는 유료 호출이나 키 발급을 하지 않는다.

학습은146개 독립 출력의 BCE/sigmoid 방식이다. 출력 점수를 보정된 확률로 표시하지 않는다. Micro F1, 전체146출력 Macro와 표본 있는 출력 Macro, 분류별 Precision/Recall/F1/support, Hamming loss, 내용 없음 판정과 실패율을 구분한다. 시험에는39개 세부분류만 등장하므로73개 모두 검증했다고 표현하지 않는다.

GPU 추론→CPU 서비스 DB 자동 전송과 웹/챗봇 연결은 별도 후속 작업이다. 이 코드는 DB 구조나 권한을 바꾸거나 서비스를 재시작하지 않는다. 실제 학습 완료·정확도·GPU 성능은 실행 결과로 보고한다.

## 공개 보조 학습 확장 조건

사용자가 승인한 공개 자료 선행 학습은 [별도 실행 안내](AUXILIARY_RUN_KO.md)를 따른다. 기존10epoch 결과를 보존하고 NLI→동일794건, Steam→동일794건을 새 조건으로 실행한다. 이 문서의 원본 네 조건과 기존 명령을 바꾸거나 기존 실행 폴더에 보조 인코더를 덮어쓰지 않는다. 최종 시험99건은 아직 열지 않는다.

## 설명을 함께 읽는 추가 비교 조건

원본·보조 조건의 검증 오류와 점수 진단 후, 기존 분류표의 설명을 실제 입력에 연결하는 [리뷰–항목 설명 비교 조건](../../tools/REVIEW_LABEL_PAIR_KO.md)을 별도로 추가했다. 기존 실행 코드·체크포인트는 유지하고, 작은 GPU 실행으로 작동과 계산량을 확인한 뒤 새 기반 모델에서 본 학습한다. 이 추가 실행에도 학습794/검증99만 사용하며 최종 시험은 열지 않는다.
