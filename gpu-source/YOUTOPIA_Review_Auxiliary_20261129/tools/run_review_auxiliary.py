"""Separate public-task transfer experiments; never evaluates the final test set."""
import argparse
import math
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from ml.reviews.common import file_hash, fingerprint, read, seal, verify, write
from ml.reviews.optimization import R3_OPTIMIZATION

SCHEMA = 'review-auxiliary-local-run-v1'


def code_hash():
    from tools.run_review_r3 import code_hash as r3_code_hash
    return fingerprint({'review_code': r3_code_hash(), 'auxiliary_runner': file_hash(__file__)})


def private_destination(path):
    root = Path(path).resolve()
    if root.is_relative_to(REPO):
        raise ValueError('PRIVATE_RUN_MUST_STAY_OUTSIDE_REPOSITORY')
    return root


def reference_state(reference_run, base=None):
    """Read the saved best baseline, never a last-history-row proxy or final labels."""
    from ml.reviews.dataset import load
    reference = Path(reference_run).resolve()
    config = read(reference / 'run.json')
    if (config.get('schema') != 'review-r3-local-run-v3'
            or config.get('optimization_profile') != R3_OPTIMIZATION
            or len(config.get('seeds', [])) != 1
            or 'full' not in config.get('kinds', []) or 'frozen' not in config.get('kinds', [])):
        raise ValueError('COMPLETED_SPARSE_R3_REFERENCE_REQUIRED')
    if ((reference / 'experiment.FINAL_TEST_CLAIM.json').exists()
            or (reference / 'baseline.FINAL_TEST_CLAIM.json').exists()
            or (reference / 'final').exists()):
        raise ValueError('REFERENCE_FINAL_TEST_ALREADY_OPENED')
    dataset = reference / 'dataset'
    _, metadata = load(dataset, 'train')
    _, validation_metadata = load(dataset, 'validation')
    if (metadata != validation_metadata or metadata.get('source_format') != 'youtopia-training-export-r3'
            or metadata.get('window_policy', {}).get('max_tokens') != config['max_tokens']
            or metadata['window_policy'].get('overlap_tokens') != config['overlap']):
        raise ValueError('REFERENCE_DATASET_POLICY_MISMATCH')
    base = Path(base or config['base']).resolve()
    if (file_hash(base / 'READY.json') != metadata['base_sha256']
            or verify(base) != metadata['base']):
        raise ValueError('REFERENCE_BASE_CHANGED')
    seed = config['seeds'][0]
    model = reference / 'experiment' / ('full-' + str(seed))
    verify(model)
    report = read(model / 'report.json')
    if (report.get('kind') != 'full' or report.get('seed') != seed
            or report.get('dataset_sha256') != file_hash(dataset / 'READY.json')
            or report.get('dataset') != metadata
            or report.get('optimization_profile') != R3_OPTIMIZATION
            or report.get('device') != config['device']
            or report.get('batch_size') != config['batch_size']
            or report.get('max_tokens') != config['max_tokens']
            or report.get('epochs_requested') != config['epochs']
            or report.get('learning_rate') != 2e-5
            or report.get('test_used_for_selection') is not False
            or report.get('encoder_initialization') is not None):
        raise ValueError('REFERENCE_FULL_SETTINGS_OR_LINEAGE_CHANGED')
    if not metadata['synthetic'] and (metadata['split_counts'] != {'train': 794, 'validation': 99, 'test': 99}
                                      or seed != 42 or config['epochs'] != 10 or config['batch_size'] != 4):
        raise ValueError('EXPECTED_R3_10_EPOCH_REFERENCE_REQUIRED')
    settings = {name: config[name] for name in ('device', 'epochs', 'batch_size', 'max_tokens', 'overlap')}
    settings.update({'seed': seed, 'learning_rate': report['learning_rate'],
                     'patience': report['patience'], 'optimization_profile': R3_OPTIMIZATION})
    identity = {'reference_run_json_sha256': file_hash(reference / 'run.json'),
                'reference_full_sha256': file_hash(model / 'READY.json'),
                'dataset_sha256': file_hash(dataset / 'READY.json'),
                'base_sha256': file_hash(base / 'READY.json')}
    return {'reference_run': str(reference), 'dataset': str(dataset), 'base': str(base),
            'reference_full': str(model), 'identity': identity, 'downstream_settings': settings,
            'synthetic': metadata['synthetic'], 'split_counts': metadata['split_counts']}


def prepare_run(reference_run, source, destination, task='nli', base=None, auxiliary_epochs=1,
                auxiliary_batch_size=8, auxiliary_lr=2e-5, steam_limit=20000):
    from ml.reviews.auxiliary_data import prepare
    target = private_destination(destination)
    if target.exists():
        raise FileExistsError('USE_NEW_AUXILIARY_RUN_DIRECTORY')
    if (task not in ('nli', 'steam') or type(auxiliary_epochs) is not int or not 1 <= auxiliary_epochs <= 10
            or type(auxiliary_batch_size) is not int or not 1 <= auxiliary_batch_size <= 256
            or not math.isfinite(auxiliary_lr) or not 0 < auxiliary_lr <= .01):
        raise ValueError('INVALID_AUXILIARY_SETTINGS')
    state = reference_state(reference_run, base)
    if any(target.is_relative_to(Path(value).resolve()) for value in
           (state['reference_run'], state['base'], source)):
        raise ValueError('AUXILIARY_OUTPUT_MUST_NOT_NEST_UNDER_INPUTS')
    config = {'schema': SCHEMA, 'code_sha256': code_hash(), **state,
              'task': task, 'source': str(Path(source).resolve()), 'steam_limit': steam_limit,
              'auxiliary_settings': {'epochs': auxiliary_epochs, 'batch_size': auxiliary_batch_size,
                                     'lr': auxiliary_lr, 'seed': state['downstream_settings']['seed'],
                                     'device': state['downstream_settings']['device'],
                                     'max_tokens': state['downstream_settings']['max_tokens'],
                                     'overlap': state['downstream_settings']['overlap']},
              'final_test_inference_performed': False, 'api_requests': 0}
    target.mkdir(parents=True)
    write(target / 'run.json', config)
    prepare(source, config['dataset'], target / 'auxiliary-dataset', task=task,
            seed=config['downstream_settings']['seed'], steam_limit=steam_limit)
    config['auxiliary_dataset_sha256'] = file_hash(target / 'auxiliary-dataset' / 'READY.json')
    write(target / 'run.json', config)
    write(target / 'RUN_SHA256.json', {'run_json_sha256': file_hash(target / 'run.json')})
    return {'stage': 'prepare', 'status': 'PREPARED', 'task': task,
            'target_split_counts': state['split_counts'],
            'auxiliary_counts': verify(target / 'auxiliary-dataset')['counts'],
            'training_executed': False, 'final_test_inference_performed': False}


def check_run(root):
    from ml.reviews.auxiliary_data import load_auxiliary
    root = private_destination(root)
    if read(root / 'RUN_SHA256.json')['run_json_sha256'] != file_hash(root / 'run.json'):
        raise ValueError('FROZEN_AUXILIARY_RUN_CONFIG_CHANGED')
    config = read(root / 'run.json')
    if config.get('schema') != SCHEMA or config.get('code_sha256') != code_hash():
        raise ValueError('AUXILIARY_RUN_CODE_CHANGED_START_NEW_RUN')
    state = reference_state(config['reference_run'], config['base'])
    if any(state[name] != config[name] for name in state):
        raise ValueError('FROZEN_REFERENCE_OR_DOWNSTREAM_SETTINGS_CHANGED')
    dataset = root / 'auxiliary-dataset'
    if file_hash(dataset / 'READY.json') != config['auxiliary_dataset_sha256']:
        raise ValueError('AUXILIARY_DATASET_IDENTITY_CHANGED')
    _, metadata = load_auxiliary(dataset, 'train')
    _, validation_metadata = load_auxiliary(dataset, 'validation')
    if (metadata != validation_metadata or metadata.get('target_dataset_sha256') != config['identity']['dataset_sha256']
            or metadata.get('base_sha256') != config['identity']['base_sha256']
            or metadata.get('task') != config['task'] or metadata.get('seed') != config['downstream_settings']['seed']):
        raise ValueError('AUXILIARY_TARGET_LINEAGE_CHANGED')
    return config


def auxiliary_state(root, config):
    verify(Path(root) / 'auxiliary')
    encoder = Path(root) / 'auxiliary' / 'encoder'
    metadata = verify(encoder)
    if (metadata.get('schema') != 'review-auxiliary-encoder-v1'
            or metadata.get('task') != config['task']
            or metadata.get('parent_base_sha256') != config['identity']['base_sha256']
            or metadata.get('target_dataset_sha256') != config['identity']['dataset_sha256']
            or metadata.get('auxiliary_dataset_sha256') != config['auxiliary_dataset_sha256']
            or metadata.get('synthetic') != config['synthetic']
            or any(metadata.get('settings', {}).get('learning_rate' if key == 'lr' else key) != value
                   for key, value in config['auxiliary_settings'].items())):
        raise ValueError('AUXILIARY_ENCODER_LINEAGE_CHANGED')
    return {'schema': 'review-encoder-transfer-v1', 'encoder_sha256': file_hash(encoder / 'READY.json'),
            'auxiliary_task': metadata['task'],
            'auxiliary_dataset_sha256': metadata['auxiliary_dataset_sha256'],
            'parent_base_sha256': metadata['parent_base_sha256'],
            'target_dataset_sha256': metadata['target_dataset_sha256'],
            'auxiliary_head_transferred': False, 'new_task_head': True}


def _validate_downstream(root, config):
    model = Path(root) / 'downstream'
    verify(model)
    report = read(model / 'report.json')
    reference_report = read(Path(config['reference_full']) / 'report.json')
    settings = config['downstream_settings']
    if (report.get('dataset_sha256') != config['identity']['dataset_sha256']
            or report.get('dataset') != reference_report['dataset']
            or report.get('synthetic') != config['synthetic']
            or report.get('kind') != 'full'
            or report.get('seed') != settings['seed']
            or report.get('device') != settings['device']
            or report.get('epochs_requested') != settings['epochs']
            or report.get('batch_size') != settings['batch_size']
            or report.get('learning_rate') != settings['learning_rate']
            or report.get('patience') != settings['patience']
            or report.get('max_tokens') != settings['max_tokens']
            or report.get('optimization_profile') != settings['optimization_profile']
            or report.get('test_used_for_selection') is not False
            or report.get('encoder_initialization') != auxiliary_state(root, config)):
        raise ValueError('DOWNSTREAM_CONDITIONS_CHANGED')
    return report


def _validation_summary(report):
    value = report['validation']
    per_label = value['per_label']
    tp = sum(item['tp'] for item in per_label)
    fp = sum(item['fp'] for item in per_label)
    fn = sum(item['fn'] for item in per_label)
    return {'macro_f1': value['macro_f1_all_labels_zero_division_0'],
            'micro_f1': value['micro_f1'], 'precision': tp / (tp + fp) if tp + fp else None,
            'recall': tp / (tp + fn) if tp + fn else None, 'tp': tp, 'fp': fp, 'fn': fn,
            'best_epoch': report['best_epoch'], 'epochs_run': report['epochs_run'],
            'threshold': report['threshold'], 'seconds': report['seconds']}


def execute_stage(root, stage):
    root = private_destination(root)
    config = check_run(root)
    if stage == 'check':
        return {'stage': stage, 'status': 'INPUTS_VERIFIED_GPU_TRAINING_NOT_PROBED',
                'task': config['task'], 'target_split_counts': config['split_counts'],
                'final_test_inference_performed': False}
    if stage == 'auxiliary':
        from ml.reviews.auxiliary_training import train_auxiliary
        report = train_auxiliary(root / 'auxiliary-dataset', config['base'], root / 'auxiliary',
                                 **config['auxiliary_settings'])
        return {'stage': stage, 'task': config['task'], 'auxiliary_report': report,
                'next_stage': 'downstream', 'target_task_training_started': False,
                'final_test_inference_performed': False}
    if stage == 'downstream':
        from ml.reviews.models import fit
        auxiliary_state(root, config)
        settings = config['downstream_settings']
        report = fit(config['dataset'], config['base'], root / 'downstream', 'full',
                     seed=settings['seed'], epochs=settings['epochs'], batch_size=settings['batch_size'],
                     lr=settings['learning_rate'], device=settings['device'], patience=settings['patience'],
                     encoder_initialization=root / 'auxiliary' / 'encoder')
        return {'stage': stage, 'task': config['task'], 'validation': _validation_summary(report),
                'final_test_inference_performed': False, 'next_stage': 'compare'}
    if stage == 'compare':
        report = _validate_downstream(root, config)
        verify(root / 'auxiliary')
        auxiliary = read(root / 'auxiliary' / 'report.json')
        reference = read(Path(config['reference_full']) / 'report.json')
        destination = root / 'comparison'
        if destination.exists():
            raise FileExistsError('COMPARISON_ALREADY_EXISTS')
        before = _validation_summary(reference)
        after = _validation_summary(report)
        result = {'schema': 'review-auxiliary-validation-comparison-v1', 'task': config['task'],
                  'dataset_sha256': config['identity']['dataset_sha256'],
                  'reference_full_sha256': config['identity']['reference_full_sha256'],
                  'downstream_sha256': file_hash(root / 'downstream' / 'READY.json'),
                  'auxiliary_sha256': file_hash(root / 'auxiliary' / 'READY.json'),
                  'reference': before, 'after_auxiliary': after,
                  'delta_macro_f1': after['macro_f1'] - before['macro_f1'],
                  'delta_micro_f1': after['micro_f1'] - before['micro_f1'],
                  'auxiliary_report': auxiliary, 'synthetic': config['synthetic'],
                  'limits': ['single seed; validation comparison, not final-test performance',
                             'auxiliary task adds training data and compute',
                             'compares original full fine-tuning only; does not rerank TF-IDF/TextCNN/frozen baselines'],
                  'final_test_inference_performed': False, 'api_requests': 0}
        if config['task'] == 'steam':
            result['limits'].append('Steam corpus has no game identities; game overlap cannot be verified')
        destination.mkdir()
        write(destination / 'comparison.json', result)
        seal(destination, {'schema': result['schema'], 'synthetic': result['synthetic']})
        return result
    raise ValueError('UNSUPPORTED_AUXILIARY_STAGE')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=['prepare', 'check', 'auxiliary', 'downstream', 'compare'], required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--reference-run'); parser.add_argument('--source'); parser.add_argument('--base')
    parser.add_argument('--task', choices=['nli', 'steam'])
    parser.add_argument('--auxiliary-epochs', type=int); parser.add_argument('--auxiliary-batch-size', type=int)
    parser.add_argument('--auxiliary-lr', type=float); parser.add_argument('--steam-limit', type=int)
    args = parser.parse_args(argv)
    if args.stage == 'prepare':
        if not args.reference_run or not args.source:
            parser.error('prepare requires --reference-run and --source')
        result = prepare_run(args.reference_run, args.source, args.out, task=args.task or 'nli', base=args.base,
                             auxiliary_epochs=args.auxiliary_epochs if args.auxiliary_epochs is not None else 1,
                             auxiliary_batch_size=args.auxiliary_batch_size if args.auxiliary_batch_size is not None else 8,
                             auxiliary_lr=args.auxiliary_lr if args.auxiliary_lr is not None else 2e-5,
                             steam_limit=args.steam_limit if args.steam_limit is not None else 20000)
    else:
        if any(getattr(args, name) is not None for name in ('reference_run', 'source', 'base', 'task',
               'auxiliary_epochs', 'auxiliary_batch_size', 'auxiliary_lr', 'steam_limit')):
            parser.error('Later stages use frozen run.json settings; supply only --stage and --out')
        result = execute_stage(args.out, args.stage)
    print(__import__('json').dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
