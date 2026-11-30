# GPU 모델·학습 소스 안내

이 폴더는 최종 제출 소스에서 리뷰 분석기의 분류 기준과 학습·비교 코드를 함께 확인하기 위한 경로다. 실제 리뷰·정답·가중치·API 키·운영 설정은 포함하지 않는다. 새 모델의 학습 완료, 성능 확정, 서비스 배포 완료는 코드 포함 여부와 별도로 확인한다.

| 경로 | 역할 |
|---|---|
| [canonical-reference-v1.3.2](canonical-reference-v1.3.2/README_KO.md) | 현행 분류73개·상위12개, 라벨 지침·교육 효과 제외·분할 정책 |
| [YOUTOPIA_Review_Experiments_20261201](YOUTOPIA_Review_Experiments_20261201/README_KO.md) | R3, 보조 학습, pair, AI silver, cap5, API 비교, 공개 Qwen·SteamGauge, QLoRA, 부모24 채점의 공개 소스·합성 테스트 |
| [EXTERNAL_ASSETS.json](EXTERNAL_ASSETS.json) | 별도 취득하는 모델·자료의 고정 revision·라이선스 근거·파일 해시 명세 위치 |
| [THIRD_PARTY_ASSETS_KO.md](THIRD_PARTY_ASSETS_KO.md) | 외부 자료 출처와 사용 조건 확인 상태 |
| `YOUTOPIA_Review_Auxiliary_20261129` | 이전 pair 실행의 저장된 코드 지문을 유지하는 원본 공개 런타임 |
| `YOUTOPIA_Review_LabelPair_20261129` | 이전 pair 실행의 원본 도구 |

상위 부모 채점은 추론 결과를12개 분야×긍정·부정으로 묶어 비교한다. 원래 세부146출력을 임의 변경하거나 모델의 실제 개선으로 표현하지 않는다. 최근 실행·수치·제한은 [발표 근거](../docs/submission/)를 기준으로 확인한다.

## 소스 보존 확인

프로젝트 루트에서 다음 검사는 실제 데이터·모델을 읽거나 실행하지 않는다.

```bash
python3 -B gpu-source/verify_source_inventory.py
```

`SUBMISSION_MANIFEST.json`은 이 폴더의 공개 파일 전체를, 통합 실험 폴더의 `SOURCE_INVENTORY.json`은 원본 전달 ZIP별 공개 파일의 SHA256 대응을 기록한다. 원래 Silver/API ZIP에 있던 실제 `private_inputs/`는 제외했다. 원본 학습·추론 실행 파일은 수정하지 않고, 버전별 설명·전달 시점의 검증 기록은 `historical-delivery/`로 구분했다.

## 이전 pair 모델과의 호환

| 원본 전달 묶음 | ZIP SHA256 |
|---|---|
| `YOUTOPIA_Review_Auxiliary_20261129.zip` | `a0d39a1dcf21f68a99f249ff78a7f497e9b9ad51dd594ac46be614d3befe5a07` |
| `YOUTOPIA_Review_LabelPair_20261129.zip` | `11e63fda949195fb62908a011b67cf6447f89c1550d3b6ee86449bc5d11b6f40` |

두 보존 폴더의 `SHA256SUMS`는 원본 내부 파일을 검증한다. Auxiliary ML core 지문은 `c74151703f4763125df53fb096db5025ddde6da8d980409370752c17425307ca`, `review_label_pair_model.py`의 SHA256은 `a369da63a2fc5d4c74708b51fbdecc9a1d44fe09de7015bf57cd40679c4a0856`이다. 모델 해석에 사용하는 파일 지문을 현재 코드에 맞춘다는 이유로 다시 작성하지 않는다.

서비스의 이전 `tools/export_review_insights.py` 경로는 다음처럼 보존 폴더를 가리킨다. 실제 해제 위치에 맞게 경로의 앞부분만 바꾼다.

```text
--runtime-code /실제/제출소스/gpu-source/YOUTOPIA_Review_Auxiliary_20261129
--pair-tools /실제/제출소스/gpu-source/YOUTOPIA_Review_LabelPair_20261129
```

별도 모델 실행 폴더에는 최소 `run.json`, `RUN_SHA256.json`, `model/READY.json`, `report.json`, `descriptions.json`, `model.safetensors`, `tokenizer/`, `encoder_config/`가 필요하다. 학습·검증·시험 정답은 서비스 추론에 필요하지 않다. 상세 계약은 [전달 도구 안내](../tools/REVIEW_INSIGHTS_TRANSFER_KO.md)를 따른다.

메인 서비스의 챗봇은 게시된 스냅샷을 읽는다. 메인 서버에서 학습기를 실행하거나 학습 정답을 LLM에 전달하는 구조가 아니다. DB·RAG 연결의 구현과 실제 서버 적용 상태는 [제출 안내](../docs/REVIEW_INSIGHTS_DELIVERY_KO.md) 및 발표 근거의 상태표를 함께 확인한다.
