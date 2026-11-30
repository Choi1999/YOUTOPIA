# 한국어 리뷰 원천 DB와 GPU 배치 연결 v1

리뷰의 **작성일**을 기준으로 최근 리뷰 수를 계산하고, 같은 리뷰의 수정본과
모델 출력을 서로 다른 이력으로 보관한다. 메인 서버 PostgreSQL이 원천과 결과의
기준 저장소다. GPU 서버에는 분석에 필요한 고정 배치만 전달한다.

이 문서의 구현은 `tools/review_db_pipeline.py`다. 운영 SQL은 이 도구로 **소스
디렉터리 밖의 새 비공개 폴더**에 생성한다. 저장소에 운영 SQL, 실제 리뷰, DB
비밀번호를 추가하지 않는다. 새 DB 라이브러리 설치 없이 Python 표준 라이브러리와
메인 서버의 기존 `docker exec … psql`을 사용한다.

## 현재 구현 범위

- 새 `youtopia_review` 스키마에 원천, 수정본, 관측, 수집 범위, 분석 작업, 결과,
  발행본을 보관한다. 기존 `collector`, `service`, `youtopia_eda`는 수정하지 않는다.
- GPU 작업은 모델을 명시한 후 만든다. 공개 모델 다운로드나 추가 학습, 유료 API
  요청을 이 도구가 실행하지 않는다. 최종 사용할 모델은 아직 확정하지 않았다.
- 기존 서비스의 146개 세부 긍·부정 라벨과 호환되는 **LEAF 결과만** 현재 화면에
  발행한다. SteamGauge 원본의 PARENT 결과도 DB에 저장할 수 있지만, 이를 가짜
  `UNSPECIFIED` 세부 항목으로 바꿔 서비스에 넣지는 않는다.
- DB 저장/전송 경로와 서비스용 불변 JSON 발행을 제공한다. RAG는 이 저장 자료를
  검색·집계해 설명하는 별도 서비스 경로다. 이 작업 자체가 RAG 학습이나 새 모델의
  성능 향상을 뜻하지 않는다.

## 날짜와 분석 상태

| 필드 | 의미 | 사용 예 |
|---|---|---|
| `createdAt` / `created_at` | Steam 최초 리뷰 작성일 | 최근 7·30일 신규 리뷰 수, 이전 동기간 비교 |
| `updatedAt` / `updated_at` | Steam 리뷰 수정일 | 본문·추천 여부의 새 수정본 식별 |
| `fetchedAt` / `fetched_at` | 해당 페이지를 받아온 시각 | 원천 관측 이력 |
| `collectedAt` / `collected_at` | 받은 페이지를 수집 저장소에 반영한 시각 | 수집 최신성 확인 |
| `inferredAt` / `inferred_at` | 모델 판독 시각 | 분석 결과 이력 |

순서는 `createdAt <= updatedAt <= fetchedAt <= collectedAt`이다. 오늘 수집한
2019년 리뷰를 오늘의 신규 리뷰로 세지 않는다. 날짜를 현재 시각으로 대체하지 않는다.

`ANALYZED`는 실제 라벨이 있는 결과, `NO_ASPECT_PREDICTED`는 판독은 완료했으나
항목이 예측되지 않은 결과다. `FAILED`와 `ABSTAINED`는 오류/판단 보류다. 이 둘을
‘평가 내용 없음’ 정답이나 부정 의견으로 바꾸지 않는다. 한 분야의 긍정·부정이
동시에 존재하면 두 출력을 모두 보관한다.

## 저장 구조와 일관성

| 객체 | 보관하는 내용 |
|---|---|
| `collection_batch`, `collection_scope` | 수집 manifest와 앱별 작성일 범위·완전성 |
| `collection_checkpoint` | 전달된 앱별 수집 상태의 최신 관측. 실제 재개 커서는 수집기 SQLite에 남음 |
| `review_identity` | `(app_id, review_id)`, 바뀌지 않는 최초 작성일, 최초/최근 수집일 |
| `review_revision` | 본문·추천 여부·작성/수정일·당시 플레이타임의 불변 수정본 |
| `review_observation` | 페이지/수집 출처, 받아온 시각, 누적 플레이타임 관측 |
| `review_current` | 최신 원천 수정본/관측을 가리키는 포인터 |
| `analysis_model` | 실제 모델 버전·사전·출력 방식·임곗값·설정의 SHA256 |
| `analysis_job`, `analysis_job_item`, `analysis_job_scope` | 모델 입력 수정본, 순서, 기간 및 준비 시점의 수집 범위를 동결한 작업 |
| `analysis_result` | 작업·원문 수정본·모델에 묶인 불변 판독 결과 |
| `publication`, `current_publication` | 서비스용 불변 JSON 및 현재 발행본 포인터 |

수정본 키는 수집기와 같은 `revisionSha256`다. 누적 플레이타임이 늘거나 같은
본문을 다시 받았다는 이유만으로 새 내용 수정본을 만들지 않는다. 반면 본문,
추천 여부, Steam 수정일 등이 달라지면 별도 수정본으로 남는다. 늦게 도착한 옛
본문은 `source_updated_at` 비교에 의해 최신 본문으로 되돌리지 못한다.

한 번 동결한 작업은 이후 새 리뷰가 들어와도 입력이 바뀌지 않는다. 작업을 만든
뒤 다른 수집이 완료되었다는 이유로 기존 작업의 `PARTIAL` 표시를 완료로 올리지도
않는다. 결과 수신은 작업의 모든 리뷰에 명시적 상태가 있는지, 수정본·본문·모델·
설정 SHA가 같은지 검증한 후 반영한다. 같은 배치/같은 결과 재수신은 중복을 만들지
않으며 이미 저장된 불변 결과와 내용이 다르면 거부한다.

## 조회 뷰

| 뷰 | 목적 |
|---|---|
| `v_review_current` | 전체 보관 원천의 현재 수정본과 별도 날짜·추천·플레이타임 |
| `v_review_revision_history` | 원천 수정 이력 |
| `v_review_daily_activity` | KST 작성일별 리뷰 수·Steam 추천/비추천 수 |
| `v_review_collection_scope` | 작성일 범위별 수집 상태와 적재 시각 |
| `v_current_review_snapshot` | 앱별 현재 발행 snapshot UUID |
| `v_published_review_snapshot` | 정확한 JSON TEXT, SHA, 앱, UUID, 현재 여부. JDBC 소비 계약 |
| `v_published_review_game`, `v_published_review_row` | 고정 발행본별 게임/원천/결과 조회 |

`v_published_review_snapshot`의 열은 정확히 `snapshot_id`, `app_id`,
`snapshot_json`, `snapshot_sha256`, `is_current`다. `snapshot_json`은 JSONB
재직렬화에 의해 SHA가 바뀌지 않도록 TEXT로 보관하며 DB에서도 SHA를 검사한다.
과거 발행본은 UUID로 계속 조회할 수 있다. 더 오래된 기간의 작업을 나중에
발행하더라도 현재 포인터는 이전 기간으로 되돌아가지 않는다.

원천 DB는 전체 수집 이력을 보관한다. 기존 서비스 소비 형식의 발행본에는
**62일 이하, 앱당 5,000건 이하, JSON 32MiB 이하**만 넣는다. 초과하면 명시적으로
거부하며 일부 행을 조용히 잘라내지 않는다. 서비스 화면/RAG에서 발행본 집계를
사용할 때는 이 범위와 수집 상태를 함께 제공해야 한다. 전체 원천의 작성량은
`v_review_daily_activity`와 `inspect-activity`로 별도 조회한다.

`COMPLETE_FOR_QUERY`는 표시된 앱·한국어·작성일 범위의 수집 조건을 충족했다는
뜻이다. 모든 게임/모든 언어의 전체 여론이나 원자적 Steam 스냅샷을 뜻하지 않는다.
수집 제한·오류·검역된 행이 있으면 `PARTIAL`로 남는다.

## 설치부터 배치 실행까지

아래 명령은 **메인 서버 SSH**에서 실행하는 예다. 작업 디렉터리 `service_code`는
이 제출 소스를 해제한 실제 위치로 설정한다. 출력 폴더는 매 작업마다 새로 만든다.
`--execute`를 붙인 단계만 DB를 변경한다. 생략하면 SQL/계획만 생성한다. 결과 수신과
발행 계획은 `--execute` 없이도 고정 작업을 확인하기 위해 DB를 읽는다.

1. 새 스키마 설치 SQL을 먼저 생성한다.

```bash
service_code=/srv/youtopia-review-source
python3 "$service_code/tools/review_db_pipeline.py" prepare-schema \
  --reader-role ytp_app_data_ro \
  --out /root/youtopia-review-schema-v1
```

생성된 `/root/youtopia-review-schema-v1/install.sql`을 확인한 뒤 최초 한 번만 적용한다.
같은 스키마가 이미 있으면 이 설치는 실패하며 기존 것을 삭제하지 않는다.

```bash
docker exec --user postgres -i youtopia-postgres \
  psql -X -w -U postgres -d youtopia -v ON_ERROR_STOP=1 \
  < /root/youtopia-review-schema-v1/install.sql
```

2. 수집기에서 내보낸 디렉터리를 메인 서버에 전달하고 적재한다. 그 폴더에는
`manifest.json`, `READY.json`, `reviews.jsonl`, `revisions.jsonl`,
`observations.jsonl`, `quarantine.jsonl`이 있어야 한다. 먼저 파일 SHA·행 수·날짜·
수정본·수집 범위를 모두 검사한다. 원문 본문/계정 자격 증명은 터미널에 출력하지 않는다.

```bash
python3 "$service_code/tools/review_db_pipeline.py" ingest-corpus \
  --corpus /root/youtopia-review-transfer/corpus \
  --out /root/youtopia-review-import-001 --execute
```

3. 모델을 고른 뒤 GPU worker의 `--stage profile`로 만든 **실제 모델 spec JSON**을
메인 서버에 전달한다. GPU 로컬 경로, 원본 코드/가중치, 출력 정책도 spec의 설정
SHA에 묶인다. 임곗값은 분류기의 실제 저장 값을 사용하고, Qwen 생성 출력에는
`threshold: null`을 사용한다.

작성일 범위의 경계는 `[from, to)`다. 여기서는 설명용 앱 ID와 고정 기간을 사용한다.
실제 수집 범위와 선택 게임에 맞게 바꾼 후 새 작업을 만든다.

```bash
python3 "$service_code/tools/review_db_pipeline.py" export-job \
  --app-ids 570 730 \
  --from 2026-10-01T00:00:00Z --to 2026-12-01T00:00:00Z \
  --model-spec /root/youtopia-review-transfer/model-profile.json \
  --out /root/youtopia-review-job-001 --execute
```

작업 UUID는 출력과 `manifest.json`에 남는다. `inputs.jsonl`, `manifest.json`,
`READY.json`을 GPU 서버에 전달한다. 준비 SQL과 계획에는 자격 증명이 없다.
Worker는 `tools/run_review_analysis_job.py --stage check/run --job … --out …`
계약을 사용한다. 구체적인 모델 준비·실행은 해당 worker 문서를 따른다.

4. GPU의 `results.jsonl`, `manifest.json`, 최종 `READY.json`을 메인 서버의 별도
폴더로 돌려보내고 원래 작업 UUID에 수신한다. `CLAIM.json`, `worker-report.json`
같은 부가 메타 파일은 있어도 되지만 결과 manifest의 대상 파일은 `results.jsonl` 하나다.

```bash
python3 "$service_code/tools/review_db_pipeline.py" import-results \
  --job-id 작업-UUID \
  --results /root/youtopia-review-transfer/results-001 \
  --out /root/youtopia-review-result-import-001 --execute
```

5. 기존의 실제 게임 목록/장르 자료로 catalog JSON을 준비하고 발행한다. 이름과
장르를 리뷰나 모델 출력에서 추측하지 않는다. Steam 태그와 장르는 별개다.
장르 자료가 없는 게임은 `genres: []`를 사용하며 가짜 장르를 만들지 않는다.

Catalog 형식은 다음과 같다. 앱 범위 전체가 들어 있어야 한다.

```json
{"schema":"youtopia.review-game-catalog.v1","games":[{"appId":570,"name":"실제 원천 게임명","genres":[{"id":"1","name":"실제 원천 장르명"}]}]}
```

```bash
python3 "$service_code/tools/review_db_pipeline.py" publish-job \
  --job-id 작업-UUID \
  --catalog /root/youtopia-review-transfer/game-catalog.json \
  --out /root/youtopia-review-publication-001 --execute
```

원천 리뷰 0건인 앱도 실제 수집 증거가 있으면 빈 발행본을 만들 수 있다. 수집을
시도하지 않은 앱을 ‘리뷰 0건’으로 만들지는 않는다. 앱 계정에는 새 조회 뷰의
SELECT 권한만 부여하며 GPU가 운영 DB에 직접 접속할 필요가 없다.

DB 오류 시 원문이 섞인 PostgreSQL stderr를 공유 로그에 노출하지 않는다. 타임아웃
후에는 서버 측 트랜잭션 완료 여부를 확인한다. 중단된 `PREPARING` 작업을 성공으로
간주하지 않으며 원본 작업/모델/결과를 덮어쓰지 않는다. 발행 포인터 변경은 새 배치
발행을 통해 이뤄지고 과거 발행본은 남는다. 이 이력은 외부 저장소 백업을 대체하지 않는다.

## 최근 리뷰 수와 RAG 근거

다음 명령은 읽기 전용이며 신규 API 호출이나 모델 추론이 없다.

```bash
python3 "$service_code/tools/review_db_pipeline.py" inspect-activity \
  --app-ids 570 730 --as-of 2026-12-01T00:00:00Z
```

앱별 최근 7·30일 작성량과 각각 이전 7·30일 작성량을 함께 돌려준다. 모든 수는
중복 없는 리뷰 ID의 `created_at` 기준이다. 해당 기간에 분석에 실패한 리뷰도
원천 작성량에서는 빠지지 않는다. 양쪽 구간 모두 수집 범위가 확인될 때만 증감값을
계산하며, 일부 수집이면 `COVERAGE_INSUFFICIENT`와 증감 `null`을 돌려준다. 이전
기간이 0건이면 `ZERO_BASELINE`이며 증가율을 0%나 무한대로 만들지 않는다.

이 자료를 챗봇에 전달할 때는 앱 ID, 작성일 범위, 조회 시각, 수집 상태, 실제 관측
건수와 분석 성공/실패 수를 함께 보낸다. CCU 변화와 리뷰 증가가 함께 나타났다는
사실만으로 원인·매출·마케팅 성과를 단정하지 않는다. Steam 추천 여부는 원천의
별도 필드이며 항목별 NLP 감성 정답으로 대신 사용하지 않는다.

## 검증

```bash
python3 tools/test_review_db_pipeline.py
python3 tools/test_review_db_pipeline.py --integration
```

기본 검증은 합성 자료만 사용한다. 통합 검증은 `tools/test_services.py`의 소유권,
고정 이미지, loopback 포트 검사를 통과한 **이 체크아웃 전용** PostgreSQL 16의
`youtopia_test` DB만 사용한다. 운영 주소/운영 DB 환경변수를 받지 않는다. 원천
수집기의 합성 export부터 중복 적재, 수정본 되돌림 방지, 고정 GPU 입력, 결과
수신, 불변 발행본, 늦은 수집에 의한 완전성 오판 방지까지 확인한다.

이 테스트는 실제 한국어 리뷰에 대한 모델 정확도, GPU 실행 성공, 운영 배포 또는
실제 서비스 챗봇의 응답 품질을 입증하는 검증과 구분한다.
