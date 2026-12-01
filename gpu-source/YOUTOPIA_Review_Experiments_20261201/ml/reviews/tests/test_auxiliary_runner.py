"""Transfer-stage boundaries and unchanged reference experiments, using tiny real models."""
import shutil
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ml.reviews.common import file_hash, read, seal, write
from ml.reviews.optimization import R3_OPTIMIZATION
from ml.reviews.r3 import import_export
from ml.reviews.tests.fixtures import tiny_base
from ml.reviews.tests.test_r3 import fixture
from tools.run_review_auxiliary import check_run, execute_stage, prepare_run


class AuxiliaryRunnerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import torch
        torch.set_num_threads(1)
        cls.net_guard = patch.object(socket.socket, 'connect', side_effect=AssertionError('NETWORK_FORBIDDEN'))
        cls.net_guard.start()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.base = tiny_base(cls.root / 'base')
        bundle = fixture(cls.root)
        cls.reference = cls.root / 'reference'
        cls.reference.mkdir()
        import_export(bundle, cls.base, cls.reference / 'dataset', max_tokens=32, overlap=4)
        config = {'schema': 'review-r3-local-run-v3', 'optimization_profile': R3_OPTIMIZATION,
                  'base': str(cls.base), 'device': 'cpu', 'epochs': 1, 'batch_size': 2,
                  'max_tokens': 32, 'overlap': 4, 'seeds': [42], 'kinds': ['frozen', 'full'],
                  'code_sha256': 'archived-reference-code-identity'}
        write(cls.reference / 'run.json', config)
        from ml.reviews.experiment import train
        train(cls.reference / 'dataset', cls.base, cls.reference / 'experiment',
              seeds=(42,), epochs=1, batch_size=2, device='cpu', kinds=('frozen', 'full'))
        cls.source = cls.root / 'source'
        nested = cls.source / 'klue_benchmark/klue-nli-v1.1'
        nested.mkdir(parents=True)
        (cls.source / 'README.md').write_text('Synthetic dataset, tests only.\n')
        write(cls.source / 'synthetic-source.json',
              {'schema': 'review-auxiliary-synthetic-source-v1', 'synthetic': True, 'task': 'nli'})
        for split, prefix in (('train', 'x'), ('dev', 'z')):
            examples = [{'guid': f'{split}-{i}', 'premise': prefix + c + 'alph',
                         'hypothesis': 'hyp' + c,
                         'gold_label': ('entailment', 'neutral', 'contradiction')[i % 3]}
                        for i, c in enumerate('abcdefghijkl')]
            write(nested / f'klue-nli-v1.1_{split}.json', examples)

    @classmethod
    def tearDownClass(cls):
        cls.net_guard.stop()
        cls.tmp.cleanup()

    def setUp(self):
        self.case = Path(tempfile.mkdtemp(dir=self.root))

    def prepare(self):
        self.run = self.case / 'run'
        return prepare_run(self.reference, self.source, self.run, auxiliary_batch_size=2)

    def test_real_stages_train_auxiliary_before_task_and_keep_original_reference(self):
        original = {str(p.relative_to(self.reference)): file_hash(p)
                    for p in self.reference.rglob('*') if p.is_file()}
        prepared = self.prepare()
        self.assertFalse(prepared['training_executed'])
        self.assertEqual(prepared['target_split_counts'], {'train': 4, 'validation': 4, 'test': 4})
        self.assertFalse((self.run / 'downstream').exists())
        checked = execute_stage(self.run, 'check')
        self.assertFalse(checked['final_test_inference_performed'])
        with self.assertRaises(FileNotFoundError):
            execute_stage(self.run, 'downstream')
        self.assertFalse((self.run / 'downstream').exists())
        trained = execute_stage(self.run, 'auxiliary')
        self.assertFalse(trained['target_task_training_started'])
        self.assertTrue((self.run / 'auxiliary/encoder/READY.json').is_file())
        self.assertFalse((self.run / 'downstream').exists())
        result = execute_stage(self.run, 'downstream')
        self.assertFalse(result['final_test_inference_performed'])
        report = read(self.run / 'downstream/report.json')
        self.assertEqual(report['encoder_initialization']['auxiliary_task'], 'nli')
        self.assertFalse(report['encoder_initialization']['auxiliary_head_transferred'])
        self.assertTrue(report['encoder_initialization']['new_task_head'])
        comparison = execute_stage(self.run, 'compare')
        self.assertTrue(comparison['synthetic'])
        self.assertFalse(comparison['final_test_inference_performed'])
        self.assertEqual(comparison['reference']['best_epoch'],
                         read(self.reference / 'experiment/full-42/report.json')['best_epoch'])
        self.assertFalse((self.reference / 'experiment.FINAL_TEST_CLAIM.json').exists())
        self.assertEqual(original, {str(p.relative_to(self.reference)): file_hash(p)
                                   for p in self.reference.rglob('*') if p.is_file()})
        with self.assertRaises(FileExistsError):
            execute_stage(self.run, 'compare')

    def test_overwrite_and_input_nesting_are_blocked(self):
        self.prepare()
        with self.assertRaises(FileExistsError):
            self.prepare()
        with self.assertRaisesRegex(ValueError, 'NEST_UNDER_INPUTS'):
            prepare_run(self.reference, self.source, self.reference / 'unexpected')
        self.assertFalse((self.reference / 'unexpected').exists())

    def test_configuration_change_blocks_before_training(self):
        self.prepare()
        config = read(self.run / 'run.json')
        config['auxiliary_settings']['epochs'] += 1
        write(self.run / 'run.json', config)
        with self.assertRaisesRegex(ValueError, 'CONFIG_CHANGED'):
            execute_stage(self.run, 'auxiliary')
        self.assertFalse((self.run / 'auxiliary').exists())

    def test_changed_reference_and_opened_final_test_are_rejected(self):
        reference = self.case / 'reference-copy'
        shutil.copytree(self.reference, reference)
        write(reference / 'experiment.FINAL_TEST_CLAIM.json', {'status': 'opened'})
        with self.assertRaisesRegex(ValueError, 'FINAL_TEST_ALREADY_OPENED'):
            prepare_run(reference, self.source, self.case / 'blocked')
        self.assertFalse((self.case / 'blocked').exists())
        (reference / 'experiment.FINAL_TEST_CLAIM.json').unlink()
        report_path = reference / 'experiment/full-42/report.json'
        report = read(report_path)
        report['epochs_requested'] = 2
        write(report_path, report)
        seal(report_path.parent, {'kind': 'full', 'synthetic': True})
        with self.assertRaisesRegex(ValueError, 'SETTINGS_OR_LINEAGE_CHANGED'):
            prepare_run(reference, self.source, self.case / 'settings-blocked')
        self.assertFalse((self.case / 'settings-blocked').exists())

    def test_no_final_evaluation_stage_and_auxiliary_failure_keeps_task_unstarted(self):
        self.prepare()
        with self.assertRaisesRegex(ValueError, 'UNSUPPORTED_AUXILIARY_STAGE'):
            execute_stage(self.run, 'evaluate')
        with patch('ml.reviews.auxiliary_training.train_auxiliary', side_effect=RuntimeError('training failed')):
            with self.assertRaisesRegex(RuntimeError, 'training failed'):
                execute_stage(self.run, 'auxiliary')
        self.assertFalse((self.run / 'downstream').exists())
        self.assertFalse((self.run / 'comparison').exists())


if __name__ == '__main__':
    unittest.main()
