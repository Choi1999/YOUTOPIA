# 클린코드와 이름 작성 기준

공개 [Clean Code Skill](../.agents/skills/clean-code/UPSTREAM_SKILL.md)을 참고하여 [프로젝트용 스킬](../.agents/skills/clean-code/SKILL.md)을 적용한다. 원본의 버전·바이트와 MIT 라이선스는 [출처](../.agents/skills/clean-code/SOURCE.json)와 같은 폴더의 `LICENSE`에 보존한다. 외부 실행 파일이나 전역 플러그인을 설치하는 방식은 아니다.

## 이름은 짧고 정확하게

| 대상 | 규칙 | 예 |
|---|---|---|
| Java·TypeScript 변수·함수 | camelCase | `snapshot`, `canPrepare`, `contextDigest` |
| 클래스·타입·React 컴포넌트 | PascalCase | `MarketChatService`, `InsightDetails` |
| 고정 상수 | UPPER_SNAKE_CASE | `CONTEXT_POLICY` |
| Python 함수·변수 | snake_case | `check_corpus`, `source_files` |
| JSON·DB·설정·해시 입력의 키 | 기존 계약 유지 | `appId`, `createdAt`, `app_id` |

표기법을 맞췄다고 읽기 좋은 이름이 되는 것은 아니다. 같은 함수에서 서로 다른 뜻으로 쓰이는 `e`, `s`, `m`은 역할이 드러나도록 바꾼다. 반면 짧은 문맥의 `request`, `result`, `index`, `game`, `metric`은 그대로 쓴다.

TypeScript에서 `const`로 선언했다는 이유만으로 전부 대문자로 바꾸지 않는다. 일반 지역 바인딩·상태·콜백·컴포넌트·설정 객체는 해당 역할의 관례를 따른다.

이름은 보통 의미 있는 1~3개 단어를 먼저 고려한다. 함수나 클래스가 이미 알려 주는 영역을 반복하지 않는다. 리뷰 화면의 `reviewAnalysisSelectedGameSnapshotData`보다 `snapshot`이 낫다. 실제 개수와 사용 가능 여부를 혼동하지 않도록 불리언은 `has`, `is`, `can` 등의 조건 표현을 사용한다. 길이를 줄인다는 이유로 새 축약어를 만들거나 필요한 구분을 지우지는 않는다.

이름의 길이·함수 20줄·인자 수 같은 숫자를 일괄 강제하지 않는다. 공개 DTO, 외부 프레임워크, 테스트 설명 이름, 보안 검증에서는 충분히 구체적인 이름과 단계가 필요할 수 있다. `Data`, `Info`, `Manager`, `Helper` 같은 접미어도 실제 역할 없이 덧붙이지 않는 원칙이지, 모든 기존 타입을 일괄 개명하는 규칙은 아니다.

## 이번 적용 범위

리뷰·태그 시장 화면과 챗봇 서비스에서 압축된 선언·상태 변경·JSX를 풀고, 문맥이 불명확한 내부 이름을 정리한다. 의미 있는 순수 계산만 분리하며 새로운 공통 프레임워크나 파일 계층을 만들지 않는다.

| 정리 예 | 적용 이유 |
|---|---|
| URL의 `u` → `url`, 지표의 `m` → `metric`, 근거의 `e` → `evidence` | 중첩된 문맥에서 대상을 구별하며 불필요한 영역 접두어는 붙이지 않음 |
| URL 조건을 바꾸는 `p` → `nextParams` | 현재 조건과 변경할 조건을 구분 |
| 불리언 `publicationCount` → `hasPublicationCount` | 실제 개수가 아닌 제공 가능 여부임을 표시 |
| `json` → `mapper`, `canonical` → `canonicalMapper` | 두 직렬화 도구의 역할을 구분 |
| 설명 제한 목록의 `limits` → `limitations` | 호출 횟수·수치 상한과 의미를 구분 |

그 외 `request`, `result`, `snapshot`, `metric`처럼 역할이 분명한 이름은 유지한다. 추출한 함수는 지표 검증·선택과 출처 구성의 순수 처리 단위이며, 두 챗봇의 예산·재사용 흐름을 새 공통 계층으로 합치지 않는다.

보존할 동작은 다음과 같다.

- API 경로·JSON 필드·DB 컬럼·상태와 오류 코드·해시 직렬화 키 및 순서 정책
- 관리자·CSRF·예산·영수증 재사용·요청 취소·비동기 상태 전이
- 작성 건수의 무료 응답과 유료 생성 응답의 구분
- 자료 없음·미연결·실제 0·부분 수집·조회 장애의 구분
- 기존 모델·규칙·GPU 실행 코드의 지문

`.editorconfig`는 기본 들여쓰기·개행·공백을 기록한다. 과거 `gpu-source/`, `ml/reviews/`와 외부 원본 참고 문서는 바이트를 보존한다. 모든 언어에 camelCase를 강제하거나 보존 소스를 일괄 포맷하지 않는다. 이 설정이 이름의 의미나 보안·동작을 자동 인증하는 것은 아니다.

## 검증

기존 회귀 테스트를 재사용하여 동작을 검사한다. 프론트엔드는 타입 검사·테스트·프로덕션 빌드와 빈 데이터 브라우저 검사를 수행한다. Java 서비스 변경은 단위·통합 검사와 빌드를 수행한다. 이름이나 줄 수만 검사하는 테스트로 실제 검증을 대체하지 않는다.

실행 방법은 [테스트 안내](testing.md), 실제 검사 결과는 [제출 검증 기록](submission/VALIDATION.json)을 따른다. 코드 가독성 정리로 모델 정확도가 개선되거나 운영 서버에 새 버전이 배포됐다고 표현하지 않는다.
