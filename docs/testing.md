# Reproducing the test environment

These fixtures are independent, synthetic adapters for the public repository and
test contracts. They are not production migrations, permission scripts, source
data, internal design exports, or legal approval. The application never executes
them at startup, and they are not packaged in the application JAR.

Use Linux, a local Docker Engine at `/var/run/docker.sock`, Java 21 and Python 3
(standard library only). The frontend additionally needs Node 24+, pnpm 12.9.1
and Playwright Chromium. Initial setup needs access to the pinned public container
images, the Gradle distribution/plugin portal, Maven Central and, for frontend
checks, npm/Playwright downloads. Preserve approved proxies and CA trust.

## What `check` runs

`./gradlew check` depends on **test, integrationTest and testFixtureTools**. It
does not skip integration tests when Docker or fixtures are missing: it fails
with preparation instructions. `./gradlew test` remains the Java unit/MVC test
command and needs no test servers. `bootJar` is a separate build task.
Integration results are never considered up to date or loaded from Gradle's
build cache, because mutable PostgreSQL/Redis state is not a file input.

The disposable services must be started explicitly; `check` does not provision
databases as a hidden side effect. The complete backend verification command is:

```sh
python3 tools/test_services.py verify
```

This pulls pinned PostgreSQL 16/Redis 7 images, creates new owned containers,
seeds only the committed synthetic fixtures, runs `./gradlew check bootJar`,
checks the actual JAR's two-instance sessions/restart/logout, and removes its
containers/anonymous volumes in `finally`, including when verification fails.

For iterative work:

```sh
python3 tools/test_services.py start
./gradlew check bootJar
python3 tools/verify_packaged_sessions.py
python3 tools/test_services.py stop
```

`status` validates the resource labels, project identity and loopback bindings.
`start` never resets an existing environment. If fixtures change, their fingerprint
invalidates the state: explicitly stop and start again. `stop` validates ownership
of all resources before deleting any, ignores missing owned resources, and is
idempotent. It never prunes Docker or deletes containers/volumes by a name prefix.
The generated `build/test-services.json` is local, non-secret, and untracked.
Do not copy it between checkouts.

The tool uses new random container names and dynamically assigned ports bound
only to `127.0.0.1`. Different checkouts can coexist with old containers. JDBC
targets are built from validated test metadata and an allowlist of four synthetic
database names; tests have no production-variable fallback.
Gradle also removes runtime `DB_*`, `PG*`, `YOUTOPIA_*` bindings and Docker endpoint
selectors from test/fixture child processes, retaining the approved proxy and CA
settings. A test JVM with runtime DB bindings fails the isolation guard; parent
bindings are never modified. PostgreSQL trust
authentication and Redis without authentication are confined to disposable fake
data and loopback. Never expose their ports or use these fixtures as deployment
configuration. All seed files also require the synthetic runner session marker,
the expected test database, and the fixture administrator.

## Complete frontend and browser verification

```sh
(cd frontend && pnpm install --frozen-lockfile && pnpm build && pnpm test && pnpm exec playwright install chromium)
python3 tools/test_services.py verify --with-browser
(cd frontend && pnpm exec playwright test --config=playwright.config.ts)
```

The service browser profile explicitly opts into synthetic visitor events. Its
API uses disposable database/Redis resources, random JAR HTTP ports and a random
Vite port. Playwright refuses to reuse an existing server. The Vite proxy gets
the API port from the runner; it is always a loopback destination. The
preserved demo profile uses a separate port and disables product events.

`verify_packaged_sessions.py --with-browser --with-db-link-browser`는 별도 합성
관리자 계정을 준비해 비밀번호 변경도 실제 Spring·PostgreSQL·Redis와 확인한다.
일반 계정의 관리자 API 접근 거부, 현재 비밀번호 오류 후 세션 유지, 변경 요청
중복 방지, 변경 전 세션 무효화와 새 비밀번호 재로그인을 검사한다. 기존 공용
브라우저 관리자 계정과 운영 계정은 변경하지 않는다. 전용 결과는
`frontend/test-results/admin-security-real-results.json`에 기록한다.

같은 격리 JAR 검사에 게시된 합성 공식 공지와 리뷰 어절 빈도의 공개 GET 조회를
포함한다. 실제 Steam 수집·운영 자료의 완전성·모델 품질을 검증한 것은 아니다.
`connected-sources-real` 브라우저 검사는 API 응답을 대체하지 않고 대시보드에서
게임·어절 선택·고정 리뷰 분석·날짜가 있는 공지까지 이동한다. 동일 스냅샷 유지,
표본 분모·일별 합계·공식 원문 링크와 외부 생성 요청이 없음을 확인한다.
공지 수집기의 네트워크 경계·원자 게시·이전 파일 보존은 외부 요청 없는 테스트로
별도 확인한다.

```sh
python3 -m unittest discover -s tools/tests -p test_collect_game_news.py
```

The empty-data regression uses the built frontend and synthetic HTTP responses
only. It covers desktop/mobile navigation, empty catalogs, missing analysis
sources, real zero observations and a separate retryable 503. It blocks outbound
requests and does not exercise production DBs, models or paid providers.

```sh
(cd frontend && pnpm build && pnpm exec playwright test --config=playwright.empty-data.config.ts)
```

The runner owns a temporary loopback preview on port 4194 and refuses an existing
listener. Results and screenshots are written under `frontend/test-results/`.

계정 전환과 화면 이동은 별도 브라우저 검사로 확인한다. 일반·관리자 로그인 전환, 로그아웃 성공 전 이동 차단, 실패 처리, 뒤로가기의 스크롤 복원, 동일 계정의 탭 복귀를 데스크톱·모바일에서 검사한다. 빌드된 프론트엔드와 합성 HTTP 응답만 사용하며 외부 요청은 차단한다. 포트 4197은 검사 전용이다.

```sh
(cd frontend && pnpm build && pnpm exec playwright test --config=playwright.navigation.config.ts)
```

게임·관측·리뷰 간 연결은 포트 4198의 별도 합성 브라우저 검사로 확인한다. CCU 오류 상태에서도 탐색을 유지하고, 잘못된 영상 주소를 수정할 수 있으며, 다른 게임·기간의 게시 영상 응답은 표시하지 않는다. 검색 조건을 가진 목록 복귀와 고정 리뷰 스냅샷의 왕복 이동도 포함한다.

```sh
(cd frontend && pnpm build && pnpm exec playwright test --config=playwright.game-flow.config.ts)
```

게임별 최근 리뷰량은 별도 합성 HTTP 브라우저 검사로 확인한다. 모델 분석 자료가 없는 두 게임의 건수, 7일·30일 변경, 부분 수집·미수집·확정 0건 구분을 데스크톱·모바일에서 검사한다. 외부 원천·생성 API는 호출하지 않는다. 이 검사는 포트 4196의 임시 루프백 preview를 사용하며 운영 연결 검증이 아니다.

```sh
(cd frontend && pnpm build && pnpm exec playwright test --config=playwright.review-activity.config.ts)
```

The database integration suite performs real restricted-role queries,
transactions, RLS/negative privilege checks and a backup/restore of synthetic
data. It does not establish production DDL equivalence, real source quality,
operator permissions, external API availability or deployment acceptance.

The ranking regressions include a source NULL category beside literal `null` and
`UNSPECIFIED` categories, and daily rows sharing a weekly source/category. They
verify exact category separation and exclude nonweekly observations. The browser
suite also selects an uncategorized source as a guest and checks that the request
omits `category` while the response retains JSON `null`.

## Read-only production evidence

GPU DB 동기화는 운영 서버와 분리해서 다음과 같이 검사한다.

```sh
python3 -B tools/test_review_sync_store.py
python3 -B tools/test_review_sync_gateway.py
python3 -B tools/test_review_sync_gpu.py
python3 -B tools/test_review_sync_main.py
python3 -B tools/test_repair_review_crlf.py
python3 -B tools/test_retry_review_sync.py
```

`test_services.py start`로 이 체크아웃의 소유권이 확인된 PostgreSQL을 준비한 뒤,
store·main·repair·retry 검증에 `--integration`을 붙이면 실제 PostgreSQL로 검증한다.
main 검증은 같은 격리 컨테이너 안의 별도 DB 두 개로 전달·점유·결과 수신·게시를 확인한다.
줄바꿈 복구 검증은 CRLF·LF가 섞인 합성 원문의 바이트 보존과 트리거 복원,
미등록 손상 거부, 후반 UPDATE 실패 시 전체 롤백을 확인한다.
SSH 전송과 모델 출력은 합성 경계로 대체하며 실제 서버 통신·GPU 판독 성공으로 해석하지 않는다.
테스트가 끝나면 `test_services.py stop`으로 이 체크아웃의 자원만 정리한다.

Synthetic success does not replace actual-login checks. Use each configured
application identity directly for its approved SELECT allow/deny checks; do not
substitute an owner or `SET ROLE`. Keep operational SQL and captured database
metadata outside Git. Never run provisioning from this test runner against a
real database.

Repository SELECT queries and pure analysis functions can be checked with the
dedicated reader in an explicit read-only transaction. This validates only that
database/query path. Public HTTP requests also use the shared Redis request
budget; account/session paths additionally require their configured stores and
control service. Missing runtime dependencies must be recorded as unexecuted
checks. Disabling the budget or replacing production dependencies with a local
test service does not verify production HTTP, login or logout.

A before/after catalog fingerprint compares only the metadata included in that
capture, such as owners, ACLs and definitions. Even an exact match does not prove
that live source rows remained unchanged.

## Acceptance with empty caches

The optional cold runner creates its own **nested Docker daemon** with no host
socket or cache mounted. It asserts empty images/containers and empty
Gradle/Wrapper caches before running the complete backend verifier. Only public
source and synthetic fixtures enter the image; `.dockerignore` excludes Git,
build results, dependency stores and unlisted files. The runner needs a Linux
Docker host supporting privileged DinD. Never mount the host socket/data directory
or production secrets into it.

```sh
docker build -f tools/cold-test.Dockerfile -t youtopia-cold-test .
docker run --rm --privileged --cpus=2 --memory=3g youtopia-cold-test
docker image rm youtopia-cold-test
```

In a managed environment, use its supported local Docker endpoint and preserve
the configured container proxy defaults. If the proxy uses a session CA, add
`--secret id=proxy_ca,src="$CODEX_PROXY_CERT"` to the build and a read-only mount
`--mount type=bind,src="$CODEX_PROXY_CERT",dst=/run/proxy-ca.pem,readonly` to run.
The build restores its original CA bundle within the same layer; runtime CA and
Java trust changes live only in the disposable container. Do not disable TLS
verification. Cold acceptance intentionally downloads images, Wrapper and Maven
dependencies rather than relying on the host caches.
