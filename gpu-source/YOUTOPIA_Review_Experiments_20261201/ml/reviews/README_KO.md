# 한국어 리뷰 NLP — r3 / taxonomy v0.6 / guideline v1.3.2

현재 실행 안내는 [R3_RUN_KO.md](R3_RUN_KO.md)다. r3의 학습794 / 검증99 / 시험99 고정 분할을 그대로 읽는다. 원본·검수 기록은 비공개 경로에 보존한다.

현재 SparseFix는 빈 예측 문제를 다루는 학습 프로파일과 실행 schema v3를 사용한다. 원인·변경·검증 범위는 [희소 학습 보완](SPARSE_TRAINING_FIX_KO.md)을 참고한다. 기존 결과를 보존하고 새 실행 폴더에서 기준선부터 다시 학습한다. 새 신경망의 GPU 성능은 아직 미검증이다.

- 반입: `python -m ml.reviews import-r3 --bundle PRIVATE/r3 --base PRIVATE/safe-base --out PRIVATE/dataset`
- 단계별 실행: `python tools/run_review_r3.py --help`
- 서버 상태 조회: `python3 tools/review_gpu_probe.py`
- 검증: `python -m unittest discover -s ml/reviews/tests -v`

실행 순서는 `prepare → check → baseline → train → evaluate → compare`다. baseline에서 M0/M1/M2 검증 결과를 먼저 보존한 다음 train에서 M3를 독립적으로 학습한다. 핵심 비교 M2/M3는 동일 사전학습 원본을 사용한다. baseline 없이 train을 실행할 수 없고, 최종 시험은 모든 설정을 확정한 뒤 같은99건으로 비교한다. [실행 계획 점검](PLAN_AUDIT_20261129_KO.md)에 변경 이유와 확인 범위를 정리했다.

현재 73개 leaf × 독립 긍정/부정 =146출력이다. 같은 leaf의 양극성은 둘 다 남기며 혼합은 집계에서 계산한다. 모델은 리뷰별 항목 존재를 학습하며 의견별 근거 구절을 추출하는 모델이 아니다.

r3는 파일럿 출처만으로 제외하지 않는다. 현재 export에서 승인된 보류7건과 메타 참조1건은 텍스트 전용 완전 정답 실험 밖에 보존한다. 기존 승인·규칙 정리 기록을 새 인간 검수로 바꾸지 않는다. 교육 효과는 제외하고 게임 내 튜토리얼·규칙 안내는 유지한다.

긴 리뷰는 겹치는 토큰 구간을 읽고 항목별 max-logit pooling 후 리뷰당 손실을 한 번 계산한다. 본문·제외 문자열을 유지하고 리뷰 라벨을 각 구간에 복제하지 않는다. 실행마다 데이터·모델·토크나이저·정책·분할·입력 범위를 묶어 기록한다.

네 자체 조건(TF-IDF/LR, TextCNN, 고정 KcELECTRA+헤드, 전체 미세조정)과 OpenAI/Gemini 각각 baseline/prompt를 비교한다. API는 [별도 안내](API_BENCHMARK_KO.md)를 따르며 실제 키·명시적 모델·예산·실호출 설정이 필요하다. 오프라인 준비와 모킹 검증은 유료 호출이나 실제 GPU 학습을 뜻하지 않는다.

학습·선택은 train/validation만 사용하고 최종 시험으로 프롬프트·임계값·모델을 조정하지 않는다. 지표에는 표본 수와 미지원 항목을 함께 표시한다. 난도는 이용자들의 주관적 평가이며 절대 난도 순위나 플레이시간 기반 숙련도로 환산하지 않는다.

DB 자동 전송·웹·챗봇·RAG는 별도 후속 연결이다. 현재 단계별 도구는 운영 DB와 서버 설정을 바꾸지 않는다. 과거 v1.3.0 importer/build와 제외 정책 문서는 [보존본](README_v1.3.0_KO.md)에 있다. 현재 r3를 그 경로로 다시 반입하거나 분할하지 않는다.
