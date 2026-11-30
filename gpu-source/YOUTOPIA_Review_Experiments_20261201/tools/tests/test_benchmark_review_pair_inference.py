"""Real tiny saved-checkpoint inference, training exclusion and test-read guards."""
import fcntl
import hashlib
import importlib.util
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('saved_pair_inference_probe', ROOT / 'tools/benchmark_review_pair_inference.py')
p = importlib.util.module_from_spec(spec); spec.loader.exec_module(p)
spec = importlib.util.spec_from_file_location('probe_synthetic_inputs', ROOT / 'tools/tests/test_run_review_silver_pair.py')
fixture = importlib.util.module_from_spec(spec); spec.loader.exec_module(fixture)


class PairInferenceBenchmarkTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = fixture.SilverPairRunnerTest
        cls.fixture.setUpClass()
        cls.work = cls.fixture.root
        cls.v2 = cls.work / 'inference-probe-v2'
        fixture.r.prepare_run(ROOT, cls.fixture.reference, cls.fixture.prior,
            cls.fixture.encoder, cls.fixture.release, cls.v2, device='cpu', epochs=1,
            batch_size=2, leaf_chunk_size=16, pair_batch_size=8)
        for stage in ('smoke', 'silver', 'human'):
            fixture.r.execute_stage(cls.v2, stage)

    @classmethod
    def tearDownClass(cls):
        cls.fixture.tearDownClass()

    def setUp(self):
        self.case = Path(tempfile.mkdtemp(dir=self.work))
        self.out = self.case / 'measurement'
        self.lock = self.case / 'training.lock'

    def run_probe(self, model=None, **options):
        return p.benchmark(ROOT, self.fixture.reference, model or self.v2 / 'model', self.out,
            self.lock, device='cpu', threads=1, batch_size=2, leaf_chunk_size=16, pair_batch_size=8, **options)

    def snapshot(self):
        return {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
                for root in (self.fixture.reference, self.fixture.prior, self.v2)
                for path in root.rglob('*') if path.is_file()}

    def test_v2_cpu_saved_checkpoint_timing_matches_scores_and_preserves_inputs(self):
        before = self.snapshot(); original = Path.open
        def guarded(path, *args, **kwargs):
            if path.name in ('test.jsonl', 'source-inventory.jsonl', 'reviews_001_1000.jsonl'):
                raise AssertionError('FORBIDDEN_GOLD_READ')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'open', guarded):
            result = self.run_probe()
        self.assertEqual(result['status'], 'MEASURED')
        self.assertEqual(result['reviews'], 4)
        self.assertEqual(result['device'], 'cpu')
        self.assertEqual(result['threads'], 1)
        self.assertGreater(result['validation_wall_seconds'], 0)
        self.assertGreater(result['reviews_per_second'], 0)
        self.assertGreater(result['body_tokenization_seconds'], 0)
        self.assertGreater(result['process_peak_rss_bytes'], 0)
        self.assertTrue(result['validation_scores_match_saved'])
        self.assertEqual(result['decision_difference_reviews'], 0)
        self.assertEqual(len(result['validation']['per_label']), 146)
        self.assertIsNone(result['actual_cost']); self.assertIsNone(result['local_unit_cost'])
        self.assertFalse(result['final_test_opened']); self.assertFalse(result['training_performed'])
        self.assertEqual(before, self.snapshot())
        self.assertTrue((self.out / 'READY.json').is_file())

    def test_v1_checkpoint_and_training_constant_policy_are_supported(self):
        result = self.run_probe(self.fixture.prior / 'model')
        self.assertEqual(result['model_schema'], 'review-label-description-pair-model-v1')
        self.assertTrue(result['validation_scores_match_saved'])
        self.assertEqual(result['decision_difference_reviews'], 0)

    def test_active_training_lock_blocks_without_creating_output(self):
        with self.lock.open('a+') as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(ValueError, 'TRAINING_ACTIVE'):
                self.run_probe()
        self.assertFalse(self.out.exists())

    def test_real_runs_require_the_pinned_dataset_identity(self):
        reference = self.case / 'wrong-reference'
        shutil.copytree(self.fixture.reference, reference)
        ready = p.d.read(reference / 'dataset/READY.json')
        ready['metadata']['synthetic'] = False
        p.write(reference / 'dataset/READY.json', ready)
        with self.assertRaisesRegex(ValueError, 'PINNED_FROZEN_R3_DATASET'):
            p.benchmark(ROOT, reference, self.v2 / 'model', self.out, self.lock)
        self.assertFalse(self.out.exists())

    def test_rejects_existing_and_nested_outputs_and_invalid_settings(self):
        self.out.mkdir()
        with self.assertRaisesRegex(ValueError, 'NEW_PRIVATE_OUTPUT'):
            self.run_probe()
        with self.assertRaisesRegex(ValueError, 'NEW_PRIVATE_OUTPUT'):
            p.benchmark(ROOT, self.fixture.reference, self.v2 / 'model',
                        self.v2 / 'model/nested', self.lock)
        with self.assertRaisesRegex(ValueError, 'INVALID_INFERENCE_SETTINGS'):
            p.benchmark(ROOT, self.fixture.reference, self.v2 / 'model',
                        self.case / 'invalid', self.lock, threads=0)


if __name__ == '__main__':
    unittest.main()
