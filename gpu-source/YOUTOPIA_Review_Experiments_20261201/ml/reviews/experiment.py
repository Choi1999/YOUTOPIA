"""Validation selection, sealed final-test execution, and private diagnostic reports."""
import csv
import shutil
import statistics
import time
from pathlib import Path
import numpy as np
from .common import claim, file_hash, fingerprint, read, rows, seal, verify, write, write_rows
from .dataset import load
from .models import KINDS, Predictor, decode, fit, metrics, predict, targets
from .contract import rollup


def train(dataset, base, destination, seeds=(42,), epochs=5, batch_size=16, device='cpu', kinds=KINDS,
          baseline=None):
    if not seeds or len(seeds) != len(set(seeds)):
        raise ValueError('DISTINCT_TRAINING_SEEDS_REQUIRED')
    if not kinds or len(kinds) != len(set(kinds)) or any(kind not in KINDS for kind in kinds):
        raise ValueError('DISTINCT_SUPPORTED_MODEL_KINDS_REQUIRED')
    _, metadata = load(dataset, 'train')
    from .optimization import profile
    optimization = profile(metadata)
    verify(base)
    if file_hash(Path(base) / 'READY.json') != metadata['base_sha256']:
        raise ValueError('BASE_IDENTITY_CHANGED')
    reused = {}
    baseline_lineage = None
    if baseline is not None:
        baseline = Path(baseline).resolve()
        verify(baseline)
        if baseline.with_name(baseline.name + '.FINAL_TEST_CLAIM.json').exists():
            raise ValueError('BASELINE_ALREADY_OPENED_FINAL_TEST')
        previous = read(baseline / 'selection.json')
        if previous.get('optimization_profile') != optimization:
            raise ValueError('BASELINE_OPTIMIZATION_PROFILE_CHANGED')
        expected = {(kind, seed) for kind in kinds if kind != 'full' for seed in seeds}
        if (not expected or previous.get('contract') != 'review-experiment-v06'
                or previous.get('dataset_sha256') != file_hash(Path(dataset) / 'READY.json')
                or previous.get('test_used_for_selection') is not False
                or len(previous.get('experiments', [])) != len(expected)
                or {(item['kind'], item['seed']) for item in previous['experiments']} != expected):
            raise ValueError('BASELINE_CONDITIONS_OR_DATASET_CHANGED')
        for item in previous['experiments']:
            relative = item['kind'] + '-' + str(item['seed'])
            if item['path'] != relative:
                raise ValueError('BASELINE_MODEL_PATH_CHANGED')
            checkpoint = baseline / relative
            verify(checkpoint)
            report = read(checkpoint / 'report.json')
            if (file_hash(checkpoint / 'READY.json') != item['artifact_sha256']
                    or report['dataset'] != metadata
                    or report.get('optimization_profile') != optimization
                    or report['kind'] != item['kind'] or report['seed'] != item['seed']
                    or report['device'] != device or report['batch_size'] != batch_size
                    or report['epochs_requested'] != (1 if item['kind'] == 'tfidf' else epochs)
                    or report.get('test_used_for_selection') is not False
                    or report['validation']['macro_f1_all_labels_zero_division_0'] != item['macro']
                    or report['validation']['micro_f1'] != item['micro']):
                raise ValueError('BASELINE_MODEL_OR_SETTINGS_CHANGED')
            reused[(item['kind'], item['seed'])] = item
        baseline_lineage = {'artifact_sha256': file_hash(baseline / 'READY.json'),
                            'selection_sha256': file_hash(baseline / 'selection.json'),
                            'reused_checkpoints': [item['path'] for item in previous['experiments']],
                            'weights_transferred_to_full': False, 'test_used': False}
    target = Path(destination); target.mkdir(parents=True, exist_ok=False)
    experiments = []
    for kind in kinds:
        for seed in seeds:
            relative = kind + '-' + str(seed)
            if (kind, seed) in reused:
                shutil.copytree(baseline / relative, target / relative)
                experiments.append(dict(reused[(kind, seed)]))
                continue
            report = fit(dataset, base, target / relative, kind, seed=seed,
                         epochs=epochs, batch_size=batch_size, device=device)
            experiments.append({'path': relative, 'kind': kind, 'seed': seed,
                                'macro': report['validation']['macro_f1_all_labels_zero_division_0'],
                                'micro': report['validation']['micro_f1'],
                                'artifact_sha256': file_hash(target / relative / 'READY.json')})
    groups = []
    for kind in kinds:
        scores = [r['macro'] for r in experiments if r['kind'] == kind]
        groups.append({'kind': kind, 'macro_mean': statistics.mean(scores),
                       'macro_sample_std': statistics.stdev(scores) if len(scores) > 1 else None,
                       'seeds': len(scores), 'uncertainty_note': 'seed variation; not confidence interval'})
    best_kind = max(groups, key=lambda r: (r['macro_mean'], -KINDS.index(r['kind'])))['kind']
    chosen = max((r for r in experiments if r['kind'] == best_kind), key=lambda r: (r['macro'], r['micro'], -r['seed']))
    selection = {'contract': 'review-experiment-v06', 'dataset_sha256': file_hash(Path(dataset) / 'READY.json'),
                 'classification_unit': 'leaf_id', 'label_count': len(metadata['labels']),
                 'experiments': experiments, 'comparison': groups, 'selected_path': chosen['path'],
                 'rule': 'best mean validation macro by kind; best validation macro/micro seed within kind; lower seed tie',
                 'synthetic': metadata['synthetic'], 'test_used_for_selection': False}
    selection['optimization_profile'] = optimization
    if baseline_lineage is not None:
        selection['baseline_lineage'] = baseline_lineage
    write(target / 'selection.json', selection)
    plots(target, groups, len(metadata['labels']))
    seal(target, {'contract': selection['contract'], 'synthetic': metadata['synthetic']})
    return selection


def plots(destination, comparisons, label_count):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(8, 4), layout='constrained')
    ax.bar([r['kind'] for r in comparisons], [r['macro_mean'] for r in comparisons],
           yerr=[r['macro_sample_std'] or 0 for r in comparisons], capsize=5)
    ax.set(ylabel=f'Validation Macro-F1 (all {label_count} target labels; absent = 0)', ylim=(0, 1),
           title='Model comparison: error bars = seed standard deviation')
    fig.savefig(Path(destination) / 'validation_comparison.png', dpi=160)
    plt.close(fig)


def final_test(dataset, experiment, destination, device='cpu'):
    """One local claim per sealed experiment. Crash leaves claim; no auto retry."""
    experiment = Path(experiment).resolve(); verify(experiment)
    selection = read(experiment / 'selection.json')
    if selection.get('contract') != 'review-experiment-v06':
        raise ValueError('LEGACY_COARSE_EXPERIMENT_REQUIRES_RETRAINING')
    # Check the sealed contract without reading final labels before the claim.
    _, metadata = load(dataset, 'validation')
    if file_hash(Path(dataset) / 'READY.json') != selection['dataset_sha256']:
        raise ValueError('FINAL_DATASET_CHANGED')
    if Path(destination).exists():
        raise FileExistsError('FINAL_DESTINATION_EXISTS')
    for item in selection['experiments']:
        if file_hash(experiment / item['path'] / 'READY.json') != item['artifact_sha256']:
            raise ValueError('SELECTED_MODEL_CHANGED')
    claim(experiment.with_name(experiment.name + '.FINAL_TEST_CLAIM.json'),
          {'experiment_sha256': file_hash(experiment / 'READY.json'),
           'selection_sha256': file_hash(experiment / 'selection.json'), 'status': 'claimed; no automatic retry'})
    test_rows, test_metadata = load(dataset, 'test')
    if test_metadata != metadata:
        raise ValueError('FINAL_DATASET_CHANGED')
    target = Path(destination); target.mkdir(parents=True, exist_ok=False)
    reports = []
    for item in selection['experiments']:
        started = time.perf_counter()
        scores, report = predict(experiment / item['path'], [r['text'] for r in test_rows], device)
        inference_seconds = time.perf_counter() - started
        truth = targets(test_rows, metadata['labels'])
        predicted = decode(scores, report['threshold'], metadata['labels'])
        result = metrics(truth, predicted, metadata['labels'])
        result.update({'model': item['path'], 'threshold': report['threshold'],
                       'selected_before_test': item['path'] == selection['selected_path'], 'split': 'test',
                       'kind': item['kind'], 'seed': item['seed'], 'coverage': 1.0,
                       'reviews': len(test_rows), 'inference_seconds': inference_seconds,
                       'reviews_per_second': len(test_rows) / inference_seconds if inference_seconds > 0 else None,
                       'timing_scope': 'single batch including verified model load; not a latency percentile or GPU benchmark'})
        model_dir = target / item['path']; model_dir.mkdir()
        write(model_dir / 'metrics.json', result)
        np.savez(model_dir / 'scores.npz', truth=truth, scores=scores)
        write_rows(model_dir / 'predictions.jsonl', [
            {'key': row['key'], 'text_sha256': row['text_sha256'], 'gold': row['labels'],
             'predicted': [label for label, value in zip(metadata['labels'], predicted[index]) if value]}
            for index, row in enumerate(test_rows)])
        errors = []
        for index, row in enumerate(test_rows):
            prediction = [label for label, v in zip(metadata['labels'], predicted[index]) if v]
            if prediction != sorted(row['labels']):
                # Compare sets; label order carries no meaning.
                if set(prediction) != set(row['labels']):
                    errors.append({'key': row['key'], 'text_sha256': row['text_sha256'],
                                   'gold': row['labels'], 'predicted': prediction})
        write_rows(model_dir / 'errors.jsonl', errors)
        with (model_dir / 'per_label.csv').open('w', encoding='utf-8', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(result['per_label'][0]))
            writer.writeheader(); writer.writerows(result['per_label'])
        reports.append(result)
    lineage = {'dataset_sha256': file_hash(Path(dataset) / 'READY.json'),
               'taxonomy_sha256': metadata['taxonomy_sha256'], 'policy_sha256': metadata['policy_sha256'],
               'label_schema_sha256': metadata['label_schema_sha256'],
               'input_scope': metadata['input_scope'], 'input_scope_sha256': fingerprint(metadata['input_scope']),
               'split': 'test', 'test_reviews': len(test_rows),
               'test_keyset_sha256': fingerprint(sorted(r['key'] for r in test_rows)),
               'test_truth_sha256': fingerprint([{'key': r['key'], 'labels': sorted(r['labels'])} for r in test_rows])}
    write(target / 'final.json', {**lineage, 'reports': reports, 'selected_path': selection['selected_path'],
                                 'selection_changed_after_test': False, 'synthetic': metadata['synthetic'],
                                 'release_approved': False, 'note': 'No automatic accuracy or production approval'})
    seal(target, {'split': 'test', 'synthetic': metadata['synthetic']})
    return {'models_evaluated': len(reports), 'release_approved': False}


def batch_predict(source, model, destination, device='cpu'):
    """A failed/held inference never turns into an empty successful analysis."""
    from .scope import CONTEXT_SCHEMA, SCOPE_SCHEMA, metadata_from_row
    root = Path(model); predictor = Predictor(root, device)
    report = predictor.report; output = []; seen = set()
    from .common import digest
    for row in rows(source):
        result = {key: row.get(key) for key in ('key', 'appid', 'review_id', 'source_revision', 'snapshot_id', 'text_sha256')}
        result.update({'model_sha256': file_hash(root / 'READY.json'),
                       'taxonomy_sha256': report['dataset']['taxonomy_sha256'],
                       'policy_sha256': report['dataset']['policy_sha256'],
                       'synthetic_model': report['synthetic'], 'evidence_spans': None,
                       'classification_unit': 'leaf_id',
                       'threshold': report['threshold'],
                       'taxonomy_version': report['dataset']['taxonomy']['version']})
        try:
            context = metadata_from_row(row, text=row.get('text') if isinstance(row.get('text'), str) else None)
            result.update(context, scope_metadata_status='VALIDATED')
            invalid_metadata = False
        except ValueError:
            # Malformed context is not sent to a model or copied into error output.
            result.update(metadata_from_row({}), scope_metadata_status='REJECTED')
            invalid_metadata = True
        key = row.get('key')
        if (invalid_metadata or not isinstance(row.get('text'), str) or not row['text'].strip()
                or row.get('text_sha256') != digest(row['text'])
                or not row.get('source_revision') or not row.get('snapshot_id')
                or key != str(row.get('appid')) + ':' + str(row.get('review_id')) or key in seen):
            result.update({'state': 'REJECTED_INPUT', 'labels': None, 'scores': None, 'aspect_summary': None})
        else:
            seen.add(key)
            try:
                scores = predictor.score([row['text']])
                prediction = decode(scores, report['threshold'], report['dataset']['labels'])[0]
                selected = [label for label, flag in zip(report['dataset']['labels'], prediction) if flag]
                result.update({'state': 'PREDICTED_TARGETS' if selected else 'NO_TARGET_PREDICTED',
                               'labels': selected, 'scores': {l: float(v) for l, v in zip(report['dataset']['labels'], scores[0])},
                               'aspect_summary': rollup(selected, report['dataset']['taxonomy'])})
            except ValueError as exc:
                if str(exc) != 'LONG_BODY_HELD_NO_TRUNCATION':
                    raise  # abort batch; no success artifact on model/state failure
                result.update({'state': 'HELD_LONG_INPUT', 'labels': None, 'scores': None, 'aspect_summary': None})
        output.append(result)
    target = Path(destination); target.mkdir(parents=True, exist_ok=False)
    write(target / 'taxonomy.json', report['dataset']['taxonomy'])
    write_rows(target / 'predictions.jsonl', output)
    seal(target, {'model_sha256': file_hash(root / 'READY.json'), 'rows': len(output),
                  'database_writes': False, 'not_evidence_extraction': True,
                  'classification_unit': 'leaf_id', 'synthetic_model': report['synthetic'],
                  'threshold': report['threshold'],
                  'taxonomy_sha256': report['dataset']['taxonomy_sha256'],
                  'policy_sha256': report['dataset']['policy_sha256'],
                  'source_format': report['dataset'].get('source_format'),
                  'observation_scope_schema': SCOPE_SCHEMA, 'review_context_schema': CONTEXT_SCHEMA})
    return {'rows': len(output), 'model_sha256': file_hash(root / 'READY.json')}
