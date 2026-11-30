"""Separate human-only QLoRA experiment; no provider calls or final-test stage."""
import argparse
from datetime import datetime, timezone
import gc
import hashlib
import importlib.metadata
import importlib.util
import math
import os
from pathlib import Path
import random
import re
import sys
import time

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('qwen_lora_baseline', HERE / 'run_review_qwen_validation.py')
q = importlib.util.module_from_spec(spec); spec.loader.exec_module(q)
s = q.s
SCHEMA = 'review-qwen-lora-human-v1'
CONDITION = 'qwen3_4b_lora_human'
DEFAULT_BASELINE = '/data/youtopia-private/run-qwen3-4b-validation-20261201'
DEFAULT_OUTPUT = '/data/youtopia-private/run-qwen3-4b-lora-human-20261201'
PROFILE = {'version': 'qwen-human-qlora-v1', 'seed': 42, 'epochs': 1,
           'micro_batch_size': 1, 'gradient_accumulation_reviews': 8,
           'learning_rate': 0.0001, 'weight_decay': 0.01, 'max_grad_norm': 1.,
           'lora_r': 8, 'lora_alpha': 16, 'lora_dropout': 0.05,
           'target_modules': ['q_proj', 'k_proj', 'v_proj', 'o_proj'],
           'quantization': 'nf4-double-quant', 'compute_dtype': 'bfloat16',
           'mixed_precision': 'torch.autocast cuda bfloat16; float32 cross entropy',
           'gradient_checkpointing_use_reentrant': False,
           'max_input_tokens': 16384, 'max_sequence_tokens': 20480,
           'loss': 'assistant JSON tokens only; causal suffix logits; complete review',
           'evaluation_dtype': 'bfloat16 original base plus adapter',
           'checkpoint_selection': ['coverage', 'parent_micro_f1', 'parent_macro_f1', 'earlier_epoch'],
           'human_only': True, 'ai_silver_used': False, 'optimizer_resume_supported': False}


def emit(value):
    print(s.canonical(value), flush=True)


def seal(root):
    root = Path(root)
    q.write(root / 'READY.json', {'schema': SCHEMA, 'files': {
        str(p.relative_to(root)): q.file_hash(p) for p in sorted(root.rglob('*'))
        if p.is_file() and p.name != 'READY.json'}})


def sealed(root, member):
    root = Path(root)
    ready = q.read(root / 'READY.json')
    if ready.get('schema') != SCHEMA:
        raise ValueError('QLORA_SEAL_SCHEMA_CHANGED')
    return q._member(root, member, ready)


def code_identity():
    return {p.name: q.file_hash(p) for p in (Path(__file__), Path(q.__file__), Path(s.__file__),
                                           HERE / 'review_open_training_data.py')}


def baseline_inputs(root, verify_weights=True):
    root = Path(root).absolute()
    config = q.check(root, verify_weights=verify_weights)
    if config.get('condition') != 'qwen3_4b_prompt' or config.get('source_api_condition') != 'openai_prompt':
        raise ValueError('SAME_GUIDED_QWEN_BASELINE_REQUIRED')
    report = s.parse(q._member(root / 'run', 'report.json', q.read(root / 'run/READY.json')).decode())
    predictions = [s.parse(x) for x in q._member(root / 'run', 'validation_predictions.jsonl',
                   q.read(root / 'run/READY.json')).decode().splitlines() if x.strip()]
    if (report.get('schema') != q.SCHEMA or report.get('stage') != 'run'
            or report.get('run_sha256') != q.file_hash(root / 'run.json')
            or report.get('planned_reviews') != 99 or len(predictions) != 99
            or report.get('identities') != config.get('identities')
            or report.get('condition') != config['condition'] or report.get('generation') != config['generation']
            or report.get('synthetic') is not config['synthetic']
            or (config['synthetic'] is False and (report.get('mocked_engine') is not False
                 or report.get('gpu_inference_executed') is not True))
            or report.get('final_test_opened') is not False):
        raise ValueError('SEALED_BASELINE_99_REQUIRED_BEFORE_TRAINING')
    rows = q.read(root / 'inputs/validation.json')
    if [(x['key'], x['text_sha256'], x['gold']) for x in rows] != [
            (x['key'], x['text_sha256'], x['gold']) for x in predictions]:
        raise ValueError('BASELINE_PREDICTION_IDENTITY_CHANGED')
    return config, rows, q.read(root / 'inputs/prompt.json'), q.read(root / 'inputs/parent_mapping.json'), {
        'root': str(root), 'condition': 'qwen3_4b_prompt', 'run_sha256': q.file_hash(root / 'run.json'),
        'result_ready_sha256': q.file_hash(root / 'run/READY.json')}


def training_data(dataset, validation, mapping, **options):
    spec = importlib.util.spec_from_file_location('qwen_human_training_data', HERE / 'review_open_training_data.py')
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module.load_human_training(dataset, validation, mapping, **options)


def prepare(baseline, output, epochs=1, **source_options):
    output = Path(output).absolute()
    if (output.exists() or output.is_symlink() or output.is_relative_to(HERE.parent)
            or any(p.is_symlink() for p in output.parents)):
        raise ValueError('NEW_PRIVATE_QLORA_RUN_REQUIRED')
    if type(epochs) is not int or not 1 <= epochs <= 3:
        raise ValueError('ONE_TO_THREE_EXPLICIT_EPOCHS_REQUIRED')
    original, validation, prompt, mapping, anchor = baseline_inputs(baseline)
    if original.get('synthetic') is not False and source_options.get('require_real', True):
        raise ValueError('REAL_FROZEN_INPUTS_REQUIRED')
    api = q.read(Path(original['source_api_run']) / 'run.json')
    if any(output.is_relative_to(Path(p).absolute()) for p in (baseline, original['model_path'], api['dataset'])):
        raise ValueError('QLORA_OUTPUT_MUST_NOT_MODIFY_SOURCE_TREES')
    train, identity = training_data(api['dataset'], validation, mapping, **source_options)
    profile = {**PROFILE, 'epochs': epochs}
    config = {'schema': SCHEMA, 'condition': CONDITION, 'created_at': datetime.now(timezone.utc).isoformat(),
              'baseline': anchor, 'model': original['model'], 'model_path': original['model_path'],
              'identities': original['identities'], 'training_input_identity': identity,
              'code_identity': code_identity(), 'profile': profile, 'generation': original['generation'],
              'synthetic': original['synthetic'], 'final_test_opened': False, 'api_requests': 0,
              'training_executed': False, 'source_dataset': api['dataset']}
    output.mkdir(parents=True, mode=0o700); (output / 'inputs').mkdir(mode=0o700)
    for name, value in [('train.json', train), ('validation.json', validation), ('prompt.json', prompt),
                        ('parent_mapping.json', mapping)]:
        q.write(output / 'inputs' / name, value)
    q.write(output / 'run.json', config); seal(output)
    return {'stage': 'prepare', 'status': 'PREPARED', 'train_reviews': len(train), 'validation_reviews': len(validation),
            'epochs': epochs, 'final_test_opened': False, 'training_executed': False, 'api_requests': 0}


def check(output, verify_weights=True):
    output = Path(output).absolute()
    for name in ['run.json', 'inputs/train.json', 'inputs/validation.json', 'inputs/prompt.json', 'inputs/parent_mapping.json']:
        sealed(output, name)
    config = q.read(output / 'run.json')
    expected = {**PROFILE, 'epochs': config.get('profile', {}).get('epochs')}
    if (config.get('schema') != SCHEMA or config.get('condition') != CONDITION
            or config.get('profile') != expected or expected['epochs'] not in (1, 2, 3)
            or config.get('code_identity') != code_identity() or config.get('generation') != q.GENERATION
            or config.get('model') != {'model_id': q.MODEL_ID, 'revision': q.MODEL_REVISION}
            or config.get('api_requests') != 0 or config.get('final_test_opened') is not False):
        raise ValueError('QLORA_RUN_CODE_OR_PROFILE_CHANGED')
    base, validation, prompt, mapping, anchor = baseline_inputs(config['baseline']['root'], verify_weights)
    if (anchor != config['baseline'] or base['identities'] != config['identities']
            or base['model_path'] != config['model_path'] or q.read(output / 'inputs/validation.json') != validation
            or q.read(output / 'inputs/prompt.json') != prompt or q.read(output / 'inputs/parent_mapping.json') != mapping):
        raise ValueError('QLORA_BASELINE_OR_INPUT_CHANGED')
    train, identity = training_data(config['source_dataset'], validation, mapping,
                                   require_real=not config['synthetic'], expected_dataset=config['identities']['dataset_sha256'])
    if identity != config['training_input_identity'] or train != q.read(output / 'inputs/train.json'):
        raise ValueError('HUMAN_TRAINING_INPUT_CHANGED')
    return config, train, validation, prompt, mapping


def supervised_tokens(tokenizer, instructions, row, mapping, profile=PROFILE):
    """Loss only on complete assistant response; never truncate a review."""
    if row.get('split') != 'train':
        raise ValueError('ONLY_TRAIN_ROWS_MAY_RECEIVE_GRADIENTS')
    labels = sorted(s._label_set(row['gold'], set(mapping)))
    messages = q.messages(instructions, row['text'])
    prefix = tokenizer.apply_chat_template(messages, tokenize=True, add_generation_prompt=True)
    full = tokenizer.apply_chat_template(messages + [{'role': 'assistant', 'content': s.canonical({'labels': labels})}],
                                          tokenize=True, add_generation_prompt=False)
    if not prefix or full[:len(prefix)] != prefix or len(full) <= len(prefix):
        raise ValueError('CHAT_TEMPLATE_CAUSAL_PREFIX_MISMATCH')
    if len(prefix) > profile['max_input_tokens'] or len(full) > profile['max_sequence_tokens']:
        raise ValueError('FULL_TRAIN_SEQUENCE_TOO_LONG_NO_TRUNCATION')
    return {'input_ids': full, 'attention_mask': [1] * len(full),
            'labels': [-100] * len(prefix) + full[len(prefix):],
            'prompt_tokens': len(prefix), 'target_tokens': len(full) - len(prefix)}


def collate_one(encoded, pad_to=None, pad_id=0):
    """Single-review batch with explicit pad masking; no cross-review label copies."""
    length = len(encoded['input_ids']); total = max(length, pad_to or length)
    return {key: [encoded[key] + [value] * (total - length)]
            for key, value in [('input_ids', pad_id), ('attention_mask', 0), ('labels', -100)]}


def causal_suffix_loss(model, encoded, torch):
    """Avoid materializing 16k×152k prompt logits; retain complete attention input."""
    batch = collate_one(encoded)
    tensors = {key: torch.tensor(value, dtype=torch.long, device='cuda') for key, value in batch.items()}
    count = encoded['target_tokens']
    logits = model(input_ids=tensors['input_ids'], attention_mask=tensors['attention_mask'],
                   use_cache=False, logits_to_keep=count + 1).logits
    if logits.shape[1] != count + 1:
        raise ValueError('NATIVE_QWEN_CAUSAL_SUFFIX_LOGITS_REQUIRED')
    target = tensors['labels'][0, -count:]
    if (target < 0).any():
        raise ValueError('ASSISTANT_TARGET_MASK_CHANGED')
    return torch.nn.functional.cross_entropy(logits[0, :-1].float(), target)


class QLoRAEngine:
    def __init__(self, model_path, profile):
        if os.environ.setdefault('BNB_CUDA_VERSION', '130') != '130':
            raise ValueError('PINNED_BITSANDBYTES_CUDA130_OVERRIDE_REQUIRED')
        import torch
        from transformers import AutoTokenizer, AutoModelForCausalLM, BitsAndBytesConfig
        from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
        if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
            raise ValueError('BF16_CUDA_REQUIRED')
        self.torch = torch; self.profile = profile
        random.seed(profile['seed']); torch.manual_seed(profile['seed']); torch.cuda.manual_seed_all(profile['seed'])
        self.tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True, trust_remote_code=False)
        quant = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4', bnb_4bit_use_double_quant=True,
                                   bnb_4bit_compute_dtype=torch.bfloat16)
        base = AutoModelForCausalLM.from_pretrained(model_path, local_files_only=True, trust_remote_code=False,
                 use_safetensors=True, quantization_config=quant, torch_dtype=torch.bfloat16,
                 attn_implementation='sdpa', device_map={'': 0})
        if not getattr(base, 'is_loaded_in_4bit', False):
            raise ValueError('EXPLICIT_FOUR_BIT_BASE_REQUIRED')
        base.config.use_cache = False
        base = prepare_model_for_kbit_training(base, use_gradient_checkpointing=True,
                 gradient_checkpointing_kwargs={'use_reentrant': False})
        self.model = get_peft_model(base, LoraConfig(r=profile['lora_r'], lora_alpha=profile['lora_alpha'],
             target_modules=profile['target_modules'], lora_dropout=profile['lora_dropout'], bias='none', task_type='CAUSAL_LM'))
        self.model.train()
        self.attention_projection_dtypes = set()
        for name, module in self.model.named_modules():
            if name.endswith('.q_proj'):
                def observed_dtype(module, inputs, output):
                    if hasattr(output, 'dtype'):
                        self.attention_projection_dtypes.add(str(output.dtype))
                self._projection_hook = module.register_forward_hook(observed_dtype)
                break
        self.parameters = [(name, p) for name, p in self.model.named_parameters() if p.requires_grad]
        if not self.parameters or any('lora_' not in name for name, p in self.parameters):
            raise ValueError('ONLY_LORA_PARAMETERS_MAY_BE_TRAINABLE')
        self.optimizer = torch.optim.AdamW([p for name, p in self.parameters], lr=profile['learning_rate'],
                                          weight_decay=profile['weight_decay'])
        self.optimizer_steps = 0; torch.cuda.reset_peak_memory_stats()

    def encode(self, instructions, row, mapping):
        return supervised_tokens(self.tokenizer, instructions, row, mapping, self.profile)

    def update(self, encodings):
        torch = self.torch; started = time.monotonic(); self.optimizer.zero_grad(set_to_none=True)
        probe_name, first = next(((name, p) for name, p in self.parameters if 'lora_B' in name), self.parameters[0])
        before = first.detach().float().clone()
        loss_sum = 0.
        for encoded in encodings:
            with torch.autocast(device_type='cuda', dtype=torch.bfloat16):
                loss = causal_suffix_loss(self.model, encoded, torch)
            if not torch.isfinite(loss):
                raise ValueError('NONFINITE_QLORA_LOSS')
            loss_sum += float(loss.detach()); (loss / len(encodings)).backward()
        grads = [p.grad for name, p in self.parameters if p.grad is not None]
        finite = bool(grads) and all(torch.isfinite(g).all().item() for g in grads)
        nonzero = any(torch.count_nonzero(g).item() for g in grads)
        if not finite or not nonzero:
            raise ValueError('FINITE_NONZERO_LORA_GRADIENTS_REQUIRED')
        norm = float(torch.nn.utils.clip_grad_norm_([p for name, p in self.parameters], self.profile['max_grad_norm']))
        self.optimizer.step(); self.optimizer_steps += 1; torch.cuda.synchronize()
        changed = not torch.equal(before, first.detach().float())
        return {'reviews': len(encodings), 'loss': loss_sum / len(encodings), 'seconds': time.monotonic() - started,
                'full_sequence_tokens': sum(len(x['input_ids']) for x in encodings),
                'finite_loss_and_gradients': finite, 'adapter_gradient_nonzero': nonzero,
                'adapter_parameters_changed': bool(changed), 'adapter_parameter_probe': probe_name, 'gradient_norm': norm,
                'optimizer_steps': self.optimizer_steps,
                'peak_allocated_gpu_bytes': torch.cuda.max_memory_allocated()}

    def save(self, path):
        self.model.save_pretrained(path, safe_serialization=True)

    def facts(self):
        return {'gpu': self.torch.cuda.get_device_name(0), 'trainable_parameters': sum(p.numel() for name, p in self.parameters),
                'optimizer_steps': self.optimizer_steps, 'quantized_base': True,
                'bitsandbytes_cuda_override': os.environ.get('BNB_CUDA_VERSION'),
                'attention_query_projection_dtypes': sorted(self.attention_projection_dtypes),
                'mixed_precision': self.profile['mixed_precision'],
                'peak_allocated_gpu_bytes': self.torch.cuda.max_memory_allocated(),
                'packages': {name: importlib.metadata.version(name) for name in ('torch', 'transformers', 'peft', 'bitsandbytes', 'accelerate')}}


def adapter_receipt(root):
    root = Path(root)
    files = {p.name: q.file_hash(p) for p in sorted(root.iterdir()) if p.is_file() and p.name != 'READY.json'}
    if not {'adapter_config.json', 'adapter_model.safetensors'} <= set(files) or any(name.endswith('.bin') for name in files):
        raise ValueError('SAFE_LORA_ADAPTER_FILES_REQUIRED')
    q.write(root / 'READY.json', {'schema': SCHEMA, 'files': files})
    return {'path': str(root), 'ready_sha256': q.file_hash(root / 'READY.json'), 'files': files}


def train(output, smoke=False, engine_factory=None, lock=q.DEFAULT_LOCK):
    output = Path(output).absolute(); config, rows, validation, prompt, mapping = check(output)
    if engine_factory is None and config['synthetic'] is not False:
        raise ValueError('REAL_TRAINING_INPUTS_REQUIRED')
    folder = output / ('smoke' if smoke else 'training')
    if folder.exists():
        raise ValueError('QLORA_STAGE_ALREADY_ATTEMPTED_USE_NEW_RUN')
    if not smoke:
        if not (output / 'smoke/READY.json').is_file():
            raise ValueError('SAME_RUN_QLORA_SMOKE_REQUIRED')
        report = s.parse(sealed(output / 'smoke', 'report.json').decode())
        if report.get('status') != 'PASS' or report.get('run_sha256') != q.file_hash(output / 'run.json'):
            raise ValueError('SAME_RUN_QLORA_SMOKE_REQUIRED')
        if engine_factory is None and (report.get('mocked_engine') is not False or report.get('synthetic') is not False):
            raise ValueError('REAL_GPU_QLORA_SMOKE_REQUIRED')
    with q.gpu_lock(lock):
        folder.mkdir(mode=0o700); q.write(folder / 'CLAIM.json', {'stage': folder.name, 'run_sha256': q.file_hash(output / 'run.json')})
        emit({'stage': 'qlora_model_loading', 'phase': folder.name, 'quantization': config['profile']['quantization']})
        engine = (engine_factory or QLoRAEngine)(config['model_path'], config['profile'])
        emit({'stage': 'qlora_model_loaded', 'phase': folder.name, 'runtime': engine.facts()})
        encoded = []
        for index, row in enumerate(rows, 1):
            encoded.append(engine.encode(prompt['instructions'], row, mapping))
            if index % 100 == 0 or index == len(rows):
                emit({'stage': 'qlora_train_tokenization', 'reviews_completed': index, 'reviews_total': len(rows)})
        if len(encoded) != 794:
            raise ValueError('EXACT_HUMAN_TRAIN794_REQUIRED')
        longest = max(range(len(rows)), key=lambda i: len(encoded[i]['input_ids']))
        shortest = min(range(len(rows)), key=lambda i: len(encoded[i]['input_ids']))
        emit({'stage': 'qlora_train_tokenization_complete', 'reviews': len(encoded),
              'maximum_sequence_tokens': len(encoded[longest]['input_ids']),
              'total_sequence_tokens': sum(len(x['input_ids']) for x in encoded), 'source_text_truncated': False})
        history = []; optimizer_steps = 0
        if smoke:
            chosen = list(dict.fromkeys([longest, shortest]))
            record = engine.update([encoded[i] for i in chosen]); history.append(record)
            if (not record.get('finite_loss_and_gradients') or not record.get('adapter_gradient_nonzero')
                    or not record.get('adapter_parameters_changed')):
                raise ValueError('REAL_ADAPTER_UPDATE_REQUIRED')
            tokens = sum(len(x['input_ids']) for x in encoded)
            report = {'schema': SCHEMA, 'stage': 'smoke', 'status': 'PASS', 'run_sha256': q.file_hash(output / 'run.json'),
                      'train_reviews': len(chosen), 'longest_train_review_included': longest in chosen,
                      'maximum_full_train_sequence_tokens': len(encoded[longest]['input_ids']),
                      'runtime': engine.facts(), 'updates': history, 'smoke_weights_saved': False,
                      'training_start_policy': 'discard smoke model and optimizer; reload original pinned base and seed',
                      'projection': {'human794_epoch_seconds': record['seconds'] / record['full_sequence_tokens'] * tokens,
                          'requested_training_seconds': record['seconds'] / record['full_sequence_tokens'] * tokens * config['profile']['epochs'],
                          'note': 'rough throughput projection from longest and shortest full training sequences; excludes validation/load/save; not guarantee'},
                      'final_test_opened': False, 'validation_used_for_gradient': False, 'api_requests': 0,
                      'synthetic': config['synthetic'], 'mocked_engine': engine_factory is not None}
        else:
            started = time.monotonic()
            for epoch in range(1, config['profile']['epochs'] + 1):
                order = list(range(794)); random.Random(config['profile']['seed'] + epoch).shuffle(order)
                losses = []; epoch_started = time.monotonic(); weighted_loss = 0.; epoch_reviews = 0
                for start in range(0, 794, config['profile']['gradient_accumulation_reviews']):
                    batch = order[start:start + config['profile']['gradient_accumulation_reviews']]
                    record = engine.update([encoded[i] for i in batch]); losses.append(record['loss']); optimizer_steps += 1
                    weighted_loss += record['loss'] * len(batch); epoch_reviews += len(batch)
                    emit({'stage': 'qlora_training', 'epoch': epoch, 'reviews_completed': start + len(batch),
                          'reviews_total': 794, 'optimizer_steps': optimizer_steps,
                          'mean_loss': weighted_loss / epoch_reviews, 'elapsed_seconds': time.monotonic() - started})
                adapter = folder / ('epoch-' + str(epoch)); adapter.mkdir(mode=0o700)
                engine.save(adapter); receipt = adapter_receipt(adapter)
                history.append({'epoch': epoch, 'mean_review_ce': weighted_loss / epoch_reviews,
                                'seconds': time.monotonic() - epoch_started, 'optimizer_steps': optimizer_steps,
                                'adapter': {**receipt, 'path': str(adapter.relative_to(output))}})
            runtime = engine.facts()
            report = {'schema': SCHEMA, 'stage': 'training', 'status': 'PASS', 'run_sha256': q.file_hash(output / 'run.json'),
                      'condition': CONDITION, 'baseline': config['baseline'], 'identities': config['identities'],
                      'training_input_identity': config['training_input_identity'], 'epochs_run': len(history),
                      'training': {'train_reviews': 794, 'validation_reviews': 99, 'test_reviews_opened': 0,
                                   'human_only': True, 'train_sha256': config['training_input_identity']['train_sha256'],
                                   'training_executed': True, 'optimizer_steps': optimizer_steps,
                                   'trainable_parameters': runtime['trainable_parameters']},
                      'runtime': runtime, 'seconds': time.monotonic() - started,
                      'validation_used_for_gradient': False, 'optimizer_state_saved': False,
                      'api_requests': 0, 'final_test_opened': False, 'synthetic': config['synthetic'],
                      'mocked_engine': engine_factory is not None}
        q.write(folder / 'history.json', history); q.write(folder / 'report.json', report); seal(folder)
        del engine; gc.collect()
    return report


def evaluation_engine(model_path, adapter_path):
    from peft import PeftModel
    engine = q.QwenEngine(model_path)
    engine.model = PeftModel.from_pretrained(engine.model, str(adapter_path), is_trainable=False, local_files_only=True).eval()
    return engine


def evaluate(output, engine_factory=None, lock=q.DEFAULT_LOCK):
    output = Path(output).absolute(); config, train_rows, rows, prompt, mapping = check(output)
    training_report = s.parse(sealed(output / 'training', 'report.json').decode())
    history = s.parse(sealed(output / 'training', 'history.json').decode())
    if (training_report.get('status') != 'PASS' or training_report.get('run_sha256') != q.file_hash(output / 'run.json')
            or training_report.get('baseline') != config['baseline'] or not history
            or training_report.get('training', {}).get('optimizer_steps', 0) <= 0):
        raise ValueError('SEALED_COMPLETED_QLORA_TRAINING_REQUIRED')
    if engine_factory is None and (training_report.get('synthetic') is not False or training_report.get('mocked_engine') is not False):
        raise ValueError('REAL_ADAPTER_TRAINING_REQUIRED')
    destination = output / 'evaluation'
    if destination.exists():
        raise ValueError('QLORA_EVALUATION_ALREADY_ATTEMPTED_USE_NEW_RUN')
    with q.gpu_lock(lock):
        destination.mkdir(mode=0o700); q.write(destination / 'CLAIM.json', {'run_sha256': q.file_hash(output / 'run.json')})
        candidates = []
        for candidate in history:
            adapter = candidate['adapter']; path = output / adapter['path']
            if (path.is_relative_to(output / 'training') is False or path.name != 'epoch-' + str(candidate['epoch'])
                    or q.file_hash(path / 'READY.json') != adapter['ready_sha256']):
                raise ValueError('SEALED_ADAPTER_PATH_CHANGED')
            ready = q.read(path / 'READY.json')
            if ready.get('files') != adapter['files']:
                raise ValueError('SEALED_ADAPTER_RECEIPT_CHANGED')
            for name, digest in adapter['files'].items():
                member = path / name
                if (Path(name).name != name or member.is_symlink() or not member.is_file()
                        or q.file_hash(member) != digest):
                    raise ValueError('SEALED_ADAPTER_WEIGHT_OR_CONFIG_CHANGED')
            emit({'stage': 'qlora_evaluation_model_loading', 'epoch': candidate['epoch'], 'dtype': 'bfloat16'})
            engine = (engine_factory or evaluation_engine)(config['model_path'], path)
            emit({'stage': 'qlora_evaluation_model_loaded', 'epoch': candidate['epoch'], 'runtime': engine.facts()})
            records = []; start = time.monotonic()
            for i, row in enumerate(rows):
                result = {'key': row['key'], 'text_sha256': row['text_sha256'], 'split': 'validation', 'gold': row['gold'],
                          'predicted': None, 'ok': False, 'status': 'FAILED', 'error_code': None}
                try:
                    generated = engine.infer(prompt['instructions'], row['text'])
                    result.update({k: v for k, v in generated.items() if k != 'text'})
                    result['raw_output_sha256'] = s.digest(generated['text'])
                    if generated['output_limit_reached']:
                        raise ValueError('OUTPUT_LIMIT_REACHED')
                    result['predicted'] = q.parse_output(generated['text'], mapping)
                    result.update(ok=True, status='SUCCESS')
                except ValueError as exc:
                    if not re.fullmatch(r'[A-Z_]{1,96}', str(exc)):
                        raise
                    result['error_code'] = str(exc)
                records.append(result)
                emit({'stage': 'qlora_validation', 'epoch': candidate['epoch'], 'completed': i + 1, 'planned': 99,
                      'status': result['status'], 'error_code': result['error_code']})
            success = [r for r in records if r['ok']]
            metrics = None
            if success:
                gold, predicted = [set(r['gold']) for r in success], [set(r['predicted']) for r in success]
                metrics = {'leaf_146': s.metric_sets(gold, predicted, list(mapping)),
                           'parent_24': s.metric_sets(s.project_sets(gold, mapping), s.project_sets(predicted, mapping), sorted(set(mapping.values())))}
            candidate_root = destination / ('epoch-' + str(candidate['epoch'])); candidate_root.mkdir(mode=0o700)
            s._write_new(candidate_root / 'validation_predictions.jsonl', ''.join(s.canonical(r) + '\n' for r in records).encode())
            candidate_report = {'epoch': candidate['epoch'], 'successful_reviews': len(success), 'coverage': len(success) / 99,
                                'metrics': metrics if len(success) == 99 else None, 'successful_subset_metrics': metrics,
                                'seconds': time.monotonic() - start, 'runtime': engine.facts(), 'adapter': adapter}
            q.write(candidate_root / 'report.json', candidate_report); seal(candidate_root)
            candidates.append((candidate_report, records))
            del engine; gc.collect()
            try:
                import torch
                torch.cuda.empty_cache()
            except ImportError:
                pass
        def rank(item):
            r = item[0]; m = (r['successful_subset_metrics'] or {}).get('parent_24', {})
            return (r['successful_reviews'], m.get('micro_f1') or 0., m.get('macro_f1_all_labels_zero_division_0') or 0., -r['epoch'])
        best, records = max(candidates, key=rank)
        report = {'schema': SCHEMA, 'condition': CONDITION, 'stage': 'evaluation', 'label_space': 'leaf146',
                  'status': 'PASS' if best['successful_reviews'] == 99 else 'PARTIAL_FAILURE',
                  'model': config['model'], 'baseline': config['baseline'], 'identities': config['identities'],
                  'training_input_identity': config['training_input_identity'], 'training': training_report['training'],
                  'adapter': best['adapter'], 'training_ready_sha256': q.file_hash(output / 'training/READY.json'),
                  'run_sha256': q.file_hash(output / 'run.json'), 'code_identity': config['code_identity'],
                  'planned_reviews': 99, 'successful_reviews': best['successful_reviews'], 'coverage': best['coverage'],
                  'selected_epoch': best['epoch'], 'epochs_evaluated': len(candidates), 'generation': config['generation'],
                  'metrics': best['metrics'], 'successful_subset_metrics': best['successful_subset_metrics'],
                  'evaluation_dtype': 'bfloat16 original base plus adapter; same greedy generation as baseline',
                  'synthetic': config['synthetic'], 'mocked_engine': engine_factory is not None,
                  'gpu_inference_executed': engine_factory is None, 'training_executed': True,
                  'api_requests': 0, 'final_test_opened': False, 'validation_reused_for_development': True}
        s._write_new(destination / 'validation_predictions.jsonl', ''.join(s.canonical(r) + '\n' for r in records).encode())
        q.write(destination / 'report.json', report); seal(destination)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=('prepare', 'check', 'smoke', 'train', 'evaluate'), required=True)
    parser.add_argument('--baseline', default=DEFAULT_BASELINE)
    parser.add_argument('--out', default=DEFAULT_OUTPUT)
    parser.add_argument('--epochs', type=int, default=1)
    parser.add_argument('--lock', default=q.DEFAULT_LOCK)
    args = parser.parse_args(argv)
    try:
        if args.stage == 'prepare':
            result = prepare(args.baseline, args.out, args.epochs)
        elif args.stage == 'check':
            config, rows, validation, prompt, mapping = check(args.out)
            result = {'stage': 'check', 'status': 'INPUTS_VERIFIED_GPU_TRAINING_NOT_PROBED', 'train_reviews': len(rows),
                      'validation_reviews': len(validation), 'api_requests': 0, 'final_test_opened': False}
        elif args.stage in ('smoke', 'train'):
            result = train(args.out, args.stage == 'smoke', lock=args.lock)
        else:
            result = evaluate(args.out, lock=args.lock)
        emit(result)
        return 2 if result.get('status') == 'PARTIAL_FAILURE' else 0
    except Exception as exc:
        reason = str(exc)
        emit({'status': 'ERROR', 'error_code': reason if re.fullmatch(r'[A-Z][A-Z0-9_]{2,100}', reason) else type(exc).__name__})
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
