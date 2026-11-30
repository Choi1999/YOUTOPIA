"""Actual tiny CPU phases and immutable old inputs; no original test-file access."""
import copy
import importlib.util
import hashlib
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('silver_pair_runner_test', ROOT / 'tools/run_review_silver_pair.py')
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


class SilverPairRunnerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import torch
        from transformers import AutoModel, ElectraConfig, ElectraModel
        from ml.reviews.common import digest, file_hash, read, seal, write, write_rows
        from ml.reviews.optimization import R3_OPTIMIZATION
        from ml.reviews.r3 import import_export
        from ml.reviews.tests.fixtures import tiny_base
        from ml.reviews.tests.test_r3 import fixture
        from ml.reviews.experiment import train
        torch.set_num_threads(1)
        cls.network = patch.object(socket.socket, 'connect', side_effect=AssertionError('NETWORK_FORBIDDEN'))
        cls.network.start()
        cls.tmp = tempfile.TemporaryDirectory(); cls.root = Path(cls.tmp.name)
        cls.base = tiny_base(cls.root / 'base')
        base_meta = read(cls.base / 'READY.json')['metadata']
        config = ElectraConfig.from_pretrained(cls.base, local_files_only=True); config.max_position_embeddings = 512
        torch.manual_seed(7); ElectraModel(config).save_pretrained(cls.base, safe_serialization=True); seal(cls.base, base_meta)
        bundle = fixture(cls.root)
        cls.reference = cls.root / 'reference'; cls.reference.mkdir()
        import_export(bundle, cls.base, cls.reference / 'dataset', max_tokens=512, overlap=64)
        write(cls.reference / 'run.json', {'schema': 'review-r3-local-run-v3', 'optimization_profile': R3_OPTIMIZATION,
            'base': str(cls.base), 'device': 'cpu', 'epochs': 1, 'batch_size': 2, 'max_tokens': 512, 'overlap': 64,
            'seeds': [42], 'kinds': ['full'], 'code_sha256': '7' * 64})
        train(cls.reference / 'dataset', cls.base, cls.reference / 'experiment',
              seeds=(42,), epochs=1, batch_size=2, device='cpu', kinds=('full',))
        cls.prior = cls.root / 'prior-pair'
        r.p1.prepare_run(ROOT, cls.reference, cls.prior, device='cpu', epochs=1,
                         batch_size=2, leaf_chunk_size=16, pair_batch_size=8)
        r.p1.execute_stage(cls.prior, 'smoke'); r.p1.execute_stage(cls.prior, 'train')
        cls.meta = read(cls.reference / 'dataset/READY.json')['metadata']
        cls.encoder = cls.root / 'nli-encoder'; cls.encoder.mkdir()
        auxiliary = AutoModel.from_pretrained(cls.base, local_files_only=True, use_safetensors=True)
        with torch.no_grad():
            next(auxiliary.parameters()).add_(.003)
        auxiliary.save_pretrained(cls.encoder, safe_serialization=True)
        seal(cls.encoder, {'schema': 'review-auxiliary-encoder-v1', 'task': 'nli',
            'parent_base_sha256': file_hash(cls.base / 'READY.json'),
            'target_dataset_sha256': file_hash(cls.reference / 'dataset/READY.json'),
            'tokenizer_vocab_sha256': file_hash(cls.base / 'vocab.txt'),
            'auxiliary_dataset_sha256': digest('synthetic-nli-fixture-not-real-public-training'), 'synthetic': True})
        cls.release = cls.root / 'release'; cls.release.mkdir()
        cls.silver_only_label = 'SOUND.SFX::긍정'
        silver = []
        for index in range(4):
            text = ['효과음 좋다 abcdefgh', '효과음 좋다 qrstuv', '음악 좋다 silverxyz', '그냥 추천 silvernone'][index]
            labels = [cls.silver_only_label] if index < 2 else []
            silver.append({'key': f'synthetic-silver:{index}', 'appid': 'synthetic-silver', 'review_id': str(index),
                'text': text, 'text_sha256': digest(text), 'labels': labels,
                'analysis_status': 'ANALYZABLE' if labels else 'NO_CONCRETE_EVALUATION',
                'label_origin': 'AI_AUTOLABELED_SILVER', 'human_reviewed': False, 'learning_eligible': True,
                'provenance_ref': f'synthetic-silver:{index}', 'source_index': index})
        write_rows(cls.release / 'silver_train.jsonl', silver)
        seal(cls.release, {'schema': r.SILVER_SCHEMA, 'gold_dataset_sha256': file_hash(cls.reference / 'dataset/READY.json'),
            'labels': cls.meta['labels'], 'label_schema_sha256': cls.meta['label_schema_sha256'],
            'label_to_id_sha256': cls.meta['label_to_id_sha256'], 'taxonomy_sha256': cls.meta['taxonomy_sha256'],
            'source_contract_hashes': cls.meta['source_contract_hashes'], 'human_reviewed': False,
            'final_test_opened': False, 'silver_train_sha256': file_hash(cls.release / 'silver_train.jsonl'),
            'released_reviews': len(silver), 'release_policy_sha256': digest('synthetic-release-policy')})

    @classmethod
    def tearDownClass(cls):
        cls.network.stop(); cls.tmp.cleanup()

    def setUp(self):
        self.case = Path(tempfile.mkdtemp(dir=self.root)); self.run = self.case / 'run'

    def prepare(self, **kwargs):
        return r.prepare_run(ROOT, self.reference, self.prior, self.encoder, self.release, self.run,
                             device='cpu', epochs=1, batch_size=2, leaf_chunk_size=16, pair_batch_size=8, **kwargs)

    def snapshot(self):
        return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for root in (self.reference, self.base, self.prior, self.encoder, self.release)
                for p in root.rglob('*') if p.is_file()}

    def test_actual_aux_silver_human_chain_carries_head_resets_optimizer_and_masks_combined_support(self):
        from ml.reviews.common import read
        before = self.snapshot(); heads = []; builder = r._new_model
        def tracked(config, carry=None):
            result = builder(config, carry)
            heads.append((carry is not None, r._head_hash(result[0]), len(result[2].state)))
            return result
        opened = []; original_open = Path.open
        def guarded(path, *args, **kwargs):
            if path.name in ('test.jsonl', 'source-inventory.jsonl'):
                raise AssertionError('NO_GOLD_FINAL_TEST_OR_INVENTORY_READ')
            opened.append(path.name)
            return original_open(path, *args, **kwargs)
        with patch.object(Path, 'open', guarded), patch.object(r, '_new_model', tracked):
            prepared = self.prepare(); self.assertFalse(prepared['training_executed'])
            r.execute_stage(self.run, 'check')
            smoke = r.execute_stage(self.run, 'smoke')
            self.assertEqual(smoke['status'], 'PASS')
            self.assertEqual([v['phase'] for v in smoke['optimizer_batches']], ['silver', 'human'])
            self.assertTrue(all(v['longest_review_included'] for v in smoke['optimizer_batches']))
            r.execute_stage(self.run, 'check', require_smoke=True)
            silver = r.execute_stage(self.run, 'silver')
            self.assertFalse(silver['human_gold_training_started'])
            silver_report = read(self.run / 'silver/report.json')
            self.assertFalse(silver_report['validation_used'])
            self.assertFalse(silver_report['human_gold_used_in_silver_phase'])
            self.assertFalse((self.run / 'silver/validation_predictions.jsonl').exists())
            r.execute_stage(self.run, 'human')
            model = read(self.run / 'model/report.json')
            self.assertEqual(model['initialization']['starting_head_sha256'], silver_report['ending_head_sha256'])
            self.assertEqual(model['initialization']['optimizer_state_entries_at_phase_start'], 0)
            rare = self.meta['labels'].index(self.silver_only_label)
            self.assertEqual(model['phase_training_support']['human'][rare], 0)
            self.assertEqual(model['phase_training_support']['silver'][rare], 2)
            self.assertIsNone(model['constants'][rare])
            all_zero = next(i for i, v in enumerate(model['phase_training_support']['combined']) if not v)
            self.assertEqual(model['constants'][all_zero], 0)
            # One-time synthetic selected-checkpoint reload, separate from compare.
            import numpy as np
            from safetensors.torch import load_file
            from transformers import AutoTokenizer
            _, _, _, pair = r.p1._runtime(ROOT)
            r._artifact(self.run / 'model')
            reloaded = pair.PairClassifier(self.run / 'model/encoder_config', pretrained=False)
            reloaded.load_state_dict(load_file(str(self.run / 'model/model.safetensors'), device='cpu'), strict=True)
            tokenizer = AutoTokenizer.from_pretrained(self.run / 'model/tokenizer', local_files_only=True)
            validation = r.d.rows(self.reference / 'dataset/validation.jsonl')
            descriptions = read(self.run / 'inputs/descriptions.json')
            settings = model['settings']
            reload_scores = pair.score(reloaded, tokenizer, [row['text'] for row in validation],
                descriptions, self.meta['labels'], batch_size=settings['batch_size'], constants=model['constants'],
                **r._stage_kwargs(settings))
            with np.load(self.run / 'model/validation_scores.npz', allow_pickle=False) as saved:
                np.testing.assert_array_equal(reload_scores, saved['scores'])
                np.testing.assert_array_equal(saved['labels'], self.meta['labels'])
            def compare_guard(path, *args, **kwargs):
                if path.suffix in ('.safetensors', '.bin'):
                    raise AssertionError('COMPARE_MUST_NOT_OPEN_WEIGHT_FILES')
                return guarded(path, *args, **kwargs)
            with patch.object(Path, 'open', compare_guard):
                compared = r.execute_stage(self.run, 'compare')
            self.assertFalse(compared['inference_performed'])
            self.assertFalse(compared['model_weight_files_read'])
            self.assertFalse(compared['final_test_opened'])
        self.assertEqual(before, self.snapshot())
        self.assertEqual([v[0] for v in heads], [False, False, True])
        self.assertEqual(heads[0][1], heads[1][1], 'silver must discard smoke model/head')
        self.assertTrue(all(v[2] == 0 for v in heads))
        self.assertTrue(model['optimizer_reset_between_phases'])
        self.assertFalse(model['human_reviewed_silver'])

    def test_human_requires_completed_silver_and_stages_are_not_overwritten(self):
        self.prepare(); r.execute_stage(self.run, 'smoke')
        with self.assertRaisesRegex(ValueError, 'SEALED_SILVER_PHASE_CHECKPOINT_REQUIRED'):
            r.execute_stage(self.run, 'human')
        self.assertFalse((self.run / 'model').exists())
        with self.assertRaises(FileExistsError):
            r.execute_stage(self.run, 'human')
        self.assertEqual(r.d.read(self.run / 'status.json')['status'], 'FAILED')

    def test_silver_requires_smoke_and_no_evaluate_stage_exists(self):
        self.prepare()
        with self.assertRaisesRegex(ValueError, 'SEALED_SMOKE_REPORT_REQUIRED'):
            r.execute_stage(self.run, 'silver')
        self.assertFalse((self.run / 'silver').exists())
        with self.assertRaisesRegex(ValueError, 'UNSUPPORTED'):
            r.execute_stage(self.run, 'evaluate')

    def test_frozen_inputs_wrong_lineage_and_fake_human_approval_are_rejected(self):
        from ml.reviews.common import read, seal, write
        self.prepare(); config = read(self.run / 'run.json'); config['settings']['epochs'] = 2
        write(self.run / 'run.json', config)
        with self.assertRaisesRegex(ValueError, 'FROZEN_SILVER_PAIR_RUN'):
            r.execute_stage(self.run, 'smoke')
        release = self.case / 'bad-release'; shutil.copytree(self.release, release)
        meta = read(release / 'READY.json')['metadata']; meta['human_reviewed'] = True; seal(release, meta)
        with self.assertRaisesRegex(ValueError, 'SILVER_CONTRACT_CHANGED'):
            r.prepare_run(ROOT, self.reference, self.prior, self.encoder, release, self.case / 'blocked', device='cpu')
        self.assertFalse((self.case / 'blocked').exists())

    def test_new_view_drops_numbered_case_sentences_and_does_not_mutate_v1_policy(self):
        from ml.reviews.common import fingerprint
        from tools.review_label_pair_model import DESCRIPTION_POLICY
        before = fingerprint(DESCRIPTION_POLICY)
        tax = copy.deepcopy(self.meta['taxonomy'])
        tax['categories'][0]['boundary'] = '일반 경계. 사용자 승인 사례 83의 특정 정답이다. 84의 다른 정답이다. 프레임 60은 별개다.'
        descriptions = r.build_descriptions(tax, self.meta['labels'])
        text = descriptions[0]['text']
        self.assertNotIn('83', text); self.assertNotIn('84', text)
        self.assertIn('프레임 60', text)
        self.assertEqual(len(descriptions[0]['dropped_sentences']), 2)
        self.assertEqual(fingerprint(DESCRIPTION_POLICY), before)

    def test_flat_delivery_imports_and_prepare_without_tools_namespace(self):
        flat = self.case / 'flat'; flat.mkdir()
        for name in ('run_review_silver_pair.py', 'run_review_label_pair.py', 'review_label_pair_model.py', 'diagnose_review_validation.py'):
            shutil.copyfile(ROOT / 'tools' / name, flat / name)
        result = subprocess.run([sys.executable, str(flat / 'run_review_silver_pair.py'), '--stage', 'prepare',
            '--code', str(ROOT), '--reference-run', str(self.reference), '--prior-pair-run', str(self.prior),
            '--auxiliary-encoder', str(self.encoder), '--silver', str(self.release), '--out', str(self.root / ('flat-run-' + self.case.name)),
            '--device', 'cpu', '--epochs', '1', '--batch-size', '2', '--leaf-chunk-size', '16', '--pair-batch-size', '8'],
            cwd=self.case, env={'PATH': __import__('os').environ['PATH'], 'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1'},
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('PREPARED', result.stdout)


if __name__ == '__main__':
    unittest.main()
