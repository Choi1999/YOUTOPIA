"""Offline comparison of frozen API validation calls and cached local predictions.

Never reads credentials, model weights, final test, inventory, or merged gold.
Cost scenarios are explicitly supplied assumptions, not invoices or savings proof.
"""
import argparse
import csv
import importlib.util
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('api_compare_diagnostics', HERE / 'diagnose_review_validation.py')
d = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(d)
CONDITIONS = ('openai_baseline', 'openai_prompt', 'gemini_baseline', 'gemini_prompt')
SCHEMA = 'review-api-validation-comparison-v1'
USAGE_FIELDS = {'input_tokens', 'output_tokens', 'cached_input_tokens', 'cache_write_30m_tokens',
    'cache_write_12h_tokens', 'cache_write_tokens_unallocated', 'reasoning_output_tokens',
    'thoughts_output_tokens', 'total_tokens'}


def _write(path, value):
    Path(path).write_text(d.canonical(value) + '\n', encoding='utf-8')


def _number(value, name, nullable=True, positive=False):
    if value is None and nullable:
        return None
    if (type(value) not in (int, float) or not math.isfinite(value)
            or value < 0 or (positive and value <= 0)):
        raise ValueError('INVALID_COST_OR_CRITERION:' + name)
    return value


def _compact(metrics):
    return {k: metrics[k] for k in ('reviews', 'tp', 'fp', 'fn', 'precision', 'recall', 'micro_f1',
        'macro_f1_supported', 'macro_f1_all_labels_zero_division_0', 'exact_match', 'no_aspect')}


def _local(name, model, metadata, dataset_hash, validation, run=None):
    model = Path(model)
    if not (model / 'READY.json').is_file():
        return {'condition': name, 'family': 'local', 'status': 'PENDING', 'coverage': 0,
                'full_metrics': None, 'actual_cost_usd': None}
    report = d.read(d.used(model, 'report.json'))
    if (report.get('dataset_sha256') != dataset_hash or report.get('dataset') != metadata
            or report.get('test_used_for_selection') is not False):
        raise ValueError('LOCAL_REPORT_DATASET_OR_TEST_SCOPE_CHANGED')
    if run is not None:
        config = d.read(Path(run) / 'run.json')
        expected_schema = 'review-label-description-pair-model-v1' if name == 'pair_v1' else 'review-silver-pair-model-v2'
        if (report.get('run_sha256') != d.file_hash(Path(run) / 'run.json')
                or config.get('identities', {}).get('dataset_sha256') != dataset_hash
                or report.get('schema') != expected_schema
                or report.get('final_test_opened') is not False):
            raise ValueError('LOCAL_PAIRED_RUN_LINEAGE_CHANGED')
    predictions = d.rows(d.used(model, 'validation_predictions.jsonl'))
    if len(predictions) != len(validation):
        raise ValueError('LOCAL_VALIDATION_COUNT_CHANGED')
    gold = []; predicted = []; allowed = set(metadata['labels'])
    for row, prediction in zip(validation, predictions):
        if (any(prediction.get(k) != row[k] for k in ('key', 'text_sha256'))
                or prediction.get('split') != 'validation'
                or d._labels(prediction.get('gold'), allowed) != set(row['labels'])):
            raise ValueError('LOCAL_VALIDATION_IDENTITIES_OR_GOLD_CHANGED')
        gold.append(set(row['labels'])); predicted.append(d._labels(prediction.get('predicted'), allowed))
    actual = d.metrics(gold, predicted, metadata['labels'])
    d._check_saved_metrics(report['validation'], actual)
    descriptions = d.read(d.used(model, 'descriptions.json')) if name == 'pair_v2' else None
    return {'condition': name, 'family': 'local', 'status': 'COMPLETE', 'coverage': 1.,
        'synthetic': metadata['synthetic'],
        'execution_type': 'CACHED_SYNTHETIC_MODEL_REGRESSION' if metadata['synthetic'] else 'CACHED_VALIDATION_PREDICTIONS',
        'full_metrics': _compact(actual), 'best_epoch': report.get('best_epoch'), 'threshold': report.get('threshold'),
        'model_ready_sha256': d.file_hash(model / 'READY.json'), 'actual_cost_usd': None,
        'description_view': 'v1; differs from API/v2' if name == 'pair_v1' else 'v2' if name == 'pair_v2' else 'text only',
        'definition_view_sha256': d.digest(d.canonical(descriptions)) if descriptions is not None else None,
        'definition_view_policy': report.get('description_rendering_policy') if descriptions is not None else None,
        'serving_cost_status': 'UNMEASURED', 'cpu_serving_throughput_measured': False}


def _api_rows(snapshot, metadata, dataset_hash, validation):
    config, plan = snapshot['run'], snapshot['plan']
    if (config.get('dataset_sha256') != dataset_hash or config.get('labels') != metadata['labels']
            or config.get('label_schema_sha256') != metadata['label_schema_sha256']
            or config.get('synthetic') is not metadata.get('synthetic')):
        raise ValueError('API_FROZEN_DATASET_OR_SCHEMA_CHANGED')
    expected_keys = d.digest(d.canonical([r['key'] for r in validation]))
    expected_gold = d.digest(d.canonical([{'key': r['key'], 'text_sha256': r['text_sha256'], 'labels': r['labels']} for r in validation]))
    if (config.get('keyset_sha256') != expected_keys or config.get('gold_sha256') != expected_gold
            or plan.get('keyset_sha256') != expected_keys or plan.get('gold_sha256') != expected_gold):
        raise ValueError('API_VALIDATION_KEYSET_OR_GOLD_DIGEST_CHANGED')
    conditions = {c['id']: c for c in plan['conditions']}
    if set(conditions) != set(CONDITIONS) or len(plan['conditions']) != 4:
        raise ValueError('FOUR_FIXED_API_CONDITIONS_REQUIRED')
    entries = snapshot['entries']; records = snapshot.get('records', [])
    if any(not isinstance(r, dict) for r in records):
        raise ValueError('INVALID_API_DURABLE_RECORD')
    by_call = {r['call_id']: r for r in records}
    if len(by_call) != len(records) or len({e['call_id'] for e in entries}) != len(entries):
        raise ValueError('DUPLICATE_API_CALL_ID')
    if not set(by_call) <= {e['call_id'] for e in entries}:
        raise ValueError('UNPLANNED_API_RESULT')
    allowed = set(metadata['labels']); result = []
    for identity in CONDITIONS:
        selected = [e for e in entries if e['condition'] == identity]
        if len(selected) != len(validation):
            raise ValueError('API_VALIDATION_COUNT_CHANGED')
        successful_gold = []; successful_predicted = []; errors = {}; usage = {}; observations = 0
        estimated = 0.; estimates = 0; unknown_charge = 0; pending = 0; latencies = []; versions = set()
        reserved_unknown = 0; cost_statuses = {}; usage_details = {'assumed_zero_fields': set(), 'invalid_fields': set()}
        mocked_calls = 0
        for entry, row in zip(selected, validation):
            if (any(entry.get(k) != row[k] for k in ('key', 'text_sha256'))
                    or ('gold' in entry and d._labels(entry['gold'], allowed) != set(row['labels']))
                    or entry.get('gold_sha256') != d.digest(d.canonical(row['labels']))
                    or entry.get('requested_model') != conditions[identity]['model']
                    or entry.get('prompt_sha256') != conditions[identity]['instructions_sha256']
                    or entry.get('definition_view_sha256') != plan['definition_view_sha256']):
                raise ValueError('API_VALIDATION_INPUT_OR_PROMPT_CHANGED')
            record = by_call.get(entry['call_id'])
            if record is None:
                if entry['call_id'] in snapshot.get('unknown_call_ids', []):
                    reserved_unknown += 1; unknown_charge += 1
                    errors['RESERVED_DELIVERY_UNKNOWN'] = errors.get('RESERVED_DELIVERY_UNKNOWN', 0) + 1
                else:
                    pending += 1
                continue
            if any(record.get(k) != entry.get(k) for k in
                   ('condition', 'provider', 'requested_model', 'key', 'text_sha256', 'gold_sha256', 'prompt_sha256', 'definition_view_sha256')):
                raise ValueError('API_DURABLE_CALL_IDENTITY_CHANGED')
            if type(record.get('mocked_provider')) is not bool or (record['mocked_provider'] and not metadata['synthetic']):
                raise ValueError('MOCKED_API_RESULTS_CANNOT_ESTABLISH_REAL_DATA_PERFORMANCE')
            mocked_calls += int(record['mocked_provider'])
            value = record.get('usage')
            if value is not None:
                if not isinstance(value, dict):
                    raise ValueError('INVALID_API_USAGE')
                observations += 1
                for k, count in value.items():
                    if k in usage_details:
                        if not isinstance(count, list) or any(not isinstance(field, str) for field in count):
                            raise ValueError('INVALID_API_USAGE_METADATA')
                        usage_details[k].update(count)
                        continue
                    if k not in USAGE_FIELDS:
                        raise ValueError('UNKNOWN_API_USAGE_FIELD')
                    if count is not None:
                        usage[k] = usage.get(k, 0) + _number(count, 'usage.' + k, nullable=False)
            cost = record.get('estimated_usage_cost_usd')
            cost_status = record.get('cost_estimation_status') or 'UNSPECIFIED'
            cost_statuses[cost_status] = cost_statuses.get(cost_status, 0) + 1
            if cost is not None:
                estimated += _number(cost, 'estimated_usage_cost_usd', nullable=False); estimates += 1
            if record.get('unknown_charge', cost is None):
                unknown_charge += 1
            if record.get('actual_cost_usd') is not None:
                raise ValueError('INVOICE_COST_MUST_REMAIN_UNVERIFIED')
            if record.get('ok') is True:
                if not isinstance(record.get('response_model'), str) or not record['response_model']:
                    raise ValueError('SUCCESSFUL_API_MODEL_VERSION_REQUIRED')
                versions.add(record['response_model'])
                successful_gold.append(set(row['labels']))
                successful_predicted.append(d._labels(record.get('labels'), allowed))
                if record.get('latency_seconds') is not None:
                    latencies.append(_number(record['latency_seconds'], 'latency', nullable=False))
            else:
                if record.get('labels') is not None:
                    raise ValueError('API_FAILURE_MUST_NOT_BECOME_EMPTY_LABELS')
                error = record.get('error_code') or 'UNKNOWN_OR_INCOMPLETE'
                errors[error] = errors.get(error, 0) + 1
        coverage = len(successful_gold) / len(validation)
        quality = d.metrics(successful_gold, successful_predicted, metadata['labels']) if successful_gold else None
        result.append({'condition': identity, 'family': 'api', 'status': 'COMPLETE' if coverage == 1 else 'PARTIAL_OR_PENDING',
            'requested_model': conditions[identity]['model'], 'coverage': coverage,
            'response_models': sorted(versions),
            'synthetic': metadata['synthetic'], 'mocked_provider_calls': mocked_calls,
            'execution_type': 'SYNTHETIC_MOCK_REGRESSION' if metadata['synthetic'] else 'REAL_API_VALIDATION',
            'real_api_verified': coverage == 1 and not metadata['synthetic'] and not mocked_calls,
            'successes': len(successful_gold), 'pending': pending, 'errors': errors,
            'reserved_delivery_unknown_calls': reserved_unknown,
            'full_metrics': _compact(quality) if coverage == 1 else None,
            'successful_subset_metrics': _compact(quality) if quality is not None else None,
            'usage_totals': usage, 'usage_observations': observations,
            'usage_assumed_zero_fields': sorted(usage_details['assumed_zero_fields']),
            'usage_invalid_fields': sorted(usage_details['invalid_fields']),
            'estimated_usage_cost_usd': estimated if estimates else None,
            'usage_cost_estimated_calls': estimates, 'unknown_charge_calls': unknown_charge,
            'cost_estimation_status_counts': cost_statuses,
            'actual_cost_usd': None, 'invoice_verified': False,
            'estimated_usd_per_review': estimated / len(validation) if estimates == len(validation) and not pending and not unknown_charge else None,
            'latency_seconds_mean': sum(latencies) / len(latencies) if latencies else None,
            'latency_scope': 'successful client HTTP and parsing wall time; concurrent training may interfere',
            'definition_view_sha256': plan['definition_view_sha256'], 'description_view': 'v2',
            'cost_basis': 'runner explicit model/date/rate component estimate; cache/write tiers applied once, '
                          'OpenAI reasoning included once; no invoice or extra batch discount'})
    return result


def _economics(conditions, config):
    config = config or {}
    floor = config.get('quality_floor')
    if floor is None:
        return {'status': 'NO_WINNER_CRITERIA_UNSET', 'winner': None, 'scenarios': [],
                'note': 'No default quality floor or zero local serving cost is assumed.'}
    if set(floor) != {'precision', 'recall', 'micro_f1', 'coverage'}:
        raise ValueError('EXPLICIT_COMPLETE_QUALITY_FLOOR_REQUIRED')
    for k, v in floor.items():
        if _number(v, k, nullable=False) > 1:
            raise ValueError('QUALITY_FLOOR_OUT_OF_RANGE')
    feasible = [r for r in conditions if r['full_metrics'] is not None and r['coverage'] >= floor['coverage']
        and all(r['full_metrics'][k] is not None and r['full_metrics'][k] >= floor[k]
                for k in ('precision', 'recall', 'micro_f1'))]
    api = [r for r in feasible if r['family'] == 'api' and r['estimated_usd_per_review'] is not None]
    cheapest = min(api, key=lambda r: r['estimated_usd_per_review']) if api else None
    counts = config.get('monthly_review_counts', [])
    if any(type(n) is not int or n < 1 for n in counts):
        raise ValueError('POSITIVE_MONTHLY_REVIEW_COUNTS_REQUIRED')
    scenarios = []
    for r in [row for row in feasible if row['family'] == 'local']:
        supplied = config.get('local_models', {}).get(r['condition'], {})
        fields = ('monthly_incremental_fixed_usd', 'monthly_amortized_training_labeling_update_usd', 'variable_usd_per_review')
        values = {k: _number(supplied.get(k), k, positive=k == 'variable_usd_per_review') for k in fields}
        variable = values['variable_usd_per_review'] if supplied.get('variable_cost_measured') is True else None
        rate = _number(supplied.get('fallback_rate'), 'fallback_rate')
        if rate is not None and rate > 1:
            raise ValueError('FALLBACK_RATE_OUT_OF_RANGE')
        if supplied.get('fallback_rate_measured') is not True:
            rate = None
        complete = cheapest is not None and variable is not None and rate is not None and all(values[k] is not None for k in fields)
        for n in counts:
            local = values[fields[0]] + values[fields[1]] + n * (variable + rate * cheapest['estimated_usd_per_review']) if complete else None
            scenarios.append({'condition': r['condition'], 'monthly_reviews': n, 'local_total_estimated_usd': local,
                'selected_single_api_condition': cheapest['condition'] if cheapest else None,
                'api_only_estimated_usd': n * cheapest['estimated_usd_per_review'] if cheapest else None,
                'local_lower_in_supplied_scenario': local < n * cheapest['estimated_usd_per_review'] if complete else None,
                'claim': 'explicit supplied scenario only; no measured savings or equal production quality claim'})
    return {'status': 'SCENARIO_ONLY' if scenarios else 'NO_FEASIBLE_MEASURED_COST_COMPARISON', 'winner': None,
        'quality_floor': floor, 'quality_feasible_conditions': [r['condition'] for r in feasible],
        'lowest_estimated_feasible_api_condition': cheapest['condition'] if cheapest else None, 'scenarios': scenarios,
        'billing_scope': 'incremental serving plus explicit training/label/update amortization; shared costs excluded equally',
        'discount_policy': 'Only runner-matched explicit rates applied; no assumed caching/batch discount or stacked multipliers.'}


def compare_snapshot(snapshot, reference_run, pair_run, output_dir, silver_run=None, cost_config=None):
    reference = Path(reference_run).resolve(); pair = Path(pair_run).resolve(); output = Path(output_dir).resolve()
    inputs = [reference, pair] + ([Path(silver_run).resolve()] if silver_run else [])
    if output.exists():
        raise FileExistsError('COMPARISON_OUTPUT_ALREADY_EXISTS')
    if output.is_relative_to(HERE.parent) or any(output.is_relative_to(p) or p.is_relative_to(output) for p in inputs):
        raise ValueError('COMPARISON_OUTPUT_MUST_NOT_OVERLAP_INPUTS_OR_CODE')
    dataset, metadata, loaded = d.dataset_inputs(reference); validation = loaded['validation']
    if not metadata.get('synthetic') and len(validation) != 99:
        raise ValueError('ORIGINAL_99_VALIDATION_REQUIRED')
    dataset_hash = d.file_hash(dataset / 'READY.json')
    original = d._bound_reference_model(reference, 'experiment', 'full', 42, dataset_hash)
    conditions = [_local('original_full', original, metadata, dataset_hash, validation),
                  _local('pair_v1', pair / 'model', metadata, dataset_hash, validation, pair)]
    if conditions[1]['status'] == 'PENDING':
        raise ValueError('COMPLETED_V1_REFERENCE_REQUIRED')
    if not metadata.get('synthetic') and conditions[1]['best_epoch'] != 9:
        raise ValueError('PINNED_V1_BEST_EPOCH_CHANGED')
    conditions.append(_local('pair_v2', Path(silver_run) / 'model', metadata, dataset_hash, validation, silver_run)
                      if silver_run else {'condition': 'pair_v2', 'family': 'local', 'status': 'PENDING',
                                          'coverage': 0, 'full_metrics': None, 'actual_cost_usd': None})
    conditions += _api_rows(snapshot, metadata, dataset_hash, validation)
    if conditions[2]['status'] == 'COMPLETE' and (
            conditions[2]['definition_view_sha256'] != snapshot['plan']['definition_view_sha256']
            or conditions[2]['definition_view_policy'] != snapshot['plan'].get('definition_view_policy')):
        raise ValueError('API_V2_COMMON_DEFINITION_VIEW_CHANGED')
    version_consistency = {}
    for provider in ('openai', 'gemini'):
        versions = {v for r in conditions if r['family'] == 'api' and r['condition'].startswith(provider + '_')
                    for v in r['response_models']}
        version_consistency[provider] = {'response_models': sorted(versions),
            'consistent': len(versions) == 1 if versions else None,
            'interpretation': 'Prompt-only effect cannot be claimed if returned model versions differ.'}
    result = {'schema': SCHEMA, 'status': 'VALIDATION_COMPARISON_ONLY', 'dataset_sha256': dataset_hash,
        'validation_reviews': len(validation), 'labels': metadata['labels'], 'conditions': conditions,
        'economics': _economics(conditions, cost_config), 'final_test_opened': False, 'model_inference_performed': False,
        'explicit_api_pricing_usd': snapshot['run'].get('pricing_usd'),
        'api_definition_view_sha256': snapshot['plan']['definition_view_sha256'],
        'api_definition_view_policy': snapshot['plan'].get('definition_view_policy'),
        'provider_version_consistency': version_consistency,
        'research_run_estimated_usage_cost_usd': sum(r['estimated_usage_cost_usd'] or 0.
            for r in conditions if r['family'] == 'api') if any(r.get('estimated_usage_cost_usd') is not None
            for r in conditions if r['family'] == 'api') else None,
        'research_cost_scope': 'known estimated charges across four research conditions only; missing charges remain unknown, '
                               'and this sum is not the API-only production unit cost',
        'api_requests': 0, 'actual_cost_usd': None, 'cpu_serving_throughput_measured': False,
        'synthetic': metadata['synthetic'],
        'synthetic_regression_only': metadata['synthetic'],
        'real_api_verified': all(r['real_api_verified'] for r in conditions if r['family'] == 'api'),
        'limitations': ['Repeated validation and development decisions; not independent final-test accuracy.',
            'V1 used a different definition view; V2 and API use the generic v2 view.',
            'Local outputs classify review-level label presence, not opinion/evidence extraction.',
            '73 leaf descriptions require repeated encoder evaluation; CPU serving performance is unmeasured.',
            'Historical GPU validation-loop seconds exclude model loading/tokenization and are not a service benchmark.',
            'Quality metrics require identical full coverage; successful subsets do not rank against complete runs.',
            'API usage estimates are not invoice totals; failed calls with missing usage have unknown charges.',
            'Production API-only cost uses one selected feasible condition, never the sum of four research conditions.',
            'Monthly GPU already committed during research is distinct from avoidable future serving capacity.']}
    output.mkdir(parents=True, mode=0o700); _write(output / 'comparison.json', result)
    fields = ['condition', 'family', 'status', 'synthetic', 'execution_type', 'real_api_verified',
        'mocked_provider_calls', 'coverage', 'precision', 'recall', 'micro_f1', 'macro_f1_supported',
        'macro_f1_all_labels_zero_division_0', 'tp', 'fp', 'fn', 'none_false_positive_reviews', 'missed_positive_reviews',
        'estimated_usage_cost_usd', 'actual_cost_usd']
    with (output / 'quality.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields); writer.writeheader()
        for row in conditions:
            metrics = row['full_metrics'] or {}; none = metrics.get('no_aspect', {})
            values = {k: row.get(k, metrics.get(k)) for k in fields}
            values.update(none_false_positive_reviews=none.get('false_positive_reviews'),
                          missed_positive_reviews=none.get('missed_positive_reviews'))
            writer.writerow(values)
    _write(output / 'READY.json', {'metadata': {'schema': SCHEMA, 'dataset_sha256': dataset_hash, 'final_test_opened': False},
        'files': {name: d.file_hash(output / name) for name in ('comparison.json', 'quality.csv')}})
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('api-run', 'reference-run', 'pair-run', 'out'):
        parser.add_argument('--' + name, required=True)
    parser.add_argument('--silver-run'); parser.add_argument('--cost-config')
    args = parser.parse_args(argv)
    api_root = Path(args.api_run).resolve(); output = Path(args.out).resolve()
    if output.is_relative_to(api_root) or api_root.is_relative_to(output):
        raise ValueError('COMPARISON_OUTPUT_MUST_NOT_OVERLAP_API_RUN')
    spec = importlib.util.spec_from_file_location('api_validation_reader', HERE / 'run_review_api_validation.py')
    api = importlib.util.module_from_spec(spec); spec.loader.exec_module(api)
    snapshot = api.read_completed(api_root)
    result = compare_snapshot(snapshot, args.reference_run, args.pair_run, output, args.silver_run,
        d.read(args.cost_config) if args.cost_config else None)
    print(d.canonical({'status': result['status'], 'conditions': len(result['conditions']),
                      'economics_status': result['economics']['status'], 'final_test_opened': False, 'api_requests': 0}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
