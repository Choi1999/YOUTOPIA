# 제출 소스를 바꾸지 않고 시연 준비하기

이 문서의 범위는 제출 소스와 준비된 JAR·정적 파일을 고정하고, 그 밖의 설정·의존성·자료를 준비하는 절차다. `demo_release.py`는 확인과 명령 계획만 제공한다. 서비스 시작·배포·설치·다운로드·실제 API 호출·호출 예산 초기화는 실행하지 않는다. 현재 운영 적용과 유료 호출은 계속 보류 상태다.

기존 RAG 챗봇은 게시된 리뷰 원문을 질문에 맞게 어휘 검색하여 실제 관측 자료와 함께 전달한다. 메인 서비스에서 GPU·임베딩·별도 의미 검색 worker·벡터 색인을 설치할 필요는 없다. `current.json`은 기존 리뷰 게시 포인터이며 새로운 검색 엔진의 색인이 아니다. 이 도구는 새로운 모델 ID나 GraphRAG 의존성을 선택하지 않는다.

## 고정하는 자료와 외부에서 준비할 자료

| 고정 대상 | 변경 가능한 외부 준비물 |
|---|---|
| Git 커밋에 포함된 소스 파일의 전체 경로·내용 | root 전용 설정 JSON, 기존 EnvironmentFile |
| 별도로 전달받아 확인한 release manifest SHA256 | 기존 DB·Redis·TLS·계정·외부 API 접근 권한 |
| manifest가 지정한 JAR와 프론트 정적 파일의 내용 | GPU 모델 가중치·캐시, 리뷰 추론 결과·게시 폴더 |
| source seal과 별도로 보관한 seal SHA256 | 로그·운영 영수증·명시적으로 선택한 외부 패키지 |

`.git` 메타데이터만 소스 검사에서 제외한다. `build`, `node_modules`, `__pycache__`처럼 보통 무시하는 디렉터리도 제출 소스에 추가되면 변경으로 검출한다. 따라서 봉인은 깨끗한 Git archive의 별도 사본에서 만든다. 기존 개발 폴더나 운영 폴더를 정리·삭제하라는 뜻은 아니다. 파일 권한·서비스 소유권과 운영 접근 가능성은 내용 해시 검증과 별도로 확인한다.

소스 ZIP에 동봉된 GPU companion 코드는 코드이며 모델 가중치가 아니다. GPU 추론을 다시 해야 할 때만 기존 학습 환경·선택 모델·전달 도구 계약을 별도로 준비한다. 이미 게시된 스냅샷이 있으면 메인 챗봇 실행을 위해 GPU 모델을 다시 학습하거나 모든 리뷰를 외부 API로 재라벨링하지 않는다.

## 봉인과 재검증

최종 커밋의 깨끗한 소스 사본과 검증된 릴리스 폴더가 준비된 뒤 패키징 담당자가 실행한다. 실제 경로와 두 SHA는 전달물의 기록을 사용한다. 아래 자리표시자를 그대로 실행하지 않는다.

```bash
python3 -B /reviewed/source/tools/demo_release.py seal \
  --source-root /reviewed/source \
  --git-reference /reviewed/git-checkout \
  --release-root /reviewed/prebuilt-release \
  --manifest-sha256 RELEASE_MANIFEST_SHA256 \
  --seal /reviewed/source-seal.json
```

원본 Git의 HEAD와 릴리스 manifest의 `source_sha`가 같아야 한다. Git tree의 전체 tracked 파일 집합·객체 식별자를 고정하고, 실제 내용은 builtin `git archive --format=tar`의 바이트와 대조한다. 따라서 버전 관리된 `.gitattributes`의 `eol=crlf` 같은 변환도 동일하게 보존한다. `export-ignore`로 tracked 파일이 빠지거나 custom filter·버전 관리되지 않은 info attributes가 개입하면 거부한다. 이미 있는 seal을 덮어쓰지 않는다. 출력된 `seal_sha256`은 seal 파일과 분리하여 전달·확인한다. 공격자가 seal과 기준 SHA를 함께 바꾸는 것을 이 도구가 스스로 인증하는 것은 아니다.

받는 쪽은 Git이 없어도 검증할 수 있다. 추출 위치가 바뀌어도 소스·릴리스의 상대 경로와 내용이 같으면 통과한다.

```bash
python3 -B /opt/youtopia-submission/source/tools/demo_release.py verify \
  --source-root /opt/youtopia-submission/source \
  --release-root /opt/youtopia-reviewed-release \
  --manifest-sha256 RELEASE_MANIFEST_SHA256 \
  --seal /opt/youtopia-submission/source-seal.json \
  --seal-sha256 SOURCE_SEAL_SHA256
```

Python 실행에는 `-B`를 사용한다. 도구 자체도 bytecode 생성을 끈다. 추가 파일·삭제·내용 변경, 소스나 릴리스의 symlink, 달라진 JAR·정적 파일·manifest는 검증 실패다.

## 외부 설정 예시

아래 파일은 소스 밖에 두고 소유자만 읽을 수 있는 `0600`으로 관리한다. 실제 키 값은 이 파일에 넣지 않는다. `app_input_file`이 가리키는 기존 runtime-config 입력 JSON에만 서버 전용 비밀값을 보관한다.

```json
{
  "schema": "youtopia-source-frozen-demo-runtime-v1",
  "runtime_root": "/var/lib/youtopia-demo",
  "app_input_file": "/etc/youtopia-app/app-input.json",
  "environment_file": "/etc/youtopia-app/app.env",
  "environment_output_file": "/var/lib/youtopia-demo/prepared-app.env",
  "python_executable": "/usr/bin/python3",
  "java_executable": "/usr/bin/java",
  "snapshot_directory": "/var/lib/youtopia-demo/exports",
  "log_directory": "/var/lib/youtopia-demo/logs"
}
```

기존 운영 게시 폴더를 쓸 때는 `snapshot_directory`와 기존 `YOUTOPIA_INSIGHTS_DIRECTORY`를 동일하게 지정하고, `runtime_root`는 외부 준비물을 포함하는 실제 경로로 정한다. 데이터를 예시 경로로 옮기거나 기존 설정을 덮어쓰지 않는다. `/root`, `/home`, `/run/user` 아래의 서비스용 스냅샷·모델 캐시·로그는 systemd `ProtectHome` 때문에 이 경로로 사용하지 않는다. 설정 파일·일반 자산 symlink는 거부한다. 실행 파일의 최종 symlink는 허용하되 소스 밖 대상인지 확인하며, venv의 `bin/python` 호출 경로를 유지한다.

선택 필드는 외부 `model_cache_directory`, `transfer_directory`, `required_files` 목록(`path`, `sha256`), `requirements_lock`(`path`, `sha256`)과 `wheelhouse_directory`다. 필요한 경우에만 이미 선택·고정한 파일을 적는다. 새 패키지나 모델을 필수로 만들지 않는다. 메인 Java 서비스의 상시 실행에는 Python 가상환경이 필요하지 않으며 Python 경로는 준비 도구의 계획에 사용한다.

## 준비 상태와 계획 확인

위 `verify` 인자에 `--runtime-config /etc/youtopia-app/frozen-demo.json`을 더하고 stage를 `check` 또는 `plan`으로 바꾼다. 이 확인 과정에서는 설정 값·키·비밀번호를 출력하지 않는다.

- `check`는 기존 `prepare-runtime-config.py`의 실제 입력 검사를 재사용한다. 기존 EnvironmentFile과 일치하는지 확인하지만 쓰거나 교체하지 않는다.
- 새 설정 출력 계획은 `environment_output_file`의 **새 파일**을 대상으로 한다. 기존 `app.env`를 덮어쓰는 명령을 생성하지 않는다.
- 기존 공유 예산 파일은 별도 서비스 계정 소유일 수 있다. 기존 `0600` 파일 존재만 확인하며 소유권·Redis fence·잔여 예산의 실제 유효성은 확인하지 않는다. 초기화·삭제·소유권 변경·새 epoch 발급을 제안하거나 실행하지 않는다.
- 게시 포인터와 참조 JSON의 해시는 확인하되 전체 스냅샷 의미 검증과 실제 서비스 읽기 성공을 대신하지 않는다. 기존 publisher와 서버 API가 최종 자료 계약을 검사한다.
- `NOT_PREPARED`와 개별 `MISSING`/`DISABLED` 상태를 구분해 표시한다. 종료 코드 `2`는 준비 미완료, `1`은 계약·무결성 실패다.
- `plan`은 고정 인자 배열로 설정 준비·선택한 hash 고정 의존성의 다운로드/설치·JAR 실행 참조를 출력한다. shell 문자열을 조립하거나 명령을 실행하지 않는다. 출력된 JAR 참조도 배포 승인이나 자동 시작 명령이 아니다.

계획에 표시되는 캐시는 `runtime_root/cache` 아래다. 소스 폴더에서 패키지를 설치하거나 모델·색인·로그를 만들지 않는다. `service_ready_verified`는 항상 `false`다. 파일 준비만으로 실제 DB 권한, Redis 세션, HTTPS, 관리자 로그인, 모델 호환성, 외부 제공자 접근이나 답변 정확도가 확인된 것은 아니다. 운영 재개 시 이 항목들을 별도로 확인해야 한다.
