"""Compare sealed baseline and human-trained local validation predictions only.

No source bodies, train/test rows, model weights, provider requests or runtime
imports are used. Previous nine-condition and API-only cohorts remain visible.
"""
import argparse
from collections import Counter
import csv
from datetime import datetime
import importlib.util
import io
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('trained_open_baseline_comparison', HERE / 'compare_review_open_models.py')
o = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(o)
s = o.s
SCHEMA = 'review-trained-open-model-parent-validation-comparison-v1'
DEFAULT_QWEN_TRAINED = '/data/youtopia-private/run-qwen3-4b-lora-human-20261201'
DEFAULT_STEAM_TRAINED = '/data/youtopia-private/run-steamgauge-head-human-20261201'
SPECS = {
    'qwen3_4b_lora_human': {'schema': 'review-qwen-lora-human-v1', 'baseline': 'qwen3_4b_prompt',
                           'model': 'Qwen/Qwen3-4B-Instruct-2507',
                           'revision': 'cdbee75f17c01a7cc42f958dc650907174af0554'},
    'steamgauge_frozen_head_human': {'schema': 'review-steamgauge-frozen-head-run-v1',
                                    'baseline': 'steamgauge_parent_transfer',
                                    'model': 'Aureliolo/game-review-reader',
                                    'revision': 'c50298ecb7bc5dd5be74fe5af9f0a5a7daf9c696'},
}
ALLOWED = {'READY.json', 'run.json', 'evaluation/READY.json', 'evaluation/report.json',
           'evaluation/validation_predictions.jsonl', 'model/READY.json', 'model/report.json',
           'training/READY.json', 'training/report.json'}


def _read(root, name, sealed=None, base=''):
    if name not in ALLOWED and re.fullmatch(r'training/epoch-[1-9][0-9]*/READY\.json', name) is None:
        raise ValueError('UNAPPROVED_TRAINED_COMPARISON_READ')
    path = Path(root).absolute() / name
    if (path.is_symlink() or any(p.is_symlink() for p in path.parents)
            or not path.is_file() or path.stat().st_size > 8 * 1024 * 1024):
        raise ValueError('REGULAR_BOUNDED_TRAINED_COMPARISON_INPUT_REQUIRED')
    payload = path.read_bytes()
    if sealed is not None and s.digest(payload) != sealed.get('files', {}).get(name.removeprefix(base)):
        raise ValueError('SEALED_TRAINED_COMPARISON_MEMBER_CHANGED')
    return payload


def _json(root, name, sealed=None, base=''):
    payload = _read(root, name, sealed, base)
    return s.parse(payload.decode('utf-8-sig')), s.digest(payload)


def _base(condition, status):
    return {'condition': condition, 'family': 'trained_open_local', 'status': status,
            'label_space': 'leaf146', 'full_cohort_reviews': 99, 'coverage': 0.,
            'successes': 0, 'failed': 0, 'pending': 99, 'errors': {},
            'parent_24': None, 'leaf_146': None, 'successful_subset_parent_24': None,
            'successful_subset_leaf_146': None, 'estimated_usage_cost_usd': None,
            'actual_cost_usd': None, 'local_operating_cost_status': 'UNMEASURED'}


def _positive_int(value):
    return type(value) is int and value > 0


def _input_identity(value, expected):
    if (not isinstance(value, dict) or value.get('schema') != 'review-open-human-training-inputs-v1'
            or value.get('dataset_sha256') != expected['dataset_sha256']
            or value.get('validation_sha256') != expected['validation_sha256']
            or value.get('train_reviews') != 794 or value.get('validation_reviews') != 99
            or value.get('final_test_opened') is not False or value.get('ai_silver_used') is not False
            or any(not s.HASH.fullmatch(str(value.get(key, ''))) for key in (
                'train_sha256', 'train_projection_sha256', 'validation_projection_sha256', 'labels_sha256'))):
        raise ValueError('FROZEN_HUMAN_TRAINING_INPUT_IDENTITY_CHANGED')


def _training(value, identity, condition):
    if (not isinstance(value, dict) or value.get('train_reviews') != 794
            or value.get('validation_reviews') != 99 or value.get('test_reviews_opened') != 0
            or value.get('human_only') is not True or value.get('training_executed') is not True
            or value.get('train_sha256') != identity['train_sha256']
            or not _positive_int(value.get('optimizer_steps'))
            or not _positive_int(value.get('trainable_parameters'))
            or (condition == 'steamgauge_frozen_head_human' and value.get('encoder_frozen') is not True)):
        raise ValueError('REAL_HUMAN_TRAINING_RECEIPT_REQUIRED')


def _safe_files(value, required):
    if (not isinstance(value, dict) or not required <= set(value)
            or any(not isinstance(k, str) or Path(k).name != k
                   or Path(k).suffix not in ('.json', '.safetensors', '.md', '.npz')
                   or not s.HASH.fullmatch(str(v))
                   for k, v in value.items())):
        raise ValueError('SAFE_TRAINED_MODEL_FILES_REQUIRED')


def _model_receipt(root, condition, config_hash, report):
    if condition == 'steamgauge_frozen_head_human':
        ready, ready_hash = _json(root, 'model/READY.json')
        if (ready.get('schema') != 'review-steamgauge-frozen-head-model-v1'
                or report.get('model_ready_sha256') != ready_hash):
            raise ValueError('TRAINED_HEAD_MODEL_RECEIPT_CHANGED')
        _safe_files(ready.get('files'), {'head.npz', 'report.json'})
        model_report, model_hash = _json(root, 'model/report.json', ready, 'model/')
        if (model_report.get('schema') != ready['schema'] or model_report.get('run_sha256') != config_hash
                or any(model_report.get(key) != report.get(key) for key in (
                    'training_input_identity', 'baseline', 'training', 'synthetic', 'mocked_engine'))):
            raise ValueError('TRAINED_HEAD_REPORT_LINEAGE_CHANGED')
        return {'model_ready_sha256': ready_hash, 'model_report_sha256': model_hash,
                'safe_model_file_sha256': ready['files']}
    adapter = report.get('adapter', {})
    relative = adapter.get('path', '')
    if not isinstance(relative, str) or re.fullmatch(r'training/epoch-[1-9][0-9]*', relative) is None:
        raise ValueError('SAFE_ADAPTER_DIRECTORY_REQUIRED')
    ready, ready_hash = _json(root, relative + '/READY.json')
    if (ready.get('schema') != SPECS[condition]['schema']
            or adapter.get('ready_sha256') != ready_hash or adapter.get('files') != ready.get('files')):
        raise ValueError('TRAINED_ADAPTER_RECEIPT_CHANGED')
    _safe_files(ready.get('files'), {'adapter_config.json', 'adapter_model.safetensors'})
    train_ready, train_hash = _json(root, 'training/READY.json')
    prefix = relative.removeprefix('training/') + '/'
    if (train_ready.get('schema') != SPECS[condition]['schema']
            or report.get('training_ready_sha256') != train_hash
            or any(train_ready.get('files', {}).get(prefix + name) != checksum
                   for name, checksum in ready['files'].items())):
        raise ValueError('SELECTED_ADAPTER_NOT_BOUND_TO_TRAINING')
    trained, train_report_hash = _json(root, 'training/report.json', train_ready, 'training/')
    if (trained.get('schema') != SPECS[condition]['schema'] or trained.get('stage') != 'training'
            or trained.get('status') != 'PASS' or trained.get('run_sha256') != config_hash
            or any(trained.get(key) != report.get(key) for key in (
                'training_input_identity', 'baseline', 'training', 'synthetic', 'mocked_engine'))):
        raise ValueError('TRAINED_ADAPTER_REPORT_LINEAGE_CHANGED')
    return {'adapter': adapter, 'training_ready_sha256': train_hash,
            'training_report_sha256': train_report_hash}


def load_trained(root, condition, validation, mapping, expected, baseline, require_real=True):
    root = Path(root).absolute(); spec = SPECS[condition]
    if not root.exists():
        return _base(condition, 'NOT_FOUND'), {}
    if root.is_symlink() or not root.is_dir() or any(p.is_symlink() for p in root.parents):
        raise ValueError('REGULAR_TRAINED_RUN_REQUIRED')
    if not (root / 'evaluation/READY.json').is_file():
        return _base(condition, 'INCOMPLETE'), {}
    root_ready, root_hash = _json(root, 'READY.json')
    config, config_hash = _json(root, 'run.json', root_ready)
    result_ready, result_hash = _json(root, 'evaluation/READY.json')
    report, report_hash = _json(root, 'evaluation/report.json', result_ready, 'evaluation/')
    model = {'model_id': spec['model'], 'revision': spec['revision']}
    if (config.get('schema') != spec['schema'] or report.get('schema') != spec['schema']
            or root_ready.get('schema') != spec['schema'] or result_ready.get('schema') != spec['schema']
            or config.get('condition') != condition or report.get('condition') != condition
            or report.get('stage') != 'evaluation' or report.get('label_space') != 'leaf146'
            or config.get('model') != model or report.get('model') != model
            or report.get('run_sha256') != config_hash
            or report.get('identities') != config.get('identities')
            or not isinstance(report.get('identities'), dict)
            or any(report['identities'].get(k) != v for k, v in expected.items())
            or not isinstance(config.get('code_identity'), dict) or not config['code_identity']
            or any(not s.HASH.fullmatch(str(v)) for v in config['code_identity'].values())
            or report.get('code_identity') != config['code_identity']
            or config.get('api_requests') != 0 or report.get('api_requests') != 0
            or config.get('final_test_opened') is not False or report.get('final_test_opened') is not False
            or report.get('training_executed') is not True):
        raise ValueError('TRAINED_RUN_MODEL_OR_SOURCE_LINEAGE_CHANGED')
    if require_real and (report.get('synthetic') is not False or config.get('synthetic') is not False
                         or report.get('mocked_engine') is not False):
        raise ValueError('REAL_TRAINED_LOCAL_EVALUATION_REQUIRED')
    if report.get('identities') != baseline.get('identities'):
        raise ValueError('TRAINED_MODEL_MUST_PRESERVE_BASELINE_INPUT_IDENTITIES')
    if condition == 'qwen3_4b_lora_human':
        if (config.get('generation') != baseline.get('generation')
                or report.get('generation') != baseline.get('generation')
                or (require_real and report.get('gpu_inference_executed') is not True)):
            raise ValueError('TRAINED_QWEN_GENERATION_OR_RUNTIME_CHANGED')
    elif require_real and (report.get('actual_features_inferred') is not True
                           or report.get('head_inference_executed') is not True):
        raise ValueError('REAL_FROZEN_FEATURE_HEAD_EVALUATION_REQUIRED')
    identity = config.get('training_input_identity')
    _input_identity(identity, expected)
    if report.get('training_input_identity') != identity:
        raise ValueError('TRAINED_EVALUATION_INPUT_IDENTITY_CHANGED')
    _training(report.get('training'), identity, condition)
    source = config.get('baseline')
    source_expected = {'condition': spec['baseline'],
                       'run_sha256': baseline['input_sha256']['run.json'],
                       'result_ready_sha256': baseline['input_sha256']['run/READY.json']}
    if (baseline['status'] not in ('COMPLETE', 'PARTIAL_FAILURE') or not isinstance(source, dict)
            or source != report.get('baseline') or any(source.get(k) != v for k, v in source_expected.items())):
        raise ValueError('PRESERVED_PRETRAINED_BASELINE_LINEAGE_CHANGED')
    receipt = _model_receipt(root, condition, config_hash, report)
    payload = _read(root, 'evaluation/validation_predictions.jsonl', result_ready, 'evaluation/')
    records = [s.parse(x) for x in payload.decode('utf-8-sig').splitlines() if x.strip()]
    known = {x['key']: x for x in validation}
    if len(records) != 99 or len({x.get('key') for x in records}) != 99 or {x.get('key') for x in records} != set(known):
        raise ValueError('TRAINED_EVALUATION_EXPECTED_UNCHANGED_99_KEYS')
    success, errors = {}, Counter()
    for row in records:
        old = known[row['key']]
        if (row.get('split') != 'validation' or row.get('gold') != old['labels']
                or row.get('text_sha256') != old['text_sha256'] or type(row.get('ok')) is not bool
                or any(k in row for k in ('text', 'body', 'raw_output', 'raw_response'))):
            raise ValueError('TRAINED_REVIEW_TEXT_GOLD_OR_SPLIT_CHANGED')
        code = row.get('error_code')
        if row['ok']:
            if code is not None or row.get('status') == 'FAILED':
                raise ValueError('TRAINED_SUCCESS_FAILURE_CONTRADICTION')
            success[row['key']] = s._label_set(row.get('predicted'), set(mapping))
        else:
            if (row.get('predicted') is not None or not isinstance(code, str)
                    or re.fullmatch(r'[A-Z][A-Z0-9_]{2,100}', code) is None):
                raise ValueError('TRAINED_FAILURE_CANNOT_BECOME_EMPTY_LABELS')
            errors[code] += 1
    complete = len(success) == 99
    if (report.get('planned_reviews') != 99 or report.get('successful_reviews') != len(success)
            or report.get('coverage') != len(success) / 99
            or report.get('status') != ('PASS' if complete else 'PARTIAL_FAILURE')):
        raise ValueError('TRAINED_COVERAGE_CHANGED')
    selected = [x for x in validation if x['key'] in success]
    gold = [set(x['labels']) for x in selected]; pred = [success[x['key']] for x in selected]
    leaf = s.metric_sets(gold, pred, list(mapping)) if gold else None
    parent = s.metric_sets(s.project_sets(gold, mapping), s.project_sets(pred, mapping),
                           list(dict.fromkeys(mapping.values()))) if gold else None
    public = {**_base(condition, 'COMPLETE' if complete else 'PARTIAL_FAILURE'),
              'coverage': len(success) / 99, 'successes': len(success), 'failed': sum(errors.values()),
              'pending': 0, 'errors': dict(errors), 'model': model,
              'parent_24': parent if complete else None, 'leaf_146': leaf if complete else None,
              'successful_subset_parent_24': parent, 'successful_subset_leaf_146': leaf,
              'baseline': source, 'training': report['training'], 'training_input_identity': identity,
              'identities': report['identities'], 'code_identity': report['code_identity'],
              'safe_model_receipt': receipt, 'input_sha256': {'READY.json': root_hash,
                  'run.json': config_hash, 'evaluation/READY.json': result_hash,
                  'evaluation/report.json': report_hash, 'evaluation/validation_predictions.jsonl': s.digest(payload)}}
    return public, success


def compare(api_run, runs, qwen_run, steam_run, qwen_trained, steam_trained, taxonomy_path,
            anchors=None, require_real=True):
    anchors = s.MODEL_ANCHORS if anchors is None else anchors
    result = o.compare(api_run, runs, qwen_run, steam_run, taxonomy_path, anchors, require_real)
    mapping, _ = s.load_taxonomy(taxonomy_path)
    original = s.load_model(runs['V1'], 'V1', mapping, anchors, require_real)
    validation = o.p._validation_projection(original, runs['V1'])
    snapshot = o.p.read_api_snapshot(api_run, original['metadata'], validation, require_real)
    result['open_models_common_successful_subset_reference'] = result['common_successful_subset']
    for row in result['conditions']:
        row['open_models_common_subset_parent_24_reference'] = row.pop('common_subset_parent_24')
        row['open_models_common_subset_leaf_146_reference'] = row.pop('common_subset_leaf_146')
    predictions = {}; by_call = {x['call_id']: x for x in snapshot['records']}
    expected = {'dataset_sha256': s.DATASET_SHA256, 'taxonomy_sha256': s.TAXONOMY_SHA256,
                'v1_ready_sha256': original['public']['model_ready_sha256'],
                'validation_sha256': snapshot['run']['validation_sha256']}
    qwen_expected = {**expected, 'api_run_sha256': snapshot['input_hashes']['run.json'],
                    'api_plan_ready_sha256': snapshot['input_hashes']['inputs/READY.json'],
                    'gold_sha256': snapshot['plan']['gold_sha256'], 'keyset_sha256': snapshot['plan']['keyset_sha256']}
    baseline_roots = {'qwen3_4b_prompt': qwen_run, 'steamgauge_parent_transfer': steam_run}
    for row in result['conditions']:
        condition = row['condition']
        if row['family'] == 'local':
            predictions[condition] = {x['key']: set(x['predicted']) for x in o.p._saved_rows(runs[condition], row)} if row['status'] == 'SCORED' else {}
        elif row['family'] == 'api':
            predictions[condition] = {x['key']: set(by_call[x['call_id']]['labels']) for x in snapshot['entries']
                if x['condition'] == condition and x['call_id'] in by_call and by_call[x['call_id']]['ok']}
        else:
            again, values = o.load_open_run(baseline_roots[condition], condition, validation, mapping,
                qwen_expected if condition.startswith('qwen') else expected, snapshot['plan'], require_real)
            if again.get('input_sha256') != row.get('input_sha256'):
                raise ValueError('BASELINE_CHANGED_DURING_COMPARISON')
            predictions[condition] = values
    baseline_rows = {x['condition']: x for x in result['conditions']}
    for condition, root in (('qwen3_4b_lora_human', qwen_trained), ('steamgauge_frozen_head_human', steam_trained)):
        row, values = load_trained(root, condition, validation, mapping, expected,
                                  baseline_rows[SPECS[condition]['baseline']], require_real)
        result['conditions'].append(row); predictions[condition] = values
    required = [x['condition'] for x in result['conditions']]
    common = set.intersection(*(set(predictions[k]) for k in required))
    selected = [x for x in validation if x['key'] in common]
    gold = [set(x['labels']) for x in selected]
    for row in result['conditions']:
        pred = [predictions[row['condition']][x['key']] for x in selected]
        leaf = s.metric_sets(gold, pred, list(mapping)) if gold and row['label_space'] == 'leaf146' else None
        parents = s.project_sets(pred, mapping) if row['label_space'] == 'leaf146' else pred
        parent = s.metric_sets(s.project_sets(gold, mapping), parents, list(dict.fromkeys(mapping.values()))) if gold else None
        row.update(common_subset_leaf_146=leaf, common_subset_parent_24=parent, common_subset_reviews=len(selected))
    result.update(schema=SCHEMA, comparison_conditions=11, common_successful_subset={
        'reviews': len(selected), 'full_cohort_reviews': 99, 'excluded_reviews': 99 - len(selected),
        'cohort_sha256': s.digest(s.canonical(selected)), 'is_full_cohort': len(selected) == 99,
        'required_success_conditions': required,
        'selection': 'All eleven conditions must succeed for a review; same rows are scored for every condition.',
        'limit': 'Repeated development validation. Coverage and failures remain explicit; zero common rows have null metrics.'})
    result['limitations'] += ['Human-trained Qwen uses LoRA; SteamGauge uses frozen ONNX pooled features and a new146 head, not end-to-end fine-tuning.',
        'Only frozen human train794 fits the added models; validation99 selects/evaluates and final test remains unopened.',
        'Baseline and trained differences on this reused validation do not establish independent test gains or significance.']
    return result


def save(result, output, api_run, runs, qwen_run, steam_run, qwen_trained, steam_trained):
    output = Path(output).absolute()
    code = HERE.parent if (HERE.parent / 'ml/reviews').is_dir() else HERE
    sources = [api_run, *runs.values(), qwen_run, steam_run, qwen_trained, steam_trained]
    if (output.exists() or output.is_symlink() or any(x.is_symlink() for x in output.parents)
            or output.resolve().is_relative_to(code)
            or any(output.resolve().is_relative_to(Path(x).resolve())
                   or Path(x).resolve().is_relative_to(output.resolve()) for x in sources)):
        raise ValueError('NEW_PRIVATE_OUTPUT_OUTSIDE_CODE_AND_RUNS_REQUIRED')
    if not output.parent.is_dir():
        raise ValueError('OUTPUT_PARENT_DIRECTORY_REQUIRED')
    output.mkdir(mode=0o700)
    s._write_new(output / 'comparison.json', (s.canonical(result) + '\n').encode('utf-8'))
    table = io.StringIO(newline=''); writer = csv.writer(table)
    writer.writerow(['condition', 'family', 'status', 'model_id', 'revision', 'coverage', 'scope',
                     'reviews', 'precision', 'recall', 'micro_f1', 'exact_match', 'TP', 'FP', 'FN'])
    for row in result['conditions']:
        for scope in ('parent_24', 'successful_subset_parent_24', 'common_subset_parent_24',
                      'open_models_common_subset_parent_24_reference', 'api_only_common_subset_parent_24_reference'):
            metric = row.get(scope) or {}; model = row.get('model', {})
            model = model if isinstance(model, dict) else {}
            writer.writerow([row['condition'], row['family'], row['status'], model.get('model_id'), model.get('revision'),
                             row['coverage'], scope, metric.get('reviews'),
                             *(metric.get(k) for k in ('precision', 'recall', 'micro_f1', 'exact_match', 'tp', 'fp', 'fn'))])
    s._write_new(output / 'summary.csv', table.getvalue().encode('utf-8-sig'))
    s._write_new(output / 'READY.json', (s.canonical({'schema': SCHEMA, 'files': {
        p.name: s.digest(p.read_bytes()) for p in sorted(output.iterdir())}}) + '\n').encode('utf-8'))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api-run', default=o.p.DEFAULT_API_RUN)
    parser.add_argument('--v1-run', default=s.DEFAULT_RUNS['V1'])
    parser.add_argument('--v2-run', default=s.DEFAULT_RUNS['V2'])
    parser.add_argument('--candidate-run', default=s.DEFAULT_RUNS['cap5'])
    parser.add_argument('--qwen-run', default=o.DEFAULT_QWEN_RUN)
    parser.add_argument('--steamgauge-run', default=o.DEFAULT_STEAMGAUGE_RUN)
    parser.add_argument('--qwen-trained-run', default=DEFAULT_QWEN_TRAINED)
    parser.add_argument('--steamgauge-trained-run', default=DEFAULT_STEAM_TRAINED)
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    runs = {'V1': args.v1_run, 'V2': args.v2_run, 'cap5': args.candidate_run}
    taxonomy = HERE / 'taxonomy.json' if (HERE / 'taxonomy.json').is_file() else HERE.parent / 'ml/reviews/taxonomy.json'
    output = args.out or ('/data/youtopia-private/trained-open-model-comparison-' + datetime.now(ZoneInfo('Asia/Seoul')).strftime('%Y%m%d-%H%M%S-%fKST'))
    try:
        result = compare(args.api_run, runs, args.qwen_run, args.steamgauge_run, args.qwen_trained_run,
                         args.steamgauge_trained_run, taxonomy)
        result['scorer_sha256'] = s.digest(Path(__file__).read_bytes())
        save(result, output, args.api_run, runs, args.qwen_run, args.steamgauge_run,
             args.qwen_trained_run, args.steamgauge_trained_run)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        reason = str(exc); safe = reason if re.fullmatch(r'[A-Z][A-Z0-9_]{2,100}', reason) else 'INPUT_OR_OUTPUT_VALIDATION_FAILED'
        print('TRAINED_OPEN_MODEL_COMPARISON_FAILED: ' + safe, file=sys.stderr); return 2
    print('COMMON_SUCCESS_SUBSET:', result['common_successful_subset']['reviews'], '/ 99; same rows for all11')
    print('condition status coverage N precision recall micro_F1 exact_match')
    for row in result['conditions']:
        m = row.get('common_subset_parent_24') or {}
        values = ['N/A' if m.get(k) is None else f'{m[k] * 100:.2f}%' for k in ('precision', 'recall', 'micro_f1', 'exact_match')]
        print(row['condition'], row['status'], f"{row['coverage'] * 100:.2f}%", m.get('reviews', 0), *values)
    print('REPORT:', output)
    print('저장된 결과만 비교했습니다. 새 API 호출·추론·학습·최종시험 개봉0회입니다.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
