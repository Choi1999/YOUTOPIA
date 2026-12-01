import tempfile
import unittest
from pathlib import Path

import numpy as np

from ml.reviews.auxiliary_training import auxiliary_logits, encoder_metadata, transfer_encoder, train_auxiliary
from ml.reviews.common import file_hash, read, seal, verify, write
from ml.reviews.models import fit, network, predict
from ml.reviews.r3 import import_export, window_policy
from ml.reviews.tests.fixtures import tiny_base
from ml.reviews.tests.test_r3 import fixture


class AuxiliaryTransferTest(unittest.TestCase):
    def setUp(self):
        import torch
        torch.set_num_threads(1)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.base = tiny_base(self.root / 'base')
        self.dataset = self.root / 'dataset'
        import_export(fixture(self.root), self.base, self.dataset, max_tokens=32, overlap=4)

    def tearDown(self):
        self.tmp.cleanup()

    def encoder(self, name='encoder', nonfinite=False):
        import torch
        target = self.root / name
        model = network('full', self.base, 3, pretrained=True)
        with torch.no_grad():
            model.encoder.embeddings.word_embeddings.weight.add_(.2)
            if nonfinite:
                model.encoder.embeddings.word_embeddings.weight[0, 0] = float('nan')
        model.encoder.save_pretrained(target, safe_serialization=True)
        seal(target, {'schema': 'review-auxiliary-encoder-v1', 'task': 'nli',
                      'parent_base_sha256': file_hash(self.base / 'READY.json'),
                      'target_dataset_sha256': file_hash(self.dataset / 'READY.json'),
                      'auxiliary_dataset_sha256': 'a' * 64,
                      'tokenizer_vocab_sha256': file_hash(self.base / 'vocab.txt'),
                      'synthetic': True, 'settings': {'seed': 42}})
        return target, model

    def test_only_encoder_changes_and_task_head_rng_remain_identical(self):
        import torch
        artifact, auxiliary = self.encoder()
        torch.manual_seed(42)
        model = network('full', self.base, 146, pretrained=True)
        head = {key: value.clone() for key, value in model.head.state_dict().items()}
        state = torch.get_rng_state().clone()
        transfer_encoder(model, artifact, self.base, self.dataset)
        self.assertTrue(torch.equal(state, torch.get_rng_state()))
        for key, value in head.items():
            self.assertTrue(torch.equal(value, model.head.state_dict()[key]))
        self.assertTrue(torch.equal(model.encoder.embeddings.word_embeddings.weight,
                                    auxiliary.encoder.embeddings.word_embeddings.weight))
        self.assertEqual(model.head.out_features, 146)

    def test_transfer_is_bound_to_original_base_dataset_and_vocabulary(self):
        artifact, _ = self.encoder()
        ready = read(artifact / 'READY.json')
        for field in ('parent_base_sha256', 'target_dataset_sha256', 'tokenizer_vocab_sha256'):
            meta = dict(ready['metadata']); meta[field] = '0' * 64
            seal(artifact, meta)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'LINEAGE'):
                encoder_metadata(artifact, self.base, self.dataset)
        seal(artifact, ready['metadata'])
        metadata = encoder_metadata(artifact, self.base, self.dataset)
        self.assertEqual(metadata['task'], 'nli')

    def test_bad_tensor_values_and_modified_files_fail_closed(self):
        artifact, _ = self.encoder(nonfinite=True)
        model = network('full', self.base, 146, pretrained=True)
        with self.assertRaisesRegex(ValueError, 'NONFINITE'):
            transfer_encoder(model, artifact, self.base, self.dataset)
        with (artifact / 'model.safetensors').open('ab') as stream:
            stream.write(b'changed')
        with self.assertRaisesRegex(ValueError, 'HASH'):
            transfer_encoder(model, artifact, self.base, self.dataset)

    def test_auxiliary_pair_preserves_separator_and_segment_ids(self):
        import torch
        from transformers import AutoTokenizer
        tokenizer = AutoTokenizer.from_pretrained(self.base, local_files_only=True)
        class Recorder(torch.nn.Module):
            def forward(self, inputs):
                self.inputs = inputs
                return torch.zeros((len(inputs['input_ids']), 3))
        recorder = Recorder()
        records = [{'text': '음악 좋다', 'text_pair': '오류 많다', 'label': 2}]
        auxiliary_logits(recorder, tokenizer, records, 32, 'cpu', window_policy(32, 4), 'pair')
        self.assertTrue((recorder.inputs['token_type_ids'] == 1).any().item())
        self.assertEqual(int((recorder.inputs['input_ids'] == tokenizer.sep_token_id).sum()), 2)
        records[0]['text_pair'] = '음악 ' * 90
        with self.assertRaisesRegex(ValueError, 'PAIR_EXCEEDS'):
            auxiliary_logits(recorder, tokenizer, records, 32, 'cpu', window_policy(32, 4), 'pair')

    def test_new_task_training_saves_reloadable_bound_transfer_result(self):
        artifact, _ = self.encoder()
        output = self.root / 'transferred-model'
        before = file_hash(self.dataset / 'READY.json')
        report = fit(self.dataset, self.base, output, 'full', seed=42, epochs=1, batch_size=2,
                     encoder_initialization=artifact)
        self.assertFalse(report['encoder_initialization']['auxiliary_head_transferred'])
        self.assertTrue(report['encoder_initialization']['new_task_head'])
        self.assertEqual(report['encoder_initialization']['encoder_sha256'], file_hash(artifact / 'READY.json'))
        self.assertEqual(before, file_hash(self.dataset / 'READY.json'))
        scores, _ = predict(output, ['음악 좋다'])
        self.assertEqual(scores.shape, (1, 146))
        self.assertTrue(np.isfinite(scores).all())
        self.assertFalse(report['test_used_for_selection'])

    def test_auxiliary_encoder_cannot_silently_replace_other_baselines(self):
        artifact, _ = self.encoder()
        for kind in ('tfidf', 'textcnn', 'frozen'):
            destination = self.root / ('invalid-' + kind)
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, 'REQUIRES_FULL'):
                fit(self.dataset, self.base, destination, kind, epochs=1,
                    encoder_initialization=artifact)
            self.assertFalse(destination.exists())

    def test_actual_intermediate_training_exports_encoder_without_task_or_auxiliary_head(self):
        import socket
        from unittest.mock import patch
        from ml.reviews.auxiliary_data import prepare
        for task in ('nli', 'steam'):
            with self.subTest(task=task):
                source = self.root / ('source-' + task)
                source.mkdir()
                (source / 'README.md').write_text('Synthetic test source only.\n')
                write(source / 'synthetic-source.json', {
                    'schema': 'review-auxiliary-synthetic-source-v1', 'synthetic': True, 'task': task})
                if task == 'nli':
                    folder = source / 'klue_benchmark/klue-nli-v1.1'; folder.mkdir(parents=True)
                    for split, suffix in (('train', 'abcdef'), ('dev', 'ghi')):
                        write(folder / ('klue-nli-v1.1_' + split + '.json'), [
                            {'guid': split + str(i), 'premise': 'alpha ' + letter,
                             'hypothesis': '음악 ' + letter,
                             'gold_label': ('entailment', 'neutral', 'contradiction')[i % 3]}
                            for i, letter in enumerate(suffix)])
                else:
                    folder = source / 'sentiment'; folder.mkdir()
                    (folder / 'README.md').write_text('Synthetic sentiment only.\n')
                    (folder / 'steam.txt').write_text(''.join(
                        str(i % 2) + '\t' + ('오류 ' * 70 if i == 0 else 'alpha ')
                        + str(i) + ' 많이 다르다\n' for i in range(48)))
                dataset = self.root / ('auxiliary-' + task)
                prepare(source, self.dataset, dataset, task=task, steam_limit=40)
                output = self.root / ('auxiliary-model-' + task)
                with patch.object(socket.socket, 'connect', side_effect=AssertionError('NETWORK_FORBIDDEN')):
                    report = train_auxiliary(dataset, self.base, output, batch_size=2, max_tokens=32, overlap=4)
                self.assertEqual(report['epochs_run'], 1)
                self.assertFalse(report['auxiliary_head_exported'])
                self.assertFalse(report['target_labels_used'])
                self.assertFalse(report['final_test_inference_performed'])
                self.assertGreater(report['optimizer_steps'], 0)
                from safetensors.torch import load_file
                state = load_file(str(output / 'encoder/model.safetensors'))
                self.assertFalse(any(key.startswith(('head.', 'classifier.')) for key in state))
                verify(output)
                metadata = encoder_metadata(output / 'encoder', self.base, self.dataset)
                self.assertEqual(metadata['task'], task)
