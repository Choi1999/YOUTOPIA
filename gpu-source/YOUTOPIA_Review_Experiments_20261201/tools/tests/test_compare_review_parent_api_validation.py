"""Synthetic sealed local/API artifacts. No credentials, HTTP, weights or gold bodies."""
import builtins
import copy
import importlib.util
from pathlib import Path
import socket
import sqlite3
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('parent_api_adapter_test', HERE.parent / 'compare_review_parent_api_validation.py')
r = importlib.util.module_from_spec(spec); spec.loader.exec_module(r)
spec = importlib.util.spec_from_file_location('parent_api_local_artifact_fixture', HERE / 'test_parent_scoring_artifacts.py')
f = importlib.util.module_from_spec(spec); spec.loader.exec_module(f)
TAXONOMY = HERE.parents[1] / 'ml/reviews/taxonomy.json'


class ParentAPIComparisonTest(unittest.TestCase):
    def setUp(self):
        self.fixture = f.ArtifactScoringTest(); self.fixture.setUp()
        self.root = self.fixture.root; self.runs = self.fixture.runs
        self.dataset = self.root / 'dataset'; self.dataset.mkdir()
        self.api = self.root / 'api'; self.api.mkdir(); (self.api / 'inputs').mkdir()
        self.fixture.meta['label_schema_sha256'] = r.s.digest(r.s.canonical(self.fixture.labels))
        self.fixture.meta['steam_in_model_input'] = False
        self.validation_hash = r.s.digest('FORBIDDEN VALIDATION BODY FILE')
        self.write(self.dataset / 'READY.json', {'metadata': self.fixture.meta, 'files': {'validation.jsonl': self.validation_hash}})
        self.dataset_hash = r.s.digest((self.dataset / 'READY.json').read_bytes())
        self.patches = [patch.object(r.s, 'DATASET_SHA256', self.dataset_hash),
                        patch.object(f.s, 'DATASET_SHA256', self.dataset_hash)]
        for item in self.patches:
            item.start()
        self.policy = {'version': 'review-label-description-view-v2', 'synthetic': True}
        self.descriptions = [{'leaf_id': code, 'text': 'synthetic generic description ' + code}
                             for code in dict.fromkeys(label.split('::')[0] for label in self.fixture.labels)]
        self.fixture.anchors = {}
        for family in ('V1', 'V2', 'cap5'):
            self.fixture.create(family, self.fixture.pred)
            model = self.runs[family] / 'model'
            self.write(model / 'descriptions.json', self.descriptions)
            report = r.s.parse((model / 'report.json').read_text())
            report['description_rendering_policy'] = self.policy
            self.write(model / 'report.json', report); self.fixture.seal(family)
        self.validation = [{'key': 'synthetic-fixture-' + str(i), 'text_sha256': r.s.digest('synthetic-body-' + str(i)),
                            'labels': sorted(gold)} for i, gold in enumerate(self.fixture.gold)]
        self.view_hash = r.s.digest(r.s.canonical(self.descriptions))
        self.key_hash = r.s.digest(r.s.canonical([row['key'] for row in self.validation]))
        self.gold_hash = r.s.digest(r.s.canonical(self.validation))
        self.config = r.s.parse((HERE.parent / 'review_api_validation_config.example.json').read_text())
        self.config['models'] = {'openai': 'synthetic-openai', 'gemini': 'synthetic-gemini'}
        self.config['max_calls'] = 396
        self.conditions = []
        for identity, (provider, feature) in r.a.CONDITIONS.items():
            prompt = 'synthetic prompt ' + feature
            self.conditions.append({'id': identity, 'provider': provider, 'feature': feature,
                                    'model': self.config['models'][provider], 'instructions': prompt,
                                    'instructions_sha256': r.s.digest(prompt)})
        self.plan = {'schema': 'review-api-validation-plan-v1', 'conditions': self.conditions,
                     'definition_view_sha256': self.view_hash, 'definition_view_policy': self.policy,
                     'dataset_sha256': self.dataset_hash, 'validation_sha256': self.validation_hash,
                     'keyset_sha256': self.key_hash, 'gold_sha256': self.gold_hash,
                     'labels': self.fixture.labels, 'label_schema_sha256': self.fixture.meta['label_schema_sha256'],
                     'validation_reviews': 99, 'synthetic': True, 'final_test_opened': False}
        self.entries, self.records = [], []
        for row in self.validation:
            for condition in self.conditions:
                entry = {'condition': condition['id'], 'provider': condition['provider'],
                         'requested_model': condition['model'], 'key': row['key'], 'text_sha256': row['text_sha256'],
                         'gold': row['labels'], 'gold_sha256': r.s.digest(r.s.canonical(row['labels'])),
                         'prompt_sha256': condition['instructions_sha256'], 'definition_view_sha256': self.view_hash}
                entry['call_id'] = r.s.digest(r.s.canonical({'dataset': self.dataset_hash, 'keyset': self.key_hash, **entry}))
                entry['reserved_estimated_usd'] = .01
                self.entries.append(entry)
                self.records.append(self.record(entry))
        self.write(self.api / 'inputs/config.json', self.config)
        self.write(self.api / 'inputs/plan.json', self.plan)
        self.write(self.api / 'inputs/descriptions.json', self.descriptions)
        self.write(self.api / 'inputs/input_plan.json', self.entries)
        (self.api / 'inputs/validation.json').write_bytes(b'FORBIDDEN RAW VALIDATION')
        self.run = {'schema': r.a.SCHEMA, 'dataset': str(self.dataset), 'dataset_sha256': self.dataset_hash,
                    'validation_sha256': self.validation_hash, 'labels': self.fixture.labels,
                    'label_schema_sha256': self.fixture.meta['label_schema_sha256'], 'synthetic': True,
                    'keyset_sha256': self.key_hash, 'gold_sha256': self.gold_hash, 'final_test_opened': False,
                    'code_identity': {'api_runner_sha256': r.s.digest(Path(r.a.__file__).read_bytes())},
                    **{key: value for key, value in self.config.items() if key != 'schema'}}
        self.seal_plan()
        self.write(self.api / 'budget.sqlite.receipt.json', {'schema': 'review-api-budget-v1', 'uuid': 'synthetic-uuid', 'max_calls': 396})
        self.write(self.api / 'budget_binding.json', {'uuid': 'synthetic-uuid', 'max_calls': 396,
                                                    'plan_ready_sha256': self.run['plan_ready_sha256']})
        self.seal_run()
        connection = sqlite3.connect(self.api / 'budget.sqlite')
        connection.execute('CREATE TABLE metadata (uuid TEXT NOT NULL, max_calls INTEGER NOT NULL)')
        connection.execute('INSERT INTO metadata VALUES (?,?)', ('synthetic-uuid', 396))
        connection.execute('CREATE TABLE requests (id TEXT PRIMARY KEY, status TEXT NOT NULL, result TEXT)')
        connection.commit(); connection.close()
        self.populate(self.records)

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.fixture.tearDown()

    @staticmethod
    def write(path, value):
        path.write_text(r.s.canonical(value) + '\n', encoding='utf-8')

    def record(self, entry):
        usage = {'input_tokens': 100, 'output_tokens': 5, 'cached_input_tokens': 20,
                 'cache_write_30m_tokens': 0, 'cache_write_12h_tokens': 0, 'cache_write_tokens_unallocated': 0,
                 'reasoning_output_tokens': 0, 'thoughts_output_tokens': 0, 'total_tokens': 105,
                 'assumed_zero_fields': [], 'invalid_fields': []}
        estimate, status = r.a._cost_estimate(entry['provider'], usage, self.config['pricing_usd'][entry['provider']])
        index = int(entry['key'].split('-')[-1])
        return {**entry, 'ok': True, 'labels': sorted(self.fixture.pred[index]),
                'mocked_provider': True, 'response_model': 'synthetic-' + entry['provider'] + '-version',
                'usage': usage, 'cost_estimation_status': status, 'estimated_usage_cost_usd': estimate,
                'actual_cost_usd': None, 'unknown_charge': False, 'latency_seconds': .1}

    def populate(self, records, unknown=()):
        connection = sqlite3.connect(self.api / 'budget.sqlite')
        connection.execute('DELETE FROM requests')
        connection.executemany('INSERT INTO requests VALUES (?,?,?)',
            [(row['call_id'], 'COMPLETE' if row['ok'] else 'FAILED', r.s.canonical(row)) for row in records]
            + [(identity, 'RESERVED', None) for identity in unknown])
        connection.commit(); connection.close()

    def seal_plan(self):
        files = {path.name: r.s.digest(path.read_bytes()) for path in (self.api / 'inputs').iterdir() if path.name != 'READY.json'}
        self.write(self.api / 'inputs/READY.json', {'files': files})
        self.run['plan_ready_sha256'] = r.s.digest((self.api / 'inputs/READY.json').read_bytes())

    def seal_run(self):
        self.run['budget_receipt_sha256'] = r.s.digest((self.api / 'budget.sqlite.receipt.json').read_bytes())
        self.run['budget_binding_sha256'] = r.s.digest((self.api / 'budget_binding.json').read_bytes())
        self.write(self.api / 'run.json', self.run)
        self.write(self.api / 'RUN_SHA256.json', {'run_json_sha256': r.s.digest((self.api / 'run.json').read_bytes())})

    def reseal_changed_plan(self):
        self.seal_plan()
        binding = r.s.parse((self.api / 'budget_binding.json').read_text())
        binding['plan_ready_sha256'] = self.run['plan_ready_sha256']
        self.write(self.api / 'budget_binding.json', binding); self.seal_run()

    def compare(self):
        return r.compare(self.api, self.runs, TAXONOMY, self.fixture.anchors, require_real=False)

    def test_all_conditions_same_99_parent_projection_without_forbidden_reads_or_mutation(self):
        original_open = Path.open; original_import = builtins.__import__; seen = []
        before = r.s.digest((self.api / 'budget.sqlite').read_bytes())
        def guard(path, *args, **kwargs):
            path = Path(path); seen.append(path.name)
            if path.name in {'test.jsonl', 'train.jsonl', 'validation.json', 'validation.jsonl',
                              'source-inventory.jsonl', 'reviews_001_1000.jsonl', 'model.safetensors'}:
                raise AssertionError('FORBIDDEN BODY/GOLD/WEIGHT READ')
            return original_open(path, *args, **kwargs)
        def no_gpu(name, *args, **kwargs):
            if name.split('.')[0] in ('torch', 'transformers', 'sklearn'):
                raise AssertionError('NO MODEL RUNTIME')
            return original_import(name, *args, **kwargs)
        with patch.object(Path, 'open', guard), patch.object(builtins, '__import__', no_gpu), \
                patch.object(socket, 'socket', side_effect=AssertionError('NETWORK FORBIDDEN')):
            result = self.compare()
        self.assertEqual(len(result['conditions']), 7)
        for row in result['conditions']:
            self.assertEqual(row['coverage'], 1.)
            self.assertEqual(row['parent_24']['reviews'], 99)
            self.assertEqual(row['parent_24']['label_count'], 24)
            self.assertEqual((row['parent_24']['tp'], row['parent_24']['fp'], row['parent_24']['fn']), (5, 1, 0))
            self.assertEqual(row['parent_24']['exact_match_reviews'], 98)
        self.assertFalse(result['real_api_verified']); self.assertTrue(result['synthetic_regression_only'])
        self.assertEqual(result['facts']['api_requests'], 0)
        self.assertEqual(result['economics']['status'], 'NO_WINNER_CRITERIA_UNSET')
        self.assertEqual(before, r.s.digest((self.api / 'budget.sqlite').read_bytes()))
        self.assertNotIn('validation.json', seen)

    def test_failure_pending_and_unknown_never_become_empty_success_or_full_99_metrics(self):
        records = copy.deepcopy(self.records)
        first = records.pop(0)
        failed = records[3]; self.assertEqual(failed['condition'], 'openai_baseline')
        failed.update(ok=False, labels=None, error_code='NETWORK_DELIVERY_UNKNOWN', usage=None,
                      estimated_usage_cost_usd=None, unknown_charge=True)
        pending = records.pop(7); self.assertEqual(pending['condition'], 'openai_baseline')
        self.populate(records, [first['call_id']])
        result = self.compare(); row = next(x for x in result['conditions'] if x['condition'] == 'openai_baseline')
        self.assertEqual(row['successes'], 96); self.assertEqual(row['coverage'], 96 / 99)
        self.assertEqual(row['pending'], 1); self.assertEqual(row['reserved_delivery_unknown_calls'], 1)
        self.assertIsNone(row['parent_24']); self.assertIsNone(row['leaf_146']); self.assertIsNone(row['full_metrics'])
        self.assertEqual(row['successful_subset_parent_24']['reviews'], 96)
        self.assertIsNone(row['estimated_usd_per_review'])

    def test_missing_cap5_remains_pending_and_does_not_prevent_other_conditions(self):
        self.runs['cap5'] = self.root / 'future-cap5'
        result = self.compare()
        row = next(x for x in result['conditions'] if x['condition'] == 'cap5')
        self.assertEqual(row['status'], 'NOT_FOUND'); self.assertEqual(row['coverage'], 0.)

    def test_changed_empty_review_hash_and_gold_are_rejected(self):
        self.entries[-1]['text_sha256'] = 'a' * 64
        self.write(self.api / 'inputs/input_plan.json', self.entries); self.reseal_changed_plan()
        with self.assertRaisesRegex(ValueError, 'CALL_ID_CHANGED|VALIDATION_INPUT'):
            self.compare()

    def test_resealed_price_change_cannot_silently_reprice_old_usage(self):
        self.config['pricing_usd']['openai']['input_per_million'] *= 2
        self.run['pricing_usd'] = self.config['pricing_usd']
        self.write(self.api / 'inputs/config.json', self.config); self.reseal_changed_plan()
        with self.assertRaisesRegex(ValueError, 'METRIC_OR_IDENTITY_MISMATCH'):
            self.compare()

    def test_cost_lie_or_reported_actual_invoice_is_rejected(self):
        self.records[0]['estimated_usage_cost_usd'] *= 10; self.populate(self.records)
        with self.assertRaisesRegex(ValueError, 'METRIC_OR_IDENTITY_MISMATCH'):
            self.compare()
        self.records[0]['actual_cost_usd'] = 0.; self.populate(self.records)
        with self.assertRaisesRegex(ValueError, 'INVOICE_COST_MUST_REMAIN_UNVERIFIED'):
            self.compare()

    def test_unregistered_output_and_duplicate_call_ids_rejected(self):
        self.records[0]['labels'] = ['SOUND.INVENTED::긍정']; self.populate(self.records)
        with self.assertRaises(ValueError):
            self.compare()
        self.entries.append(copy.deepcopy(self.entries[0]))
        self.write(self.api / 'inputs/input_plan.json', self.entries); self.reseal_changed_plan()
        with self.assertRaises(ValueError):
            self.compare()

    def test_state_loss_and_unsafe_sqlite_record_are_rejected(self):
        self.records[0].update(ok=False, labels=None, error_code='private raw error text')
        self.populate(self.records)
        with self.assertRaisesRegex(ValueError, 'UNSAFE_API_ERROR_CODE'):
            self.compare()
        (self.api / 'budget.sqlite').unlink()
        with self.assertRaisesRegex(ValueError, 'BUDGET_STATE_UNAVAILABLE'):
            self.compare()
        self.assertFalse((self.api / 'budget.sqlite').exists())

    def test_model_or_definition_or_runner_changes_rejected(self):
        self.conditions[1]['model'] = 'different-model'
        self.write(self.api / 'inputs/plan.json', self.plan); self.reseal_changed_plan()
        with self.assertRaisesRegex(ValueError, 'FROZEN_CONDITION_CHANGED'):
            self.compare()
        self.run['code_identity']['api_runner_sha256'] = '0' * 64; self.seal_run()
        with self.assertRaisesRegex(ValueError, 'ORIGINAL_API_RUNNER_CHANGED'):
            self.compare()

    def test_returned_provider_version_drift_is_reported_not_hidden(self):
        self.records[1]['response_model'] = 'different-version'; self.populate(self.records)
        result = self.compare()
        self.assertFalse(result['provider_version_consistency']['openai']['consistent'])

    def test_v2_definition_drift_rejected_even_with_consistent_new_model_anchor(self):
        self.runs['cap5'] = self.root / 'missing-cap5'
        self.write(self.runs['V2'] / 'model/descriptions.json', [{'leaf_id': 'changed', 'text': 'different'}])
        self.fixture.seal('V2')
        with self.assertRaisesRegex(ValueError, 'COMMON_DEFINITION_VIEW_CHANGED'):
            self.compare()

    def test_all_pending_is_no_api_quality_or_verification_claim(self):
        self.populate([])
        result = self.compare()
        self.assertEqual(result['common_successful_subset']['reviews'], 0)
        for row in result['conditions']:
            self.assertIsNone(row['common_subset_parent_24'])
            if row['family'] == 'api':
                self.assertEqual(row['coverage'], 0.)
                self.assertEqual(row['pending'], 99)
                self.assertIsNone(row['parent_24'])
                self.assertIsNone(row['successful_subset_parent_24'])
                self.assertFalse(row['real_api_verified'])

    def test_one_gemini_failure_uses_same_common_98_for_all_seven_conditions(self):
        records = copy.deepcopy(self.records)
        failed = records[286]
        self.assertEqual(failed['condition'], 'gemini_baseline')
        failed.update(ok=False, labels=None, error_code='INVALID_OUTPUT_LABELS', unknown_charge=True)
        self.populate(records)
        result = self.compare()
        self.assertEqual(result['common_successful_subset']['reviews'], 98)
        self.assertEqual(result['common_successful_subset']['excluded_reviews'], 1)
        self.assertFalse(result['common_successful_subset']['is_full_cohort'])
        self.assertEqual(len(result['conditions']), 7)
        for row in result['conditions']:
            self.assertEqual(row['common_subset_parent_24']['reviews'], 98)
            self.assertEqual(row['common_subset_leaf_146']['reviews'], 98)
        gemini = next(row for row in result['conditions'] if row['condition'] == 'gemini_baseline')
        self.assertEqual(gemini['coverage'], 98 / 99)
        self.assertEqual(gemini['errors'], {'INVALID_OUTPUT_LABELS': 1})
        self.assertIsNone(gemini['parent_24'])
        self.assertIsNone(gemini['estimated_usd_per_review'])
        self.assertEqual(gemini['usage_cost_estimated_calls'], 99)
        self.assertEqual(gemini['successful_subset_parent_24']['reviews'], 98)
        for row in result['conditions']:
            if row['condition'] != 'gemini_baseline':
                self.assertEqual(row['parent_24']['reviews'], 99)

    def test_original_gold_list_order_is_preserved_from_sealed_predictions(self):
        expected = list(reversed(self.validation[1]['labels']))
        self.fixture.change_predictions('V1', lambda rows: rows[1].update(gold=expected))
        mapping, _ = r.s.load_taxonomy(TAXONOMY)
        value = r.s.load_model(self.runs['V1'], 'V1', mapping, self.fixture.anchors, require_real=False)
        projection = r._validation_projection(value, self.runs['V1'])
        self.assertEqual(projection[1]['labels'], expected)
        self.assertNotEqual(projection[1]['labels'], sorted(expected))
        self.assertEqual(value['identities'][projection[1]['key']]['gold'], sorted(expected))

    def test_private_report_has_no_review_keys_and_never_overwrites_inputs(self):
        result = self.compare(); output = self.root / 'new-comparison'
        r.save(result, output, self.api, self.runs)
        for path in output.iterdir():
            self.assertNotIn('synthetic-fixture-', path.read_text(encoding='utf-8-sig'))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(output.stat().st_mode & 0o777, 0o700)
        self.assertIn('parent_24', (output / 'summary.csv').read_text(encoding='utf-8-sig'))
        with self.assertRaisesRegex(ValueError, 'NEW_PRIVATE_OUTPUT'):
            r.save(result, output, self.api, self.runs)
        with self.assertRaisesRegex(ValueError, 'NEW_PRIVATE_OUTPUT'):
            r.save(result, self.api / 'output', self.api, self.runs)


if __name__ == '__main__':
    unittest.main()
