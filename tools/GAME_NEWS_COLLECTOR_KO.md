# Steam 공식 공지 표본 수집

이 도구는 공개 Steam `ISteamNews/GetNewsForApp/v2`에서 정한 게임의 공지를 조회하고, 검증한 최신 표본 파일을 게시한다. 웹 요청 중 외부 Steam을 호출하지 않는다. API 키·LLM·게임 리뷰 분류·GPU·DB 변경을 사용하지 않는다. 모듈 import나 앱 기동으로 수집이 시작되지 않는다.

제한된 뉴스 피드 표본이므로 **게임의 모든 사건·패치·출시 내역**을 수집했다거나, 결과가 없다는 이유로 실제 공지가0건이라고 주장하지 않는다. 발표 시각은 원천 `date`, 관측 시각은 `fetchedAt`으로 구분한다. 제목·공지의 짧은 본문 텍스트만 제공하며, 내용의 긍부정·변화의 원인·CCU 영향은 생성하지 않는다.

## 실제 실행

아래 명령은 운영자가 외부 경로와 앱 읽기 권한을 준비한 뒤 별도로 실행하는 단계다. 이번 합성 검증에서 실제 수집이나 운영 게시를 실행한 것은 아니다.

```bash
python3 -B tools/collect_game_news.py \
  --app-id 427520 548430 766570 \
  --output-dir /srv/youtopia-data/game-news/published \
  --count 100 --max-pages 2 --timeout 10 --retries 1
```

출력 상위 폴더는 미리 있어야 한다. `published` 폴더가 없으면 명시한 위치에 생성한다. 코드 저장소 내부·상위 경로나 심볼릭 링크 경로는 거부한다. 게시 폴더는 실행 계정이 소유하고 그룹·다른 사용자의 쓰기를 허용하지 않아야 한다. 웹 앱은 이 경로를 읽기 전용으로 사용하며, 필요한 읽기 그룹·마운트·서버 설정은 운영 환경에서 별도로 확인한다. 비밀 설정을 이 명령이나 Git에 쓰지 않는다.

운영 앱이 root가 아닌 계정으로 실행된다면 **수집 전에** 운영자가 실제 앱의 UID·GID와 컨테이너 마운트를 확인해야 한다. root가 수집하고 앱이 읽는 구성은 게시 폴더를 `root:검증된앱읽기그룹`, 모드 **2750(setgid)** 으로 미리 준비한다. 같은 폴더의 임시 파일은 그 그룹을 상속하고0640으로 완성되므로 앱에는 읽기만 허용된다. 상위 경로의 탐색 권한과 읽기 전용 마운트도 확인한다. 현재 소스 `deploy/coexist/compose.yaml`의 앱 그룹 예시는999이지만 운영도 같다고 가정해 권한을 적용하지 않는다. 도구가 소유자·그룹을 바꾸거나 권한을 모두에게 열지는 않는다. 이 문서 작성·합성 검사에서는 실제 서버 권한을 변경하지 않았다.

기본 요청은 게임당 최대2페이지·페이지당100개, 요청 제한10초, 일시 오류에만 최대1회 재시도다. 예제3개 게임은 정상일 때 최대6회, 모든 페이지가 한 번씩 재시도하면 최대12회 HTTP 시도다. 변경 가능한 상한은 게임20개·페이지3개·페이지당100개·요청30초·재시도1회다. 429·5xx·네트워크 오류에만 .5초 간격으로 한 번 재시도하고, 인증·잘못된 요청·리다이렉트·JSON 오류는 자동 재시도하지 않는다. 무한 반복이나 API 키 교체는 없다.

주소는 고정 HTTPS Steam 호스트이며 리다이렉트·환경 프록시는 사용하지 않는다. 응답은 페이지당2MiB까지 읽는다. `maxlength=2000`으로 본문을 제한하고, 게시 텍스트는 제목300·요약800 Unicode 코드포인트까지 자른다. HTMLParser로 태그·스크립트·스타일을 제거하고 엔티티와 공백을 정리한다. 요약은 LLM이 만든 분석문이 아닌 원문에서 만든 짧은 텍스트다.

## 출처와 기간

- 응답과 항목의 `appid`가 요청 게임과 같아야 한다.
- `feedname=steam_community_announcements`, 정수 `feed_type=1`인 공식 피드만 받는다. 뉴스 API에 섞여 오는 외부 매체 피드는 제외한다.
- 원천의 `is_external_url=true`는 실제 공식 공지에도 있으므로 그 값만으로 버리지 않는다.
- 허용 링크는 HTTPS의 정확한 Steam Store/Steam Community 앱 경로와 관측된 공식 피드용 `steamstore-a.akamaihd.net/news/externalpost/steam_community_announcements/숫자` 경로다. 다른 호스트·사용자정보·포트·쿼리·프래그먼트·제어문자는 거부한다. 공지 ID와 링크 끝 숫자의 동일성은 추정하지 않고 원천 URL을 보존한다.
- `gid`는1..uint64 최댓값 범위의 숫자 **문자열**로 유지한다. 부동소수점으로 변환하지 않는다. 발표 시각이 관측보다 미래이면 거부한다.
- 마지막 수집 시각 기준30일 구간을 보존한다. 앱의7일·30일 표시는 같은 `fetchedAt`을 기준으로 해당 창을 선택한다. 현재 시각에 대한 실시간 전수 자료가 아니다.

페이지 경계의 같은 초에 있는 항목을 임의로 건너뛰지 않도록 다음 `enddate`를 마지막 발표 초+1로 겹쳐 요청하고, 겹친 ID는 중복 제거한다. 같은 초에 결과가 반복되어 커서가 진행되지 않으면 `PARTIAL/NON_ADVANCING_CURSOR`로 중단한다. 원천 페이지의 정렬·동시 수정이나 전수 완전성을 보장하는 방식은 아니다. 같은 ID가 다른 제목·본문으로 충돌하면 해당 페이지를 실패로 처리한다.

## 파일 계약과 원자 게시

게임별 `<APPID>.json` 한 파일이다. 바깥 JSON은 다음3필드만 갖는다.

```text
schema = youtopia.game-news.envelope.v1
sha256 = decoded payload bytes의 SHA256
payloadBase64 = UTF-8 snapshot JSON bytes의 표준 Base64
```

Base64는 암호화가 아니다. Java와 Python이 JSON 재직렬화 방식에 의존하지 않고 **같은 실제 바이트**의 해시를 확인하기 위한 포장이다. 해시는 무결성 검사이며 파일에 대한 작성자 인증이나 디지털 서명이 아니다. 게시 폴더의 쓰기 권한을 제한해야 한다. payload는2MiB, 바깥 파일은3MiB 상한이다.

디코딩된 snapshot 필드:

```text
schema: youtopia.game-news.snapshot.v1
appId, fetchedAt
window: {from, to}  # fetchedAt−30일, fetchedAt
collectionStatus: BOUNDED_SAMPLE 또는 PARTIAL
sourceCoverage: BOUNDED_FEED_SAMPLE
method: {name,feed,requestedCount,maxPages,pagesFetched,returnedItems,
         acceptedItems,discardedItems,stopReason}
items: [{id,title,url,publishedAt,summary,sourceFeed}]
```

method의 `name`은 `STEAM_GET_NEWS_FOR_APP`, `feed/sourceFeed`는 공식 피드 이름이다. `returnedItems`는 **유효하게 읽은 페이지들**의 항목 관측 수이며, `acceptedItems`는 최종30일 창에서 게시하는 고유 공지 수다. 비공식 피드·중복·기간 밖 관측은 `discardedItems=returnedItems−acceptedItems`에 포함된다. 실패 페이지의 미확인 건수를0으로 채우지 않는다.

`EMPTY_RESPONSE`, `WINDOW_BOUNDARY`, `SHORT_PAGE`, `PAGE_LIMIT`는 제한된 표본의 중단 사유다. 어느 것도 전수 완료 보장은 아니다. 일부 페이지 후 `REQUEST_FAILED` 또는 `NON_ADVANCING_CURSOR`이면 `PARTIAL`이다. 첫 페이지부터 실패하면 새 파일을 쓰지 않는다.

파일별 배타 잠금 아래 임시 파일을 같은 디렉터리에 완성·fsync한 뒤 원자 교체한다. 기존 파일을 먼저 해시·구조 검사하며, 더 오래된 관측·같은 시각의 다른 내용·심볼릭 링크·손상 파일을 덮어쓰지 않는다. 같은 snapshot은 `UNCHANGED`다. 파일 권한은0640이며 실행 중인 웹 앱은 완성된 한 파일만 읽는다. 원자 교체 전 실패하면 기존 파일을 보존하고 도구 자신이 만든 임시 파일만 정리한다. 교체 뒤 디렉터리 fsync 오류가 나면 게시 여부를 자동 추정하지 말고 실제 파일을 검증한다.

## 검증 범위

```bash
python3 -B -m unittest discover -s tools/tests -p 'test_collect_game_news.py' -v
```

합성 검증은 실제 요청 형식, 공식/외부 피드 구분, 링크·날짜·ID 검사, 커서/중복/부분 실패, HTML 텍스트 처리, 유한 재시도, 크기 제한, envelope 무결성, 원자 교체 실패와 과거 파일 보호를 확인한다. 실제 Steam 응답 가능 여부·운영 경로 읽기 권한·서비스 게시 성공은 별도 확인 사항이다. 기존 CCU·리뷰 수집기·스케줄·DB·서비스 재시작은 이 도구가 변경하지 않는다.
