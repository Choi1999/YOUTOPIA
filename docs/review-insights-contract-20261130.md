# 리뷰 인사이트 연결 계약 — 제출용 첫 구현

후속 v2의 질문별 원문 검색·관측 사실·무료 문맥 준비·답변 digest 계약은 [insight-source-context-v2-20261130.md](insight-source-context-v2-20261130.md)를 따른다. 아래 snapshot/공개 View 형식은 유지한다. 아래의 첫 답변 요청·고정 발췌 설명보다 v2의 `/chat/context`와 필수 `answerContextDigest` 규칙이 우선한다. 모델 항목별 예측 집계는 생성 모델의 사실 근거로 보내지 않는다.

사용자 목표: 2026-12-01 코드 제출 전에 실제 게임별 리뷰 분석 결과를 조회하고 그 자료로 인사이트를 제공하는 챗봇을 연결한다. 모든 게임을 미리 분석하는 것은 완료 조건이 아니다. 기존 게임·CCU·영상 조회와 별도로, 실제 공개 분석 묶음이 있는 게임만 리뷰 인사이트 목록에 노출한다.

## 분석 결과의 전달

기존 수집 DB의 스키마를 가정해 바꾸지 않는다. GPU 작업자는 실제 Steam 리뷰에 모델 추론을 수행해 아래 JSON을 만들고, 서비스 서버의 private snapshot 디렉터리로 전송한다. 서비스는 검증된 immutable snapshot 파일을 읽는다. 동일 저장 계약의 JDBC adapter를 나중에 추가할 수 있지만 이번 첫 구현은 파일 저장소라는 점을 문서에 명시한다.

환경 설정 `youtopia.insights.directory` / `YOUTOPIA_INSIGHTS_DIRECTORY`가 해당 디렉터리다. 파일은 `<snapshotId>.json`, `<snapshotId>.sha256`(64자리 소문자 SHA256)이며, `current.json`은 `{"schema":"youtopia.review-insights.index.v1","games":{"570":"UUID"}}` 형식이다. snapshot 및 SHA 파일은 덮어쓰지 않고 index만 원자적으로 갱신한다. 이전 snapshot도 보존하므로 요청 시작 때 고정한 ID로 답변을 완료할 수 있다.

JSON 키와 구조:

```json
{
  "schema": "youtopia.review-insights.snapshot.v1",
  "snapshotId": "UUID",
  "generatedAt": "UTC ISO instant",
  "game": {"appId": 570, "name": "실제 게임명", "genres": [{"id":"실제 공식 genre ID", "name":"공식 장르명"}]},
  "language": "korean",
  "window": {"from":"UTC ISO instant", "to":"UTC ISO instant"},
  "source": {"platform":"STEAM", "collectedAt":"UTC ISO instant", "selection":"RECENT_KOREAN_LIMITED", "coverage":"PARTIAL"},
  "model": {"id":"학습 실행 식별자", "version":"모델 체크포인트 SHA256", "taxonomyVersion":"v0.6", "labelSchemaSha256":"SHA256", "threshold":0.5, "qualityStatus":"EXPERIMENTAL"},
  "reviews": [{"reviewId":"Steam recommendation ID", "text":"원문", "textSha256":"UTF8 SHA256", "createdAt":"UTC ISO instant", "updatedAt":"UTC ISO instant", "votedUp":true, "playtimeAtReviewMinutes":120, "playtimeTotalMinutes":130, "status":"ANALYZED", "labels":["SOUND.MUSIC_BGM::긍정"]}]
}
```

형식 설명 문자열은 예시이며 실제 파일에 그대로 넣지 않는다. `genres`는 출처에서 확인된 공식 장르만 사용하고 없으면 빈 배열이다. Steam 태그/랭킹 수집 분류를 장르로 바꾸지 않는다. 원문 작성자 Steam ID·인증키·학습 정답은 포함하지 않는다. `source.selection`은 새 Steam 조회의 `RECENT_KOREAN_LIMITED` 또는 명시적으로 제공한 원문 JSONL의 `PROVIDED_KOREAN_LIMITED`이며 후자를 새 수집으로 표현하지 않는다. 날짜 범위는 `[from,to)`다. 상태는 `ANALYZED`(비어 있지 않은 모델 라벨), `NO_ASPECT_PREDICTED`(모델 빈 예측), `FAILED`, `ABSTAINED`다. 실패/보류의 labels는 빈 배열이다. 빈 예측은 사람이 검증한 내용 없음이나 모델의 정답이라는 뜻이 아니다. 실제146출력의 순서 해시는 `fd57280d3da50cb5c4c1ea4b8ff1e8308db7f404311696ba58cbd4d9ce3f562c`다.

## Java 데이터 API

`GET /api/v1/review-insights/games` → `GameList(state, games, genres, message)`.

`GET /api/v1/review-insights/games/{appId}?days=7|30&snapshotId=optionalUUID` → 아래 `View`. 파일 저장소가 설정되지 않았거나 해당 게임의 자료가 없으면 명확한 상태를 반환한다. 손상·버전·해시 불일치를 정상0건으로 바꾸지 않는다.

공유 Java 타입은 `com.youtopia.insights.ReviewInsights`의 nested public records이며 JSON도 같은 camelCase다.

- `Genre(String id,String name)`.
- `AvailableGame(long appId,String name,List<Genre> genres,UUID snapshotId,Instant asOf,int reviewCount,String qualityStatus)`.
- `GameList(String state,List<AvailableGame> games,List<Genre> genres,String message)`.
- `Window(Instant from,Instant to)`.
- `Counts(int collected,int analyzed,int labeled,int noAspectPredicted,int failed,int abstained)`; analyzed=labeled+noAspectPredicted, collected=analyzed+failed+abstained.
- `Aspect(String leafId,String label,String category,int positiveOnly,int negativeOnly,int mixed,int uniqueReviews)`; 같은 리뷰의 양쪽 라벨은 mixed로 계산한다.
- `Metric(String id,String label,long value,String unit,long denominator)`; LLM은 metric ID로 참조하고 수치는 서버가 제공한다.
- `Evidence(String id,String reviewId,String quote,int start,int end,String textSha256,Instant createdAt,List<String> labels,String sourceUrl)`; start/end는 Unicode codepoint 좌표이고 인용은 실제 원문 부분 문자열이다. 이 발췌는 검증된 모델 근거 구간이라는 뜻이 아니다.
- `View(String state,long appId,String gameName,UUID snapshotId,String contextDigest,int days,Instant asOf,Window window,List<Genre> genres,String language,String qualityStatus,String modelVersion,String taxonomyVersion,Counts counts,List<Aspect> aspects,List<Metric> metrics,List<Evidence> evidence,List<String> limitations,String message)`.

`ReviewInsightService.view(long appId,int days,UUID snapshotId)`는 server-owned View를 만든다. 동일 요청은 하나의 snapshot과 분모를 사용한다. 서버가 raw unique review에서 집계하며 검색 근거 몇 건으로 분모를 계산하지 않는다. 근거는 최대6개, 각 최대800codepoints, 모델에 전달할 항목은 최대12개로 제한한다. API 응답 집계 자체는 존재하는 전체 항목을 보존한다.

## 챗봇 API

기존 고정 소개 챗봇과 다른 `/api/v1/review-insights/chat/status`, `/api/v1/review-insights/chat/answers`를 사용한다. 기존 세션·CSRF와 ADMIN 시연 접근 정책을 재사용한다. 원본 소개 챗봇의 질문·영수증은 보존한다.

POST body: `{requestId:UUID,appId:long,days:7|30,snapshotId:UUID,contextDigest:SHA256,questionId:"SUMMARY"|"CAUSES"|"IMPROVEMENTS"|"CUSTOM",text:optionalString(max400)}`.

서버는 View를 다시 조회해 game/days/snapshot/contextDigest를 확인한다. context를 body에서 직접 받거나 client 숫자를 LLM에 전달하지 않는다. 영수증과 replay는 owner+requestId+질문/질문text SHA+고정context SHA에 묶으며 같은 requestId의 다른 문맥은 conflict로 거절한다. 자료가 없으면 LLM을 호출하지 않는다. 기존 비용 제한을 임의 초기화하거나 애매한 실패를 자동 재요청하지 않는다.

응답: `{requestId,questionId,replayed,basis:"GAME_REVIEW_SNAPSHOT",appId,days,snapshotId,contextDigest,summary,observations,interpretations,causeCandidates,recommendations,limitations,evidence,metrics}`. point 배열은 `{text,evidenceIds,metricIds}`이며 evidence/metric ID는 서버가 전달한 목록에 실제 존재해야 한다. observation 수치는 서버 집계가 우선이고, 원인 후보는 미확정 가설, 개선안은 검토 제안으로 표시한다. 제공자 키/프롬프트/모델/endpoint는 client 입력을 받지 않는다.

모델은 실제 원문에서 새 quote를 생성하지 않는다. 응답 인용은 서버의 검증된 Evidence 객체만 표시한다. 인용 ID 존재 검증이 의미적 사실 검증을 보장한다고 설명하지 않는다. 난이도는 이용자층·숙련도·선호 차이가 있는 체감 평가이고 플레이타임만으로 숙련도를 추정하지 않는다. 인과관계·매출·절대 난도·게임 전체 이용자 비율을 단정하지 않는다.

## 검증 경계

서비스 테스트·합성 fixture의 PASS, 실제 GPU 모델 성능, 실제 키 첫 호출, 서버 배포는 별도 결과로 보고한다. 사용자 자체 API 계정과 새 키 사용 결정은 이미 있었으며 새 키를 생성하거나 기존 로컬 키를 몰래 재사용하지 않는다. 실제 원문·라벨링 정답·비밀값을 Git이나 테스트 fixture에 복사하지 않는다.
