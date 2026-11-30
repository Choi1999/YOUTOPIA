"""Synthetic tests of the user-requested 24-output scoring contract.

These tests do not open real reviews, model files, or final-test artifacts.
"""
import importlib.util
from pathlib import Path
import unittest


REPO = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    'parent_polarity_scoring_unit', REPO / 'tools/score_review_parent_polarity.py')
scoring = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(scoring)


class ParentPolarityScoringTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mapping, cls.parent_names = scoring.load_taxonomy(REPO / 'ml/reviews/taxonomy.json')
        cls.leaf_labels = list(cls.mapping)
        cls.parent_labels = list(dict.fromkeys(cls.mapping.values()))

    def evaluate(self, gold, predicted):
        leaf = scoring.metric_sets(gold, predicted, self.leaf_labels)
        parent = scoring.metric_sets(
            scoring.project_sets(gold, self.mapping),
            scoring.project_sets(predicted, self.mapping), self.parent_labels)
        return leaf, parent

    def test_same_parent_same_polarity_sibling_is_parent_correct(self):
        leaf, parent = self.evaluate(
            [{'SOUND.MUSIC_BGM::긍정'}], [{'SOUND.VOICE_DUBBING::긍정'}])
        self.assertEqual((leaf['tp'], leaf['fp'], leaf['fn']), (0, 1, 1))
        self.assertEqual((parent['tp'], parent['fp'], parent['fn']), (1, 0, 0))
        self.assertEqual(parent['micro_f1'], 1.)
        self.assertEqual(parent['exact_match'], 1.)

    def test_opposite_polarity_remains_wrong_after_grouping(self):
        _, parent = self.evaluate(
            [{'SOUND.MUSIC_BGM::긍정'}], [{'SOUND.VOICE_DUBBING::부정'}])
        self.assertEqual((parent['tp'], parent['fp'], parent['fn']), (0, 1, 1))
        self.assertEqual(parent['micro_f1'], 0.)
        self.assertEqual(parent['exact_match'], 0.)

    def test_extra_unrelated_parent_is_still_false_positive(self):
        _, parent = self.evaluate(
            [{'SOUND.MUSIC_BGM::긍정'}],
            [{'SOUND.MUSIC_BGM::긍정', 'STORY.IMMERSION::부정'}])
        self.assertEqual((parent['tp'], parent['fp'], parent['fn']), (1, 1, 0))
        self.assertEqual(parent['precision'], .5)
        self.assertEqual(parent['recall'], 1.)
        self.assertAlmostEqual(parent['micro_f1'], 2 / 3)
        self.assertEqual(parent['exact_match'], 0.)

    def test_mixed_leaf_polarity_swap_is_hidden_by_parent_contract(self):
        leaf, parent = self.evaluate(
            [{'SOUND.MUSIC_BGM::긍정', 'SOUND.VOICE_DUBBING::부정'}],
            [{'SOUND.MUSIC_BGM::부정', 'SOUND.VOICE_DUBBING::긍정'}])
        self.assertEqual((leaf['tp'], leaf['fp'], leaf['fn']), (0, 2, 2))
        self.assertEqual((parent['tp'], parent['fp'], parent['fn']), (2, 0, 0))
        self.assertEqual(parent['exact_match'], 1.)

    def test_positive_and_negative_remain_independent(self):
        _, parent = self.evaluate(
            [{'SOUND.MUSIC_BGM::긍정', 'SOUND.VOICE_DUBBING::부정'}],
            [{'SOUND.MUSIC_BGM::긍정'}])
        self.assertEqual((parent['tp'], parent['fp'], parent['fn']), (1, 0, 1))
        self.assertEqual(parent['recall'], .5)
        self.assertEqual(parent['exact_match'], 0.)

    def test_multiple_same_parent_leaves_count_once_per_review(self):
        _, parent = self.evaluate(
            [{'SOUND.MUSIC_BGM::긍정', 'SOUND.SFX::긍정'}],
            [{'SOUND.MUSIC_BGM::긍정', 'SOUND.SFX::긍정', 'SOUND.VOICE_DUBBING::긍정'}])
        self.assertEqual((parent['tp'], parent['fp'], parent['fn']), (1, 0, 0))
        row = next(x for x in parent['per_label'] if x['label'] == 'SOUND::긍정')
        self.assertEqual((row['support'], row['predicted']), (1, 1))

    def test_unspecified_is_a_valid_parent_evaluation(self):
        leaf, parent = self.evaluate(
            [{'SOUND.UNSPECIFIED::긍정'}], [{'SOUND.MUSIC_BGM::긍정'}])
        self.assertEqual(leaf['micro_f1'], 0.)
        self.assertEqual(parent['micro_f1'], 1.)
        self.assertEqual(parent['no_aspect']['gold_reviews'], 0)

    def test_empty_gold_false_positive_and_missed_review_remain_visible(self):
        _, parent = self.evaluate(
            [set(), {'SOUND.MUSIC_BGM::긍정'}, set()],
            [{'STORY.IMMERSION::부정'}, set(), set()])
        self.assertEqual((parent['tp'], parent['fp'], parent['fn']), (0, 1, 1))
        self.assertEqual(parent['no_aspect'], {
            'gold_reviews': 2, 'predicted_reviews': 2, 'correct_reviews': 1,
            'false_positive_reviews': 1, 'false_positive_labels': 1,
            'missed_positive_reviews': 1})
        self.assertEqual(parent['exact_match_reviews'], 1)
        self.assertAlmostEqual(parent['exact_match'], 1 / 3)

    def test_all_99_reviews_are_kept_including_44_empty_gold(self):
        gold = [{'SOUND.MUSIC_BGM::긍정'} for _ in range(55)] + [set() for _ in range(44)]
        predicted = [set(row) for row in gold]
        predicted[-1].add('STORY.IMMERSION::긍정')
        leaf, parent = self.evaluate(gold, predicted)
        self.assertEqual((leaf['reviews'], parent['reviews']), (99, 99))
        self.assertEqual((leaf['label_count'], parent['label_count']), (146, 24))
        self.assertEqual(parent['exact_match_reviews'], 98)
        self.assertAlmostEqual(parent['exact_match'], 98 / 99)
        self.assertEqual(parent['no_aspect']['gold_reviews'], 44)
        self.assertEqual(parent['no_aspect']['correct_reviews'], 43)
        self.assertEqual((parent['tp'], parent['fp'], parent['fn']), (55, 1, 0))
        self.assertAlmostEqual(parent['micro_f1'], 110 / 111)

    def test_grouping_does_not_guarantee_higher_f1(self):
        sound = {'SOUND.MUSIC_BGM::긍정', 'SOUND.SFX::긍정', 'SOUND.VOICE_DUBBING::긍정'}
        leaf, parent = self.evaluate([sound | {'STORY.IMMERSION::긍정'}], [sound])
        self.assertAlmostEqual(leaf['micro_f1'], 6 / 7)
        self.assertAlmostEqual(parent['micro_f1'], 2 / 3)
        self.assertGreater(leaf['micro_f1'], parent['micro_f1'])

    def test_supported_macro_cannot_be_used_to_hide_unseen_parent_fp(self):
        _, parent = self.evaluate(
            [{'SOUND.MUSIC_BGM::긍정'}],
            [{'SOUND.MUSIC_BGM::긍정', 'STORY.IMMERSION::긍정'}])
        self.assertEqual(parent['macro_f1_supported'], 1.)
        self.assertAlmostEqual(parent['macro_f1_all_labels_zero_division_0'], 1 / 24)
        self.assertAlmostEqual(parent['micro_f1'], 2 / 3)
        extra = next(x for x in parent['per_label'] if x['label'] == 'STORY::긍정')
        self.assertEqual((extra['support'], extra['tp'], extra['fp'], extra['fn']), (0, 0, 1, 0))
        self.assertEqual(extra['precision'], 0.)
        self.assertIsNone(extra['recall'])

    def test_all_empty_predictions_do_not_fabricate_f1(self):
        _, parent = self.evaluate([set(), set()], [set(), set()])
        self.assertEqual(parent['micro_f1'], 0.)
        self.assertEqual(parent['exact_match'], 1.)
        self.assertIsNone(parent['precision'])
        self.assertIsNone(parent['recall'])
        self.assertIsNone(parent['macro_f1_supported'])

    def test_invalid_metrics_and_unknown_projection_are_rejected(self):
        music = 'SOUND.MUSIC_BGM::긍정'
        invalid = [([], [], [music]), ([set()], [], [music]),
                   ([{music}], [{music}], [music, music]),
                   ([{'UNKNOWN.LEAF::긍정'}], [set()], [music]),
                   ([[music]], [{music}], [music])]
        for args in invalid:
            with self.subTest(args=args), self.assertRaises(ValueError):
                scoring.metric_sets(*args)
        with self.assertRaisesRegex(ValueError, 'UNREGISTERED_LABEL'):
            scoring.project_sets([{'UNKNOWN.LEAF::긍정'}], self.mapping)


if __name__ == '__main__':
    unittest.main()
