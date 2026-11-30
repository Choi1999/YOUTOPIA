"""Re-score sealed validation predictions at 146 leaf and 24 parent outputs.

Standard library only. Reads saved labels, never model weights, source bodies,
training rows, final-test rows, scores, or provider credentials. No threshold
selection or model selection is performed.
"""
import argparse
import csv
from datetime import datetime
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo


SCHEMA = 'review-parent-polarity-validation-v1'
DATASET_SHA256 = '9e5e095d138dd63f9c1efbe8b6a9b6b6bcfe3c382cdf730b8612f2d5a0d4a52c'
TAXONOMY_SHA256 = '7ee7c580bdec9e851deebcc42399f2c1e56b9967c7bf3b6d9b8bcfd613abea2e'
MODEL_ANCHORS = {
    'V1': '62cf6589d07e688dfd33a42441a987c4a68e94589c68e8b0cdedd0401854be2c',
    'V2': 'c527efe00f6e29155f5b0926e6921ff3f6547a7abc1de700baf86758aee7414b',
}
FAMILIES = {
    'V1': ('review-label-description-pair-run-v1', 'review-label-description-pair-model-v1'),
    'V2': ('review-silver-pair-run-v2', 'review-silver-pair-model-v2'),
    'cap5': ('review-precision-pair-run-v1', 'review-precision-pair-model-v1'),
}
DEFAULT_RUNS = {
    'V1': '/data/youtopia-private/run-r3-label-pair-mem1-20261129',
    'V2': '/data/youtopia-private/run-r3-silver-pair-v2-20261129',
    'cap5': '/data/youtopia-private/run-r3-precision-cap5-20261130',
}
HASH = re.compile(r'[a-f0-9]{64}')
ALLOWED_INPUTS = {'READY.json', 'report.json', 'run.json',
                  'validation_predictions.jsonl', 'taxonomy.json', 'exit_code'}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode('utf-8')).hexdigest()


def _pairs(items):
    value = {}
    for key, item in items:
        if key in value:
            raise ValueError('DUPLICATE_JSON_FIELD')
        value[key] = item
    return value


def parse(text):
    def reject(_):
        raise ValueError('NONFINITE_JSON')
    return json.loads(text, object_pairs_hook=_pairs, parse_constant=reject)


def input_bytes(path):
    path = Path(path).absolute()
    if (path.name not in ALLOWED_INPUTS or path.is_symlink()
            or any(p.is_symlink() for p in path.parents) or not path.is_file()
            or path.stat().st_size > 8 * 1024 * 1024):
        raise ValueError('REGULAR_BOUNDED_ALLOWED_INPUT_REQUIRED')
    return path.read_bytes()


def read(path):
    return parse(input_bytes(path).decode('utf-8-sig'))


def _same(actual, expected):
    if type(expected) in (int, float):
        equal = (type(actual) in (int, float) and math.isfinite(actual)
                 and math.isclose(actual, expected, rel_tol=1e-8, abs_tol=1e-10))
    else:
        equal = actual == expected
    if not equal:
        raise ValueError('SAVED_METRIC_OR_IDENTITY_MISMATCH')


def metric_sets(gold, predicted, labels):
    if (not gold or len(gold) != len(predicted) or len(set(labels)) != len(labels)
            or not labels or any(not isinstance(row, set) or not row <= set(labels)
                                 for row in [*gold, *predicted])):
        raise ValueError('INVALID_METRIC_INPUTS')
    details = []
    all_f1, supported_f1 = [], []
    for label in labels:
        tp = sum(label in g and label in p for g, p in zip(gold, predicted))
        fp = sum(label not in g and label in p for g, p in zip(gold, predicted))
        fn = sum(label in g and label not in p for g, p in zip(gold, predicted))
        f1 = 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.
        all_f1.append(f1)
        if tp + fn:
            supported_f1.append(f1)
        details.append({'label': label, 'support': tp + fn, 'predicted': tp + fp,
                        'tp': tp, 'fp': fp, 'fn': fn,
                        'precision': tp / (tp + fp) if tp + fp else None,
                        'recall': tp / (tp + fn) if tp + fn else None,
                        'f1': f1 if tp + fn else None})
    tp, fp, fn = (sum(row[k] for row in details) for k in ('tp', 'fp', 'fn'))
    exact = sum(g == p for g, p in zip(gold, predicted))
    return {
        'reviews': len(gold), 'label_count': len(labels), 'tp': tp, 'fp': fp, 'fn': fn,
        'precision': tp / (tp + fp) if tp + fp else None,
        'recall': tp / (tp + fn) if tp + fn else None,
        'micro_f1': 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.,
        'macro_f1_all_labels_zero_division_0': sum(all_f1) / len(labels),
        'macro_f1_supported': sum(supported_f1) / len(supported_f1) if supported_f1 else None,
        'exact_match': exact / len(gold), 'exact_match_reviews': exact,
        'hamming_loss': (fp + fn) / (len(gold) * len(labels)),
        'no_aspect': {
            'gold_reviews': sum(not g for g in gold),
            'predicted_reviews': sum(not p for p in predicted),
            'correct_reviews': sum(not g and not p for g, p in zip(gold, predicted)),
            'false_positive_reviews': sum(not g and bool(p) for g, p in zip(gold, predicted)),
            'false_positive_labels': sum(len(p) for g, p in zip(gold, predicted) if not g),
            'missed_positive_reviews': sum(bool(g) and not p for g, p in zip(gold, predicted)),
        }, 'per_label': details,
    }


def project_sets(rows, mapping):
    if any(not row <= set(mapping) for row in rows):
        raise ValueError('UNREGISTERED_LABEL')
    return [{mapping[label] for label in row} for row in rows]


def load_taxonomy(path):
    data = input_bytes(path)
    if digest(data) != TAXONOMY_SHA256:
        raise ValueError('PINNED_TAXONOMY_CHANGED')
    taxonomy = parse(data.decode('utf-8-sig'))
    mapping, parent_names = {}, {}
    for category in taxonomy['categories']:
        parent = category['code']
        parent_names[parent] = category['label']
        for sub in category['subaspects']:
            leaf = sub['leaf_id']
            if leaf.split('.')[0] != parent:
                raise ValueError('INVALID_TAXONOMY_PARENT')
            for polarity in ('긍정', '부정'):
                mapping[leaf + '::' + polarity] = parent + '::' + polarity
    if len(parent_names) != 12 or len(mapping) != 146 or len(set(mapping.values())) != 24:
        raise ValueError('EXPECTED_73_LEAVES_12_PARENTS')
    return mapping, parent_names


def _sealed(model, manifest, name):
    payload = input_bytes(model / name)
    if digest(payload) != manifest.get('files', {}).get(name):
        raise ValueError('SEALED_INPUT_HASH_MISMATCH')
    return payload


def _label_set(value, allowed):
    if (not isinstance(value, list) or any(not isinstance(x, str) for x in value)
            or len(set(value)) != len(value) or not set(value) <= allowed):
        raise ValueError('INVALID_REGISTERED_LABEL_SET')
    return set(value)


def _check_leaf(saved, actual):
    for key in ('reviews', 'label_count', 'micro_f1', 'macro_f1_all_labels_zero_division_0',
                'macro_f1_supported', 'exact_match', 'hamming_loss'):
        _same(saved.get(key), actual[key])
    for key in ('gold_reviews', 'predicted_reviews', 'correct_reviews'):
        _same(saved.get('no_aspect', {}).get(key), actual['no_aspect'][key])
    if len(saved.get('per_label', [])) != len(actual['per_label']):
        raise ValueError('SAVED_LABEL_ORDER_CHANGED')
    for before, after in zip(saved['per_label'], actual['per_label']):
        for key, value in after.items():
            _same(before.get(key), value)


def load_model(run, family, mapping, anchors, require_real=True):
    run = Path(run).absolute()
    model = run / 'model'
    if family == 'cap5' and not (model / 'READY.json').exists():
        return {'public': {'status': 'NOT_FOUND' if not run.exists() else 'INCOMPLETE',
                           'note': 'No sealed model; not scored. This does not establish a live process state.'}}
    ready_bytes = input_bytes(model / 'READY.json')
    ready_hash = digest(ready_bytes)
    if family in anchors and ready_hash != anchors[family]:
        raise ValueError('PINNED_SOURCE_MODEL_CHANGED')
    manifest = parse(ready_bytes.decode('utf-8-sig'))
    report_bytes = _sealed(model, manifest, 'report.json')
    report = parse(report_bytes.decode('utf-8-sig'))
    config_bytes = input_bytes(run / 'run.json')
    config = parse(config_bytes.decode('utf-8-sig'))
    metadata = report.get('dataset', {})
    labels = metadata.get('labels', [])
    expected_run, expected_model = FAMILIES[family]
    if (config.get('schema') != expected_run or report.get('schema') != expected_model
            or report.get('run_sha256') != digest(config_bytes)
            or report.get('dataset_sha256') != DATASET_SHA256
            or config.get('identities', {}).get('dataset_sha256') != DATASET_SHA256
            or report.get('code_identity') != config.get('code_identity')
            or not isinstance(report.get('code_identity'), dict) or not report['code_identity']
            or report.get('settings') != config.get('settings')
            or report.get('test_used_for_selection') is not False
            or report.get('final_test_opened') is not False
            or metadata.get('split_counts') != {'train': 794, 'validation': 99, 'test': 99}
            or len(labels) != 146 or len(set(labels)) != 146 or set(labels) != set(mapping)):
        raise ValueError('MODEL_RUN_OR_DATASET_LINEAGE_CHANGED')
    if require_real and (report.get('synthetic') is not False or metadata.get('synthetic') is not False):
        raise ValueError('REAL_GPU_ARTIFACT_REQUIRED')
    if family == 'cap5' and (report.get('source_v2_model_ready_sha256') != anchors['V2']
                            or config.get('source_v2_model_ready_sha256') != anchors['V2']):
        raise ValueError('CANDIDATE_SOURCE_V2_CHANGED')
    threshold = report.get('threshold')
    if type(threshold) not in (float, int) or not math.isfinite(threshold) or not 0 < threshold < 1:
        raise ValueError('INVALID_SAVED_THRESHOLD')
    payload = _sealed(model, manifest, 'validation_predictions.jsonl')
    records = [parse(line) for line in payload.decode('utf-8-sig').splitlines() if line.strip()]
    if len(records) != 99:
        raise ValueError('EXPECTED_ALL_99_VALIDATION_REVIEWS')
    identities, gold, predicted = {}, [], []
    for row in records:
        if (set(row) != {'key', 'text_sha256', 'split', 'gold', 'predicted'}
                or row.get('split') != 'validation' or not isinstance(row.get('key'), str)
                or not row['key'] or row['key'] in identities
                or not isinstance(row.get('text_sha256'), str) or not HASH.fullmatch(row['text_sha256'])):
            raise ValueError('INVALID_OR_DUPLICATE_VALIDATION_RECORD')
        g, p = (_label_set(row[k], set(labels)) for k in ('gold', 'predicted'))
        identities[row['key']] = {'text_sha256': row['text_sha256'], 'gold': sorted(g)}
        gold.append(g)
        predicted.append(p)
    leaf = metric_sets(gold, predicted, labels)
    _check_leaf(report.get('validation', {}), leaf)
    parent = metric_sets(project_sets(gold, mapping), project_sets(predicted, mapping),
                         list(dict.fromkeys(mapping.values())))
    delta = {key + '_percentage_points': (parent[key] - leaf[key]) * 100
             if parent[key] is not None and leaf[key] is not None else None
             for key in ('precision', 'recall', 'micro_f1', 'exact_match')}
    return {'identities': identities, 'metadata': metadata,
            'condition': {'settings': report.get('settings'),
                          'source_settings': config.get('source_settings'),
                          'changed_setting': config.get('changed_setting'),
                          'report_changed_setting': report.get('changed_setting'),
                          'silver_checkpoint_sha256': report.get('silver_checkpoint_sha256'),
                          'source_silver_ready_sha256': config.get('source_silver_ready_sha256')},
            'public': {'status': 'SCORED', 'synthetic': report.get('synthetic'),
                       'model_ready_sha256': ready_hash, 'best_epoch': report.get('best_epoch'),
                       'selected_threshold': threshold, 'leaf_146': leaf, 'parent_24': parent,
                       'scoring_scope_delta': delta,
                       'input_sha256': {'run.json': digest(config_bytes), 'READY.json': ready_hash,
                                        'report.json': digest(report_bytes),
                                        'validation_predictions.jsonl': digest(payload)}}}


def run_evaluation(runs, taxonomy_path, anchors=None, require_real=True):
    anchors = MODEL_ANCHORS if anchors is None else anchors
    mapping, parent_names = load_taxonomy(taxonomy_path)
    loaded = {family: load_model(path, family, mapping, anchors, require_real)
              for family, path in runs.items()}
    reference = loaded['V1']
    for value in loaded.values():
        if value['public']['status'] == 'SCORED':
            if value['identities'] != reference['identities'] or value['metadata'] != reference['metadata']:
                raise ValueError('CROSS_MODEL_VALIDATION_COHORT_CHANGED')
    candidate = loaded.get('cap5')
    if candidate and candidate['public']['status'] == 'SCORED':
        source = loaded['V2']['condition']
        condition = candidate['condition']
        settings = dict(source['settings'])
        settings['positive_weight_cap'] = 5.
        change = {'name': 'human_positive_weight_cap', 'before': 50., 'after': 5.}
        silver = source['silver_checkpoint_sha256']
        if (source['settings'].get('positive_weight_cap') != 50.
                or not isinstance(silver, str) or not HASH.fullmatch(silver)
                or condition['source_settings'] != source['settings']
                or condition['settings'] != settings
                or condition['changed_setting'] != change or condition['report_changed_setting'] != change
                or condition['silver_checkpoint_sha256'] != silver
                or condition['source_silver_ready_sha256'] != silver):
            raise ValueError('CANDIDATE_CAP5_CONDITION_CHANGED')
    return {'schema': SCHEMA, 'primary_scoring': 'parent_polarity_24',
            'created_at_kst': datetime.now(ZoneInfo('Asia/Seoul')).isoformat(),
            'dataset_sha256': DATASET_SHA256, 'taxonomy_sha256': TAXONOMY_SHA256,
            'validation_reviews': 99,
            'cohort_alignment_sha256': digest(canonical(reference['identities'])),
            'models': {name: value['public'] for name, value in loaded.items()},
            'parent_names': parent_names,
            'facts': {'training_executed': False, 'model_inference_executed': False,
                      'model_weights_opened': False, 'source_text_opened': False,
                      'train_rows_opened': False, 'final_test_opened': False, 'api_requests': 0,
                      'thresholds_changed': False, 'models_reselected': False,
                      'all_validation_rows_aligned': True},
            'interpretation': {
                'unit': 'distinct validation review x parent category x polarity',
                'mixed': 'positive and negative retained independently; never vote or cancel',
                'scope_delta': 'same stored predictions under different scoring tasks; not model improvement',
                'statistical_significance_claimed': False,
                'exact_match': 'all 24 decisions agree for one review, including no-aspect reviews',
                'hamming_loss': 'includes many absent outputs; not the headline accuracy',
                'macro': 'all-output macro includes all 24; supported macro excludes zero-support labels',
                'limits': 'repeated development validation, single seed; no final-test performance claim',
            }}


def _write_new(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(data)


def save_report(result, output, runs):
    output = Path(output).absolute()
    code = Path(__file__).resolve().parent
    repository = code.parent if (code.parent / 'ml/reviews').is_dir() else code
    if (output.exists() or output.is_symlink() or any(p.is_symlink() for p in output.parents)
            or any(output.resolve().is_relative_to(Path(path).resolve())
                   or Path(path).resolve().is_relative_to(output.resolve()) for path in runs.values())
            or output.resolve().is_relative_to(repository)):
        raise ValueError('NEW_PRIVATE_OUTPUT_OUTSIDE_CODE_AND_RUNS_REQUIRED')
    if not output.parent.is_dir():
        raise ValueError('OUTPUT_PARENT_DIRECTORY_REQUIRED')
    output.mkdir(mode=0o700)
    _write_new(output / 'comparison.json', (canonical(result) + '\n').encode('utf-8'))
    table = io.StringIO(newline='')
    writer = csv.writer(table)
    writer.writerow(['model', 'status', 'scope', 'reviews', 'threshold', 'precision', 'recall',
                     'micro_f1', 'macro_f1_all', 'macro_f1_supported', 'exact_match', 'TP', 'FP', 'FN'])
    for name, model in result['models'].items():
        if model['status'] != 'SCORED':
            writer.writerow([name, model['status']])
            continue
        for scope in ('leaf_146', 'parent_24'):
            m = model[scope]
            writer.writerow([name, model['status'], scope, m['reviews'], model['selected_threshold'],
                             m['precision'], m['recall'], m['micro_f1'],
                             m['macro_f1_all_labels_zero_division_0'], m['macro_f1_supported'],
                             m['exact_match'], m['tp'], m['fp'], m['fn']])
    _write_new(output / 'summary.csv', table.getvalue().encode('utf-8-sig'))
    hashes = {p.name: digest(p.read_bytes()) for p in sorted(output.iterdir())}
    _write_new(output / 'READY.json', (canonical({'schema': SCHEMA, 'files': hashes}) + '\n').encode())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--v1-run', default=DEFAULT_RUNS['V1'])
    parser.add_argument('--v2-run', default=DEFAULT_RUNS['V2'])
    parser.add_argument('--candidate-run', default=DEFAULT_RUNS['cap5'])
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    sibling = Path(__file__).with_name('taxonomy.json')
    taxonomy = sibling if sibling.is_file() else Path(__file__).resolve().parents[1] / 'ml/reviews/taxonomy.json'
    runs = {'V1': args.v1_run, 'V2': args.v2_run, 'cap5': args.candidate_run}
    output = args.out or ('/data/youtopia-private/parent-score-' +
                         datetime.now(ZoneInfo('Asia/Seoul')).strftime('%Y%m%d-%H%M%S-%fKST'))
    try:
        result = run_evaluation(runs, taxonomy)
        result['scorer_sha256'] = digest(Path(__file__).read_bytes())
        save_report(result, output, runs)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        # Never echo unknown labels, review keys, source text, or full exception data.
        reason = str(exc)
        safe_reason = reason if re.fullmatch(r'[A-Z][A-Z0-9_]{2,100}', reason) else 'INPUT_OR_OUTPUT_VALIDATION_FAILED'
        print('PARENT_SCORING_FAILED: ' + safe_reason, file=sys.stderr)
        return 2
    print('model scope precision recall micro_F1 exact_match TP FP FN')
    for name, model in result['models'].items():
        if model['status'] != 'SCORED':
            print(name, model['status'])
            continue
        for scope in ('leaf_146', 'parent_24'):
            m = model[scope]
            percentages = ['N/A' if m[key] is None else f'{m[key] * 100:.2f}%'
                           for key in ('precision', 'recall', 'micro_f1', 'exact_match')]
            print(name, scope, *percentages, m['tp'], m['fp'], m['fn'])
    print('REPORT:', output)
    print('동일 예측의 채점 범위 비교입니다. 모델 개선·통계적 유의성·최종 시험 결과를 뜻하지 않습니다.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
