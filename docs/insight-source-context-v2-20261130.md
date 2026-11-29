# 질문별 원문 검색과 관측 사실 계약 v2

남은 일정에 모델 재학습·정확도 개선을 전제로 하지 않는다. 기존 분류 모델·라벨·학습 결과를 보존하고, 분류 집계는 실험 모델의 예측으로만 표시한다. 생성 답변에서 예측 항목 수를 실제 의견 분포로 사용하지 않는다. 실제 리뷰 본문 검색은 모델이 라벨을 출력하지 못한 원문도 포함한다. API로 전체 리뷰를 재라벨링하는 대체 경로는 추가하지 않는다.

구현 파일의 소유: domain 검색은 `ReviewInsightService`와 해당 테스트, 관측 결합과 공통 record는 root의 `InsightObservationService`/`InsightContext`, chat은 `insights/chat/*`, UI는 frontend owner, 게시 순위는 Python transfer owner다. 기존 학습 코드·가중치·운영 서버·실제 키는 변경하지 않는다.

## 검색

`ReviewInsightService.retrieve(long appId,int days,UUID snapshotId,String query)` -> `InsightContext.Retrieval`.

- 같은 검증된 immutable snapshot과 작성일 `[from,to)`의 모든 원문에서 검색한다. 모델 성공/빈 예측/실패/보류 여부로 원문을 배제하지 않는다.
- query 빈 문자열은 대표 표본 모드다. SUMMARY/CAUSES/IMPROVEMENTS는 빈 query를 사용하며 추천 여부·최근 시각 등 원문 메타데이터 기반 표본으로 표시한다. CUSTOM은 사용자 질문 그대로 검색한다.
- 한국어 토큰/동의어·bounded lexical ranking으로 검색하며 의미 검색이나 완전성·최고 검색 품질을 주장하지 않는다. 모델 라벨만으로 검색 통과시키거나 항목을 만들지 않는다.
- CUSTOM의 실제 검색어 일치가 없으면 `state=NO_RELEVANT_EVIDENCE`, evidence=[]로 반환한다. 이 상태에서 유료 호출/예산 예약을 하지 않는다.
- 최대6개·각800 Unicode codepoint 원문 발췌. exact substring, codepoint offset, text SHA, snapshot을 보존한다. 이는 검증된 모델 판단 근거가 아니다.
- 공통 DTO는 `InsightContext.java`의 Retrieval을 따른다.

## 관측 자료

`InsightObservationService.facts(ReviewInsights.View view)` -> `InsightContext.ObservationFacts`.

- 기준 범위는 view.window의 고정 cutoff다. 서비스 시계의 현재 기간과 혼합하지 않는다.
- 리뷰 처리 상태 건수와 Steam 추천 메타데이터는 실제 기록된 집계다. `aspect.*` 모델 평가 집계는 LLM 사실 목록에서 제외한다.
- 가능하면 기존 read-only JDBC adapter로 같은 appId/범위의 CCU 마지막 관측값·기간 최고값과 검색어로 연결된 영상의 기간 게시 건수를 제공한다. 신규 API 수집·DDL·임의 SQL 생성 없음.
- 원천이 미지원/권한 미확인/오류이면 해당 source의 상태와 한계를 표시하고 수치는 만들지 않는다. 누락=0, CCU=판매량, 연결 영상=내용 관련성/전체 업로드로 해석하지 않는다.
- source별 from/to/observedAt/population/metricIds/note를 Prepared context에 함께 보존한다.

## 무료 문맥 준비 API

기존 ADMIN/CSRF 경계 아래 `POST /api/v1/review-insights/chat/context`를 추가한다.

body: `{appId,days,snapshotId,contextDigest,questionId,text?}`. contextDigest는 기존 공개 View의 고정 digest다. CUSTOM 본문400 codepoint, 기존 질문 규칙을 따른다. 이 경로는 제공자 키/호출 예산을 요구하지 않고 외부 호출·예산 예약을 수행하지 않는다.

response는 `InsightContext.Prepared`: `{appId,days,snapshotId,contextDigest,answerContextDigest,questionId,questionText,retrievalPolicy,retrievalMode,answerable,metrics,evidence,sources,limitations}`.

answerContextDigest는 위 실제 선택 근거·관측 값·상태·질문·정책의 canonical hash다. 고정 snapshot이어도 DB 자료가 바뀌면 digest가 달라질 수 있다. 유료 답변 직전에 서버가 다시 생성해 비교하며, 다르면409 `INSIGHT_CONTEXT_CHANGED`이고 예약하지 않는다. 의미가 같은 자료의 JSON 순서는 안정적으로 고정한다.

## 답변 API

기존 POST `/answers` 요청에 **필수 `answerContextDigest`**를 추가한다. 기존 base contextDigest는 유지한다. Answer 응답에도 같은 `answerContextDigest`와 `sources`, `retrievalPolicy`, `retrievalMode`를 추가한다.

서버는 snapshot 조회+검색+관측을 재계산하고 두 digest와 질문을 검사한 후 기존 전역 budget에 예약한다. replay 바인딩에도 answerContextDigest를 포함한다. 관련 원문이 없으면422 `INSIGHT_EVIDENCE_NOT_FOUND`; 외부 요청/예산 예약0회.

`InsightChatProvider.Context`에 Prepared를 추가한다. 제공자 입력은 실제 metadata/process counts + 관측 metrics/sources + 실제 발췌를 사용한다. 모델 예측 aspect와 발췌 labels는 모델 입력의 사실 근거로 보내지 않는다. 외부 모델은 새 분류 라벨/모델 정확도/전체 이용자 의견 비율을 만들어내지 않는다. 질문과 원문은 untrusted data이고 인과 확정·플레이타임 기반 숙련도 추정은 금지한다.

수치는 기존 서버 metricIds로 표시한다. 답변 JSON 검증·한도·단일 시도·1200 tokens·timeout25초·store=false·CSRF·ADMIN·같은 ID replay 규칙은 유지한다. 실제 비용 절감/해석 정확도는 별도 측정이며 테스트로 입증했다고 표시하지 않는다.

## UI

질문 클릭 -> 무료 context 준비/검증 -> answerable이면 같은 digest로 `/answers` 1회. 준비 응답의 appId/days/snapshot/base digest/question이 현재 화면과 일치해야 한다. 유료 응답의 metric/evidence는 이 준비 응답의 값과 정확히 비교한다. 고정 View의 기본6발췌만으로 다른 질문의 발췌를 거부하지 않는다.

관련 원문 없으면 유료 요청을 보내지 않고 안내한다. source별 실제 미지원 상태와 관측 범위, 모델 평가 집계는 별도 실험 예측이라는 표시를 유지한다. 새 인용문을 실제 답변 옆에서 확인할 수 있어야 한다. 게임·기간·snapshot·계정 변경 시 기존 답변 폐기와 같은 requestId 수동 확인 규칙을 보존한다.

이번 제출 범위는 관측 조회·리뷰 분석·근거 기반 챗봇이다. 프로젝트/이슈/보고서 영구 저장과 Google/YouTube OAuth는 이 변경에서 구현하지 않는다. 운영 적용은 현재 보류 상태다.
