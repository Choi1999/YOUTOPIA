"""Synthetic validation only; fake HTTP and fake keys, no CUDA or live calls."""
import builtins
from contextlib import redirect_stdout
import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('api_validation_test', ROOT / 'tools/run_review_api_validation.py')
r = importlib.util.module_from_spec(spec); spec.loader.exec_module(r)
FAKE = 'synthetic-private-key-never-real'
ENV = {'OPENAI_API_KEY': FAKE, 'GEMINI_API_KEY': FAKE}


def write(path, value):
    path.write_text(r.d.canonical(value) + '\n', encoding='utf-8')


class APIValidationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.reference = self.root / 'reference'; dataset = self.reference / 'dataset'; dataset.mkdir(parents=True)
        tax = r.d.read(ROOT / 'ml/reviews/taxonomy.json')
        self.labels = [leaf['leaf_id'] + '::' + polarity for cat in tax['categories'] for leaf in cat['subaspects'] for polarity in ('긍정', '부정')]
        train = [{'key': f'train:{i}', 'appid': 'train-game', 'text': f'학습 원문 {i}', 'text_sha256': r.d.digest(f'학습 원문 {i}'), 'labels': []} for i in range(2)]
        self.validation = [{'key': f'validation:{i}', 'appid': 'validation-game', 'text': f'음악 좋다 검증원문 {i}',
            'text_sha256': r.d.digest(f'음악 좋다 검증원문 {i}'), 'labels': [self.labels[0]] if i == 0 else []} for i in range(3)]
        for split, rows in (('train', train), ('validation', self.validation)):
            (dataset / (split + '.jsonl')).write_text(''.join(r.d.canonical(row) + '\n' for row in rows), encoding='utf-8')
        (dataset / 'test.jsonl').write_text('DO NOT READ FINAL TEST\n')
        (dataset / 'source-inventory.jsonl').write_text('DO NOT READ RAW INVENTORY\n')
        meta = {'source_format': 'youtopia-training-export-r3', 'labels': self.labels,
            'label_schema_sha256': r.d.digest(r.d.canonical(self.labels)),
            'label_to_id_sha256': r.d.digest(r.d.canonical({label: i for i, label in enumerate(self.labels)})),
            'split_counts': {'train': 2, 'validation': 3, 'test': 2}, 'synthetic': True,
            'steam_in_model_input': False, 'taxonomy': tax}
        files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in dataset.iterdir()}
        write(dataset / 'READY.json', {'metadata': meta, 'files': files})
        self.config = {'schema': r.CONFIG_SCHEMA, 'models': {'openai': 'synthetic-openai', 'gemini': 'synthetic-gemini'},
            'max_output_tokens': 512, 'timeout_seconds': 5, 'max_calls': 12, 'max_estimated_usd': 20.,
            'generation': copy.deepcopy(r.GENERATION), 'min_request_interval_seconds': 0,
            'pricing_usd': {provider: {'input_per_million': .1, 'cached_input_per_million': .01,
                'cache_write_30m_per_million': .125 if provider == 'openai' else None,
                'cache_write_12h_per_million': .25 if provider == 'openai' else None,
                'output_per_million': .5, 'effective_date': '2026-11-29', 'source': 'https://example.org/pricing'} for provider in ('openai', 'gemini')}}
        self.config_file = self.root / 'config.json'; write(self.config_file, self.config)
        self.run = self.root / 'api-run'; self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def prepare(self):
        return r.prepare_run(self.config_file, self.reference, ROOT, self.run)

    def transport(self, url, headers, payload, timeout):
        self.calls.append((url, copy.deepcopy(payload)))
        if 'openai.com' in url:
            self.assertEqual(payload['reasoning'], {'effort': 'none'})
            return {'id': 'synthetic-response', 'status': 'completed', 'model': 'synthetic-openai-version',
                'output': [{'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': '{"labels":[]}'}]}],
                'usage': {'input_tokens': 100, 'output_tokens': 20, 'total_tokens': 120,
                    'input_tokens_details': {'cached_tokens': 50}, 'output_tokens_details': {'reasoning_tokens': 2}}}
        self.assertEqual(payload['generationConfig']['thinkingConfig'], {'thinkingLevel': 'minimal'})
        self.assertNotIn('candidateCount', payload['generationConfig'])
        return {'modelVersion': 'synthetic-gemini-version', 'candidates': [{'finishReason': 'STOP',
            'content': {'parts': [{'text': '{"labels":[]}'}]}}],
            'usageMetadata': {'promptTokenCount': 100, 'candidatesTokenCount': 20, 'thoughtsTokenCount': 3,
                'totalTokenCount': 123, 'cachedContentTokenCount': 50}}

    def test_four_conditions_identical_inputs_durable_resume_no_test_or_gpu(self):
        original_open = Path.open; original_import = builtins.__import__
        def no_test(path, *args, **kwargs):
            if path.name in ('test.jsonl', 'source-inventory.jsonl') or path.suffix in ('.safetensors', '.bin'):
                raise AssertionError('FORBIDDEN_TEST_OR_WEIGHT_OPEN')
            return original_open(path, *args, **kwargs)
        def no_gpu(name, *args, **kwargs):
            if name.split('.')[0] in ('torch', 'transformers', 'sklearn'):
                raise AssertionError('API_MUST_NOT_IMPORT_GPU_OR_MODEL_RUNTIME')
            return original_import(name, *args, **kwargs)
        output = io.StringIO()
        with patch.object(Path, 'open', no_test), patch.object(builtins, '__import__', no_gpu), redirect_stdout(output):
            prepared = self.prepare(); self.assertEqual(prepared['planned_calls'], 12)
            self.assertEqual(r.check_run(self.run, True, ENV)['pending'], 12)
            first = r.run_calls(self.run, transport=self.transport, environ=ENV)
            self.assertEqual(first['external_calls_this_run'], 12)
            again = r.run_calls(self.run, transport=self.transport, environ=ENV)
            self.assertEqual(again['external_calls_this_run'], 0)
            data = r.read_completed(self.run)
        self.assertEqual(len(self.calls), 12)
        self.assertEqual(len(data['records']), 12); self.assertFalse(data['pending_call_ids'])
        self.assertEqual(data['budget']['reserved_calls'], 12)
        from tools.compare_review_api_validation import _api_rows
        metadata = r.d.read(self.reference / 'dataset/READY.json')['metadata']
        comparison_rows = _api_rows(data, metadata, r.d.file_hash(self.reference / 'dataset/READY.json'), self.validation)
        self.assertEqual([row['condition'] for row in comparison_rows], list(r.CONDITIONS))
        self.assertTrue(all(row['coverage'] == 1 for row in comparison_rows))
        self.assertTrue(all(row['full_metrics'] is not None for row in comparison_rows))
        for offset in range(0, 12, 4):
            bodies = []
            for url, payload in self.calls[offset:offset + 4]:
                bodies.append(payload['input'][0]['content'][0]['text'] if 'openai.com' in url else payload['contents'][0]['parts'][0]['text'])
            self.assertEqual(bodies, [bodies[0]] * 4)
            self.assertNotIn('validation:', bodies[0]); self.assertNotIn('::', bodies[0])
        conditions = data['plan']['conditions']
        for first, second in ((conditions[0], conditions[1]), (conditions[2], conditions[3])):
            self.assertEqual(first['model'], second['model'])
            self.assertTrue(second['instructions'].startswith(first['instructions'] + '\n판독 지침:'))
        self.assertEqual(conditions[0]['instructions'], conditions[2]['instructions'])
        self.assertEqual(conditions[1]['instructions'], conditions[3]['instructions'])
        self.assertNotIn(FAKE, output.getvalue())
        for path in self.run.rglob('*'):
            if path.is_file() and path.suffix != '.sqlite':
                self.assertNotIn(FAKE.encode(), path.read_bytes())
        for row in data['records']:
            self.assertNotIn('raw_response', row); self.assertNotIn('parsed', row)
            self.assertIsNone(row['actual_cost_usd']); self.assertEqual(row['usage_status'], 'OBSERVED')
            self.assertFalse(row['unknown_charge'])

    def test_bad_auth_halts_after_one_attempt_and_never_retries(self):
        self.prepare(); calls = []
        def failed(*args):
            calls.append(1); raise HTTPError('https://api.openai.com', 401, 'do-not-echo-key', {}, None)
        with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, 'HALTED'):
            r.run_calls(self.run, transport=failed, environ=ENV)
        self.assertEqual(len(calls), 1)
        data = r.read_completed(self.run); self.assertEqual(len(data['records']), 1)
        self.assertIsNone(data['records'][0]['labels']); self.assertTrue(data['records'][0]['unknown_charge'])
        with self.assertRaisesRegex(ValueError, 'SEVERE_PROVIDER_FAILURE'):
            r.run_calls(self.run, transport=self.transport, environ=ENV)
        self.assertFalse(self.calls)

    def test_invalid_model_request_halts_and_pacing_is_fixed_not_retry(self):
        self.config['min_request_interval_seconds'] = 6; write(self.config_file, self.config); self.prepare()
        clock = [0.]; starts = []; sleeps = []
        def paced(url, headers, payload, timeout):
            starts.append(clock[0]); clock[0] += .1
            return self.transport(url, headers, payload, timeout)
        def advance(seconds):
            sleeps.append(seconds); clock[0] += seconds
        with patch.object(r.time, 'monotonic', lambda: clock[0]), patch.object(r.time, 'sleep', advance), redirect_stdout(io.StringIO()):
            r.run_calls(self.run, transport=paced, environ=ENV)
        self.assertEqual(len(starts), 12); self.assertEqual(len(sleeps), 11)
        self.assertTrue(all(b - a >= 6 - 1e-9 for a, b in zip(starts, starts[1:])))
        other = self.root / 'invalid-model-run'; r.prepare_run(self.config_file, self.reference, ROOT, other)
        attempted = []
        def invalid(*args):
            attempted.append(1); raise HTTPError('https://api.openai.com', 400, 'unsupported-model', {}, None)
        with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, 'HALTED:PROVIDER_REQUEST_REJECTED'):
            r.run_calls(other, transport=invalid, environ=ENV)
        self.assertEqual(len(attempted), 1)
        with self.assertRaisesRegex(ValueError, 'SEVERE_PROVIDER_FAILURE'):
            r.run_calls(other, transport=invalid, environ=ENV)
        self.assertEqual(len(attempted), 1)

    def test_interrupted_inflight_attempt_remains_reserved_and_cannot_be_replayed(self):
        self.prepare()
        def interrupted(*args):
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            r.run_calls(self.run, transport=interrupted, environ=ENV)
        data = r.read_completed(self.run)
        self.assertEqual(data['budget']['reserved_calls'], 1)
        self.assertEqual(len(data['unknown_call_ids']), 1)
        with self.assertRaisesRegex(ValueError, 'PREVIOUS_DELIVERY_UNKNOWN'):
            r.run_calls(self.run, transport=self.transport, environ=ENV)
        self.assertFalse(self.calls)

    def test_reserved_unknown_lost_budget_and_tampered_config_fail_closed(self):
        self.prepare(); data = r.read_completed(self.run)
        benchmark, _ = r._modules(ROOT); benchmark.Budget(self.run / 'budget.sqlite').reserve(data['entries'][0]['call_id'])
        with self.assertRaisesRegex(ValueError, 'PREVIOUS_DELIVERY_UNKNOWN'):
            r.run_calls(self.run, transport=self.transport, environ=ENV)
        self.assertEqual(r.read_completed(self.run)['unknown_call_ids'], [data['entries'][0]['call_id']])
        (self.run / 'budget.sqlite').unlink()
        with self.assertRaises(ValueError):
            r.run_calls(self.run, transport=self.transport, environ=ENV)
        self.assertFalse((self.run / 'budget.sqlite').exists()); self.assertFalse(self.calls)

    def test_parse_failure_preserves_usage_and_null_prediction_without_raw_text(self):
        self.prepare()
        def malformed(url, headers, payload, timeout):
            response = self.transport(url, headers, payload, timeout)
            if 'openai.com' in url:
                response['output'][0]['content'][0]['text'] = 'malformed synthetic assistant output'
            return response
        with redirect_stdout(io.StringIO()):
            r.run_calls(self.run, transport=malformed, environ=ENV)
        data = r.read_completed(self.run)
        self.assertEqual(sum(row['ok'] for row in data['records']), 6)
        failed = next(row for row in data['records'] if not row['ok'])
        self.assertIsNone(failed['labels']); self.assertEqual(failed['usage']['input_tokens'], 100)
        self.assertEqual(failed['usage_status'], 'OBSERVED'); self.assertTrue(failed['unknown_charge'])
        self.assertNotIn('malformed synthetic assistant output', (self.run / 'budget.sqlite').read_bytes().decode('latin1'))

    def test_explicit_cost_model_and_generation_freeze_and_live_gates(self):
        self.config['max_estimated_usd'] = 1e-12; write(self.config_file, self.config)
        with self.assertRaisesRegex(ValueError, 'PLANNING_ESTIMATE'):
            self.prepare()
        self.assertFalse(self.run.exists())
        self.config['max_estimated_usd'] = 20.; write(self.config_file, self.config); self.prepare()
        self.assertEqual(r.run_calls(self.run, environ=ENV)['status'], 'BLOCKED_LIVE_CALLS_DISABLED')
        with self.assertRaisesRegex(ValueError, 'SYNTHETIC_INPUT'):
            r.run_calls(self.run, allow_live=True, environ={**ENV, 'YOUTOPIA_REVIEW_API_ALLOW_LIVE': '1'})
        with self.assertRaisesRegex(ValueError, 'API_KEY_PRESENCE'):
            r.check_run(self.run, True, {})
        run = r.d.read(self.run / 'run.json'); run['models']['openai'] = 'silently-changed-model'; write(self.run / 'run.json', run)
        with self.assertRaisesRegex(ValueError, 'FROZEN_API_RUN'):
            r.run_calls(self.run, transport=self.transport, environ=ENV)
        self.assertFalse(self.calls)

    def test_usage_estimates_do_not_double_count_reasoning_or_assume_discounts(self):
        usage = r._usage('openai', {'usage': {'input_tokens': 100, 'output_tokens': 20,
            'input_tokens_details': {'cached_tokens': 50}, 'output_tokens_details': {'reasoning_tokens': 5}}})
        cost, status = r._cost_estimate('openai', usage, self.config['pricing_usd']['openai'])
        self.assertAlmostEqual(cost, (50 * .1 + 50 * .01 + 20 * .5) / 1e6)
        self.assertEqual(status, 'USAGE_COMPONENT_PRICE_ESTIMATE_WITH_ASSUMED_ZERO_FIELDS')
        gemini = r._usage('gemini', {'usageMetadata': {'promptTokenCount': 100, 'candidatesTokenCount': 20, 'thoughtsTokenCount': 5}})
        self.assertAlmostEqual(r._cost_estimate('gemini', gemini, self.config['pricing_usd']['gemini'])[0], (100 * .1 + 25 * .5) / 1e6)
        gemini['thoughts_output_tokens'] = None
        self.assertIsNone(r._cost_estimate('gemini', gemini, self.config['pricing_usd']['gemini'])[0])
        writes = r._usage('openai', {'usage': {'input_tokens': 12000, 'output_tokens': 20,
            'input_tokens_details': {'cached_tokens': 4000, 'cache_write_tokens': 7000,
                'cache_write_tokens_details': {'ttl_30m_tokens': 5000, 'ttl_12h_tokens': 2000}}}})
        expected = (1000 * .1 + 4000 * .01 + 5000 * .125 + 2000 * .25 + 20 * .5) / 1e6
        self.assertAlmostEqual(r._cost_estimate('openai', writes, self.config['pricing_usd']['openai'])[0], expected)
        writes['cached_input_tokens'] = 13000
        self.assertIsNone(r._cost_estimate('openai', writes, self.config['pricing_usd']['openai'])[0])
        usage['cache_write_tokens_unallocated'] = 7
        self.assertIsNone(r._cost_estimate('openai', usage, self.config['pricing_usd']['openai'])[0])


if __name__ == '__main__':
    unittest.main()
