"""Saved-prediction diagnostic safety and attribution tests; stdlib only."""
import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

TOOL = Path(__file__).resolve().parents[1] / 'diagnose_review_validation.py'
spec = importlib.util.spec_from_file_location('diagnostic_tool', TOOL)
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(d.canonical(value) + '\n', encoding='utf-8')


def rows(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(d.canonical(row) + '\n' for row in records), encoding='utf-8')


def seal(root, metadata=None):
    files = {str(path.relative_to(root)): d.digest(path.read_bytes()) for path in sorted(root.rglob('*'))
             if path.is_file() and path.name != 'READY.json'}
    write(root / 'READY.json', {'metadata': metadata or {}, 'files': files})


class DiagnosticToolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.reference = self.root / 'reference'
        self.nli = self.root / 'nli'
        self.steam = self.root / 'steam'
        self.output = self.root / 'diagnosis'
        self.labels = ['SOUND.MUSIC::긍정', 'SOUND.MUSIC::부정', 'SOUND.SFX::긍정', 'STORY.PLOT::부정']
        self.train = [self.record('train-' + str(i), 'train-game', value) for i, value in enumerate(
            ([self.labels[0]], [self.labels[2]], []))]
        self.validation = [self.record('validation-' + str(i), 'val-game', value) for i, value in enumerate(
            ([self.labels[0]], [], [self.labels[3]], [self.labels[0], self.labels[2]]))]
        self.metadata = {'source_format': 'youtopia-training-export-r3', 'synthetic': True,
                         'labels': self.labels, 'label_schema_sha256': d.digest(d.canonical(self.labels)),
                         'label_to_id_sha256': d.digest(d.canonical({label: i for i, label in enumerate(self.labels)})),
                         'base_sha256': 'b' * 64, 'split_counts': {'train': 3, 'validation': 4, 'test': 999}}
        dataset = self.reference / 'dataset'
        rows(dataset / 'train.jsonl', self.train)
        rows(dataset / 'validation.jsonl', self.validation)
        (dataset / 'test.jsonl').write_text('MUST NEVER PARSE THIS FINAL TEST')
        (dataset / 'source-inventory.jsonl').write_text('MUST NEVER PARSE INVENTORY')
        seal(dataset, self.metadata)
        self.dataset_hash = d.file_hash(dataset / 'READY.json')
        write(self.reference / 'run.json', {'seeds': [42]})
        original = [{self.labels[1]}, {self.labels[2]}, {self.labels[2]}, {self.labels[0]}]
        tfidf = [{self.labels[0]}, {self.labels[2]}, set(), {self.labels[2]}]
        model = self.reference / 'experiment/full-42'
        self.make_model(model, original)
        self.make_model(self.reference / 'experiment/tfidf-42', tfidf, kind='tfidf')
        entries = [{'path': kind + '-42', 'kind': kind, 'seed': 42,
                    'artifact_sha256': d.file_hash(self.reference / 'experiment' / (kind + '-42') / 'READY.json')}
                   for kind in ('full', 'tfidf')]
        write(self.reference / 'experiment/selection.json', {'dataset_sha256': self.dataset_hash,
            'test_used_for_selection': False, 'experiments': entries})
        seal(self.reference / 'experiment')
        self.original_ready = d.file_hash(model / 'READY.json')
        for run, task, predictions in ((self.nli, 'nli', [set(r['labels']) for r in self.validation]),
                                       (self.steam, 'steam', [{self.labels[0]}, set(), {self.labels[3]}, {self.labels[0]}])):
            write(run / 'run.json', {'task': task, 'reference_run': str(self.reference),
                                    'identity': {'dataset_sha256': self.dataset_hash,
                                                 'reference_full_sha256': self.original_ready}})
            write(run / 'RUN_SHA256.json', {'run_json_sha256': d.file_hash(run / 'run.json')})
            self.make_model(run / 'downstream', predictions, task=task)
            original_report = d.read(model / 'report.json')
            after_report = d.read(run / 'downstream/report.json')
            write(run / 'comparison/comparison.json', {'task': task, 'dataset_sha256': self.dataset_hash,
                'reference_full_sha256': self.original_ready, 'downstream_sha256': d.file_hash(run / 'downstream/READY.json'),
                'final_test_inference_performed': False,
                'reference': self.compact(original_report), 'after_auxiliary': self.compact(after_report)})
            seal(run / 'comparison')

    def tearDown(self):
        self.tmp.cleanup()

    def record(self, key, game, labels):
        text = 'Private validation example ' + key
        return {'key': key, 'appid': game, 'text': text, 'text_sha256': d.digest(text), 'labels': list(labels)}

    def make_model(self, root, predictions, kind='full', task=None):
        gold = [set(row['labels']) for row in self.validation]
        value = d.metrics(gold, predictions, self.labels)
        report = {'kind': kind, 'seed': 42, 'dataset': self.metadata, 'dataset_sha256': self.dataset_hash,
                  'test_used_for_selection': False, 'validation': value, 'best_epoch': 2, 'epochs_run': 2,
                  'training_positive_support': [sum(label in row['labels'] for row in self.train) for label in self.labels],
                  'epochs_requested': 2, 'threshold': .5,
                  'threshold_candidates': [{'threshold': .3, 'metrics': value}, {'threshold': .5, 'metrics': value}]}
        if task:
            report['encoder_initialization'] = {'schema': 'review-encoder-transfer-v1', 'auxiliary_task': task,
                'parent_base_sha256': self.metadata['base_sha256'], 'target_dataset_sha256': self.dataset_hash,
                'auxiliary_head_transferred': False, 'new_task_head': True}
        write(root / 'report.json', report)
        rows(root / 'validation_predictions.jsonl', [{'key': row['key'], 'text_sha256': row['text_sha256'],
            'split': 'validation', 'gold': row['labels'], 'predicted': sorted(predicted)}
            for row, predicted in zip(self.validation, predictions)])
        write(root / 'history.json', [{'epoch': epoch, 'train_bce': .8 - epoch * .1,
            'validation_weighted_bce': .8 - epoch * .05, 'validation_macro_f1': value['macro_f1_all_labels_zero_division_0'],
            'validation_micro_f1': value['micro_f1'], 'threshold': .5} for epoch in (1, 2)])
        (root / 'model.safetensors').write_bytes(b'NEVER OPEN THESE WEIGHTS')
        seal(root)

    def compact(self, report):
        m = report['validation']
        return {'macro_f1': m['macro_f1_all_labels_zero_division_0'], 'micro_f1': m['micro_f1'],
                'precision': m['precision'], 'recall': m['recall'], 'tp': m['tp'], 'fp': m['fp'], 'fn': m['fn']}

    def snapshot(self):
        return {str(path): d.digest(path.read_bytes()) for source in (self.reference, self.nli, self.steam)
                for path in source.rglob('*') if path.is_file()}

    def run_diagnostic(self, **kwargs):
        return d.diagnose(self.reference, self.nli, self.steam, self.output, **kwargs)

    def test_full_audit_recomputes_errors_and_never_reads_final_inventory_or_weights(self):
        before = self.snapshot()
        original_open = Path.open
        original_read = Path.read_text
        accessed = []
        def guarded_open(path, *args, **kwargs):
            self.assertNotIn(path.name, d.FORBIDDEN)
            accessed.append(path)
            return original_open(path, *args, **kwargs)
        def guarded_read(path, *args, **kwargs):
            self.assertNotIn(path.name, d.FORBIDDEN)
            return original_read(path, *args, **kwargs)
        with patch.object(Path, 'open', guarded_open), patch.object(Path, 'read_text', guarded_read):
            result = self.run_diagnostic()
        self.assertEqual(before, self.snapshot())
        self.assertEqual(result['support']['registered_outputs'], 4)
        self.assertEqual(result['support']['validation_observed_outputs'], 3)
        self.assertEqual(result['support']['validation_macro_all_perfect_prediction_ceiling'], .75)
        model = result['models']['original_full']
        self.assertEqual((model['tp'], model['fp'], model['fn']), (1, 3, 3))
        self.assertEqual(model['error_types']['fp_partition']['opposite_polarity_same_leaf'], 1)
        self.assertEqual(model['error_types']['fp_partition']['on_no_concrete_evaluation_review'], 1)
        self.assertEqual(model['error_types']['fn_partition']['parent_not_predicted'], 1)
        self.assertEqual(model['error_types']['fn_partition']['same_parent_leaf_missed'], 1)
        self.assertEqual(model['projections_diagnostic_only']['leaf_presence']['micro_f1'], .5)
        self.assertEqual(result['paired_vs_original_full']['nli_auxiliary']['correct_cells_gained'], 3)
        self.assertFalse(result['scope']['final_test_opened'])
        self.assertLess(len(d.canonical(result).encode()), 20000)
        self.assertNotIn('Private validation example', d.canonical(result))
        self.assertNotIn('validation-0', d.canonical(result))
        full = d.read(self.output / 'diagnosis.json')
        self.assertEqual(len(full['models']['original_full']['threshold_diagnostic']['cached_candidates']), 2)
        self.assertTrue(full['models']['original_full']['history_diagnostic']['selected_at_requested_budget_cap'])
        self.assertTrue(any('text' in row for row in d.rows(self.output / 'validation_cases.jsonl')))

    def test_source_text_requires_explicit_stdout_option_and_private_omission_works(self):
        result = self.run_diagnostic(include_case_text=True, no_source_text=True)
        # Perfect NLI has no error case to preview; up to one per condition.
        self.assertEqual(len(result['requested_case_text_previews']), 3)
        self.assertTrue(all('key' not in row for row in result['requested_case_text_previews']))
        self.assertTrue(all('text' not in row for row in d.rows(self.output / 'validation_cases.jsonl')))

    def test_changed_used_bytes_are_rejected_before_output(self):
        path = self.reference / 'experiment/full-42/validation_predictions.jsonl'
        with path.open('a') as stream:
            stream.write('\n')
        with self.assertRaisesRegex(ValueError, 'HASH'):
            self.run_diagnostic()
        self.assertFalse(self.output.exists())

    def test_resealed_wrong_prediction_key_or_gold_is_rejected(self):
        model = self.nli / 'downstream'
        for field, value in (('key', 'unknown-review'), ('gold', []), ('text_sha256', '0' * 64)):
            original = d.rows(model / 'validation_predictions.jsonl')
            changed = copy.deepcopy(original); changed[0][field] = value
            rows(model / 'validation_predictions.jsonl', changed); seal(model)
            comparison = d.read(self.nli / 'comparison/comparison.json')
            comparison['downstream_sha256'] = d.file_hash(model / 'READY.json')
            write(self.nli / 'comparison/comparison.json', comparison); seal(self.nli / 'comparison')
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'KEY_SET|ALIGNMENT'):
                self.run_diagnostic()
            self.assertFalse(self.output.exists())
            rows(model / 'validation_predictions.jsonl', original); seal(model)

    def test_resealed_wrong_metrics_do_not_pass(self):
        model = self.steam / 'downstream'
        report = d.read(model / 'report.json'); report['validation']['micro_f1'] = .9
        write(model / 'report.json', report); seal(model)
        comparison = d.read(self.steam / 'comparison/comparison.json')
        comparison['downstream_sha256'] = d.file_hash(model / 'READY.json')
        write(self.steam / 'comparison/comparison.json', comparison); seal(self.steam / 'comparison')
        with self.assertRaisesRegex(ValueError, 'METRIC'):
            self.run_diagnostic()
        self.assertFalse(self.output.exists())

    def test_output_overwrite_and_input_nesting_are_rejected(self):
        self.run_diagnostic()
        with self.assertRaises(FileExistsError):
            self.run_diagnostic()
        for source in (self.reference, self.nli, self.steam):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, 'OVERLAP'):
                d.diagnose(self.reference, self.nli, self.steam, source / 'new-diagnostic')

    def test_used_reader_rejects_explicit_final_or_weight_requests(self):
        for name in d.FORBIDDEN:
            with self.subTest(name=name), self.assertRaises(ValueError):
                d.used(self.reference / 'dataset', name)


if __name__ == '__main__':
    unittest.main()
