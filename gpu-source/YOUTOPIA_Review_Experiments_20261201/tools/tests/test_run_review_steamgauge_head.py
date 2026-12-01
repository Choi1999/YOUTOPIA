"""Synthetic CPU checks; no model download, ONNX runtime, GPU or provider calls."""
import copy
import fcntl
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

SPEC = importlib.util.spec_from_file_location('steam_head_test', Path(__file__).resolve().parents[1] / 'run_review_steamgauge_head.py')
m = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(m)
TAXONOMY = Path(__file__).resolve().parents[2] / 'ml/reviews/taxonomy.json'


class Session:
    def __init__(self, wrong_dimension=False):
        self.calls = []; self.wrong_dimension = wrong_dimension

    def run(self, outputs, inputs):
        self.calls.append((outputs, {k: v.copy() for k, v in inputs.items()}))
        a = inputs['input_ids'][:, 0].astype(np.float32)
        result = np.stack([a, a * 2], axis=-1)
        if self.wrong_dimension and len(self.calls) > 1: result = np.concatenate([result, a[:, None]], axis=-1)
        return [result]


def fake_feature_reader(session=None):
    reader = m.FrozenFeatures.__new__(m.FrozenFeatures)
    reader.np = np; reader.session = session or Session(); reader.config = {'batch_size': 2}
    reader.pad_id = 1; reader.batches_executed = 0; reader.dimension = None
    reader.encode_review = lambda text: [{'ids': [v], 'mask': [1], 'claim_start': i, 'claim_end': i + 1}
                                        for i, v in enumerate((2, 4, 8))]
    return reader


class HeadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.mapping, _ = m.s.load_taxonomy(TAXONOMY)
        self.config = {'seed': 42, 'epochs': 2, 'batch_size': 2, 'learning_rate': .01,
                       'positive_weight_cap': 5.}

    def rows(self, count=6):
        a = 'SOUND.MUSIC_BGM::긍정'; b = 'TECHNICAL.CRASH::부정'
        # Select valid concrete second label without coupling to a leaf spelling.
        b = next(k for k in self.mapping if k.startswith('TECHNICAL.') and k.endswith('::부정'))
        return [{'key': str(i), 'text': 'synthetic body %d' % i, 'text_sha256': m.s.digest('synthetic body %d' % i),
                 'gold': [a] if i % 3 == 0 else ([b] if i % 3 == 1 else []), 'split': 'train'} for i in range(count)]

    def test_all_claim_vectors_are_pooled_once_per_review(self):
        reader = fake_feature_reader()
        feature, audit = reader.feature('synthetic')
        np.testing.assert_allclose(feature, [14 / 3, 28 / 3, 8, 16])
        self.assertEqual(audit['windows'], 3)
        self.assertEqual(reader.batches_executed, 2)
        self.assertTrue(all(call[0] == ['pooled'] for call in reader.session.calls))
        self.assertEqual([a['claim_start'] for a in audit['offsets']], [0, 1, 2])

    def test_feature_dimension_drift_is_blocked(self):
        reader = fake_feature_reader(Session(wrong_dimension=True))
        with self.assertRaisesRegex(ValueError, 'DIMENSION_CHANGED'): reader.feature('synthetic')

    def test_nonfinite_features_are_blocked(self):
        reader = fake_feature_reader()
        reader.session.run = lambda *a: [np.full((2, 2), np.nan)]
        with self.assertRaisesRegex(ValueError, 'SHAPE_OR_VALUES'): reader.feature('synthetic')

    def test_empty_feature_windows_are_not_no_aspect_success(self):
        reader = fake_feature_reader(); reader.encode_review = lambda text: []
        with self.assertRaisesRegex(ValueError, 'NO_COMPLETE'): reader.feature('synthetic')

    def test_normalizer_uses_only_supplied_training_features(self):
        train = np.array([[1., 2.], [3., 2.]], dtype=np.float32)
        mean, scale = m.normalization(train)
        np.testing.assert_array_equal(mean, [2., 2.]); np.testing.assert_array_equal(scale, [1., 1.])
        train_copy = train.copy(); m.normalization(train)
        np.testing.assert_array_equal(train, train_copy)
        with self.assertRaisesRegex(ValueError, 'FINITE'): m.normalization(np.array([[np.nan]]))

    def test_head_smoke_has_actual_cpu_gradients_but_no_saved_state(self):
        rows = self.rows(); features = np.arange(24, dtype=np.float32).reshape(6, 4)
        state, report = m.train_head(features, rows, None, None, self.mapping, self.config, smoke=True)
        self.assertIsNone(state); self.assertTrue(report['head_parameters_changed'])
        self.assertTrue(report['finite_gradients']); self.assertTrue(report['encoder_frozen'])
        self.assertEqual(report['optimizer_steps'], 3)
        self.assertEqual(report['optimizer_parameter_devices'], ['cpu'])
        self.assertEqual(report['validation_reviews_used_for_gradients'], 0)

    def test_training_has_one_target_row_per_complete_review_and_validation_no_gradients(self):
        rows = self.rows(); x = np.array([[1., 0.], [0., 1.], [-1., -1.]] * 2, dtype=np.float32)
        val = copy.deepcopy(rows[:3]); [r.update(split='validation') for r in val]
        state, report = m.train_head(x, rows, x[:3], val, self.mapping, self.config)
        self.assertEqual(report['optimizer_steps'], 6)
        self.assertEqual(report['validation_reviews_used_for_gradients'], 0)
        self.assertTrue(report['head_parameters_changed']); self.assertEqual(state['weights'].shape, (146, 2))
        self.assertEqual(sum(report['training_positive_counts']), 4)
        self.assertEqual(report['positive_weight_cap'], 5.)
        self.assertTrue(all(array.dtype != object for array in state.values()))
        self.assertIn(report['threshold'], m.THRESHOLDS)

    def test_unseen_train_labels_are_abstained_but_stay_in_gold_denominator(self):
        labels = list(self.mapping); unsupported = next(i for i, label in enumerate(labels) if label.startswith('CHARACTER.'))
        state = {'weights': np.zeros((146, 2)), 'bias': np.zeros(146), 'mean': np.zeros(2),
                 'scale': np.ones(2), 'exposure_mask': np.ones(146)}
        state['exposure_mask'][unsupported] = 0
        result = m.scores(np.zeros((1, 2)), state)
        self.assertEqual(result[0, unsupported], 0.)
        metric, _ = m.metrics([{'gold': [labels[unsupported]]}], result, .9, self.mapping)
        self.assertEqual(metric['parent_24']['fn'], 1)

    def test_same_parent_wrong_leaf_can_be_correct_under_relaxed_scoring(self):
        labels = list(self.mapping); gold = 'SOUND.MUSIC_BGM::긍정'; other = 'SOUND.VOICE_DUBBING::긍정'
        values = np.zeros((1, 146)); values[0, labels.index(other)] = .6
        metric, _ = m.metrics([{'gold': [gold]}], values, .5, self.mapping)
        self.assertEqual(metric['leaf_146']['tp'], 0); self.assertEqual(metric['parent_24']['tp'], 1)

    def test_mixed_polarity_and_no_aspect_are_preserved(self):
        labels = list(self.mapping); pos = 'SOUND.MUSIC_BGM::긍정'; neg = 'SOUND.MUSIC_BGM::부정'
        values = np.zeros((2, 146)); values[0, labels.index(pos)] = .8; values[0, labels.index(neg)] = .8
        metric, _ = m.metrics([{'gold': [pos, neg]}, {'gold': []}], values, .5, self.mapping)
        self.assertEqual(metric['parent_24']['tp'], 2)
        self.assertEqual(metric['parent_24']['no_aspect']['correct_reviews'], 1)

    def test_model_saving_is_numeric_npz_without_pickle(self):
        state = {'weights': np.eye(3, dtype=np.float32), 'bias': np.zeros(3, dtype=np.float32)}
        target = self.root / 'head.npz'
        with target.open('xb') as stream: np.savez_compressed(stream, **state)
        with np.load(target, allow_pickle=False) as data:
            self.assertEqual(set(data.files), {'weights', 'bias'})
            np.testing.assert_array_equal(data['weights'], np.eye(3))

    def test_seal_rejects_mutation_and_parent_traversal(self):
        folder = self.root / 'sealed'; folder.mkdir(); m.write(folder / 'report.json', {'result': 'synthetic'})
        m.seal(folder, m.MODEL_SCHEMA); m.verify(folder, m.MODEL_SCHEMA)
        (folder / 'report.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'SEALED_MEMBER_CHANGED'): m.verify(folder, m.MODEL_SCHEMA)
        (folder / 'READY.json').unlink()
        m.write(folder / 'READY.json', {'schema': m.MODEL_SCHEMA, 'files': {'../anything': 'a' * 64}})
        with self.assertRaisesRegex(ValueError, 'SEALED_MEMBER_CHANGED'): m.verify(folder, m.MODEL_SCHEMA)

    def test_smoke_gate_requires_actual_onnx_and_same_run(self):
        root = self.root / 'run'; root.mkdir(); m.write(root / 'run.json', {'synthetic_fixture': True})
        smoke = root / 'smoke'; smoke.mkdir()
        m.write(smoke / 'report.json', {'status': 'PASS', 'mocked_engine': True,
            'run_sha256': m.n.file_hash(root / 'run.json'), 'model_inference_executed': True,
            'head_probe': {'head_parameters_changed': True}})
        m.seal(smoke, m.SCHEMA)
        with self.assertRaisesRegex(ValueError, 'ACTUAL_SAME_RUN'): m._smoke_required(root)

    def test_private_stage_refuses_overwrite(self):
        m._start(self.root, 'model')
        with self.assertRaises(FileExistsError): m._start(self.root, 'model')

    def test_evaluation_uses_distinct_cpu_lock(self):
        lock = self.root / 'steamgauge-validation.lock'
        with lock.open('wb') as held:
            fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            with patch.object(m, 'check', return_value=({'lock': str(lock)}, [], [], {})), patch.object(m, '_evaluate_locked') as execution:
                with self.assertRaisesRegex(ValueError, 'LOCK_BUSY'): m.evaluate(self.root)
                execution.assert_not_called()


if __name__ == '__main__': unittest.main()
