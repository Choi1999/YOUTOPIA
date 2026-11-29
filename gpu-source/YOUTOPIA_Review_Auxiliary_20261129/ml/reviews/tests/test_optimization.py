import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from ml.reviews.common import read, seal, write
from ml.reviews.contract import labels
from ml.reviews.models import fit, fit_tfidf, select_threshold, tfidf_scores
from ml.reviews.optimization import R3_OPTIMIZATION, positive_weights, validation_bce
from ml.reviews.r3 import import_export
from ml.reviews.tests.fixtures import tiny_base
from ml.reviews.tests.test_r3 import fixture


class SparseOptimizationTest(unittest.TestCase):
    def setUp(self):
        import torch
        torch.set_num_threads(1)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def prepare(self):
        self.base = tiny_base(self.root / 'base')
        bundle = fixture(self.root)
        self.dataset = self.root / 'dataset'
        import_export(bundle, self.base, self.dataset, max_tokens=32, overlap=4)

    def test_low_sparse_scores_can_be_selected_without_changing_gold(self):
        gold = np.zeros((4, len(labels())))
        gold[0, 0] = 1
        original = gold.copy()
        scores = np.zeros_like(gold)
        scores[:, 0] = [.08, .015, .01, .005]
        legacy, _ = select_threshold(gold, scores, labels())
        selected, _ = select_threshold(gold, scores, labels(), R3_OPTIMIZATION['threshold_candidates'])
        self.assertEqual(legacy['metrics']['micro_f1'], 0)
        self.assertLess(selected['threshold'], .1)
        self.assertEqual(selected['metrics']['micro_f1'], 1)
        np.testing.assert_array_equal(gold, original)

    def test_lower_grid_does_not_force_any_label_when_all_scores_are_zero(self):
        gold = np.zeros((2, len(labels())))
        gold[0, 0] = 1
        selected, _ = select_threshold(gold, np.zeros_like(gold), labels(),
                                       R3_OPTIMIZATION['threshold_candidates'])
        self.assertEqual(selected['metrics']['micro_f1'], 0)
        self.assertEqual(sum(r['predicted'] for r in selected['metrics']['per_label']), 0)

    def test_training_counts_bound_positive_weights_and_leave_constant_outputs_finite(self):
        train = np.zeros((100, 5))
        for index, count in enumerate((1, 10, 50, 0, 100)):
            train[:count, index] = 1
        weights = positive_weights(train)
        np.testing.assert_array_equal(weights, [50, 9, 1, 1, 1])
        self.assertTrue(np.isfinite(validation_bce(train, np.zeros_like(train), weights)))
        self.assertTrue(np.isfinite(validation_bce(train, np.ones_like(train), weights)))

    def test_invalid_weight_inputs_and_thresholds_are_rejected(self):
        for value in (np.zeros((0, 2)), np.array([[np.nan]]), np.array([[.5]])):
            with self.subTest(value=value), self.assertRaises(ValueError):
                positive_weights(value)
        for grid in ([], [.1, .1], [0], [1], [float('nan')]):
            with self.subTest(grid=grid), self.assertRaises(ValueError):
                select_threshold(np.zeros((2, len(labels()))), np.zeros((2, len(labels()))), labels(), grid)

    def test_balancing_recovers_a_rare_separable_training_signal(self):
        train = [{'text': '반복 일반 내용'} for _ in range(50)]
        train[0] = {'text': '고유 희귀 신호'}
        truth = np.zeros((50, 2)); truth[0, 0] = 1
        plain = self.root / 'plain'; plain.mkdir()
        balanced = self.root / 'balanced'; balanced.mkdir()
        fit_tfidf(train, truth, plain, 42)
        fit_tfidf(train, truth, balanced, 42, class_weight='balanced')
        before = tfidf_scores(plain, [train[0]['text']])[0, 0]
        after = tfidf_scores(balanced, [train[0]['text']])[0, 0]
        self.assertLess(before, .5)
        self.assertGreater(after, .5)

    def test_flat_f1_uses_validation_loss_to_choose_a_later_checkpoint(self):
        self.prepare()
        scores = [np.full((4, len(labels())), v) for v in (.001, .002)]
        with patch('ml.reviews.models.neural_scores', side_effect=scores):
            report = fit(self.dataset, self.base, self.root / 'model', 'frozen', epochs=2, batch_size=2)
        self.assertEqual(report['best_epoch'], 2)
        self.assertEqual(report['validation']['micro_f1'], 0)
        self.assertTrue(report['validation_diagnostics']['all_empty_with_positive_gold'])
        self.assertEqual(report['optimization_profile'], R3_OPTIMIZATION)
        self.assertFalse(report['test_used_for_selection'])

    def test_flat_metrics_do_not_stop_before_the_five_epoch_budget(self):
        self.prepare()
        with patch('ml.reviews.models.neural_scores', return_value=np.full((4, len(labels())), .001)) as scorer:
            report = fit(self.dataset, self.base, self.root / 'model', 'frozen',
                         epochs=5, patience=1, batch_size=2)
        self.assertEqual(scorer.call_count, 5)
        self.assertEqual(report['epochs_run'], 5)
        self.assertEqual(report['minimum_epochs_before_early_stop'], 5)

    def test_old_optimization_profile_cannot_be_reused_for_new_full_condition(self):
        self.prepare()
        from ml.reviews.experiment import train
        baseline = self.root / 'baseline'
        train(self.dataset, self.base, baseline, kinds=('frozen',), epochs=1, batch_size=2)
        selection = read(baseline / 'selection.json')
        selection.pop('optimization_profile')
        write(baseline / 'selection.json', selection)
        seal(baseline, {'contract': 'review-experiment-v06', 'synthetic': True})
        with self.assertRaisesRegex(ValueError, 'BASELINE_OPTIMIZATION_PROFILE_CHANGED'):
            train(self.dataset, self.base, self.root / 'full', kinds=('frozen', 'full'),
                  baseline=baseline, epochs=1, batch_size=2)
        self.assertFalse((self.root / 'full').exists())
