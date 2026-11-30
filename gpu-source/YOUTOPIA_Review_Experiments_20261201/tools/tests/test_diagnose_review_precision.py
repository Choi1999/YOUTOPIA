"""Synthetic sealed-score diagnostics; never execute an inference model."""
import copy
from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np


TOOL = Path(__file__).resolve().parents[1] / 'diagnose_review_precision.py'
spec = importlib.util.spec_from_file_location('precision_diagnostic_under_test', TOOL)
d = importlib.util.module_from_spec(spec); spec.loader.exec_module(d)


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(d.canonical(value) + '\n', encoding='utf-8')


def write_rows(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(d.canonical(value) + '\n' for value in values), encoding='utf-8')


def seal(root, metadata=None):
    write(root / 'READY.json', {'metadata': metadata or {}, 'files': {
        str(path.relative_to(root)): d.digest(path.read_bytes()) for path in sorted(root.rglob('*'))
        if path.is_file() and path.name != 'READY.json'}})


class PrecisionDiagnosticTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.reference = self.root / 'reference'; self.v1 = self.root / 'v1'; self.v2 = self.root / 'v2'
        self.candidate = self.root / 'candidate'; self.output = self.root / 'diagnostic'
        self.labels = [leaf + '::' + sentiment for leaf in ('SOUND.MUSIC', 'SOUND.SFX', 'STORY.PLOT')
                       for sentiment in ('긍정', '부정')]
        self.train = [self.record('train-' + str(i), 'train-game', indexes)
                      for i, indexes in enumerate([[0], [2]] + [[] for _ in range(18)])]
        self.validation = [self.record('val-' + str(i), 'validation-game', indexes)
                           for i, indexes in enumerate(([0], [], [4], [0, 2]))]
        self.truth = np.asarray([[label in row['labels'] for label in self.labels] for row in self.validation])
        self.meta = {'source_format': 'youtopia-training-export-r3', 'synthetic': True, 'labels': self.labels,
            'label_schema_sha256': d.digest(d.canonical(self.labels)),
            'label_to_id_sha256': d.digest(d.canonical({x: i for i, x in enumerate(self.labels)})),
            'split_counts': {'train': len(self.train), 'validation': 4, 'test': 2}}
        dataset = self.reference / 'dataset'
        write_rows(dataset / 'train.jsonl', self.train); write_rows(dataset / 'validation.jsonl', self.validation)
        (dataset / 'test.jsonl').write_bytes(b'FORBIDDEN FINAL TEST')
        (dataset / 'source-inventory.jsonl').write_bytes(b'FORBIDDEN INVENTORY')
        seal(dataset, self.meta); self.dataset_hash = d.file_hash(dataset / 'READY.json')
        self.identities = {'dataset_sha256': self.dataset_hash,
            'train_sha256': d.file_hash(dataset / 'train.jsonl'),
            'validation_sha256': d.file_hash(dataset / 'validation.jsonl'), 'base_sha256': 'b' * 64}
        self.make_run(self.v1, 'v1', [[0], [2], [], [0]])
        self.make_run(self.v2, 'v2', [[0, 1, 4], [1, 2, 4], [4], [0, 2, 5]])
        self.source_ready = d.file_hash(self.v2 / 'model/READY.json')
        self.make_run(self.candidate, 'candidate', [[0], [4], [4], [0, 2]])

    def tearDown(self):
        self.tmp.cleanup()

    def record(self, key, appid, indexes):
        text = 'NEVER OUTPUT PRIVATE REVIEW ' + key
        return {'key': key, 'appid': appid, 'text': text, 'text_sha256': d.digest(text),
                'labels': [self.labels[i] for i in indexes]}

    def make_run(self, run, family, predicted_indexes):
        config = {'schema': d.FAMILIES[family][0], 'reference_run': str(self.reference),
            'prior_pair_run': str(self.v1), 'identities': self.identities,
            'code_identity': {'synthetic_code': 'c' * 64}, 'descriptions_sha256': 'd' * 64,
            'settings': {'positive_weight_cap': 5. if family == 'candidate' else 50.}}
        if family == 'candidate':
            config['source_v2_model_ready_sha256'] = self.source_ready
            source_config = d.read(self.v2 / 'run.json')
            config.update(source_run=str(self.v2), source_settings=source_config['settings'],
                source_silver_ready_sha256='e' * 64,
                changed_setting={'name': 'human_positive_weight_cap', 'before': 50., 'after': 5.},
                source_identities={'source_run_sha256': d.file_hash(self.v2 / 'run.json'),
                    'source_model_ready_sha256': self.source_ready,
                    'source_model_report_sha256': d.file_hash(self.v2 / 'model/report.json'),
                    'source_model_scores_sha256': d.file_hash(self.v2 / 'model/validation_scores.npz'),
                    'source_silver_ready_sha256': 'e' * 64,
                    'source_descriptions_ready_sha256': source_config['descriptions_sha256']})
        write(run / 'run.json', config)
        write(run / 'RUN_SHA256.json', {'run_json_sha256': d.file_hash(run / 'run.json')})
        predicted = np.asarray([[i in indexes for i in range(len(self.labels))] for indexes in predicted_indexes])
        scores = np.where(predicted, .8, .1).astype(np.float32)
        root = run / 'model'; root.mkdir()
        np.savez_compressed(root / 'validation_scores.npz', scores=scores, labels=np.asarray(self.labels))
        write_rows(root / 'validation_predictions.jsonl', [{'key': row['key'], 'text_sha256': row['text_sha256'],
            'split': 'validation', 'gold': row['labels'],
            'predicted': [label for i, label in enumerate(self.labels) if predicted[j, i]]}
            for j, row in enumerate(self.validation)])
        report = {'schema': d.FAMILIES[family][1], 'dataset': self.meta, 'dataset_sha256': self.dataset_hash,
            'run_sha256': d.file_hash(run / 'run.json'), 'test_used_for_selection': False,
            'final_test_opened': False, 'code_identity': config['code_identity'], 'threshold': .5,
            'validation': d.metrics(self.truth, predicted, self.labels), 'best_epoch': 2,
            'settings': config['settings'], 'descriptions_sha256': config['descriptions_sha256'],
            'positive_loss_weights': [5. if family == 'candidate' else 19., 1.,
                                     5. if family == 'candidate' else 19., 1., 1., 1.],
            'threshold_candidates': [{'threshold': .5, 'metrics': d.metrics(self.truth, predicted, self.labels)}]}
        human = [1, 0, 1, 0, 0, 0]
        if family == 'v1':
            report['training_positive_support'] = human
        else:
            silver = [2, 1, 2, 0, 3, 0]; report['silver_reviews'] = 5
            report['silver_checkpoint_sha256'] = 'e' * 64
            report['constants'] = [None] * len(self.labels)
            report['phase_training_support'] = {'human': human, 'silver': silver,
                'combined': [h + s for h, s in zip(human, silver)]}
        if family == 'candidate':
            report['source_v2_model_ready_sha256'] = self.source_ready
            report.update(source_silver_ready_sha256='e' * 64, changed_setting=config['changed_setting'],
                source_weighting_experiment=False, silver_retraining_executed=False, silver_epochs_executed=0)
        write(root / 'report.json', report)
        (root / 'model.safetensors').write_bytes(b'FORBIDDEN WEIGHTS')
        seal(root)

    def snapshot(self):
        return {str(path): d.digest(path.read_bytes()) for path in self.root.rglob('*')
                if path.is_file() and not path.is_relative_to(self.output)}

    def diagnose(self, **kwargs):
        old = Path.open
        def guard(path, *args, **kw):
            if path.name in d.FORBIDDEN or (path.suffix == '.npz' and path.name != 'validation_scores.npz'):
                raise AssertionError('PROTECTED TEST, INVENTORY OR WEIGHT OPEN')
            return old(path, *args, **kw)
        with patch.object(Path, 'open', guard):
            return d.diagnose(self.v2, **kwargs)

    def rewrite_model(self, run, field, value):
        root = run / 'model'; report = d.read(root / 'report.json'); report[field] = value
        write(root / 'report.json', report); seal(root)

    def test_fp_partitions_unseen_labels_no_aspect_and_cross_support(self):
        before = self.snapshot(); result = self.diagnose(candidate_run=self.candidate, output_dir=self.output)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(result['models']['v2']['selected_metrics']['fp'], 6)
        part = result['models']['v2']['false_positive_partition']
        self.assertEqual(part['human_support_zero']['false_positive_labels'], 5)
        self.assertEqual(part['human_support_zero']['silver_only_false_positive_labels'], 4)
        self.assertEqual(part['human_support_zero']['unseen_in_human_and_silver_false_positive_labels'], 1)
        self.assertEqual(part['validation_support_zero_false_positive_labels'], 3)
        self.assertEqual(part['no_aspect'], {'gold_reviews': 1, 'false_positive_reviews': 1, 'false_positive_labels': 3})
        self.assertEqual(sum(cell['false_positive_labels'] for cell in part['human_validation_support_cells']), 6)
        rare = result['cross_model_per_label'][4]
        self.assertEqual((rare['human_train_support'], rare['validation_support']), (0, 1))
        self.assertEqual(rare['models']['v2']['tp'], 1)
        self.assertEqual(rare['models']['v2']['silver_train_support'], 3)
        self.assertFalse(rare['human_positive_loss_weight_directly_changed'])
        self.assertTrue(result['cross_model_per_label'][0]['human_positive_loss_weight_directly_changed'])
        self.assertFalse(result['scope']['inference_performed']); self.assertFalse(result['scope']['final_test_opened'])
        text = d.canonical(result)
        self.assertNotIn('NEVER OUTPUT PRIVATE', text); self.assertNotIn('val-0', text)
        self.assertTrue((self.output / 'READY.json').exists())

    def test_threshold_table_recomputed_without_selection_or_source_write(self):
        before = self.snapshot(); result = self.diagnose(thresholds=[.05, .9])
        table = result['models']['v2']['threshold_table']
        self.assertEqual([r['threshold'] for r in table], [.05, .5, .9])
        self.assertEqual(table[0]['fp'], 20); self.assertEqual(table[-1]['fp'], 0)
        self.assertEqual(table[-1]['recall'], 0.)
        self.assertEqual([r['coverage'] for r in table], [1., 1., 1.])
        self.assertFalse(result['scope']['threshold_selection_performed'])
        self.assertEqual(before, self.snapshot()); self.assertFalse(self.output.exists())

    def test_summary_console_preserves_full_private_aggregate_output(self):
        output = io.StringIO()
        with redirect_stdout(output):
            d.main(['--run', str(self.v2), '--candidate-run', str(self.candidate), '--summary', '--out', str(self.output)])
        result = json.loads(output.getvalue()); full = d.read(self.output / 'diagnosis.json')
        self.assertNotIn('cross_model_per_label', result)
        self.assertIn('cross_model_per_label', full)
        self.assertNotIn('NEVER OUTPUT PRIVATE', output.getvalue()); self.assertNotIn('val-0', output.getvalue())
        value = result['models']['candidate']['posthoc_highest_micro_f1_row_diagnostic_only']
        self.assertIn('predicted_empty_reviews', value); self.assertIn('missed_positive_reviews', value)
        self.assertFalse(result['scope']['threshold_selection_performed'])

    def test_tampered_bytes_rejected(self):
        with (self.v2 / 'model/validation_predictions.jsonl').open('a') as stream:
            stream.write('\n')
        with self.assertRaisesRegex(ValueError, 'HASH'):
            self.diagnose()

    def test_resealed_score_label_reorder_rejected(self):
        root = self.v2 / 'model'
        with np.load(root / 'validation_scores.npz') as z:
            scores = z['scores'].copy()
        np.savez_compressed(root / 'validation_scores.npz', scores=scores, labels=np.asarray(self.labels[::-1]))
        seal(root)
        with self.assertRaisesRegex(ValueError, 'LABEL_ORDER'):
            self.diagnose()

    def test_resealed_key_reorder_or_drop_rejected(self):
        root = self.v2 / 'model'; original = d.rows(root / 'validation_predictions.jsonl')
        for records in (original[::-1], original[:-1]):
            write_rows(root / 'validation_predictions.jsonl', records); seal(root)
            with self.assertRaisesRegex(ValueError, 'ORDER_OR_IDENTITY|COUNT'):
                self.diagnose()

    def test_resealed_wrong_metrics_scores_gold_and_support_rejected(self):
        root = self.v2 / 'model'; original = d.read(root / 'report.json')
        bad = copy.deepcopy(original['validation']); bad['micro_f1'] = .123
        self.rewrite_model(self.v2, 'validation', bad)
        with self.assertRaisesRegex(ValueError, 'SAVED_METRIC'):
            self.diagnose()
        write(root / 'report.json', original); seal(root)
        values = d.rows(root / 'validation_predictions.jsonl'); values[0]['predicted'] = []
        write_rows(root / 'validation_predictions.jsonl', values); seal(root)
        with self.assertRaisesRegex(ValueError, 'SCORES_AND_SAVED'):
            self.diagnose()

    def test_resealed_changed_phase_support_and_candidate_parent_rejected(self):
        original = d.read(self.v2 / 'model/report.json')
        phase = copy.deepcopy(original['phase_training_support']); phase['human'][0] = 0
        self.rewrite_model(self.v2, 'phase_training_support', phase)
        with self.assertRaisesRegex(ValueError, 'SUPPORT_CHANGED'):
            self.diagnose()
        write(self.v2 / 'model/report.json', original); seal(self.v2 / 'model')
        self.rewrite_model(self.candidate, 'source_v2_model_ready_sha256', '0' * 64)
        with self.assertRaisesRegex(ValueError, 'CANDIDATE_SOURCE'):
            self.diagnose(candidate_run=self.candidate)

    def test_output_new_only_and_candidate_diagnostic_child_allowed(self):
        with self.assertRaisesRegex(ValueError, 'OVERLAPS'):
            self.diagnose(output_dir=self.v2 / 'new-output')
        child = self.candidate / 'diagnostics'
        self.diagnose(candidate_run=self.candidate, output_dir=child)
        self.assertTrue((child / 'diagnosis.json').exists())
        with self.assertRaisesRegex(FileExistsError, 'NEW_OUTPUT'):
            self.diagnose(candidate_run=self.candidate, output_dir=child)

    def test_wrong_label_schema_rejected(self):
        dataset = self.reference / 'dataset'; changed = copy.deepcopy(self.meta)
        changed['labels'] = self.labels[::-1]; seal(dataset, changed)
        with self.assertRaisesRegex(ValueError, 'SCHEMA'):
            self.diagnose()

    def test_unsafe_numpy_object_archive_cannot_load_pickle(self):
        root = self.v2 / 'model'
        np.savez_compressed(root / 'validation_scores.npz', scores=np.asarray([{'not': 'numeric'}], dtype=object),
                            labels=np.asarray(self.labels))
        seal(root)
        with self.assertRaisesRegex(ValueError, 'Object arrays'):
            self.diagnose()

    def test_candidate_changed_other_setting_or_parent_silver_rejected(self):
        config = d.read(self.candidate / 'run.json'); config['settings']['epochs'] = 99
        write(self.candidate / 'run.json', config)
        write(self.candidate / 'RUN_SHA256.json', {'run_json_sha256': d.file_hash(self.candidate / 'run.json')})
        report = d.read(self.candidate / 'model/report.json')
        report.update(settings=config['settings'], run_sha256=d.file_hash(self.candidate / 'run.json'))
        write(self.candidate / 'model/report.json', report); seal(self.candidate / 'model')
        with self.assertRaisesRegex(ValueError, 'SINGLE_CAP5_CHANGE'):
            self.diagnose(candidate_run=self.candidate)


if __name__ == '__main__':
    unittest.main()
