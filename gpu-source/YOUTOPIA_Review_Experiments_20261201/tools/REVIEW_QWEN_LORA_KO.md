# Qwen 원본과 사람 검수 데이터 학습 비교

원본 `Qwen/Qwen3-4B-Instruct-2507` guided 검증99 결과를 먼저 봉인한다. 이후 **사람 검수 데이터 중 기존 train794만** QLoRA로 학습한다. 검증99는 체크포인트 선택·비교에만 쓰고 최종 시험99는 열지 않는다. AI 라벨 자료는 이번 초기 비교에 자동으로 섞지 않는다. 원본 모델과 이전 KcELECTRA·API 결과를 덮어쓰지 않는다.

학습과 평가에 기존 `openai_prompt` 지시문 및 동일 원문을 쓴다. 세부146라벨 판독을 유지하고 최종 채점은 상위12분야×긍부정24개를 함께 계산한다. OpenAI·Gemini API나 키를 사용하지 않으며 공개 가중치를 로컬에서 읽는다.

## 단계

새 학습 실행 환경의 Python으로 실행한다. 학습 runtime에는 PEFT·Accelerate·bitsandbytes가 필요하며 기존 학습 가상환경을 업그레이드하지 않는다.

```bash
python tools/run_review_qwen_lora.py --stage prepare
python tools/run_review_qwen_lora.py --stage check
python tools/run_review_qwen_lora.py --stage smoke
python tools/run_review_qwen_lora.py --stage train
python tools/run_review_qwen_lora.py --stage evaluate
```

기본 원본 결과는 `/data/youtopia-private/run-qwen3-4b-validation-20261201`, 새 결과는 `/data/youtopia-private/run-qwen3-4b-lora-human-20261201`다. 경로는 `--baseline`·`--out`으로 지정한다. `prepare --epochs 1`이 기본이며 새 실행에서 명시하면 최대3회까지 지원한다. 이미 시도한 단계는 자동으로 덮어쓰거나 재개하지 않는다.

`smoke`는 학습 중 가장 긴 리뷰와 가장 짧은 리뷰를 전체 문맥으로 읽고 실제 adapter optimizer step을 실행한다. 손실·기울기·LoRA B 파라미터 변경·메모리·시간을 확인하며 가중치를 저장하지 않는다. 본 학습은 원본 기반 모델과 seed로 다시 시작한다. 전체794건 소요시간은 실제 처리 토큰을 기준으로 거칠게 추정하며 다운로드·저장·검증 시간은 제외한다.

## 메모리와 시간

학습은 NF4 4비트 기반 가중치, BF16 autocast 계산, FP32 cross entropy, rank8 LoRA, gradient checkpointing, microbatch1과 리뷰8건 기울기 누적으로 실행한다. 전체 미세조정이 아니라 저용량 adapter 학습이다. CUDA13.2 PyTorch 환경에서 bitsandbytes CUDA13.0 바이너리를 명시적으로 사용하며, GPU 작은 실행이 성공하기 전에는 호환성을 주장하지 않는다. 임의 BF16 학습으로 자동 전환하지 않는다.

긴 지시문 전체에 대한 어휘 logits를 만들면 메모리가 커지므로, 전체 지시문·본문의 attention은 유지하면서 답변 토큰 직전부터의 logits만 계산한다. 손실은 assistant JSON 답변에만 적용하고 지시문·본문·padding은 `-100`으로 마스킹한다. 리뷰 본문을 자르거나 같은 정답을 여러 문장에 복제하지 않는다. 입력16,384·전체20,480토큰을 넘으면 명시적인 실패다.

기존 프롬프트가 길어 L4에서 학습이 여러 시간 걸릴 수 있다. 가장 긴 학습 사례의 실제 연산과 메모리를 먼저 확인해야 하며, 준비 코드만으로 새벽 내 완료나 정확도 향상을 보장하지 않는다.

## 결과

epoch별 adapter는 `training/epoch-N/adapter_model.safetensors`에, loss와 optimizer step은 `training/history.json`에 저장한다. pickle optimizer state와 중간 재개 파일은 만들지 않는다. `evaluate`는 **BF16 원본 기반 모델에 adapter를 붙여** 기존 원본 BF16 검증과 동일한 greedy 생성 설정으로 판독한다. 학습의4비트 연산과 평가의 BF16 연산은 구분해 기록한다.

최종 결과는 `evaluation/report.json`, `validation_predictions.jsonl`, `READY.json`이다. 한 건의 실패도 빈 평가 목록으로 바꾸지 않는다. 실패·coverage를 남기고 기존 조건과 모든 조건이 성공한 동일 리뷰 교집합으로 재채점한다. 여러 epoch일 경우 coverage, 상위24 Micro F1, Macro F1, 먼저 실행한 epoch 순으로 선택한다. 검증99는 개발에 반복 사용한 자료이므로 최종 시험 성능이나 통계적 유의성으로 설명하지 않는다.
