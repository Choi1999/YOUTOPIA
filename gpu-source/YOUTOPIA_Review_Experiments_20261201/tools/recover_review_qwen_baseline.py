"""Preserve failed-format smoke; run an explicitly gated local Qwen benchmark."""
import argparse
from datetime import datetime
import importlib.util
import math
import os
from pathlib import Path
import re
import time
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('qwen_recovery_original', HERE / 'run_review_qwen_validation.py')
q = importlib.util.module_from_spec(spec); spec.loader.exec_module(q)
s = q.s
POLICY = 'technicalsuccess_semanticfailure_is_benchmark_outcome'
SEMANTIC_ERRORS = {'INVALID_OUTPUT_JSON', 'INVALID_OUTPUT_SCHEMA', 'INVALID_OUTPUT_LABELS'}
DEFAULT_RUN = '/data/youtopia-private/run-qwen3-4b-validation-20261201'


def emit(value):
    print(s.canonical(value), flush=True)


def numeric(value, minimum=0, maximum=None):
    return (type(value) in (int, float) and math.isfinite(value) and value >= minimum
            and (maximum is None or value <= maximum))


def safe_structure(text):
    result = {'characters': len(text), 'markdown_fence_seen': '```' in text,
              'json_parsed': False, 'root_type': None}
    try:
        value = s.parse(text)
    except (ValueError, TypeError):
        return result
    result.update(json_parsed=True, root_type=type(value).__name__)
    if isinstance(value, dict):
        result.update(top_key_count=len(value), has_labels='labels' in value,
                      other_key_hashes=sorted(s.digest(k) for k in value if k != 'labels'))
        if 'labels' in value:
            result['labels_type'] = type(value['labels']).__name__
            if isinstance(value['labels'], list):
                result['label_count'] = len(value['labels'])
                result['label_element_types'] = sorted(set(type(x).__name__ for x in value['labels']))
    return result


def technical_gate(root):
    """Only exact original inputs and a real CUDA smoke with format-only failures."""
    root = Path(root).absolute()
    config = q.check(root)
    if (config.get('synthetic') is not False or config.get('condition') != 'qwen3_4b_prompt'
            or config.get('generation') != q.GENERATION):
        raise ValueError('ORIGINAL_REAL_GUIDED_QWEN_RUN_REQUIRED')
    rows = q.read(root / 'inputs/validation.json'); prompt = q.read(root / 'inputs/prompt.json')
    mapping = q.read(root / 'inputs/parent_mapping.json')
    actual_rows, actual_prompt, actual_mapping, identities, synthetic = q.load_sources(
        config['source_api_run'], config['source_v1_run'], HERE.parent / 'ml/reviews/taxonomy.json', condition='openai_prompt')
    if (synthetic is not False or rows != actual_rows or prompt != actual_prompt
            or mapping != actual_mapping or identities != config['identities'] or len(rows) != 99):
        raise ValueError('ORIGINAL_99_INPUTS_OR_PROMPT_CHANGED')
    ready = q.read(root / 'smoke/READY.json')
    report = s.parse(q._member(root / 'smoke', 'report.json', ready).decode())
    smoke_rows = [s.parse(x) for x in q._member(root / 'smoke', 'validation_predictions.jsonl', ready).decode().splitlines() if x.strip()]
    runtime = report.get('runtime', {})
    if (ready.get('schema') != q.SCHEMA or report.get('schema') != q.SCHEMA
            or report.get('stage') != 'smoke' or report.get('status') != 'PARTIAL_FAILURE'
            or report.get('run_sha256') != q.file_hash(root / 'run.json')
            or report.get('condition') != config['condition'] or report.get('model') != config['model']
            or report.get('code_identity') != config['code_identity'] or report.get('identities') != config['identities']
            or report.get('generation') != config['generation'] or report.get('planned_reviews') != 2
            or report.get('synthetic') is not False or report.get('mocked_engine') is not False
            or report.get('gpu_inference_executed') is not True or report.get('training_executed') is not False
            or report.get('api_requests') != 0 or report.get('final_test_opened') is not False
            or report.get('longest_validation_review_included') is not True
            or not numeric(report.get('maximum_input_tokens'), 1, q.GENERATION['max_input_tokens'])
            or runtime.get('dtype') != 'torch.bfloat16' or not str(runtime.get('device', '')).startswith('cuda')
            or not isinstance(runtime.get('gpu'), str) or not runtime['gpu']
            or not numeric(runtime.get('peak_allocated_gpu_bytes'), 1)
            or not numeric(report.get('seconds'), .000001)
            or len(smoke_rows) != 2 or len({x.get('key') for x in smoke_rows}) != 2):
        raise ValueError('REAL_BF16_CUDA_TECHNICAL_SMOKE_REQUIRED')
    expected = {x['key']: x for x in rows}; failures = 0
    for row in smoke_rows:
        source = expected.get(row.get('key'), {})
        if (row.get('split') != 'validation' or row.get('text_sha256') != source.get('text_sha256')
                or row.get('gold') != source.get('gold') or not source
                or not numeric(row.get('input_tokens'), 1, q.GENERATION['max_input_tokens'])
                or not numeric(row.get('output_tokens'), 1, q.GENERATION['max_new_tokens'])
                or not numeric(row.get('seconds'), .000001) or row.get('output_limit_reached') is not False
                or not isinstance(row.get('raw_output_sha256'), str)
                or not re.fullmatch('[0-9a-f]{64}', row['raw_output_sha256'])):
            raise ValueError('COMPLETE_UNCHANGED_TECHNICAL_SMOKE_ROWS_REQUIRED')
        if row.get('ok') is False:
            if (row.get('status') != 'FAILED' or row.get('predicted') is not None
                    or row.get('error_code') not in SEMANTIC_ERRORS):
                raise ValueError('ONLY_OUTPUT_FORMAT_SMOKE_FAILURES_MAY_RECOVER')
            failures += 1
        elif row.get('ok') is True:
            if row.get('status') != 'SUCCESS' or row.get('error_code') is not None:
                raise ValueError('SMOKE_SUCCESS_STATE_CHANGED')
            s._label_set(row.get('predicted'), set(mapping))
        else:
            raise ValueError('SMOKE_SUCCESS_STATE_CHANGED')
    if not failures or max(x['input_tokens'] for x in smoke_rows) != report['maximum_input_tokens']:
        raise ValueError('LONGEST_FORMAT_FAILED_SMOKE_REQUIRED')
    receipt = {'policy': POLICY, 'status': 'GPU_TECHNICAL_PASS_OUTPUT_CONTRACT_FAILED',
               'original_smoke_status': report['status'], 'original_smoke_failures': failures,
               'technical_smoke_ready_sha256': q.file_hash(root / 'smoke/READY.json'),
               'technical_smoke_report_sha256': q.file_hash(root / 'smoke/report.json'),
               'run_sha256': q.file_hash(root / 'run.json'),
               'recovery_driver_sha256': q.file_hash(Path(__file__)),
               'original_smoke_unchanged': True, 'generation_changed': False, 'posthoc_output_repair': False}
    return config, rows, prompt, mapping, receipt


def execute(root, stage, output=None, lock=q.DEFAULT_LOCK, engine_factory=None):
    root = Path(root).absolute()
    if stage not in ('diagnose', 'run'):
        raise ValueError('UNKNOWN_RECOVERY_STAGE')
    config, rows, prompt, mapping, receipt = technical_gate(root)
    if stage == 'diagnose':
        destination = Path(output).absolute() if output else Path('/data/youtopia-private/qwen-output-diagnostic-' + datetime.now(ZoneInfo('Asia/Seoul')).strftime('%Y%m%d-%H%M%S-%fKST'))
        if (destination.exists() or destination.is_symlink() or any(p.is_symlink() for p in destination.parents)
                or destination.is_relative_to(HERE.parent) or destination.is_relative_to(root)
                or not destination.parent.is_dir()):
            raise ValueError('NEW_PRIVATE_DIAGNOSTIC_DIRECTORY_REQUIRED')
    else:
        destination = root / 'run'
        if destination.exists() or destination.is_symlink():
            raise ValueError('ORIGINAL_BASELINE_STAGE_ALREADY_EXISTS')
    with q.gpu_lock(lock):
        destination.mkdir(mode=0o700); (destination / 'raw_outputs').mkdir(mode=0o700)
        q.write(destination / 'CLAIM.json', {'stage': stage, **receipt})
        emit({'stage': 'qwen_recovery_model_loading', 'mode': stage, 'paid_api_calls': 0})
        engine = (engine_factory or q.QwenEngine)(config['model_path'])
        lengths = [engine.input_tokens(prompt['instructions'], row['text']) for row in rows]
        if max(lengths) > config['generation']['max_input_tokens']:
            raise ValueError('ORIGINAL_CONTEXT_LIMIT_EXCEEDED_NO_TRUNCATION')
        if stage == 'diagnose':
            longest = max(range(99), key=lengths.__getitem__)
            indices = list(dict.fromkeys([longest, 0 if longest != 0 else 1]))
        else:
            indices = list(range(99))
        records = []; started = time.monotonic()
        with (destination / 'validation_predictions.jsonl').open('x', encoding='utf-8') as stream:
            os.chmod(destination / 'validation_predictions.jsonl', 0o600)
            for index in indices:
                row = rows[index]
                # Runtime/model/context errors stop. Only output-contract failures become null predictions.
                generated = engine.infer(prompt['instructions'], row['text'])
                text = generated['text']
                raw = destination / 'raw_outputs' / ('%04d.txt' % index)
                fd = os.open(raw, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(fd, 'w', encoding='utf-8') as raw_stream:
                    raw_stream.write(text)
                result = {'key': row['key'], 'text_sha256': row['text_sha256'], 'split': 'validation', 'gold': row['gold'],
                          'predicted': None, 'ok': False, 'status': 'FAILED', 'error_code': None,
                          **{key: value for key, value in generated.items() if key != 'text'},
                          'raw_output_sha256': s.digest(text), 'output_structure': safe_structure(text)}
                try:
                    if generated['output_limit_reached']:
                        raise ValueError('OUTPUT_LIMIT_REACHED')
                    result['predicted'] = q.parse_output(text, mapping)
                    result.update(ok=True, status='SUCCESS')
                except ValueError as exc:
                    if str(exc) not in SEMANTIC_ERRORS | {'OUTPUT_LIMIT_REACHED'}:
                        raise
                    result['error_code'] = str(exc)
                stream.write(s.canonical(result) + '\n'); stream.flush(); os.fsync(stream.fileno())
                records.append(result)
                emit({'stage': 'qwen_recovery_inference', 'mode': stage, 'completed': len(records), 'planned': len(indices),
                      'status': result['status'], 'error_code': result['error_code'], 'output_structure': result['output_structure']})
        success = [x for x in records if x['ok']]
        report = {'schema': q.SCHEMA, 'stage': 'run' if stage == 'run' else 'diagnose',
                  'status': 'PASS' if len(success) == len(indices) else 'PARTIAL_FAILURE',
                  'label_space': 'leaf146', 'condition': config['condition'], 'source_api_condition': config['source_api_condition'],
                  'model': config['model'], 'identities': config['identities'], 'run_sha256': q.file_hash(root / 'run.json'),
                  'code_identity': config['code_identity'], **receipt,
                  'synthetic': config['synthetic'], 'mocked_engine': engine_factory is not None,
                  'gpu_inference_executed': engine_factory is None, 'final_test_opened': False, 'training_executed': False,
                  'api_requests': 0, 'planned_reviews': len(indices), 'successful_reviews': len(success),
                  'coverage': len(success) / len(indices), 'seconds': time.monotonic() - started,
                  'maximum_input_tokens': max(lengths), 'longest_validation_review_included': True,
                  'generation': config['generation'], 'runtime': engine.facts(),
                  'all99_freshly_generated': stage == 'run', 'old_two_predictions_reused': False,
                  'raw_outputs_private': True, 'posthoc_output_repair': False,
                  'validation_reused_for_development': True}
        # receipt.status is the technical decision, report.status remains prediction-contract coverage.
        report['technical_recovery_status'] = receipt['status']
        report['status'] = 'PASS' if len(success) == len(indices) else 'PARTIAL_FAILURE'
        if stage == 'run' and success:
            gold = [set(x['gold']) for x in success]; predicted = [set(x['predicted']) for x in success]
            metrics = {'leaf_146': s.metric_sets(gold, predicted, list(mapping)),
                       'parent_24': s.metric_sets(s.project_sets(gold, mapping), s.project_sets(predicted, mapping), sorted(set(mapping.values())))}
            report['metrics' if len(success) == 99 else 'successful_subset_metrics'] = metrics
            report['metrics_scope'] = 'all99' if len(success) == 99 else 'successful_subset_only_not_comparable_without_common_intersection'
        q.write(destination / 'report.json', report)
        q.write(destination / 'READY.json', {'schema': q.SCHEMA, 'files': {
            str(p.relative_to(destination)): q.file_hash(p) for p in sorted(destination.rglob('*')) if p.is_file()}})
        emit({'stage': 'qwen_recovery_complete', 'mode': stage, 'status': report['status'], 'planned_reviews': len(indices),
              'successful_reviews': len(success), 'coverage': report['coverage'], 'paid_api_calls': 0,
              'output_directory': str(destination)})
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=('diagnose', 'run'), required=True)
    parser.add_argument('--run', default=DEFAULT_RUN)
    parser.add_argument('--out')
    parser.add_argument('--lock', default=q.DEFAULT_LOCK)
    args = parser.parse_args(argv)
    try:
        report = execute(args.run, args.stage, args.out, args.lock)
        return 0 if report['status'] == 'PASS' or args.stage == 'diagnose' else 2
    except Exception as exc:
        reason = str(exc)
        emit({'status': 'ERROR', 'error_code': reason if re.fullmatch('[A-Z][A-Z0-9_]{2,100}', reason) else type(exc).__name__})
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
