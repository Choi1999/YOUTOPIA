"""Independent review/label-description experiment; no final-test stage or API.

The existing auxiliary code and safe base stay unchanged. This file, the paired
model module, and diagnose_review_validation.py must be delivered together.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import gc
import hashlib
import importlib.util
import math
import os
from pathlib import Path
import random
import sys
import time

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('pair_validation_inputs', HERE / 'diagnose_review_validation.py')
d = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(d)
SCHEMA = 'review-label-description-pair-run-v1'
MODEL_SCHEMA = 'review-label-description-pair-model-v1'
DEFAULT_CODE = '/data/youtopia-code/YOUTOPIA_Review_Auxiliary_20261129'
DEFAULT_OUT = '/data/youtopia-private/run-r3-label-pair-20261129'
EXPECTED_AUXILIARY_CODE = 'a2a95d390464a83b471b67809386bc096d4f46322fd544b1fbf6775f6ab1e42f'


def _write(path, value):
    Path(path).write_text(d.canonical(value) + '\n', encoding='utf-8')


def _hash(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def code_identity(code):
    code = Path(code).resolve()
    files = [*sorted((code / 'ml/reviews').rglob('*.py')),
             *sorted((code / 'ml/reviews/labeling').glob('*.json')),
             code / 'ml/reviews/taxonomy.json', code / 'tools/run_review_r3.py']
    review = d.digest(d.canonical({str(p.relative_to(code)): _hash(p) for p in files}))
    auxiliary = d.digest(d.canonical({'review_code': review,
        'auxiliary_runner': _hash(code / 'tools/run_review_auxiliary.py')}))
    tools = {name: _hash(HERE / name) for name in
             ('run_review_label_pair.py', 'review_label_pair_model.py', 'diagnose_review_validation.py')}
    return {'review_code_sha256': review, 'auxiliary_code_sha256': auxiliary,
            'new_tool_files': tools, 'combined_sha256': d.digest(d.canonical({'auxiliary': auxiliary, 'tools': tools}))}


def _runtime(code):
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['TRANSFORMERS_OFFLINE'] = '1'
    os.environ.setdefault('CUBLAS_WORKSPACE_CONFIG', ':4096:8')
    code = Path(code).resolve()
    sys.path.insert(0, str(code))
    from ml.reviews import common, models, optimization
    if not Path(models.__file__).resolve().is_relative_to(code):
        raise ValueError('PAIR_IMPORTED_WRONG_CORE_CODE')
    spec = importlib.util.spec_from_file_location('review_label_pair_model', HERE / 'review_label_pair_model.py')
    pair = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pair)
    return common, models, optimization, pair


def _private(path, sources=()):
    path = Path(path).resolve()
    repository = HERE.parent
    if (path.is_relative_to(repository)
            or any(path.is_relative_to(Path(p).resolve()) or Path(p).resolve().is_relative_to(path) for p in sources)):
        raise ValueError('PAIR_RUN_MUST_NOT_OVERLAP_REPOSITORY_OR_INPUTS')
    return path


def reference_state(code, reference, base=None):
    """Only requested train/validation files are read from the dataset artifact."""
    common, _, optimization, pair = _runtime(code)
    reference = Path(reference).resolve()
    config = d.read(reference / 'run.json')
    identity = code_identity(code)
    if identity['auxiliary_code_sha256'] != EXPECTED_AUXILIARY_CODE:
        raise ValueError('PAIR_ACTIVE_AUXILIARY_CODE_CHANGED')
    if (config.get('schema') != 'review-r3-local-run-v3'
            or config.get('optimization_profile') != optimization.R3_OPTIMIZATION
            or not isinstance(config.get('code_sha256'), str)
            or config.get('seeds') != [42]):
        raise ValueError('PAIR_REQUIRES_UNCHANGED_SPARSE_REFERENCE')
    if any((reference / name).exists() for name in
           ('experiment.FINAL_TEST_CLAIM.json', 'baseline.FINAL_TEST_CLAIM.json', 'final')):
        raise ValueError('PAIR_REFERENCE_FINAL_TEST_ALREADY_OPENED')
    dataset, metadata, rows = d.dataset_inputs(reference)
    from ml.reviews.r3 import validate_metadata
    from ml.reviews.contract import labels as taxonomy_labels
    validate_metadata(metadata)
    if taxonomy_labels(metadata['taxonomy']) != metadata['labels']:
        raise ValueError('PAIR_TAXONOMY_LABEL_ORDER_CHANGED')
    base = Path(base or config['base']).resolve()
    if (_hash(base / 'READY.json') != metadata['base_sha256']
            or common.verify(base) != metadata['base']):
        raise ValueError('PAIR_PINNED_BASE_CHANGED')
    dataset_hash = _hash(dataset / 'READY.json')
    model = d._bound_reference_model(reference, 'experiment', 'full', 42, dataset_hash)
    support = Counter(label for row in rows['train'] for label in row['labels'])
    d.model_diagnosis('original_full', model, metadata, dataset_hash, rows['validation'], support)
    report = d.read(d.used(model, 'report.json'))
    if (report.get('kind') != 'full' or report.get('seed') != 42
            or report.get('optimization_profile') != optimization.R3_OPTIMIZATION
            or report.get('device') != config.get('device') or report.get('batch_size') != config.get('batch_size')
            or report.get('epochs_requested') != config.get('epochs')
            or report.get('max_tokens') != config.get('max_tokens') or report.get('learning_rate') != 2e-5
            or report.get('encoder_initialization') is not None
            or report.get('test_used_for_selection') is not False):
        raise ValueError('PAIR_REFERENCE_FULL_CONDITIONS_CHANGED')
    if not metadata['synthetic'] and (metadata['split_counts'] != {'train': 794, 'validation': 99, 'test': 99}
            or len(metadata['labels']) != 146 or config['epochs'] != 10 or config['batch_size'] != 4):
        raise ValueError('PAIR_REAL_REFERENCE_REQUIRES_ORIGINAL_10_EPOCH_RUN')
    descriptions = pair.build_descriptions(metadata['taxonomy'], metadata['labels'])
    if not metadata['synthetic'] and len(descriptions) != 73:
        raise ValueError('PAIR_REQUIRES_ALL_73_LEAVES')
    return {'reference_run': str(reference), 'dataset': str(dataset), 'base': str(base),
            'reference_full': str(model), 'synthetic': metadata['synthetic'],
            'reference_training_code_sha256': config['code_sha256'],
            'split_counts': metadata['split_counts'], 'identities': {
                'reference_run_sha256': _hash(reference / 'run.json'), 'dataset_sha256': dataset_hash,
                'train_sha256': _hash(dataset / 'train.jsonl'), 'validation_sha256': _hash(dataset / 'validation.jsonl'),
                'base_sha256': _hash(base / 'READY.json'), 'reference_full_sha256': _hash(model / 'READY.json'),
                'reference_report_sha256': _hash(model / 'report.json'),
                'label_schema_sha256': metadata['label_schema_sha256'],
                'source_taxonomy_file_sha256': metadata['source_contract_hashes']['taxonomy.json']}}, metadata, rows, descriptions


def prepare_run(code, reference, destination, base=None, device='cuda', epochs=10, batch_size=4,
                leaf_chunk_size=8, pair_batch_size=8, learning_rate=2e-5, patience=2):
    if (device not in ('cuda', 'cpu') or type(epochs) is not int or not 1 <= epochs <= 10
            or any(type(value) is not int or value < 1 for value in (batch_size, leaf_chunk_size, pair_batch_size, patience))
            or not math.isfinite(learning_rate) or not 0 < learning_rate <= .001):
        raise ValueError('INVALID_PAIR_EXPERIMENT_SETTINGS')
    target = _private(destination, (code, reference, base) if base else (code, reference))
    if target.exists():
        raise FileExistsError('USE_NEW_PAIR_RUN_DIRECTORY')
    state, metadata, _, descriptions = reference_state(code, reference, base)
    _private(target, (state['base'], state['dataset'], state['reference_run'], code))
    common, _, optimization, _ = _runtime(code)
    config = {'schema': SCHEMA, 'code': str(Path(code).resolve()), 'code_identity': code_identity(code), **state,
              'settings': {'seed': 42, 'epochs': epochs, 'batch_size': batch_size,
                  'leaf_chunk_size': leaf_chunk_size, 'pair_batch_size': pair_batch_size,
                  'learning_rate': learning_rate, 'patience': patience, 'device': device,
                  'max_tokens': metadata['max_tokens'], 'overlap': metadata['window_policy']['overlap_tokens'],
                  'positive_weight_cap': 50., 'optimization_profile': optimization.R3_OPTIMIZATION,
                  'negative_sampling': False, 'all_leaves_each_review': True, 'precision': 'float32'},
              'fresh_base_initialization': True, 'auxiliary_encoder_transferred': False,
              'final_test_opened': False, 'api_requests': 0}
    target.mkdir(parents=True, mode=0o700)
    try:
        (target / 'inputs').mkdir()
        _write(target / 'inputs/descriptions.json', descriptions)
        common.seal(target / 'inputs', {'schema': 'review-label-descriptions-v1',
            'label_schema_sha256': metadata['label_schema_sha256'], 'descriptions': len(descriptions),
            'source_taxonomy_file_sha256': metadata['source_contract_hashes']['taxonomy.json'],
            'rendering_policy': _runtime(code)[3].DESCRIPTION_POLICY})
        config['descriptions_sha256'] = _hash(target / 'inputs/READY.json')
        _write(target / 'run.json', config)
        _write(target / 'RUN_SHA256.json', {'run_json_sha256': _hash(target / 'run.json')})
        _write(target / 'status.json', {'stage': 'prepare', 'status': 'PREPARED', 'final_test_opened': False})
    except Exception as exc:
        _write(target / 'status.json', {'stage': 'prepare', 'status': 'FAILED', 'error': str(exc)})
        raise
    return {'stage': 'prepare', 'status': 'PREPARED', 'split_counts': state['split_counts'],
            'description_count': len(descriptions), 'label_count': len(metadata['labels']),
            'training_executed': False, 'final_test_opened': False}


def check_run(root):
    root = _private(root)
    config = d.read(root / 'run.json')
    if (_hash(root / 'run.json') != d.read(root / 'RUN_SHA256.json')['run_json_sha256']
            or config.get('schema') != SCHEMA or config['code_identity'] != code_identity(config['code'])):
        raise ValueError('FROZEN_PAIR_RUN_OR_CODE_CHANGED_START_NEW_RUN')
    _private(root, (config['code'], config['reference_run'], config['base'], config['dataset']))
    state, metadata, rows, descriptions = reference_state(config['code'], config['reference_run'], config['base'])
    if any(config.get(key) != value for key, value in state.items()):
        raise ValueError('FROZEN_PAIR_REFERENCE_IDENTITY_CHANGED')
    common, _, _, _ = _runtime(config['code'])
    common.verify(root / 'inputs')
    if (_hash(root / 'inputs/READY.json') != config['descriptions_sha256']
            or d.read(root / 'inputs/descriptions.json') != descriptions):
        raise ValueError('FROZEN_PAIR_DESCRIPTIONS_CHANGED')
    return config, metadata, rows, descriptions


def _seed(seed):
    import numpy as np
    import torch
    random.seed(seed); np.random.seed(seed); torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
    torch.use_deterministic_algorithms(True)


def _sync(device):
    if device == 'cuda':
        import torch
        torch.cuda.synchronize()


def _new_model(config):
    import torch
    from transformers import AutoTokenizer
    _, _, _, pair = _runtime(config['code'])
    settings = config['settings']
    if settings['device'] == 'cuda' and not torch.cuda.is_available():
        raise ValueError('PAIR_CUDA_UNAVAILABLE')
    _seed(settings['seed'])
    tokenizer = AutoTokenizer.from_pretrained(config['base'], local_files_only=True, trust_remote_code=False)
    model = pair.PairClassifier(config['base'], pretrained=True).to(settings['device'])
    optimizer = torch.optim.AdamW(model.parameters(), lr=settings['learning_rate'], weight_decay=.01)
    return model, tokenizer, optimizer


def _kwargs(settings):
    return {key: settings[key] for key in ('max_tokens', 'overlap', 'device', 'leaf_chunk_size', 'pair_batch_size')}


def _cache_slice(cache, indices):
    return {'body_ids': [cache['body_ids'][i] for i in indices], 'description_ids': cache['description_ids']}


def _workload(cache, tokenizer, settings):
    capacities = [settings['max_tokens'] - tokenizer.num_special_tokens_to_add(pair=True) - len(ids)
                  for ids in cache['description_ids']]
    if min(capacities) <= settings['overlap']:
        raise ValueError('PAIR_DESCRIPTION_LEAVES_INSUFFICIENT_BODY_CAPACITY')
    windows = [1 + max(0, math.ceil((len(body) - capacity) / (capacity - settings['overlap'])))
               for body in cache['body_ids'] for capacity in capacities]
    return {'review_leaf_pairs': len(windows), 'encoder_windows': sum(windows),
            'max_windows_per_pair': max(windows), 'body_capacity_min': min(capacities),
            'body_capacity_max': max(capacities),
            'description_tokens_min': min(map(len, cache['description_ids'])),
            'description_tokens_max': max(map(len, cache['description_ids']))}


def _progress(stage, **values):
    print(d.canonical({'stage': stage, **values}), flush=True)


def _claim(root, stage, config):
    with (root / (stage + '.CLAIM.json')).open('x', encoding='utf-8') as stream:
        stream.write(d.canonical({'stage': stage, 'run_sha256': _hash(root / 'run.json'),
            'code_sha256': config['code_identity']['combined_sha256'],
            'started_utc': datetime.now(timezone.utc).isoformat()}) + '\n')


def smoke_run(root, config, metadata, rows, descriptions):
    import numpy as np
    import torch
    common, core, optimization, pair = _runtime(config['code'])
    destination = root / 'smoke'
    destination.mkdir(exist_ok=False)
    settings = config['settings']; device = settings['device']; labels = metadata['labels']
    model, tokenizer, optimizer = _new_model(config)
    cache = pair.cache_inputs(tokenizer, [row['text'] for row in rows['train']], descriptions)
    longest = max(range(len(rows['train'])), key=lambda i: (len(cache['body_ids'][i]), -i))
    mixed = [i for i, row in enumerate(rows['train']) if any(
        leaf + '::긍정' in row['labels'] and leaf + '::부정' in row['labels'] for leaf in
        dict.fromkeys(label.split('::')[0] for label in labels))]
    order = list(dict.fromkeys([longest, *mixed[:1], *range(len(rows['train']))]))
    truth = core.targets(rows['train'], labels)
    weights = optimization.positive_weights(truth, cap=settings['positive_weight_cap'])
    before = {name: value.detach().cpu().clone() for name, value in model.head.named_parameters()}
    encoder_name, encoder_parameter = next(model.encoder.named_parameters())
    encoder_before = encoder_parameter.detach().cpu().clone()
    if device == 'cuda':
        torch.cuda.reset_peak_memory_stats()
    batches = []; sampled = set(); model.train()
    for index in range(2):
        start = index * settings['batch_size']
        take = order[start:start + settings['batch_size']]
        if not take:
            take = order[:settings['batch_size']]
        sampled.update(take)
        _sync(device); started = time.perf_counter()
        loss = pair.train_batch(model, optimizer, tokenizer, [rows['train'][i]['text'] for i in take],
            truth[take], weights, descriptions, labels, **_kwargs(settings), **_cache_slice(cache, take))
        _sync(device)
        finite = all(torch.isfinite(p.grad).all().item() for p in model.parameters() if p.grad is not None)
        if not math.isfinite(loss) or not finite:
            raise ValueError('PAIR_SMOKE_NONFINITE_LOSS_OR_GRADIENT')
        record = {'optimizer_batch': index + 1, 'reviews': len(take), 'weighted_bce': loss,
                  'seconds': time.perf_counter() - started, 'finite_gradients': finite,
                  'selected_encoder_gradient_norm': float(encoder_parameter.grad.norm().item())
                      if encoder_parameter.grad is not None else 0.,
                  'head_gradient_nonzero': any(p.grad is not None and (p.grad != 0).any().item() for p in model.head.parameters()),
                  'gradient_device_types': sorted({p.grad.device.type for p in model.parameters() if p.grad is not None})}
        batches.append(record); _progress('label_pair_smoke_batch', **record)
    changed = any(not torch.equal(before[name], value.detach().cpu()) for name, value in model.head.named_parameters())
    encoder_changed = not torch.equal(encoder_before, encoder_parameter.detach().cpu())
    encoder_gradient_nonzero = any(row['selected_encoder_gradient_norm'] > 0 for row in batches)
    if not changed or not encoder_changed or not encoder_gradient_nonzero or not any(row['head_gradient_nonzero'] for row in batches):
        raise ValueError('PAIR_SMOKE_NO_PARAMETER_UPDATE')
    probe_indices = order[:settings['batch_size']]
    model.eval(); _sync(device); started = time.perf_counter()
    probe = pair.score(model, tokenizer, [rows['train'][i]['text'] for i in probe_indices], descriptions, labels,
        batch_size=settings['batch_size'], **_kwargs(settings), **_cache_slice(cache, probe_indices))
    _sync(device); probe_seconds = time.perf_counter() - started
    if probe.shape != (len(probe_indices), len(labels)) or not np.isfinite(probe).all():
        raise ValueError('PAIR_SMOKE_INVALID_TRAIN_PROBE')
    mean_batch_seconds = sum(row['seconds'] for row in batches) / len(batches)
    epoch_seconds = mean_batch_seconds * math.ceil(len(rows['train']) / settings['batch_size'])
    validation_seconds = probe_seconds / len(probe_indices) * len(rows['validation'])
    report = {'schema': 'review-label-pair-smoke-v1', 'status': 'PASS',
        'run_sha256': _hash(root / 'run.json'), 'descriptions_sha256': config['descriptions_sha256'],
        'dataset_sha256': config['identities']['dataset_sha256'], 'code_identity': config['code_identity'],
        'device': device, 'model_parameter_device': str(next(model.parameters()).device),
        'gpu': torch.cuda.get_device_name(0) if device == 'cuda' else None,
        'peak_allocated_gpu_bytes': torch.cuda.max_memory_allocated() if device == 'cuda' else None,
        'optimizer_batches': batches, 'finite_loss_and_gradients': True, 'head_parameters_changed': changed,
        'encoder_parameters_changed': encoder_changed, 'encoder_gradient_nonzero': encoder_gradient_nonzero,
        'checked_encoder_parameter': encoder_name,
        'longest_train_review_included': longest in sampled, 'longest_train_body_tokens': len(cache['body_ids'][longest]),
        'mixed_polarity_review_available': bool(mixed), 'mixed_polarity_review_included': bool(set(mixed) & sampled),
        'train_workload': _workload(cache, tokenizer, settings), 'train_probe_seconds': probe_seconds,
        'train_probe_reviews': len(probe_indices), 'validation_inference_performed': False,
        'smoke_weights_saved': False, 'training_start_policy': 'discard smoke model/optimizer; reset seed and reload pinned base',
        'projection': {'training_epoch_seconds': epoch_seconds, 'validation_epoch_seconds': validation_seconds,
            'requested_epochs_plus_validation_seconds': (epoch_seconds + validation_seconds) * settings['epochs'],
            'maximum_10_epochs_plus_validation_seconds': (epoch_seconds + validation_seconds) * 10,
            'limit': 'rough linear projection from two train batches including longest review and a train probe; not a runtime guarantee'},
        'synthetic': metadata['synthetic'], 'final_test_opened': False, 'api_requests': 0}
    _write(destination / 'report.json', report)
    common.seal(destination, {'schema': report['schema'], 'run_sha256': report['run_sha256']})
    del model, optimizer; gc.collect()
    if device == 'cuda':
        torch.cuda.empty_cache()
    return report


def _smoke_gate(root, config):
    common, _, _, _ = _runtime(config['code'])
    common.verify(root / 'smoke')
    report = d.read(root / 'smoke/report.json')
    if (report.get('status') != 'PASS' or report.get('run_sha256') != _hash(root / 'run.json')
            or report.get('code_identity') != config['code_identity'] or report.get('device') != config['settings']['device']
            or report.get('descriptions_sha256') != config['descriptions_sha256']
            or not report.get('finite_loss_and_gradients') or not report.get('head_parameters_changed')
            or not report.get('encoder_parameters_changed') or not report.get('encoder_gradient_nonzero')
            or report.get('smoke_weights_saved') is not False):
        raise ValueError('PAIR_SMOKE_GATE_NOT_PASSED')


def train_run(root, config, metadata, rows, descriptions):
    import numpy as np
    import torch
    from safetensors.torch import save_file
    common, core, optimization, pair = _runtime(config['code'])
    _smoke_gate(root, config)
    destination = root / 'model'; destination.mkdir(exist_ok=False)
    settings = config['settings']; labels = metadata['labels']; device = settings['device']
    model, tokenizer, optimizer = _new_model(config)
    tokenizer.save_pretrained(destination / 'tokenizer')
    model.encoder.config.save_pretrained(destination / 'encoder_config')
    _write(destination / 'descriptions.json', descriptions)
    train = rows['train']; validation = rows['validation']
    truth = core.targets(train, labels); val_truth = core.targets(validation, labels)
    weights = optimization.positive_weights(truth, cap=settings['positive_weight_cap'])
    constants = [float(values[0]) if len(values := np.unique(truth[:, i])) == 1 else None for i in range(len(labels))]
    cache = pair.cache_inputs(tokenizer, [row['text'] for row in train], descriptions)
    val_cache = pair.cache_inputs(tokenizer, [row['text'] for row in validation], descriptions)
    best = None; history = []; stale = 0
    minimum = min(settings['epochs'], optimization.R3_OPTIMIZATION['minimum_epochs_before_early_stop'])
    started = time.perf_counter()
    if device == 'cuda':
        torch.cuda.reset_peak_memory_stats()
    for epoch in range(1, settings['epochs'] + 1):
        model.train(); total = 0.; _sync(device); epoch_started = time.perf_counter()
        indices = np.random.permutation(len(train))
        for start in range(0, len(train), settings['batch_size']):
            take = indices[start:start + settings['batch_size']].tolist()
            loss = pair.train_batch(model, optimizer, tokenizer, [train[i]['text'] for i in take], truth[take],
                weights, descriptions, labels, **_kwargs(settings), **_cache_slice(cache, take))
            if not math.isfinite(loss):
                raise ValueError('PAIR_NONFINITE_TRAINING_LOSS')
            total += loss * len(take)
            if start == 0 or (start // settings['batch_size'] + 1) % 10 == 0 or start + settings['batch_size'] >= len(train):
                _progress('label_pair_train', epoch=epoch, reviews_this_epoch=min(start + settings['batch_size'], len(train)),
                    train_reviews=len(train), last_batch_weighted_bce=loss, elapsed_seconds=round(time.perf_counter() - started, 2))
        _sync(device); training_seconds = time.perf_counter() - epoch_started
        model.eval(); validation_started = time.perf_counter()
        scores = pair.score(model, tokenizer, [row['text'] for row in validation], descriptions, labels,
            batch_size=settings['batch_size'], constants=constants, **_kwargs(settings), **val_cache)
        _sync(device); validation_seconds = time.perf_counter() - validation_started
        scores = core.checked(scores, len(validation), labels)
        chosen_epoch, candidates_epoch = core.select_threshold(val_truth, scores, labels,
            optimization.R3_OPTIMIZATION['threshold_candidates'])
        val_bce = optimization.validation_bce(val_truth, scores, weights)
        key = optimization.epoch_key(chosen_epoch['metrics'], val_bce)
        history.append({'epoch': epoch, 'train_bce': total / len(train),
            'validation_macro_f1': chosen_epoch['metrics']['macro_f1_all_labels_zero_division_0'],
            'validation_micro_f1': chosen_epoch['metrics']['micro_f1'], 'validation_weighted_bce': val_bce,
            'threshold': chosen_epoch['threshold'], 'validation_predicted_labels': int((scores >= chosen_epoch['threshold']).sum()),
            'training_seconds': training_seconds, 'validation_seconds': validation_seconds,
            'peak_allocated_gpu_bytes': torch.cuda.max_memory_allocated() if device == 'cuda' else None})
        _write(destination / 'history.json', history); _progress('label_pair_epoch', **history[-1])
        if best is None or key > best:
            best = key; stale = 0; best_epoch = epoch; chosen = chosen_epoch; candidates = candidates_epoch
            best_scores = scores.copy(); best_bce = val_bce
            save_file({name: value.detach().cpu().contiguous() for name, value in model.state_dict().items()},
                      str(destination / 'model.safetensors'))
        else:
            stale += 1
        if epoch >= minimum and stale >= settings['patience']:
            break
    predicted = core.decode(best_scores, chosen['threshold'], labels)
    prediction_rows = [{'key': row['key'], 'text_sha256': row['text_sha256'], 'split': 'validation',
        'gold': row['labels'], 'predicted': [label for label, value in zip(labels, predicted[i]) if value]}
        for i, row in enumerate(validation)]
    common.write_rows(destination / 'validation_predictions.jsonl', prediction_rows)
    common.write_rows(destination / 'validation_errors.jsonl', [row for row in prediction_rows if set(row['gold']) != set(row['predicted'])])
    np.savez_compressed(destination / 'validation_scores.npz', scores=best_scores, labels=np.asarray(labels))
    report = {'schema': MODEL_SCHEMA, 'kind': 'label_description_pair', 'dataset': metadata,
        'dataset_sha256': config['identities']['dataset_sha256'], 'descriptions_sha256': config['descriptions_sha256'],
        'run_sha256': _hash(root / 'run.json'), 'code_identity': config['code_identity'],
        'seed': settings['seed'], 'device': device, 'settings': settings, 'best_epoch': best_epoch,
        'epochs_requested': settings['epochs'], 'epochs_run': len(history), 'threshold': chosen['threshold'],
        'validation': chosen['metrics'], 'threshold_candidates': candidates, 'validation_weighted_bce': best_bce,
        'optimization_profile': optimization.R3_OPTIMIZATION, 'positive_loss_weights': weights.tolist(),
        'training_positive_support': truth.sum(axis=0).astype(int).tolist(), 'constants': constants,
        'minimum_epochs_before_early_stop': minimum, 'classification_unit': 'leaf_id',
        'seconds': time.perf_counter() - started, 'torch': torch.__version__,
        'initialization': {'base_sha256': config['identities']['base_sha256'], 'pretrained_base_reloaded': True,
            'smoke_weights_reused': False, 'auxiliary_encoder_transferred': False},
        'architecture': 'review and each leaf description paired; shared independent positive/negative heads; all leaves per review',
        'description_rendering_policy': pair.DESCRIPTION_POLICY,
        'description_rendering_policy_sha256': d.digest(d.canonical(pair.DESCRIPTION_POLICY)),
        'workload': {'train': _workload(cache, tokenizer, settings), 'validation': _workload(val_cache, tokenizer, settings)},
        'peak_allocated_gpu_bytes': torch.cuda.max_memory_allocated() if device == 'cuda' else None,
        'limits': ['single-seed repeated validation development experiment; not final-test performance',
            'architecture, label-description input and computation change together; not a one-variable causal proof',
            'review-level target/polarity presence only; no opinion/evidence extraction',
            'uncalibrated decision scores; training-constant outputs retain original masking policy'],
        'synthetic': metadata['synthetic'], 'test_used_for_selection': False, 'final_test_opened': False, 'api_requests': 0}
    _write(destination / 'report.json', report)
    common.seal(destination, {'schema': MODEL_SCHEMA, 'dataset_sha256': report['dataset_sha256'],
        'run_sha256': report['run_sha256'], 'synthetic': metadata['synthetic']})
    del model, optimizer; gc.collect()
    if device == 'cuda':
        torch.cuda.empty_cache()
    return report


def _summary(report):
    value = report['validation']; counts = value['per_label']
    tp = sum(r['tp'] for r in counts); fp = sum(r['fp'] for r in counts); fn = sum(r['fn'] for r in counts)
    return {'macro_f1': value['macro_f1_all_labels_zero_division_0'], 'macro_f1_supported': value['macro_f1_supported'],
        'micro_f1': value['micro_f1'], 'precision': tp / (tp + fp) if tp + fp else None,
        'recall': tp / (tp + fn) if tp + fn else None, 'tp': tp, 'fp': fp, 'fn': fn,
        'best_epoch': report['best_epoch'], 'threshold': report['threshold']}


def compare_run(root, config, metadata, rows):
    common, _, _, _ = _runtime(config['code'])
    common.verify(root / 'model')
    report = d.read(root / 'model/report.json')
    if (report.get('schema') != MODEL_SCHEMA or report.get('dataset') != metadata
            or report.get('dataset_sha256') != config['identities']['dataset_sha256']
            or report.get('run_sha256') != _hash(root / 'run.json')
            or report.get('descriptions_sha256') != config['descriptions_sha256']
            or report.get('code_identity') != config['code_identity'] or report.get('test_used_for_selection') is not False):
        raise ValueError('PAIR_SAVED_MODEL_LINEAGE_CHANGED')
    saved = d.rows(root / 'model/validation_predictions.jsonl')
    if len(saved) != len(rows['validation']):
        raise ValueError('PAIR_SAVED_VALIDATION_COUNT_CHANGED')
    gold = []; predicted = []
    for row, prediction in zip(rows['validation'], saved):
        if any(prediction.get(key) != expected for key, expected in (
                ('key', row['key']), ('text_sha256', row['text_sha256']), ('split', 'validation'))):
            raise ValueError('PAIR_SAVED_VALIDATION_ALIGNMENT_CHANGED')
        if set(prediction.get('gold', [])) != set(row['labels']):
            raise ValueError('PAIR_SAVED_VALIDATION_GOLD_CHANGED')
        gold.append(set(row['labels'])); predicted.append(d._labels(prediction['predicted'], set(metadata['labels'])))
    d._check_saved_metrics(report['validation'], d.metrics(gold, predicted, metadata['labels']))
    original = d.read(Path(config['reference_full']) / 'report.json')
    before, after = _summary(original), _summary(report)
    destination = root / 'comparison'; destination.mkdir(exist_ok=False)
    result = {'schema': 'review-label-pair-validation-comparison-v1', 'reference': before, 'label_description_pair': after,
        'delta_macro_f1': after['macro_f1'] - before['macro_f1'], 'delta_micro_f1': after['micro_f1'] - before['micro_f1'],
        'dataset_sha256': config['identities']['dataset_sha256'],
        'reference_full_sha256': config['identities']['reference_full_sha256'],
        'label_pair_model_sha256': _hash(root / 'model/READY.json'), 'synthetic': metadata['synthetic'],
        'compute': {'original_full_training_seconds': original.get('seconds'),
            'pair_training_seconds': report['seconds'], 'pair_workload': report['workload'],
            'pair_peak_allocated_gpu_bytes': report['peak_allocated_gpu_bytes']},
        'limits': report['limits'], 'final_test_opened': False, 'api_requests': 0}
    _write(destination / 'comparison.json', result)
    common.seal(destination, {'schema': result['schema'], 'dataset_sha256': result['dataset_sha256']})
    return result


def execute_stage(root, stage):
    root = _private(root)
    owned = False
    try:
        # Do not create a failure status in an unrelated original run when --out
        # was mistyped. A prepared paired run is recognizable even if a later
        # integrity check detects a changed file in that run.
        owned = (d.read(root / 'run.json').get('schema') == SCHEMA
                 and (root / 'RUN_SHA256.json').is_file() and (root / 'inputs/READY.json').is_file())
        config, metadata, rows, descriptions = check_run(root)
        if stage == 'check':
            return {'stage': stage, 'status': 'INPUTS_VERIFIED_TRAINING_NOT_PROBED',
                    'split_counts': metadata['split_counts'], 'final_test_opened': False}
        if stage not in ('smoke', 'train', 'compare'):
            raise ValueError('UNSUPPORTED_PAIR_STAGE')
        _claim(root, stage, config)
        _write(root / 'status.json', {'stage': stage, 'status': 'RUNNING', 'final_test_opened': False})
        if stage == 'smoke':
            result = smoke_run(root, config, metadata, rows, descriptions)
        elif stage == 'train':
            result = train_run(root, config, metadata, rows, descriptions)
            result = {'stage': stage, 'status': 'TRAINED', 'validation': _summary(result), 'final_test_opened': False}
        else:
            result = compare_run(root, config, metadata, rows)
        _write(root / 'status.json', {'stage': stage, 'status': 'PASS', 'final_test_opened': False})
        return result
    except Exception as exc:
        if owned:
            _write(root / 'status.json', {'stage': stage, 'status': 'FAILED', 'error': str(exc), 'final_test_opened': False})
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=('prepare', 'check', 'smoke', 'train', 'compare'), required=True)
    parser.add_argument('--out', default=DEFAULT_OUT)
    parser.add_argument('--code'); parser.add_argument('--reference-run'); parser.add_argument('--base')
    parser.add_argument('--device', choices=('cuda', 'cpu')); parser.add_argument('--epochs', type=int)
    parser.add_argument('--batch-size', type=int); parser.add_argument('--leaf-chunk-size', type=int)
    parser.add_argument('--pair-batch-size', type=int); parser.add_argument('--learning-rate', type=float)
    parser.add_argument('--patience', type=int)
    args = parser.parse_args(argv)
    if args.stage == 'prepare':
        result = prepare_run(args.code or DEFAULT_CODE, args.reference_run or d.DEFAULT_REFERENCE,
            args.out, base=args.base, device=args.device or 'cuda', epochs=args.epochs if args.epochs is not None else 10,
            batch_size=args.batch_size if args.batch_size is not None else 4,
            leaf_chunk_size=args.leaf_chunk_size if args.leaf_chunk_size is not None else 8,
            pair_batch_size=args.pair_batch_size if args.pair_batch_size is not None else 8,
            learning_rate=args.learning_rate if args.learning_rate is not None else 2e-5,
            patience=args.patience if args.patience is not None else 2)
    else:
        if any(getattr(args, key) is not None for key in ('code', 'reference_run', 'base', 'device', 'epochs',
                'batch_size', 'leaf_chunk_size', 'pair_batch_size', 'learning_rate', 'patience')):
            parser.error('later stages use frozen run.json; supply only --stage and --out')
        result = execute_stage(args.out, args.stage)
    print(d.canonical(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
