# 외부 모델·자료의 출처

이 Git 소스에는 모델 가중치와 실제 학습·검증·시험 자료를 넣지 않았다. 고정 출처·revision·다운로드 파일 해시를 코드와 [EXTERNAL_ASSETS.json](EXTERNAL_ASSETS.json)에 기록했다. 출처를 명시한 사실은 외부 자료를 자체 구축한 정답으로 바꾼다는 뜻이 아니다.

| 대상 | 고정 출처 | 저장된 라이선스 근거 |
|---|---|---|
| Qwen3-4B-Instruct-2507 | [Hugging Face](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507), `cdbee75f…` | 모델 메타데이터의 Apache-2.0 |
| SteamGauge game-review-reader | [모델](https://huggingface.co/Aureliolo/game-review-reader) · [코드](https://github.com/Aureliolo/steamgauge), `c50298ec…` | 모델 카드·README의 Apache-2.0. 기반 multilingual-e5-large-instruct는 README에 MIT로 표기 |
| KcELECTRA-base | [Hugging Face](https://huggingface.co/beomi/KcELECTRA-base), `4cf9eb1d…` | 이 작업공간에 라이선스 원문 증거가 없어 미확인으로 남김 |
| KLUE-NLI | [KLUE](https://github.com/KLUE-benchmark/KLUE), `3efd9870…` | 저장된 원본 README의 CC-BY-SA-4.0 |
| Steam 감성 보조자료 | [bab2min/corpus](https://github.com/bab2min/corpus/tree/master/sentiment), `62f3097b…` | 저장된 원본 README의 Public Domain |

Qwen·SteamGauge의 파일별 SHA256과 Git blob은 [모델 취득 명세](YOUTOPIA_Review_Experiments_20261201/tools/review_open_models_manifest.json)에 있다. KcELECTRA는 [assets.py](YOUTOPIA_Review_Experiments_20261201/ml/reviews/assets.py), 보조자료는 [auxiliary_data.py](YOUTOPIA_Review_Experiments_20261201/ml/reviews/auxiliary_data.py)의 고정 URL·커밋·파일 해시를 따른다. 별도 자산을 확보할 때는 고정 버전의 원문 라이선스와 사용 조건도 함께 보관한다.

SteamGauge 제작자가 공개한 자체 성능은 자체 평가 데이터 기준이다. 이 프로젝트의 검증99건 결과와 동일한 성능으로 소개하지 않는다. 공개 Steam 보조자료에 게임 식별자가 없는 경우 모든 보조 학습과 게임별 검증의 독립성을 증명했다고 주장하지 않는다.
