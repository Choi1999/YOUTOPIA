"""Offline 24-parent scoring for sealed local models and four stored API conditions.

No review bodies, credentials, model weights, training/test rows, inference or
provider requests. Original runner modules are imported only for pure validation
and pricing/coverage calculations; their execution stages are never called.
"""
import argparse
import csv
from datetime import datetime
import importlib.util
import io
import math
from pathlib import Path
import re
import sqlite3
import sys
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent


def _module(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


s = _module('parent_api_scoring', 'score_review_parent_polarity.py')
c = _module('parent_api_saved_comparison', 'compare_review_api_validation.py')
a = _module('parent_api_pure_run_validation', 'run_review_api_validation.py')
SCHEMA = 'review-parent-api-validation-comparison-v1'
DEFAULT_API_RUN = '/data/youtopia-private/run-r3-api-validation-20261129'
MEMBERS = {'run.json', 'RUN_SHA256.json', 'inputs/READY.json', 'inputs/plan.json',
           'inputs/config.json', 'inputs/input_plan.json', 'inputs/descriptions.json',
           'budget_binding.json', 'budget.sqlite.receipt.json', 'READY.json', 'descriptions.json', 'report.json'}


def _read(root, member):
    if member not in MEMBERS:
        raise ValueError('UNAPPROVED_PARENT_API_READ')
    path = Path(root).absolute() / member
    if (path.is_symlink() or any(parent.is_symlink() for parent in path.parents)
            or not path.is_file() or path.stat().st_size > 8 * 1024 * 1024):
        raise ValueError('REGULAR_BOUNDED_PARENT_API_INPUT_REQUIRED')
    payload = path.read_bytes()
    return s.parse(payload.decode('utf-8-sig')), s.digest(payload)


def _member(root, name, manifest):
    value, checksum = _read(root, name)
    relative = name.removeprefix('inputs/') if name.startswith('inputs/') else name
    if checksum != manifest.get('files', {}).get(relative):
        raise ValueError('SEALED_PARENT_API_MEMBER_CHANGED')
    return value, checksum


def _journal(root, run, entries):
    """Consistent read-only SQL snapshot. Never calls Budget._open() (rw)."""
    root = Path(root).absolute(); path = root / 'budget.sqlite'
    receipt, receipt_hash = _read(root, 'budget.sqlite.receipt.json')
    binding, binding_hash = _read(root, 'budget_binding.json')
    if (receipt_hash != run['budget_receipt_sha256'] or binding_hash != run['budget_binding_sha256']
            or receipt.get('schema') != 'review-api-budget-v1'
            or receipt.get('max_calls') != run['max_calls']
            or binding != {'uuid': receipt.get('uuid'), 'max_calls': run['max_calls'],
                           'plan_ready_sha256': run['plan_ready_sha256']}
            or path.is_symlink() or any(parent.is_symlink() for parent in path.parents)
            or not path.is_file() or path.stat().st_size > 32 * 1024 * 1024):
        raise ValueError('BUDGET_STATE_UNAVAILABLE')
    connection = None
    try:
        connection = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=5)
        connection.execute('PRAGMA query_only=ON')
        connection.execute('BEGIN')
        metadata = connection.execute('SELECT uuid,max_calls FROM metadata').fetchall()
        if metadata != [(receipt['uuid'], receipt['max_calls'])]:
            raise ValueError('BUDGET_STATE_UNAVAILABLE')
        saved = connection.execute('SELECT id,status,result FROM requests ORDER BY id').fetchall()
    except sqlite3.Error:
        raise ValueError('BUDGET_STATE_UNAVAILABLE') from None
    finally:
        if connection is not None:
            connection.close()
    by_id = {entry['call_id']: entry for entry in entries}
    if len(by_id) != len(entries) or len(saved) > run['max_calls']:
        raise ValueError('BUDGET_PLAN_BINDING_CHANGED')
    results, unknown = [], []
    for identity, state, value in saved:
        if identity not in by_id or state not in ('RESERVED', 'COMPLETE', 'FAILED'):
            raise ValueError('UNPLANNED_OR_INVALID_API_RESERVATION')
        if state == 'RESERVED':
            if value is not None:
                raise ValueError('INVALID_DURABLE_API_RESULT')
            unknown.append(identity); continue
        if not isinstance(value, str) or len(value) > 1024 * 1024:
            raise ValueError('INVALID_DURABLE_API_RESULT')
        result = s.parse(value)
        if (not isinstance(result, dict) or result.get('call_id') != identity
                or type(result.get('ok')) is not bool or (state == 'COMPLETE') is not result['ok']
                or (not result['ok'] and result.get('labels') is not None)):
            raise ValueError('INVALID_DURABLE_API_RESULT')
        code = result.get('error_code')
        if code is not None and (not isinstance(code, str) or re.fullmatch(r'[A-Z][A-Z0-9_]{2,100}', code) is None):
            raise ValueError('UNSAFE_API_ERROR_CODE')
        results.append(result)
    present = {row['call_id'] for row in results} | set(unknown)
    return results, unknown, [row['call_id'] for row in entries if row['call_id'] not in present], {
        'max_calls': run['max_calls'], 'reserved_calls': len(saved),
        'remaining_calls': run['max_calls'] - len(saved),
        'reserved_estimated_usd': sum(by_id[identity]['reserved_estimated_usd'] for identity, _, _ in saved),
        'actual_cost_usd': None, 'actual_charge_status': 'UNVERIFIED'}


def read_api_snapshot(root, metadata, validation, require_real=True):
    """Validate saved identities without opening either validation-body member."""
    root = Path(root).absolute()
    run, run_hash = _read(root, 'run.json')
    anchor, _ = _read(root, 'RUN_SHA256.json')
    manifest, manifest_hash = _read(root, 'inputs/READY.json')
    if (run.get('schema') != a.SCHEMA or anchor != {'run_json_sha256': run_hash}
            or manifest_hash != run.get('plan_ready_sha256')
            or run.get('dataset_sha256') != s.DATASET_SHA256
            or run.get('labels') != metadata['labels']
            or run.get('label_schema_sha256') != metadata['label_schema_sha256']
            or run.get('final_test_opened') is not False
            or run.get('synthetic') is not metadata.get('synthetic')):
        raise ValueError('API_FROZEN_RUN_OR_DATASET_CHANGED')
    if run.get('code_identity', {}).get('api_runner_sha256') != s.digest(Path(a.__file__).read_bytes()):
        raise ValueError('ORIGINAL_API_RUNNER_CHANGED')
    if require_real and run.get('synthetic') is not False:
        raise ValueError('REAL_API_ARTIFACT_REQUIRED')
    plan, _ = _member(root, 'inputs/plan.json', manifest)
    config, _ = _member(root, 'inputs/config.json', manifest)
    entries, _ = _member(root, 'inputs/input_plan.json', manifest)
    descriptions, _ = _member(root, 'inputs/descriptions.json', manifest)
    a._config(config, 4 * len(validation))
    dataset_ready, dataset_hash = _read(run['dataset'], 'READY.json')
    if (dataset_hash != s.DATASET_SHA256 or dataset_ready.get('metadata') != metadata
            or run.get('validation_sha256') != dataset_ready.get('files', {}).get('validation.jsonl')
            or plan.get('validation_sha256') != run.get('validation_sha256')
            or plan.get('schema') != 'review-api-validation-plan-v1'
            or plan.get('dataset_sha256') != run['dataset_sha256']
            or plan.get('labels') != run['labels'] or plan.get('label_schema_sha256') != run['label_schema_sha256']
            or plan.get('synthetic') is not run['synthetic'] or plan.get('validation_reviews') != 99
            or plan.get('final_test_opened') is not False
            or plan.get('definition_view_sha256') != s.digest(s.canonical(descriptions))
            or any(run.get(key) != value for key, value in config.items() if key != 'schema')
            or len(entries) != run['max_calls']
            or [row['id'] for row in plan.get('conditions', [])] != list(a.CONDITIONS)):
        raise ValueError('API_FROZEN_PLAN_OR_CONFIGURATION_CHANGED')
    for condition in plan['conditions']:
        provider, feature = a.CONDITIONS[condition['id']]
        if (condition.get('provider') != provider or condition.get('feature') != feature
                or condition.get('model') != config['models'][provider]
                or not isinstance(condition.get('instructions'), str)
                or condition.get('instructions_sha256') != s.digest(condition['instructions'])):
            raise ValueError('API_FROZEN_CONDITION_CHANGED')
    for entry in entries:
        if (not isinstance(entry.get('call_id'), str) or not s.HASH.fullmatch(entry['call_id'])
                or type(entry.get('reserved_estimated_usd')) not in (int, float)
                or not math.isfinite(entry['reserved_estimated_usd']) or entry['reserved_estimated_usd'] < 0):
            raise ValueError('API_CALL_PLAN_CHANGED')
        condition = next((row for row in plan['conditions'] if row['id'] == entry.get('condition')), None)
        if condition is None or entry.get('provider') != condition['provider']:
            raise ValueError('API_CALL_PROVIDER_CHANGED')
        item = {key: entry[key] for key in ('condition', 'provider', 'requested_model', 'key', 'text_sha256',
                                            'gold', 'gold_sha256', 'prompt_sha256', 'definition_view_sha256')}
        expected = s.digest(s.canonical({'dataset': run['dataset_sha256'], 'keyset': run['keyset_sha256'], **item}))
        if entry['call_id'] != expected:
            raise ValueError('API_CALL_ID_CHANGED')
    results, unknown, pending, budget = _journal(root, run, entries)
    snapshot = {'run': run, 'plan': plan, 'entries': entries, 'records': results,
                'unknown_call_ids': unknown, 'pending_call_ids': pending, 'budget': budget}
    # Original helper validates complete cohort/gold/prompt lineage and safe
    # usage, cost, failure and coverage semantics on this body-free projection.
    c._api_rows(snapshot, metadata, s.DATASET_SHA256, validation)
    for result in results:
        usage = result.get('usage')
        if usage is not None:
            estimate, status = a._cost_estimate(result['provider'], usage, config['pricing_usd'][result['provider']])
            s._same(result.get('estimated_usage_cost_usd'), estimate)
            if result.get('cost_estimation_status') != status:
                raise ValueError('API_COST_RATE_OR_USAGE_BINDING_CHANGED')
        elif result.get('estimated_usage_cost_usd') is not None:
            raise ValueError('API_COST_WITHOUT_USAGE')
    snapshot['input_hashes'] = {'run.json': run_hash, 'inputs/READY.json': manifest_hash,
                                'budget_binding.json': run['budget_binding_sha256'],
                                'budget.sqlite.receipt.json': run['budget_receipt_sha256']}
    return snapshot


def _saved_rows(run, receipt):
    """Read only the already-verified prediction member, preserving gold order."""
    model = Path(run) / 'model'
    ready = s.input_bytes(model / 'READY.json')
    if s.digest(ready) != receipt['model_ready_sha256']:
        raise ValueError('LOCAL_MODEL_CHANGED_DURING_COMPARISON')
    payload = s._sealed(model, s.parse(ready.decode('utf-8-sig')), 'validation_predictions.jsonl')
    if s.digest(payload) != receipt['input_sha256']['validation_predictions.jsonl']:
        raise ValueError('LOCAL_PREDICTIONS_CHANGED_DURING_COMPARISON')
    return [s.parse(line) for line in payload.decode('utf-8-sig').splitlines() if line.strip()]


def _validation_projection(value, run):
    # The original API plan hashes the original gold LIST. Sorting a set here
    # would change the digest even when the semantic labels are identical.
    return [{'key': row['key'], 'text_sha256': row['text_sha256'], 'labels': row['gold']}
            for row in _saved_rows(run, value['public'])]


def _common_subset(conditions, snapshot, validation, runs, mapping, labels):
    by_call = {row['call_id']: row for row in snapshot['records']}
    predicted_by_condition = {}
    for identity in c.CONDITIONS:
        predicted_by_condition[identity] = {
            entry['key']: set(by_call[entry['call_id']]['labels'])
            for entry in snapshot['entries'] if entry['condition'] == identity
            and entry['call_id'] in by_call and by_call[entry['call_id']]['ok']}
    common = set.intersection(*(set(rows) for rows in predicted_by_condition.values()))
    selected = [row for row in validation if row['key'] in common]
    gold = [set(row['labels']) for row in selected]
    parent_labels = list(dict.fromkeys(mapping.values()))
    for row in conditions:
        identity = row['condition']
        if row['family'] == 'local':
            predictions = ({record['key']: set(record['predicted'])
                            for record in _saved_rows(runs[identity], row)}
                           if row['status'] == 'SCORED' else None)
        else:
            predictions = predicted_by_condition[identity]
        pred = [predictions[record['key']] for record in selected] if predictions is not None else []
        row['common_subset_leaf_146'] = s.metric_sets(gold, pred, labels) if gold and predictions is not None else None
        row['common_subset_parent_24'] = s.metric_sets(s.project_sets(gold, mapping), s.project_sets(pred, mapping),
                                                     parent_labels) if gold and predictions is not None else None
        row['common_subset_reviews'] = len(selected)
    return {'reviews': len(selected), 'full_cohort_reviews': 99, 'excluded_reviews': 99 - len(selected),
            'cohort_sha256': s.digest(s.canonical(selected)),
            'selection': 'Intersection of successful review keys across all four API conditions; same rows for every model.',
            'is_full_cohort': len(selected) == 99,
            'cost_scope': 'Costs retain the original 99 planned attempts per API condition, not this successful subset.',
            'limit': 'Post-hoc common-success development subset; report original coverage/failures separately.'}


def _description_identity(run, expected_hash, expected_policy):
    model = Path(run) / 'model'
    manifest, _ = _read(model, 'READY.json')
    descriptions, _ = _member(model, 'descriptions.json', manifest)
    report, _ = _member(model, 'report.json', manifest)
    if (s.digest(s.canonical(descriptions)) != expected_hash
            or report.get('description_rendering_policy') != expected_policy):
        raise ValueError('API_V2_CAP5_COMMON_DEFINITION_VIEW_CHANGED')


def compare(api_run, runs, taxonomy_path, anchors=None, require_real=True):
    anchors = s.MODEL_ANCHORS if anchors is None else anchors
    result = s.run_evaluation(runs, taxonomy_path, anchors, require_real)
    mapping, _ = s.load_taxonomy(taxonomy_path)
    local = s.load_model(runs['V1'], 'V1', mapping, anchors, require_real)
    validation = _validation_projection(local, runs['V1']); metadata = local['metadata']
    snapshot = read_api_snapshot(api_run, metadata, validation, require_real)
    plan = snapshot['plan']
    for family in ('V2', 'cap5'):
        if result['models'].get(family, {}).get('status') == 'SCORED':
            _description_identity(runs[family], plan['definition_view_sha256'], plan.get('definition_view_policy'))
    conditions = []
    for identity, model in result['models'].items():
        complete = model['status'] == 'SCORED'
        conditions.append({'condition': identity, 'family': 'local', 'coverage': 1. if complete else 0.,
                           'full_cohort_reviews': 99, **model})
    by_call = {record['call_id']: record for record in snapshot['records']}
    for row in c._api_rows(snapshot, metadata, s.DATASET_SHA256, validation):
        gold, predicted = [], []
        for entry in (e for e in snapshot['entries'] if e['condition'] == row['condition']):
            record = by_call.get(entry['call_id'])
            if record and record['ok']:
                gold.append(set(entry['gold'])); predicted.append(set(record['labels']))
        leaf = s.metric_sets(gold, predicted, metadata['labels']) if gold else None
        parent = s.metric_sets(s.project_sets(gold, mapping), s.project_sets(predicted, mapping),
                               list(dict.fromkeys(mapping.values()))) if gold else None
        complete = row['coverage'] == 1.
        conditions.append({**row, 'full_cohort_reviews': 99,
                           'leaf_146': leaf if complete else None, 'parent_24': parent if complete else None,
                           'successful_subset_leaf_146': leaf, 'successful_subset_parent_24': parent,
                           'subset_is_full_cohort': complete})
    common = _common_subset(conditions, snapshot, validation, runs, mapping, metadata['labels'])
    versions = {}
    for provider in ('openai', 'gemini'):
        values = {v for row in conditions if row['family'] == 'api' and row['condition'].startswith(provider + '_')
                  for v in row['response_models']}
        versions[provider] = {'response_models': sorted(values), 'consistent': len(values) == 1 if values else None}
    return {'schema': SCHEMA, 'primary_scoring': 'parent_polarity_24',
            'created_at_kst': datetime.now(ZoneInfo('Asia/Seoul')).isoformat(),
            'dataset_sha256': result['dataset_sha256'], 'taxonomy_sha256': result['taxonomy_sha256'],
            'validation_reviews': 99, 'cohort_alignment_sha256': result['cohort_alignment_sha256'],
            'parent_names': result['parent_names'], 'conditions': conditions,
            'common_successful_subset': common,
            'api_input_sha256': snapshot['input_hashes'], 'api_budget_snapshot': snapshot['budget'],
            'api_definition_view_sha256': plan['definition_view_sha256'],
            'api_definition_view_policy': plan.get('definition_view_policy'),
            'explicit_api_pricing_usd': snapshot['run']['pricing_usd'],
            'provider_version_consistency': versions, 'facts': result['facts'],
            'economics': c._economics([], None), 'actual_cost_usd': None,
            'cost_binding': 'Original pure pricing helper recomputed persisted usage with frozen config rates; '
                            'invoice cost and local serving cost remain unverified. Four research conditions are not one production API cost.',
            'synthetic_regression_only': metadata['synthetic'],
            'real_api_verified': all(row.get('real_api_verified') is True for row in conditions if row['family'] == 'api'),
            'interpretation': result['interpretation'],
            'limitations': ['Same stored 146-output decisions projected to 24 parents; not training improvement.',
                            'Partial API subsets are not the full 99-review comparison; failures never become empty labels.',
                            'V1 used its historical description view; API, V2 and cap5 retain the same generic v2 view.',
                            'No threshold/model reselection, independent final-test evidence, statistical significance or savings winner.',
                            'Original body members are not opened; comparison checks their saved digests and saved prediction identities.']}


def save(result, output, api_run, runs):
    output = Path(output).absolute()
    code = HERE.parent if (HERE.parent / 'ml/reviews').is_dir() else HERE
    if (output.exists() or output.is_symlink() or any(parent.is_symlink() for parent in output.parents)
            or output.resolve().is_relative_to(code)
            or any(output.resolve().is_relative_to(Path(path).resolve())
                   or Path(path).resolve().is_relative_to(output.resolve()) for path in [api_run, *runs.values()])):
        raise ValueError('NEW_PRIVATE_OUTPUT_OUTSIDE_CODE_AND_RUNS_REQUIRED')
    if not output.parent.is_dir():
        raise ValueError('OUTPUT_PARENT_DIRECTORY_REQUIRED')
    output.mkdir(mode=0o700)
    s._write_new(output / 'comparison.json', (s.canonical(result) + '\n').encode('utf-8'))
    table = io.StringIO(newline=''); writer = csv.writer(table)
    writer.writerow(['condition', 'family', 'status', 'coverage', 'scope', 'metric_reviews', 'full_cohort_reviews',
                     'threshold', 'precision', 'recall', 'micro_f1', 'exact_match', 'TP', 'FP', 'FN',
                     'estimated_usage_cost_usd', 'actual_cost_usd'])
    for row in result['conditions']:
        scopes = [('leaf_146', row.get('leaf_146')), ('parent_24', row.get('parent_24'))]
        if row['family'] == 'api' and row['coverage'] != 1.:
            scopes += [('successful_subset_leaf_146', row.get('successful_subset_leaf_146')),
                       ('successful_subset_parent_24', row.get('successful_subset_parent_24'))]
        scopes += [('common_subset_leaf_146', row.get('common_subset_leaf_146')),
                   ('common_subset_parent_24', row.get('common_subset_parent_24'))]
        for name, metric in scopes:
            m = metric or {}
            writer.writerow([row['condition'], row['family'], row['status'], row['coverage'], name,
                             m.get('reviews'), 99, row.get('selected_threshold'),
                             *(m.get(k) for k in ('precision', 'recall', 'micro_f1', 'exact_match', 'tp', 'fp', 'fn')),
                             row.get('estimated_usage_cost_usd'), None])
    s._write_new(output / 'summary.csv', table.getvalue().encode('utf-8-sig'))
    hashes = {path.name: s.digest(path.read_bytes()) for path in sorted(output.iterdir())}
    s._write_new(output / 'READY.json', (s.canonical({'schema': SCHEMA, 'files': hashes}) + '\n').encode('utf-8'))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api-run', default=DEFAULT_API_RUN)
    parser.add_argument('--v1-run', default=s.DEFAULT_RUNS['V1'])
    parser.add_argument('--v2-run', default=s.DEFAULT_RUNS['V2'])
    parser.add_argument('--candidate-run', default=s.DEFAULT_RUNS['cap5'])
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    runs = {'V1': args.v1_run, 'V2': args.v2_run, 'cap5': args.candidate_run}
    sibling = HERE / 'taxonomy.json'
    taxonomy = sibling if sibling.is_file() else HERE.parent / 'ml/reviews/taxonomy.json'
    output = args.out or ('/data/youtopia-private/parent-api-comparison-' +
                         datetime.now(ZoneInfo('Asia/Seoul')).strftime('%Y%m%d-%H%M%S-%fKST'))
    try:
        result = compare(args.api_run, runs, taxonomy)
        result['scorer_sha256'] = s.digest(Path(__file__).read_bytes())
        save(result, output, args.api_run, runs)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        reason = str(exc)
        safe = reason if re.fullmatch(r'[A-Z][A-Z0-9_]{2,100}', reason) else 'INPUT_OR_OUTPUT_VALIDATION_FAILED'
        print('PARENT_API_COMPARISON_FAILED: ' + safe, file=sys.stderr)
        return 2
    print('condition status coverage parent_precision parent_recall parent_micro_F1')
    for row in result['conditions']:
        metric = row.get('parent_24') or {}
        values = ['N/A' if metric.get(k) is None else f'{metric[k] * 100:.2f}%'
                  for k in ('precision', 'recall', 'micro_f1')]
        print(row['condition'], row['status'], f"{row['coverage'] * 100:.2f}%", *values)
    count = result['common_successful_subset']['reviews']
    print('COMMON_SUCCESS_SUBSET:', count, '/ 99 reviews; same subset for every model')
    print('condition reviews precision recall micro_F1 exact_match TP FP FN')
    for row in result['conditions']:
        metric = row.get('common_subset_parent_24') or {}
        values = ['N/A' if metric.get(k) is None else f'{metric[k] * 100:.2f}%'
                  for k in ('precision', 'recall', 'micro_f1', 'exact_match')]
        print(row['condition'], metric.get('reviews', 0), *values,
              *(metric.get(k, 'N/A') for k in ('tp', 'fp', 'fn')))
    print('API_KNOWN_USAGE_COST_ESTIMATES_USD: original 99 planned calls per condition; invoice unverified')
    print('condition successes input_tokens output_tokens estimated_known_usage_usd unknown_charge_calls')
    for row in result['conditions']:
        if row['family'] != 'api':
            continue
        usage = row.get('usage_totals', {})
        cost = row.get('estimated_usage_cost_usd')
        print(row['condition'], row['successes'], usage.get('input_tokens', 'N/A'),
              usage.get('output_tokens', 'N/A'), 'N/A' if cost is None else f'{cost:.6f}', row['unknown_charge_calls'])
    print('REPORT:', output)
    print('저장 결과 재채점만 수행했습니다. API 요청0회, 가중치·원문·최종 시험 개봉0회입니다.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
