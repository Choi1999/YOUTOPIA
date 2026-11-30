"""Compare stored local, API, Qwen and SteamGauge validation predictions.

Standard library only. No bodies, weights, credentials, provider requests,
inference, training, threshold selection or final-test access are performed.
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
_spec = importlib.util.spec_from_file_location('open_models_parent_api', HERE / 'compare_review_parent_api_validation.py')
p = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(p)
s = p.s
SCHEMA = 'review-open-model-parent-validation-comparison-v1'
DEFAULT_QWEN_RUN = '/data/youtopia-private/run-qwen3-4b-validation-20261201'
DEFAULT_STEAMGAUGE_RUN = '/data/youtopia-private/run-steamgauge-validation-20261201'
SPECS = {
    'qwen3_4b_prompt': {'schema': 'review-qwen-validation-v1', 'label_space': 'leaf146',
                       'models': {'Qwen/Qwen3-4B-Instruct-2507': 'cdbee75f17c01a7cc42f958dc650907174af0554'}},
    'steamgauge_parent_transfer': {'schema': 'review-steamgauge-validation-v1', 'label_space': 'parent24',
        'models': {'Aureliolo/game-review-reader': 'c50298ecb7bc5dd5be74fe5af9f0a5a7daf9c696',
                   'Aureliolo/game-review-reader-small': 'cdaef258b8a2d848e131a5d355f676d11d8b34b4'}},
}
SUBJECT_PARENT = {
    'accessibility': 'USABILITY', 'atmosphere': None, 'audio': 'SOUND', 'bugs': 'TECHNICAL',
    'community': 'SOCIAL', 'compatibility': 'TECHNICAL', 'content': 'CONTENT', 'controls': 'USABILITY',
    'difficulty': 'BALANCE', 'gameplay': 'GAMEPLAY', 'genre': None, 'graphics': 'GRAPHICS',
    'language': 'OPERATIONS', 'licensing': None, 'mods': 'CONTENT', 'monetisation': 'MONETIZATION',
    'multiplayer': 'SOCIAL', 'offtopic': None, 'performance': 'TECHNICAL', 'policy': 'OPERATIONS',
    'price': 'MONETIZATION', 'story': 'STORY', 'tutorial': 'USABILITY', 'updates': 'OPERATIONS',
    'verdict': None, 'vr': None,
}
STEAM_ONNX_PINS = {
    'Aureliolo/game-review-reader': '885672915399ce06fe81fe7726647bc6d4768e1a7ce7af0b64f3ae33e2f96a76',
    'Aureliolo/game-review-reader-small': '9ae4fb5b2b7305b00f1c94bf2e59e24f5ddac4e4501653a8c50b0f06058c6d3d',
}
READABLE = {'READY.json', 'run.json', 'inputs/model_manifest.json', 'run/READY.json',
            'run/report.json', 'run/validation_predictions.jsonl'}


def _read(root, member, manifest=None):
    if member not in READABLE:
        raise ValueError('UNAPPROVED_OPEN_MODEL_COMPARISON_READ')
    path = Path(root).absolute() / member
    if (path.is_symlink() or any(x.is_symlink() for x in path.parents) or not path.is_file()
            or path.stat().st_size > 8 * 1024 * 1024):
        raise ValueError('REGULAR_BOUNDED_OPEN_MODEL_INPUT_REQUIRED')
    payload = path.read_bytes()
    if manifest is not None:
        name = member.removeprefix('run/') if member.startswith('run/') else member
        if s.digest(payload) != manifest.get('files', {}).get(name):
            raise ValueError('SEALED_OPEN_MODEL_MEMBER_CHANGED')
    return payload


def _json(root, member, manifest=None):
    payload = _read(root, member, manifest)
    return s.parse(payload.decode('utf-8-sig')), s.digest(payload)


def _base_row(condition, status):
    spec = SPECS[condition]
    return {'condition': condition, 'family': 'open_local', 'status': status,
            'label_space': spec['label_space'], 'full_cohort_reviews': 99, 'successes': 0,
            'coverage': 0., 'errors': {}, 'pending': 99, 'parent_24': None, 'leaf_146': None,
            'successful_subset_parent_24': None, 'successful_subset_leaf_146': None,
            'estimated_usage_cost_usd': None, 'actual_cost_usd': None,
            'local_operating_cost_status': 'UNMEASURED',
            'process_state': 'NOT_INSPECTED', 'subset_is_full_cohort': False}


def _model(value):
    return value['model'] if isinstance(value.get('model'), dict) else {
        'model_id': value.get('model'), 'revision': value.get('revision')}


def _check_lineage(root, condition, config, report, expected, source_plan, require_real):
    spec = SPECS[condition]
    model = _model(report)
    if (config.get('schema') != spec['schema'] or report.get('schema') != spec['schema']
            or report.get('condition') != condition or report.get('stage') != 'run'
            or report.get('label_space') != spec['label_space'] or _model(config) != model
            or model.get('model_id') not in spec['models']
            or model.get('revision') != spec['models'].get(model.get('model_id'))
            or not isinstance(config.get('code_identity'), dict) or not config['code_identity']
            or any(not isinstance(k, str) or not s.HASH.fullmatch(str(v))
                   for k, v in config['code_identity'].items())
            or report.get('code_identity') != config['code_identity']
            or report.get('identities') != config.get('identities')
            or not isinstance(report.get('identities'), dict)
            or any(report['identities'].get(k) != v for k, v in expected.items())
            or config.get('final_test_opened') is not False or config.get('api_requests') != 0
            or config.get('training_executed') is not False
            or report.get('final_test_opened') is not False or report.get('api_requests') != 0
            or report.get('training_executed') is not False):
        raise ValueError('OPEN_MODEL_SOURCE_MODEL_OR_RUN_LINEAGE_CHANGED')
    if require_real and (report.get('synthetic') is not False or report.get('mocked_engine') is not False
            or config.get('synthetic') is not False):
        raise ValueError('REAL_OPEN_MODEL_INFERENCE_REQUIRED')
    if condition == 'qwen3_4b_prompt':
        chosen = next(x for x in source_plan['conditions'] if x['id'] == 'openai_prompt')
        identities = report['identities']
        if (config.get('condition') != condition or config.get('source_api_condition') != 'openai_prompt'
                or report.get('source_api_condition') != 'openai_prompt'
                or identities.get('instructions_sha256') != chosen['instructions_sha256']
                or identities.get('definition_view_sha256') != source_plan['definition_view_sha256']
                or report.get('generation') != config.get('generation')
                or (require_real and report.get('gpu_inference_executed') is not True)):
            raise ValueError('QWEN_FROZEN_PROMPT_OR_GENERATION_CHANGED')
        ready, _ = _json(root, 'READY.json')
        manifest, manifest_hash = _json(root, 'inputs/model_manifest.json', ready)
        if (manifest.get('model_id') != model['model_id'] or manifest.get('revision') != model['revision']
                or not isinstance(manifest.get('cache_ready_sha256'), str)
                or not s.HASH.fullmatch(manifest['cache_ready_sha256'])
                or not isinstance(manifest.get('files'), dict) or not manifest['files']
                or any(not isinstance(v, dict) or not s.HASH.fullmatch(str(v.get('sha256', '')))
                       or type(v.get('bytes')) is not int or v['bytes'] < 1 for v in manifest['files'].values())):
            raise ValueError('QWEN_PINNED_MODEL_MANIFEST_CHANGED')
        extra = {'model_manifest_sha256': manifest_hash, 'cache_ready_sha256': manifest['cache_ready_sha256'],
                 'generation': config['generation'], 'source_api_condition': 'openai_prompt',
                 'comparison_limit': 'Greedy local decoding differs from provider JSON-schema decoding.'}
    else:
        source = report.get('source_mapping', {})
        mapping_value = {'policy_version': 'steamgauge-mechanical-claims-parent-union-v1',
                         'subject_parent': SUBJECT_PARENT, 'unsupported_parents': ['CHARACTER']}
        if (source != config.get('source_mapping') or source != mapping_value
                or report.get('source_mapping_sha256') != s.digest(s.canonical(mapping_value))
                or config.get('source_mapping_sha256') != report.get('source_mapping_sha256')
                or report.get('unsupported_parents') != ['CHARACTER']
                or report.get('model_files') != config.get('model_files')
                or not isinstance(report.get('model_files'), dict)
                or report['model_files'].get('model.onnx') != STEAM_ONNX_PINS[model['model_id']]
                or (require_real and report.get('model_inference_executed') is not True)):
            raise ValueError('STEAMGAUGE_NATIVE_MAPPING_OR_MODEL_CHANGED')
        extra = {'source_mapping': source, 'source_mapping_sha256': report['source_mapping_sha256'], 'unsupported_parents': ['CHARACTER'],
                 'model_files': report['model_files'], 'leaf_predictions_available': False,
                 'comparison_limit': 'Native 26 subjects transfer to project parents; unsupported gold remains in recall denominator.'}
    return {'model': model, 'code_identity': report['code_identity'], 'identities': report['identities'], **extra}


def load_open_run(root, condition, validation, mapping, expected, source_plan, require_real=True):
    """Read only sealed metadata and cached labels; keep failures outside metrics."""
    root = Path(root).absolute()
    if not root.exists():
        return _base_row(condition, 'NOT_FOUND'), {}
    if not root.is_dir() or root.is_symlink() or any(x.is_symlink() for x in root.parents):
        raise ValueError('REGULAR_OPEN_MODEL_RUN_REQUIRED')
    if not (root / 'run/READY.json').exists():
        return _base_row(condition, 'INCOMPLETE'), {}
    ready, ready_hash = _json(root, 'READY.json')
    config, config_hash = _json(root, 'run.json', ready)
    result_ready, result_hash = _json(root, 'run/READY.json')
    spec = SPECS[condition]
    if ready.get('schema') != spec['schema'] or result_ready.get('schema') != spec['schema']:
        raise ValueError('OPEN_MODEL_READY_SCHEMA_CHANGED')
    report, report_hash = _json(root, 'run/report.json', result_ready)
    if report.get('run_sha256') != config_hash:
        raise ValueError('OPEN_MODEL_REPORT_CONFIG_CHANGED')
    receipt = _check_lineage(root, condition, config, report, expected, source_plan, require_real)
    payload = _read(root, 'run/validation_predictions.jsonl', result_ready)
    records = [s.parse(x) for x in payload.decode('utf-8-sig').splitlines() if x.strip()]
    known = {x['key']: x for x in validation}
    if len(records) != 99 or len({x.get('key') for x in records}) != 99 or {x.get('key') for x in records} != set(known):
        raise ValueError('OPEN_MODEL_EXPECTED_UNCHANGED_99_REVIEW_KEYS')
    allowed = set(mapping) if spec['label_space'] == 'leaf146' else set(mapping.values())
    successes, errors = {}, Counter()
    for row in records:
        before = known[row['key']]
        if (row.get('text_sha256') != before['text_sha256'] or row.get('gold') != before['labels']
                or row.get('split') != 'validation' or type(row.get('ok')) is not bool
                or any(k in row for k in ('text', 'body', 'raw_output', 'raw_response'))):
            raise ValueError('OPEN_MODEL_REVIEW_GOLD_SPLIT_OR_TEXT_CHANGED')
        code = row.get('error_code')
        if row['ok']:
            if code is not None or row.get('status') == 'FAILED':
                raise ValueError('OPEN_MODEL_SUCCESS_FAILURE_CONTRADICTION')
            successes[row['key']] = s._label_set(row.get('predicted'), allowed)
        else:
            if (row.get('predicted') is not None or not isinstance(code, str)
                    or re.fullmatch(r'[A-Z][A-Z0-9_]{2,100}', code) is None):
                raise ValueError('OPEN_MODEL_FAILURE_CANNOT_BECOME_EMPTY_LABELS')
            errors[code] += 1
    selected = [x for x in validation if x['key'] in successes]
    gold = [set(x['labels']) for x in selected]
    pred = [successes[x['key']] for x in selected]
    parent_pred = s.project_sets(pred, mapping) if spec['label_space'] == 'leaf146' else pred
    parent = s.metric_sets(s.project_sets(gold, mapping), parent_pred, list(dict.fromkeys(mapping.values()))) if gold else None
    leaf = s.metric_sets(gold, pred, list(mapping)) if gold and spec['label_space'] == 'leaf146' else None
    if (report.get('planned_reviews', report.get('reviews')) != 99
            or report.get('successful_reviews') != len(successes)
            or report.get('coverage') != len(successes) / 99
            or report.get('status') != ('PASS' if len(successes) == 99 else 'PARTIAL_FAILURE')):
        raise ValueError('OPEN_MODEL_COVERAGE_CHANGED')
    complete = len(successes) == 99
    public = {**_base_row(condition, 'COMPLETE' if complete else 'PARTIAL_FAILURE'), **receipt,
              'successes': len(successes), 'pending': 0, 'failed': sum(errors.values()),
              'coverage': len(successes) / 99, 'errors': dict(errors), 'subset_is_full_cohort': complete,
              'parent_24': parent if complete else None, 'leaf_146': leaf if complete else None,
              'successful_subset_parent_24': parent, 'successful_subset_leaf_146': leaf,
              'input_sha256': {'READY.json': ready_hash, 'run.json': config_hash,
                               'run/READY.json': result_hash, 'run/report.json': report_hash,
                               'run/validation_predictions.jsonl': s.digest(payload)}}
    return public, successes


def compare(api_run, runs, qwen_run, steamgauge_run, taxonomy_path, anchors=None, require_real=True):
    anchors = s.MODEL_ANCHORS if anchors is None else anchors
    result = p.compare(api_run, runs, taxonomy_path, anchors, require_real)
    mapping, _ = s.load_taxonomy(taxonomy_path)
    original = s.load_model(runs['V1'], 'V1', mapping, anchors, require_real)
    validation = p._validation_projection(original, runs['V1'])
    snapshot = p.read_api_snapshot(api_run, original['metadata'], validation, require_real)
    # Preserve the earlier API-only success cohort before replacing the common scope.
    result['api_only_common_successful_subset_reference'] = result['common_successful_subset']
    for row in result['conditions']:
        row['api_only_common_subset_parent_24_reference'] = row.pop('common_subset_parent_24')
        row['api_only_common_subset_leaf_146_reference'] = row.pop('common_subset_leaf_146')
    by_call = {x['call_id']: x for x in snapshot['records']}
    predictions = {}
    for row in result['conditions']:
        identity = row['condition']
        if row['family'] == 'local':
            predictions[identity] = ({x['key']: set(x['predicted']) for x in p._saved_rows(runs[identity], row)}
                                     if row['status'] == 'SCORED' else {})
        else:
            predictions[identity] = {x['key']: set(by_call[x['call_id']]['labels'])
                for x in snapshot['entries'] if x['condition'] == identity and x['call_id'] in by_call
                and by_call[x['call_id']]['ok']}
        row['label_space'] = 'leaf146'
    expected = {'dataset_sha256': s.DATASET_SHA256, 'taxonomy_sha256': s.TAXONOMY_SHA256,
                'v1_ready_sha256': original['public']['model_ready_sha256'],
                'validation_sha256': snapshot['run']['validation_sha256']}
    qwen_expected = {**expected, 'api_run_sha256': snapshot['input_hashes']['run.json'],
                     'api_plan_ready_sha256': snapshot['input_hashes']['inputs/READY.json'],
                     'gold_sha256': snapshot['plan']['gold_sha256'], 'keyset_sha256': snapshot['plan']['keyset_sha256']}
    for condition, root, expected_ids in (('qwen3_4b_prompt', qwen_run, qwen_expected),
                                         ('steamgauge_parent_transfer', steamgauge_run, expected)):
        row, values = load_open_run(root, condition, validation, mapping, expected_ids, snapshot['plan'], require_real)
        result['conditions'].append(row); predictions[condition] = values
    required = [*p.c.CONDITIONS, *SPECS]
    common = set.intersection(*(set(predictions[k]) for k in required))
    selected = [x for x in validation if x['key'] in common]
    gold = [set(x['labels']) for x in selected]
    for row in result['conditions']:
        available = predictions[row['condition']]
        pred = [available[x['key']] for x in selected] if common <= set(available) else None
        leaf = (s.metric_sets(gold, pred, list(mapping))
                if gold and pred is not None and row['label_space'] == 'leaf146' else None)
        parent_pred = (s.project_sets(pred, mapping) if row['label_space'] == 'leaf146' else pred) if pred is not None else None
        parent = (s.metric_sets(s.project_sets(gold, mapping), parent_pred, list(dict.fromkeys(mapping.values())))
                  if gold and parent_pred is not None else None)
        row.update(common_subset_leaf_146=leaf, common_subset_parent_24=parent,
                   common_subset_reviews=len(selected) if pred is not None else 0)
    result.update(schema=SCHEMA, comparison_conditions=9, common_successful_subset={
        'reviews': len(selected), 'full_cohort_reviews': 99, 'excluded_reviews': 99 - len(selected),
        'cohort_sha256': s.digest(s.canonical(selected)), 'is_full_cohort': len(selected) == 99,
        'required_success_conditions': required,
        'selection': 'Intersection of successful review keys across API4, Qwen and SteamGauge; same rows for all nine conditions.',
        'cost_scope': 'API costs retain original 99 attempts per condition; local operating costs unmeasured.',
        'limit': 'Development success subset; original coverage/failures stay visible. Zero common rows have null metrics.'})
    result['limitations'] += [
        'SteamGauge has native 26 subjects, mechanical claims and parent-only cross-taxonomy mapping; no invented leaf labels.',
        'CHARACTER and other unsupported opinions remain false negatives, never removed from scoring.',
        'Qwen uses frozen guided instructions but local greedy generation; segmentation, ontology and decoder differ across models.',
        'This is a capability comparison on reused validation, not an isolated causal test or final-test accuracy.']
    return result


def save(result, output, api_run, runs, qwen_run, steamgauge_run):
    output = Path(output).absolute()
    code = HERE.parent if (HERE.parent / 'ml/reviews').is_dir() else HERE
    sources = [api_run, *runs.values(), qwen_run, steamgauge_run]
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
    writer.writerow(['condition', 'family', 'status', 'model_id', 'revision', 'coverage', 'scope', 'reviews',
                     'precision', 'recall', 'micro_f1', 'exact_match', 'TP', 'FP', 'FN', 'estimated_usage_cost_usd'])
    for row in result['conditions']:
        for scope in ('parent_24', 'successful_subset_parent_24', 'common_subset_parent_24',
                      'api_only_common_subset_parent_24_reference'):
            metric = row.get(scope) or {}; model = row.get('model', {})
            model = model if isinstance(model, dict) else {}
            writer.writerow([row['condition'], row['family'], row['status'], model.get('model_id'), model.get('revision'),
                             row['coverage'], scope, metric.get('reviews'),
                             *(metric.get(k) for k in ('precision', 'recall', 'micro_f1', 'exact_match', 'tp', 'fp', 'fn')),
                             row.get('estimated_usage_cost_usd')])
    s._write_new(output / 'summary.csv', table.getvalue().encode('utf-8-sig'))
    s._write_new(output / 'READY.json', (s.canonical({'schema': SCHEMA, 'files': {
        x.name: s.digest(x.read_bytes()) for x in sorted(output.iterdir())}}) + '\n').encode('utf-8'))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api-run', default=p.DEFAULT_API_RUN)
    parser.add_argument('--v1-run', default=s.DEFAULT_RUNS['V1'])
    parser.add_argument('--v2-run', default=s.DEFAULT_RUNS['V2'])
    parser.add_argument('--candidate-run', default=s.DEFAULT_RUNS['cap5'])
    parser.add_argument('--qwen-run', default=DEFAULT_QWEN_RUN)
    parser.add_argument('--steamgauge-run', default=DEFAULT_STEAMGAUGE_RUN)
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    runs = {'V1': args.v1_run, 'V2': args.v2_run, 'cap5': args.candidate_run}
    sibling = HERE / 'taxonomy.json'
    taxonomy = sibling if sibling.is_file() else HERE.parent / 'ml/reviews/taxonomy.json'
    out = args.out or ('/data/youtopia-private/open-model-comparison-' + datetime.now(ZoneInfo('Asia/Seoul')).strftime('%Y%m%d-%H%M%S-%fKST'))
    try:
        result = compare(args.api_run, runs, args.qwen_run, args.steamgauge_run, taxonomy)
        result['scorer_sha256'] = s.digest(Path(__file__).read_bytes())
        save(result, out, args.api_run, runs, args.qwen_run, args.steamgauge_run)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        reason = str(exc)
        safe = reason if re.fullmatch(r'[A-Z][A-Z0-9_]{2,100}', reason) else 'INPUT_OR_OUTPUT_VALIDATION_FAILED'
        print('OPEN_MODEL_COMPARISON_FAILED: ' + safe, file=sys.stderr)
        return 2
    print('COMMON_SUCCESS_SUBSET:', result['common_successful_subset']['reviews'], '/ 99; same reviews for every condition')
    print('condition status coverage N precision recall micro_F1 exact_match')
    for row in result['conditions']:
        metric = row.get('common_subset_parent_24') or {}
        values = ['N/A' if metric.get(k) is None else f'{metric[k] * 100:.2f}%'
                  for k in ('precision', 'recall', 'micro_f1', 'exact_match')]
        print(row['condition'], row['status'], f"{row['coverage'] * 100:.2f}%", metric.get('reviews', 0), *values)
    print('REPORT:', out)
    print('저장된 예측만 비교했습니다. 추가 API 호출·추론·학습·최종시험 개봉0회입니다.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
