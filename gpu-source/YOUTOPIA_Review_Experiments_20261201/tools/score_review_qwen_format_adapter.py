"""Secondary, offline Qwen output-format adapter benchmark.

The original strict 9-condition benchmark and its failures remain unchanged.
Only canonical {"labels": [...]}, a nonempty registered-leaf -> exact Korean
polarity object, or a nonempty brace-enclosed collection of quoted registered
labels are accepted. There is no eval, fence stripping, guessed/dropped label,
polarity conversion or conversion of {} into an empty evaluation. This is an
explicit post-hoc format adapter, not a model-weight or strict-score improvement.
Only sealed raw model outputs and cached labels are read; never source review
bodies, train/test rows, weights, credentials, model execution or provider calls.
"""
import argparse
from collections import Counter
import copy
import csv
from datetime import datetime
import importlib.util
import io
import json
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('qwen_adapter_old9', HERE / 'compare_review_open_models.py')
o = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(o)
_spec = importlib.util.spec_from_file_location('qwen_adapter_strict', HERE / 'run_review_qwen_validation.py')
q = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(q)
s = o.s
SCHEMA = 'review-qwen-format-adapter-benchmark-v1'
CONDITION = 'qwen3_4b_format_adapter'
POLICY = 'canonical-or-nonempty-exact-leaf-polarity-object-or-quoted-label-collection-v1'


def adapt_output(text, mapping):
    """Conservative syntactic adaptation; original labels/polarities stay exact."""
    if not isinstance(text, str):
        raise ValueError('FORMAT_ADAPTER_REJECTED')
    try:
        return q.parse_output(text, mapping), 'canonical_labels'
    except ValueError:
        pass
    try:
        value = s.parse(text)
    except (ValueError, TypeError):
        value = None
    leaves = {x.split('::')[0] for x in mapping}
    if isinstance(value, dict) and value:
        if all(k in leaves and type(v) is str and v in ('긍정', '부정') for k, v in value.items()):
            labels = [k + '::' + v for k, v in value.items()]
            return sorted(s._label_set(labels, set(mapping))), 'leaf_polarity_object'
        raise ValueError('FORMAT_ADAPTER_REJECTED')
    stripped = text.strip()
    if stripped.startswith('{') and stripped.endswith('}'):
        try:
            collection = json.loads('[' + stripped[1:-1] + ']')
        except (ValueError, TypeError):
            raise ValueError('FORMAT_ADAPTER_REJECTED') from None
        if isinstance(collection, list) and collection:
            try:
                return sorted(s._label_set(collection, set(mapping))), 'quoted_label_collection'
            except ValueError:
                pass
    raise ValueError('FORMAT_ADAPTER_REJECTED')


def _raw(root, relative, manifest):
    if re.fullmatch(r'raw_outputs/[0-9]{4}\.txt', relative) is None:
        raise ValueError('UNAPPROVED_PRIVATE_RAW_OUTPUT_PATH')
    path = Path(root).absolute() / 'run' / relative
    if (path.is_symlink() or any(p.is_symlink() for p in path.parents)
            or not path.is_file() or path.stat().st_size > 2 * 1024 * 1024):
        raise ValueError('BOUNDED_REGULAR_PRIVATE_RAW_OUTPUT_REQUIRED')
    payload = path.read_bytes()
    checksum = s.digest(payload)
    if checksum != manifest.get('files', {}).get(relative):
        raise ValueError('SEALED_PRIVATE_RAW_OUTPUT_CHANGED')
    try:
        return payload.decode('utf-8'), checksum
    except UnicodeDecodeError:
        raise ValueError('RAW_OUTPUT_UTF8_REQUIRED') from None


def _distribution(values):
    return {'reviews': len(values), 'mean': sum(values) / len(values) if values else None,
            'max': max(values) if values else None,
            'histogram': dict(sorted(Counter(values).items()))}


def _metrics(validation, success, mapping):
    selected = [x for x in validation if x['key'] in success]
    gold = [set(x['labels']) for x in selected]; predicted = [success[x['key']] for x in selected]
    parent_gold, parent_pred = s.project_sets(gold, mapping), s.project_sets(predicted, mapping)
    if not selected:
        return None, None, {'successful_reviews': 0}
    leaf = s.metric_sets(gold, predicted, list(mapping))
    parent = s.metric_sets(parent_gold, parent_pred, list(dict.fromkeys(mapping.values())))
    counts = {'successful_reviews': len(selected), 'leaf_gold': _distribution([len(x) for x in gold]),
              'leaf_predicted': _distribution([len(x) for x in predicted]),
              'parent_gold': _distribution([len(x) for x in parent_gold]),
              'parent_predicted': _distribution([len(x) for x in parent_pred])}
    return leaf, parent, counts


def load_adapted(root, validation, mapping, expected, source_plan, require_real=True):
    root = Path(root).absolute()
    if not (root / 'run/READY.json').is_file():
        raise ValueError('SEALED_FULL99_RAW_OUTPUTS_REQUIRED')
    strict, _ = o.load_open_run(root, 'qwen3_4b_prompt', validation, mapping, expected, source_plan, require_real)
    config, _ = o._json(root, 'run.json', o._json(root, 'READY.json')[0])
    if config.get('code_identity') != q.code_identity():
        raise ValueError('ORIGINAL_STRICT_QWEN_PARSER_CODE_CHANGED')
    ready, ready_hash = o._json(root, 'run/READY.json')
    report, report_hash = o._json(root, 'run/report.json', ready)
    if (report.get('all99_freshly_generated') is not True or report.get('old_two_predictions_reused') is not False
            or report.get('raw_outputs_private') is not True or report.get('posthoc_output_repair') is not False):
        raise ValueError('UNMODIFIED_FULL99_RECOVERY_OUTPUTS_REQUIRED')
    expected_paths = {'raw_outputs/%04d.txt' % i for i in range(99)}
    if {k for k in ready.get('files', {}) if k.startswith('raw_outputs/')} != expected_paths:
        raise ValueError('EXACT99_SEALED_RAW_OUTPUT_MEMBERS_REQUIRED')
    payload = o._read(root, 'run/validation_predictions.jsonl', ready)
    records = [s.parse(x) for x in payload.decode('utf-8-sig').splitlines() if x.strip()]
    if [x.get('key') for x in records] != [x['key'] for x in validation]:
        raise ValueError('RAW_OUTPUT_ORIGINAL_VALIDATION_ORDER_CHANGED')
    success, shapes, errors, adapted_rows, raw_receipt = {}, Counter(), Counter(), [], []
    strict_successes = 0
    for index, (saved, original) in enumerate(zip(records, validation)):
        text, checksum = _raw(root, 'raw_outputs/%04d.txt' % index, ready)
        if checksum != saved.get('raw_output_sha256') or type(saved.get('output_limit_reached')) is not bool:
            raise ValueError('RAW_OUTPUT_ROW_DIGEST_OR_LIMIT_FLAG_CHANGED')
        try:
            if saved['output_limit_reached']:
                raise ValueError('OUTPUT_LIMIT_REACHED')
            strict_prediction = q.parse_output(text, mapping)
            derived = (True, 'SUCCESS', None, strict_prediction)
        except ValueError as exc:
            derived = (False, 'FAILED', str(exc), None)
        if derived != (saved['ok'], saved.get('status'), saved.get('error_code'), saved.get('predicted')):
            raise ValueError('ORIGINAL_STRICT_OUTPUT_CANNOT_BE_REPRODUCED')
        strict_successes += int(derived[0])
        row = {'key': original['key'], 'text_sha256': original['text_sha256'], 'split': 'validation',
               'gold': original['labels'], 'condition': CONDITION, 'predicted': None, 'ok': False,
               'status': 'FAILED', 'error_code': None, 'strict_ok': derived[0], 'strict_error_code': derived[2],
               'raw_output_sha256': checksum, 'format_shape': None}
        try:
            if saved['output_limit_reached']:
                raise ValueError('OUTPUT_LIMIT_REACHED')
            labels, shape = adapt_output(text, mapping)
            row.update(ok=True, status='SUCCESS', predicted=labels, format_shape=shape)
            success[original['key']] = set(labels); shapes[shape] += 1
        except ValueError as exc:
            code = str(exc)
            if code not in ('FORMAT_ADAPTER_REJECTED', 'OUTPUT_LIMIT_REACHED'):
                raise
            row['error_code'] = code; row['format_shape'] = 'rejected'
            errors[code] += 1; shapes['rejected'] += 1
        adapted_rows.append(row); raw_receipt.append({'index': index, 'sha256': checksum})
    if strict_successes != strict['successes']:
        raise ValueError('STRICT_COVERAGE_REPRODUCTION_CHANGED')
    leaf, parent, counts = _metrics(validation, success, mapping)
    complete = len(success) == 99
    public = {**strict, 'condition': CONDITION, 'family': 'open_local_format_adapter',
              'status': 'COMPLETE' if complete else 'PARTIAL_FAILURE', 'successes': len(success),
              'coverage': len(success) / 99, 'failed': sum(errors.values()), 'pending': 0,
              'errors': dict(errors), 'subset_is_full_cohort': complete,
              'leaf_146': leaf if complete else None, 'parent_24': parent if complete else None,
              'successful_subset_leaf_146': leaf, 'successful_subset_parent_24': parent,
              'format_policy': POLICY, 'format_shape_counts': dict(shapes),
              'strict_successes': strict_successes, 'strict_coverage': strict_successes / 99,
              'prediction_count_distribution': counts,
              'raw_output_receipt_sha256': s.digest(s.canonical(raw_receipt)),
              'source_report_sha256': report_hash, 'source_ready_sha256': ready_hash,
              'comparison_limit': 'Post-hoc format adaptation; strict scores and model weights remain unchanged.'}
    return public, success, adapted_rows


def compare(api_run, runs, qwen_run, steam_run, taxonomy_path, anchors=None, require_real=True):
    anchors = s.MODEL_ANCHORS if anchors is None else anchors
    strict = o.compare(api_run, runs, qwen_run, steam_run, taxonomy_path, anchors, require_real)
    mapping, _ = s.load_taxonomy(taxonomy_path)
    original = s.load_model(runs['V1'], 'V1', mapping, anchors, require_real)
    validation = o.p._validation_projection(original, runs['V1'])
    snapshot = o.p.read_api_snapshot(api_run, original['metadata'], validation, require_real)
    expected = {'dataset_sha256': s.DATASET_SHA256, 'taxonomy_sha256': s.TAXONOMY_SHA256,
                'v1_ready_sha256': original['public']['model_ready_sha256'],
                'validation_sha256': snapshot['run']['validation_sha256'],
                'api_run_sha256': snapshot['input_hashes']['run.json'],
                'api_plan_ready_sha256': snapshot['input_hashes']['inputs/READY.json'],
                'gold_sha256': snapshot['plan']['gold_sha256'], 'keyset_sha256': snapshot['plan']['keyset_sha256']}
    adapted, adapted_predictions, adapted_rows = load_adapted(qwen_run, validation, mapping, expected, snapshot['plan'], require_real)
    before = next(x for x in strict['conditions'] if x['condition'] == 'qwen3_4b_prompt')
    if adapted.get('input_sha256') != before.get('input_sha256'):
        raise ValueError('QWEN_CHANGED_DURING_ADAPTER_COMPARISON')
    secondary = copy.deepcopy(strict)
    secondary['strict_common_successful_subset_reference'] = secondary['common_successful_subset']
    for index, row in enumerate(secondary['conditions']):
        if row['condition'] == 'qwen3_4b_prompt':
            secondary['conditions'][index] = adapted
        else:
            row['strict_common_subset_parent_24_reference'] = row.get('common_subset_parent_24')
    by_call = {x['call_id']: x for x in snapshot['records']}; predictions = {CONDITION: adapted_predictions}
    for row in secondary['conditions']:
        condition = row['condition']
        if condition == CONDITION:
            continue
        if row['family'] == 'local':
            predictions[condition] = {x['key']: set(x['predicted']) for x in o.p._saved_rows(runs[condition], row)}
        elif row['family'] == 'api':
            predictions[condition] = {x['key']: set(by_call[x['call_id']]['labels']) for x in snapshot['entries']
                if x['condition'] == condition and x['call_id'] in by_call and by_call[x['call_id']]['ok']}
        elif condition == 'steamgauge_parent_transfer':
            row_expected = {k: v for k, v in expected.items() if k in (
                'dataset_sha256', 'taxonomy_sha256', 'v1_ready_sha256', 'validation_sha256')}
            again, values = o.load_open_run(steam_run, condition, validation, mapping, row_expected, snapshot['plan'], require_real)
            if again.get('input_sha256') != row.get('input_sha256'):
                raise ValueError('STEAMGAUGE_CHANGED_DURING_ADAPTER_COMPARISON')
            predictions[condition] = values
        else:
            raise ValueError('UNKNOWN_SECONDARY_COMPARISON_CONDITION')
    required = [x['condition'] for x in secondary['conditions']]
    common = set.intersection(*(set(predictions[k]) for k in required))
    selected = [x for x in validation if x['key'] in common]
    gold = [set(x['labels']) for x in selected]
    for row in secondary['conditions']:
        pred = [predictions[row['condition']][x['key']] for x in selected]
        leaf = s.metric_sets(gold, pred, list(mapping)) if gold and row['label_space'] == 'leaf146' else None
        parent_pred = s.project_sets(pred, mapping) if row['label_space'] == 'leaf146' else pred
        parent = s.metric_sets(s.project_sets(gold, mapping), parent_pred, list(dict.fromkeys(mapping.values()))) if gold else None
        row.update(common_subset_leaf_146=leaf, common_subset_parent_24=parent, common_subset_reviews=len(selected))
    secondary.update(schema=SCHEMA, common_successful_subset={
        'reviews': len(selected), 'full_cohort_reviews': 99, 'excluded_reviews': 99 - len(selected),
        'cohort_sha256': s.digest(s.canonical(selected)), 'required_success_conditions': required,
        'selection': 'Old7 + native SteamGauge + explicitly adapted Qwen; strict Qwen failures do not gate this secondary cohort.'})
    adapted_common = next(x for x in secondary['conditions'] if x['condition'] == CONDITION)
    common_parent = adapted_common.get('common_subset_parent_24') or {}
    top = {field: sorted([{'label': x['label'], **{k: x[k] for k in ('support', 'tp', 'fp', 'fn')}}
                         for x in common_parent.get('per_label', []) if x[field]],
                        key=lambda x: (-x[field], x['label']))[:8] for field in ('fp', 'fn')}
    result = {'schema': SCHEMA, 'format_policy': POLICY, 'strict_comparison': strict,
              'secondary_comparison': secondary, 'format_summary': {
                  'strict_successes': adapted['strict_successes'], 'adapted_successes': adapted['successes'],
                  'format_shape_counts': adapted['format_shape_counts'],
                  'successful_subset_prediction_counts': adapted['prediction_count_distribution'],
                  'common_parent_top_false_positives': top['fp'], 'common_parent_top_false_negatives': top['fn']},
              'facts': {'paid_api_calls': 0, 'model_inference_executed': False, 'training_executed': False,
                        'final_test_opened': False, 'source_bodies_opened': False, 'original_results_modified': False},
              'limits': ['Secondary post-hoc format adapter benchmark; not new weights or a changed strict score.',
                         'Registered labels and polarity are preserved, but a well-formed label can still be semantically wrong.',
                         'Only canonical labels:[] may encode empty output. Unknown, neutral, duplicate, ambiguous and truncated outputs remain failures.',
                         'Reused development validation, not final-test accuracy or statistical significance.']}
    return result, adapted_rows


def save(result, rows, output, sources):
    output = Path(output).absolute()
    if (output.exists() or output.is_symlink() or any(p.is_symlink() for p in output.parents)
            or output.resolve().is_relative_to(HERE.parent)
            or any(output.resolve().is_relative_to(Path(x).resolve()) or Path(x).resolve().is_relative_to(output.resolve()) for x in sources)
            or not output.parent.is_dir()):
        raise ValueError('NEW_PRIVATE_ADAPTER_OUTPUT_REQUIRED')
    output.mkdir(mode=0o700)
    s._write_new(output / 'comparison.json', (s.canonical(result) + '\n').encode('utf-8'))
    s._write_new(output / 'adapter_predictions.jsonl', ''.join(s.canonical(x) + '\n' for x in rows).encode('utf-8'))
    table = io.StringIO(newline=''); writer = csv.writer(table)
    writer.writerow(['benchmark', 'condition', 'status', 'coverage', 'common_reviews', 'precision', 'recall', 'micro_f1', 'exact_match', 'TP', 'FP', 'FN'])
    for name in ('strict_comparison', 'secondary_comparison'):
        for row in result[name]['conditions']:
            m = row.get('common_subset_parent_24') or {}
            writer.writerow([name, row['condition'], row['status'], row['coverage'], m.get('reviews'),
                             *(m.get(k) for k in ('precision', 'recall', 'micro_f1', 'exact_match', 'tp', 'fp', 'fn'))])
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
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    runs = {'V1': args.v1_run, 'V2': args.v2_run, 'cap5': args.candidate_run}
    taxonomy = HERE / 'taxonomy.json' if (HERE / 'taxonomy.json').is_file() else HERE.parent / 'ml/reviews/taxonomy.json'
    output = args.out or ('/data/youtopia-private/qwen-format-adapter-' + datetime.now(ZoneInfo('Asia/Seoul')).strftime('%Y%m%d-%H%M%S-%fKST'))
    try:
        result, rows = compare(args.api_run, runs, args.qwen_run, args.steamgauge_run, taxonomy)
        result['scorer_sha256'] = s.digest(Path(__file__).read_bytes())
        save(result, rows, output, [args.api_run, *runs.values(), args.qwen_run, args.steamgauge_run])
    except (OSError, ValueError, TypeError, KeyError) as exc:
        reason = str(exc); safe = reason if re.fullmatch(r'[A-Z][A-Z0-9_]{2,100}', reason) else 'INPUT_OR_OUTPUT_VALIDATION_FAILED'
        print('QWEN_FORMAT_ADAPTER_PENDING_OR_FAILED:', safe, file=sys.stderr); return 2
    for name in ('strict_comparison', 'secondary_comparison'):
        value = result[name]
        print(name, 'COMMON_SUCCESS_SUBSET', value['common_successful_subset']['reviews'], '/99')
        print('condition status coverage N precision recall micro_F1 exact_match')
        for row in value['conditions']:
            m = row.get('common_subset_parent_24') or {}
            values = ['N/A' if m.get(k) is None else f'{m[k] * 100:.2f}%' for k in ('precision', 'recall', 'micro_f1', 'exact_match')]
            print(row['condition'], row['status'], f"{row['coverage'] * 100:.2f}%", m.get('reviews', 0), *values)
    print('FORMAT_SUMMARY:', s.canonical(result['format_summary']))
    print('REPORT:', output)
    print('별도 형식 어댑터의 보조 평가입니다. 기존 엄격 채점·가중치·정답 변경 및 API 호출0회입니다.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
