"""Reuse completed V2 silver weights; change only final human positive BCE cap50 ->5.

No silver training, API, final-test stage, source writes or service selection.
"""
import argparse
import copy
from datetime import datetime, timezone
import gc
import importlib.util
import math
from pathlib import Path
import time

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('precision_pair_source_v2', HERE / 'run_review_silver_pair.py')
v2 = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(v2)
p1 = v2.p1; d = v2.d
SCHEMA = 'review-precision-pair-run-v1'
MODEL_SCHEMA = 'review-precision-pair-model-v1'
DEFAULT_SOURCE = '/data/youtopia-private/run-r3-silver-pair-v2-20261129'
DEFAULT_OUT = '/data/youtopia-private/run-r3-precision-cap5-20261130'
PINNED_SOURCE_MODEL = 'c527efe00f6e29155f5b0926e6921ff3f6547a7abc1de700baf86758aee7414b'
CAP = 5.
LIMITS = ['Single-seed repeated-validation experiment; no final-test performance claim.',
          'Only final human positive BCE cap changes from50 to5; no human-versus-AI source weighting.',
          'Completed silver checkpoint is reused unchanged; no silver examples are retrained.',
          'Weighted BCE values with different positive caps are not directly comparable.',
          'Macro then micro then weighted-BCE checkpoint selection is unchanged; service precision selection is separate.',
          'Combined exposure mask preserves silver-only labels, but final human training can still forget them.',
          'AI silver is not new human gold; no new approvals are created.']


def _write(path, value):
    Path(path).write_text(d.canonical(value) + '\n', encoding='utf-8')


def code_identity(code):
    return {'source_dependencies': v2.code_identity(code), 'precision_runner_sha256': v2._hash(__file__)}


def _member(root, name):
    """Verify one requested artifact member; never enumerate/hash model weights."""
    root = Path(root).resolve(); relative = Path(name); path = root / relative
    if (relative.is_absolute() or '..' in relative.parts or path.is_symlink()
            or not path.resolve().is_relative_to(root)
            or any((root / parent).is_symlink() for parent in relative.parents)):
        raise ValueError('UNSAFE_PRECISION_ARTIFACT_MEMBER')
    expected = d.read(root / 'READY.json').get('files', {}).get(name)
    if not isinstance(expected, str) or v2._hash(path) != expected:
        raise ValueError('PRECISION_ARTIFACT_HASH_MISMATCH:' + name)
    return path


def _checked_scores(model, metadata, validation, report):
    import numpy as np
    path = _member(model, 'validation_scores.npz')
    with np.load(path, allow_pickle=False) as saved:
        if set(saved.files) != {'scores', 'labels'} or saved['labels'].tolist() != metadata['labels']:
            raise ValueError('PRECISION_SCORE_LABEL_ORDER_CHANGED')
        scores = saved['scores'].copy()
    if (scores.shape != (len(validation), len(metadata['labels'])) or not np.isfinite(scores).all()
            or (scores < 0).any() or (scores > 1).any()):
        raise ValueError('PRECISION_SAVED_SCORES_INVALID')
    saved_rows = d.rows(d.used(model, 'validation_predictions.jsonl'))
    for row, values in zip(saved_rows, scores):
        expected = {label for label, value in zip(metadata['labels'], values) if value >= report['threshold']}
        if set(row['predicted']) != expected:
            raise ValueError('PRECISION_SAVED_SCORE_PREDICTION_MISMATCH')
    return scores


def _source_state(source):
    source = Path(source).resolve()
    config, metadata, rows, descriptions = v2.check_run(source, verify_runtime=False)
    model = source / 'model'; ready_hash = v2._hash(model / 'READY.json')
    if not metadata['synthetic'] and (ready_hash != PINNED_SOURCE_MODEL
            or config['identities']['dataset_sha256'] != v2.PINNED_DATASET):
        raise ValueError('PINNED_COMPLETED_V2_MODEL_REQUIRED')
    report = v2._cached_validation(model, metadata, rows['validation'])
    if (report.get('schema') != v2.MODEL_SCHEMA or report.get('dataset') != metadata
            or report.get('dataset_sha256') != config['identities']['dataset_sha256']
            or report.get('run_sha256') != v2._hash(source / 'run.json')
            or report.get('code_identity') != config['code_identity']
            or report.get('descriptions_sha256') != config['descriptions_sha256']
            or report.get('settings') != config['settings']
            or report.get('test_used_for_selection') is not False or report.get('final_test_opened') is not False
            or report.get('human_reviewed_silver') is not False
            or report.get('silver_checkpoint_sha256') != v2._hash(source / 'silver/READY.json')
            or config['settings'].get('positive_weight_cap') != 50.):
        raise ValueError('COMPLETED_V2_REPORT_LINEAGE_CHANGED')
    if not metadata['synthetic']:
        required = {'seed': 42, 'device': 'cuda', 'epochs': 10, 'batch_size': 4, 'learning_rate': 2e-5,
                    'patience': 2, 'max_tokens': 512, 'overlap': 64, 'leaf_chunk_size': 1, 'pair_batch_size': 2}
        if any(config['settings'].get(key) != value for key, value in required.items()):
            raise ValueError('UNCHANGED_REAL_V2_HUMAN_SETTINGS_REQUIRED')
    _, _, optimization, _ = p1._runtime(config['code'])
    silver_truth, truth, combined, constants = v2._counts(rows, metadata['labels'])
    support = {'silver': silver_truth.sum(0).astype(int).tolist(), 'human': truth.sum(0).astype(int).tolist(),
               'combined': combined.sum(0).astype(int).tolist()}
    if (report.get('constants') != constants or report.get('phase_training_support') != support
            or report.get('positive_loss_weights') != optimization.positive_weights(truth, cap=50.).tolist()
            or report.get('optimization_profile') != optimization.R3_OPTIMIZATION):
        raise ValueError('SOURCE_V2_SUPPORT_OR_WEIGHT_POLICY_CHANGED')
    _checked_scores(model, metadata, rows['validation'], report)
    identities = {'source_run_sha256': v2._hash(source / 'run.json'),
        'source_model_ready_sha256': ready_hash, 'source_model_report_sha256': v2._hash(model / 'report.json'),
        'source_model_scores_sha256': v2._hash(model / 'validation_scores.npz'),
        'source_silver_ready_sha256': v2._hash(source / 'silver/READY.json'),
        'source_descriptions_ready_sha256': config['descriptions_sha256']}
    return config, metadata, rows, descriptions, report, identities


def _effective_profile(optimization):
    profile = copy.deepcopy(optimization.R3_OPTIMIZATION)
    profile.update({'version': 'review-precision-human-cap5-v1', 'parent_version': optimization.R3_OPTIMIZATION['version'],
        'positive_weight_cap': CAP,
        'positive_weight_rule': 'clip((human_train_reviews-positive_count)/positive_count, 1, 5); constant outputs use1'})
    return profile


def prepare_run(source, destination, positive_weight_cap=CAP):
    if type(positive_weight_cap) not in (int, float) or positive_weight_cap != CAP:
        raise ValueError('ONLY_PREDECLARED_HUMAN_CAP5_SUPPORTED')
    target = p1._private(destination, (source,))
    if target.exists():
        raise FileExistsError('USE_NEW_PRECISION_RUN_DIRECTORY')
    source_config, metadata, rows, descriptions, source_report, identities = _source_state(source)
    p1._private(target, (source_config['code'], source_config['base'], source_config['dataset'],
                        source_config['silver_release'], source_config['auxiliary_encoder']))
    common, _, optimization, _ = p1._runtime(source_config['code'])
    settings = copy.deepcopy(source_config['settings']); settings['positive_weight_cap'] = CAP
    profile = _effective_profile(optimization)
    config = {'schema': SCHEMA, 'source_run': str(Path(source).resolve()), 'code': source_config['code'],
        'code_identity': code_identity(source_config['code']), 'settings': settings,
        'reference_run': source_config['reference_run'], 'prior_pair_run': source_config['prior_pair_run'],
        'identities': source_config['identities'], 'source_identities': identities,
        'source_v2_model_ready_sha256': identities['source_model_ready_sha256'],
        'source_silver_ready_sha256': identities['source_silver_ready_sha256'],
        'dataset_sha256': source_config['identities']['dataset_sha256'], 'synthetic': metadata['synthetic'],
        'source_settings': source_config['settings'], 'optimization_profile': profile,
        'changed_setting': {'name': 'human_positive_weight_cap', 'before': 50., 'after': CAP},
        'phase_order': ['reuse_completed_v2_silver_encoder_and_shared_head', 'human_train_only'],
        'silver_retraining_executed': False, 'silver_epochs_executed': 0,
        'source_weighting_experiment': False, 'final_test_opened': False, 'api_requests': 0}
    target.mkdir(parents=True, mode=0o700); (target / 'inputs').mkdir()
    _write(target / 'inputs/descriptions.json', descriptions)
    _write(target / 'inputs/source_model_summary.json', p1._summary(source_report))
    common.seal(target / 'inputs', {'schema': 'review-precision-pair-frozen-inputs-v1',
        'description_view_policy': v2.DESCRIPTION_POLICY_V2, 'source_identities': identities})
    config['descriptions_sha256'] = v2._hash(target / 'inputs/READY.json')
    _write(target / 'run.json', config); _write(target / 'RUN_SHA256.json', {'run_json_sha256': v2._hash(target / 'run.json')})
    _write(target / 'status.json', {'stage': 'prepare', 'status': 'PREPARED', 'final_test_opened': False})
    return {'stage': 'prepare', 'status': 'PREPARED', 'human_train_reviews': len(rows['train']),
            'human_positive_weight_cap': CAP, 'silver_retraining_executed': False, 'final_test_opened': False}


def check_run(root, require_smoke=False):
    root = p1._private(root); config = d.read(root / 'run.json')
    if (config.get('schema') != SCHEMA or v2._hash(root / 'run.json') != d.read(root / 'RUN_SHA256.json')['run_json_sha256']
            or config.get('code_identity') != code_identity(config['code'])):
        raise ValueError('FROZEN_PRECISION_RUN_OR_CODE_CHANGED')
    source, metadata, rows, descriptions, report, identities = _source_state(config['source_run'])
    p1._private(root, (config['source_run'], config['code'], source['base'], source['dataset']))
    expected = copy.deepcopy(source['settings']); expected['positive_weight_cap'] = CAP
    _, _, optimization, _ = p1._runtime(source['code'])
    semantic = {'optimization_profile': _effective_profile(optimization),
        'changed_setting': {'name': 'human_positive_weight_cap', 'before': 50., 'after': CAP},
        'phase_order': ['reuse_completed_v2_silver_encoder_and_shared_head', 'human_train_only'],
        'silver_retraining_executed': False, 'silver_epochs_executed': 0, 'source_weighting_experiment': False,
        'final_test_opened': False, 'api_requests': 0, 'dataset_sha256': source['identities']['dataset_sha256'],
        'synthetic': metadata['synthetic'], 'code': source['code'], 'reference_run': source['reference_run'],
        'prior_pair_run': source['prior_pair_run']}
    if any(config.get(key) != value for key, value in semantic.items()):
        raise ValueError('PRECISION_EFFECTIVE_POLICY_OR_SOURCE_METADATA_CHANGED')
    if (config.get('source_identities') != identities or config.get('source_settings') != source['settings']
            or config.get('settings') != expected or config.get('identities') != source['identities']
            or config.get('source_v2_model_ready_sha256') != identities['source_model_ready_sha256']
            or config.get('source_silver_ready_sha256') != identities['source_silver_ready_sha256']):
        raise ValueError('FROZEN_PRECISION_SOURCE_OR_SINGLE_CHANGE_CHANGED')
    v2._artifact(root / 'inputs')
    if (v2._hash(root / 'inputs/READY.json') != config['descriptions_sha256']
            or d.read(root / 'inputs/descriptions.json') != descriptions):
        raise ValueError('FROZEN_PRECISION_DESCRIPTIONS_CHANGED')
    if require_smoke:
        _smoke_gate(root, config)
    return config, source, metadata, rows, descriptions


def _new_model(config, source):
    # Identical seed reset + model construction RNG consumption as V2 human_run.
    model, tokenizer, optimizer, origin = v2._new_model(source, carry=Path(config['source_run']) / 'silver')
    origin.update({'source_v2_silver_ready_sha256': config['source_silver_ready_sha256'],
                   'silver_retraining_executed': False, 'fresh_optimizer': True})
    return model, tokenizer, optimizer, origin


def _smoke_gate(root, config):
    artifact = Path(root) / 'smoke'
    if not (artifact / 'READY.json').is_file():
        raise ValueError('SEALED_PRECISION_SMOKE_REQUIRED')
    v2._artifact(artifact); report = d.read(artifact / 'report.json')
    if (report.get('schema') != 'review-precision-pair-smoke-v1' or report.get('status') != 'PASS'
            or report.get('run_sha256') != v2._hash(Path(root) / 'run.json')
            or report.get('code_identity') != config['code_identity']
            or report.get('source_silver_ready_sha256') != config['source_silver_ready_sha256']
            or report.get('smoke_weights_saved') is not False or not report.get('finite_loss_and_gradients')
            or not report.get('head_parameters_changed') or not report.get('encoder_parameters_changed')
            or report.get('final_test_opened') is not False):
        raise ValueError('PRECISION_SMOKE_GATE_NOT_PASSED')
    return report


def smoke_run(root, config, source, metadata, rows, descriptions):
    import numpy as np
    import torch
    common, core, optimization, pair = p1._runtime(config['code'])
    destination = root / 'smoke'; destination.mkdir(exist_ok=False)
    model, tokenizer, optimizer, origin = _new_model(config, source)
    settings = config['settings']; device = settings['device']; labels = metadata['labels']; records = rows['train']
    cache = pair.cache_inputs(tokenizer, [row['text'] for row in records], descriptions)
    longest = max(range(len(records)), key=lambda i: (len(cache['body_ids'][i]), -i))
    mixed = [i for i, row in enumerate(records) if any(leaf + '::긍정' in row['labels'] and leaf + '::부정' in row['labels']
             for leaf in dict.fromkeys(label.split('::')[0] for label in labels))]
    order = list(dict.fromkeys([longest, *mixed[:1], *range(len(records))]))
    truth = core.targets(records, labels); weights = optimization.positive_weights(truth, cap=CAP)
    before_head = v2._head_hash(model); encoder_name, parameter = next(model.encoder.named_parameters())
    before_encoder = parameter.detach().cpu().clone()
    if device == 'cuda':
        torch.cuda.reset_peak_memory_stats()
    batches = []; model.train()
    for offset in range(2):
        take = [order[(offset * settings['batch_size'] + j) % len(order)] for j in range(min(settings['batch_size'], len(order)))]
        p1._sync(device); started = time.perf_counter()
        loss = pair.train_batch(model, optimizer, tokenizer, [records[i]['text'] for i in take], truth[take], weights,
            descriptions, labels, **v2._stage_kwargs(settings), **p1._cache_slice(cache, take))
        p1._sync(device)
        finite = math.isfinite(loss) and all(torch.isfinite(p.grad).all().item() for p in model.parameters() if p.grad is not None)
        entry = {'optimizer_batch': offset + 1, 'reviews': len(take), 'seconds': time.perf_counter() - started,
            'weighted_bce': loss, 'finite_gradients': finite,
            'head_gradient_nonzero': any(p.grad is not None and (p.grad != 0).any().item() for p in model.head.parameters()),
            'selected_encoder_gradient_norm': float(parameter.grad.norm().item()) if parameter.grad is not None else 0.,
            'gradient_device_types': sorted({p.grad.device.type for p in model.parameters() if p.grad is not None})}
        batches.append(entry); p1._progress('precision_pair_smoke_batch', **entry)
    head_changed = before_head != v2._head_hash(model); encoder_changed = not torch.equal(before_encoder, parameter.detach().cpu())
    if (not head_changed or not encoder_changed or not all(row['finite_gradients'] and row['head_gradient_nonzero']
            and row['selected_encoder_gradient_norm'] > 0 for row in batches)):
        raise ValueError('PRECISION_SMOKE_NO_FINITE_PARAMETER_UPDATE')
    probe = order[:settings['batch_size']]; p1._sync(device); started = time.perf_counter()
    scores = pair.score(model, tokenizer, [records[i]['text'] for i in probe], descriptions, labels,
                       batch_size=settings['batch_size'], **v2._stage_kwargs(settings))
    p1._sync(device); seconds = time.perf_counter() - started
    if scores.shape != (len(probe), len(labels)) or not np.isfinite(scores).all():
        raise ValueError('PRECISION_SMOKE_PROBE_INVALID')
    selected = set(order[:settings['batch_size']])
    epoch_seconds = sum(row['seconds'] / row['reviews'] for row in batches) / len(batches) * len(records)
    report = {'schema': 'review-precision-pair-smoke-v1', 'status': 'PASS',
        'run_sha256': v2._hash(root / 'run.json'), 'code_identity': config['code_identity'],
        'source_silver_ready_sha256': config['source_silver_ready_sha256'], 'initialization': origin,
        'device': device, 'model_parameter_device': str(next(model.parameters()).device),
        'gpu': torch.cuda.get_device_name(0) if device == 'cuda' else None,
        'peak_allocated_gpu_bytes': torch.cuda.max_memory_allocated() if device == 'cuda' else None,
        'optimizer_batches': batches, 'finite_loss_and_gradients': True,
        'head_parameters_changed': head_changed, 'encoder_parameters_changed': encoder_changed,
        'checked_encoder_parameter': encoder_name, 'smoke_weights_saved': False,
        'longest_train_body_tokens': len(cache['body_ids'][longest]), 'longest_train_review_included': longest in selected,
        'mixed_review_available': bool(mixed), 'mixed_review_included': bool(set(mixed) & selected),
        'train_workload': p1._workload(cache, tokenizer, settings),
        'projection': {'human_epoch_seconds': epoch_seconds,
            'validation_epoch_seconds': seconds / len(probe) * len(rows['validation']),
            'limit': 'rough timing from two train batches/probe, not a runtime or capacity guarantee'},
        'validation_inference_performed': False, 'silver_retraining_executed': False,
        'training_start_policy': 'discard smoke; reset seed and reload same complete V2 silver checkpoint',
        'synthetic': metadata['synthetic'], 'final_test_opened': False, 'api_requests': 0}
    _write(destination / 'report.json', report); common.seal(destination, {'schema': report['schema'], 'run_sha256': report['run_sha256']})
    del model, optimizer; gc.collect()
    if device == 'cuda':
        torch.cuda.empty_cache()
    return report


def train_run(root, config, source, metadata, rows, descriptions):
    import numpy as np
    import torch
    from safetensors.torch import save_file
    common, core, optimization, pair = p1._runtime(config['code'])
    _smoke_gate(root, config)
    destination = root / 'model'; destination.mkdir(exist_ok=False)
    model, tokenizer, optimizer, origin = _new_model(config, source)
    settings = config['settings']; labels = metadata['labels']; train = rows['train']; val = rows['validation']
    silver_truth, truth, combined, constants = v2._counts(rows, labels)
    val_truth = core.targets(val, labels); weights = optimization.positive_weights(truth, cap=CAP)
    val_cache = pair.cache_inputs(tokenizer, [r['text'] for r in val], descriptions)
    best = None; stale = 0; history = []; started = time.perf_counter()
    minimum = min(settings['epochs'], optimization.R3_OPTIMIZATION['minimum_epochs_before_early_stop'])
    if settings['device'] == 'cuda':
        torch.cuda.reset_peak_memory_stats()
    for epoch in range(1, settings['epochs'] + 1):
        loss, training_seconds = v2._run_epoch(model, optimizer, tokenizer, train, truth, weights,
                                            descriptions, labels, settings, pair, epoch, 'precision-human')
        model.eval(); p1._sync(settings['device']); val_started = time.perf_counter()
        scores = pair.score(model, tokenizer, [r['text'] for r in val], descriptions, labels,
            batch_size=settings['batch_size'], constants=constants, **v2._stage_kwargs(settings), **val_cache)
        p1._sync(settings['device']); validation_seconds = time.perf_counter() - val_started
        scores = core.checked(scores, len(val), labels)
        chosen_epoch, candidates_epoch = core.select_threshold(val_truth, scores, labels,
                                               optimization.R3_OPTIMIZATION['threshold_candidates'])
        val_bce = optimization.validation_bce(val_truth, scores, weights)
        key = optimization.epoch_key(chosen_epoch['metrics'], val_bce)
        history.append({'epoch': epoch, 'train_bce': loss,
            'validation_macro_f1': chosen_epoch['metrics']['macro_f1_all_labels_zero_division_0'],
            'validation_micro_f1': chosen_epoch['metrics']['micro_f1'], 'validation_weighted_bce': val_bce,
            'threshold': chosen_epoch['threshold'], 'validation_predicted_labels': int((scores >= chosen_epoch['threshold']).sum()),
            'training_seconds': training_seconds, 'validation_seconds': validation_seconds})
        _write(destination / 'history.json', history); p1._progress('precision_pair_epoch', **history[-1])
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
    common.write_rows(destination / 'validation_predictions.jsonl', [{'key': row['key'],
        'text_sha256': row['text_sha256'], 'split': 'validation', 'gold': row['labels'],
        'predicted': [label for label, value in zip(labels, predicted[i]) if value]} for i, row in enumerate(val)])
    common.write_rows(destination / 'validation_errors.jsonl', [row for row in common.rows(destination / 'validation_predictions.jsonl')
                                                              if set(row['gold']) != set(row['predicted'])])
    np.savez_compressed(destination / 'validation_scores.npz', scores=best_scores, labels=np.asarray(labels))
    tokenizer.save_pretrained(destination / 'tokenizer'); model.encoder.config.save_pretrained(destination / 'encoder_config')
    _write(destination / 'descriptions.json', descriptions)
    report = {'schema': MODEL_SCHEMA, 'kind': 'reused_v2_silver_human_positive_cap5', 'dataset': metadata,
        'dataset_sha256': config['dataset_sha256'], 'run_sha256': v2._hash(root / 'run.json'),
        'code_identity': config['code_identity'], 'descriptions_sha256': config['descriptions_sha256'],
        'settings': settings, 'seed': settings['seed'], 'device': settings['device'],
        'best_epoch': best_epoch, 'epochs_requested': settings['epochs'], 'epochs_run': len(history),
        'threshold': chosen['threshold'], 'threshold_candidates': candidates, 'validation': chosen['metrics'],
        'validation_weighted_bce': best_bce, 'positive_loss_weights': weights.tolist(),
        'phase_training_support': {'silver': silver_truth.sum(0).astype(int).tolist(), 'human': truth.sum(0).astype(int).tolist(),
                                   'combined': combined.sum(0).astype(int).tolist()},
        'constant_output_policy': 'constant only if combined silver-plus-human training targets have a single value',
        'constants': constants, 'initialization': origin, 'optimizer_reset_between_phases': True,
        'silver_checkpoint_sha256': config['source_silver_ready_sha256'],
        'source_v2_model_ready_sha256': config['source_v2_model_ready_sha256'],
        'source_silver_ready_sha256': config['source_silver_ready_sha256'],
        'silver_release_sha256': source['silver_ready_sha256'],
        'silver_reviews': len(rows['silver']), 'human_train_reviews': len(train), 'human_reviewed_silver': False,
        'silver_retraining_executed': False, 'silver_epochs_executed': 0,
        'source_weighting_experiment': False, 'changed_setting': config['changed_setting'], 'seconds': time.perf_counter() - started,
        'peak_allocated_gpu_bytes': torch.cuda.max_memory_allocated() if settings['device'] == 'cuda' else None,
        'minimum_epochs_before_early_stop': minimum, 'optimization_profile': config['optimization_profile'],
        'description_rendering_policy': v2.DESCRIPTION_POLICY_V2,
        'limits': LIMITS,
        'synthetic': metadata['synthetic'], 'test_used_for_selection': False, 'final_test_opened': False, 'api_requests': 0}
    _write(destination / 'report.json', report)
    common.seal(destination, {'schema': MODEL_SCHEMA, 'run_sha256': report['run_sha256']})
    del model, optimizer; gc.collect()
    if settings['device'] == 'cuda':
        torch.cuda.empty_cache()
    return report



def compare_run(root, config, source, metadata, rows):
    common, _, _, _ = p1._runtime(config['code'])
    report = v2._cached_validation(root / 'model', metadata, rows['validation'])
    if (report.get('schema') != MODEL_SCHEMA or report.get('dataset') != metadata
            or report.get('dataset_sha256') != config['dataset_sha256']
            or report.get('run_sha256') != v2._hash(root / 'run.json')
            or report.get('code_identity') != config['code_identity'] or report.get('settings') != config['settings']
            or report.get('source_silver_ready_sha256') != config['source_silver_ready_sha256']
            or report.get('source_v2_model_ready_sha256') != config['source_v2_model_ready_sha256']
            or report.get('test_used_for_selection') is not False or report.get('final_test_opened') is not False):
        raise ValueError('PRECISION_MODEL_LINEAGE_CHANGED')
    _checked_scores(root / 'model', metadata, rows['validation'], report)
    prior = v2._cached_validation(Path(config['source_run']) / 'model', metadata, rows['validation'])
    before, after = p1._summary(prior), p1._summary(report)
    result = {'schema': 'review-precision-pair-comparison-v1', 'source_v2': before, 'cap5': after,
        'delta': {key: after[key] - before[key] if after[key] is not None and before[key] is not None else None
                  for key in ('macro_f1', 'micro_f1', 'precision', 'recall', 'tp', 'fp', 'fn')},
        'dataset_sha256': config['dataset_sha256'], 'source_v2_model_ready_sha256': config['source_v2_model_ready_sha256'],
        'cap5_model_ready_sha256': v2._hash(root / 'model/READY.json'),
        'source_silver_ready_sha256': config['source_silver_ready_sha256'], 'changed_setting': config['changed_setting'],
        'checkpoint_selection': ['validation_macro_f1', 'validation_micro_f1', 'lower_own_validation_weighted_bce'],
        'service_precision_selection_performed': False, 'source_weighting_experiment': False,
        'silver_retraining_executed': False, 'model_weight_files_read': False, 'inference_performed': False,
        'limits': LIMITS, 'synthetic': metadata['synthetic'], 'final_test_opened': False, 'api_requests': 0}
    target = root / 'comparison'; target.mkdir(exist_ok=False)
    _write(target / 'comparison.json', result); common.seal(target, {'schema': result['schema'], 'dataset_sha256': config['dataset_sha256']})
    return result


def execute_stage(root, stage, require_smoke=False):
    root = p1._private(root); owned = False
    try:
        owned = (d.read(root / 'run.json').get('schema') == SCHEMA and (root / 'RUN_SHA256.json').is_file()
                 and (root / 'inputs/READY.json').is_file())
        config, source, metadata, rows, descriptions = check_run(root, require_smoke)
        if stage == 'check':
            return {'stage': stage, 'status': 'SMOKE_AND_INPUTS_VERIFIED' if require_smoke else 'INPUTS_VERIFIED',
                    'human_train_reviews': len(rows['train']), 'silver_retraining_executed': False, 'final_test_opened': False}
        if stage not in ('smoke', 'train', 'compare'):
            raise ValueError('UNSUPPORTED_PRECISION_STAGE')
        with (root / (stage + '.CLAIM.json')).open('x', encoding='utf-8') as stream:
            stream.write(d.canonical({'stage': stage, 'run_sha256': v2._hash(root / 'run.json'),
                'code_identity': config['code_identity'], 'started_utc': datetime.now(timezone.utc).isoformat()}) + '\n')
        _write(root / 'status.json', {'stage': stage, 'status': 'RUNNING', 'final_test_opened': False})
        if stage == 'smoke':
            report = smoke_run(root, config, source, metadata, rows, descriptions)
            result = {'stage': stage, 'status': 'PASS', 'device': report['device'],
                'model_parameter_device': report['model_parameter_device'], 'peak_allocated_gpu_bytes': report['peak_allocated_gpu_bytes'],
                'finite_loss_and_gradients': True, 'silver_retraining_executed': False, 'final_test_opened': False}
        elif stage == 'train':
            report = train_run(root, config, source, metadata, rows, descriptions)
            result = {'stage': stage, 'status': 'TRAINED', 'validation': p1._summary(report),
                'human_train_reviews': report['human_train_reviews'], 'positive_weight_cap': CAP,
                'silver_retraining_executed': False, 'final_test_opened': False}
        else:
            result = compare_run(root, config, source, metadata, rows)
        _write(root / 'status.json', {'stage': stage, 'status': 'PASS', 'final_test_opened': False})
        return result
    except Exception as exc:
        if owned:
            _write(root / 'status.json', {'stage': stage, 'status': 'FAILED', 'error': str(exc), 'final_test_opened': False})
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', required=True, choices=('prepare', 'check', 'smoke', 'train', 'compare'))
    parser.add_argument('--source-run'); parser.add_argument('--out', default=DEFAULT_OUT)
    parser.add_argument('--positive-weight-cap', type=float); parser.add_argument('--require-smoke', action='store_true')
    args = parser.parse_args(argv)
    if args.stage == 'prepare':
        if args.require_smoke:
            parser.error('--require-smoke only applies to check')
        result = prepare_run(args.source_run or DEFAULT_SOURCE, args.out,
                             CAP if args.positive_weight_cap is None else args.positive_weight_cap)
    else:
        if args.source_run is not None or args.positive_weight_cap is not None or (args.require_smoke and args.stage != 'check'):
            parser.error('later stages use frozen inputs; only check accepts --require-smoke')
        result = execute_stage(args.out, args.stage, args.require_smoke)
    print(d.canonical(result)); return 0


if __name__ == '__main__':
    raise SystemExit(main())
