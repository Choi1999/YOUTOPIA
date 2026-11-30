import copy
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from ml.reviews.common import digest, file_hash, fingerprint, read, rows, seal, write, write_rows
from ml.reviews.contract import labels
from ml.reviews.dataset import load
from ml.reviews.models import fit, predict, review_logits
from ml.reviews.r3 import import_export, local_contract, window_policy
from ml.reviews.tests.fixtures import tiny_base


def fixture(root):
    """An explicit synthetic reviewed export; no real reviews or approval claims."""
    bundle = root / 'bundle'
    for directory in ('dataset', 'inputs', 'contract', 'merged'):
        (bundle / directory).mkdir(parents=True, exist_ok=True)
    for name, (source, _) in local_contract().items():
        shutil.copyfile(source, bundle / 'contract' / name)
    source_labels = [s.replace('::긍정', '::POSITIVE').replace('::부정', '::NEGATIVE') for s in labels()]
    schema = {'labels': source_labels, 'label_to_id': {s: i for i, s in enumerate(source_labels)},
              'id_to_label': {str(i): s for i, s in enumerate(source_labels)},
              'taxonomy_sha256': file_hash(bundle / 'contract/taxonomy.json')}
    write(bundle / 'dataset/label_schema.json', schema)
    inventory = []
    counts = {}; hashes = {}
    for i, split in enumerate(('train', 'validation', 'test')):
        records = []
        for j in range(4):
            text = ('음악 ' * 90 + '좋다' if i == j == 0 else '음악 좋다 ' + 'abcdefghijkl'[i * 4 + j])
            target = ['SOUND.MUSIC_BGM::POSITIVE'] if j % 2 == 0 else []
            key = f'fixture-game-{i}:fixture-review-{j}'
            record = {'key': key, 'appid': f'fixture-game-{i}', 'review_id': f'fixture-review-{j}',
                      'display_number': i * 4 + j + 1, 'text': text, 'text_sha256': digest(text),
                      'labels': target, 'analysis_status': 'ANALYZABLE' if target else 'NO_CONCRETE_EVALUATION'}
            records.append(record)
            inventory.append({**record, 'raw_text': text, 'annotations':
                              [{'leaf_id': 'SOUND.MUSIC_BGM', 'polarity': 'POSITIVE',
                                'evidence': {'text': '음악', 'start': 0, 'end': 2}}] if target else [],
                              'held_annotations': [], 'resolution': {'user_action_required': False},
                              'learning_eligible': True, 'split': split})
        write_rows(bundle / f'dataset/{split}.jsonl', records)
        write_rows(bundle / f'inputs/{split}.jsonl', [{'key': r['key'], 'text': r['text']} for r in records])
        counts[split] = {'reviews': len(records)}
        hashes[split] = file_hash(bundle / f'dataset/{split}.jsonl')
    write_rows(bundle / 'merged/reviews_001_1000.jsonl', inventory)
    write(bundle / 'dataset/manifest.json', {'format_version': 3, 'readiness_status': 'READY_FOR_TRAINING',
          'review_process_status': 'USER_REVIEWED_AND_EXISTING_RULES_RECONCILED', 'seed': 42, 'demo_only': True,
          'split_group': 'appid', 'counts': counts, 'files_sha256': hashes,
          'label_schema_sha256': file_hash(bundle / 'dataset/label_schema.json'),
          'source_inventory_sha256': file_hash(bundle / 'merged/reviews_001_1000.jsonl')})
    write(bundle / 'contract/training_export_r3.json', {'input_policy': {'model_fields': ['text'],
          'include_steam_recommendation': False, 'include_annotation_or_exclusion_reason': False},
          'splits_frozen': True, 'new_user_decisions_required': [], 'included_reviews': 12,
          'accepted_hold_exclusions': [], 'metadata_assisted_exclusions': []})
    write(bundle / 'CURRENT.json', {'schema': 'youtopia_training_checkpoint_v3', 'ready_for_training': True,
          'new_user_decisions_required': [], 'records': 'merged/reviews_001_1000.jsonl'})
    refresh_manifest(bundle)
    return bundle


def refresh_manifest(bundle):
    write(bundle / 'manifest.json', {'files': [{'path': str(p.relative_to(bundle)), 'bytes': p.stat().st_size,
          'sha256': file_hash(p)} for p in sorted(bundle.rglob('*')) if p.is_file() and p != bundle / 'manifest.json']})


class R3Test(unittest.TestCase):
    def setUp(self):
        import torch
        torch.set_num_threads(1)
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.base = tiny_base(self.root / 'base'); self.bundle = fixture(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def prepare(self, name='dataset'):
        return import_export(self.bundle, self.base, self.root / name, max_tokens=32, overlap=4)

    def test_frozen_split_and_no_aspect_preserved_with_explicit_same_index_translation(self):
        report = self.prepare()
        self.assertEqual(report['split_counts'], {'train': 4, 'validation': 4, 'test': 4})
        self.assertGreater(report['max_review_tokens'], 32)
        self.assertEqual(report['new_human_approvals'], 0)
        train, metadata = load(self.root / 'dataset', 'train')
        self.assertEqual(sum(not r['labels'] for r in train), 2)
        self.assertEqual(metadata['labels'], labels())
        self.assertEqual(file_hash(self.root / 'dataset/source-inventory.jsonl'),
                         file_hash(self.bundle / 'merged/reviews_001_1000.jsonl'))

    def test_tampered_bytes_fail_before_creating_output(self):
        with (self.bundle / 'dataset/train.jsonl').open('a') as stream:
            stream.write('\n')
        with self.assertRaisesRegex(ValueError, 'CHECKSUM'):
            self.prepare()
        self.assertFalse((self.root / 'dataset').exists())

    def test_self_consistent_package_cannot_import_a_held_review_as_all_zero(self):
        from ml.reviews.common import rows
        path = self.bundle / 'merged/reviews_001_1000.jsonl'
        inventory = rows(path); inventory[1]['held_annotations'] = [{'state': 'HOLD',
                                  'evidence': {'text': '음악', 'start': 0, 'end': 2}}]
        write_rows(path, inventory)
        manifest = read(self.bundle / 'dataset/manifest.json'); manifest['source_inventory_sha256'] = file_hash(path)
        write(self.bundle / 'dataset/manifest.json', manifest); refresh_manifest(self.bundle)
        with self.assertRaisesRegex(ValueError, 'R3_REVIEW_TARGET_OR_INPUT'):
            self.prepare()

    def test_rehashed_package_still_rejects_wrong_evidence_offsets(self):
        from ml.reviews.common import rows
        path = self.bundle / 'merged/reviews_001_1000.jsonl'
        inventory = rows(path); inventory[0]['annotations'][0]['evidence']['end'] = 1
        write_rows(path, inventory)
        manifest = read(self.bundle / 'dataset/manifest.json'); manifest['source_inventory_sha256'] = file_hash(path)
        write(self.bundle / 'dataset/manifest.json', manifest); refresh_manifest(self.bundle)
        with self.assertRaisesRegex(ValueError, 'R3_EVIDENCE_OFFSETS_MISMATCH'):
            self.prepare()

    def test_windows_cover_tail_and_loss_has_one_row_per_review_with_gradients(self):
        import torch
        from transformers import AutoTokenizer
        tokenizer = AutoTokenizer.from_pretrained(self.base, local_files_only=True)
        class TailModel(torch.nn.Module):
            def __init__(self):
                super().__init__(); self.scale = torch.nn.Parameter(torch.ones(()))
            def forward(self, inputs):
                token = tokenizer.convert_tokens_to_ids('좋다')
                signal = (inputs['input_ids'] == token).any(dim=1).float() * self.scale
                return torch.stack([signal, -signal], dim=1)
        model = TailModel()
        result = review_logits(model, tokenizer, ['음악 ' * 90 + '좋다', '음악 음악'], 32, 'cpu', window_policy(32, 4))
        self.assertEqual(tuple(result.shape), (2, 2))
        self.assertEqual(result[0, 0].item(), 1.)
        self.assertEqual(result[1, 0].item(), 0.)
        torch.nn.BCEWithLogitsLoss()(result, torch.ones_like(result)).backward()
        self.assertTrue(torch.isfinite(model.scale.grad))

    def test_all_four_trainers_save_and_reload_long_review_without_truncation(self):
        self.prepare()
        for kind in ('tfidf', 'textcnn', 'frozen', 'full'):
            artifact = self.root / kind
            result = fit(self.root / 'dataset', self.base, artifact, kind, epochs=1, batch_size=2)
            scores, report = predict(artifact, ['음악 ' * 90 + '좋다'])
            self.assertEqual(scores.shape, (1, len(labels())))
            self.assertTrue(np.isfinite(scores).all())
            self.assertEqual(report['dataset']['window_policy']['loss_unit'], 'complete_review')
            self.assertFalse(result['test_used_for_selection'])
            validation, _ = load(self.root / 'dataset', 'validation')
            saved = rows(artifact / 'validation_predictions.jsonl')
            rescored, _ = predict(artifact, [row['text'] for row in validation])
            from ml.reviews.models import decode
            decoded = decode(rescored, report['threshold'], labels())
            self.assertEqual([row['key'] for row in saved], [row['key'] for row in validation])
            self.assertEqual([row['predicted'] for row in saved],
                             [[label for label, value in zip(labels(), vector) if value] for vector in decoded])
            self.assertEqual(rows(artifact / 'validation_errors.jsonl'),
                             [row for row in saved if set(row['gold']) != set(row['predicted'])])

    def test_r3_readiness_does_not_read_final_rows_or_require_legacy_pilot_registry(self):
        self.prepare()
        from ml.reviews.readiness import inspect
        with patch('ml.reviews.dataset.load', wraps=load) as loader:
            result = inspect(dataset=self.root / 'dataset', base=self.base)
        self.assertEqual([c.args[1] for c in loader.call_args_list], ['train', 'validation'])
        self.assertFalse(result['facts']['final_test_rows_read'])
        self.assertNotIn('pilot_registry', [c['name'] for c in result['checks']])
        self.assertEqual(result['status'], 'BLOCKED')  # synthetic assets cannot establish real readiness

    def test_r3_selection_final_comparison_and_batch_summary_share_policy(self):
        self.prepare()
        from ml.reviews.experiment import train, final_test, batch_predict
        from ml.reviews.comparison import combine
        from ml.reviews.summarize import summarize
        from ml.reviews.benchmark import prepare, CONDITIONS
        experiment = self.root / 'experiment'
        selection = train(self.root / 'dataset', self.base, experiment, epochs=1, batch_size=2)
        result = final_test(self.root / 'dataset', experiment, self.root / 'final')
        self.assertEqual(result['models_evaluated'], 4)
        combine(self.root / 'final', self.root / 'comparison')
        api_plan = self.root / 'api-plan'
        plan = prepare(self.root / 'dataset', {'schema': 'review-api-benchmark-config-v1',
                       'models': {'openai': 'mock-openai', 'gemini': 'mock-gemini'},
                       'conditions': list(CONDITIONS), 'max_output_tokens': 2048, 'timeout_seconds': 5}, api_plan)
        self.assertEqual(plan['maximum_ready_http_attempts'], 16)
        for condition in read(api_plan / 'plan.json')['conditions']:
            self.assertIn('교육 효과', condition['instructions'])
        source = self.root / 'source.jsonl'
        text = '음악 ' * 90 + '좋다'
        write_rows(source, [{'key': 'fixture:review', 'appid': 'fixture', 'review_id': 'review',
                            'text': text, 'text_sha256': digest(text),
                            'snapshot_id': 'fixture-snapshot', 'source_revision': 'fixture-revision'}])
        batch_predict(source, experiment / selection['selected_path'], self.root / 'predictions')
        summarize(self.root / 'predictions', self.root / 'summary')
        with self.assertRaises(FileExistsError):
            final_test(self.root / 'dataset', experiment, self.root / 'repeat-final')

    def test_staged_runner_preserves_settings_and_refuses_repeated_final(self):
        import os
        import subprocess
        import sys
        repository = Path(__file__).resolve().parents[3]
        runner = repository / 'tools/run_review_r3.py'
        out = self.root / 'staged'
        def run(stage, *options):
            return subprocess.run([sys.executable, '-B', str(runner), '--stage', stage, '--out', str(out), *options],
                                  cwd=repository, capture_output=True, text=True,
                                  env={**os.environ, 'OMP_NUM_THREADS': '1', 'MKL_NUM_THREADS': '1'}, timeout=40)
        result = run('prepare', '--bundle', str(self.bundle), '--base', str(self.base), '--kinds', 'full')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('requires the frozen-encoder baseline', result.stderr)
        self.assertFalse(out.exists())
        result = run('prepare', '--bundle', str(self.bundle), '--base', str(self.base), '--device', 'cpu',
                     '--kinds', 'tfidf', 'frozen', 'full', '--epochs', '1', '--batch-size', '2',
                     '--max-tokens', '32', '--overlap', '4')
        self.assertEqual(result.returncode, 0, result.stderr)
        from ml.reviews.optimization import R3_OPTIMIZATION
        self.assertEqual(read(out / 'run.json')['schema'], 'review-r3-local-run-v3')
        self.assertEqual(read(out / 'run.json')['optimization_profile'], R3_OPTIMIZATION)
        self.assertNotEqual(run('train', '--epochs', '2').returncode, 0)
        result = run('train')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('BASELINE_REQUIRED', result.stderr)
        self.assertFalse((out / 'experiment').exists())
        self.assertNotEqual(run('evaluate').returncode, 0)
        result = run('baseline')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((out / 'experiment').exists())
        self.assertFalse((out / 'baseline/full-42').exists())
        self.assertFalse((out / 'baseline.FINAL_TEST_CLAIM.json').exists())
        selection = read(out / 'baseline/selection.json')
        originals = {item['path']: file_hash(out / 'baseline' / item['path'] / 'READY.json')
                     for item in selection['experiments']}
        self.assertEqual(set(originals), {'tfidf-42', 'frozen-42'})
        for stage in ('train', 'evaluate', 'compare'):
            result = run(stage)
            self.assertEqual(result.returncode, 0, result.stderr)
        combined = read(out / 'experiment/selection.json')
        self.assertFalse(combined['baseline_lineage']['weights_transferred_to_full'])
        for model, original in originals.items():
            self.assertEqual(file_hash(out / 'experiment' / model / 'READY.json'), original)
            self.assertEqual(file_hash(out / 'baseline' / model / 'READY.json'), original)
        self.assertNotEqual(run('evaluate').returncode, 0)

    def test_baseline_continuation_trains_only_full_from_base_without_opening_test(self):
        self.prepare()
        from ml.reviews.experiment import train
        baseline = self.root / 'baseline'
        train(self.root / 'dataset', self.base, baseline, kinds=('frozen',), epochs=1, batch_size=2)
        with patch('ml.reviews.experiment.fit', wraps=fit) as trainer, \
                patch('ml.reviews.dataset.load', wraps=load) as loader:
            result = train(self.root / 'dataset', self.base, self.root / 'continued',
                           kinds=('frozen', 'full'), epochs=1, batch_size=2, baseline=baseline)
        self.assertEqual(trainer.call_count, 1)
        self.assertEqual(trainer.call_args.args[1], self.base)
        self.assertEqual(trainer.call_args.args[3], 'full')
        self.assertTrue(all(call.args[1] != 'test' for call in loader.call_args_list))
        self.assertEqual(len(result['experiments']), 2)
        self.assertFalse(result['baseline_lineage']['test_used'])

    def test_baseline_continuation_rejects_changed_settings_and_prior_test_claim(self):
        self.prepare()
        from ml.reviews.experiment import train
        baseline = self.root / 'baseline'
        train(self.root / 'dataset', self.base, baseline, kinds=('frozen',), epochs=1, batch_size=2)
        for options in ({'batch_size': 3}, {'epochs': 2}, {'seeds': [43]}, {'kinds': ('tfidf', 'full')}):
            config = {'kinds': ('frozen', 'full'), 'epochs': 1, 'batch_size': 2, **options}
            with self.subTest(options=options), self.assertRaises(ValueError):
                train(self.root / 'dataset', self.base, self.root / 'blocked', baseline=baseline, **config)
            self.assertFalse((self.root / 'blocked').exists())
        report_path = baseline / 'frozen-42/report.json'
        original = report_path.read_bytes()
        report_path.write_bytes(original + b' ')
        with self.assertRaisesRegex(ValueError, 'HASH_MISMATCH'):
            train(self.root / 'dataset', self.base, self.root / 'blocked',
                  kinds=('frozen', 'full'), epochs=1, batch_size=2, baseline=baseline)
        report_path.write_bytes(original)
        write(self.root / 'baseline.FINAL_TEST_CLAIM.json', {'status': 'claimed'})
        with self.assertRaisesRegex(ValueError, 'ALREADY_OPENED_FINAL_TEST'):
            train(self.root / 'dataset', self.base, self.root / 'blocked',
                  kinds=('frozen', 'full'), epochs=1, batch_size=2, baseline=baseline)
        self.assertFalse((self.root / 'blocked').exists())


if __name__ == '__main__':
    unittest.main()
