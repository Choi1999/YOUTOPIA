"""Synthetic cached-label comparisons; never real review bodies or inference."""
import builtins
import copy
import importlib.util
from pathlib import Path
import socket
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('open_comparison_test', HERE.parent / 'compare_review_open_models.py')
r = importlib.util.module_from_spec(spec); spec.loader.exec_module(r)
spec = importlib.util.spec_from_file_location('open_comparison_parent_fixture', HERE / 'test_compare_review_parent_api_validation.py')
f = importlib.util.module_from_spec(spec); spec.loader.exec_module(f)
TAXONOMY = HERE.parents[1] / 'ml/reviews/taxonomy.json'


class OpenModelComparisonTest(unittest.TestCase):
    def setUp(self):
        self.base = f.ParentAPIComparisonTest(); self.base.setUp()
        self.root = self.base.root; self.runs = self.base.runs
        self.patch = patch.object(r.s, 'DATASET_SHA256', self.base.dataset_hash); self.patch.start()
        self.qwen = self.root / 'qwen'; self.steam = self.root / 'steam'
        self.new = {'qwen3_4b_prompt': self.qwen, 'steamgauge_parent_transfer': self.steam}
        self.mapping = self.base.fixture.mapping
        self.expected = {'dataset_sha256': self.base.dataset_hash, 'taxonomy_sha256': r.s.TAXONOMY_SHA256,
                         'v1_ready_sha256': self.base.fixture.anchors['V1'],
                         'validation_sha256': self.base.validation_hash}
        self.create('qwen3_4b_prompt'); self.create('steamgauge_parent_transfer')

    def tearDown(self):
        self.patch.stop(); self.base.tearDown()

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(r.s.canonical(value) + '\n', encoding='utf-8')

    def seal(self, condition):
        root = self.new[condition]; schema = r.SPECS[condition]['schema']
        self.write(root / 'READY.json', {'schema': schema, 'files': {
            str(p.relative_to(root)): r.s.digest(p.read_bytes())
            for p in sorted(root.rglob('*')) if p.is_file() and p.parent != root / 'run' and p.name != 'READY.json'}})
        report = r.s.parse((root / 'run/report.json').read_text())
        report['run_sha256'] = r.s.digest((root / 'run.json').read_bytes())
        self.write(root / 'run/report.json', report)
        self.write(root / 'run/READY.json', {'schema': schema, 'files': {
            p.name: r.s.digest(p.read_bytes()) for p in sorted((root / 'run').iterdir())
            if p.is_file() and p.name != 'READY.json'}})

    def create(self, condition):
        root = self.new[condition]; (root / 'run').mkdir(parents=True)
        spec = r.SPECS[condition]; model_id, revision = next(iter(spec['models'].items()))
        ids = copy.deepcopy(self.expected)
        config = {'schema': spec['schema'], 'condition': condition,
                  'model': {'model_id': model_id, 'revision': revision}, 'identities': ids,
                  'code_identity': {'synthetic_runner.py': 'a' * 64}, 'synthetic': True,
                  'api_requests': 0, 'training_executed': False, 'final_test_opened': False}
        if condition == 'qwen3_4b_prompt':
            chosen = self.base.conditions[1]
            ids.update(api_run_sha256=r.s.digest((self.base.api / 'run.json').read_bytes()),
                       api_plan_ready_sha256=self.base.run['plan_ready_sha256'],
                       keyset_sha256=self.base.key_hash, gold_sha256=self.base.gold_hash,
                       instructions_sha256=chosen['instructions_sha256'], definition_view_sha256=self.base.view_hash)
            config.update(source_api_condition='openai_prompt', generation={'greedy': True})
            self.write(root / 'inputs/model_manifest.json', {'model_id': model_id, 'revision': revision,
                'cache_ready_sha256': 'b' * 64, 'files': {'model.safetensors': {'sha256': 'c' * 64, 'bytes': 1}}})
        else:
            config['model'] = model_id; config['revision'] = revision
            config['source_mapping'] = {'policy_version': 'steamgauge-mechanical-claims-parent-union-v1',
                                       'subject_parent': r.SUBJECT_PARENT, 'unsupported_parents': ['CHARACTER']}
            config['source_mapping_sha256'] = r.s.digest(r.s.canonical(config['source_mapping']))
            config['model_files'] = {'model.onnx': r.STEAM_ONNX_PINS[model_id], 'reader.json': 'd' * 64, 'tokenizer.json': 'e' * 64}
        report = {**config, 'model': {'model_id': model_id, 'revision': revision}, 'stage': 'run',
                  'status': 'PASS', 'label_space': spec['label_space'], 'mocked_engine': True,
                  'gpu_inference_executed': False, 'model_inference_executed': False,
                  'planned_reviews': 99, 'successful_reviews': 99, 'coverage': 1.}
        if condition.startswith('steam'):
            report['unsupported_parents'] = ['CHARACTER']
        self.write(root / 'run.json', config); self.write(root / 'run/report.json', report)
        rows = []
        for item, pred in zip(self.base.validation, self.base.fixture.pred):
            predicted = sorted(pred if spec['label_space'] == 'leaf146' else {self.mapping[x] for x in pred})
            rows.append({'key': item['key'], 'text_sha256': item['text_sha256'], 'split': 'validation',
                         'gold': item['labels'], 'predicted': predicted, 'ok': True, 'status': 'SUCCESS', 'error_code': None})
        self.write_rows(condition, rows)
        self.seal(condition)

    def rows(self, condition):
        return [r.s.parse(x) for x in (self.new[condition] / 'run/validation_predictions.jsonl').read_text().splitlines()]

    def write_rows(self, condition, rows):
        (self.new[condition] / 'run/validation_predictions.jsonl').write_text(''.join(r.s.canonical(x) + '\n' for x in rows))

    def fail(self, condition, index):
        rows = self.rows(condition); rows[index].update(ok=False, predicted=None, status='FAILED', error_code='INVALID_OUTPUT_LABELS')
        self.write_rows(condition, rows)
        path = self.new[condition] / 'run/report.json'; report = r.s.parse(path.read_text())
        count = sum(x['ok'] for x in rows); report.update(successful_reviews=count, coverage=count / 99, status='PARTIAL_FAILURE')
        self.write(path, report); self.seal(condition)

    def compare(self):
        return r.compare(self.base.api, self.runs, self.qwen, self.steam, TAXONOMY,
                         self.base.fixture.anchors, require_real=False)

    def test_nine_conditions_same_99_without_bodies_weights_runtime_network_or_mutation(self):
        original_open = Path.open; original_import = builtins.__import__
        before = r.s.digest((self.base.api / 'budget.sqlite').read_bytes())
        def guard(path, *args, **kwargs):
            if Path(path).name in {'test.jsonl', 'train.jsonl', 'validation.json', 'validation.jsonl',
                                   'source-inventory.jsonl', 'model.onnx', 'model.safetensors'}:
                raise AssertionError('FORBIDDEN BODY/GOLD/WEIGHT READ')
            return original_open(path, *args, **kwargs)
        def no_runtime(name, *args, **kwargs):
            if name.split('.')[0] in ('torch', 'transformers', 'onnxruntime', 'sklearn'):
                raise AssertionError('MODEL RUNTIME FORBIDDEN')
            return original_import(name, *args, **kwargs)
        with patch.object(Path, 'open', guard), patch.object(builtins, '__import__', no_runtime), \
                patch.object(socket, 'socket', side_effect=AssertionError('NETWORK FORBIDDEN')):
            result = self.compare()
        self.assertEqual(len(result['conditions']), 9)
        self.assertEqual(result['common_successful_subset']['reviews'], 99)
        for row in result['conditions']:
            self.assertEqual(row['common_subset_parent_24']['reviews'], 99)
            self.assertEqual(row['common_subset_parent_24']['label_count'], 24)
            self.assertEqual((row['common_subset_parent_24']['tp'], row['common_subset_parent_24']['fp'], row['common_subset_parent_24']['fn']), (5, 1, 0))
        steam = result['conditions'][-1]
        self.assertIsNone(steam['leaf_146']); self.assertIsNone(steam['common_subset_leaf_146'])
        self.assertEqual(steam['unsupported_parents'], ['CHARACTER'])
        self.assertIsNone(steam['estimated_usage_cost_usd'])
        self.assertEqual(before, r.s.digest((self.base.api / 'budget.sqlite').read_bytes()))

    def test_api_failure_and_qwen_failure_produce_same_common_97_preserve_api_reference_98(self):
        records = copy.deepcopy(self.base.records)
        records[286].update(ok=False, labels=None, error_code='INVALID_OUTPUT_LABELS', unknown_charge=True)
        self.base.populate(records); self.fail('qwen3_4b_prompt', 0)
        result = self.compare()
        self.assertEqual(result['api_only_common_successful_subset_reference']['reviews'], 98)
        self.assertEqual(result['common_successful_subset']['reviews'], 97)
        for row in result['conditions']:
            self.assertEqual(row['common_subset_parent_24']['reviews'], 97)
        qwen = result['conditions'][-2]
        self.assertEqual(qwen['successes'], 98); self.assertEqual(qwen['coverage'], 98 / 99)
        self.assertIsNone(qwen['parent_24']); self.assertIsNone(qwen['leaf_146'])
        self.assertEqual(qwen['successful_subset_parent_24']['reviews'], 98)
        self.assertEqual(qwen['errors'], {'INVALID_OUTPUT_LABELS': 1})
        for row in result['conditions']:
            if row['family'] == 'api':
                self.assertEqual(row['full_cohort_reviews'], 99)
                self.assertEqual(row['usage_cost_estimated_calls'], 99)

    def test_unsupported_character_parent_stays_in_gold_and_false_negative_denominator(self):
        condition = 'steamgauge_parent_transfer'
        validation = copy.deepcopy(self.base.validation)
        validation[0]['labels'] = ['CHARACTER.APPEARANCE::긍정']
        rows = self.rows(condition)
        rows[0].update(gold=validation[0]['labels'], predicted=[])
        self.write_rows(condition, rows); self.seal(condition)
        row, predictions = r.load_open_run(self.steam, condition, validation, self.mapping,
                                            self.expected, self.base.plan, require_real=False)
        metric = next(x for x in row['parent_24']['per_label'] if x['label'] == 'CHARACTER::긍정')
        self.assertEqual((metric['support'], metric['tp'], metric['fn']), (1, 0, 1))
        self.assertEqual(predictions[validation[0]['key']], set())

    def test_zero_successes_have_zero_coverage_and_null_metrics_for_common_comparison(self):
        condition = 'qwen3_4b_prompt'; rows = self.rows(condition)
        for row in rows:
            row.update(ok=False, predicted=None, status='FAILED', error_code='INPUT_LIMIT_EXCEEDED')
        self.write_rows(condition, rows)
        path = self.qwen / 'run/report.json'; report = r.s.parse(path.read_text())
        report.update(successful_reviews=0, coverage=0., status='PARTIAL_FAILURE')
        self.write(path, report); self.seal(condition)
        result = self.compare()
        self.assertEqual(result['common_successful_subset']['reviews'], 0)
        self.assertEqual(result['conditions'][-2]['coverage'], 0.)
        self.assertIsNone(result['conditions'][-2]['successful_subset_parent_24'])
        for row in result['conditions']:
            self.assertIsNone(row['common_subset_parent_24'])

    def test_missing_and_unsealed_runs_are_pending_not_empty_success(self):
        self.qwen = self.root / 'not_uploaded'
        (self.steam / 'run/READY.json').unlink()
        result = self.compare()
        self.assertEqual([x['status'] for x in result['conditions'][-2:]], ['NOT_FOUND', 'INCOMPLETE'])
        self.assertEqual(result['common_successful_subset']['reviews'], 0)
        for row in result['conditions']:
            self.assertIsNone(row['common_subset_parent_24'])
        self.assertEqual(result['conditions'][0]['parent_24']['reviews'], 99)

    def test_failed_row_must_not_have_empty_predictions(self):
        self.fail('qwen3_4b_prompt', 0)
        rows = self.rows('qwen3_4b_prompt'); rows[0]['predicted'] = []
        self.write_rows('qwen3_4b_prompt', rows); self.seal('qwen3_4b_prompt')
        with self.assertRaisesRegex(ValueError, 'FAILURE_CANNOT_BECOME_EMPTY'):
            self.compare()

    def test_unregistered_parent_duplicates_wrong_gold_split_and_text_are_rejected(self):
        for field, value in (('predicted', ['INVENTED::긍정']), ('predicted', ['SOUND::긍정', 'SOUND::긍정']),
                             ('gold', []), ('split', 'test'), ('text_sha256', 'a' * 64)):
            with self.subTest(field=field, value=value):
                rows = self.rows('steamgauge_parent_transfer'); original = copy.deepcopy(rows)
                rows[0][field] = value; self.write_rows('steamgauge_parent_transfer', rows); self.seal('steamgauge_parent_transfer')
                with self.assertRaises(ValueError):
                    self.compare()
                self.write_rows('steamgauge_parent_transfer', original); self.seal('steamgauge_parent_transfer')

    def test_model_revision_source_mapping_and_dataset_drift_rejected(self):
        for field, value in (('model', {'model_id': 'Qwen/Qwen3-4B-Instruct-2507', 'revision': '0' * 40}),
                             ('identities', {**self.expected, 'dataset_sha256': 'f' * 64})):
            path = self.qwen / 'run/report.json'; before = r.s.parse(path.read_text()); changed = copy.deepcopy(before)
            changed[field] = value; self.write(path, changed); self.seal('qwen3_4b_prompt')
            with self.assertRaisesRegex(ValueError, 'LINEAGE_CHANGED'):
                self.compare()
            self.write(path, before); self.seal('qwen3_4b_prompt')
        path = self.steam / 'run/report.json'; changed = r.s.parse(path.read_text())
        changed['source_mapping']['subject_parent']['story'] = 'CHARACTER'
        self.write(path, changed); self.seal('steamgauge_parent_transfer')
        with self.assertRaisesRegex(ValueError, 'MAPPING_OR_MODEL_CHANGED'):
            self.compare()

    def test_unsealed_prediction_change_and_review_missing_rejected(self):
        path = self.qwen / 'run/validation_predictions.jsonl'; original = path.read_bytes()
        path.write_bytes(original + b'\n')
        with self.assertRaisesRegex(ValueError, 'SEALED_OPEN_MODEL_MEMBER_CHANGED'):
            self.compare()
        path.write_bytes(original); rows = self.rows('qwen3_4b_prompt')
        self.write_rows('qwen3_4b_prompt', rows[:-1]); self.seal('qwen3_4b_prompt')
        with self.assertRaisesRegex(ValueError, 'UNCHANGED_99'):
            self.compare()

    def test_private_output_contains_no_review_keys_and_refuses_overwrite_or_nested_inputs(self):
        result = self.compare(); output = self.root / 'comparison'
        r.save(result, output, self.base.api, self.runs, self.qwen, self.steam)
        for path in output.iterdir():
            self.assertNotIn('synthetic-fixture-', path.read_text(encoding='utf-8-sig'))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(output.stat().st_mode & 0o777, 0o700)
        self.assertIn('common_subset_parent_24', (output / 'summary.csv').read_text(encoding='utf-8-sig'))
        for destination in (output, self.qwen / 'comparison'):
            with self.assertRaisesRegex(ValueError, 'NEW_PRIVATE_OUTPUT'):
                r.save(result, destination, self.base.api, self.runs, self.qwen, self.steam)


if __name__ == '__main__':
    unittest.main()
