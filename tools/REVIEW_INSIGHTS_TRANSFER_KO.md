> 과거 pair 직접 수집·파일 게시 경로의 기록이다. 2026-12-01 신규 수집에는 [현재 수집기](REVIEW_CORPUS_COLLECTION_KO.md)와 [파일 분석 작업](REVIEW_FILE_ANALYZER_KO.md)을 우선한다. 기존 Steam store appreviews 경로는 변경되었으며 이 문서의 과거 직접 수집 예시를 현재 동작 검증으로 해석하지 않는다.

# GPU 리뷰 추론 결과를 서비스 서버로 전달하기

이 도구는 기존에 저장한 모델로 새 Steam 리뷰를 **추론**하고, 파일 저장소를 통해 Spring 서비스에 전달한다. 기존 수집 DB·학습 데이터·분할·모델 가중치를 바꾸지 않는다. 제출용 첫 연결은 PostgreSQL 결과 저장이 아니라 private immutable JSON snapshot 저장소다. 해시 검증은 전달 중 파일 변경을 검사하며, 예측의 정확성이나 원문의 대표성을 보증하지 않는다.

`docs/review-insights-contract-20261130.md`의 snapshot·index 계약을 따른다. 스냅샷은 실험 단계 모델의 예측이므로 `qualityStatus=EXPERIMENTAL`, 수집 범위는 항상 `coverage=PARTIAL`이다. 빈 모델 예측은 `NO_ASPECT_PREDICTED`이며, 사람이 검수한 내용 없음·정답이 아니다. 추론 실패는 `FAILED`로 별도 보존한다.

## GPU 서버에서 내보내기

GPU 서버에는 이 문서와 `export_review_insights.py`, `publish_review_insights.py`를 같은 폴더에 둔다. exporter가 publisher의 파일 형식 검증 함수를 사용하므로 두 Python 파일이 모두 필요하다. 기존 `/data/youtopia-venv`의 PyTorch·Transformers·safetensors·NumPy를 사용한다.

`--model-run`은 완성된 모델 실행 폴더다. V1 pair, V2 silver pair, cap5 precision pair 세 종류를 지원한다. TF-IDF·TextCNN·frozen·기존 R3 full 분류기는 이 도구의 pair 구조와 달라 지원하지 않는다. 아직 학습이 끝나지 않은 cap5 경로를 지정하면 검증 단계에서 중단된다. 도구가 더 좋은 모델을 자동 선택하지 않는다.

`--pair-tools`는 해당 실행에서 사용한 `review_label_pair_model.py`가 있는 폴더다. 아래 V1 예시는 기존 LabelPair 전달 묶음의 경로를 사용한다. 다른 실험은 실제 사용한 도구 경로를 지정한다. 모델의 `run.json`에 기록된 원래 ML core 코드 경로와 코드 지문을 확인하며, 저장된 tokenizer·encoder config·safetensors·분류 설명·threshold·constant mask를 그대로 사용한다. 학습·검증·최종 시험 원문을 열지 않는다. 추론 입력은 리뷰 원문뿐이며 Steam 추천값·플레이타임을 감성 정답으로 사용하지 않는다.

다른 경로에서 재현할 때는 `--runtime-code /실제/경로/YOUTOPIA_Review_Auxiliary_20261129`를 추가한다. 경로만 바꾸며 저장된 코드 지문과 정확히 같은 ML core만 허용한다. `run.json`·보고서·가중치는 수정하지 않는다. 이 옵션을 생략하면 기존 GPU 경로를 계속 사용한다. 제출 묶음의 `gpu-source`에는 원본 Auxiliary·LabelPair 공개 코드를 포함하며, 실제 리뷰·정답·가중치는 포함하지 않는다. 필요한 코드와 해시는 [소스 고정 시연 안내](../docs/SOURCE_FROZEN_DEMO_KO.md)를 따른다.

다음 명령의 모델·도구·출력 경로는 해당 서버의 실제 경로에 맞춘다. 게임 ID는 시연 대상으로 직접 선택한다. 이 예시가 특정 게임의 수집·분석 완료를 뜻하지 않는다.

```bash
/data/youtopia-venv/bin/python -B /data/youtopia-service-tools/export_review_insights.py \
  --model-run /data/youtopia-private/run-r3-label-pair-mem1-20261129 \
  --pair-tools /data/youtopia-upload/YOUTOPIA_Review_LabelPair_20261129 \
  --app-ids 570 730 \
  --days 30 --per-game-limit 100 --total-limit 200 \
  --device cuda \
  --out /data/youtopia-private/review-insights-export-20261130-01
```

이 명령을 사용자가 실행하면 공개 Steam appdetails와 한국어 리뷰 API를 읽는다. API 키·Steam 로그인은 사용하지 않는다. HTTP timeout은 10초, 요청 간격은 최소 1초이며 자동 재시도는 없다. 최대 10개 게임, 게임당 5페이지·200건, 전체 500건으로 제한한다. 기본은 게임당 100건·전체 500건이다. 게임명과 공식 장르는 실제 appdetails 응답에서 가져오며, 장르가 없으면 빈 배열로 남긴다. Steam 태그를 공식 장르로 바꾸지 않는다.

기간은 실행 시작 UTC 기준 `[30일 전, 실행 시작)`의 **작성일** 범위다. 수정 시각·추천 여부·작성 당시/수집 당시 플레이타임은 각각 보존한다. 일부 플레이타임이 없으면 null이다. 같은 리뷰 ID를 두 번 집계하지 않는다. Steam 작성자 ID는 결과에서 제외한다. 이 제한 표본은 게임 전체 리뷰나 전체 이용자를 대표하지 않는다.

기존 학습 잠금 `/data/youtopia-private/review-training.lock`을 사용한다. 학습이나 다른 추론이 잠금을 보유하면 시작하지 않는다. 모델을 다시 학습하거나 CPU 모드로 몰래 바꾸지 않는다. CPU로 확인하려면 `--device cpu`를 명시하며, 처리 속도나 서버 요금 절감 효과는 별도 측정해야 한다.

## 이미 수집한 JSONL 원문을 사용할 때

새 API 수집 없이 `--input-jsonl PRIVATE_FILE`을 사용할 수 있다. 한 줄에 리뷰 한 건을 넣으며 다음 필드를 정확히 사용한다. 실제 리뷰·키를 Git에 추가하지 않는다. 학습 export의 `train.jsonl`, `validation.jsonl`, `test.jsonl`을 입력으로 재사용하지 않는다.

```json
{"appId":570,"gameName":"실제 출처의 게임명","genres":[],"language":"korean","reviewId":"실제 추천 리뷰 ID","text":"변형하지 않은 원문","createdAt":"2026-11-29T01:00:00Z","updatedAt":"2026-11-29T01:00:00Z","votedUp":true,"playtimeAtReviewMinutes":null,"playtimeTotalMinutes":130,"collectedAt":"2026-11-30T01:00:00Z"}
```

이 예시는 구조 설명이며 그대로 게시할 자료가 아니다. `genres`에 값을 넣는 경우 실제 공식 장르의 `id/name`만 넣는다. 작성자 ID·개인 정보·라벨·점수 필드를 추가하면 거절한다. 원문을 자르거나 정규화하지 않으며 50,000 codepoint를 넘으면 중단한다.

JSONL 모드의 기본 기간 끝은 입력 행 중 가장 이른 `collectedAt`이다. 필요하면 `--as-of 2026-11-30T01:00:00Z`로 UTC 끝을 명시한다. 미래의 기간 끝은 거절하며, 실제 수집·파일 생성 시각을 미래로 바꾸어 맞추지 않는다. 선택한 기간의 끝은 모든 행의 수집 시각보다 늦을 수 없고 리뷰 작성일은 범위 안에 있어야 한다. 자료 제공 모드는 `source.selection=PROVIDED_KOREAN_LIMITED`로 표시해 방금 API에서 수집한 자료와 구별한다.

```bash
/data/youtopia-venv/bin/python -B /data/youtopia-service-tools/export_review_insights.py \
  --model-run /data/youtopia-private/run-r3-label-pair-mem1-20261129 \
  --pair-tools /data/youtopia-upload/YOUTOPIA_Review_LabelPair_20261129 \
  --input-jsonl /data/youtopia-private/service-review-input.jsonl \
  --days 30 --device cuda \
  --out /data/youtopia-private/review-insights-export-20261130-02
```

## 서비스 서버에서 게시하기

완성된 출력 폴더에는 `transfer-manifest.json`, 게임별 `<UUID>.json`, `<UUID>.sha256`만 들어간다. 이 private 폴더를 서비스 서버의 임시 업로드 경로로 전송한다. 원문이 포함되므로 공개 웹 디렉터리나 Git 저장소에 두지 않는다. 네트워크 전송은 운영자가 SSH/SCP 등 이미 사용하는 인증 경로로 수행하며 도구가 메인 서버 주소·계정·키를 추측하지 않는다.

서비스 서버에서 다음을 실행한다. destination은 Spring의 `YOUTOPIA_INSIGHTS_DIRECTORY` 또는 `youtopia.insights.directory`와 같은 실제 경로다. Python 표준 라이브러리만 필요하며 GPU·모델·LLM 키·DB 접속은 필요 없다.

```bash
python3 -B /srv/youtopia/transfer-tools/publish_review_insights.py \
  --source /srv/youtopia/private-upload/review-insights-export-20261130-01 \
  --destination /srv/youtopia/private/review-insights \
  --taxonomy /srv/youtopia/source/ml/reviews/taxonomy.json
```

manifest의 146개 라벨, snapshot UUID·app ID·SHA·원문 해시·기간·작성/수정/수집 시각·상태·메타데이터를 먼저 검증한다. publisher는 기존 snapshot을 덮어쓰지 않고 `current.json`만 잠금 아래 원자적으로 교체한다. 이전 snapshot은 남겨 두므로 진행 중인 챗봇 요청의 snapshot ID가 유지된다. 동일 자료를 다시 게시하면 `UNCHANGED`로 끝난다. 충돌·손상·심볼릭 링크·잘못된 상태를 0건으로 바꾸지 않는다.

최신 공개 여부는 게임별 관측 종료 시각 `window.to`를 먼저 비교한다. 오래된 자료는 파일만 보관하고 공개 포인터를 되돌리지 않는다. 관측 범위·모델·출처 정책이 같은 경우에만 실제 수집 시각으로 순서를 판단한다. 생성 시각이나 새 UUID만으로 승격하지 않는다. 같은 관측 범위에서 모델·임계값이 달라지거나 동률 자료의 내용이 다르면 명시적 충돌로 게시 전 중단한다. 모델 품질 우위를 자동 판정하는 규칙은 아니다.

`ARCHIVED`는 과거 또는 동등한 자료를 보관했고 공개 포인터는 유지했다는 뜻이다. `UNCHANGED`는 이미 보관된 동일 자료의 재전송 등으로 바뀐 파일·포인터가 없다는 뜻이다. 응답의 `promotedSnapshots`, `staleSnapshots`, `equivalentSnapshots`, `orderingPolicy`로 게임별 처리 결과를 확인한다. 새 자료와 과거 자료가 함께 들어오면 게임별로 판단하고 공개 index는 한 번 원자적으로 교체한다.

현재 Java 서비스와 exporter/publisher는 같은 146개 출력 순서의 schema SHA `fd57280d3da50cb5c4c1ea4b8ff1e8308db7f404311696ba58cbd4d9ce3f562c`를 고정한다. 다른 순서나 분류 체계를 맞추려고 라벨·모델 출력을 재배열하지 않는다. 불일치하면 게시하지 않고 별도 버전 이관이 필요하다.

index 교체 전에 실패하면 기존 포인터를 유지한다. `PUBLISHED_DURABILITY_UNCONFIRMED`는 index 교체는 끝났지만 이후 디렉터리 fsync가 실패한 상태다. 이 경우 새 포인터가 보인다는 사실과 재부팅 후 영속성이 미확인이라는 사실을 함께 확인해야 한다. 기존 포인터가 그대로라는 뜻으로 처리하거나 자동으로 새 snapshot을 반복 생성하지 않는다.

파일 권한은 0600, 새 디렉터리는 0700이다. Spring이 읽을 수 있는 동일 서비스 계정으로 publisher를 실행하거나 운영자가 최소 권한을 별도 설정해야 한다. 도구가 임의 chown이나 전체 공개 권한을 부여하지 않는다. 운영 설정·재시작·배포 완료는 별도 확인한다.

## 검증 범위

```bash
python3 -B -m unittest tools.test_review_insights_transfer -v
```

표준 Python으로 fake HTTP·전달 검증·게시·재실행·장애 시 포인터 보존을 검사한다. 실제 tiny CPU safetensors 로딩과 추론 검증에는 문서화된 모델 테스트 가상환경과 별도로 보존된 학습 구현이 필요하며, 없으면 해당 테스트는 명시적으로 skip한다. 여기의 합성 테스트 성공은 실제 Steam 응답·GPU 추론·운영 게시·실제 모델 정확도 확인과 구별한다. 이 작업 환경에서는 실제 네트워크 수집이나 유료 API 호출을 실행하지 않는다.
