"""Separate, read-only-input Qwen validation experiment; never train or call APIs.

Only the frozen validation body member is opened. Gold stays outside messages.
GPU inference is an explicit later stage and uses the existing training lock.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import time

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('qwen_parent_scoring', HERE / 'score_review_parent_polarity.py')
s = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(s)
SCHEMA = 'review-qwen-validation-v1'
MODEL_ID = 'Qwen/Qwen3-4B-Instruct-2507'
MODEL_REVISION = 'cdbee75f17c01a7cc42f958dc650907174af0554'
PINNED_SHARDS = {
    'model-00001-of-00003.safetensors': {'sha256': '75311d91bb08cf0b882913da464a1e722a31fb44db35208663487efb7a3d8ed6', 'bytes': 3957900840},
    'model-00002-of-00003.safetensors': {'sha256': '0b48adbb1f60e901153d91907ba11ce63bd4b8b584482e730f48808d055dfba1', 'bytes': 3987450520},
    'model-00003-of-00003.safetensors': {'sha256': '7dd39ccca5e4de123c74c14af44c9bf2eb75df33b4614382af0134528e060d5d', 'bytes': 99630640},
}
GENERATION = {'do_sample': False, 'max_new_tokens': 4096, 'num_beams': 1,
              'use_cache': True, 'max_input_tokens': 16384}
CONDITIONS = ('openai_baseline', 'openai_prompt', 'gemini_baseline', 'gemini_prompt')
DEFAULT_LOCK = '/data/youtopia-private/review-training.lock'


def file_hash(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


def regular(path, limit=16 * 1024 * 1024):
    path = Path(path).absolute()
    if (path.is_symlink() or any(p.is_symlink() for p in path.parents)
            or not path.is_file() or path.stat().st_size > limit):
        raise ValueError('REGULAR_BOUNDED_INPUT_REQUIRED')
    return path.read_bytes()


def read(path):
    return s.parse(regular(path).decode('utf-8-sig'))


def write(path, value):
    path = Path(path)
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        stream.write(s.canonical(value) + '\n')
        stream.flush()
        os.fsync(stream.fileno())


def _member(root, name, ready):
    payload = regular(Path(root) / name)
    if s.digest(payload) != ready.get('files', {}).get(name):
        raise ValueError('SEALED_MEMBER_CHANGED')
    return payload


def code_identity():
    return {path.name: file_hash(path) for path in (Path(__file__), Path(s.__file__))}


def load_sources(api_root, v1_root, taxonomy_path, condition='openai_prompt',
                 require_real=True, expected_dataset=None, expected_v1=None):
    """No API budget/result reads, model weights, train, test or inventory reads."""
    if condition not in CONDITIONS:
        raise ValueError('UNKNOWN_FROZEN_API_CONDITION')
    expected_dataset = expected_dataset or s.DATASET_SHA256
    expected_v1 = expected_v1 or s.MODEL_ANCHORS['V1']
    api_root, v1_root = Path(api_root).absolute(), Path(v1_root).absolute()
    mapping, _ = s.load_taxonomy(taxonomy_path)
    run_bytes = regular(api_root / 'run.json'); run = s.parse(run_bytes.decode())
    anchor = read(api_root / 'RUN_SHA256.json')
    plan_ready_bytes = regular(api_root / 'inputs/READY.json')
    plan_ready = s.parse(plan_ready_bytes.decode())
    if (run.get('schema') != 'review-api-validation-run-v1'
            or anchor != {'run_json_sha256': s.digest(run_bytes)}
            or run.get('plan_ready_sha256') != s.digest(plan_ready_bytes)
            or run.get('dataset_sha256') != expected_dataset
            or run.get('final_test_opened') is not False
            or set(run.get('labels', [])) != set(mapping)):
        raise ValueError('FROZEN_API_RUN_CHANGED')
    plan = s.parse(_member(api_root / 'inputs', 'plan.json', plan_ready).decode())
    entries = s.parse(_member(api_root / 'inputs', 'input_plan.json', plan_ready).decode())
    descriptions = s.parse(_member(api_root / 'inputs', 'descriptions.json', plan_ready).decode())
    original_api = HERE / 'run_review_api_validation.py'
    if run.get('code_identity', {}).get('api_runner_sha256') != file_hash(original_api):
        raise ValueError('ORIGINAL_API_RUNNER_CHANGED')
    if (plan.get('schema') != 'review-api-validation-plan-v1'
            or plan.get('dataset_sha256') != expected_dataset
            or plan.get('validation_reviews') != 99 or plan.get('final_test_opened') is not False
            or plan.get('labels') != run['labels']
            or plan.get('definition_view_sha256') != s.digest(s.canonical(descriptions))
            or plan.get('synthetic') is not run.get('synthetic')
            or plan.get('label_schema_sha256') != run.get('label_schema_sha256')):
        raise ValueError('FROZEN_API_PLAN_CHANGED')
    if require_real and run.get('synthetic') is not False:
        raise ValueError('REAL_VALIDATION_REQUIRED')
    choices = [x for x in plan.get('conditions', []) if x.get('id') == condition]
    if (len(choices) != 1 or not isinstance(choices[0].get('instructions'), str)
            or choices[0].get('instructions_sha256') != s.digest(choices[0]['instructions'])):
        raise ValueError('FROZEN_API_PROMPT_CHANGED')
    chosen = choices[0]
    model_ready_bytes = regular(v1_root / 'model/READY.json')
    if s.digest(model_ready_bytes) != expected_v1:
        raise ValueError('PINNED_V1_CHANGED')
    model_ready = s.parse(model_ready_bytes.decode())
    saved = [s.parse(line) for line in _member(v1_root / 'model', 'validation_predictions.jsonl', model_ready).decode().splitlines() if line.strip()]
    dataset = Path(run['dataset']).absolute()
    dataset_ready_bytes = regular(dataset / 'READY.json')
    if s.digest(dataset_ready_bytes) != expected_dataset:
        raise ValueError('PINNED_DATASET_CHANGED')
    dataset_ready = s.parse(dataset_ready_bytes.decode())
    meta = dataset_ready.get('metadata', {})
    if (meta.get('split_counts') != {'train': 794, 'validation': 99, 'test': 99}
            or meta.get('synthetic') is not run.get('synthetic')
            or meta.get('steam_in_model_input') is not False
            or meta.get('labels') != run['labels']):
        raise ValueError('VALIDATION_METADATA_CHANGED')
    body_payload = _member(dataset, 'validation.jsonl', dataset_ready)
    if (s.digest(body_payload) != run.get('validation_sha256')
            or plan.get('validation_sha256') != run.get('validation_sha256')):
        raise ValueError('VALIDATION_BODY_MEMBER_CHANGED')
    bodies = [s.parse(line) for line in body_payload.decode().splitlines() if line.strip()]
    selected = [x for x in entries if x.get('condition') == condition]
    if len(saved) != 99 or len(bodies) != 99 or len(selected) != 99:
        raise ValueError('EXACT_99_VALIDATION_REVIEWS_REQUIRED')
    body_by_key = {x['key']: x for x in bodies}
    if len(body_by_key) != 99:
        raise ValueError('DUPLICATE_VALIDATION_KEY')
    rows = []
    for old, entry in zip(saved, selected):
        key = old.get('key'); body = body_by_key.get(key, {})
        gold = old.get('gold')
        s._label_set(gold, set(mapping))
        if (old.get('split') != 'validation' or entry.get('key') != key
                or entry.get('gold') != gold or body.get('labels') != gold
                or not isinstance(body.get('text'), str) or not body['text'].strip()
                or s.digest(body['text']) != old.get('text_sha256')
                or body.get('text_sha256') != old.get('text_sha256')
                or entry.get('text_sha256') != old.get('text_sha256')
                or entry.get('gold_sha256') != s.digest(s.canonical(gold))
                or entry.get('prompt_sha256') != chosen['instructions_sha256']
                or entry.get('definition_view_sha256') != plan['definition_view_sha256']):
            raise ValueError('VALIDATION_IDENTITY_TEXT_GOLD_OR_PROMPT_CHANGED')
        rows.append({'key': key, 'text_sha256': old['text_sha256'], 'split': 'validation',
                     'text': body['text'], 'gold': gold})
    projection = [{'key': x['key'], 'text_sha256': x['text_sha256'], 'labels': x['gold']} for x in rows]
    if (s.digest(s.canonical(projection)) != plan.get('gold_sha256')
            or s.digest(s.canonical([x['key'] for x in rows])) != plan.get('keyset_sha256')):
        raise ValueError('FROZEN_VALIDATION_ORDER_CHANGED')
    identities = {'dataset_sha256': expected_dataset, 'v1_ready_sha256': expected_v1,
                  'api_run_sha256': s.digest(run_bytes), 'api_plan_ready_sha256': s.digest(plan_ready_bytes),
                  'validation_sha256': s.digest(body_payload), 'gold_sha256': plan['gold_sha256'],
                  'keyset_sha256': plan['keyset_sha256'], 'definition_view_sha256': plan['definition_view_sha256'],
                  'label_schema_sha256': plan['label_schema_sha256'],
                  'instructions_sha256': chosen['instructions_sha256'], 'taxonomy_sha256': s.TAXONOMY_SHA256}
    return rows, chosen, mapping, identities, run['synthetic']


def model_manifest(path, revision):
    """Hash local data-only model files; no cache symlinks or pickle weights."""
    path = Path(path).absolute()
    if revision != MODEL_REVISION:
        raise ValueError('IMMUTABLE_MODEL_REVISION_REQUIRED')
    if path.is_symlink() or any(p.is_symlink() for p in path.parents) or not path.is_dir():
        raise ValueError('REGULAR_LOCAL_MODEL_DIRECTORY_REQUIRED')
    files = {}
    for child in sorted(path.iterdir()):
        if child.name == 'READY.json':
            continue
        if child.is_dir() and child.name == '.cache':
            continue
        if (child.is_symlink() or not child.is_file()
                or child.suffix not in ('.json', '.safetensors', '.txt', '.jinja')):
            raise ValueError('ONLY_DATA_ONLY_MODEL_FILES_ALLOWED')
        files[child.name] = {'sha256': file_hash(child), 'bytes': child.stat().st_size}
    receipt = read(path / 'READY.json')
    if (receipt.get('schema') != 'review-open-model-cache-v1'
            or receipt.get('model_id') != MODEL_ID or receipt.get('revision') != revision
            or receipt.get('files') != {name: value['sha256'] for name, value in files.items()}):
        raise ValueError('PINNED_MODEL_CACHE_RECEIPT_CHANGED')
    if {name: value for name, value in files.items() if name.endswith('.safetensors')} != PINNED_SHARDS:
        raise ValueError('PINNED_UPSTREAM_MODEL_WEIGHTS_CHANGED')
    if not {'config.json', 'tokenizer_config.json', 'tokenizer.json'} <= set(files):
        raise ValueError('MODEL_TOKENIZER_FILES_MISSING')
    config = read(path / 'config.json')
    if config.get('model_type') != 'qwen3' or config.get('auto_map'):
        raise ValueError('EXPECTED_NATIVE_QWEN3_MODEL')
    if 'model.safetensors.index.json' in files:
        index = read(path / 'model.safetensors.index.json')
        shards = set(index.get('weight_map', {}).values())
        if not shards or any('/' in name or name not in files or not name.endswith('.safetensors') for name in shards):
            raise ValueError('SAFE_MODEL_SHARDS_MISSING')
    elif 'model.safetensors' not in files:
        raise ValueError('SAFETENSORS_WEIGHTS_REQUIRED')
    return {'model_id': MODEL_ID, 'revision': revision, 'files': files,
            'cache_ready_sha256': file_hash(path / 'READY.json')}


def prepare(api_root, v1_root, model_path, revision, output, taxonomy_path, condition='openai_prompt', **source_options):
    output = Path(output).absolute()
    if output.exists() or output.is_relative_to(HERE.parent):
        raise ValueError('NEW_PRIVATE_RUN_DIRECTORY_REQUIRED')
    rows, chosen, mapping, identities, synthetic = load_sources(api_root, v1_root, taxonomy_path, condition, **source_options)
    model = model_manifest(model_path, revision)
    output.mkdir(parents=True, mode=0o700)
    (output / 'inputs').mkdir(mode=0o700)
    write(output / 'inputs/validation.json', rows)
    write(output / 'inputs/prompt.json', chosen)
    write(output / 'inputs/model_manifest.json', model)
    write(output / 'inputs/parent_mapping.json', mapping)
    config = {'schema': SCHEMA, 'condition': 'qwen3_4b_' + ('prompt' if condition.endswith('_prompt') else 'baseline'),
              'source_api_condition': condition, 'model_path': str(Path(model_path).absolute()),
              'source_api_run': str(Path(api_root).absolute()), 'source_v1_run': str(Path(v1_root).absolute()),
              'model': {'model_id': MODEL_ID, 'revision': revision}, 'identities': identities,
              'code_identity': code_identity(), 'generation': GENERATION, 'synthetic': synthetic,
              'validation_reviews': 99, 'final_test_opened': False, 'training_executed': False,
              'api_requests': 0, 'input_policy': 'frozen API instructions and original review body only',
              'comparison_limit': 'Qwen greedy decoding has no provider JSON-schema constrained decoder; generation parameters differ'}
    write(output / 'run.json', config)
    files = {str(p.relative_to(output)): file_hash(p) for p in sorted(output.rglob('*')) if p.is_file()}
    write(output / 'READY.json', {'schema': SCHEMA, 'files': files})
    return {'stage': 'prepare', 'status': 'PREPARED', 'validation_reviews': 99,
            'model_revision': revision, 'gpu_inference_executed': False, 'final_test_opened': False, 'api_requests': 0}


def check(output, verify_weights=True):
    output = Path(output).absolute(); ready = read(output / 'READY.json')
    if ready.get('schema') != SCHEMA:
        raise ValueError('UNKNOWN_QWEN_RUN_SCHEMA')
    for name in ('run.json', 'inputs/validation.json', 'inputs/prompt.json', 'inputs/model_manifest.json', 'inputs/parent_mapping.json'):
        _member(output, name, ready)
    config = read(output / 'run.json')
    if (config.get('schema') != SCHEMA or config.get('code_identity') != code_identity()
            or config.get('generation') != GENERATION or config.get('validation_reviews') != 99
            or config.get('final_test_opened') is not False):
        raise ValueError('QWEN_RUN_CODE_OR_SETTINGS_CHANGED')
    model = read(output / 'inputs/model_manifest.json')
    if verify_weights and model_manifest(config['model_path'], config['model']['revision']) != model:
        raise ValueError('LOCAL_MODEL_CHANGED')
    return config


def parse_output(text, allowed):
    try:
        value = s.parse(text)
    except (ValueError, TypeError):
        raise ValueError('INVALID_OUTPUT_JSON') from None
    if not isinstance(value, dict) or set(value) != {'labels'}:
        raise ValueError('INVALID_OUTPUT_SCHEMA')
    try:
        return sorted(s._label_set(value['labels'], set(allowed)))
    except ValueError:
        raise ValueError('INVALID_OUTPUT_LABELS') from None


def messages(instructions, text):
    return [{'role': 'system', 'content': instructions}, {'role': 'user', 'content': text}]


class QwenEngine:
    def __init__(self, model_path):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        if not torch.cuda.is_available():
            raise ValueError('CUDA_REQUIRED')
        self.torch = torch
        self.tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True, trust_remote_code=False)
        self.model = AutoModelForCausalLM.from_pretrained(model_path, local_files_only=True,
            trust_remote_code=False, use_safetensors=True, torch_dtype=torch.bfloat16,
            attn_implementation='sdpa').to('cuda').eval()
        self.maximum = min(GENERATION['max_input_tokens'], int(self.model.config.max_position_embeddings) - GENERATION['max_new_tokens'])
        torch.cuda.reset_peak_memory_stats()

    def input_tokens(self, instructions, text):
        return len(self.tokenizer.apply_chat_template(messages(instructions, text), tokenize=True, add_generation_prompt=True))

    def infer(self, instructions, text):
        torch = self.torch
        encoded = self.tokenizer.apply_chat_template(messages(instructions, text), tokenize=True,
            add_generation_prompt=True, return_tensors='pt', return_dict=True)
        tokens = int(encoded['input_ids'].shape[-1])
        if tokens > self.maximum:
            raise ValueError('INPUT_CONTEXT_LIMIT_EXCEEDED_NO_TRUNCATION')
        encoded = {key: value.to('cuda') for key, value in encoded.items()}
        torch.cuda.synchronize(); start = time.monotonic()
        with torch.inference_mode():
            output = self.model.generate(**encoded, do_sample=False, num_beams=1, use_cache=True,
                max_new_tokens=GENERATION['max_new_tokens'], pad_token_id=self.tokenizer.eos_token_id)
        torch.cuda.synchronize()
        generated = output[0, tokens:]
        ids = generated.tolist()
        eos = self.model.generation_config.eos_token_id
        eos = [eos] if isinstance(eos, int) else (eos or [])
        limited = len(ids) >= GENERATION['max_new_tokens'] and (not ids or ids[-1] not in eos)
        return {'text': self.tokenizer.decode(generated, skip_special_tokens=True),
                'input_tokens': tokens, 'output_tokens': len(ids), 'seconds': time.monotonic() - start,
                'output_limit_reached': limited,
                'peak_allocated_gpu_bytes': torch.cuda.max_memory_allocated()}

    def facts(self):
        return {'gpu': self.torch.cuda.get_device_name(0), 'dtype': str(next(self.model.parameters()).dtype),
                'device': str(next(self.model.parameters()).device),
                'peak_allocated_gpu_bytes': self.torch.cuda.max_memory_allocated(),
                'packages': {name: importlib.metadata.version(name) for name in ('torch', 'transformers', 'tokenizers', 'safetensors')}}


@contextmanager
def gpu_lock(path):
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('GPU_TRAINING_OR_INFERENCE_LOCK_BUSY') from None
        yield
    finally:
        os.close(fd)


def execute(output, stage, lock_path=DEFAULT_LOCK, engine_factory=None):
    if stage not in ('smoke', 'run'):
        raise ValueError('UNKNOWN_INFERENCE_STAGE')
    output = Path(output).absolute(); config = check(output)
    if engine_factory is None and config['synthetic'] is not False:
        raise ValueError('SYNTHETIC_RUN_CANNOT_CLAIM_GPU_SUCCESS')
    folder = output / stage
    if folder.exists():
        raise ValueError('STAGE_ALREADY_ATTEMPTED_USE_NEW_RUN')
    if stage == 'run':
        if not (output / 'smoke/READY.json').is_file():
            raise ValueError('SUCCESSFUL_SAME_RUN_SMOKE_REQUIRED')
        smoke_ready = read(output / 'smoke/READY.json')
        smoke = s.parse(_member(output / 'smoke', 'report.json', smoke_ready).decode())
        if smoke.get('status') != 'PASS' or smoke.get('run_sha256') != file_hash(output / 'run.json'):
            raise ValueError('SUCCESSFUL_SAME_RUN_SMOKE_REQUIRED')
    rows = read(output / 'inputs/validation.json'); prompt = read(output / 'inputs/prompt.json')
    mapping = read(output / 'inputs/parent_mapping.json')
    with gpu_lock(lock_path):
        folder.mkdir(mode=0o700)
        write(folder / 'CLAIM.json', {'stage': stage, 'started_at': datetime.now(timezone.utc).isoformat()})
        load_started = time.monotonic()
        engine = (engine_factory or QwenEngine)(config['model_path'])
        load_seconds = time.monotonic() - load_started
        lengths = [engine.input_tokens(prompt['instructions'], row['text']) for row in rows]
        if stage == 'smoke':
            longest = max(range(len(rows)), key=lengths.__getitem__)
            indices = list(dict.fromkeys((longest, 0 if longest != 0 else 1)))
        else:
            indices = list(range(99))
        records = []; started = time.monotonic()
        prediction_file = folder / 'validation_predictions.jsonl'
        with prediction_file.open('x', encoding='utf-8') as stream:
            os.chmod(prediction_file, 0o600)
            for index in indices:
                row = rows[index]
                result = {'key': row['key'], 'text_sha256': row['text_sha256'], 'split': 'validation',
                          'gold': row['gold'], 'predicted': None, 'ok': False, 'status': 'FAILED', 'error_code': None}
                try:
                    generated = engine.infer(prompt['instructions'], row['text'])
                    result.update({k: v for k, v in generated.items() if k != 'text'})
                    result['raw_output_sha256'] = s.digest(generated['text'])
                    if generated['output_limit_reached']:
                        raise ValueError('OUTPUT_LIMIT_REACHED')
                    result['predicted'] = parse_output(generated['text'], mapping)
                    result['status'] = 'SUCCESS'
                    result['ok'] = True
                except ValueError as exc:
                    safe = str(exc)
                    if not re.fullmatch(r'[A-Z_]{1,96}', safe):
                        raise
                    result['error_code'] = safe
                stream.write(s.canonical(result) + '\n'); stream.flush(); os.fsync(stream.fileno())
                records.append(result)
                print(s.canonical({'stage': stage, 'completed': len(records), 'planned': len(indices),
                                   'status': result['status'], 'error_code': result['error_code']}), flush=True)
        success = [x for x in records if x['status'] == 'SUCCESS']
        complete = len(success) == len(indices)
        report = {'schema': SCHEMA, 'stage': stage, 'status': 'PASS' if complete else 'PARTIAL_FAILURE',
                  'label_space': 'leaf146',
                  'condition': config['condition'], 'source_api_condition': config['source_api_condition'],
                  'model': config['model'], 'identities': config['identities'],
                  'run_sha256': file_hash(output / 'run.json'), 'code_identity': config['code_identity'],
                  'synthetic': config['synthetic'], 'mocked_engine': engine_factory is not None,
                  'gpu_inference_executed': engine_factory is None, 'final_test_opened': False,
                  'training_executed': False, 'api_requests': 0, 'planned_reviews': len(indices),
                  'successful_reviews': len(success), 'coverage': len(success) / len(indices),
                  'seconds': time.monotonic() - started, 'model_load_seconds': load_seconds,
                  'maximum_input_tokens': max(lengths),
                  'longest_validation_review_included': max(lengths) in [lengths[x] for x in indices],
                  'runtime': engine.facts(), 'generation': config['generation'],
                  'comparison_limit': config['comparison_limit'],
                  'validation_reused_for_development': True}
        if stage == 'smoke':
            seconds = [x['seconds'] for x in records if 'seconds' in x]
            report['projection'] = {'full99_seconds': sum(seconds) / len(seconds) * 99 if seconds else None,
                                    'note': 'two validation reviews including longest; rough estimate, not guarantee'}
        elif success:
            gold, predicted = [set(x['gold']) for x in success], [set(x['predicted']) for x in success]
            metrics = {'leaf_146': s.metric_sets(gold, predicted, list(mapping)),
                       'parent_24': s.metric_sets(s.project_sets(gold, mapping), s.project_sets(predicted, mapping), list(dict.fromkeys(mapping.values())))}
            report['metrics' if len(success) == 99 else 'successful_subset_metrics'] = metrics
            report['metrics_scope'] = 'all99' if len(success) == 99 else 'successful_subset_only_not_comparable_without_common_intersection'
        write(folder / 'report.json', report)
        write(folder / 'READY.json', {'schema': SCHEMA, 'files': {p.name: file_hash(p) for p in sorted(folder.iterdir()) if p.is_file()}})
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', required=True, choices=('prepare', 'check', 'smoke', 'run'))
    parser.add_argument('--out', required=True)
    parser.add_argument('--api-run', default='/data/youtopia-private/run-r3-api-validation-20261129')
    parser.add_argument('--v1-run', default='/data/youtopia-private/run-r3-label-pair-mem1-20261129')
    parser.add_argument('--model-path')
    parser.add_argument('--model-revision', default=MODEL_REVISION)
    parser.add_argument('--condition', choices=CONDITIONS, default='openai_prompt')
    parser.add_argument('--taxonomy', default=str(HERE.parent / 'ml/reviews/taxonomy.json'))
    parser.add_argument('--lock', default=DEFAULT_LOCK)
    args = parser.parse_args(argv)
    if args.stage == 'prepare':
        if not args.model_path:
            parser.error('--model-path is required for prepare')
        result = prepare(args.api_run, args.v1_run, args.model_path, args.model_revision, args.out, args.taxonomy, args.condition)
    elif args.stage == 'check':
        run = check(args.out)
        result = {'stage': 'check', 'status': 'INPUTS_VERIFIED_GPU_NOT_PROBED',
                  'model': run['model'], 'final_test_opened': False, 'api_requests': 0}
    else:
        result = execute(args.out, args.stage, args.lock)
    print(s.canonical(result), flush=True)
    return 0 if result.get('status') != 'PARTIAL_FAILURE' else 2


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, FileNotFoundError, FileExistsError) as exc:
        print(s.canonical({'status': 'ERROR', 'error_code': str(exc) if re.fullmatch(r'[A-Z_]{1,96}', str(exc)) else type(exc).__name__}), file=sys.stderr)
        sys.exit(1)
