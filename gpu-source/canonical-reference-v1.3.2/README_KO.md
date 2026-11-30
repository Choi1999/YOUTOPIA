# 현재 분류·라벨 기준

R3 및 이후 실험이 참조한 taxonomy v0.6 / guideline v1.3.2의 공개 기준이다. 실제 리뷰·라벨·승인 기록은 포함하지 않는다. [SOURCE.json](SOURCE.json)에 고정한 출처 커밋과 파일 SHA256을 확인할 수 있다.

- [taxonomy.json](taxonomy.json): 12개 상위 분야와 73개 세부 항목. 각 항목의 긍정·부정은 독립 출력이며 복합은 파생 표시다.
- [GUIDELINES_v1.3.2_KO.md](GUIDELINES_v1.3.2_KO.md): 평가 대상, 근거 구간, 범위, 감성, 내용 없음·제외·보류 판정.
- [education_effect_exclusion_v1.json](education_effect_exclusion_v1.json): 현실의 교육 효과는 범위 밖이며 게임 내부 학습 안내는 유지한다.
- [training_role_policy_v1.json](training_role_policy_v1.json): 파일럿 출처와 실제 모델 학습·검증·시험 노출 이력을 구분한다.

서비스 루트 `ml/reviews/labeling/`는 과거 v1.3.0 코드의 지문을 보존한 경로다. 이를 현행 R3 분할에 적용해 파일럿 전체를 다시 제외하지 않는다. R3는 원본1,000건 중 보류7건·메타 참조1건을 제외한992건이며, 학습794·검증99·최종시험99로 고정했다. 문서를 업데이트했다고 기존 미검수 의견이 인간 정답으로 승격되는 것은 아니다.

일부 지침에 남아 있는 번호별 사례 설명은 기준의 과거 이력이다. 모델용 항목 설명에서는 번호별 완전 문장을 제외하며, 원문·정답 자체를 프롬프트 예시로 전달하지 않는다. 구체 동작은 각 버전의 description-view 함수와 저장된 해시를 따른다.
