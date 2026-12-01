"""Frozen SteamGauge ONNX features + a new human-trained 146-output head.

This is not end-to-end ONNX fine-tuning. Only train794 updates the new head.
The original native reader, original predictions and final test stay untouched.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import time

HERE = Path(__file__).resolve().parent


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    value = importlib.util.module_from_spec(spec); spec.loader.exec_module(value)
    return value


n = module('steam_head_native', 'run_review_steamgauge_validation.py')
s = n.s
SCHEMA = 'review-steamgauge-frozen-head-run-v1'
MODEL_SCHEMA = 'review-steamgauge-frozen-head-model-v1'
CONDITION = 'steamgauge_frozen_head_human'
THRESHOLDS = [.01, .02, .03, .05, .07, .1, .15, .2, .3, .4, .5, .6, .7, .8, .9]
POOLING = 'mean_and_elementwise_max_of_all_native_claim_pooled_vectors'
SELECTION = 'validation parent24 micro_F1, precision, macro_F1, lower weighted_BCE; global threshold only'


def code_identity():
    names = [Path(__file__).name, 'run_review_steamgauge_validation.py',
             'score_review_parent_polarity.py', 'review_open_training_data.py']
    return {name: n.file_hash(HERE / name) for name in names}


def read(path):
    return n.json_read(path)


def write(path, value):
    n.write_new(path, value)


def seal(root, schema):
    root = Path(root)
    files = {str(p.relative_to(root)): n.file_hash(p) for p in sorted(root.rglob('*'))
             if p.is_file() and p.name != 'READY.json'}
    write(root / 'READY.json', {'schema': schema, 'files': files})


def verify(root, schema=None):
    root = Path(root); ready = read(root / 'READY.json')
    if schema is not None and ready.get('schema') != schema:
        raise ValueError('STEAM_HEAD_SEAL_SCHEMA_CHANGED')
    files = ready.get('files')
    if not isinstance(files, dict) or not files or any(not isinstance(v, str) or not re.fullmatch(r'[a-f0-9]{64}', v) for v in files.values()):
        raise ValueError('STEAM_HEAD_SEALED_FILES_REQUIRED')
    for name, expected in ready.get('files', {}).items():
        if (Path(name).is_absolute() or '..' in Path(name).parts
                or n.file_hash(root / name) != expected):
            raise ValueError('STEAM_HEAD_SEALED_MEMBER_CHANGED')
    return ready


def baseline_identity(root):
    config, rows = n.check(root)
    ready = verify(Path(root) / 'run', n.SCHEMA)
    report = read(Path(root) / 'run/report.json')
    if (report.get('stage') != 'run' or report.get('planned_reviews') != 99
            or report.get('condition') != 'steamgauge_parent_transfer'
            or report.get('run_sha256') != n.file_hash(Path(root) / 'run.json')
            or report.get('final_test_opened') is not False
            or report.get('api_requests') != 0 or report.get('synthetic') is not False
            or report.get('mocked_engine') is not False
            or report.get('model_inference_executed') is not True
            or 'validation_predictions.jsonl' not in ready['files']):
        raise ValueError('SEALED_NATIVE_STEAMGAUGE_BASELINE_REQUIRED')
    return config, rows, {'condition': 'steamgauge_parent_transfer',
        'run_sha256': n.file_hash(Path(root) / 'run.json'),
        'result_ready_sha256': n.file_hash(Path(root) / 'run/READY.json')}


def prepare(args):
    out = n.private_output(args.out, (args.baseline_run,))
    native, validation, baseline = baseline_identity(args.baseline_run)
    mapping, _ = s.load_taxonomy(native['taxonomy'])
    data = module('steam_head_training_inputs', 'review_open_training_data.py')
    train, identity = data.load_human_training(Path(native['reference']) / 'dataset', validation, mapping)
    if not 1 <= args.epochs <= 100 or not 1 <= args.batch_size <= 128:
        raise ValueError('BOUNDED_HEAD_EPOCHS_AND_BATCH_REQUIRED')
    validation = [{k: r[k] for k in ('key', 'text', 'text_sha256', 'gold')} | {'split': 'validation'}
                  for r in validation]
    out.mkdir(mode=0o700); (out / 'inputs').mkdir(mode=0o700)
    write(out / 'inputs/train.json', train)
    write(out / 'inputs/validation.json', validation)
    write(out / 'inputs/mapping.json', mapping)
    config = {'schema': SCHEMA, 'condition': CONDITION, 'native_config': native,
              'baseline_run': str(Path(args.baseline_run).absolute()), 'baseline': baseline,
              'training_input_identity': identity, 'code_identity': code_identity(),
              'model': {'model_id': native['model'], 'revision': native['revision']},
              'identities': native['identities'], 'pooling': POOLING, 'seed': 42,
              'epochs': args.epochs, 'batch_size': args.batch_size, 'learning_rate': .001,
              'positive_weight_cap': 5., 'thresholds': THRESHOLDS,
              'selection_policy': SELECTION, 'label_space': 'leaf146',
              'source': 'existing human train794 only; no AI silver',
              'encoder_frozen': True, 'provider': 'CPUExecutionProvider', 'threads': 2,
              'lock': args.lock, 'synthetic': False, 'final_test_opened': False,
              'api_requests': 0, 'training_executed': False}
    if native['provider'] != 'CPUExecutionProvider':
        raise ValueError('CPU_STEAMGAUGE_BASELINE_REQUIRED_FOR_HEAD_EXPERIMENT')
    write(out / 'run.json', config); seal(out, SCHEMA)
    return {'stage': 'prepare', 'status': 'PREPARED', 'train_reviews': len(train),
            'validation_reviews': len(validation), 'training_executed': False,
            'encoder_frozen': True, 'final_test_opened': False, 'api_requests': 0}


def check(out):
    root = Path(out); verify(root, SCHEMA); config = read(root / 'run.json')
    if (config.get('schema') != SCHEMA or config.get('condition') != CONDITION
            or config.get('code_identity') != code_identity() or config.get('pooling') != POOLING
            or config.get('selection_policy') != SELECTION or config.get('thresholds') != THRESHOLDS
            or config.get('encoder_frozen') is not True or config.get('provider') != 'CPUExecutionProvider'
            or config.get('synthetic') is not False or config.get('api_requests') != 0
            or config.get('final_test_opened') is not False):
        raise ValueError('STEAM_HEAD_RUN_OR_CODE_CHANGED')
    native, _, baseline = baseline_identity(config['baseline_run'])
    if native != config['native_config'] or baseline != config['baseline']:
        raise ValueError('STEAM_HEAD_NATIVE_BASELINE_CHANGED')
    train, validation = read(root / 'inputs/train.json'), read(root / 'inputs/validation.json')
    mapping = read(root / 'inputs/mapping.json')
    if len(train) != 794 or len(validation) != 99 or len(mapping) != 146:
        raise ValueError('UNCHANGED_TRAIN794_VALIDATION99_REQUIRED')
    if ({r['key'] for r in train} & {r['key'] for r in validation}
            or any(r['split'] != 'train' for r in train)
            or any(r['split'] != 'validation' for r in validation)):
        raise ValueError('STEAM_HEAD_SPLIT_LEAKAGE')
    for row in train + validation:
        if s.digest(row['text']) != row['text_sha256'] or not set(row['gold']) <= set(mapping):
            raise ValueError('STEAM_HEAD_BODY_OR_GOLD_CHANGED')
    return config, train, validation, mapping


class FrozenFeatures(n.Reader):
    def __init__(self, config):
        super().__init__(config)
        if 'pooled' not in {x.name for x in self.session.get_outputs()}:
            raise ValueError('PUBLISHED_STEAMGAUGE_POOLED_OUTPUT_REQUIRED')
        self.dimension = None

    def feature(self, text):
        np = self.np; records = self.encode_review(text)
        if not records:
            raise ValueError('NO_COMPLETE_REVIEW_FEATURE_WINDOWS')
        arrays = []
        for begin in range(0, len(records), self.config['batch_size']):
            batch = records[begin:begin + self.config['batch_size']]
            length = max(len(r['ids']) for r in batch)
            inputs = {'input_ids': np.asarray([r['ids'] + [self.pad_id] * (length - len(r['ids'])) for r in batch], dtype=np.int64),
                      'attention_mask': np.asarray([r['mask'] + [0] * (length - len(r['mask'])) for r in batch], dtype=np.int64)}
            output = np.asarray(self.session.run(['pooled'], inputs)[0], dtype=np.float32)
            self.batches_executed += 1
            if output.ndim != 2 or output.shape[0] != len(batch) or not output.shape[1] or not np.isfinite(output).all():
                raise ValueError('INVALID_POOLED_FEATURE_SHAPE_OR_VALUES')
            if self.dimension is None: self.dimension = output.shape[1]
            if output.shape[1] != self.dimension:
                raise ValueError('POOLED_FEATURE_DIMENSION_CHANGED')
            arrays.append(output)
        all_vectors = np.concatenate(arrays, axis=0)
        pooled = np.concatenate([all_vectors.mean(axis=0), all_vectors.max(axis=0)])
        return pooled, {'windows': len(records), 'pooled_dimension': self.dimension,
                        'offsets': [{k: v for k, v in r.items() if k not in ('ids', 'mask')} for r in records]}


def truth(rows, labels):
    import numpy as np
    lookup = {label: index for index, label in enumerate(labels)}
    result = np.zeros((len(rows), len(labels)), dtype=np.float32)
    for i, row in enumerate(rows):
        for label in row['gold']: result[i, lookup[label]] = 1.
    return result


def verify_native_files(config):
    actual = {name: n.file_hash(Path(config['native_config']['model_dir']) / name) for name in n.MODEL_FILES}
    if actual != config['native_config']['model_files']:
        raise ValueError('FROZEN_ONNX_ENCODER_FILES_CHANGED')
    return actual


def normalization(features):
    import numpy as np
    if features.ndim != 2 or not len(features) or not np.isfinite(features).all():
        raise ValueError('FINITE_COMPLETE_TRAIN_FEATURES_REQUIRED')
    mean, scale = features.mean(axis=0), features.std(axis=0)
    scale[scale < 1e-6] = 1.
    return mean.astype(np.float32), scale.astype(np.float32)


def scores(features, state):
    import numpy as np
    logits = ((features - state['mean']) / state['scale']) @ state['weights'].T + state['bias']
    values = 1. / (1. + np.exp(-np.clip(logits, -80, 80)))
    values[:, state['exposure_mask'] == 0] = 0.
    return values


def metrics(rows, values, threshold, mapping):
    labels = list(mapping)
    predicted = [{label for label, v in zip(labels, row) if v >= threshold} for row in values]
    gold = [set(r['gold']) for r in rows]
    return {'leaf_146': s.metric_sets(gold, predicted, labels),
            'parent_24': s.metric_sets(s.project_sets(gold, mapping), s.project_sets(predicted, mapping),
                                       list(dict.fromkeys(mapping.values())))}, predicted


def choose_threshold(rows, values, mapping):
    candidates = []
    for threshold in THRESHOLDS:
        metric, _ = metrics(rows, values, threshold, mapping)
        candidates.append({'threshold': threshold, 'metrics': metric})
    def rank(candidate):
        m = candidate['metrics']['parent_24']
        return (m['micro_f1'], m['precision'] or 0., m['macro_f1_all_labels_zero_division_0'], candidate['threshold'])
    chosen = max(candidates, key=rank)
    return chosen, candidates


def train_head(features, train, validation_features, validation, mapping, config, smoke=False):
    import numpy as np
    import torch
    torch.set_num_threads(2); torch.manual_seed(config['seed'])
    labels = list(mapping); y = truth(train, labels); mean, scale = normalization(features)
    x = torch.tensor((features - mean) / scale); target = torch.tensor(y)
    counts = y.sum(axis=0); present = (counts > 0).astype(np.float32)
    positive = np.clip((len(train) - counts) / np.maximum(1, counts), 1., config['positive_weight_cap'])
    positive[counts == 0] = 1.
    head = torch.nn.Linear(features.shape[1], len(labels), device='cpu')
    optimizer = torch.optim.AdamW(head.parameters(), lr=config['learning_rate'], weight_decay=.0001)
    loss_fn = torch.nn.BCEWithLogitsLoss(pos_weight=torch.tensor(positive))
    before = head.weight.detach().clone(); steps = 0; history = []; best = None
    permutation = torch.Generator().manual_seed(config['seed'])
    for epoch in range(1, (1 if smoke else config['epochs']) + 1):
        order = torch.randperm(len(train), generator=permutation); total = 0.
        for at in range(0, len(train), config['batch_size']):
            index = order[at:at + config['batch_size']]; optimizer.zero_grad(set_to_none=True)
            loss = loss_fn(head(x[index]), target[index]); loss.backward()
            if not torch.isfinite(loss) or any(p.grad is None or not torch.isfinite(p.grad).all() for p in head.parameters()):
                raise ValueError('NONFINITE_HEAD_LOSS_OR_GRADIENT')
            optimizer.step(); steps += 1; total += float(loss.detach()) * len(index)
        state = {'weights': head.weight.detach().numpy().copy(), 'bias': head.bias.detach().numpy().copy(),
                 'mean': mean, 'scale': scale, 'exposure_mask': present}
        if smoke:
            return None, {'head_parameters_changed': not torch.equal(before, head.weight.detach()),
                          'finite_gradients': True, 'optimizer_steps': steps,
                          'trainable_parameters': sum(p.numel() for p in head.parameters()),
                          'training_reviews_seen': len(train), 'validation_reviews_used_for_gradients': 0,
                          'encoder_frozen': True, 'optimizer_parameter_devices': ['cpu']}
        values = scores(validation_features, state); chosen, candidates = choose_threshold(validation, values, mapping)
        parent = chosen['metrics']['parent_24']; rank = (parent['micro_f1'], parent['precision'] or 0., parent['macro_f1_all_labels_zero_division_0'], -total / len(train))
        history.append({'epoch': epoch, 'train_weighted_bce': total / len(train),
                        'threshold': chosen['threshold'], 'validation_parent_micro_f1': parent['micro_f1'],
                        'validation_parent_precision': parent['precision']})
        if best is None or rank > best[0]: best = (rank, state, epoch, chosen, candidates)
    return best[1], {'best_epoch': best[2], 'threshold': best[3]['threshold'],
                     'validation': best[3]['metrics'], 'threshold_candidates': best[4], 'history': history,
                     'optimizer_steps': steps, 'trainable_parameters': sum(p.numel() for p in head.parameters()),
                     'encoder_frozen': True, 'head_parameters_changed': not torch.equal(before, head.weight.detach()),
                     'finite_gradients': True, 'validation_reviews_used_for_gradients': 0,
                     'training_positive_counts': counts.astype(int).tolist(),
                     'positive_weight_cap': config['positive_weight_cap']}


def _start(out, name):
    folder = Path(out) / name
    folder.mkdir(mode=0o700)
    write(folder / 'CLAIM.json', {'started_at': datetime.now(timezone.utc).isoformat(), 'stage': name})
    return folder


def smoke(out, reader_factory=FrozenFeatures):
    config, train, validation, mapping = check(out)
    with n.inference_lock(config['lock']):
        folder = _start(out, 'smoke'); start = time.monotonic()
        native = dict(config['native_config'], provider='CPUExecutionProvider', threads=2)
        reader = reader_factory(native)
        counts = [reader.window_count(row['text']) for row in train]
        longest = max(range(len(train)), key=counts.__getitem__)
        selected = list(dict.fromkeys([longest, 0 if longest != 0 else 1]))
        features = []; windows = 0; feature_start = time.monotonic()
        for index in selected:
            feature, audit = reader.feature(train[index]['text']); features.append(feature); windows += audit['windows']
        feature_seconds = time.monotonic() - feature_start
        import numpy as np
        _, probe = train_head(np.stack(features), [train[i] for i in selected], None, None, mapping,
                              dict(config, batch_size=len(selected)), smoke=True)
        if not probe['head_parameters_changed']:
            raise ValueError('SMOKE_HEAD_PARAMETERS_DID_NOT_CHANGE')
        all_windows = sum(counts) + sum(reader.window_count(row['text']) for row in validation)
        report = {'schema': SCHEMA, 'stage': 'smoke', 'status': 'PASS', 'condition': CONDITION,
                  'run_sha256': n.file_hash(Path(out) / 'run.json'), 'training_input_identity': config['training_input_identity'],
                  'pooled_dimension': reader.dimension, 'review_feature_dimension': len(features[0]),
                  'longest_training_review_included': True, 'probe_reviews': len(selected),
                  'probe_windows': windows, 'feature_probe_seconds': feature_seconds, 'all_feature_windows': all_windows,
                  'projected_feature_extraction_seconds': feature_seconds / max(windows, 1) * all_windows,
                  'projection_limit': 'two train reviews including longest; CPU timing estimate, not guarantee',
                  'head_probe': probe, 'seconds': time.monotonic() - start,
                  'encoder_frozen': True, 'smoke_weights_saved': False,
                  'model_inference_executed': reader.batches_executed > 0,
                  'encoder_files_after_smoke': verify_native_files(config),
                  'mocked_engine': reader_factory is not FrozenFeatures, 'synthetic': False,
                  'final_test_opened': False, 'api_requests': 0}
        write(folder / 'report.json', report); seal(folder, SCHEMA)
    return report


def _smoke_required(out):
    verify(Path(out) / 'smoke', SCHEMA); report = read(Path(out) / 'smoke/report.json')
    if (report.get('status') != 'PASS' or report.get('mocked_engine') is not False
            or report.get('run_sha256') != n.file_hash(Path(out) / 'run.json')
            or report.get('model_inference_executed') is not True
            or report.get('head_probe', {}).get('head_parameters_changed') is not True):
        raise ValueError('ACTUAL_SAME_RUN_FEATURE_AND_HEAD_SMOKE_REQUIRED')
    return report


def train(out, reader_factory=FrozenFeatures):
    config, training, validation, mapping = check(out); smoked = _smoke_required(out)
    with n.inference_lock(config['lock']):
        folder = _start(out, 'features'); start = time.monotonic()
        reader = reader_factory(dict(config['native_config'], provider='CPUExecutionProvider', threads=2))
        arrays = {}; dimensions = smoked['review_feature_dimension']; audits = []
        import numpy as np
        for split, rows in (('train', training), ('validation', validation)):
            values = []
            for index, row in enumerate(rows, 1):
                feature, audit = reader.feature(row['text'])
                if len(feature) != dimensions: raise ValueError('SMOKE_FEATURE_DIMENSION_CHANGED')
                values.append(feature); audits.append({'split': split, 'key': row['key'], 'text_sha256': row['text_sha256']} | audit)
                if index % 20 == 0 or index == len(rows):
                    print(s.canonical({'stage': 'steamgauge_head_features', 'split': split, 'completed': index, 'reviews': len(rows)}), flush=True)
            arrays[split] = np.stack(values)
        with (folder / 'features.npz').open('xb') as stream: np.savez_compressed(stream, **arrays)
        write(folder / 'audit.json', audits)
        write(folder / 'report.json', {'schema': SCHEMA, 'run_sha256': n.file_hash(Path(out) / 'run.json'),
            'rows': {'train': len(training), 'validation': len(validation)}, 'pooling': POOLING,
            'feature_dimension': dimensions, 'inference_seconds': time.monotonic() - start,
            'model_inference_executed': reader.batches_executed > 0, 'mocked_engine': reader_factory is not FrozenFeatures})
        seal(folder, SCHEMA)
        model = _start(out, 'model'); head_start = time.monotonic()
        state, result = train_head(arrays['train'], training, arrays['validation'], validation, mapping, config)
        encoder_files = verify_native_files(config)
        with (model / 'head.npz').open('xb') as stream: np.savez_compressed(stream, **state)
        lineage = {'train_reviews': len(training), 'validation_reviews': len(validation),
                   'test_reviews_opened': 0, 'human_only': True,
                   'train_sha256': config['training_input_identity']['train_sha256'],
                   'training_executed': True, 'optimizer_steps': result['optimizer_steps'],
                   'trainable_parameters': result['trainable_parameters'], 'encoder_frozen': True}
        report = {'schema': MODEL_SCHEMA, 'condition': CONDITION, 'model': config['model'],
                  'label_space': 'leaf146', 'training_executed': True,
                  'run_sha256': n.file_hash(Path(out) / 'run.json'), 'baseline': config['baseline'],
                  'training_input_identity': config['training_input_identity'], 'training': lineage,
                  'selection_policy': SELECTION, 'features_ready_sha256': n.file_hash(folder / 'READY.json'),
                  'head_file_format': 'numpy NPZ numeric arrays only; allow_pickle=False',
                  'head_training_seconds': time.monotonic() - head_start,
                  'encoder_files_after_training': encoder_files,
                  'synthetic': False, 'mocked_engine': reader_factory is not FrozenFeatures,
                  'final_test_opened': False, 'api_requests': 0, **result}
        write(model / 'report.json', report); seal(model, MODEL_SCHEMA)
    return {'stage': 'train', 'status': 'PASS', 'condition': CONDITION, 'training': lineage,
            'best_epoch': result['best_epoch'], 'threshold': result['threshold'], 'final_test_opened': False}


def _evaluate_locked(out, prepared):
    config, _, validation, mapping = prepared; model = Path(out) / 'model'; feature_root = Path(out) / 'features'
    model_ready = verify(model, MODEL_SCHEMA); feature_ready = verify(feature_root, SCHEMA)
    if (not {'head.npz', 'report.json'} <= set(model_ready['files'])
            or not {'features.npz', 'report.json', 'audit.json'} <= set(feature_ready['files'])):
        raise ValueError('COMPLETE_SEALED_HEAD_AND_FEATURES_REQUIRED')
    report = read(model / 'report.json'); feature_report = read(feature_root / 'report.json')
    if (report.get('run_sha256') != n.file_hash(Path(out) / 'run.json')
            or report.get('training_input_identity') != config['training_input_identity']
            or report.get('features_ready_sha256') != n.file_hash(feature_root / 'READY.json')
            or report.get('mocked_engine') is not False or report.get('synthetic') is not False
            or feature_report.get('mocked_engine') is not False
            or feature_report.get('model_inference_executed') is not True):
        raise ValueError('TRAINED_HEAD_OR_FEATURE_LINEAGE_CHANGED')
    import numpy as np
    with np.load(model / 'head.npz', allow_pickle=False) as data: state = {k: data[k] for k in data.files}
    expected = {'weights', 'bias', 'mean', 'scale', 'exposure_mask'}
    dimension = feature_report['feature_dimension']
    shapes = {'weights': (146, dimension), 'bias': (146,), 'mean': (dimension,), 'scale': (dimension,), 'exposure_mask': (146,)}
    if set(state) != expected or any(state[k].shape != shapes[k] or not np.isfinite(state[k]).all() for k in expected) or (state['scale'] <= 0).any():
        raise ValueError('INVALID_SAFE_TRAINED_HEAD_ARRAYS')
    with np.load(feature_root / 'features.npz', allow_pickle=False) as data: values = scores(data['validation'], state)
    metric, predicted = metrics(validation, values, report['threshold'], mapping)
    folder = _start(out, 'evaluation')
    records = [{'key': row['key'], 'text_sha256': row['text_sha256'], 'split': 'validation',
                'gold': row['gold'], 'predicted': sorted(pred), 'ok': True, 'status': 'SUCCESS', 'error_code': None}
               for row, pred in zip(validation, predicted)]
    s._write_new(folder / 'validation_predictions.jsonl', ''.join(s.canonical(r) + '\n' for r in records).encode())
    result = {'schema': SCHEMA, 'stage': 'evaluation', 'status': 'PASS', 'condition': CONDITION,
              'label_space': 'leaf146', 'model': config['model'], 'identities': config['identities'],
              'run_sha256': n.file_hash(Path(out) / 'run.json'), 'code_identity': config['code_identity'],
              'baseline': config['baseline'], 'training_input_identity': config['training_input_identity'],
              'training': report['training'], 'model_ready_sha256': n.file_hash(model / 'READY.json'),
              'planned_reviews': 99, 'successful_reviews': 99, 'coverage': 1., 'metrics': metric,
              'selection_policy': SELECTION, 'threshold': report['threshold'],
              'actual_features_inferred': feature_report['model_inference_executed'], 'head_inference_executed': True,
              'synthetic': report['synthetic'], 'mocked_engine': report['mocked_engine'], 'api_requests': 0,
              'training_executed': True, 'final_test_opened': False,
              'limits': ['frozen published ONNX encoder with new human-trained 146-output head; not end-to-end native reader fine-tuning',
                         'new review pooling/output architecture differs from native claim classification',
                         'repeated development validation, not untouched final-test accuracy']}
    write(folder / 'report.json', result); seal(folder, SCHEMA)
    parent = metric['parent_24']
    return {k: result[k] for k in ('stage', 'status', 'condition', 'coverage', 'final_test_opened')} | {
        'parent_precision': parent['precision'], 'parent_recall': parent['recall'],
        'parent_micro_f1': parent['micro_f1'], 'report': str(folder / 'report.json')}


def evaluate(out):
    prepared = check(out)
    with n.inference_lock(prepared[0]['lock']):
        return _evaluate_locked(out, prepared)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=('prepare', 'check', 'smoke', 'train', 'evaluate'), required=True)
    parser.add_argument('--out', default='/data/youtopia-private/run-steamgauge-head-human-20261201')
    parser.add_argument('--baseline-run', default='/data/youtopia-private/run-steamgauge-validation-20261201')
    parser.add_argument('--epochs', type=int, default=30)
    parser.add_argument('--batch-size', type=int, default=64)
    parser.add_argument('--lock', default='/data/youtopia-private/steamgauge-validation.lock')
    args = parser.parse_args(argv)
    try:
        if args.stage == 'prepare': result = prepare(args)
        elif args.stage == 'check':
            check(args.out); result = {'stage': 'check', 'status': 'INPUTS_VERIFIED_TRAINING_NOT_PROBED', 'api_requests': 0, 'final_test_opened': False}
        elif args.stage == 'smoke': result = smoke(args.out)
        elif args.stage == 'train': result = train(args.out)
        else: result = evaluate(args.out)
        print(s.canonical(result), flush=True); return 0
    except Exception as exc:
        reason = str(exc)
        safe = reason if re.fullmatch(r'[A-Z][A-Z0-9_]{2,100}', reason) else type(exc).__name__
        print(s.canonical({'stage': args.stage, 'status': 'ERROR', 'error_code': safe}), file=sys.stderr)
        return 2


if __name__ == '__main__': raise SystemExit(main())
