"""Actual tiny CPU cap-only branch; fixtures are synthetic and never GPU evidence."""
import copy
import hashlib
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('precision_pair_test', ROOT / 'tools/run_review_precision_pair.py')
r = importlib.util.module_from_spec(spec); spec.loader.exec_module(r)


class PrecisionPairTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tools.tests.test_run_review_silver_pair import SilverPairRunnerTest
        cls.fixture = SilverPairRunnerTest; cls.fixture.setUpClass()
        cls.root = cls.fixture.root; cls.source = cls.root / 'completed-v2'
        r.v2.prepare_run(ROOT, cls.fixture.reference, cls.fixture.prior, cls.fixture.encoder, cls.fixture.release,
            cls.source, device='cpu', epochs=1, batch_size=2, leaf_chunk_size=16, pair_batch_size=8)
        r.v2.execute_stage(cls.source, 'smoke'); r.v2.execute_stage(cls.source, 'silver'); r.v2.execute_stage(cls.source, 'human')

    @classmethod
    def tearDownClass(cls):
        cls.fixture.tearDownClass()

    def setUp(self):
        self.case = Path(tempfile.mkdtemp(dir=self.root)); self.run = self.case / 'precision'

    def snapshot(self):
        roots = (self.source, self.fixture.reference, self.fixture.base, self.fixture.prior,
                 self.fixture.encoder, self.fixture.release)
        result = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for root in roots for p in root.rglob('*') if p.is_file()}
        for file in ('run_review_silver_pair.py', 'run_review_label_pair.py', 'review_label_pair_model.py', 'run_review_r3.py'):
            p = ROOT / 'tools' / file; result[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
        return result

    def test_actual_cap_only_smoke_train_compare_preserves_source_rng_and_saved_scores(self):
        import numpy as np
        import torch
        from safetensors.torch import load_file
        from transformers import AutoTokenizer
        before = self.snapshot(); starts = []; builder = r._new_model
        source_weights = load_file(str(self.source / 'silver/model.safetensors'), device='cpu')
        def tracked(config, source):
            model, tokenizer, optimizer, origin = builder(config, source)
            self.assertTrue(all(torch.equal(value.cpu(), source_weights[name]) for name, value in model.state_dict().items()))
            starts.append((r.v2._head_hash(model), len(optimizer.state)))
            return model, tokenizer, optimizer, origin
        original_open = Path.open
        def guarded(path, *args, **kwargs):
            if path.name in ('test.jsonl', 'source-inventory.jsonl'):
                raise AssertionError('NO_FINAL_TEST_OR_INVENTORY_OPEN')
            return original_open(path, *args, **kwargs)
        with patch.object(Path, 'open', guarded), patch.object(r, '_new_model', tracked):
            self.assertFalse(r.prepare_run(self.source, self.run)['silver_retraining_executed'])
            config, source, metadata, rows, descriptions = r.check_run(self.run)
            expected = copy.deepcopy(source['settings']); expected['positive_weight_cap'] = 5.
            self.assertEqual(config['settings'], expected)
            self.assertEqual(r.d.read(self.run / 'inputs/descriptions.json'), r.d.read(self.source / 'inputs/descriptions.json'))
            r.execute_stage(self.run, 'smoke'); r.execute_stage(self.run, 'check', require_smoke=True)
            smoke = r.d.read(self.run / 'smoke/report.json')
            self.assertTrue(smoke['longest_train_review_included']); self.assertTrue(smoke['finite_loss_and_gradients'])
            self.assertFalse(smoke['smoke_weights_saved']); self.assertFalse(smoke['validation_inference_performed'])
            self.assertEqual(r.execute_stage(self.run, 'train')['positive_weight_cap'], 5.)
            report = r.d.read(self.run / 'model/report.json'); parent = r.d.read(self.source / 'model/report.json')
            self.assertEqual(report['constants'], parent['constants'])
            self.assertEqual(report['phase_training_support'], parent['phase_training_support'])
            self.assertEqual(report['initialization']['starting_head_sha256'], r.d.read(self.source / 'silver/report.json')['ending_head_sha256'])
            self.assertEqual(report['initialization']['optimizer_state_entries_at_phase_start'], 0)
            self.assertEqual(report['optimization_profile']['positive_weight_cap'], 5.)
            self.assertFalse((self.run / 'silver').exists()); self.assertFalse(report['source_weighting_experiment'])
            self.assertEqual(report['threshold_candidates'], parent['threshold_candidates'])
            # Four gold fixture rows have ratios <=3: cap is inactive, so a cap-only
            # implementation must reproduce the same seeded first-epoch weights.
            candidate = load_file(str(self.run / 'model/model.safetensors'), device='cpu')
            parent_weights = load_file(str(self.source / 'model/model.safetensors'), device='cpu')
            self.assertTrue(all(torch.equal(value, parent_weights[name]) for name, value in candidate.items()))
            _, _, _, pair = r.p1._runtime(ROOT)
            model = pair.PairClassifier(self.run / 'model/encoder_config', pretrained=False); model.load_state_dict(candidate, strict=True)
            tokenizer = AutoTokenizer.from_pretrained(self.run / 'model/tokenizer', local_files_only=True)
            scores = pair.score(model, tokenizer, [row['text'] for row in rows['validation']], descriptions, metadata['labels'],
                batch_size=config['settings']['batch_size'], constants=report['constants'], **r.v2._stage_kwargs(config['settings']))
            with np.load(self.run / 'model/validation_scores.npz', allow_pickle=False) as saved:
                np.testing.assert_array_equal(scores, saved['scores']); np.testing.assert_array_equal(saved['labels'], metadata['labels'])
            def compare_guard(path, *args, **kwargs):
                if path.suffix in ('.safetensors', '.bin'):
                    raise AssertionError('CACHED_COMPARE_MUST_NOT_OPEN_WEIGHTS')
                return guarded(path, *args, **kwargs)
            with patch.object(Path, 'open', compare_guard):
                compared = r.execute_stage(self.run, 'compare')
                from tools.diagnose_review_precision import diagnose
                diagnosis = diagnose(self.source, candidate_run=self.run, reference_run=self.fixture.reference,
                    v1_run=self.fixture.prior, output_dir=self.case / 'diagnostic')
                self.assertEqual(diagnosis['models']['candidate']['positive_weight_cap'], 5.)
                self.assertFalse(diagnosis['scope']['model_weight_files_read'])
                self.assertFalse(diagnosis['scope']['threshold_selection_performed'])
            self.assertFalse(compared['model_weight_files_read']); self.assertFalse(compared['inference_performed'])
            self.assertFalse(compared['service_precision_selection_performed'])
        self.assertEqual(starts[0], starts[1]); self.assertEqual(starts[0][1], 0)
        self.assertEqual(before, self.snapshot())

    def test_cap_five_is_human_positive_weight_clipping_not_source_mixture(self):
        import numpy as np
        from ml.reviews.optimization import positive_weights
        truth = np.zeros((20, 3)); truth[0, 0] = 1; truth[:, 2] = 1
        self.assertEqual(positive_weights(truth, cap=50.).tolist(), [19., 1., 1.])
        self.assertEqual(positive_weights(truth, cap=r.CAP).tolist(), [5., 1., 1.])
        with self.assertRaisesRegex(ValueError, 'ONLY_PREDECLARED_HUMAN_CAP5'):
            r.prepare_run(self.source, self.run, positive_weight_cap=10)
        self.assertFalse(self.run.exists())

    def test_smoke_required_no_overwrite_and_unknown_stages_rejected(self):
        r.prepare_run(self.source, self.run)
        with self.assertRaisesRegex(ValueError, 'SEALED_PRECISION_SMOKE_REQUIRED'):
            r.execute_stage(self.run, 'train')
        self.assertFalse((self.run / 'model').exists())
        with self.assertRaises(FileExistsError):
            r.execute_stage(self.run, 'train')
        with self.assertRaises(FileExistsError):
            r.prepare_run(self.source, self.run)
        with self.assertRaisesRegex(ValueError, 'UNSUPPORTED_PRECISION_STAGE'):
            r.execute_stage(self.run, 'silver')
        self.assertEqual(r.d.read(self.run / 'status.json')['status'], 'FAILED')

    def test_sha_tamper_blocked_before_model_or_source_writes(self):
        r.prepare_run(self.source, self.run); original = self.snapshot()
        config = r.d.read(self.run / 'run.json'); config['settings']['positive_weight_cap'] = 50
        r._write(self.run / 'run.json', config)
        with self.assertRaisesRegex(ValueError, 'FROZEN_PRECISION_RUN'):
            r.execute_stage(self.run, 'smoke')
        self.assertEqual(original, self.snapshot()); self.assertFalse((self.run / 'smoke').exists())
        innocent = self.case / 'unowned'; innocent.mkdir(); r._write(innocent / 'run.json', {'schema': 'not-owned'})
        with self.assertRaises(ValueError):
            r.execute_stage(innocent, 'check')
        self.assertFalse((innocent / 'status.json').exists())
        resealed = self.case / 'resealed'; r.prepare_run(self.source, resealed)
        value = r.d.read(resealed / 'run.json'); value['optimization_profile']['positive_weight_cap'] = 50.
        r._write(resealed / 'run.json', value)
        r._write(resealed / 'RUN_SHA256.json', {'run_json_sha256': r.v2._hash(resealed / 'run.json')})
        with self.assertRaisesRegex(ValueError, 'EFFECTIVE_POLICY'):
            r.execute_stage(resealed, 'check')

    def test_source_cached_scores_are_verified_and_source_output_overlap_rejected(self):
        with self.assertRaises(ValueError):
            r.prepare_run(self.source, self.source / 'nested')
        # Work on a private copy of the completed model only; the real source stays unchanged.
        copied = self.case / 'copied-model'; shutil.copytree(self.source / 'model', copied)
        (copied / 'validation_scores.npz').write_bytes(b'tampered npz')
        _, metadata, rows, _, report, _ = r._source_state(self.source)
        with self.assertRaisesRegex(ValueError, 'ARTIFACT_HASH_MISMATCH'):
            r._checked_scores(copied, metadata, rows['validation'], report)

    def test_flat_zip_layout_prepare_and_check_without_tools_namespace(self):
        flat = self.case / 'flat'; flat.mkdir()
        for file in ('run_review_precision_pair.py', 'run_review_silver_pair.py', 'run_review_label_pair.py',
                     'review_label_pair_model.py', 'diagnose_review_validation.py'):
            shutil.copyfile(ROOT / 'tools' / file, flat / file)
        out = self.root / ('flat-precision-' + self.case.name)
        environment = {'PATH': __import__('os').environ['PATH'], 'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1',
                       'OMP_NUM_THREADS': '1', 'OPENBLAS_NUM_THREADS': '1'}
        result = subprocess.run([sys.executable, str(flat / 'run_review_precision_pair.py'), '--stage', 'prepare',
            '--source-run', str(self.source), '--out', str(out)], cwd=self.case, env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr); self.assertIn('PREPARED', result.stdout)
        checked = subprocess.run([sys.executable, str(flat / 'run_review_precision_pair.py'), '--stage', 'check', '--out', str(out)],
            cwd=self.case, env=environment, capture_output=True, text=True)
        self.assertEqual(checked.returncode, 0, checked.stderr); self.assertIn('INPUTS_VERIFIED', checked.stdout)


if __name__ == '__main__':
    unittest.main()
