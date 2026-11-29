# 기존 학습 모델의 추론 코드를 보존한 부록

이 폴더는 GPU에서 이미 학습한 pair 모델을 재현하기 위한 공개 소스다. 서비스의 `ml/` 코드를 덮어쓰거나 다른 개발 브랜치를 병합한 결과가 아니다. 아래 전달 묶음을 파일 내용 변경 없이 풀어 보존했다. 전체 제출 소스의 Git 커밋과 봉인 검증에 함께 포함한다.

| 원본 묶음 | ZIP SHA256 |
|---|---|
| `YOUTOPIA_Review_Auxiliary_20261129.zip` | `a0d39a1dcf21f68a99f249ff78a7f497e9b9ad51dd594ac46be614d3befe5a07` |
| `YOUTOPIA_Review_LabelPair_20261129.zip` | `11e63fda949195fb62908a011b67cf6447f89c1550d3b6ee86449bc5d11b6f40` |

각 폴더의 `SHA256SUMS`는 원본 내부 파일을 확인한다. Auxiliary의 저장 모델용 ML core 지문은 `c74151703f4763125df53fb096db5025ddde6da8d980409370752c17425307ca`, `review_label_pair_model.py`의 SHA256은 `a369da63a2fc5d4c74708b51fbdecc9a1d44fe09de7015bf57cd40679c4a0856`이다. 다른 코드로 기존 모델을 해석하도록 지문을 다시 작성하지 않는다.

새 위치에서 추론하려면 서비스의 `tools/export_review_insights.py`에 다음 두 경로를 지정한다. 절대 경로의 앞부분만 실제 해제 위치에 맞춘다.

```text
--runtime-code /실제/제출소스/gpu-source/YOUTOPIA_Review_Auxiliary_20261129
--pair-tools /실제/제출소스/gpu-source/YOUTOPIA_Review_LabelPair_20261129
```

exporter는 저장된 실행의 코드 지문과 일치하는지 확인한다. 기존 `run.json`과 보고서는 수정하지 않는다. `python -B`로 실행하고 원문·출력·학습 잠금·모델 파일은 제출 소스 밖의 실제 경로를 지정한다. 상세 실행 계약은 [전달 도구 안내](../tools/REVIEW_INSIGHTS_TRANSFER_KO.md)를 따른다.

실제 모델 실행 폴더는 별도 자산이다. 최소 `run.json`, `RUN_SHA256.json`, `model/READY.json`, `report.json`, `descriptions.json`, `model.safetensors`, `tokenizer/`, `encoder_config/`가 필요하다. 학습·검증·시험 정답은 서비스 추론에 필요하지 않다. 이 부록에는 실제 리뷰, 정답, 가중치와 비공개 오류 목록을 포함하지 않았다.

메인 서버의 RAG 챗봇은 게시된 원문 스냅샷을 읽으므로 GPU·Python·이 부록을 실행할 필요가 없다. 부록 안의 과거 학습 문서와 검증 기록은 해당 버전의 기록이며, 현재 서비스의 검증·배포 상태는 [제출본 안내](../docs/REVIEW_INSIGHTS_DELIVERY_KO.md)를 기준으로 확인한다.
