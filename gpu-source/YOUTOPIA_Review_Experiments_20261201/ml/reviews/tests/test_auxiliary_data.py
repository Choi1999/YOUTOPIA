import random
import tempfile
import unittest
from pathlib import Path

from ml.reviews.auxiliary_data import NLI_LABELS, load_auxiliary, prepare, target_matches
from ml.reviews.common import digest, file_hash, read, rows, seal, verify, write, write_rows
from ml.reviews.r3 import import_export
from ml.reviews.tests.fixtures import tiny_base
from ml.reviews.tests.test_r3 import fixture


class AuxiliaryDataTest(unittest.TestCase):
    def setUp(self):
        import torch
        torch.set_num_threads(1)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.base = tiny_base(self.root / 'base')
        self.bundle = fixture(self.root)
        self.target = self.root / 'target'
        import_export(self.bundle, self.base, self.target, max_tokens=32, overlap=4)

    def tearDown(self):
        self.tmp.cleanup()

    def source(self, task, name=None):
        root = self.root / (name or ('source-' + task)); root.mkdir()
        write(root / 'synthetic-source.json', {'schema': 'review-auxiliary-synthetic-source-v1',
                                             'synthetic': True, 'task': task})
        (root / 'README.md').write_text('Synthetic source only. No production accuracy claim.\n')
        return root

    def steam(self, extra=(), name=None):
        root = self.source('steam', name)
        (root / 'sentiment').mkdir()
        (root / 'sentiment/README.md').write_text('Synthetic source description.\n')
        rng = random.Random(9)
        lines = [f'{label}\t별개의 합성 리뷰 {label} ' + ''.join(rng.choice('abcdefghijklmnopqrstuvwxyz') for _ in range(40))
                 for label in (0, 1) for _ in range(40)]
        (root / 'sentiment/steam.txt').write_text('\n'.join([*lines, *extra]) + '\n')
        return root

    def nli(self, train_extra=(), validation_extra=(), name=None):
        root = self.source('nli', name)
        directory = root / 'klue_benchmark/klue-nli-v1.1'; directory.mkdir(parents=True)
        for split, extra in (('train', train_extra), ('dev', validation_extra)):
            values = [self.nli_row(f'{split}-{i}', '별개의 전제 ' + split + str(i), '다른 가설 ' + str(i), label)
                      for i, label in enumerate(NLI_LABELS)]
            write(directory / f'klue-nli-v1.1_{split}.json', [*values, *extra])
        return root

    @staticmethod
    def nli_row(key, premise, hypothesis, label='entailment'):
        return {'guid': key, 'premise': premise, 'hypothesis': hypothesis,
                'gold_label': label, 'author': 'MUST_NOT_BECOME_MODEL_INPUT',
                'label2': 'MUST_NOT_BECOME_MODEL_INPUT'}

    def add_excluded_reference(self, text):
        metadata = verify(self.target)
        path = self.target / 'source-inventory.jsonl'
        inventory = rows(path)
        inventory.append({'key': 'excluded:reference', 'raw_text': text, 'text_sha256': digest(text),
                          'learning_eligible': False, 'split': None, 'held_annotations': ['HOLD'],
                          'labels': ['NEVER_READ_TARGET_GOLD']})
        write_rows(path, inventory)
        metadata['source_inventory_sha256'] = file_hash(path)
        seal(self.target, metadata)

    def test_target_screening_excludes_near_copy_but_counts_unseen_gram_denominator(self):
        original = 'abcdefghijklmnopqrstuvwxyz0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'
        similar = original[:-1] + '!'
        extended = original + '별개의내용이아주많이추가되는경우전체문자집합분모에반영해야합니다' * 3
        exact, near = target_matches([original, similar, extended, '음악'], [original])
        self.assertEqual(exact, {0})
        self.assertEqual(near, {1})

    def test_steam_uses_all_target_inventory_and_drops_conflicts_without_changing_target(self):
        excluded = '학습에서 제외된 원본도 공개 보조 자료의 중복 검사에서는 보호합니다 abcdefghijklmnop'
        self.add_excluded_reference(excluded)
        original_hash = file_hash(self.target / 'READY.json')
        source = self.steam(extra=['0\t음악 좋다 b', '1\t' + excluded,
                                   '0\t충돌하는 동일 본문', '1\t충돌하는 동일 본문'])
        audit = prepare(source, self.target, self.root / 'output', task='steam', steam_limit=40)
        train, metadata = load_auxiliary(self.root / 'output', 'train')
        validation, _ = load_auxiliary(self.root / 'output', 'validation')
        self.assertEqual(metadata['counts'], {'train': 38, 'validation': 2})
        self.assertEqual(audit['conflicting_text_groups'], 1)
        self.assertEqual(audit['exact_target_overlap_groups'], 2)
        self.assertEqual(audit['screening']['protected_target_rows'], 13)
        self.assertFalse(audit['target_labels_used'])
        self.assertFalse(audit['game_overlap_verified'])
        self.assertFalse({r['group_sha256'] for r in train} & {r['group_sha256'] for r in validation})
        self.assertFalse(any(r['text'] in (excluded, '충돌하는 동일 본문') for r in train + validation))
        self.assertEqual(file_hash(self.target / 'READY.json'), original_hash)

    def test_steam_sampling_is_reproducible_and_cannot_silently_shrink_budget(self):
        source = self.steam()
        prepare(source, self.target, self.root / 'first', task='steam', steam_limit=40)
        prepare(source, self.target, self.root / 'second', task='steam', steam_limit=40)
        self.assertEqual((self.root / 'first/train.jsonl').read_bytes(),
                         (self.root / 'second/train.jsonl').read_bytes())
        with self.assertRaisesRegex(ValueError, 'INSUFFICIENT_CLEAN_STEAM'):
            prepare(source, self.target, self.root / 'insufficient', task='steam', steam_limit=100)
        self.assertFalse((self.root / 'insufficient').exists())

    def test_nli_maps_three_relations_and_preserves_validation_premise_groups(self):
        shared = '검증에 이미 있는 전제를 학습으로 복사하면 안 됩니다'
        contaminated = '이 전제의 다른 가설도 모두 함께 제외되어야 합니다'
        conflict = '상충된 문장쌍이 있는 전제도 모두 함께 제외합니다'
        train_extra = [
            self.nli_row('shared-1', shared, '첫째 가설'),
            self.nli_row('shared-2', shared, '둘째 가설'),
            self.nli_row('contam-1', contaminated, '음악 좋다 b'),
            self.nli_row('contam-2', contaminated, '겉으로 깨끗한 다른 가설'),
            self.nli_row('conflict-1', conflict, '상충 가설'),
            self.nli_row('conflict-2', conflict, '상충 가설', 'contradiction'),
            self.nli_row('duplicate', '별개의 전제 train0', '다른 가설 0'),
        ]
        source = self.nli(train_extra, [self.nli_row('shared-dev', shared, '검증 가설')])
        audit = prepare(source, self.target, self.root / 'output')
        train, metadata = load_auxiliary(self.root / 'output', 'train')
        validation, _ = load_auxiliary(self.root / 'output', 'validation')
        self.assertEqual({r['label'] for r in train}, {0, 1, 2})
        self.assertEqual(metadata['label_to_id'], NLI_LABELS)
        self.assertEqual(metadata['input_mode'], 'pair')
        self.assertEqual(len(train), 3)
        self.assertEqual(len(validation), 4)
        self.assertEqual(audit['duplicate_pairs_removed']['train'], 1)
        self.assertEqual(audit['target_overlap_premise_groups_removed'], 1)
        self.assertEqual(audit['conflicting_pair_groups'], 1)
        self.assertEqual(audit['train_rows_removed_for_validation_premise_overlap'], 2)
        self.assertTrue(any(r['text'] == shared for r in validation))
        self.assertFalse(any('author' in r or 'label2' in r for r in train + validation))

    def test_synthetic_marker_cannot_authorize_unpinned_source_for_real_target(self):
        source = self.steam()
        metadata = verify(self.target)
        metadata['synthetic'] = False
        seal(self.target, metadata)
        with self.assertRaisesRegex(ValueError, 'SYNTHETIC_AUXILIARY_SOURCE_REQUIRES'):
            prepare(source, self.target, self.root / 'output', task='steam', steam_limit=40)
        self.assertFalse((self.root / 'output').exists())

    def test_unpinned_source_is_rejected_even_for_synthetic_target_without_explicit_marker(self):
        source = self.steam()
        (source / 'synthetic-source.json').unlink()
        with self.assertRaisesRegex(ValueError, 'PINNED_AUXILIARY_SOURCE_CHANGED'):
            prepare(source, self.target, self.root / 'output', task='steam', steam_limit=40)

    def test_load_rejects_tampering_and_resealed_premise_leakage(self):
        source = self.nli()
        prepare(source, self.target, self.root / 'output')
        output = self.root / 'output'
        metadata = verify(output)
        original = (output / 'train.jsonl').read_bytes()
        with (output / 'train.jsonl').open('a') as stream:
            stream.write('\n')
        with self.assertRaisesRegex(ValueError, 'HASH_MISMATCH'):
            load_auxiliary(output, 'train')
        (output / 'train.jsonl').write_bytes(original)
        train = rows(output / 'train.jsonl'); validation = rows(output / 'validation.jsonl')
        validation[0] = {**train[0], 'key': 'another-key'}
        write_rows(output / 'validation.jsonl', validation)
        seal(output, metadata)
        with self.assertRaisesRegex(ValueError, 'GROUP_LEAKAGE'):
            load_auxiliary(output, 'train')

    def test_output_cannot_overwrite_or_enter_target_and_no_test_split_is_available(self):
        source = self.nli()
        for output in (self.target / 'auxiliary', self.root, source / 'auxiliary'):
            with self.subTest(output=output), self.assertRaises(ValueError):
                prepare(source, self.target, output)
        output = self.root / 'output'
        prepare(source, self.target, output)
        with self.assertRaises(FileExistsError):
            prepare(source, self.target, output)
        with self.assertRaisesRegex(ValueError, 'NO_FINAL_TEST'):
            load_auxiliary(output, 'test')


if __name__ == '__main__':
    unittest.main()
