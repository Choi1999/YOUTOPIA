# YOUTOPIA

게임 기획자·개발자의 경쟁작 조사와 기획 검토를 위한 게임 지표 조회·항목별 리뷰 분석 서비스다. Steam 관측 지표, 한국어 리뷰, 수집 범위와 기간을 함께 확인하고, 검색한 원문과 집계 자료를 바탕으로 질문하는 인사이트 챗봇을 구현한다.

**2026-12-01 소스 제출본에서 이어진 저장소다.** 구현된 코드, 서버에서 실행한 실험, 운영 반영 상태를 구분한다. 당시 제출 자료·실험 기록의 기준 문서는 [제출 자료 안내](docs/submission/README_KO.md)다. 후속 운영 연결은 아래의 별도 절차로 검증한다.

2026-12-07 후속 변경은 [게임별 최근 리뷰 작성량](docs/REVIEW_ACTIVITY_METRICS_KO.md)이다. 게임 상세·Steam 관측 화면에서 모델 판독 여부와 관계없이 최근 7일·30일 작성 건수와 일별 추이를 조회한다. 특정 게임이나 사건을 기본 대상으로 고정하지 않으며, 원문 DB의 수집 범위와 실제 0건·미수집 상태를 구분한다. 코드 변경과 운영 서버 반영은 별도다.

[평가분석기 연결](docs/ANALYZER_CONNECTION_KO.md)은 완료 모델의 실제 판독 결과를 DB에 게시해 조회하는 절차와 상위 분야 표시를 설명한다. 상위 집계는 리뷰별 극성 합집합으로 계산하고 세부 출력도 유지한다. 분석 미완료 게임의 배지와 DB 준비·권한 상태를 구분한다.

[GPU 결과 DB 동기화](docs/REVIEW_DB_SYNC_KO.md)는 모델을 GPU에 둔 채 작업·결과를 자동 전송한다. GPU 작업함·결과함과 메인 게시 DB를 연결하며, 전송 계정에 임의 SQL·셸 실행이나 결과 수정 권한을 주지 않는다.

[챗봇 입력·검색 근거·출력의 보안 경계](docs/CHAT_SAFETY_KO.md)는 프롬프트 인젝션 대응과 검증 범위를 설명한다. 원문을 보존하면서 생성 입력을 선별하고, 모델 밖에서 권한·근거 ID·예산을 검사한다.

[계정 전환과 화면 이동](docs/ACCOUNT_NAVIGATION_KO.md)은 일반·관리자 재로그인, 공개·관리자 화면 이동, 세션 재확인과 뒤로가기의 동작을 설명한다.

[화면 간 연결 검토](docs/UI_INTEGRATION_REVIEW_KO.md)는 게임·리뷰·태그 집계·영상 통계의 복귀 문맥과 수정 사항, 남아 있는 원천·기능 연결을 구분한다.

[변화 요약과 챗봇 촬영 점검](docs/INSIGHT_REHEARSAL_KO.md)은 리뷰 작성량·시장 비교에서 확인할 변화와 다음 점검할 자료, 실제 답변에서 원문·통계 근거로 이동하는 절차를 설명한다. UI 검사와 운영 생성 답변의 검증은 구분한다.

## 먼저 볼 자료

| 확인할 내용 | 문서 |
|---|---|
| 발표 흐름·설명 원고 | [발표 구성](docs/submission/PRESENTATION_KO.md) |
| 분류표·라벨링 규칙·데이터 분할·평가 지표 | [규칙과 데이터](docs/submission/RULES_AND_DATA_KO.md) |
| 모델 비교·태그 CCU EDA·PUBG 관측 사례 | [실험 결과](docs/submission/RESULTS_KO.md) |
| 구현·실제 실행·운영 반영 여부 | [구현 상태](docs/submission/IMPLEMENTATION_STATUS_KO.md) |
| 소스 제출·확인·후속 결과 연결 | [제출 및 재현 안내](docs/SUBMISSION_KO.md) |

## 코드 구성

| 경로 | 역할 |
|---|---|
| `src/main/java/com/youtopia` | Spring Boot API, 인증·세션, 관측 조회, 리뷰·시장 인사이트, 챗봇 |
| `frontend` | React·TypeScript 서비스 화면 |
| `tools/collect_steam_review_corpus.py` | 키 없는 Steam 리뷰 수집·수정본·작성일·격리 기록 |
| `tools/prepare_review_file_job.py`, `tools/run_review_analysis_job.py` | 수집 파일 검증, 모델 프로필과 분석 작업 고정, GPU 판독 |
| `tools/summarize_review_issue_activity.py` | KST 작성일별 리뷰 수·Steam 비추천·표현 언급량 집계 |
| `tools/review_db_pipeline.py` | 별도 리뷰 스키마의 전달·수신·게시 경로. 실제 DB 설치는 별도 단계 |
| `gpu-source` | 실제 학습·비교에 사용한 버전별 공개 소스와 지문, 현행 기준 원본 |
| `ml/reviews` | 과거 v1.3.0 실험 구현. 현행 R3 학습 입력을 만드는 진입점으로 사용하지 않음 |
| `src/test`, `frontend/src/**/*.test.*`, `tools/*test*` | 합성 자료를 이용한 회귀·통합 검증 |
| `docs/submission` | 발표 원고, 집계 결과표, 근거 출처와 한계 |
| `deploy/coexist` | 기존 호스트의 릴리스 준비 도구. 소스 제출과 운영 배포는 별도 |

현행 라벨링 기준은 taxonomy v0.6 / 지침 v1.3.2이며, 73개 세부 항목의 긍정·부정을 독립 판독한다. 실험에는 세부 146개 채점과 상위 12분야×2감성인 24개 채점이 있다. 상위 채점으로 바꾼 수치를 모델 재학습의 성능 향상이라고 표현하지 않는다. 과거 모듈의 기준 파일은 기존 실행 지문을 보존하기 위해 그대로 두며, 현행 기준은 [GPU 소스 안내](gpu-source/README_KO.md)에서 확인한다.

## 로컬 확인

웹 앱은 Java 21, Gradle Wrapper 8.14.3, PostgreSQL 16, Redis 7을 사용한다. 프론트엔드는 Node 24 이상, pnpm 12.9.1을 사용한다. 최초 의존성 설치에는 인터넷이 필요하다. 모델 판독 도구는 Python과 별도 모델 환경을 사용하며 웹 JAR에는 모델 가중치를 넣지 않는다.

```bash
# 프론트엔드
cd frontend
pnpm install --frozen-lockfile
pnpm test
pnpm build
cd ..

# 백엔드: 로컬 Docker에 합성 자료 전용 컨테이너 생성 → 검사 → 정리
python3 tools/test_services.py verify

# 리뷰 수집·전달 도구: 실제 Steam/API/운영 DB를 호출하지 않는 회귀 검사
python3 -m unittest discover -s tools -p 'test_*review*.py' -v
python3 -m unittest discover -s tools/tests -p 'test_collect_steam_review_corpus.py' -v
python3 -m unittest discover -s tools -p 'test_start_pubg_review_preparation.py' -v
```

전체 환경·브라우저 검증은 [테스트 안내](docs/testing.md), 현재 분석기의 실행 순서는 [파일 분석 안내](tools/REVIEW_FILE_ANALYZER_KO.md), DB 연결 설계는 [작성일 집계·DB·GPU 전달](docs/REVIEW_DATE_PIPELINE_KO.md)을 따른다. 과거 백엔드의 상세 API·설정 설명은 [백엔드 참고 문서](docs/BACKEND_REFERENCE_EN.md)에 보존했다.

자료가 없는 페이지는 [빈 데이터 표시 기준](docs/EMPTY_DATA_BEHAVIOR_KO.md)에 따라 정상적으로 열리고 해당 영역에 없음을 표시한다. 실제 관측 0과 원천 미연결·조회 오류는 구분하며, 자료가 없는 상태에서 상세 조회나 유료 챗봇 요청을 자동 실행하지 않는다.

내부 이름과 구조를 정리할 때는 [클린코드 기준](docs/CLEAN_CODE_KO.md)을 따른다. 언어별 명명 관례를 지키면서 짧고 분명한 이름을 사용하고, 외부 계약과 보존된 학습 코드의 해시는 유지한다.

실제 서비스 실행에는 원천 DB의 조회 뷰·최소 권한 계정·Redis·게시 스냅샷과 별도 설정이 필요하다. 웹 앱은 시작할 때 운영 스키마를 만들거나 자동 이관하지 않는다. 단순히 bootRun이 시작됐다는 사실만으로 운영 자료·모델·챗봇이 연결되지는 않는다. 유료 답변은 서버의 키·관리자 세션·기능 설정·예산이 준비된 경우에만 호출한다.

실제 리뷰·정답·검수 이력·모델 가중치·DB 덤프·환경파일·키는 Git과 제출 ZIP에 포함하지 않는다. 원시 자료를 외부에서 준비하는 이유와 필요한 형식은 [제출 안내](docs/SUBMISSION_KO.md)에 정리한다. 비어 있는 자료를 샘플 값으로 대체해 실제 분석으로 표시하지 않는다.
