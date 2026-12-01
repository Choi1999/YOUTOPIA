"""Explicit local stages; never calls providers, downloads assets or changes servers."""
import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from ml.reviews.common import file_hash, fingerprint, read, write
from ml.reviews.optimization import R3_OPTIMIZATION


def code_hash():
    paths = [*sorted((REPO / 'ml/reviews').rglob('*.py')),
             *sorted((REPO / 'ml/reviews/labeling').glob('*.json')),
             REPO / 'ml/reviews/taxonomy.json', Path(__file__).resolve()]
    return fingerprint({str(p.relative_to(REPO)): file_hash(p) for p in paths})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=['prepare', 'check', 'baseline', 'train', 'evaluate', 'compare'], required=True)
    parser.add_argument('--out', required=True, help='Private run directory outside the code repository')
    parser.add_argument('--bundle'); parser.add_argument('--base')
    parser.add_argument('--device', choices=['cpu', 'cuda'])
    parser.add_argument('--epochs', type=int); parser.add_argument('--batch-size', type=int)
    parser.add_argument('--max-tokens', type=int); parser.add_argument('--overlap', type=int)
    parser.add_argument('--seeds', type=int, nargs='+')
    parser.add_argument('--kinds', nargs='+', choices=['tfidf', 'textcnn', 'frozen', 'full'])
    args = parser.parse_args(); root = Path(args.out).resolve()
    if root.is_relative_to(REPO):
        parser.error('Run data must be stored outside the repository')
    if args.stage == 'prepare':
        if not args.bundle or not args.base:
            parser.error('prepare requires --bundle and --base')
        if root.exists():
            parser.error('Use a new run directory; existing artifacts are never overwritten')
        config = {'schema': 'review-r3-local-run-v3', 'code_sha256': code_hash(),
                  'optimization_profile': R3_OPTIMIZATION,
                  'base': str(Path(args.base).resolve()), 'bundle': str(Path(args.bundle).resolve()),
                  'device': args.device or 'cuda', 'epochs': args.epochs if args.epochs is not None else 5,
                  'batch_size': args.batch_size if args.batch_size is not None else 4,
                  'max_tokens': args.max_tokens if args.max_tokens is not None else 512,
                  'overlap': args.overlap if args.overlap is not None else 64,
                  'seeds': args.seeds if args.seeds is not None else [42],
                  'kinds': args.kinds if args.kinds is not None else ['tfidf', 'textcnn', 'frozen', 'full']}
        if not 1 <= config['epochs'] <= 100 or not 1 <= config['batch_size'] <= 256 or not config['seeds'] or any(not 0 <= s <= 2**32 - 1 for s in config['seeds']) or len(set(config['seeds'])) != len(config['seeds']) or not config['kinds'] or len(set(config['kinds'])) != len(config['kinds']):
            parser.error('Invalid training settings')
        if 'full' in config['kinds'] and 'frozen' not in config['kinds']:
            parser.error('Full fine-tuning requires the frozen-encoder baseline in the same run')
        from ml.reviews.r3 import import_export, window_policy
        window_policy(config['max_tokens'], config['overlap'])
        root.mkdir(parents=True)
        write(root / 'run.json', config)
        result = import_export(config['bundle'], config['base'], root / 'dataset',
                               max_tokens=config['max_tokens'], overlap=config['overlap'])
    else:
        config = read(root / 'run.json')
        if config.get('schema') != 'review-r3-local-run-v3' or config['code_sha256'] != code_hash():
            raise ValueError('RUN_CODE_CHANGED_START_NEW_RUN')
        if config.get('optimization_profile') != R3_OPTIMIZATION:
            raise ValueError('FROZEN_OPTIMIZATION_PROFILE_CHANGED')
        for argument, field in [('device', 'device'), ('epochs', 'epochs'), ('batch_size', 'batch_size'), ('seeds', 'seeds'), ('kinds', 'kinds'), ('max_tokens', 'max_tokens'), ('overlap', 'overlap')]:
            supplied = getattr(args, argument)
            if supplied is not None and supplied != config[field]:
                raise ValueError('FROZEN_RUN_SETTINGS_CHANGED')
        for name in ('base', 'bundle'):
            if getattr(args, name) is not None and str(Path(getattr(args, name)).resolve()) != config[name]:
                raise ValueError('FROZEN_RUN_PATH_CHANGED')
        if args.stage == 'check':
            from ml.reviews.r3 import readiness
            result = readiness(root / 'dataset', config['base'])
            print(__import__('json').dumps(result, ensure_ascii=False))
            return 0 if result['ready_for_local_training'] else 2
        if args.stage == 'baseline':
            from ml.reviews.experiment import train
            result = train(root / 'dataset', config['base'], root / 'baseline',
                           kinds=[kind for kind in config['kinds'] if kind != 'full'],
                           seeds=config['seeds'], epochs=config['epochs'],
                           batch_size=config['batch_size'], device=config['device'])
            result = {'stage': 'baseline', 'models_trained': len(result['experiments']),
                      'validation_comparison': result['comparison'],
                      'validation_report': str(root / 'baseline' / 'selection.json'),
                      'validation_diagnostics': {item['path']: read(root / 'baseline' / item['path'] / 'report.json')['validation_diagnostics']
                                                 for item in result['experiments']},
                      'full_finetuning_started': False, 'final_test_opened': False,
                      'next_stage': 'train; baseline checkpoints will be reused unchanged'}
        elif args.stage == 'train':
            if not (root / 'baseline' / 'READY.json').is_file():
                raise ValueError('BASELINE_REQUIRED_RUN_BASELINE_STAGE_FIRST')
            from ml.reviews.experiment import train
            result = train(root / 'dataset', config['base'], root / 'experiment',
                           kinds=config['kinds'], seeds=config['seeds'], epochs=config['epochs'],
                           batch_size=config['batch_size'], device=config['device'], baseline=root / 'baseline')
            result = {'models_available': len(result['experiments']),
                      'new_models_trained': sum(item['kind'] == 'full' for item in result['experiments']),
                      'baseline_checkpoints_reused': result['baseline_lineage']['reused_checkpoints'],
                      'selected_path': result['selected_path'], 'test_used_for_selection': False}
        elif args.stage == 'evaluate':
            from ml.reviews.experiment import final_test
            result = final_test(root / 'dataset', root / 'experiment', root / 'final', config['device'])
        else:
            from ml.reviews.comparison import combine
            result = combine(root / 'final', root / 'comparison')
    print(__import__('json').dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
