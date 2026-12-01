"""Read cached validation scores only; emit aggregates without review text or keys.

Threshold sweeps are post-hoc diagnostics, never a new selection or inference stage.
Standalone delivery needs only Python and NumPy. No training modules are imported.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re

import numpy as np


SCHEMA = 'review-precision-diagnosis-v1'
DEFAULT_RUN = '/data/youtopia-private/run-r3-silver-pair-v2-20261129'
PINNED_DATASET = '9e5e095d138dd63f9c1efbe8b6a9b6b6bcfe3c382cdf730b8612f2d5a0d4a52c'
PINNED_V1 = '62cf6589d07e688dfd33a42441a987c4a68e94589c68e8b0cdedd0401854be2c'
PINNED_V2 = 'c527efe00f6e29155f5b0926e6921ff3f6547a7abc1de700baf86758aee7414b'
FAMILIES = {'v1': ('review-label-description-pair-run-v1', 'review-label-description-pair-model-v1'),
            'v2': ('review-silver-pair-run-v2', 'review-silver-pair-model-v2'),
            'candidate': ('review-precision-pair-run-v1', 'review-precision-pair-model-v1')}
FORBIDDEN = {'test.jsonl', 'source-inventory.jsonl', 'reviews_001_1000.jsonl',
             'model.safetensors', 'pytorch_model.bin', 'baseline.npz'}
DEFAULT_THRESHOLDS = (.01, .02, .03, .05, .07, .1, .15, .2, .3, .4, .5, .6, .7, .8, .9)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode('utf-8')).hexdigest()


def _regular(path):
    path = Path(path)
    if (path.name in FORBIDDEN or path.suffix in ('.safetensors', '.bin')
            or (path.suffix == '.npz' and path.name != 'validation_scores.npz')):
        raise ValueError('FORBIDDEN_TEST_INVENTORY_OR_WEIGHT_READ')
    if path.is_symlink() or any(p.is_symlink() for p in path.parents) or not path.is_file():
        raise ValueError('REGULAR_INPUT_REQUIRED')
    return path


def file_hash(path):
    h = hashlib.sha256()
    with _regular(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError('DUPLICATE_JSON_FIELD')
        result[key] = value
    return result


def parse(text):
    def reject(_):
        raise ValueError('NONFINITE_JSON')
    return json.loads(text, object_pairs_hook=_pairs, parse_constant=reject)


def read(path):
    return parse(_regular(path).read_text(encoding='utf-8-sig'))


def rows(path):
    return [parse(line) for line in _regular(path).read_text(encoding='utf-8-sig').splitlines() if line.strip()]


def _used(root, name):
    root = Path(root)
    relative = Path(name)
    if relative.is_absolute() or '..' in relative.parts:
        raise ValueError('UNSAFE_ARTIFACT_MEMBER')
    expected = read(root / 'READY.json').get('files', {}).get(relative.as_posix())
    path = root / relative
    if (not isinstance(expected, str) or not re.fullmatch('[a-f0-9]{64}', expected)
            or not path.resolve().is_relative_to(root.resolve()) or file_hash(path) != expected):
        raise ValueError('SEALED_INPUT_HASH_MISMATCH')
    return path


def _labels(value, allowed):
    if (not isinstance(value, list) or any(not isinstance(x, str) for x in value)
            or len(set(value)) != len(value) or not set(value) <= allowed):
        raise ValueError('INVALID_LABEL_SET')
    return set(value)


def _threshold(value):
    if type(value) not in (float, int) or not math.isfinite(value) or not 0 < value < 1:
        raise ValueError('INVALID_THRESHOLD')
    return float(value)


def _same(a, b):
    if isinstance(b, (float, int)) and not isinstance(b, bool):
        equal = type(a) in (float, int) and math.isfinite(a) and math.isclose(a, b, rel_tol=1e-8, abs_tol=1e-10)
    else:
        equal = a == b
    if not equal:
        raise ValueError('SAVED_METRIC_OR_IDENTITY_MISMATCH')


def metrics(truth, predicted, labels):
    truth = np.asarray(truth, dtype=bool); predicted = np.asarray(predicted, dtype=bool)
    if truth.shape != predicted.shape or truth.ndim != 2 or truth.shape[1] != len(labels) or not len(truth):
        raise ValueError('INVALID_METRIC_DIMENSIONS')
    tp = (truth & predicted).sum(0); fp = (~truth & predicted).sum(0); fn = (truth & ~predicted).sum(0)
    support = truth.sum(0); selected = predicted.sum(0)
    f1 = np.divide(2 * tp, 2 * tp + fp + fn, out=np.zeros(len(labels)), where=(2 * tp + fp + fn) != 0)
    ntp, nfp, nfn = map(int, (tp.sum(), fp.sum(), fn.sum()))
    none = ~truth.any(1); empty = ~predicted.any(1)
    return {'reviews': len(truth), 'label_count': len(labels), 'tp': ntp, 'fp': nfp, 'fn': nfn,
        'precision': ntp / (ntp + nfp) if ntp + nfp else None,
        'recall': ntp / (ntp + nfn) if ntp + nfn else None,
        'micro_f1': 2 * ntp / (2 * ntp + nfp + nfn) if 2 * ntp + nfp + nfn else 0.,
        'macro_f1_all_labels_zero_division_0': float(f1.mean()),
        'macro_f1_supported': float(f1[support > 0].mean()) if (support > 0).any() else None,
        'exact_match': float((truth == predicted).all(1).mean()), 'hamming_loss': float((truth != predicted).mean()),
        'no_aspect': {'gold_reviews': int(none.sum()), 'predicted_reviews': int(empty.sum()),
            'correct_reviews': int((none & empty).sum()), 'false_positive_reviews': int((none & ~empty).sum()),
            'false_positive_labels': int(predicted[none].sum()), 'missed_positive_reviews': int((~none & empty).sum())},
        'per_label': [{'label': label, 'support': int(support[i]), 'predicted': int(selected[i]),
            'tp': int(tp[i]), 'fp': int(fp[i]), 'fn': int(fn[i]),
            'precision': float(tp[i] / selected[i]) if selected[i] else None,
            'recall': float(tp[i] / support[i]) if support[i] else None,
            'f1': float(f1[i]) if support[i] else None} for i, label in enumerate(labels)]}


def _check_metrics(saved, actual):
    if not isinstance(saved, dict):
        raise ValueError('SAVED_METRICS_REQUIRED')
    for key in ('reviews', 'label_count', 'micro_f1', 'macro_f1_all_labels_zero_division_0',
                'macro_f1_supported', 'exact_match', 'hamming_loss'):
        _same(saved.get(key), actual[key])
    for key in ('gold_reviews', 'predicted_reviews', 'correct_reviews'):
        _same(saved.get('no_aspect', {}).get(key), actual['no_aspect'][key])
    if not isinstance(saved.get('per_label'), list) or len(saved['per_label']) != len(actual['per_label']):
        raise ValueError('SAVED_LABEL_ORDER_CHANGED')
    for previous, current in zip(saved['per_label'], actual['per_label']):
        for key, value in current.items():
            _same(previous.get(key), value)
    for key in ('tp', 'fp', 'fn', 'precision', 'recall'):
        if key in saved:
            _same(saved[key], actual[key])


def _dataset(reference):
    root = Path(reference) / 'dataset'; meta = read(root / 'READY.json')['metadata']; labels = meta.get('labels')
    if (not isinstance(labels, list) or not labels or len(set(labels)) != len(labels)
            or any(not isinstance(x, str) or not re.fullmatch(r'[A-Z_]+\.[A-Z_]+::(?:긍정|부정)', x) for x in labels)
            or meta.get('source_format') != 'youtopia-training-export-r3'
            or meta.get('label_schema_sha256') != digest(canonical(labels))
            or meta.get('label_to_id_sha256') != digest(canonical({x: i for i, x in enumerate(labels)}))
            or type(meta.get('synthetic')) is not bool):
        raise ValueError('DATASET_SCHEMA_CHANGED')
    dataset_hash = file_hash(root / 'READY.json')
    if not meta['synthetic'] and (dataset_hash != PINNED_DATASET or len(labels) != 146
            or meta.get('split_counts') != {'train': 794, 'validation': 99, 'test': 99}):
        raise ValueError('PINNED_REAL_DATASET_REQUIRED')
    loaded = {}; keys = set(); games = {}
    for split in ('train', 'validation'):
        records = rows(_used(root, split + '.jsonl')); loaded[split] = records
        if not records or len(records) != meta['split_counts'][split]:
            raise ValueError('SPLIT_COUNT_CHANGED')
        games[split] = set()
        for row in records:
            if (not isinstance(row.get('key'), str) or row['key'] in keys or not row['key']
                    or not isinstance(row.get('text'), str) or not row['text'].strip()
                    or digest(row['text']) != row.get('text_sha256')):
                raise ValueError('DATASET_TEXT_OR_KEY_CHANGED')
            _labels(row.get('labels'), set(labels)); keys.add(row['key']); games[split].add(str(row.get('appid')))
    if games['train'] & games['validation']:
        raise ValueError('TRAIN_VALIDATION_GAME_OVERLAP')
    truth = np.asarray([[x in row['labels'] for x in labels] for row in loaded['validation']], dtype=bool)
    human_support = np.asarray([sum(x in row['labels'] for row in loaded['train']) for x in labels], dtype=int)
    return root, meta, loaded, truth, human_support, dataset_hash


def _config(run):
    config = read(run / 'run.json')
    if file_hash(run / 'run.json') != read(run / 'RUN_SHA256.json').get('run_json_sha256'):
        raise ValueError('RUN_CONFIG_HASH_CHANGED')
    return config


def _vector(value, size, maximum):
    if (not isinstance(value, list) or len(value) != size
            or any(type(n) is not int or not 0 <= n <= maximum for n in value)):
        raise ValueError('INVALID_TRAINING_SUPPORT_VECTOR')
    return np.asarray(value, dtype=int)


def _support(report, family, human, train_count):
    size = len(human)
    if family == 'v1':
        if not np.array_equal(_vector(report.get('training_positive_support'), size, train_count), human):
            raise ValueError('HUMAN_TRAIN_SUPPORT_CHANGED')
        return np.zeros(size, dtype=int), human
    phases = report.get('phase_training_support', {}); n = report.get('silver_reviews')
    if type(n) is not int or n < 1:
        raise ValueError('SILVER_COUNT_REQUIRED')
    silver = _vector(phases.get('silver'), size, n)
    if (not np.array_equal(_vector(phases.get('human'), size, train_count), human)
            or not np.array_equal(_vector(phases.get('combined'), size, n + train_count), silver + human)):
        raise ValueError('PHASE_TRAIN_SUPPORT_CHANGED')
    return silver, silver + human


def _compact(value):
    result = {k: value[k] for k in ('reviews', 'tp', 'fp', 'fn', 'precision', 'recall', 'micro_f1',
        'macro_f1_supported', 'macro_f1_all_labels_zero_division_0', 'exact_match', 'no_aspect')}
    result['predicted_labels'] = value['tp'] + value['fp']
    return result


def _partition(truth, predicted, human, silver):
    fp = ~truth & predicted; val = truth.sum(0)
    cells = []
    for h in (False, True):
        for v in (False, True):
            mask = ((human > 0) == h) & ((val > 0) == v)
            cells.append({'human_train_support_positive': h, 'validation_support_positive': v,
                'registered_outputs': int(mask.sum()), 'false_positive_labels': int(fp[:, mask].sum())})
    absent = human == 0
    return {'total_false_positive_labels': int(fp.sum()), 'human_validation_support_cells': cells,
        'human_support_zero': {'false_positive_labels': int(fp[:, absent].sum()),
            'silver_only_false_positive_labels': int(fp[:, absent & (silver > 0)].sum()),
            'unseen_in_human_and_silver_false_positive_labels': int(fp[:, absent & (silver == 0)].sum())},
        'human_support_positive_false_positive_labels': int(fp[:, ~absent].sum()),
        'validation_support_zero_false_positive_labels': int(fp[:, val == 0].sum()),
        'validation_support_positive_false_positive_labels': int(fp[:, val > 0].sum()),
        'no_aspect': {'gold_reviews': int((~truth.any(1)).sum()),
            'false_positive_reviews': int((~truth.any(1) & predicted.any(1)).sum()),
            'false_positive_labels': int(predicted[~truth.any(1)].sum())},
        'partition_note': 'Human/validation cells are disjoint and sum to total FP; no-aspect overlaps those cells.'}


def _model(run, family, meta, loaded, truth, human, dataset_hash, source_config, source_ready):
    config = _config(run); expected_run, expected_model = FAMILIES[family]; root = run / 'model'
    report = read(_used(root, 'report.json')); ready_hash = file_hash(root / 'READY.json')
    if (config.get('schema') != expected_run or report.get('schema') != expected_model
            or Path(config.get('reference_run', '')).resolve() != Path(source_config['reference_run']).resolve()
            or config.get('identities', {}).get('dataset_sha256') != dataset_hash
            or config['identities'].get('train_sha256') != file_hash(Path(config['reference_run']) / 'dataset/train.jsonl')
            or config['identities'].get('validation_sha256') != file_hash(Path(config['reference_run']) / 'dataset/validation.jsonl')
            or report.get('dataset_sha256') != dataset_hash or report.get('dataset') != meta
            or report.get('run_sha256') != file_hash(run / 'run.json')
            or report.get('settings') != config.get('settings')
            or report.get('test_used_for_selection') is not False or report.get('final_test_opened') is not False
            or report.get('code_identity') != config.get('code_identity')):
        raise ValueError('MODEL_RUN_OR_DATASET_LINEAGE_CHANGED')
    if config.get('identities') != {k: v for k, v in source_config['identities'].items()
                                  if k in config['identities']}:
        raise ValueError('REFERENCE_IDENTITY_CHANGED')
    if family == 'candidate' and (config.get('source_v2_model_ready_sha256') != source_ready
            or report.get('source_v2_model_ready_sha256') != source_ready):
        raise ValueError('CANDIDATE_SOURCE_V2_CHANGED')
    if not meta['synthetic'] and family in ('v1', 'v2') and ready_hash != {'v1': PINNED_V1, 'v2': PINNED_V2}[family]:
        raise ValueError('PINNED_SOURCE_MODEL_CHANGED')
    predictions = rows(_used(root, 'validation_predictions.jsonl')); labels = meta['labels']; allowed = set(labels)
    if len(predictions) != len(loaded['validation']):
        raise ValueError('SAVED_PREDICTION_COUNT_CHANGED')
    binary = []
    for row, saved in zip(loaded['validation'], predictions):
        if (any(saved.get(k) != row[k] for k in ('key', 'text_sha256'))
                or saved.get('split') != 'validation' or _labels(saved.get('gold'), allowed) != set(row['labels'])):
            raise ValueError('SAVED_PREDICTION_ORDER_OR_IDENTITY_CHANGED')
        selected = _labels(saved.get('predicted'), allowed); binary.append([label in selected for label in labels])
    binary = np.asarray(binary, dtype=bool); score_path = _used(root, 'validation_scores.npz')
    with _regular(score_path).open('rb') as stream, np.load(stream, allow_pickle=False) as archive:
        if set(archive.files) != {'scores', 'labels'} or archive['labels'].tolist() != labels:
            raise ValueError('SAVED_SCORE_LABEL_ORDER_CHANGED')
        scores = np.asarray(archive['scores'])
    if (scores.shape != truth.shape or scores.dtype.kind not in 'fi' or not np.isfinite(scores).all()
            or (scores < 0).any() or (scores > 1).any()):
        raise ValueError('INVALID_CACHED_SCORES')
    selected_threshold = _threshold(report.get('threshold'))
    if not np.array_equal(scores >= selected_threshold, binary):
        raise ValueError('SCORES_AND_SAVED_PREDICTIONS_DISAGREE')
    actual = metrics(truth, binary, labels); _check_metrics(report.get('validation'), actual)
    for item in report.get('threshold_candidates', []):
        threshold = _threshold(item.get('threshold'))
        _check_metrics(item.get('metrics'), metrics(truth, scores >= threshold, labels))
    silver, combined = _support(report, family, human, len(loaded['train']))
    cap = report.get('settings', {}).get('positive_weight_cap')
    weights = report.get('positive_loss_weights')
    if (type(cap) not in (int, float) or not math.isfinite(cap) or not 1 <= cap <= 50
            or not isinstance(weights, list) or len(weights) != len(labels)
            or any(type(n) not in (int, float) or not math.isfinite(n) or not 1 <= n <= 50 for n in weights)):
        raise ValueError('CLASS_WEIGHTS_OR_CAP_REQUIRED')
    expected_weights = np.ones(len(labels))
    observed = (human > 0) & (human < len(loaded['train']))
    expected_weights[observed] = np.clip((len(loaded['train']) - human[observed]) / human[observed], 1, cap)
    if not np.allclose(np.asarray(weights, dtype=float), expected_weights, rtol=1e-8, atol=1e-10):
        raise ValueError('HUMAN_CLASS_WEIGHTS_CHANGED')
    details = []
    for i, item in enumerate(actual['per_label']):
        details.append({**item, 'human_train_support': int(human[i]), 'silver_train_support': int(silver[i]),
            'combined_train_support': int(combined[i]), 'positive_loss_weight': float(expected_weights[i]),
            'human_zero_weight_fixed_one': bool(human[i] == 0)})
    return {'report': report, 'config': config, 'scores': scores, 'binary': binary, 'silver_support': silver,
        'public': {'schema': report['schema'], 'model_ready_sha256': ready_hash,
            'input_hashes': {name: file_hash(root / name) for name in
                ('READY.json', 'report.json', 'validation_predictions.jsonl', 'validation_scores.npz')},
            'run_json_sha256': file_hash(run / 'run.json'), 'coverage': 1.,
            'selected_threshold': selected_threshold, 'best_epoch': report.get('best_epoch'),
            'positive_weight_cap': cap, 'selected_metrics': _compact(actual),
            'false_positive_partition': _partition(truth, binary, human, silver), 'per_label': details}}


def diagnose(run=DEFAULT_RUN, candidate_run=None, reference_run=None, v1_run=None,
             output_dir=None, thresholds=None, top_n=20):
    source = Path(run).resolve(); source_config = _config(source)
    reference = Path(reference_run or source_config['reference_run']).resolve()
    prior = Path(v1_run or source_config['prior_pair_run']).resolve()
    if reference != Path(source_config['reference_run']).resolve() or prior != Path(source_config['prior_pair_run']).resolve():
        raise ValueError('SOURCE_REFERENCE_PATH_CHANGED')
    if type(top_n) is not int or not 1 <= top_n <= 146:
        raise ValueError('INVALID_TOP_N')
    candidates = [_threshold(t) for t in (DEFAULT_THRESHOLDS if thresholds is None else thresholds)]
    if not candidates or len(candidates) != len(set(candidates)):
        raise ValueError('DISTINCT_THRESHOLD_CANDIDATES_REQUIRED')
    dataset, meta, loaded, truth, human, dataset_hash = _dataset(reference)
    source_ready = file_hash(source / 'model/READY.json')
    paths = {'v1': prior, 'v2': source}
    if candidate_run is not None:
        paths['candidate'] = Path(candidate_run).resolve()
    models = {name: _model(path, name, meta, loaded, truth, human, dataset_hash, source_config, source_ready)
              for name, path in paths.items()}
    if 'candidate' in models and not np.array_equal(models['candidate']['silver_support'], models['v2']['silver_support']):
        raise ValueError('CANDIDATE_SOURCE_SILVER_SUPPORT_CHANGED')
    if 'candidate' in models:
        child = models['candidate']; config = child['config']; report = child['report']; parent = models['v2']['report']
        expected_settings = {**source_config['settings'], 'positive_weight_cap': 5.}
        expected_change = {'name': 'human_positive_weight_cap', 'before': 50., 'after': 5.}
        expected_source = {'source_run_sha256': file_hash(source / 'run.json'),
            'source_model_ready_sha256': source_ready,
            'source_model_report_sha256': file_hash(source / 'model/report.json'),
            'source_model_scores_sha256': file_hash(source / 'model/validation_scores.npz'),
            'source_silver_ready_sha256': parent.get('silver_checkpoint_sha256'),
            'source_descriptions_ready_sha256': source_config.get('descriptions_sha256')}
        if (Path(config.get('source_run', '')).resolve() != source
                or source_config['settings'].get('positive_weight_cap') != 50.
                or config.get('source_identities') != expected_source
                or config.get('source_settings') != source_config['settings']
                or config.get('settings') != expected_settings or config.get('changed_setting') != expected_change
                or report.get('changed_setting') != expected_change
                or config.get('source_silver_ready_sha256') != parent.get('silver_checkpoint_sha256')
                or report.get('source_silver_ready_sha256') != parent.get('silver_checkpoint_sha256')
                or report.get('silver_checkpoint_sha256') != parent.get('silver_checkpoint_sha256')
                or report.get('constants') != parent.get('constants')
                or report.get('descriptions_sha256') != config.get('descriptions_sha256')
                or report.get('source_weighting_experiment') is not False
                or report.get('silver_retraining_executed') is not False
                or report.get('silver_epochs_executed') != 0):
            raise ValueError('CANDIDATE_SINGLE_CAP5_CHANGE_OR_PARENT_CHANGED')
    for name, model in models.items():
        public = model['public']; sweeps = sorted(set(candidates + [public['selected_threshold']]))
        public['threshold_table'] = []
        for threshold in sweeps:
            predicted = model['scores'] >= threshold; value = metrics(truth, predicted, meta['labels'])
            public['threshold_table'].append({'threshold': threshold, 'is_saved_selected_threshold': threshold == public['selected_threshold'],
                'precision': value['precision'], 'recall': value['recall'], 'micro_f1': value['micro_f1'],
                'macro_f1_supported': value['macro_f1_supported'],
                'macro_f1_all_labels_zero_division_0': value['macro_f1_all_labels_zero_division_0'],
                'tp': value['tp'], 'fp': value['fp'], 'fn': value['fn'], 'coverage': 1.,
                'predicted_labels': value['tp'] + value['fp'],
                'predicted_empty_reviews': value['no_aspect']['predicted_reviews'],
                'missed_positive_reviews': value['no_aspect']['missed_positive_reviews'],
                'no_aspect_false_positive_reviews': value['no_aspect']['false_positive_reviews'],
                'no_aspect_false_positive_labels': value['no_aspect']['false_positive_labels']})
        public['top_false_positive_outputs'] = sorted([r for r in public['per_label'] if r['fp']],
                                                    key=lambda r: (-r['fp'], r['label']))[:top_n]
    cross = []
    for i, label in enumerate(meta['labels']):
        values = {name: {k: model['public']['per_label'][i][k] for k in
            ('tp', 'fp', 'fn', 'predicted', 'silver_train_support', 'combined_train_support', 'positive_loss_weight')}
            for name, model in models.items()}
        item = {'label': label, 'human_train_support': int(human[i]), 'validation_support': int(truth[:, i].sum()), 'models': values}
        if 'candidate' in models:
            item['human_positive_loss_weight_directly_changed'] = not math.isclose(
                values['v2']['positive_loss_weight'], values['candidate']['positive_loss_weight'])
        cross.append(item)
    pair_comparisons = {}
    for previous, current in [('v1', 'v2')] + ([('v2', 'candidate')] if 'candidate' in models else []):
        a, b = (models[name]['binary'] for name in (previous, current))
        pair_comparisons[previous + '_to_' + current] = {
            'selected_thresholds_differ': models[previous]['public']['selected_threshold'] != models[current]['public']['selected_threshold'],
            'true_positive_cells_gained': int((truth & ~a & b).sum()),
            'true_positive_cells_lost': int((truth & a & ~b).sum()),
            'false_positive_cells_added': int((~truth & ~a & b).sum()),
            'false_positive_cells_removed': int((~truth & a & ~b).sum()),
            'note': 'Saved selections may use different thresholds; cell changes do not isolate causal effects.'}
    if 'candidate' in models:
        changed = np.asarray([row['human_positive_loss_weight_directly_changed'] for row in cross])
        for name in ('v2', 'candidate'):
            predicted = models[name]['binary']; fp = ~truth & predicted
            models[name]['public']['human_weight_change_fp_groups'] = {
                'directly_changed_weight_outputs': int(changed.sum()),
                'fp_on_directly_changed_weight_outputs': int(fp[:, changed].sum()),
                'fp_on_unchanged_weight_outputs': int(fp[:, ~changed].sum()),
                'fp_on_human_zero_weight_one_outputs': int(fp[:, human == 0].sum()),
                'note': 'Human-zero group is a subset of unchanged weights, not an additional disjoint category.'}
    result = {'schema': SCHEMA, 'status': 'CACHED_VALIDATION_DIAGNOSTIC_ONLY', 'synthetic': meta['synthetic'],
        'dataset_sha256': dataset_hash, 'dataset_inputs_sha256': {name: file_hash(dataset / name) for name in
            ('READY.json', 'train.jsonl', 'validation.jsonl')}, 'validation_reviews': len(truth),
        'validation_games': len({str(row.get('appid')) for row in loaded['validation']}),
        'registered_outputs': len(meta['labels']), 'validation_supported_outputs': int((truth.sum(0) > 0).sum()),
        'positive_gold_labels': int(truth.sum()), 'no_aspect_gold_reviews': int((~truth.any(1)).sum()),
        'models': {name: model['public'] for name, model in models.items()}, 'cross_model_per_label': cross,
        'paired_selected_prediction_changes': pair_comparisons,
        'scope': {'final_test_opened': False, 'source_inventory_opened': False, 'inference_performed': False,
            'model_weight_files_read': False, 'source_files_changed': False, 'api_requests': 0,
            'raw_reviews_or_keys_in_output': False, 'threshold_selection_performed': False},
        'limits': ['Repeated development validation, not independent test accuracy.',
            'All threshold rows are post-hoc diagnostics on one saved checkpoint; no threshold is selected or written back.',
            'Coverage is cached prediction completeness, not the fraction of reviews receiving a nonempty prediction.',
            'Human-support-zero outputs retain positive weight one; cap changes can affect them indirectly through shared parameters or selected threshold.',
            'Support cross-tabs identify exposure groups, not semantic causes or whether a review actually mentions an aspect.',
            'No-aspect FP counts overlap the disjoint human/validation support partitions.',
            'Weighted BCE from different positive-weight caps is not directly comparable.']}
    if output_dir is not None:
        output = Path(output_dir)
        if output.exists() or output.is_symlink() or any(p.is_symlink() for p in output.parents):
            raise FileExistsError('NEW_OUTPUT_DIRECTORY_REQUIRED')
        output = output.resolve(); candidate = paths.get('candidate')
        permitted_candidate_child = candidate is not None and output.parent == candidate and output.name.startswith('diagnostics')
        for name, root in [('reference', reference), ('source', source), ('prior', prior), ('dataset', dataset),
                           ('code', Path(__file__).resolve().parent.parent), *paths.items()]:
            if output.is_relative_to(root) or root.is_relative_to(output):
                if name == 'candidate' and permitted_candidate_child:
                    continue
                raise ValueError('OUTPUT_OVERLAPS_READ_ONLY_INPUTS_OR_CODE')
        output.mkdir(parents=True, mode=0o700)
        report_path = output / 'diagnosis.json'; report_path.write_text(canonical(result) + '\n', encoding='utf-8')
        (output / 'READY.json').write_text(canonical({'metadata': {'schema': SCHEMA, 'dataset_sha256': dataset_hash,
            'final_test_opened': False}, 'files': {'diagnosis.json': file_hash(report_path)}}) + '\n', encoding='utf-8')
    return result


def summarize(result):
    """Small console projection; the complete aggregate report remains unchanged."""
    models = {}
    for name, value in result['models'].items():
        models[name] = {key: value[key] for key in ('selected_threshold', 'best_epoch', 'positive_weight_cap',
            'coverage', 'selected_metrics', 'false_positive_partition')}
        models[name]['top_false_positive_outputs'] = value['top_false_positive_outputs'][:8]
        if 'human_weight_change_fp_groups' in value:
            models[name]['human_weight_change_fp_groups'] = value['human_weight_change_fp_groups']
        models[name]['posthoc_highest_micro_f1_row_diagnostic_only'] = max(
            value['threshold_table'], key=lambda row: row['micro_f1'])
    return {key: result[key] for key in ('schema', 'status', 'synthetic', 'dataset_sha256', 'validation_reviews',
        'validation_games', 'registered_outputs', 'validation_supported_outputs', 'positive_gold_labels',
        'no_aspect_gold_reviews', 'scope', 'limits')} | {
        'models': models, 'paired_selected_prediction_changes': result['paired_selected_prediction_changes'],
        'console_projection': 'summary only; full --out diagnosis.json retains all aggregate threshold/label rows'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', default=DEFAULT_RUN); parser.add_argument('--candidate-run')
    parser.add_argument('--reference-run'); parser.add_argument('--v1-run'); parser.add_argument('--out')
    parser.add_argument('--summary', action='store_true')
    parser.add_argument('--thresholds', nargs='+', type=float); parser.add_argument('--top-n', type=int, default=20)
    args = parser.parse_args(argv)
    result = diagnose(args.run, args.candidate_run, args.reference_run, args.v1_run, args.out, args.thresholds, args.top_n)
    print(canonical(summarize(result) if args.summary else result))


if __name__ == '__main__':
    main()
