"""Synthetic main-job to local-worker to sealed-result tests, without GPU/network."""
from contextlib import redirect_stdout
import copy
import importlib.util
import io
from pathlib import Path
import socket
import tempfile
import types
import unittest
from unittest.mock import patch
import uuid

SPEC = importlib.util.spec_from_file_location('analysis_worker_test', Path(__file__).with_name('run_review_analysis_job.py'))
w = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(w)


class FakePredictor:
    calls = []
    mode = 'normal'
    def __init__(self, model, runtime): self.model = model
    def predict(self, text):
        self.calls.append(text)
        if 'fail' in text: raise ValueError('INVALID_OUTPUT_JSON')
        if 'abstain' in text: return {'labels': [], 'parentLabels': [], 'status': 'ABSTAINED', 'errorCode': 'NATIVE_NO_MAPPED_EVALUATION'}
        if self.mode == 'bad_parent': return {'labels': ['SOUND.MUSIC_BGM::긍정'], 'parentLabels': ['STORY::부정'], 'status': 'ANALYZED', 'errorCode': None}
        if self.mode == 'fabricated_leaf': return {'labels': ['SOUND.MUSIC_BGM::긍정'], 'parentLabels': ['SOUND::긍정'], 'status': 'ANALYZED', 'errorCode': None}
        if 'empty' in text: return {'labels': [], 'parentLabels': [], 'status': 'NO_ASPECT_PREDICTED', 'errorCode': None}
        return {'labels': ['SOUND.MUSIC_BGM::긍정'], 'parentLabels': ['SOUND::긍정'], 'status': 'ANALYZED', 'errorCode': None}


class JobTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name); self.job = self.base / 'job'; self.job.mkdir()
        self.job_id = str(uuid.uuid4())
        settings = {'runtimeTools': '/synthetic/tools', 'outputPolicy': 'STRICT_CANONICAL_V1', 'runtimeCodeSha256': {}}
        self.model = {'schema': w.MODEL_SCHEMA, 'family': 'QWEN_PUBLIC', 'id': 'synthetic', 'version': 'a' * 64,
                      'taxonomyVersion': 'v0.6', 'labelSchemaSha256': w.LEAF_SCHEMA, 'granularity': 'LEAF',
                      'decisionKind': 'GENERATION_LABELS', 'threshold': None,
                      'settings': settings, 'settingsSha256': w.digest(w.canonical(settings))}
        self.rows = []
        for index, text in enumerate(['secret opinion', 'empty opinion', 'fail opinion', 'abstain opinion']):
            source = {'createdAt': '2026-11-29T01:00:00Z', 'updatedAt': '2026-11-29T02:00:00Z',
                      'collectedAt': '2026-12-01T01:00:00Z', 'fetchedAt': '2026-12-01T00:59:59Z',
                      'votedUp': False, 'playtimeAtReviewMinutes': 37, 'playtimeTotalMinutes': 100,
                      'language': 'korean', 'observationSha256': 'b' * 64}
            row = {'schema': 'youtopia.review-analysis.input.v1', 'jobId': self.job_id, 'ordinal': index,
                   'appId': 570, 'reviewId': str(10000 + index), 'text': text,
                   'textSha256': w.digest(text), 'source': source}
            revision = {key: row[key] for key in ('appId', 'reviewId', 'text', 'textSha256')}
            revision.update({key: source[key] for key in ('language', 'createdAt', 'updatedAt', 'votedUp', 'playtimeAtReviewMinutes')})
            row['revisionSha256'] = w.digest(w.canonical(revision)); self.rows.append(row)
        self.manifest = {'schema': w.JOB_SCHEMA, 'jobId': self.job_id, 'preparedAt': '2026-12-01T02:00:00Z',
                         'window': {'from': '2026-11-01T00:00:00Z', 'to': '2026-12-01T00:00:00Z'},
                         'model': self.model, 'modelKey': w.digest(w.canonical(self.model)), 'count': len(self.rows), 'appIds': [570]}
        self.seal()
        self.runtime = {'leaves': ['SOUND.MUSIC_BGM::긍정'], 'parents': ['SOUND::긍정', 'STORY::부정'],
                        'mapping': {'SOUND.MUSIC_BGM::긍정': 'SOUND::긍정'}}
        FakePredictor.calls = []; FakePredictor.mode = 'normal'
        self.lock = str(self.base / 'model.lock')

    def seal(self):
        content = ''.join(w.canonical(x) + '\n' for x in self.rows).encode()
        (self.job / 'inputs.jsonl').write_bytes(content)
        self.manifest['files'] = {'inputs.jsonl': {'sha256': w.digest(content), 'bytes': len(content), 'rows': len(self.rows)}}
        (self.job / 'manifest.json').write_text(w.canonical(self.manifest))
        (self.job / 'READY.json').write_text(w.canonical({'schema': w.JOB_SCHEMA, 'manifestSha256': w.file_hash(self.job / 'manifest.json')}))

    def execute_job(self, result=None):
        target = result or self.base / 'results'; captured = io.StringIO()
        with redirect_stdout(captured), patch.object(socket, 'socket', side_effect=AssertionError('NO NETWORK')):
            result = w.run_job(self.job, target, predictor_factory=FakePredictor,
                               model_loader=lambda model: self.runtime, clock=lambda: '2026-12-01T03:00:00Z', lock=self.lock)
        return target, result, captured.getvalue()

    def test_text_only_model_input_and_full_result_provenance_statuses(self):
        target, result, log = self.execute_job()
        self.assertEqual(FakePredictor.calls, [x['text'] for x in self.rows])
        records = [w.parse(x) for x in (target / 'results.jsonl').read_text().splitlines()]
        self.assertEqual([x['status'] for x in records], ['ANALYZED', 'NO_ASPECT_PREDICTED', 'FAILED', 'ABSTAINED'])
        for source, output in zip(self.rows, records):
            for key in ('jobId', 'ordinal', 'appId', 'reviewId', 'revisionSha256', 'textSha256'):
                self.assertEqual(source[key], output[key])
            self.assertNotIn('text', output); self.assertNotIn('source', output)
        self.assertEqual(records[2]['errorCode'], 'INVALID_OUTPUT_JSON')
        self.assertEqual(records[2]['labels'], [])
        self.assertIsNone(records[1]['errorCode'])
        self.assertFalse(result['trainingExecuted']); self.assertEqual(result['apiRequests'], 0)
        self.assertNotIn('secret opinion', log); self.assertNotIn('10000', log)
        manifest = w.read(target / 'manifest.json')
        self.assertEqual(manifest['inputSha256'], self.manifest['files']['inputs.jsonl']['sha256'])
        self.assertEqual(manifest['model'], self.model)
        self.assertEqual(manifest['files']['results.jsonl']['sha256'], w.file_hash(target / 'results.jsonl'))
        self.assertEqual(w.read(target / 'READY.json'), {'schema': w.RESULT_SCHEMA,
            'manifestSha256': w.file_hash(target / 'manifest.json')})
        self.assertTrue(w.read(target / 'worker-report.json')['mockedRuntime'])

    def test_input_mutation_rejected_before_model_instantiation(self):
        (self.job / 'inputs.jsonl').write_text('{}\n')
        with self.assertRaisesRegex(ValueError, 'INPUT_BYTES_CHANGED'): self.execute_job()
        self.assertEqual(FakePredictor.calls, [])

    def test_source_revision_or_window_mutation_rejected(self):
        for change in ('timestamp', 'revision', 'window', 'ordinal'):
            rows = copy.deepcopy(self.rows); original = copy.deepcopy(self.manifest)
            if change == 'timestamp': self.rows[0]['source']['createdAt'] = '2026-11-29T01:00:01Z'
            if change == 'revision': self.rows[0]['revisionSha256'] = 'c' * 64
            if change == 'window': self.manifest['window']['to'] = '2026-11-01T00:00:00Z'
            if change == 'ordinal': self.rows[0]['ordinal'] = 7
            self.seal()
            with self.assertRaises(ValueError): w.validate_job(self.job)
            self.rows = rows; self.manifest = original
        self.seal()

    def test_model_or_profile_mutation_rejected(self):
        self.manifest['model']['settings']['outputPolicy'] = 'CHANGED'
        self.seal()
        with self.assertRaisesRegex(ValueError, 'MODEL_SPEC_REQUIRED'): w.validate_job(self.job)

    def test_leaf_parent_projection_disagreement_never_succeeds(self):
        FakePredictor.mode = 'bad_parent'
        target, result, log = self.execute_job()
        first = w.parse((target / 'results.jsonl').read_text().splitlines()[0])
        self.assertEqual(first['status'], 'FAILED'); self.assertEqual(first['labels'], [])
        self.assertEqual(first['parentLabels'], [])

    def test_parent_model_never_fabricates_leaf(self):
        self.model.update(family='STEAMGAUGE_NATIVE', granularity='PARENT', labelSchemaSha256=w.PARENT_SCHEMA,
                          decisionKind='NATIVE_SUBJECT_POLARITY')
        self.manifest['modelKey'] = w.digest(w.canonical(self.model)); self.seal()
        FakePredictor.mode = 'fabricated_leaf'
        target, result, log = self.execute_job()
        first = w.parse((target / 'results.jsonl').read_text().splitlines()[0])
        self.assertEqual(first['status'], 'FAILED'); self.assertEqual(first['labels'], [])

    def test_output_and_lock_are_not_overwritten_or_shared_with_training(self):
        target, result, log = self.execute_job()
        with self.assertRaisesRegex(ValueError, 'NEW_PRIVATE_RESULT'): self.execute_job(target)
        with w.inference_lock(self.lock):
            with self.assertRaisesRegex(ValueError, 'LOCK_BUSY'): self.execute_job(self.base / 'second')

    def test_unknown_runtime_source_is_not_imported(self):
        with self.assertRaises(ValueError): w.verify_runtime(self.base, 'QWEN_PUBLIC')
        with self.assertRaises(ValueError): w.verify_runtime(self.base, 'UNKNOWN')

    def test_zero_review_job_keeps_selected_scope_without_loading_a_predictor(self):
        self.rows = []; self.manifest['count'] = 0; self.seal()
        with patch.object(w, 'Predictor', side_effect=AssertionError('NO MODEL LOAD')):
            target, result, log = self.execute_job()
        self.assertEqual(result['count'], 0)
        self.assertEqual((target / 'results.jsonl').read_bytes(), b'')
        self.assertFalse(w.read(target / 'worker-report.json')['modelInferenceExecuted'])
        self.assertEqual(FakePredictor.calls, [])

    def test_manifest_ready_and_explicit_app_scope_are_required(self):
        (self.job / 'READY.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'SEALED_JOB'): w.validate_job(self.job)
        self.seal(); self.manifest['appIds'] = [730]; self.seal()
        with self.assertRaisesRegex(ValueError, 'UNCHANGED_COMPLETE_JOB_ROWS'): w.validate_job(self.job)


class OutputAdapterTests(unittest.TestCase):
    def setUp(self):
        self.allowed = {'SOUND.MUSIC_BGM::긍정', 'SOUND.MUSIC_BGM::부정'}

    def test_only_explicit_registered_lossless_shapes(self):
        self.assertEqual(w.format_adapter('{"labels":[]}', self.allowed), [])
        self.assertEqual(w.format_adapter('{"SOUND.MUSIC_BGM":"긍정"}', self.allowed), ['SOUND.MUSIC_BGM::긍정'])
        self.assertEqual(w.format_adapter('{"SOUND.MUSIC_BGM::긍정","SOUND.MUSIC_BGM::부정"}', self.allowed), sorted(self.allowed))

    def test_empty_unknown_neutral_fences_duplicate_keys_never_invent_or_drop(self):
        for raw in ('{}', '[]', '{"UNKNOWN":"긍정"}', '{"SOUND.MUSIC_BGM":"중립"}',
                    '{"labels":[],"reason":"anything"}', '```json\n{"labels":[]}\n```',
                    '{"SOUND.MUSIC_BGM":"긍정","SOUND.MUSIC_BGM":"부정"}',
                    '{"SOUND.MUSIC_BGM::긍정","UNKNOWN::부정"}',
                    '{"SOUND.MUSIC_BGM::긍정","SOUND.MUSIC_BGM::긍정"}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError): w.format_adapter(raw, self.allowed)


class RuntimeAdapterTests(unittest.TestCase):
    def test_native_parent_union_and_abstention_preserve_parent_granularity(self):
        calls = []
        reader = types.SimpleNamespace(predict_review=lambda text: calls.append(text) or [{'parent_label': 'SOUND::긍정'}])
        rt = {'native': types.SimpleNamespace(Reader=lambda cfg: reader), 'native_config': {}, 'parents': ['SOUND::긍정']}
        predictor = w.Predictor({'family': 'STEAMGAUGE_NATIVE'}, rt)
        self.assertEqual(predictor.predict('actual text only'), {'labels': [], 'parentLabels': ['SOUND::긍정'], 'status': 'ANALYZED', 'errorCode': None})
        reader.predict_review = lambda text: [{'parent_label': None}]
        empty = predictor.predict('same text')
        self.assertEqual(empty['status'], 'ABSTAINED'); self.assertEqual(empty['labels'], [])
        self.assertEqual(calls, ['actual text only'])

    def test_frozen_human_head_uses_saved_threshold_and_all_146_outputs(self):
        import numpy as np
        labels = ['SOUND.TARGET_%s::긍정' % i for i in range(146)]
        values = np.zeros((1, 146), dtype=np.float32); values[0, 5] = .8
        head = types.SimpleNamespace(n=types.SimpleNamespace(),
            FrozenFeatures=lambda cfg: types.SimpleNamespace(feature=lambda text: (np.array([1., 2.]), {})),
            scores=lambda feature, state: values)
        rt = {'head': head, 'native_config': {}, 'state': {'mean': np.array([0., 0.])}, 'leaves': labels,
              'mapping': {x: 'SOUND::긍정' for x in labels}}
        model = {'family': 'STEAMGAUGE_HUMAN_HEAD', 'threshold': .7}
        predictor = w.Predictor(model, rt)
        self.assertEqual(predictor.predict('text')['labels'], [labels[5]])
        model['threshold'] = .9
        self.assertEqual(predictor.predict('text')['status'], 'NO_ASPECT_PREDICTED')

    def test_qwen_public_format_policy_is_explicit_and_model_input_is_text_only(self):
        calls = []
        engine = types.SimpleNamespace(infer=lambda prompt, text: calls.append((prompt, text)) or {
            'text': '{"SOUND.MUSIC_BGM":"긍정"}', 'output_limit_reached': False})
        qwen = types.SimpleNamespace(QwenEngine=lambda path: engine,
            parse_output=lambda *args: (_ for _ in ()).throw(ValueError('INVALID_OUTPUT_SCHEMA')))
        rt = {'qwen': qwen, 'model_path': '/synthetic', 'prompt': 'definitions only',
              'leaves': ['SOUND.MUSIC_BGM::긍정'], 'mapping': {'SOUND.MUSIC_BGM::긍정': 'SOUND::긍정'}}
        model = {'family': 'QWEN_PUBLIC', 'settings': {'outputPolicy': 'STRICT_CANONICAL_V1'}}
        predictor = w.Predictor(model, rt)
        with self.assertRaisesRegex(ValueError, 'SCHEMA'): predictor.predict('body')
        model['settings']['outputPolicy'] = 'FORMAT_ADAPTER_V1'
        self.assertEqual(predictor.predict('body')['labels'], ['SOUND.MUSIC_BGM::긍정'])
        self.assertEqual(calls, [('definitions only', 'body'), ('definitions only', 'body')])

    def test_qwen_adapter_is_loaded_local_and_frozen_without_training(self):
        model_object = types.SimpleNamespace(eval=lambda: model_object)
        engine = types.SimpleNamespace(model=model_object)
        peft = types.ModuleType('peft'); captured = []
        peft.PeftModel = types.SimpleNamespace(from_pretrained=lambda *args, **kw: captured.append((args, kw)) or model_object)
        runtime = {'qwen': types.SimpleNamespace(QwenEngine=lambda path: engine), 'model_path': '/synthetic',
                   'adapter_path': Path('/synthetic/training/epoch-1')}
        with patch.dict('sys.modules', {'peft': peft}):
            predictor = w.Predictor({'family': 'QWEN_QLORA'}, runtime)
        self.assertIs(predictor.engine.model, model_object)
        self.assertEqual(captured[0][1], {'local_files_only': True, 'is_trainable': False})


if __name__ == '__main__': unittest.main()
