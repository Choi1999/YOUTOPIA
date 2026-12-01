"""Synthetic sealed-artifact integration checks, never real gold or GPU data."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from ml.reviews.models import metrics as original_metrics


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('parent_scoring_artifact_test', ROOT / 'tools/score_review_parent_polarity.py')
s = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(s)
TAXONOMY = ROOT / 'ml/reviews/taxonomy.json'


class ArtifactScoringTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.mapping, _ = s.load_taxonomy(TAXONOMY)
        self.labels = list(self.mapping)
        self.meta = {'synthetic': True, 'labels': self.labels,
                     'split_counts': {'train': 794, 'validation': 99, 'test': 99}}
        self.runs = {name: self.root / name for name in s.FAMILIES}
        self.anchors = {}
        self.gold = [{'SOUND.MUSIC_BGM::긍정'},
                     {'SOUND.MUSIC_BGM::긍정', 'SOUND.SFX::긍정'},
                     {'SOUND.MUSIC_BGM::긍정', 'SOUND.VOICE_DUBBING::부정'},
                     {'STORY.UNSPECIFIED::부정'}] + [set() for _ in range(95)]
        self.pred = [{'SOUND.VOICE_DUBBING::긍정'}, set(self.gold[1]),
                     {'SOUND.MUSIC_BGM::부정', 'SOUND.VOICE_DUBBING::긍정'},
                     set(self.gold[3]), {'SOUND.UNSPECIFIED::부정'}] + [set() for _ in range(94)]
        self.create('V1', self.pred)
        self.create('V2', [row | {'STORY.UNSPECIFIED::부정'} for row in self.pred])
        self.create('cap5', self.pred)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(s.canonical(value) + '\n', encoding='utf-8')

    def seal(self, family):
        model = self.runs[family] / 'model'
        self.write(model / 'READY.json', {'files': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in model.iterdir() if p.name != 'READY.json'}})
        if family in ('V1', 'V2'):
            self.anchors[family] = hashlib.sha256((model / 'READY.json').read_bytes()).hexdigest()

    def create(self, family, predicted):
        run = self.runs[family]
        config = {'schema': s.FAMILIES[family][0], 'settings': {'positive_weight_cap': 50., 'seed': 42},
                  'identities': {'dataset_sha256': s.DATASET_SHA256}, 'code_identity': {'synthetic': 'fixture'}}
        if family == 'cap5':
            config.update(source_v2_model_ready_sha256=self.anchors['V2'],
                          source_silver_ready_sha256='e' * 64,
                          source_settings={'positive_weight_cap': 50., 'seed': 42},
                          changed_setting={'name': 'human_positive_weight_cap', 'before': 50., 'after': 5.})
            config['settings']['positive_weight_cap'] = 5.
        self.write(run / 'run.json', config)
        truth = np.asarray([[label in row for label in self.labels] for row in self.gold])
        binary = np.asarray([[label in row for label in self.labels] for row in predicted])
        report = {'schema': s.FAMILIES[family][1], 'settings': config['settings'],
                  'run_sha256': hashlib.sha256((run / 'run.json').read_bytes()).hexdigest(),
                  'dataset_sha256': s.DATASET_SHA256, 'dataset': self.meta, 'synthetic': True,
                  'code_identity': config['code_identity'], 'threshold': .4, 'best_epoch': 2,
                  'test_used_for_selection': False, 'final_test_opened': False,
                  'validation': original_metrics(truth, binary, self.labels),
                  'silver_checkpoint_sha256': 'e' * 64}
        if family == 'cap5':
            report.update(source_v2_model_ready_sha256=self.anchors['V2'],
                          source_silver_ready_sha256='e' * 64, changed_setting=config['changed_setting'])
        self.write(run / 'model/report.json', report)
        rows = [{'key': 'synthetic-fixture-' + str(i), 'text_sha256': s.digest('synthetic-body-' + str(i)),
                 'split': 'validation', 'gold': sorted(gold), 'predicted': sorted(pred)}
                for i, (gold, pred) in enumerate(zip(self.gold, predicted))]
        (run / 'model/validation_predictions.jsonl').write_text(
            ''.join(s.canonical(row) + '\n' for row in rows), encoding='utf-8')
        (run / 'model/model.safetensors').write_bytes(b'FORBIDDEN MODEL WEIGHTS')
        (run / 'test.jsonl').write_bytes(b'FORBIDDEN FINAL TEST')
        (run / 'train.jsonl').write_bytes(b'FORBIDDEN TRAIN BODY')
        self.seal(family)

    def evaluate(self):
        return s.run_evaluation(self.runs, TAXONOMY, self.anchors, require_real=False)

    def change_predictions(self, family, change):
        path = self.runs[family] / 'model/validation_predictions.jsonl'
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        change(rows)
        path.write_text(''.join(s.canonical(row) + '\n' for row in rows))
        self.seal(family)

    def test_all_families_same_99_with_independent_metrics_and_no_forbidden_reads(self):
        opened = []
        original = s.input_bytes
        def tracking(path):
            opened.append(Path(path).name)
            return original(path)
        with patch.object(s, 'input_bytes', side_effect=tracking):
            report = self.evaluate()
        self.assertTrue(report['facts']['all_validation_rows_aligned'])
        self.assertFalse(report['facts']['model_inference_executed'])
        self.assertTrue(set(opened) <= s.ALLOWED_INPUTS)
        self.assertNotIn('model.safetensors', opened)
        for name, value in report['models'].items():
            self.assertEqual(value['status'], 'SCORED')
            self.assertEqual(value['parent_24']['reviews'], 99)
            self.assertEqual(value['parent_24']['label_count'], 24)
            self.assertEqual(value['parent_24']['no_aspect']['gold_reviews'], 95)
        grouped_gold = s.project_sets(self.gold, self.mapping)
        grouped_pred = s.project_sets(self.pred, self.mapping)
        labels = list(dict.fromkeys(self.mapping.values()))
        g = np.asarray([[label in row for label in labels] for row in grouped_gold])
        p = np.asarray([[label in row for label in labels] for row in grouped_pred])
        oracle = original_metrics(g, p, labels)
        for key in ('micro_f1', 'exact_match', 'macro_f1_all_labels_zero_division_0', 'hamming_loss'):
            self.assertAlmostEqual(report['models']['V1']['parent_24'][key], oracle[key])
        # Hand-counted oracle: same-polarity siblings deduplicate, mixed swaps
        # match only at parent scope, and the empty-gold false positive stays.
        leaf = report['models']['V1']['leaf_146']
        parent = report['models']['V1']['parent_24']
        self.assertEqual((leaf['tp'], leaf['fp'], leaf['fn']), (3, 4, 3))
        self.assertEqual((parent['tp'], parent['fp'], parent['fn']), (5, 1, 0))
        self.assertEqual(parent['exact_match_reviews'], 98)

    def test_single_opposite_polarity_is_still_false_positive_and_miss(self):
        gold = [{'SOUND.MUSIC_BGM::긍정'}]
        pred = [{'SOUND.VOICE_DUBBING::부정'}]
        result = s.metric_sets(s.project_sets(gold, self.mapping), s.project_sets(pred, self.mapping),
                               list(dict.fromkeys(self.mapping.values())))
        self.assertEqual((result['tp'], result['fp'], result['fn']), (0, 1, 1))
        self.assertEqual(result['micro_f1'], 0.)

    def test_grouping_can_lower_f1(self):
        labels = ['SOUND.MUSIC_BGM::긍정', 'SOUND.SFX::긍정',
                  'SOUND.VOICE_DUBBING::긍정', 'STORY.UNSPECIFIED::부정']
        gold, predicted = [set(labels[:3])], [set(labels)]
        leaf = s.metric_sets(gold, predicted, self.labels)
        parent = s.metric_sets(s.project_sets(gold, self.mapping), s.project_sets(predicted, self.mapping),
                               list(dict.fromkeys(self.mapping.values())))
        self.assertGreater(leaf['micro_f1'], parent['micro_f1'])

    def test_all_empty_predictions_do_not_become_high_f1_from_true_negatives(self):
        gold = [{'SOUND.MUSIC_BGM::긍정'}] + [set() for _ in range(98)]
        result = s.metric_sets(gold, [set() for _ in range(99)], self.labels)
        self.assertEqual(result['micro_f1'], 0.)
        self.assertIsNone(result['precision'])
        self.assertEqual(result['exact_match'], 98 / 99)
        self.assertEqual(result['no_aspect']['missed_positive_reviews'], 1)

    def test_sealed_report_tamper_rejected(self):
        path = self.runs['V1'] / 'model/report.json'
        path.write_text(path.read_text() + ' ')
        with self.assertRaisesRegex(ValueError, 'SEALED_INPUT_HASH_MISMATCH'):
            self.evaluate()

    def test_duplicate_key_rejected(self):
        self.change_predictions('V1', lambda rows: rows[1].update(key=rows[0]['key']))
        with self.assertRaisesRegex(ValueError, 'DUPLICATE_VALIDATION_RECORD'):
            self.evaluate()

    def test_incorrect_split_rejected(self):
        self.change_predictions('V1', lambda rows: rows[0].update(split='test'))
        with self.assertRaisesRegex(ValueError, 'VALIDATION_RECORD'):
            self.evaluate()

    def test_missing_empty_gold_row_rejected(self):
        self.change_predictions('V1', lambda rows: rows.pop())
        with self.assertRaisesRegex(ValueError, 'ALL_99'):
            self.evaluate()

    def test_unknown_label_rejected(self):
        self.change_predictions('V1', lambda rows: rows[0]['predicted'].append('SOUND.NEW::긍정'))
        with self.assertRaisesRegex(ValueError, 'REGISTERED_LABEL_SET'):
            self.evaluate()

    def test_cross_model_text_hash_change_rejected_even_on_empty_gold(self):
        self.change_predictions('V2', lambda rows: rows[98].update(text_sha256='a' * 64))
        self.runs['cap5'] = self.root / 'missing-candidate'
        with self.assertRaisesRegex(ValueError, 'COHORT_CHANGED'):
            self.evaluate()

    def test_stored_leaf_metric_mismatch_rejected(self):
        path = self.runs['V1'] / 'model/report.json'
        report = json.loads(path.read_text())
        report['validation']['micro_f1'] = .9876
        self.write(path, report)
        self.seal('V1')
        with self.assertRaisesRegex(ValueError, 'SAVED_METRIC'):
            self.evaluate()

    def test_missing_and_incomplete_candidate_are_distinct(self):
        self.runs['cap5'] = self.root / 'missing'
        self.assertEqual(self.evaluate()['models']['cap5']['status'], 'NOT_FOUND')
        self.runs['cap5'].mkdir()
        self.assertEqual(self.evaluate()['models']['cap5']['status'], 'INCOMPLETE')

    def test_cap5_condition_change_rejected(self):
        # Re-sealing cannot turn a different learning condition into cap5.
        path = self.runs['cap5'] / 'model/report.json'
        report = json.loads(path.read_text())
        report['silver_checkpoint_sha256'] = 'f' * 64
        self.write(path, report)
        self.seal('cap5')
        with self.assertRaisesRegex(ValueError, 'CAP5_CONDITION_CHANGED'):
            self.evaluate()

    def test_real_cli_mode_rejects_synthetic_artifacts(self):
        with self.assertRaisesRegex(ValueError, 'REAL_GPU_ARTIFACT'):
            s.run_evaluation(self.runs, TAXONOMY, self.anchors)

    def test_write_report_private_no_overwrite_and_no_keys(self):
        output = self.root / 'new-report'
        report = self.evaluate()
        s.save_report(report, output, self.runs)
        self.assertEqual(output.stat().st_mode & 0o777, 0o700)
        for path in output.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn('synthetic-fixture-', path.read_text(encoding='utf-8-sig'))
        with self.assertRaisesRegex(ValueError, 'NEW_PRIVATE_OUTPUT'):
            s.save_report(report, output, self.runs)
        with self.assertRaisesRegex(ValueError, 'NEW_PRIVATE_OUTPUT'):
            s.save_report(report, ROOT / 'never-create-private-results', self.runs)

    def test_read_test_inventory_weights_rejected(self):
        for name in ('test.jsonl', 'train.jsonl', 'model.safetensors'):
            with self.assertRaisesRegex(ValueError, 'ALLOWED_INPUT'):
                s.input_bytes(self.runs['V1'] / name)


if __name__ == '__main__':
    unittest.main()
