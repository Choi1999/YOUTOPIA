"""Audit saved validation predictions without inference, weights, or test access.

Standalone Python standard library only. Files actually used are verified against
their READY manifests; unused model weights and final-test files are NOT opened.
Diagnostic projections do not replace the fine-label gold or selection metric.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re


SCHEMA = 'review-validation-error-diagnosis-v1'
FORBIDDEN = {'test.jsonl', 'source-inventory.jsonl', 'model.safetensors', 'pytorch_model.bin', 'baseline.npz'}
DEFAULT_REFERENCE = '/data/youtopia-private/run-r3-sparse-e10-20261129'
DEFAULT_NLI = '/data/youtopia-private/run-r3-aux-nli-20261129'
DEFAULT_STEAM = '/data/youtopia-private/run-r3-aux-steam-20261129'


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode('utf-8')).hexdigest()


def _regular(path):
    path = Path(path)
    if path.name in FORBIDDEN or path.suffix in ('.safetensors', '.npz', '.bin'):
        raise ValueError('FORBIDDEN_DIAGNOSTIC_READ')
    if path.is_symlink() or not path.is_file():
        raise ValueError('REGULAR_DIAGNOSTIC_FILE_REQUIRED')
    return path


def file_hash(path):
    result = hashlib.sha256()
    with _regular(path).open('rb') as stream:
        for part in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(part)
    return result.hexdigest()


def _pairs(values):
    result = {}
    for key, value in values:
        if key in result:
            raise ValueError('DUPLICATE_JSON_FIELD')
        result[key] = value
    return result


def parse(value):
    def reject(_):
        raise ValueError('NONFINITE_JSON')
    return json.loads(value, object_pairs_hook=_pairs, parse_constant=reject)


def read(path):
    return parse(_regular(path).read_text(encoding='utf-8-sig'))


def rows(path):
    return [parse(line) for line in _regular(path).read_text(encoding='utf-8-sig').splitlines() if line.strip()]


def used(root, relative):
    """Verify only an explicitly requested, bounded artifact member."""
    root = Path(root).resolve()
    relative = Path(relative)
    if relative.is_absolute() or '..' in relative.parts:
        raise ValueError('UNSAFE_ARTIFACT_MEMBER')
    manifest = read(root / 'READY.json')
    name = relative.as_posix()
    expected = manifest.get('files', {}).get(name)
    path = root / relative
    if (not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected)
            or not path.resolve().is_relative_to(root)
            or any((root / parent).is_symlink() for parent in relative.parents)
            or file_hash(path) != expected):
        raise ValueError('USED_ARTIFACT_FILE_HASH_MISMATCH:' + name)
    return path


def _same(actual, expected, name):
    if actual is None or expected is None:
        okay = actual is expected
    elif isinstance(expected, (float, int)) and not isinstance(expected, bool):
        okay = isinstance(actual, (float, int)) and math.isclose(actual, expected, rel_tol=1e-8, abs_tol=1e-10)
    else:
        okay = actual == expected
    if not okay:
        raise ValueError('SAVED_METRIC_OR_IDENTITY_MISMATCH:' + name)


def _labels(values, allowed):
    if not isinstance(values, list) or len(values) != len(set(values)) or not set(values) <= allowed:
        raise ValueError('INVALID_LABEL_SET')
    return set(values)


def metrics(gold, predicted, labels):
    counts = []
    for label in labels:
        tp = sum(label in g and label in p for g, p in zip(gold, predicted))
        fp = sum(label not in g and label in p for g, p in zip(gold, predicted))
        fn = sum(label in g and label not in p for g, p in zip(gold, predicted))
        support = tp + fn; selected = tp + fp
        counts.append({'label': label, 'support': support, 'predicted': selected,
                       'tp': tp, 'fp': fp, 'fn': fn,
                       'precision': tp / selected if selected else None,
                       'recall': tp / support if support else None,
                       'f1': 2 * tp / (2 * tp + fp + fn) if support else None})
    tp = sum(row['tp'] for row in counts); fp = sum(row['fp'] for row in counts); fn = sum(row['fn'] for row in counts)
    supported = [row['f1'] for row in counts if row['support']]
    return {'reviews': len(gold), 'label_count': len(labels), 'tp': tp, 'fp': fp, 'fn': fn,
            'predicted_labels': tp + fp, 'positive_gold_labels': tp + fn,
            'precision': tp / (tp + fp) if tp + fp else None,
            'recall': tp / (tp + fn) if tp + fn else None,
            'micro_f1': 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.,
            'macro_f1_all_labels_zero_division_0': sum(supported) / len(labels),
            'macro_f1_supported': sum(supported) / len(supported) if supported else None,
            'exact_match': sum(g == p for g, p in zip(gold, predicted)) / len(gold),
            'hamming_loss': (fp + fn) / (len(gold) * len(labels)),
            'no_aspect': {'gold_reviews': sum(not g for g in gold),
                          'predicted_reviews': sum(not p for p in predicted),
                          'correct_reviews': sum(not g and not p for g, p in zip(gold, predicted)),
                          'false_positive_reviews': sum(not g and bool(p) for g, p in zip(gold, predicted)),
                          'missed_positive_reviews': sum(bool(g) and not p for g, p in zip(gold, predicted)),
                          'false_positive_labels': sum(len(p) for g, p in zip(gold, predicted) if not g)},
            'per_label': counts}


def _check_saved_metrics(saved, actual):
    for key in ('reviews', 'label_count', 'micro_f1', 'macro_f1_all_labels_zero_division_0',
                'macro_f1_supported', 'exact_match', 'hamming_loss'):
        _same(saved.get(key), actual[key], key)
    for key in ('gold_reviews', 'predicted_reviews', 'correct_reviews'):
        _same(saved.get('no_aspect', {}).get(key), actual['no_aspect'][key], 'no_aspect.' + key)
    original = saved.get('per_label')
    if not isinstance(original, list) or len(original) != len(actual['per_label']):
        raise ValueError('SAVED_PER_LABEL_ORDER_MISMATCH')
    for previous, current in zip(original, actual['per_label']):
        for key, value in current.items():
            _same(previous.get(key), value, current['label'] + '.' + key)


def dataset_inputs(reference):
    dataset = Path(reference) / 'dataset'
    metadata = read(dataset / 'READY.json')['metadata']
    labels = metadata.get('labels')
    if (metadata.get('source_format') != 'youtopia-training-export-r3'
            or not isinstance(labels, list) or not labels or len(set(labels)) != len(labels)
            or any(not isinstance(label, str) or not re.fullmatch(r'[A-Z_]+\.[A-Z_]+::(긍정|부정)', label) for label in labels)
            or metadata.get('label_schema_sha256') != digest(canonical(labels))
            or metadata.get('label_to_id_sha256') != digest(canonical({label: i for i, label in enumerate(labels)}))):
        raise ValueError('DATASET_LABEL_SCHEMA_MISMATCH')
    if not metadata.get('synthetic') and len(labels) != 146:
        raise ValueError('REAL_R3_REQUIRES_146_OUTPUTS')
    if 'source_labels' in metadata:
        translated = [label.replace('::POSITIVE', '::긍정').replace('::NEGATIVE', '::부정')
                      for label in metadata['source_labels']]
        _same(translated, labels, 'source_label_translation')
    loaded = {}; all_keys = set(); games = {}
    allowed = set(labels)
    for split in ('train', 'validation'):
        loaded[split] = rows(used(dataset, split + '.jsonl'))
        _same(len(loaded[split]), metadata['split_counts'][split], split + '.count')
        if not loaded[split]:
            raise ValueError('EMPTY_TRAIN_OR_VALIDATION')
        games[split] = set()
        for row in loaded[split]:
            if (not isinstance(row.get('key'), str) or row['key'] in all_keys
                    or not isinstance(row.get('text'), str) or not row['text'].strip()
                    or digest(row['text']) != row.get('text_sha256')):
                raise ValueError('INVALID_TARGET_INPUT_OR_KEY')
            _labels(row.get('labels'), allowed)
            all_keys.add(row['key']); games[split].add(str(row.get('appid')))
    if games['train'] & games['validation']:
        raise ValueError('TRAIN_VALIDATION_GAME_OVERLAP')
    return dataset, metadata, loaded


def _bound_reference_model(reference, container, kind, seed, dataset_hash):
    parent = Path(reference) / container
    selection = read(used(parent, 'selection.json'))
    _same(selection.get('dataset_sha256'), dataset_hash, 'selection.dataset_sha256')
    if selection.get('test_used_for_selection') is not False:
        raise ValueError('REFERENCE_SELECTION_USED_TEST')
    relative = kind + '-' + str(seed)
    found = [row for row in selection.get('experiments', []) if row.get('path') == relative]
    if len(found) != 1 or found[0].get('kind') != kind or found[0].get('seed') != seed:
        raise ValueError('REFERENCE_MODEL_SELECTION_MISSING')
    model = parent / relative
    _same(file_hash(model / 'READY.json'), found[0]['artifact_sha256'], 'reference.model_ready')
    # Bind the exact report/prediction bytes to both enclosing experiment and
    # nested model manifests. Never inspect the enclosing weights themselves.
    for name in ('report.json', 'validation_predictions.jsonl'):
        used(parent, relative + '/' + name)
    return model


def _auxiliary_model(run, task, reference, ref_model, metadata, dataset_hash):
    run = Path(run)
    config = read(run / 'run.json')
    if (config.get('task') != task or config.get('reference_run') != str(Path(reference).resolve())
            or config.get('identity', {}).get('dataset_sha256') != dataset_hash
            or config['identity'].get('reference_full_sha256') != file_hash(ref_model / 'READY.json')):
        raise ValueError('AUXILIARY_REFERENCE_MISMATCH')
    if (run / 'RUN_SHA256.json').exists():
        _same(file_hash(run / 'run.json'), read(run / 'RUN_SHA256.json')['run_json_sha256'], 'auxiliary.run_json')
    model = run / 'downstream'
    report = read(used(model, 'report.json'))
    initialization = report.get('encoder_initialization', {})
    if (initialization.get('schema') != 'review-encoder-transfer-v1'
            or initialization.get('auxiliary_task') != task
            or initialization.get('parent_base_sha256') != metadata.get('base_sha256')
            or initialization.get('target_dataset_sha256') != dataset_hash
            or initialization.get('auxiliary_head_transferred') is not False
            or initialization.get('new_task_head') is not True):
        raise ValueError('AUXILIARY_ENCODER_LINEAGE_MISMATCH')
    if (run / 'comparison' / 'comparison.json').is_file():
        comparison = read(used(run / 'comparison', 'comparison.json'))
        for key, expected in (('task', task), ('dataset_sha256', dataset_hash),
                              ('reference_full_sha256', file_hash(ref_model / 'READY.json')),
                              ('downstream_sha256', file_hash(model / 'READY.json'))):
            _same(comparison.get(key), expected, 'comparison.' + key)
        if comparison.get('final_test_inference_performed') is not False:
            raise ValueError('AUXILIARY_COMPARISON_USED_FINAL_TEST')
        return model, comparison
    return model, None


def _project(label, mode):
    leaf, polarity = label.split('::')
    parent = leaf.split('.')[0]
    return leaf if mode == 'leaf_presence' else parent + '::' + polarity if mode == 'parent_polarity' else parent


def _projection(gold, predicted, labels, mode):
    names = list(dict.fromkeys(_project(label, mode) for label in labels))
    result = metrics([{_project(label, mode) for label in values} for values in gold],
                     [{_project(label, mode) for label in values} for values in predicted], names)
    return {key: result[key] for key in ('label_count', 'precision', 'recall', 'micro_f1', 'macro_f1_supported')}


def _bucket(value):
    return '0' if value == 0 else '1-4' if value <= 4 else '5-9' if value <= 9 else '10+'


def _errors(gold, predicted):
    false_positives = Counter(); false_negatives = Counter(); conditional = Counter()
    for g, p in zip(gold, predicted):
        fp, fn = p - g, g - p
        gold_parents = {label.split('.')[0] for label in g}
        for label in fp:
            leaf, polarity = label.split('::')
            opposite = leaf + ('::부정' if polarity == '긍정' else '::긍정')
            if not g:
                category = 'on_no_concrete_evaluation_review'
            elif opposite in fn:
                category = 'opposite_polarity_same_leaf'
            elif any(other.split('.')[0] == label.split('.')[0] and other.split('::')[0] != leaf for other in fn):
                category = 'sibling_leaf_within_same_parent'
            elif label.split('.')[0] in gold_parents:
                category = 'extra_target_in_gold_parent'
            else:
                category = 'unrelated_parent'
            false_positives[category] += 1
        for label in fn:
            leaf, polarity = label.split('::')
            opposite = leaf + ('::부정' if polarity == '긍정' else '::긍정')
            if not p:
                category = 'no_target_predicted'
            elif opposite in fp:
                category = 'opposite_polarity_same_leaf'
            elif any(other.split('.')[0] == label.split('.')[0] and other.split('::')[0] != leaf for other in fp):
                category = 'sibling_leaf_within_same_parent'
            elif label.split('.')[0] not in {other.split('.')[0] for other in p}:
                category = 'parent_not_predicted'
            else:
                category = 'same_parent_leaf_missed'
            false_negatives[category] += 1
        shared = {l.split('::')[0] for l in g} & {l.split('::')[0] for l in p}
        for leaf in shared:
            original = {l.split('::')[1] for l in g if l.split('::')[0] == leaf}
            selected = {l.split('::')[1] for l in p if l.split('::')[0] == leaf}
            conditional['shared_leaf_review_pairs'] += 1
            if original == selected:
                conditional['exact_polarity_set'] += 1
            elif not original & selected:
                conditional['opposite_polarity_only'] += 1
            elif len(original) == 2:
                conditional['one_side_of_mixed_missing'] += 1
            else:
                conditional['extra_polarity_on_single_gold'] += 1
    return {'fp_partition': dict(false_positives), 'fn_partition': dict(false_negatives),
            'polarity_given_shared_leaf': dict(conditional),
            'interpretation': 'descriptive partitions of error cells, not identified causal mechanisms'}


def _thresholds(report):
    candidates = []
    for candidate in report.get('threshold_candidates', []):
        value = candidate.get('metrics', {})
        counts = value.get('per_label', [])
        expected = report['validation']['per_label']
        if len(counts) != len(expected):
            raise ValueError('CACHED_THRESHOLD_LABEL_COUNT_MISMATCH')
        for row, original in zip(counts, expected):
            _same(row.get('label'), original['label'], 'cached_threshold.label_order')
            _same(row.get('support'), original['support'], 'cached_threshold.gold_support')
            _same(row.get('tp', -1) + row.get('fn', -1), row['support'], 'cached_threshold.counts')
        tp = sum(row['tp'] for row in counts); fp = sum(row['fp'] for row in counts); fn = sum(row['fn'] for row in counts)
        _same(value.get('micro_f1'), 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0., 'cached_threshold.micro')
        candidates.append({'threshold': candidate['threshold'],
                           'micro_f1': value['micro_f1'], 'macro_f1': value['macro_f1_all_labels_zero_division_0'],
                           'precision': tp / (tp + fp) if tp + fp else None,
                           'recall': tp / (tp + fn) if tp + fn else None,
                           'predicted_labels': tp + fp})
    eligible = [row for row in candidates if row['precision'] is not None and row['recall'] is not None and row['recall'] >= .2]
    return {'stored_selected_threshold': report['threshold'],
            'cached_best_micro_candidate': max(candidates, key=lambda row: row['micro_f1']) if candidates else None,
            'cached_highest_precision_with_recall_at_least_point2':
                max(eligible, key=lambda row: (row['precision'], row['recall'])) if eligible else None,
            'cached_candidates': candidates,
            'note': 'cached validation candidates only; no scores loaded, calibration inferred, or threshold changed'}


def _history(model, report):
    manifest = read(Path(model) / 'READY.json')
    if 'history.json' not in manifest.get('files', {}):
        return {'available': False}
    history = read(used(model, 'history.json'))
    if not isinstance(history, list) or not history or len(history) != report['epochs_run']:
        raise ValueError('SAVED_HISTORY_LENGTH_MISMATCH')
    selected = [row for row in history if row.get('epoch') == report['best_epoch']]
    if len(selected) != 1:
        raise ValueError('SAVED_BEST_EPOCH_MISSING_FROM_HISTORY')
    _same(selected[0]['validation_macro_f1'], report['validation']['macro_f1_all_labels_zero_division_0'], 'history.selected_macro')
    _same(selected[0]['validation_micro_f1'], report['validation']['micro_f1'], 'history.selected_micro')
    _same(selected[0]['threshold'], report['threshold'], 'history.selected_threshold')
    return {'available': True, 'first_train_bce': history[0]['train_bce'],
            'last_train_bce': history[-1]['train_bce'],
            'minimum_validation_weighted_bce_epoch': min(history, key=lambda row: row['validation_weighted_bce'])['epoch'],
            'minimum_validation_weighted_bce': min(row['validation_weighted_bce'] for row in history),
            'selected_best_epoch': report['best_epoch'], 'epochs_run': report['epochs_run'],
            'epochs_requested': report['epochs_requested'],
            'selected_at_requested_budget_cap': report['best_epoch'] == report['epochs_requested'],
            'note': 'training predictions were not loaded; training BCE alone does not prove overfitting'}


def model_diagnosis(name, model, metadata, dataset_hash, validation, train_support):
    report = read(used(model, 'report.json'))
    if report.get('kind') != ('tfidf' if name == 'tfidf' else 'full'):
        raise ValueError('MODEL_KIND_MISMATCH')
    if (report.get('dataset') != metadata or report.get('dataset_sha256') != dataset_hash
            or report.get('test_used_for_selection') is not False):
        raise ValueError('MODEL_DATASET_IDENTITY_MISMATCH')
    labels = metadata['labels']; allowed = set(labels)
    if 'training_positive_support' in report:
        _same(report['training_positive_support'], [train_support[label] for label in labels], 'training_positive_support_order')
    predictions = rows(used(model, 'validation_predictions.jsonl'))
    by_key = {row['key']: row for row in predictions}
    if len(by_key) != len(predictions) or set(by_key) != {row['key'] for row in validation}:
        raise ValueError('VALIDATION_PREDICTION_KEY_SET_MISMATCH')
    gold, selected = [], []
    for row in validation:
        prediction = by_key[row['key']]
        if (prediction.get('split') != 'validation' or prediction.get('text_sha256') != row['text_sha256']
                or prediction.get('gold') != row['labels']):
            raise ValueError('VALIDATION_GOLD_OR_TEXT_ALIGNMENT_MISMATCH')
        gold.append(_labels(row['labels'], allowed)); selected.append(_labels(prediction.get('predicted'), allowed))
    actual = metrics(gold, selected, labels)
    _check_saved_metrics(report['validation'], actual)
    diagnostics = report.get('validation_diagnostics', {})
    for key in ('positive_gold_labels', 'predicted_labels', 'true_positive_labels', 'false_positive_labels'):
        mapping = {'true_positive_labels': 'tp', 'false_positive_labels': 'fp'}
        if key in diagnostics:
            _same(diagnostics[key], actual[mapping.get(key, key)], 'diagnostics.' + key)
    annotated = [{**row, 'train_positive_support': train_support[row['label']]} for row in actual['per_label']]
    buckets = {}
    for bucket in ('0', '1-4', '5-9', '10+'):
        values = [row for row in annotated if _bucket(row['train_positive_support']) == bucket]
        buckets[bucket] = {key: sum(row[key] for row in values) for key in ('support', 'tp', 'fp', 'fn')}
        buckets[bucket]['registered_outputs'] = len(values)
    private_cases = []
    order = sorted(range(len(validation)), key=lambda i: (-(len(gold[i] - selected[i]) + len(selected[i] - gold[i])), i))
    for index in order:
        if gold[index] == selected[index]:
            continue
        row = validation[index]
        private_cases.append({'condition': name, 'key': row['key'], 'text_sha256': row['text_sha256'],
                              'text': row['text'], 'gold': sorted(gold[index]), 'predicted': sorted(selected[index]),
                              'false_positive': sorted(selected[index] - gold[index]),
                              'false_negative': sorted(gold[index] - selected[index])})
    public = {key: value for key, value in actual.items() if key != 'per_label'}
    public.update({'condition': name, 'threshold': report['threshold'], 'best_epoch': report['best_epoch'],
                   'train_support_buckets': buckets, 'error_types': _errors(gold, selected),
                   'projections_diagnostic_only': {mode: _projection(gold, selected, labels, mode)
                       for mode in ('leaf_presence', 'parent_polarity', 'parent_presence')},
                   'threshold_diagnostic': _thresholds(report),
                   'history_diagnostic': _history(model, report),
                   'top_false_positives': sorted(annotated, key=lambda row: (-row['fp'], row['label']))[:3],
                   'top_false_negatives': sorted(annotated, key=lambda row: (-row['fn'], row['label']))[:3],
                   'verified_used_files_only': True, 'model_weights_opened': False})
    full = {**public, 'per_label': annotated,
            'provenance': {'model_ready_sha256': file_hash(Path(model) / 'READY.json'),
                           'report_sha256': file_hash(Path(model) / 'report.json'),
                           'predictions_sha256': file_hash(Path(model) / 'validation_predictions.jsonl')}}
    return public, full, private_cases, gold, selected


def _paired(gold, reference, after, labels):
    correct_before = {(i, label) for i, (g, p) in enumerate(zip(gold, reference)) for label in g & p}
    correct_after = {(i, label) for i, (g, p) in enumerate(zip(gold, after)) for label in g & p}
    fp_before = {(i, label) for i, (g, p) in enumerate(zip(gold, reference)) for label in p - g}
    fp_after = {(i, label) for i, (g, p) in enumerate(zip(gold, after)) for label in p - g}
    gained = Counter(label for _, label in correct_after - correct_before)
    lost = Counter(label for _, label in correct_before - correct_after)
    return {'correct_cells_preserved': len(correct_before & correct_after),
            'correct_cells_gained': sum(gained.values()), 'correct_cells_lost': sum(lost.values()),
            'false_positive_cells_added': len(fp_after - fp_before),
            'false_positive_cells_removed': len(fp_before - fp_after),
            'top_gained_labels': gained.most_common(3), 'top_lost_labels': lost.most_common(3)}


def _repository():
    for candidate in (Path(__file__).resolve().parent, *Path(__file__).resolve().parents, Path.cwd()):
        if (candidate / 'AGENTS.md').is_file() and (candidate / 'ml/reviews').is_dir():
            return candidate
    return None


def diagnose(reference_run, nli_run, steam_run, destination, include_case_text=False, no_source_text=False):
    reference = Path(reference_run).resolve()
    auxiliary = {'nli_auxiliary': Path(nli_run).resolve(), 'steam_auxiliary': Path(steam_run).resolve()}
    destination = Path(destination).resolve()
    inputs = [reference, *auxiliary.values()]
    repository = _repository()
    if (destination.exists() or destination.is_symlink()):
        raise FileExistsError('DIAGNOSTIC_OUTPUT_ALREADY_EXISTS')
    if ((repository is not None and destination.is_relative_to(repository))
            or any(destination.is_relative_to(source) or source.is_relative_to(destination) for source in inputs)):
        raise ValueError('DIAGNOSTIC_OUTPUT_MUST_NOT_OVERLAP_INPUTS_OR_CODE')
    config = read(reference / 'run.json')
    if len(config.get('seeds', [])) != 1:
        raise ValueError('ONE_REFERENCE_SEED_REQUIRED')
    seed = config['seeds'][0]
    dataset, metadata, loaded = dataset_inputs(reference)
    dataset_hash = file_hash(dataset / 'READY.json')
    train_support = Counter(label for row in loaded['train'] for label in row['labels'])
    val_support = Counter(label for row in loaded['validation'] for label in row['labels'])
    labels = metadata['labels']
    reference_model = _bound_reference_model(reference, 'experiment', 'full', seed, dataset_hash)
    models = {'original_full': reference_model}
    for container in ('experiment', 'baseline'):
        if (reference / container / ('tfidf-' + str(seed)) / 'READY.json').is_file():
            models['tfidf'] = _bound_reference_model(reference, container, 'tfidf', seed, dataset_hash)
            break
    comparisons = {}
    for name, run in auxiliary.items():
        model, comparison = _auxiliary_model(run, name.split('_')[0], reference, reference_model, metadata, dataset_hash)
        models[name] = model; comparisons[name] = comparison
    public_models = {}; full_models = {}; cases = []; stored = {}
    for name, model in models.items():
        public, full, selected_cases, gold, selected = model_diagnosis(name, model, metadata, dataset_hash, loaded['validation'], train_support)
        # Full cached candidate curves remain private; stdout shows only the two
        # diagnostic alternatives without making a new threshold selection.
        public['threshold_diagnostic'] = {k: v for k, v in public['threshold_diagnostic'].items() if k != 'cached_candidates'}
        public_models[name] = public; full_models[name] = full; stored[name] = (gold, selected)
        cases.extend(selected_cases[:5])
    for name, comparison in comparisons.items():
        if comparison is not None:
            for side, key in (('reference', 'original_full'), ('after_auxiliary', name)):
                m = public_models[key]
                for old, new in (('macro_f1', 'macro_f1_all_labels_zero_division_0'), ('micro_f1', 'micro_f1'),
                                 ('precision', 'precision'), ('recall', 'recall'), ('tp', 'tp'), ('fp', 'fp'), ('fn', 'fn')):
                    _same(comparison[side].get(old), m[new], 'comparison.' + side + '.' + old)
    support_summary = {'train_reviews': len(loaded['train']), 'validation_reviews': len(loaded['validation']),
                       'registered_outputs': len(labels), 'train_observed_outputs': len(train_support),
                       'validation_observed_outputs': len(val_support),
                       'validation_zero_support_outputs': len(labels) - len(val_support),
                       'validation_positive_targets': sum(val_support.values()),
                       'validation_macro_all_perfect_prediction_ceiling': len(val_support) / len(labels),
                       'train_output_support_histogram': dict(Counter(_bucket(train_support[label]) for label in labels)),
                       'validation_output_support_histogram': dict(Counter(str(val_support[label]) for label in labels)),
                       'validation_gold_in_zero_train_outputs': sum(count for label, count in val_support.items() if not train_support[label])}
    paired = {name: _paired(stored[name][0], stored['original_full'][1], stored[name][1], labels)
              for name in models if name != 'original_full'}
    summary = {'schema': SCHEMA, 'status': 'SAVED_VALIDATION_AUDIT_PASS', 'support': support_summary,
               'output_directory': str(destination),
               'models': public_models, 'paired_vs_original_full': paired,
               'scope': {'final_test_opened': False, 'source_inventory_opened': False,
                         'weights_opened': False, 'new_inference_performed': False,
                         'gold_modified': False, 'stored_thresholds_modified': False,
                         'projections_replace_fine_gold': False, 'scores_or_calibration_checked': False}}
    if include_case_text:
        previews = []
        for name in ('original_full', 'tfidf', 'nli_auxiliary', 'steam_auxiliary'):
            candidate = next((case for case in cases if case['condition'] == name), None)
            if candidate:
                previews.append({'condition': name, 'text_excerpt': candidate['text'][:160],
                                 'false_positive': candidate['false_positive'][:5],
                                 'false_negative': candidate['false_negative'][:5]})
        summary['requested_case_text_previews'] = previews
    # Keep terminal output practical. All detailed values remain in private JSON.
    if len(canonical(summary).encode('utf-8')) > 19500:
        for item in public_models.values():
            item.pop('top_false_positives', None); item.pop('top_false_negatives', None)
        summary['stdout_condensed'] = True
    if len(canonical(summary).encode('utf-8')) > 19500:
        # Large optional metadata must not prevent the audit. The complete
        # projection/threshold/history information remains in diagnosis.json.
        keep = ('reviews', 'tp', 'fp', 'fn', 'precision', 'recall', 'micro_f1',
                'macro_f1_all_labels_zero_division_0', 'macro_f1_supported',
                'no_aspect', 'train_support_buckets', 'error_types',
                'projections_diagnostic_only', 'threshold_diagnostic')
        summary['models'] = {name: {key: item[key] for key in keep} for name, item in public_models.items()}
        summary['stdout_condensed'] = True
    if len(canonical(summary).encode('utf-8')) > 20000:
        for name, item in list(summary['models'].items()):
            summary['models'][name] = {key: value for key, value in item.items()
                                       if key not in ('projections_diagnostic_only', 'threshold_diagnostic')}
        summary['stdout_condensed'] = True
    diagnosis = {**summary, 'models': full_models, 'dataset_ready_sha256': dataset_hash,
                 'interpretation_limits': ['error patterns are observations, not proven causes',
                                           'coarser projections change the diagnostic task; fine labels are preserved',
                                           'validation is development data; not untouched final performance']}
    destination.mkdir(parents=True, exist_ok=False)
    (destination / 'diagnosis.json').write_text(canonical(diagnosis) + '\n', encoding='utf-8')
    if no_source_text:
        cases = [{key: value for key, value in case.items() if key != 'text'} for case in cases]
    (destination / 'validation_cases.jsonl').write_text(''.join(canonical(case) + '\n' for case in cases), encoding='utf-8')
    (destination / 'summary.json').write_text(canonical(summary) + '\n', encoding='utf-8')
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference-run', default=DEFAULT_REFERENCE)
    parser.add_argument('--nli-run', default=DEFAULT_NLI)
    parser.add_argument('--steam-run', default=DEFAULT_STEAM)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%fUTC')
    parser.add_argument('--out', default='/data/youtopia-private/validation-diagnosis-' + stamp)
    parser.add_argument('--include-case-text', action='store_true', help='Explicitly print at most four short source-text excerpts')
    parser.add_argument('--no-source-text', action='store_true', help='Omit raw text from private case JSONL')
    args = parser.parse_args(argv)
    result = diagnose(args.reference_run, args.nli_run, args.steam_run, args.out,
                      include_case_text=args.include_case_text, no_source_text=args.no_source_text)
    print(canonical(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
