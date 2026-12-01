"""CPU synthetic QLoRA workflow checks; no public weights, CUDA or API calls."""
from contextlib import redirect_stdout, nullcontext
import importlib.util
import io
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch, Mock

SPEC = importlib.util.spec_from_file_location('qwen_lora_test_subject', Path(__file__).resolve().parents[1] / 'run_review_qwen_lora.py')
r = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(r)


class Tokenizer:
    def apply_chat_template(self, messages, tokenize=True, add_generation_prompt=False):
        text = ''.join('[' + x['role'] + ']' + x['content'] for x in messages)
        if add_generation_prompt:
            text += '[assistant]'
        elif messages[-1]['role'] == 'assistant':
            text += '[end]'
        return list(text.encode())


class FakeTrain:
    encoded_splits = []
    updated_tokens = []
    saved = []
    instances = 0

    def __init__(self, model_path, profile):
        type(self).instances += 1
        self.profile = profile; self.steps = 0

    def encode(self, instructions, row, mapping):
        self.encoded_splits.append(row['split'])
        return r.supervised_tokens(Tokenizer(), instructions, row, mapping, self.profile)

    def update(self, encoded):
        self.steps += 1
        self.updated_tokens.append([len(x['input_ids']) for x in encoded])
        return {'reviews': len(encoded), 'loss': 1., 'seconds': .1,
                'full_sequence_tokens': sum(len(x['input_ids']) for x in encoded),
                'finite_loss_and_gradients': True, 'adapter_gradient_nonzero': True,
                'adapter_parameters_changed': True, 'optimizer_steps': self.steps}

    def facts(self):
        return {'trainable_parameters': 3, 'optimizer_steps': self.steps, 'gpu': 'synthetic'}

    def save(self, path):
        self.saved.append(str(path))
        (Path(path) / 'adapter_config.json').write_text('{}')
        (Path(path) / 'adapter_model.safetensors').write_bytes(b'synthetic-safe-weight-receipt')


class FakeEvaluation:
    messages = []
    fail_first = False
    instances = 0

    def __init__(self, model_path, adapter_path):
        type(self).instances += 1; self.calls = 0

    def infer(self, instructions, text):
        self.messages.append((instructions, text)); self.calls += 1
        return {'text': 'bad JSON' if self.fail_first and self.calls == 1 else '{"labels":[]}',
                'output_limit_reached': False, 'input_tokens': 10, 'output_tokens': 4, 'seconds': .1}

    def facts(self):
        return {'gpu': 'synthetic', 'dtype': 'BF16'}


class EncodingTests(unittest.TestCase):
    def setUp(self):
        self.row = {'key': 'train-key', 'split': 'train', 'text': '원문 전체\n끝까지',
                    'gold': ['SOUND.MUSIC_BGM::긍정']}
        self.mapping = {'SOUND.MUSIC_BGM::긍정': 'SOUND::긍정'}

    def test_prompt_body_masked_complete_json_target_and_padding_masked(self):
        encoded = r.supervised_tokens(Tokenizer(), 'frozen definitions', self.row, self.mapping)
        full = bytes(encoded['input_ids']).decode()
        self.assertIn(self.row['text'], full)
        self.assertIn(r.s.canonical({'labels': self.row['gold']}), full)
        self.assertEqual(encoded['labels'][:encoded['prompt_tokens']], [-100] * encoded['prompt_tokens'])
        self.assertEqual(encoded['labels'][encoded['prompt_tokens']:], encoded['input_ids'][encoded['prompt_tokens']:])
        padded = r.collate_one(encoded, len(encoded['input_ids']) + 3)
        self.assertEqual(padded['labels'][0][-3:], [-100, -100, -100])
        self.assertEqual(padded['attention_mask'][0][-3:], [0, 0, 0])

    def test_validation_cannot_receive_supervised_targets(self):
        with self.assertRaisesRegex(ValueError, 'ONLY_TRAIN'):
            r.supervised_tokens(Tokenizer(), 'definitions', dict(self.row, split='validation'), self.mapping)

    def test_unknown_training_label_rejected(self):
        with self.assertRaises(ValueError):
            r.supervised_tokens(Tokenizer(), 'definitions', dict(self.row, gold=['UNKNOWN::긍정']), self.mapping)

    def test_long_input_is_rejected_without_truncation(self):
        for profile in (dict(r.PROFILE, max_input_tokens=2), dict(r.PROFILE, max_sequence_tokens=2)):
            with self.assertRaisesRegex(ValueError, 'NO_TRUNCATION'):
                r.supervised_tokens(Tokenizer(), 'definitions', self.row, self.mapping, profile)

    def test_chat_prefix_change_rejected(self):
        class Drift(Tokenizer):
            def apply_chat_template(self, messages, **kwargs):
                result = super().apply_chat_template(messages, **kwargs)
                if messages[-1]['role'] == 'assistant': result[0] = 1
                return result
        with self.assertRaisesRegex(ValueError, 'CAUSAL_PREFIX'):
            r.supervised_tokens(Drift(), 'definitions', self.row, self.mapping)

    def test_suffix_loss_correct_causal_positions_only_have_gradients(self):
        import torch
        logits = torch.nn.Parameter(torch.randn(6, 7))
        class Model:
            def __call__(self, **kwargs):
                self.call = kwargs
                return types.SimpleNamespace(logits=logits[-kwargs['logits_to_keep']:].unsqueeze(0))
        model = Model()
        cpu_torch = types.SimpleNamespace(long=torch.long, nn=torch.nn,
            tensor=lambda value, dtype, device: torch.tensor(value, dtype=dtype))
        encoded = {'input_ids': [1, 2, 3, 4, 5, 6], 'attention_mask': [1] * 6,
                   'labels': [-100] * 4 + [5, 6], 'target_tokens': 2}
        loss = r.causal_suffix_loss(model, encoded, cpu_torch)
        expected = torch.nn.functional.cross_entropy(logits[3:5].float(), torch.tensor([5, 6]))
        self.assertTrue(torch.allclose(loss, expected))
        loss.backward()
        self.assertEqual(model.call['logits_to_keep'], 3)
        self.assertNotIn('labels', model.call)
        self.assertEqual(torch.count_nonzero(logits.grad[:3]).item(), 0)
        self.assertGreater(torch.count_nonzero(logits.grad[3:5]).item(), 0)
        self.assertEqual(torch.count_nonzero(logits.grad[5]).item(), 0)

    def test_real_cpu_adapter_update_exercises_bf16_autocast_policy_and_parameter_change(self):
        import torch
        parameter = torch.nn.Parameter(torch.ones(2))
        class CpuProxy:
            autocast = Mock(return_value=nullcontext())
            cuda = types.SimpleNamespace(synchronize=lambda: None, max_memory_allocated=lambda: 0)
            def __getattr__(self, name): return getattr(torch, name)
        engine = object.__new__(r.QLoRAEngine)
        engine.torch = CpuProxy(); engine.profile = r.PROFILE; engine.model = object()
        engine.parameters = [('synthetic.lora_B.weight', parameter)]
        engine.optimizer = torch.optim.SGD([parameter], lr=.01); engine.optimizer_steps = 0
        with patch.object(r, 'causal_suffix_loss', side_effect=lambda *args: (parameter ** 2).sum()):
            update = engine.update([{'input_ids': [1, 2, 3]}])
        engine.torch.autocast.assert_called_once_with(device_type='cuda', dtype=torch.bfloat16)
        self.assertTrue(update['adapter_parameters_changed'])
        self.assertTrue(update['finite_loss_and_gradients'])
        self.assertTrue(update['adapter_gradient_nonzero'])
        self.assertEqual(update['optimizer_steps'], 1)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.output = Path(self.tmp.name) / 'experiment'; self.output.mkdir()
        self.config = {'schema': r.SCHEMA, 'condition': r.CONDITION, 'model_path': 'synthetic-base',
            'model': {'model_id': r.q.MODEL_ID, 'revision': r.q.MODEL_REVISION},
            'profile': r.PROFILE, 'generation': r.q.GENERATION, 'synthetic': True,
            'identities': {'dataset_sha256': 'synthetic'}, 'code_identity': {},
            'training_input_identity': {'train_sha256': 'train-sha'},
            'baseline': {'root': 'synthetic-baseline', 'condition': 'qwen3_4b_prompt',
                         'run_sha256': 'b' * 64, 'result_ready_sha256': 'c' * 64}}
        r.q.write(self.output / 'run.json', self.config)
        self.mapping = {'SOUND.MUSIC_BGM::긍정': 'SOUND::긍정'}
        self.train_rows = [{'key': 'train-' + str(i), 'split': 'train', 'text': 'train ' + 'x' * i,
                            'gold': [] if i % 2 else ['SOUND.MUSIC_BGM::긍정']} for i in range(794)]
        self.validation = [{'key': 'validation-' + str(i), 'text_sha256': str(i), 'split': 'validation',
                            'text': 'validation text ' + str(i), 'gold': []} for i in range(99)]
        self.prompt = {'instructions': 'frozen guided instructions'}
        self.state = (self.config, self.train_rows, self.validation, self.prompt, self.mapping)
        self.check_patch = patch.object(r, 'check', return_value=self.state); self.check_patch.start(); self.addCleanup(self.check_patch.stop)
        FakeTrain.encoded_splits = []; FakeTrain.updated_tokens = []; FakeTrain.saved = []; FakeTrain.instances = 0
        FakeEvaluation.messages = []; FakeEvaluation.fail_first = False; FakeEvaluation.instances = 0
        self.lock = str(Path(self.tmp.name) / 'gpu.lock')

    def smoke(self):
        with redirect_stdout(io.StringIO()):
            return r.train(self.output, smoke=True, engine_factory=FakeTrain, lock=self.lock)

    def training(self):
        self.smoke()
        with redirect_stdout(io.StringIO()):
            return r.train(self.output, engine_factory=FakeTrain, lock=self.lock)

    def test_smoke_longest_complete_train_only_and_discards_weights(self):
        report = self.smoke()
        self.assertTrue(report['longest_train_review_included'])
        self.assertEqual(set(FakeTrain.encoded_splits), {'train'})
        self.assertEqual(FakeTrain.saved, [])
        self.assertFalse(report['smoke_weights_saved'])
        self.assertGreater(report['projection']['human794_epoch_seconds'], 0)
        self.assertTrue(report['mocked_engine'])
        with self.assertRaisesRegex(ValueError, 'ALREADY_ATTEMPTED'):
            self.smoke()

    def test_training_reloads_fresh_engine_and_updates_only_794_once(self):
        report = self.training()
        self.assertEqual(FakeTrain.instances, 2)
        self.assertEqual(sum(len(x) for x in FakeTrain.updated_tokens), 796)
        self.assertEqual(report['training']['optimizer_steps'], 100)
        self.assertEqual(report['training']['train_reviews'], 794)
        self.assertTrue(report['training']['human_only'])
        self.assertFalse(report['validation_used_for_gradient'])
        self.assertEqual(report['training']['test_reviews_opened'], 0)
        self.assertTrue((self.output / 'training/epoch-1/adapter_model.safetensors').is_file())
        self.assertFalse(any(self.output.rglob('*.bin')))

    def test_full_training_cannot_start_without_same_run_smoke(self):
        with self.assertRaisesRegex(ValueError, 'SAME_RUN_QLORA_SMOKE_REQUIRED'):
            r.train(self.output, engine_factory=FakeTrain, lock=self.lock)
        self.assertEqual(FakeTrain.instances, 0)

    def test_real_cli_training_rejects_mock_smoke_before_model_loading(self):
        self.smoke()
        self.config['synthetic'] = False
        with patch.object(r, 'QLoRAEngine') as real_engine:
            with self.assertRaisesRegex(ValueError, 'REAL_GPU_QLORA_SMOKE_REQUIRED'):
                r.train(self.output, lock=self.lock)
        real_engine.assert_not_called()
        self.assertFalse((self.output / 'training').exists())

    def test_evaluation_same_prompt_and_original_gold_no_gradient_partial_failure_null(self):
        self.training(); FakeEvaluation.fail_first = True
        with redirect_stdout(io.StringIO()):
            report = r.evaluate(self.output, engine_factory=FakeEvaluation, lock=self.lock)
        self.assertEqual(report['successful_reviews'], 98)
        self.assertEqual(report['status'], 'PARTIAL_FAILURE')
        self.assertIsNone(report['metrics'])
        self.assertEqual(len(FakeEvaluation.messages), 99)
        self.assertEqual(FakeEvaluation.messages[0], (self.prompt['instructions'], self.validation[0]['text']))
        records = [r.s.parse(x) for x in (self.output / 'evaluation/validation_predictions.jsonl').read_text().splitlines()]
        self.assertIsNone(records[0]['predicted'])
        self.assertFalse(records[0]['ok'])
        self.assertEqual(records[1]['predicted'], [])
        self.assertEqual(records[0]['gold'], self.validation[0]['gold'])
        self.assertEqual(report['label_space'], 'leaf146')
        self.assertEqual(report['baseline'], self.config['baseline'])
        self.assertEqual(report['training_input_identity'], self.config['training_input_identity'])

    def test_modified_adapter_fails_before_inference(self):
        self.training()
        (self.output / 'training/epoch-1/adapter_model.safetensors').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'WEIGHT_OR_CONFIG_CHANGED'):
            r.evaluate(self.output, engine_factory=FakeEvaluation, lock=self.lock)
        self.assertEqual(FakeEvaluation.instances, 0)

    def test_original_baseline_bytes_never_modified(self):
        old = self.output / 'original-unrelated-result.json'; old.write_bytes(b'untouched')
        self.training()
        with redirect_stdout(io.StringIO()):
            report = r.evaluate(self.output, engine_factory=FakeEvaluation, lock=self.lock)
        self.assertEqual(old.read_bytes(), b'untouched')
        self.assertEqual(report['successful_reviews'], 99)
        self.assertEqual(report['metrics']['parent_24']['reviews'], 99)
        self.assertEqual(report['api_requests'], 0)
        self.assertFalse(report['final_test_opened'])


if __name__ == '__main__': unittest.main()
