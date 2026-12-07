# Cloudflare 도메인 연결

기존 IP 접속과 별도 도메인 vhost를 함께 둔다. 모델·DB·앱 비밀·Redis·control·챗봇 예산은 이 작업으로 바꾸지 않는다. 원본 인증서가 새 도메인을 포함해야 Cloudflare의 Full (strict)를 사용할 수 있다.

## 검토 파일 생성

```sh
python3 render-domain-https.py --domain APPROVED_FQDN --output NEW_REVIEW_DIRECTORY
```

ASCII 도메인 한 개를 지정한다. 국제화 도메인은 확인한 punycode를 사용한다. 도구는 기존 설정을 수정하지 않고 HTTP challenge 전용 파일과 HTTPS 설정을 새 폴더에 만든다. IP·wildcard·경로·포트·셸 구문을 도메인으로 받지 않는다. 도메인 vhost는 `default_server`를 사용하지 않아 기존 IP의 기본 TLS 호스트를 보존한다.

Cloudflare 프록시를 사용하는 최종 설정에는 `--cloudflare-cidrs VERIFIED_JSON`을 추가한다. DNS only 초기 검토에서는 생략할 수 있다. 입력은 다음 공식 HTTPS 원본에서 별도로 조회·검증한 CIDR 문자열 목록이다.

- https://www.cloudflare.com/ips-v4
- https://www.cloudflare.com/ips-v6

도구는 canonical public CIDR·개수·범위·중복을 검사한다. IPv4는 /13, IPv6는 /29보다 넓은 신뢰 범위를 거부한다. 이는 최신 Cloudflare 소유권이나 목록 완전성을 인증하는 검사가 아니다. 원본 확인은 운영 단계에서 따로 기록한다. 지정한 네트워크에만 `CF-Connecting-IP`를 신뢰하고 새 HTTPS vhost 안에만 적용한다.

## 운영 순서

1. 정확한 FQDN의 A 레코드를 원본 IP로 연결하고 최초 검증은 DNS only로 진행한다.
2. 새 도메인의 challenge 전용 vhost를 추가하고 `nginx -t` 후 reload한다. 기존 IP vhost는 유지한다.
3. root0700의 `/etc/youtopia-acme/domain`을 새로 준비한다. `domain`에는 확인한 FQDN, `account`에는 기존 IP 발급에 사용한 Certbot renewal 설정의 account ID를 각각 root0600으로 저장한다. 계정키·이메일·인증서 비밀키를 채팅에 넣지 않는다.
4. 검토한 `certbot-domain.sh issue`를 실행한다. 기존에 캐시한 고정 Certbot 이미지·ACME 계정을 사용하며 `youtopia-domain`이라는 새 lineage만 만든다. 기존 IP 인증서를 덮지 않는다.
5. 도메인 HTTPS 설정의 인증서 경로·호스트를 대조하고 `nginx -t` 후 reload한다. `curl --resolve FQDN:443:ORIGIN_IP https://FQDN/…`로 원본 TLS·SPA·공개 API를 확인한다.
6. Cloudflare를 Full (strict)·프록시 활성으로 전환한 뒤 새 도메인의 TLS·로그인·CSRF·로그아웃을 확인한다. Flexible 또는 TLS 검증 해제로 대체하지 않는다.
7. 검증된 도메인 갱신 service/timer를 별도로 설치·활성화한다. 기존 IP 갱신 timer는 그대로 유지한다. 새 timer 파일을 제공한 것만으로 활성화됐다고 보지 않는다.

`certbot-domain.sh check`는 도메인 일치와 48시간 이상 남은 유효기간을 확인한다. `renew`는 인증서가 실제 바뀌었고 검사와 `nginx -t`가 통과했을 때, 이미 실행 중인 nginx만 reload한다. 앱·DB를 재시작하거나 nginx를 새로 시작하지 않는다.

기존 unit은 `SERVER_FORWARD_HEADERS_STRATEGY=framework`를 명시하므로 실제 운영 값도 확인한다. Nginx는 Host·X-Forwarded-Host·HTTPS scheme과 검증한 클라이언트 IP를 전달한다. 프론트는 같은 도메인의 상대 API 경로를 사용하고 Secure·HttpOnly·SameSite=Lax 쿠키를 유지한다. IP의 host-only 쿠키가 새 도메인으로 옮겨지지 않으므로 새 도메인에서 재로그인한다. Redis 세션이나 예산을 초기화하지 않는다. API와 index의 기존 `no-store`를 보존하고 강제 캐시 규칙을 적용하지 않는다.

리뷰·시장 인사이트 생성의 공급자 요청 제한은 25초다. 공통 `/api/` 제한 15초는 유지하고, `/api/v1/review-insights/chat/answers`와 `/api/v1/market-insights/chat/answers` 두 정확한 경로에만 40초와 `proxy_next_upstream off`를 적용한다. 두 경로의 Host·HTTPS·클라이언트 IP 전달과 `no-store` 정책은 공통 API와 같다. 공유 템플릿을 사용하는 새 IP·도메인 설정에 모두 포함되며, 이미 실행 중인 IP 설정은 `tools/nginx_insight_update.py`의 별도 변경안·해시 대조·`nginx -t` 검토를 거쳐 적용한다.
