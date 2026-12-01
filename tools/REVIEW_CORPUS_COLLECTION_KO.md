# 한국어 리뷰의 작성일·수정일을 보존하는 커서 수집

2026-12-01 v2: 폐기된 Store `/appreviews` 대신 공식 `IUserReviewsService/GetAppReviews/v1/`을 사용한다. 키 없는 HTTPS 요청의 `input_json`에 Recent=1, review_type All=0, purchase_type All=1, languages=[koreana]를 전달한다. 서버 날짜 필터의 끝은 포함 방식이므로 원천의 배타적 끝보다 1초 전으로 변환한다. 응답에는 `success`가 없으며 HTTP 성공과 페이지 계약을 검증한 뒤 내부 페이지 형식으로 변환한다. 원문·작성일·감성 등 리뷰 필드는 그대로 보존한다. 논리적 requestPolicy와 전달 스키마는 유지하고 collectorVersion·코드 SHA로 전송 구현을 구분한다. [공식 이전 안내](https://partner.steamgames.com/doc/webapi/IUserReviewsService#migrating).

v1 작업은 코드 지문이 다르므로 덮어쓰거나 강제 재개하지 않는다. 이번 v1 실패는 0페이지였으며 별도 v2 폴더에서 새 수집을 시작한다. 기존 실패 기록과 GPU 학습·비교 대기는 유지한다.

`collect_steam_review_corpus.py`는 기존200건 제한 수집기와 별도인 공개 Steam 리뷰 수집기다. 메인 서버에서 선정한 appId를 받아 페이지 커서를 이어가며, 원문·수정본·실제 수집 시각을 private SQLite 작업 일지에 저장한다. GPU·OpenAI·Gemini·Steam API 키를 사용하지 않는다. 공개 Steam 요청은 `collect` 명령을 명시적으로 실행할 때만 발생한다.

최근 리뷰 수의 기준은 **작성일 `createdAt`**이다. 오래된 리뷰를 오늘 수집하거나 다시 분석해도 최근 작성 리뷰로 바꾸지 않는다. `updatedAt`은 원문 수정 시각, `fetchedAt`은 실제 응답을 받은 시각, `collectedAt`은 정제 관측을 저장하는 시각이다. UNIX seconds 정수만 원천 날짜로 받으며 잘못된 날짜·미래 날짜·수정일 역전은 격리한다. 현재 시각으로 보충하지 않는다.

## 수집 범위와 완료 상태

요청은 `language=koreana`, `filter=recent`, `num_per_page=100`, `review_type=all`, `purchase_type=all`, `filter_offtopic_activity=0`으로 고정한다. 리뷰 본문은 공백·줄바꿈·Unicode를 수정하거나 자르지 않는다. Steam 작성자 ID는 저장·내보내기에 포함하지 않는다. 게임명·태그·장르는 메인 카탈로그에 appId로 연결하며 수집기가 임의 이름이나 장르를 만들지 않는다.

| 상태 | 뜻 |
|---|---|
| `HISTORY_EXHAUSTED` | 다음 공개 API 페이지가 비어 커서 탐색을 끝냄 |
| `WINDOW_BOUND_REACHED` | 작성일 내림차순을 확인하면서 `--since`보다 오래된 페이지에 도달 |
| `PAGE_LIMIT` | 이번 실행의 페이지 예산에 도달. 다음 커서는 보존 |
| `REVIEW_LIMIT` | 고유 리뷰 예산에 도달. 처리 중인 페이지는 끝까지 보존 |
| `CURSOR_LOOP` / `CURSOR_UNAVAILABLE` | 커서가 순환하거나 다음 커서를 확인할 수 없음 |
| `NO_NEW_REVISION_PROGRESS` | 새 수정본 없는 페이지가3회 연속 관측됨 |
| `SOURCE_ERROR` | 제한된 재시도 후 요청 실패 또는 페이지 계약 오류 |

`COMPLETE_FOR_QUERY`는 앞의 두 정상 종료 상태이며 격리 행이 없을 때만 표시한다. 최근 기간을 전부 확인해도 `fullHistory=false`다. 전체 이력을 요청했고 공개 API가 끝났으며 격리 행이 없을 때만 `fullHistory=true`다. 나머지는 `PARTIAL`이다. `filter=recent`의 작성일 순서가 실제 페이지에서 어긋나면 기간 경계만으로 조기 완료를 선언하지 않는다.

Steam 조회는 실시간이며 원자적 과거 스냅샷이 아니다. `asOf`는 작성일 범위의 배타적 끝이다. 그 이전에 작성된 리뷰의 본문이 수집 도중 수정될 수 있으므로 실제 `updatedAt/fetchedAt`도 함께 보존한다. 삭제·비공개 리뷰, 재조회하지 않은 과거 페이지의 수정·삭제까지 확인했다고 표현하지 않는다. 최근 부분 재수집만으로 모든 과거 수정본의 최신성을 보증하지 않는다.

과거 사건 구간을 조회할 때는 현재 최신 페이지부터 과거로 이동하므로, `--as-of`보다 나중에 작성된 페이지도 통과한다. 이 범위 밖 행을 저장하지 않으면서 커서를 진행하는 것은 정상 탐색이며 수정본 중복으로 중단하지 않는다. 페이지 예산에 도달하면 여전히 `PARTIAL`이며 같은 커서에서 재개한다.

## 실행 예시

앱 목록은 메인 서버의 실제 CCU 대상·카탈로그를 확인해 정한다. 아래570·730은 명령 구조 예시다. 실제 원문·작업 DB·내보내기는 코드와 Git 밖의 private 경로에 둔다.

```bash
python3 -B tools/collect_steam_review_corpus.py --stage collect \
  --app-ids 570 730 --since 2026-11-01T00:00:00Z \
  --max-pages-per-app 1000 --review-budget-per-app 100000 \
  --out /srv/youtopia-data/review-corpus-20261201
```

`--since`를 생략하면 과거 이력까지 탐색한다. `--as-of`를 생략하면 실제 시작 UTC를 작성일 범위 끝으로 고정한다. 미래 시각은 받지 않는다. HTTP 요청 간격은 최소1초, 요청당10초 제한, 일시 오류 재시도는 최대3회다. 조회 조건·컬렉터 코드 지문과 컬렉션 UUID를 고정하며 소스가 바뀐 기존 작업을 임의 재해석하지 않는다.

최근7일과 직전7일을 비교하려면 최소14일, 최근30일과 직전30일을 비교하려면 최소60일의 해당 조회 범위가 필요하다. 수집한 날짜가 그 이전까지 닿지 않거나 `PARTIAL`이면 없는 기간을0건으로 채워 증가율을 계산하지 않는다. 예시의 시작일은 수집 범위를 설명할 뿐 이전30일 비교 준비까지 보장하지 않는다.

페이지 한 건의 리뷰·수정본·관측·다음 커서는 같은 SQLite 트랜잭션으로 반영한다. 요청 실패나 중단 후에는 저장된 커서부터 재개한다.

```bash
python3 -B tools/collect_steam_review_corpus.py --stage collect --resume \
  --max-pages-per-app 1000 --review-budget-per-app 200000 \
  --out /srv/youtopia-data/review-corpus-20261201

python3 -B tools/collect_steam_review_corpus.py --stage status \
  --out /srv/youtopia-data/review-corpus-20261201
```

재개 때 appId·작성일 범위를 바꾸지 않는다. 페이지·리뷰 예산은 늘릴 수 있다. 리뷰 예산은 다음 요청을 시작할지 결정하는 경계이며, 이미 받은 페이지의 꼬리를 버리지 않으므로 최대99건을 초과할 수 있다. 조회·내보내기 종료 코드0은 요청 범위 완료, 2는 부분 수집·미완료 또는 오류를 뜻한다. 부분 수집에도 이전 정상 페이지는 보존된다.

## 메인 DB 반입용 출력

실패·부분 수집 상태도 명시한 전달물을 만들 수 있다. 새 출력 폴더를 사용하며 기존 전달물은 덮어쓰지 않는다.

```bash
python3 -B tools/collect_steam_review_corpus.py --stage export \
  --out /srv/youtopia-data/review-corpus-20261201 \
  --export-out /srv/youtopia-data/review-transfer-20261201
```

| 파일 | 내용 |
|---|---|
| `manifest.json` | `youtopia.review-corpus.transfer.v1`, 컬렉션 UUID·조회 범위·앱별 완료 상태·파일SHA256/bytes/rows |
| `READY.json` | manifest의 정확한 UTF-8 파일 SHA256 |
| `reviews.jsonl` | 앱·리뷰별 현재 최신 수정본과 최신 관측 메타데이터 |
| `revisions.jsonl` | 고유 수정본별 최초 관측 보존 |
| `observations.jsonl` | 정상 페이지에서 수신한 전체 관측. 중복 수신도 관측 이력으로 구분 |
| `quarantine.jsonl` | 페이지 UUID·행 위치·사유·원천 행 해시만 포함. 잘못된 날짜를 가진 원문을 정상 리뷰로 승격하지 않음 |

반입 순서는 수정본과 관측을 보존한 뒤 현재 포인터를 적용하는 방식으로 구성한다. PostgreSQL과 수집기가 같은 `(appId, reviewId, revisionSha256)`를 사용하면 재전송으로 리뷰 수가 늘어나지 않는다. 현재 포인터는 `updatedAt`, 같은 수정일에서는 `collectedAt` 순서로 선택한다. 같은 리뷰 ID의 작성일이 달라지는 모순은 격리하며 새 최근 리뷰로 세지 않는다.

정상 JSONL 행은 `youtopia.review-corpus.row.v1`이며 필드는 다음과 같다.

```text
schema, appId, reviewId, language="korean", text, textSha256,
createdAt, updatedAt, fetchedAt, collectedAt, votedUp,
playtimeAtReviewMinutes, playtimeTotalMinutes, revisionSha256,
source={platform:"STEAM", sourceLanguage:"koreana", timestampUnit:"unix_seconds", collectionId, pageId}
```

`textSha256`은 원문 UTF-8 바이트의 SHA256이다. `revisionSha256`은 `appId,reviewId,language,text,textSha256,createdAt,updatedAt,votedUp,playtimeAtReviewMinutes`만 가진 객체를 `ensure_ascii=False, sort_keys=True, separators=(',',':'), allow_nan=False` JSON으로 직렬화한 UTF-8의 SHA256이다. 끝의 개행은 없다. 수집·응답 시각, 총 플레이시간 증가, 페이지 UUID는 수정본 해시에 포함하지 않는다. 작성 당시 플레이시간과 수집 당시 총 플레이시간을 혼동하지 않는다.

이번 모듈은 수집·정제·전달물 생성까지다. PostgreSQL 운영 스키마 설치·반입, GPU 분류, 검색 색인 갱신, 챗봇 배포는 각 단계의 별도 실행과 검증 결과로 확인한다. 합성 HTTP 테스트 통과를 실제 Steam 전체 수집 성공으로 표현하지 않는다.
