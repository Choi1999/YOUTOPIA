# 태그 EDA 서비스·인사이트 계약 v1

최근 기간 EDA SQL 묶음의 `youtopia_eda` 결과만 읽는다. 앱 시작과 HTTP 요청에서 DDL·집계 함수·원천 CCU·태그 수집을 실행하지 않는다. 실제 SQL 생성/갱신은 메인 DB의 별도 작업이며, 현재 운영 반영·실제 키·유료 호출은 보류 상태다.

## 공통 계약

`com.youtopia.market.MarketInsights`의 record를 따른다. 평균·비율·부호 있는 증감과 run ID는 JSON 문자열로 보존한다. 누락 `value=null`, `state=UNAVAILABLE`; 실제 0은 문자열 `0`이다. 비율 unit은 `%`로 변환해 제공하며 원천 0..1 비율과 혼합하지 않는다. 현재 적격 게임군/슬롯 분모와 비교 전용 분모를 분리한다.

- `GET /api/v1/market-insights/scopes`: Catalog; 고정 run이 게시된 profile/tag 옵션. 공개 무료이며 키가 필요 없다.
- `GET /api/v1/market-insights?profile=...&tagId=...&runId=...&appId=...`: View. runId 생략 시 현재 포인터, 지정 시 해당 profile/tag의 보관된 고정 실행. appId는 선택 비교 게임이며 생략 가능하다. 배열·중복·미등록 query는 거부한다.
- 없는 스키마/뷰·권한·비활성은 명시 상태/오류이며 빈 시장이나 CCU 0으로 변환하지 않는다. `youtopia.eda.enabled=false`가 기본이다.
- 조회는 기존 data JdbcTemplate, read-only RR, timeout, 기존 CcuRequestBudget을 재사용한다. 목록과 게임군은 최대1000까지 확인하고 초과 시 오류다. 원천 대상의 첫 페이지를 전체 시장으로 쓰지 않는다.
- `v_tag_run_summary` + `tag_game_summary` 또는 대응 제한 뷰를 읽는다. 목록은 `v_current_tag_summary`다. 실제 결과의 `calculation_version=tag-ccu-exact-slots-v1`, `population=CURRENT_TAG_CATALOG_MEMBERS_NOT_ENTIRE_STEAM`만 허용한다. 표본 충족률·태그 확인시각을 보존한다.
- `View.contextDigest`는 소스/값/고정범위/선택 게임 전체의 안정 canonical SHA256이다. 최신 포인터가 바뀌어도 이미 선택한 run은 그대로 읽는다.

Metric IDs: `ccu.meanTotal`, `ccu.gameMedian`, `ccu.gameQ25`, `ccu.gameQ75`, `concentration.top1Percent`, `concentration.top3Percent`, `comparison.currentMean`, `comparison.previousMean`, `comparison.changeAbsolute`, `comparison.changePercent`, `comparison.ascendingGamePercent`. 각 Benchmark에는 `game.mean`, `game.sharePercent`, `game.cumulativePercentile`, `game.comparisonCurrentMean`, `game.comparisonPreviousMean`, `game.changeAbsolute`, `game.changePercent`를 사용한다. 상대 위치는 동률을 포함한 누적 비율이며 성공 확률·순위가 아니다.

## 시장 통계 챗봇

별도 `/api/v1/market-insights/chat/{status,context,answers}`를 사용하고 기존 관리자·CSRF·전역 ChatBudget 정책을 유지한다. 시장 통계 질문은 리뷰가 없어도 답할 수 있다. 기존 리뷰 채팅의 검색 근거 요구를 제거하거나 검증되지 않은 리뷰를 만들어 채우지 않는다.

질문: SUMMARY(현재 규모·분포), GROWTH(동일 게임군/대응 슬롯 비교), CONCENTRATION(편중), BENCHMARK(선택 게임의 위치), CUSTOM(최대400 codepoint). `/context`는 제공자 키/예산 예약 없이 가능한 범위와 digest를 준비한다. `/answers`만 유료이며 한 번의 명시 요청으로 실행한다.

Context 요청: `{profile,tagId,runId,appId?,contextDigest,questionId,text?}`. Answer 요청은 `requestId`, `answerContextDigest`를 추가한다. 응답 Prepared: `{profile,tagId,runId,appId,contextDigest,answerContextDigest,questionId,questionText,answerable,reason,metrics,coverage,window,limitations}`. View를 고정 run으로 다시 읽어 모든 값/질문 digest를 검사한 후만 기존 예산에 예약한다. 프로필·태그·run·게임·질문이 다르면 replay를 재사용하지 않는다.

주요 수치가 없는 질문은 호출하지 않는다. GROWTH는 비교 가능 상태만 허용하고 현재 결과가 있는 SUMMARY/CONCENTRATION은 전주 미지원이어도 허용한다. BENCHMARK는 선택 게임의 실제 비교 지표가 필요하다. CUSTOM은 현재 통계에 한정하며 리뷰·원인·매출 등 없는 자료는 설명 범위를 제한한다.

생성 답변은 summary, observations, interpretations, causeCandidates, recommendations, limitations 구조다. 각 point `{text,metricIds}`는 준비된 지표 ID만 참조한다. 임의 수치·통계 계산·태그 전체/전체 Steam 대표성·매출/전환/유지율·인과 확정을 금지한다. UI가 서버 수치를 별도로 표시하므로 산문에서 수치를 재생성하지 않는다. 선택 게임 지표는 `selected.game.*` ID로 복사해 다른 게임과 ID가 섞이지 않게 한다. 제공자에게 전체 비교 게임 목록을 무제한 전달하지 않는다.

새 플래그 `YOUTOPIA_EDA_ENABLED`, `YOUTOPIA_EDA_CHAT_ENABLED`는 기본false. 설명 생성은 기존 서버 키 `YOUTOPIA_CHAT_OPENAI_API_KEY`를 공유하고 모델은 `YOUTOPIA_EDA_CHAT_MODEL` 설정이다. 실제 키를 생성/확인/사용하거나 예산을 초기화하지 않는다.

## UI·검증

`/market-insights`에서 profile/tag/기간과 실제 run을 선택한다. 현재 적격게임/제외게임·공통슬롯·기준시각을 지표 옆에 표시한다. 소수/음수/미지원/실제0을 구분하며 비교 전용 현재 평균을 별도로 표시한다. 고정 run의 벤치마크 목록에서 선택 게임을 고른다. 관리자만 무료 context 준비 후 유료 질문을 전송하며 scope 변경 시 이전 결과를 폐기한다. 렌더링이나 폴링으로 유료 호출하지 않는다.

기존 리뷰·시장 분석은 별도 사실 범위다. 이번에는 EDA 사실 질문과 리뷰 설명을 연결할 메뉴를 제공하되, 관련 없는 리뷰나 모델의 낮은 정밀도 예측을 시장 원인으로 결합하지 않는다. 운영 DB 게시와 제공자 실제 답변은 합성/모킹 검증과 구별한다.

## 답변 경로의 nginx 대기시간 계획

현재 메인 서버에서 확인한 공통 `/api/` 대기 제한은15초이며 시장 제공자 호출 제한25초보다 짧다. `tools/nginx_insight_update.py`는 선택 HTTPS 사이트의 공통 블록을 그대로 보존하고, `/api/v1/review-insights/chat/answers`와 `/api/v1/market-insights/chat/answers` 두 정확한 경로에만 `proxy_read_timeout 40s`, `proxy_next_upstream off`를 복사한 제안 파일을 만든다. 기존 리뷰 경로가 이미 같은 대기시간·재시도 금지·전달/캐시 계약을 갖고 있으면 그 바이트를 유지하고 시장 경로만 추가한다. 충돌하는 기존 경로는 자동으로 고치지 않는다.

이 도구는 운영 설정 설치·nginx 실행·문법 확인·reload를 하지 않는다. 실제 선택 사이트와 해시를 확인한 뒤 생성된 계획을 검토하는 단계까지이며, 운영 적용과 HTTPS 답변 흐름 확인은 별도 작업이다.
