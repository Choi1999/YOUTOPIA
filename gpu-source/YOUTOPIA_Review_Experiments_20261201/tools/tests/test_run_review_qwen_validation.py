"""Synthetic CPU-only Qwen runner checks; never load a model or call providers."""
from contextlib import redirect_stdout
import fcntl
import importlib.util
import io
import os
from pathlib import Path
import socket
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('qwen_runner_test', HERE.parent / 'run_review_qwen_validation.py')
q = importlib.util.module_from_spec(spec); spec.loader.exec_module(q)
spec = importlib.util.spec_from_file_location('qwen_api_fixture', HERE / 'test_compare_review_parent_api_validation.py')
f = importlib.util.module_from_spec(spec); spec.loader.exec_module(f)
TAXONOMY = HERE.parents[1] / 'ml/reviews/taxonomy.json'


class FakeEngine:
    calls = []
    fail = False

    def __init__(self, path):
        self.path = path

    def input_tokens(self, instructions, text):
        return len(text)

    def infer(self, instructions, text):
        self.calls.append((instructions, text))
        return {'text': 'not JSON' if self.fail else '{"labels":["SOUND.MUSIC_BGM::긍정","SOUND.VOICE_DUBBING::부정"]}',
                'input_tokens': len(text), 'output_tokens': 20, 'seconds': .2,
                'output_limit_reached': False, 'peak_allocated_gpu_bytes': 0}

    def facts(self):
        return {'gpu': None, 'synthetic': True, 'peak_allocated_gpu_bytes': 0}


class QwenValidationTest(unittest.TestCase):
    def setUp(self):
        self.base = f.ParentAPIComparisonTest(); self.base.setUp()
        self.root = self.base.root
        self.output = self.root / 'qwen'
        self.model = self.root / 'qwen-cache'; self.model.mkdir()
        self.lock = self.root / 'gpu.lock'
        self.bodies = [{'key': row['key'], 'text_sha256': row['text_sha256'], 'labels': row['labels'],
                        'text': 'synthetic-body-' + str(i)} for i, row in enumerate(self.base.validation)]
        # Preserve saved text identities while ensuring the longest review is not first.
        self.bodies[-1]['text'] += ' longest synthetic review'
        self.bodies[-1]['text_sha256'] = q.s.digest(self.bodies[-1]['text'])
        body_path = self.base.dataset / 'validation.jsonl'
        body_path.write_text(''.join(q.s.canonical(row) + '\n' for row in self.bodies))
        self.base.validation_hash = q.file_hash(body_path)
        self.base.write(self.base.dataset / 'READY.json', {'metadata': self.base.fixture.meta,
            'files': {'validation.jsonl': self.base.validation_hash}})
        self.dataset_hash = q.file_hash(self.base.dataset / 'READY.json')
        self.base.plan.update(dataset_sha256=self.dataset_hash, validation_sha256=self.base.validation_hash)
        self.base.run.update(dataset_sha256=self.dataset_hash, validation_sha256=self.base.validation_hash)
        self.base.validation[-1]['text_sha256'] = self.bodies[-1]['text_sha256']
        self.base.plan['gold_sha256'] = q.s.digest(q.s.canonical(self.base.validation))
        self.base.run['gold_sha256'] = self.base.plan['gold_sha256']
        for entry in self.base.entries:
            if entry['key'] == self.bodies[-1]['key']:
                entry['text_sha256'] = self.bodies[-1]['text_sha256']
        saved_path = self.base.runs['V1'] / 'model/validation_predictions.jsonl'
        saved = [q.s.parse(line) for line in saved_path.read_text().splitlines()]
        saved[-1]['text_sha256'] = self.bodies[-1]['text_sha256']
        saved_path.write_text(''.join(q.s.canonical(row) + '\n' for row in saved))
        self.base.fixture.seal('V1')
        self.base.write(self.base.api / 'inputs/plan.json', self.base.plan)
        self.base.write(self.base.api / 'inputs/input_plan.json', self.base.entries)
        self.base.reseal_changed_plan()
        self.base.write(self.model / 'config.json', {'model_type': 'qwen3', 'max_position_embeddings': 262144})
        self.base.write(self.model / 'tokenizer_config.json', {})
        self.base.write(self.model / 'tokenizer.json', {})
        (self.model / 'model.safetensors').write_bytes(b'synthetic data-only placeholder; never loaded')
        self.base.write(self.model / 'READY.json', {'schema': 'review-open-model-cache-v1',
            'model_id': q.MODEL_ID, 'revision': q.MODEL_REVISION,
            'files': {p.name: q.file_hash(p) for p in self.model.iterdir()}})
        self.shards = patch.object(q, 'PINNED_SHARDS', {'model.safetensors': {
            'sha256': q.file_hash(self.model / 'model.safetensors'),
            'bytes': (self.model / 'model.safetensors').stat().st_size}})
        self.shards.start()
        FakeEngine.calls = []; FakeEngine.fail = False

    def tearDown(self):
        self.shards.stop()
        self.base.tearDown()

    def prepare(self):
        return q.prepare(self.base.api, self.base.runs['V1'], self.model, q.MODEL_REVISION,
            self.output, TAXONOMY, require_real=False, expected_dataset=self.dataset_hash,
            expected_v1=self.base.fixture.anchors['V1'])

    def execute(self, stage):
        with patch.object(socket, 'socket', side_effect=AssertionError('NETWORK_FORBIDDEN')), redirect_stdout(io.StringIO()):
            return q.execute(self.output, stage, self.lock, FakeEngine)

    def test_prepare_only_validation_bodies_and_no_budget_or_source_mutation(self):
        before = {p: q.file_hash(p) for p in (self.base.api / 'budget.sqlite', self.base.api / 'run.json',
                  self.base.runs['V1'] / 'model/READY.json')}
        seen = []
        original = Path.open
        def guard(path, *args, **kwargs):
            path = Path(path); seen.append(path)
            if path.name in {'test.jsonl', 'train.jsonl', 'source-inventory.jsonl', 'reviews_001_1000.jsonl', 'budget.sqlite'}:
                raise AssertionError('FORBIDDEN_SOURCE_READ')
            if path == self.base.api / 'inputs/validation.json':
                raise AssertionError('WRONG_BODY_SOURCE')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'open', guard):
            result = self.prepare()
        self.assertEqual(result['status'], 'PREPARED')
        self.assertFalse(result['gpu_inference_executed'])
        self.assertEqual(q.read(self.output / 'inputs/validation.json')[98]['text'], self.bodies[98]['text'])
        for path, checksum in before.items():
            self.assertEqual(q.file_hash(path), checksum)
        self.assertNotIn(self.base.api / 'budget.sqlite', seen)

    def test_smoke_then_complete_run_preserves_146_labels_and_parent24_metrics(self):
        self.prepare()
        smoke = self.execute('smoke')
        self.assertTrue(smoke['longest_validation_review_included'])
        self.assertEqual(smoke['planned_reviews'], 2)
        self.assertFalse(smoke['gpu_inference_executed'])
        self.assertTrue(smoke['mocked_engine'])
        self.assertAlmostEqual(smoke['projection']['full99_seconds'], 19.8)
        result = self.execute('run')
        self.assertEqual(result['successful_reviews'], 99)
        self.assertEqual(result['metrics']['leaf_146']['label_count'], 146)
        self.assertEqual(result['metrics']['parent_24']['label_count'], 24)
        self.assertEqual(result['coverage'], 1.)
        rows = [q.s.parse(line) for line in (self.output / 'run/validation_predictions.jsonl').read_text().splitlines()]
        self.assertEqual(rows[0]['predicted'], ['SOUND.MUSIC_BGM::긍정', 'SOUND.VOICE_DUBBING::부정'])
        self.assertEqual(rows[0]['gold'], self.bodies[0]['labels'])
        self.assertTrue(all(x[0] == 'synthetic prompt prompt_guidance' for x in FakeEngine.calls))
        self.assertTrue(all(x[1].startswith('synthetic-body-') for x in FakeEngine.calls))
        for path in (self.output / 'smoke', self.output / 'run'):
            manifest = q.read(path / 'READY.json')
            for name, value in manifest['files'].items():
                self.assertEqual(q.file_hash(path / name), value)

    def test_failed_output_is_null_and_never_treated_as_no_aspect(self):
        self.prepare(); self.execute('smoke')
        FakeEngine.fail = True
        result = self.execute('run')
        self.assertEqual(result['status'], 'PARTIAL_FAILURE')
        self.assertEqual(result['coverage'], 0.)
        self.assertNotIn('metrics', result)
        first = q.s.parse((self.output / 'run/validation_predictions.jsonl').read_text().splitlines()[0])
        self.assertIsNone(first['predicted'])
        self.assertEqual(first['error_code'], 'INVALID_OUTPUT_JSON')

    def test_no_automatic_repeat_or_run_before_successful_smoke(self):
        self.prepare()
        with self.assertRaisesRegex(ValueError, 'SUCCESSFUL_SAME_RUN_SMOKE_REQUIRED'):
            self.execute('run')
        FakeEngine.fail = True
        self.execute('smoke')
        with self.assertRaisesRegex(ValueError, 'SUCCESSFUL_SAME_RUN_SMOKE_REQUIRED'):
            self.execute('run')
        with self.assertRaisesRegex(ValueError, 'STAGE_ALREADY_ATTEMPTED'):
            self.execute('smoke')
        with self.assertRaisesRegex(ValueError, 'NEW_PRIVATE_RUN'):
            self.prepare()

    def test_cache_and_code_are_bound_and_revision_is_immutable(self):
        self.prepare()
        (self.model / 'model.safetensors').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'CACHE_RECEIPT_CHANGED'):
            q.check(self.output)
        with self.assertRaisesRegex(ValueError, 'IMMUTABLE_MODEL_REVISION'):
            q.model_manifest(self.model, 'main')

    def test_self_declared_cache_manifest_cannot_replace_upstream_pinned_weights(self):
        (self.model / 'model.safetensors').write_bytes(b'replacement pretending to have original revision')
        ready = q.read(self.model / 'READY.json')
        ready['files']['model.safetensors'] = q.file_hash(self.model / 'model.safetensors')
        self.base.write(self.model / 'READY.json', ready)
        with self.assertRaisesRegex(ValueError, 'PINNED_UPSTREAM_MODEL_WEIGHTS_CHANGED'):
            q.model_manifest(self.model, q.MODEL_REVISION)

    def test_lock_conflict_does_not_load_engine_or_create_claim(self):
        self.prepare()
        fd = os.open(self.lock, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(ValueError, 'LOCK_BUSY'):
                self.execute('smoke')
            self.assertFalse((self.output / 'smoke').exists())
            self.assertEqual(FakeEngine.calls, [])
        finally:
            os.close(fd)

    def test_tampered_gold_and_body_fail_before_creating_output(self):
        self.bodies[0]['text'] = 'changed body'
        (self.base.dataset / 'validation.jsonl').write_text(''.join(q.s.canonical(row) + '\n' for row in self.bodies))
        with self.assertRaisesRegex(ValueError, 'SEALED_MEMBER_CHANGED'):
            self.prepare()
        self.assertFalse(self.output.exists())

    def test_strict_output_contract_no_repair_or_new_labels(self):
        allowed = ['SOUND.MUSIC_BGM::긍정']
        self.assertEqual(q.parse_output('{"labels":[]}', allowed), [])
        for text in ('```json\n{"labels":[]}\n```', '{"labels":[],"labels":[]}',
                     '{"labels":["UNKNOWN::긍정"]}', '{"labels":["SOUND.MUSIC_BGM::긍정","SOUND.MUSIC_BGM::긍정"]}',
                     '{"labels":["SOUND.MUSIC_BGM::복합"]}', '{"labels":[],"reason":"extra"}'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                q.parse_output(text, allowed)

    def test_native_engine_blocks_oversized_input_before_gpu_transfer(self):
        # Exercise the actual input-length guard with fake tensors, no torch import.
        engine = object.__new__(q.QwenEngine)
        engine.maximum = q.GENERATION['max_input_tokens']
        tensor = Mock()
        tensor.shape = (1, engine.maximum + 1)
        engine.tokenizer = Mock()
        engine.tokenizer.apply_chat_template.return_value = {'input_ids': tensor}
        engine.torch = Mock()
        with self.assertRaisesRegex(ValueError, 'INPUT_CONTEXT_LIMIT_EXCEEDED_NO_TRUNCATION'):
            engine.infer('fixed instructions', 'original complete body')
        tensor.to.assert_not_called()
        engine.torch.cuda.synchronize.assert_not_called()
        args, kwargs = engine.tokenizer.apply_chat_template.call_args
        self.assertEqual(args[0], [{'role': 'system', 'content': 'fixed instructions'},
                                   {'role': 'user', 'content': 'original complete body'}])
        self.assertNotIn('truncation', kwargs)
        self.assertEqual(set(kwargs), {'tokenize', 'add_generation_prompt', 'return_tensors', 'return_dict'})


if __name__ == '__main__':
    unittest.main()
