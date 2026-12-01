# 발표용 집계 그림

[generate_figures.py](generate_figures.py)는 이 폴더의 공개 집계 CSV만 읽는다. 서버·DB·외부 API·학습 정답·원문에 접근하지 않는다. Python에 Matplotlib과 한국어 글꼴이 있는 환경에서 다음 명령으로 그림 4종의 SVG·PNG를 다시 만든다.

```bash
python3 docs/submission/generate_figures.py
```

기존 그림을 유지하고 태그 CCU 그림만 추가·갱신하려면 다음처럼 실행한다. `--only`는 `validation98`, `validation99`, `pubg`, `tag-eda` 중 한 그림을 선택한다.

```bash
python3 docs/submission/generate_figures.py --only tag-eda
```

자동으로 글꼴을 찾지 못하면 `--font /실제/한국어글꼴파일`을 지정한다. 설치된 글꼴과 Matplotlib 버전에 따라 렌더링 바이트는 달라질 수 있다. 수치 출처는 CSV와 [증거 목록](evidence_index.json)을 기준으로 확인한다.

| 그림 | PNG | SVG | 발표 캡션 |
|---|---|---|---|
| 동일 검증 표본 모델 비교 | [PNG](figures/validation_parent24_common98.png) | [SVG](figures/validation_parent24_common98.svg) | 개발 검증 공통 성공 98건의 상위 분야·긍부정 Micro F1. 최종 시험 성능이 아님. |
| 전체 99건의 모델 비교 | [PNG](figures/validation_parent24_full99.png) | [SVG](figures/validation_parent24_full99.svg) | 같은 개발 검증 99건에서 형식 성공률100%인 여섯 조건의 상위 분야·긍부정 Precision/Recall/Micro F1. 사용자 제공 로그 전사이며 최종 시험 성능이 아님. |
| PUBG 주간 관측값 | [PNG](figures/pubg_observed_weeks.png) | [SVG](figures/pubg_observed_weeks.svg) | 부분 수집된 한국어 리뷰의 최초 작성일별 건수와 현재 수집본의 Steam 비추천 비율. 사건 인과·전체 변화율·모델 성능이 아님. |
| 주간 태그 CCU 집계 | [PNG](figures/tag_eda_run3.png) | [SVG](figures/tag_eda_run3.svg) | run3의 고정7일 주간 평균 CCU 합계와 직전7일의 대응 시점 변화율. 포함 게임 수와 관측 시점 충족률을 구분하며 JRPG 미제공을0으로 그리지 않음. |

전체 99건 그림의 Qwen QLoRA Micro F1은 **63.24%**, 같은 표본의 Gemini 지침 조건은 **72.43%**다. 기존 98건 그림의 Gemini 지침 조건 **72.53%**와 한 표본의 값처럼 섞지 않는다. SteamGauge의 원본 상위 출력과 새 인간 학습 분류층도 별도 조건으로 표시한다. Qwen 원본의 엄격 출력 형식 성공0/99는 성능 막대에서 제외하며 F1=0으로 표시하지 않는다.

슬라이드에 그림을 넣을 때 제목·분모·부분 수집 문구를 함께 보존한다. 98건 그림에 99건 SteamGauge 수치나 76건 Qwen 어댑터 수치를 추가하여 같은 표본 비교로 만들지 않는다. PUBG 비추천 상태를 모델이 판독한 부정 감성으로 바꾸어 설명하지 않는다.

태그 그림은 [요약4행](tag_eda_run3_summary.csv)과 [게임별21행](tag_eda_run3_benchmarks.csv)의 사용자 제공 PostgreSQL `COPY` 출력을 읽고 내부 합계·기간·슬롯 수·변화율을 검산한다. 고정 범위는 한국 시간2026-11-23 15:00부터11-30 15:00미만이며 직전7일과 비교한다. 스포츠9/22개, PvE5/30개, 경영7/30개 게임을 포함했고 JRPG는0/23개로 지표가 미제공이다. 원격 DB를 다시 조회해 검증했다는 뜻은 아니다.

왼쪽의 **주간 평균 CCU 합계**는 각 시점에서 포함 게임의 CCU를 더하고, 고정7일의 완전 관측167개 시간 슬롯에 대해 평균한 값이다. 숫자·계산·조회 기간은 기존 `mean_total_ccu`와 같다. 7일간 CCU를 누적한 총량이나 새로 계산한 달력 주간 집계가 아니다. **99.4%는167/168개 시간 슬롯의 충족률**이며 카탈로그 게임 포괄률이 아니다. 오른쪽은 같은 게임군에서 두 기간 모두 관측된 시점만 비교한다. 스포츠는145개, PvE·경영은167개 대응 시점이므로 스포츠의 비교용 현재 평균은 왼쪽 현재 평균과 다르다. 주간 고유 이용자·전체 Steam 시장 규모로 설명하거나 여러 태그의 값을 중복 합산하지 않는다.
