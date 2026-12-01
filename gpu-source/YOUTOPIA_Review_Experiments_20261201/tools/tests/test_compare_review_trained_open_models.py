"""Synthetic sealed metadata; no source bodies, model runtime or new requests."""
import builtins
import copy
import importlib.util
from pathlib import Path
import socket
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('trained_open_comparison_test', HERE.parent / 'compare_review_trained_open_models.py')
r = importlib.util.module_from_spec(spec); spec.loader.exec_module(r)
spec = importlib.util.spec_from_file_location('trained_open_baseline_fixture', HERE / 'test_compare_review_open_models.py')
f = importlib.util.module_from_spec(spec); spec.loader.exec_module(f)
TAXONOMY = HERE.parents[1] / 'ml/reviews/taxonomy.json'


class TrainedComparisonTest(unittest.TestCase):
    def setUp(self):
        self.base = f.OpenModelComparisonTest(); self.base.setUp()
        self.addCleanup(self.base.tearDown)
        self.root = self.base.root
        self.api_fixture = self.base.base
        self.patch = patch.object(r.s, 'DATASET_SHA256', self.api_fixture.dataset_hash)
        self.patch.start(); self.addCleanup(self.patch.stop)
        self.new = {'qwen3_4b_lora_human': self.root / 'qwen-trained',
                    'steamgauge_frozen_head_human': self.root / 'steam-trained'}
        self.create('qwen3_4b_lora_human'); self.create('steamgauge_frozen_head_human')

    def write(self, path, value):
        self.base.write(path, value)

    def seal_dir(self, root, schema):
        self.write(root / 'READY.json', {'schema': schema, 'files': {
            str(p.relative_to(root)): r.s.digest(p.read_bytes()) for p in sorted(root.rglob('*'))
            if p.is_file() and p.name != 'READY.json'}})

    def seal(self, condition):
        root = self.new[condition]; schema = r.SPECS[condition]['schema']
        config_hash = r.s.digest((root / 'run.json').read_bytes())
        report = r.s.parse((root / 'evaluation/report.json').read_text())
        report['run_sha256'] = config_hash
        self.write(root / 'evaluation/report.json', report)
        self.write(root / 'READY.json', {'schema': schema, 'files': {'run.json': config_hash}})
        self.seal_dir(root / 'evaluation', schema)

    def create(self, condition):
        root = self.new[condition]; spec = r.SPECS[condition]
        baseline = self.base.qwen if condition.startswith('qwen') else self.base.steam
        baseline_config = r.s.parse((baseline / 'run.json').read_text())
        base = {'condition': spec['baseline'], 'run_sha256': r.s.digest((baseline / 'run.json').read_bytes()),
                'result_ready_sha256': r.s.digest((baseline / 'run/READY.json').read_bytes()), 'root': str(baseline)}
        identity = {'schema': 'review-open-human-training-inputs-v1', 'dataset_sha256': self.api_fixture.dataset_hash,
                    'train_sha256': 'a' * 64, 'validation_sha256': self.api_fixture.validation_hash,
                    'train_projection_sha256': 'b' * 64, 'validation_projection_sha256': 'c' * 64,
                    'labels_sha256': r.s.digest(r.s.canonical(list(self.base.mapping))),
                    'train_reviews': 794, 'validation_reviews': 99, 'final_test_opened': False, 'ai_silver_used': False}
        training = {'train_reviews': 794, 'validation_reviews': 99, 'test_reviews_opened': 0,
                    'human_only': True, 'train_sha256': identity['train_sha256'], 'training_executed': True,
                    'optimizer_steps': 100, 'trainable_parameters': 5000}
        if condition.startswith('steam'):
            training['encoder_frozen'] = True
        config = {'schema': spec['schema'], 'condition': condition, 'model': {'model_id': spec['model'], 'revision': spec['revision']},
                  'identities': copy.deepcopy(baseline_config['identities']), 'code_identity': {'synthetic_runner.py': 'd' * 64},
                  'baseline': base, 'training_input_identity': identity, 'synthetic': True,
                  'api_requests': 0, 'final_test_opened': False, 'training_executed': False}
        if condition.startswith('qwen'):
            config['generation'] = baseline_config['generation']
        self.write(root / 'run.json', config)
        run_hash = r.s.digest((root / 'run.json').read_bytes())
        report = {**config, 'run_sha256': run_hash, 'stage': 'evaluation', 'label_space': 'leaf146',
                  'training_executed': True, 'training': training, 'mocked_engine': True,
                  'planned_reviews': 99, 'successful_reviews': 99, 'coverage': 1., 'status': 'PASS'}
        model_report = {'schema': 'review-steamgauge-frozen-head-model-v1' if condition.startswith('steam') else spec['schema'],
                        'stage': 'training', 'status': 'PASS',
                        'synthetic': True, 'mocked_engine': True,
                        'run_sha256': run_hash, 'training': training, 'baseline': base, 'training_input_identity': identity}
        if condition.startswith('steam'):
            self.write(root / 'model/report.json', model_report)
            self.write(root / 'model/READY.json', {'schema': model_report['schema'], 'files': {
                'head.npz': 'e' * 64, 'report.json': r.s.digest((root / 'model/report.json').read_bytes())}})
            report['model_ready_sha256'] = r.s.digest((root / 'model/READY.json').read_bytes())
        else:
            files = {'adapter_config.json': 'e' * 64, 'adapter_model.safetensors': 'f' * 64}
            self.write(root / 'training/epoch-1/READY.json', {'schema': spec['schema'], 'files': files})
            adapter_hash = r.s.digest((root / 'training/epoch-1/READY.json').read_bytes())
            self.write(root / 'training/report.json', model_report)
            self.write(root / 'training/READY.json', {'schema': spec['schema'], 'files': {
                'report.json': r.s.digest((root / 'training/report.json').read_bytes()),
                **{'epoch-1/' + name: checksum for name, checksum in files.items()}}})
            report['adapter'] = {'path': 'training/epoch-1', 'ready_sha256': adapter_hash, 'files': files}
            report['training_ready_sha256'] = r.s.digest((root / 'training/READY.json').read_bytes())
        rows = []
        for item, pred in zip(self.api_fixture.validation, self.api_fixture.fixture.pred):
            rows.append({'key': item['key'], 'split': 'validation', 'text_sha256': item['text_sha256'],
                         'gold': item['labels'], 'predicted': sorted(pred), 'ok': True, 'error_code': None, 'status': 'SUCCESS'})
        self.write(root / 'evaluation/report.json', report)
        self.write_rows(condition, rows)
        self.seal(condition)

    def rows(self, condition):
        return [r.s.parse(x) for x in (self.new[condition] / 'evaluation/validation_predictions.jsonl').read_text().splitlines()]

    def write_rows(self, condition, rows):
        p = self.new[condition] / 'evaluation/validation_predictions.jsonl'; p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(''.join(r.s.canonical(x) + '\n' for x in rows))

    def fail(self, condition, index):
        rows = self.rows(condition)
        rows[index].update(ok=False, predicted=None, status='FAILED', error_code='INVALID_OUTPUT_LABELS')
        self.write_rows(condition, rows)
        p = self.new[condition] / 'evaluation/report.json'; report = r.s.parse(p.read_text())
        count = sum(x['ok'] for x in rows)
        report.update(successful_reviews=count, coverage=count / 99, status='PARTIAL_FAILURE')
        self.write(p, report); self.seal(condition)

    def compare(self):
        return r.compare(self.api_fixture.api, self.api_fixture.runs, self.base.qwen, self.base.steam,
                         self.new['qwen3_4b_lora_human'], self.new['steamgauge_frozen_head_human'], TAXONOMY,
                         self.api_fixture.fixture.anchors, require_real=False)

    def test_all11_sealed_results_without_bodies_weights_requests_or_model_imports(self):
        original_open = Path.open; original_import = builtins.__import__
        def guard(path, *args, **kwargs):
            if Path(path).name in ('train.jsonl', 'test.jsonl', 'validation.jsonl', 'validation.json',
                                   'head.npz', 'model.onnx', 'model.safetensors', 'adapter_model.safetensors'):
                raise AssertionError('FORBIDDEN BODY OR WEIGHT READ')
            return original_open(path, *args, **kwargs)
        def no_model(name, *args, **kwargs):
            if name.split('.')[0] in ('torch', 'transformers', 'peft', 'onnxruntime', 'sklearn'):
                raise AssertionError('NO MODEL RUNTIME')
            return original_import(name, *args, **kwargs)
        before = r.s.digest((self.api_fixture.api / 'budget.sqlite').read_bytes())
        with patch.object(Path, 'open', guard), patch.object(builtins, '__import__', no_model), \
                patch.object(socket, 'socket', side_effect=AssertionError('NO NETWORK')):
            result = self.compare()
        self.assertEqual(result['comparison_conditions'], 11)
        self.assertEqual(len(result['conditions']), 11)
        self.assertEqual(result['common_successful_subset']['reviews'], 99)
        self.assertEqual(result['open_models_common_successful_subset_reference']['reviews'], 99)
        self.assertEqual(result['api_only_common_successful_subset_reference']['reviews'], 99)
        self.assertTrue(all(x['common_subset_parent_24']['reviews'] == 99 for x in result['conditions']))
        self.assertEqual(before, r.s.digest((self.api_fixture.api / 'budget.sqlite').read_bytes()))

    def test_all11_common97_preserves_original9_common98_and_api98(self):
        records = copy.deepcopy(self.api_fixture.records)
        records[286].update(ok=False, labels=None, error_code='INVALID_OUTPUT_LABELS', unknown_charge=True)
        self.api_fixture.populate(records)
        self.fail('qwen3_4b_lora_human', 0)
        result = self.compare()
        self.assertEqual(result['api_only_common_successful_subset_reference']['reviews'], 98)
        self.assertEqual(result['open_models_common_successful_subset_reference']['reviews'], 98)
        self.assertEqual(result['common_successful_subset']['reviews'], 97)
        self.assertTrue(all(x['common_subset_parent_24']['reviews'] == 97 for x in result['conditions']))
        qwen = result['conditions'][-2]
        self.assertIsNone(qwen['parent_24']); self.assertEqual(qwen['successful_subset_parent_24']['reviews'], 98)

    def test_missing_or_unsealed_training_is_not_empty_success(self):
        self.new['qwen3_4b_lora_human'] = self.root / 'not_trained'
        (self.new['steamgauge_frozen_head_human'] / 'evaluation/READY.json').unlink()
        result = self.compare()
        self.assertEqual([x['status'] for x in result['conditions'][-2:]], ['NOT_FOUND', 'INCOMPLETE'])
        self.assertEqual(result['common_successful_subset']['reviews'], 0)
        self.assertTrue(all(x['common_subset_parent_24'] is None for x in result['conditions']))
        self.assertEqual(result['open_models_common_successful_subset_reference']['reviews'], 99)

    def test_failed_prediction_cannot_be_empty_list(self):
        self.fail('qwen3_4b_lora_human', 0)
        rows = self.rows('qwen3_4b_lora_human'); rows[0]['predicted'] = []
        self.write_rows('qwen3_4b_lora_human', rows); self.seal('qwen3_4b_lora_human')
        with self.assertRaisesRegex(ValueError, 'FAILURE_CANNOT_BECOME_EMPTY'):
            self.compare()

    def test_changed_gold_split_text_or_unknown_labels_rejected(self):
        condition = 'steamgauge_frozen_head_human'
        for field, value in (('split', 'train'), ('gold', []), ('text_sha256', '0' * 64),
                             ('predicted', ['BAD::긍정']), ('predicted', ['SOUND.MUSIC_BGM::긍정'] * 2)):
            with self.subTest(field=field):
                rows = self.rows(condition); old = copy.deepcopy(rows)
                rows[0][field] = value; self.write_rows(condition, rows); self.seal(condition)
                with self.assertRaises(ValueError): self.compare()
                self.write_rows(condition, old); self.seal(condition)

    def test_training_baseline_and_model_anchor_changes_rejected(self):
        condition = 'qwen3_4b_lora_human'; p = self.new[condition] / 'evaluation/report.json'
        for field, value in (('training', {}), ('baseline', {}), ('training_input_identity', {}),
                             ('model', {'model_id': 'wrong', 'revision': '0' * 40}),
                             ('adapter', {'path': '../unsafe'}), ('training_executed', False)):
            with self.subTest(field=field):
                old = r.s.parse(p.read_text()); changed = copy.deepcopy(old); changed[field] = value
                self.write(p, changed); self.seal(condition)
                with self.assertRaises(ValueError): self.compare()
                self.write(p, old); self.seal(condition)

    def test_parent24_scoring_accepts_wrong_leaf_same_parent_and_retains_both_polarities(self):
        condition = 'steamgauge_frozen_head_human'
        validation = copy.deepcopy(self.api_fixture.validation)
        validation[0]['labels'] = ['SOUND.MUSIC_BGM::긍정', 'SOUND.VOICE_DUBBING::부정']
        rows = self.rows(condition)
        rows[0].update(gold=validation[0]['labels'], predicted=['SOUND.SFX::긍정', 'SOUND.SFX::부정'])
        self.write_rows(condition, rows); self.seal(condition)
        baseline = self.base.compare()['conditions'][-1]
        public, _ = r.load_trained(self.new[condition], condition, validation, self.base.mapping,
                                   self.base.expected, baseline, require_real=False)
        positives = {x['label']: x for x in public['parent_24']['per_label']}
        self.assertGreaterEqual(positives['SOUND::긍정']['tp'], 1)
        self.assertGreaterEqual(positives['SOUND::부정']['tp'], 1)

    def test_zero_successes_are_zero_coverage_with_null_scores(self):
        condition = 'qwen3_4b_lora_human'; rows = self.rows(condition)
        for row in rows:
            row.update(ok=False, predicted=None, status='FAILED', error_code='INVALID_JSON')
        self.write_rows(condition, rows)
        p = self.new[condition] / 'evaluation/report.json'; report = r.s.parse(p.read_text())
        report.update(status='PARTIAL_FAILURE', successful_reviews=0, coverage=0.)
        self.write(p, report); self.seal(condition)
        result = self.compare()
        self.assertEqual(result['common_successful_subset']['reviews'], 0)
        self.assertEqual(result['conditions'][-2]['coverage'], 0.)
        self.assertIsNone(result['conditions'][-2]['successful_subset_parent_24'])
        self.assertTrue(all(x['common_subset_parent_24'] is None for x in result['conditions']))

    def test_pickle_model_artifact_metadata_and_unbound_adapter_rejected(self):
        condition = 'qwen3_4b_lora_human'; root = self.new[condition]
        p = root / 'training/READY.json'; old = p.read_bytes()
        ready = r.s.parse(old.decode()); ready['files']['epoch-1/adapter_model.safetensors'] = '0' * 64
        self.write(p, ready)
        ep = root / 'evaluation/report.json'; report = r.s.parse(ep.read_text())
        report['training_ready_sha256'] = r.s.digest(p.read_bytes()); self.write(ep, report); self.seal(condition)
        with self.assertRaisesRegex(ValueError, 'ADAPTER_NOT_BOUND'):
            self.compare()
        p.write_bytes(old)
        with self.assertRaisesRegex(ValueError, 'SAFE_TRAINED_MODEL_FILES'):
            r._safe_files({'adapter_config.json': 'e' * 64, 'adapter_model.safetensors': 'f' * 64,
                           'untrusted.pkl': 'a' * 64}, {'adapter_config.json', 'adapter_model.safetensors'})

    def test_private_outputs_have_no_review_keys_and_refuse_overwrite(self):
        result = self.compare(); out = self.root / 'comparison'
        args = (self.api_fixture.api, self.api_fixture.runs, self.base.qwen, self.base.steam,
                self.new['qwen3_4b_lora_human'], self.new['steamgauge_frozen_head_human'])
        r.save(result, out, *args)
        self.assertEqual(r.s.parse((out / 'READY.json').read_text())['schema'], r.SCHEMA)
        content = (out / 'comparison.json').read_text()
        for item in self.api_fixture.validation: self.assertNotIn('"key":' + r.s.canonical(item['key']), content)
        with self.assertRaisesRegex(ValueError, 'NEW_PRIVATE_OUTPUT'):
            r.save(result, out, *args)
        with self.assertRaisesRegex(ValueError, 'NEW_PRIVATE_OUTPUT'):
            r.save(result, self.new['qwen3_4b_lora_human'] / 'nested', *args)


if __name__ == '__main__': unittest.main()
