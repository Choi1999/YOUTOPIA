# 완료된 SteamGauge를 보존하고 Qwen 형식 실패를 기록하는 복구

실제 서버에서 SteamGauge는 CPU로99건을 모두 처리했다. Qwen은 BF16 L4 추론·입력 길이·메모리 검사를 통과했지만 작은 실행2건의 출력이 JSON 계약과 맞지 않았다. `Python.h` 누락 메시지도 있어 개발 헤더를 별도로 보완한다. 헤더 메시지가 JSON 실패의 직접 원인이라고 단정하지 않는다. 기존 코드·실패 smoke·모델·예측은 보존한다.

이 도구는 답변을 고쳐서 성공으로 만드는 도구가 아니다. 같은 원본 Qwen 엔진·지시문·모델·생성 설정·엄격한 출력 파서를 사용한다. 실제 CUDA 실행에 성공한 봉인 기록을 확인하고, JSON 형식 오류를 평가의 실패 결과로 남기면서99건 기준선을 완성한다. 출력 한도 초과·컨텍스트 초과·GPU 오류가 있었던 작은 실행은 복구 대상으로 승인하지 않는다.

## 먼저 개발 헤더 설치

GPU 서버 SSH에서 실행한다.

```bash
apt-get update
apt-get install -y python3.12-dev build-essential
```

## 새 복구 ZIP 실행

기존 통합 ZIP의 폴더 `/data/youtopia-upload/YOUTOPIA_Open_Models_TrainCompare_20261201`는 그대로 사용한다. 복구 ZIP은 별도 폴더에 검증·해제한다. 새 폴더에서 다음을 실행한다.

```bash
bash tools/start_review_open_recovery.sh start
bash tools/start_review_open_recovery.sh status
```

시작 명령은 원본12개 의존 파일의 지문과 Python 개발 헤더를 먼저 검사한다. 가중치9.2GB를 다시 받거나 기존 가상환경에 패키지를 설치하지 않는다. OpenAI·Gemini API 요청도 하지 않는다.

두 작업을 병렬로 진행한다.

- SteamGauge: 완료된 원본99건을 기준선으로 삼아 `prepare → check → smoke → train → evaluate`를 독립 실행한다. 고정 ONNX 특징 추출기와 사람 검수 학습794건으로 새146출력 분류층을 학습한다. 작은 실행이 실패하면 본 학습을 중단한다.
- Qwen: 가장 긴 검증 리뷰를 포함한2건을 다시 진단하고99건을 새로 판독한다. 진단에서 여전히 JSON 오류가 나더라도 실제 GPU 실행이 성공했다면 전체 비교의 실패 결과로 기록한다. 기존2건을 재사용하거나 원래 smoke를 PASS로 변경하지 않는다. **Qwen 추가 학습은 이 명령에서 시작하지 않는다.**

기존 실행은 약20분의 Qwen99건 소요시간을 추정했지만, 헤더 보완 후의 실제 시간과 보장 관계는 없다. SteamGauge도 자체 학습 smoke가 전체 특징 추출 시간을 계산한다.

## 결과 확인

복구 로그는 `/data/youtopia-private/open-model-recovery-20261201/launch/`의 `output.log`, `steamgauge.log`, `qwen.log`에 있다. `status`로 각각 마지막 진행률과 종료 코드를 확인한다.

출력 구조 진단에는 JSON 여부·최상위 자료형·labels 키 여부 등만 표시한다. 원시 출력 텍스트는 서버의 비공개 진단 폴더와 Qwen `run/raw_outputs/`에 권한600으로 저장한다. 원문·리뷰 키·알 수 없는 출력 키 이름은 콘솔에 표시하지 않는다. 실제로 코드블록·다른 객체 형식 등을 생성했는지는 이 진단을 통해 확인하며, 이전 SHA만 있는 실패 출력의 원인을 소급해 단정하지 않는다.

Qwen99건은 기존 준비 폴더의 새 `run/`에, SteamGauge 학습 결과는 `/data/youtopia-private/run-steamgauge-head-human-20261201/evaluation/`에 남는다. 추가 실패는 `predicted=null`로 보존한다. 종료 코드2는 일부 실패가 남았음을 뜻할 수 있으므로99행이 봉인됐는지와 coverage를 함께 본다. 성공0건이면 F1을 억지로0 또는100%로 계산하지 않는다.

마지막에 SteamGauge 원본·분류층 학습 결과를 같은99건의 상위24 기준으로 요약하고, Qwen 기준선이 봉인되면 기존9조건 비교도 만든다. 원본 Qwen이 모두 형식 실패하면 전체 조건의 공통 성공 교집합은0건일 수 있다. 그때 비교 불가를 표시하며, 실패를 빈 평가로 치환해 교집합을 늘리지 않는다.

`99건 처리 성공`은 `99건 정답`을 뜻하지 않는다. 정밀도·재현율·Micro F1과 처리 성공률을 구별한다. SteamGauge는 고정 특징 추출기에 새 분류층을 붙인 실험이므로 전체 모델 미세조정이나 데이터만의 효과라고 표현하지 않는다.

## Qwen 추가 학습으로 이어갈 때

Qwen 기준선99행이 봉인되면 이전 통합본의 QLoRA 실행기를 직접 사용한다. SteamGauge가 이미 학습됐으므로 두 모델을 함께 새로 준비하는 이전 묶음 `smoke/train` 명령을 반복하지 않는다.

```bash
cd /data/youtopia-upload/YOUTOPIA_Open_Models_TrainCompare_20261201
bash tools/setup_review_open_training.sh
source /data/youtopia-open-training-venv/runtime.env
/data/youtopia-open-training-venv/bin/python -B tools/run_review_qwen_lora.py --stage prepare
/data/youtopia-open-training-venv/bin/python -B tools/run_review_qwen_lora.py --stage check
/data/youtopia-open-training-venv/bin/python -B tools/run_review_qwen_lora.py --stage smoke
```

이 단계에서도 실제 QLoRA 메모리·시간을 먼저 확인한다. 같은 설정의 작은 학습이 통과한 다음 `--stage train`, 완료 후 `--stage evaluate`로 이어가며, 두 학습 결과가 갖춰지면 `tools/compare_review_trained_open_models.py`로11조건을 비교한다. 최종 시험99건은 열지 않는다.
