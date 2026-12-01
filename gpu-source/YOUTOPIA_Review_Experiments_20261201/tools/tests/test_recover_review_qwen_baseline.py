"""Synthetic technical/semantic separation; no real reviews, CUDA or providers."""
from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import socket
import stat
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('qwen_recovery_test', Path(__file__).resolve().parents[1] / 'recover_review_qwen_baseline.py')
r = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(r)


class Engine:
    calls = []
    fail_runtime = False
    valid = False

    def __init__(self, model_path):
        self.model_path = model_path

    def input_tokens(self, instructions, text): return len(text) + 10

    def infer(self, instructions, text):
        self.calls.append((instructions, text))
        if self.fail_runtime: raise RuntimeError('synthetic runtime exception')
        raw = '{"labels":[]}' if self.valid else '{"labels":[],"private_unknown_field":"SECRET_RAW_CONTENT"}'
        return {'text': raw, 'input_tokens': self.input_tokens(instructions, text),
                'output_tokens': 8, 'seconds': .1, 'output_limit_reached': False, 'peak_allocated_gpu_bytes': 10}

    def facts(self):
        return {'dtype': 'torch.bfloat16', 'device': 'cuda:0', 'gpu': 'synthetic', 'peak_allocated_gpu_bytes': 10}


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name); self.root = self.base / 'baseline'; (self.root / 'inputs').mkdir(parents=True)
        self.prompt = {'instructions': 'frozen instructions'}
        self.mapping = {'SOUND.MUSIC_BGM::긍정': 'SOUND::긍정'}
        self.rows = [{'key': 'SECRET_KEY_' + str(i), 'text': 'SECRET_BODY_' + str(i) + 'x' * i,
                      'text_sha256': r.s.digest('SECRET_BODY_' + str(i) + 'x' * i),
                      'split': 'validation', 'gold': []} for i in range(99)]
        self.config = {'synthetic': False, 'condition': 'qwen3_4b_prompt', 'generation': r.q.GENERATION,
                       'model': {'model_id': r.q.MODEL_ID, 'revision': r.q.MODEL_REVISION},
                       'model_path': 'synthetic-model', 'source_api_run': 'synthetic-api', 'source_v1_run': 'synthetic-v1',
                       'source_api_condition': 'openai_prompt', 'identities': {'dataset_sha256': 'synthetic'},
                       'code_identity': {'synthetic': 'hash'}}
        for name, value in [('run.json', self.config), ('inputs/validation.json', self.rows),
                            ('inputs/prompt.json', self.prompt), ('inputs/parent_mapping.json', self.mapping)]:
            r.q.write(self.root / name, value)
        (self.root / 'smoke').mkdir()
        self.smoke_rows = []
        for i in [98, 0]:
            row = self.rows[i]
            self.smoke_rows.append({k: row[k] for k in ['key', 'split', 'text_sha256', 'gold']} | {
                'ok': False, 'status': 'FAILED', 'predicted': None, 'error_code': 'INVALID_OUTPUT_SCHEMA',
                'input_tokens': len(row['text']) + 10, 'output_tokens': 7, 'seconds': .1,
                'raw_output_sha256': 'a' * 64, 'output_limit_reached': False})
        self.report = {'schema': r.q.SCHEMA, 'stage': 'smoke', 'status': 'PARTIAL_FAILURE',
                       'run_sha256': r.q.file_hash(self.root / 'run.json'), 'condition': self.config['condition'],
                       'model': self.config['model'], 'code_identity': self.config['code_identity'],
                       'identities': self.config['identities'], 'generation': r.q.GENERATION,
                       'planned_reviews': 2, 'synthetic': False, 'mocked_engine': False,
                       'gpu_inference_executed': True, 'training_executed': False, 'api_requests': 0,
                       'final_test_opened': False, 'longest_validation_review_included': True,
                       'maximum_input_tokens': self.smoke_rows[0]['input_tokens'], 'seconds': 1.,
                       'runtime': Engine('synthetic').facts()}
        self.seal_smoke()
        self.old = {p.name: p.read_bytes() for p in (self.root / 'smoke').iterdir()}
        patches = [patch.object(r.q, 'check', return_value=self.config),
                   patch.object(r.q, 'load_sources', return_value=(self.rows, self.prompt, self.mapping, self.config['identities'], False)),
                   patch.object(socket, 'create_connection', side_effect=AssertionError('network forbidden'))]
        for p in patches: p.start(); self.addCleanup(p.stop)
        self.lock = str(self.base / 'gpu.lock'); Engine.calls = []; Engine.valid = False; Engine.fail_runtime = False

    def seal_smoke(self):
        (self.root / 'smoke/report.json').write_text(r.s.canonical(self.report))
        (self.root / 'smoke/validation_predictions.jsonl').write_text(''.join(r.s.canonical(x) + '\n' for x in self.smoke_rows))
        ready = {'schema': r.q.SCHEMA, 'files': {p.name: r.q.file_hash(p) for p in (self.root / 'smoke').iterdir() if p.name != 'READY.json'}}
        (self.root / 'smoke/READY.json').write_text(r.s.canonical(ready))

    def test_gate_accepts_only_real_gpu_plus_format_failure(self):
        config, rows, prompt, mapping, receipt = r.technical_gate(self.root)
        self.assertEqual(receipt['status'], 'GPU_TECHNICAL_PASS_OUTPUT_CONTRACT_FAILED')
        self.assertFalse(receipt['posthoc_output_repair'])
        self.assertEqual(len(rows), 99)
        for field, value in [('mocked_engine', True), ('synthetic', True), ('gpu_inference_executed', False),
                             ('longest_validation_review_included', False), ('seconds', None)]:
            old = self.report[field]; self.report[field] = value; self.seal_smoke()
            with self.assertRaises(ValueError): r.technical_gate(self.root)
            self.report[field] = old
        self.seal_smoke()

    def test_context_output_limit_or_changed_gold_blocks_recovery(self):
        for field, value in [('error_code', 'INPUT_CONTEXT_LIMIT_EXCEEDED_NO_TRUNCATION'),
                             ('output_limit_reached', True), ('gold', ['SOUND.MUSIC_BGM::긍정']),
                             ('text_sha256', 'changed'), ('seconds', -1), ('predicted', [])]:
            old = self.smoke_rows[0][field]; self.smoke_rows[0][field] = value; self.seal_smoke()
            with self.assertRaises(ValueError): r.technical_gate(self.root)
            self.smoke_rows[0][field] = old
        self.seal_smoke()

    def test_diagnose_private_raw_and_safe_stdout_does_not_mutate_smoke(self):
        target = self.base / 'diagnostic'; stdout = io.StringIO()
        with redirect_stdout(stdout): report = r.execute(self.root, 'diagnose', target, self.lock, Engine)
        self.assertEqual(report['status'], 'PARTIAL_FAILURE')
        self.assertEqual(report['planned_reviews'], 2)
        self.assertEqual(len(Engine.calls), 2)
        self.assertEqual([text for ins, text in Engine.calls], [self.rows[98]['text'], self.rows[0]['text']])
        self.assertTrue(report['mocked_engine'])
        for token in ['SECRET_KEY_', 'SECRET_BODY_', 'SECRET_RAW_CONTENT', 'private_unknown_field']:
            self.assertNotIn(token, stdout.getvalue())
        for p in (target / 'raw_outputs').iterdir():
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
            self.assertIn('SECRET_RAW_CONTENT', p.read_text())
        self.assertEqual(self.old, {p.name: p.read_bytes() for p in (self.root / 'smoke').iterdir()})
        self.assertFalse((self.root / 'run').exists())

    def test_full99_fresh_strict_failures_null_and_original_schema_preserved(self):
        with redirect_stdout(io.StringIO()):
            r.execute(self.root, 'diagnose', self.base / 'diagnostic', self.lock, Engine)
            report = r.execute(self.root, 'run', lock=self.lock, engine_factory=Engine)
        self.assertEqual(len(Engine.calls), 101)
        self.assertEqual(report['planned_reviews'], 99)
        self.assertEqual(report['coverage'], 0)
        self.assertEqual(report['schema'], r.q.SCHEMA)
        self.assertEqual(report['code_identity'], self.config['code_identity'])
        self.assertTrue(report['all99_freshly_generated'])
        self.assertFalse(report['old_two_predictions_reused'])
        self.assertNotIn('metrics', report)
        rows = [r.s.parse(x) for x in (self.root / 'run/validation_predictions.jsonl').read_text().splitlines()]
        self.assertEqual(len(rows), 99)
        self.assertTrue(all(x['predicted'] is None and not x['ok'] for x in rows))
        self.assertEqual(report['api_requests'], 0)
        self.assertFalse(report['final_test_opened'])
        with self.assertRaisesRegex(ValueError, 'ALREADY_EXISTS'):
            r.execute(self.root, 'run', lock=self.lock, engine_factory=Engine)

    def test_valid_empty_json_is_success_unlike_format_failure(self):
        Engine.valid = True
        with redirect_stdout(io.StringIO()): report = r.execute(self.root, 'run', lock=self.lock, engine_factory=Engine)
        self.assertEqual(report['coverage'], 1)
        self.assertEqual(report['metrics']['parent_24']['reviews'], 99)
        self.assertEqual(report['status'], 'PASS')
        self.assertEqual(report['metrics']['parent_24']['no_aspect']['correct_reviews'], 99)

    def test_actual_runtime_exception_stops_without_complete_ready(self):
        Engine.fail_runtime = True
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(RuntimeError): r.execute(self.root, 'run', lock=self.lock, engine_factory=Engine)
        self.assertTrue((self.root / 'run/CLAIM.json').is_file())
        self.assertFalse((self.root / 'run/READY.json').exists())

    def test_structural_summary_does_not_disclose_unknown_keys_or_values(self):
        safe = r.safe_structure('{"PRIVATE_KEY":"PRIVATE_VALUE","labels":[]}')
        self.assertNotIn('PRIVATE_KEY', json.dumps(safe))
        self.assertNotIn('PRIVATE_VALUE', json.dumps(safe))
        self.assertTrue(safe['has_labels'])
        self.assertEqual(safe['top_key_count'], 2)
        self.assertTrue(r.safe_structure('```json\n{}\n```')['markdown_fence_seen'])


if __name__ == '__main__': unittest.main()
