import copy
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('human_inputs_test', HERE.parent / 'review_open_training_data.py')
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)


class HumanInputsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.mapping, _ = m.s.load_taxonomy(HERE.parents[1] / 'ml/reviews/taxonomy.json')
        self.rows = {}
        for split, count, game in [('train', 794, 1), ('validation', 99, 1001)]:
            self.rows[split] = []
            for i in range(count):
                text = 'synthetic %s body %d 가' % (split, i)
                self.rows[split].append({'key': split + '-' + str(i), 'text': text,
                    'text_sha256': m.s.digest(text), 'labels': [] if i % 2 else ['SOUND.MUSIC_BGM::긍정'],
                    'appid': str(game), 'eligible': True,
                    'task_eligibility': {'task': 'text_only', 'text_only_sentiment_eligible': True,
                                         'metadata_supplied_to_model': False}})
        self.metadata = {'synthetic': True, 'labels': list(self.mapping),
                         'split_counts': {'train': 794, 'validation': 99, 'test': 99},
                         'comparison_task': 'text_only-v06', 'steam_in_model_input': False}
        (self.root / 'test.jsonl').write_text('FORBIDDEN_TEST_BODY')
        self.seal()

    def seal(self):
        hashes = {}
        for split, rows in self.rows.items():
            payload = ''.join(m.s.canonical(x)+'\n' for x in rows).encode()
            (self.root / (split + '.jsonl')).write_bytes(payload)
            hashes[split + '.jsonl'] = m.s.digest(payload)
        payload = (m.s.canonical({'metadata': self.metadata, 'files': hashes})+'\n').encode()
        (self.root / 'READY.json').write_bytes(payload)
        self.ready = m.s.digest(payload)

    def validation(self):
        return [{'key': r['key'], 'text': r['text'], 'text_sha256': r['text_sha256'],
                 'gold': list(r['labels'])} for r in self.rows['validation']]

    def load(self, val=None, mapping=None):
        return m.load_human_training(self.root, self.validation() if val is None else val,
            mapping or self.mapping, require_real=False, expected_dataset=self.ready)

    def test_only_two_splits_read_and_no_aspect_kept_unchanged(self):
        reads = []; original = Path.read_bytes
        def read(path):
            reads.append(path.name)
            if path.name == 'test.jsonl': self.fail('final test was opened')
            return original(path)
        with patch.object(Path, 'read_bytes', read): train, identity = self.load()
        self.assertEqual(set(reads), {'READY.json', 'train.jsonl', 'validation.jsonl'})
        self.assertEqual(len(train), 794)
        self.assertEqual(train[1]['gold'], [])
        self.assertEqual(set(train[0]), {'key','text','text_sha256','gold','split'})
        self.assertFalse(identity['final_test_opened']); self.assertFalse(identity['ai_silver_used'])

    def test_actual_real_mode_requires_original_pin(self):
        with self.assertRaisesRegex(ValueError, 'PINNED_REAL_DATASET'):
            m.load_human_training(self.root, self.validation(), self.mapping,
                                 expected_dataset=self.ready)

    def test_changed_train_file_fails_seal(self):
        with (self.root/'train.jsonl').open('a') as f: f.write('\n')
        with self.assertRaisesRegex(ValueError,'SEALED_HUMAN_SPLIT_CHANGED'): self.load()

    def test_hold_metadata_assisted_or_ineligible_never_becomes_training_negative(self):
        original = copy.deepcopy(self.rows['train'][0])
        for change in ('eligible','metadata','task'):
            self.rows['train'][0] = copy.deepcopy(original)
            if change=='eligible': self.rows['train'][0]['eligible']=False
            elif change=='metadata': self.rows['train'][0]['task_eligibility']['metadata_supplied_to_model']=True
            else: self.rows['train'][0]['task_eligibility']['text_only_sentiment_eligible']=False
            self.seal()
            with self.assertRaisesRegex(ValueError,'APPROVED_TEXT_ONLY'): self.load()

    def test_game_string_and_integer_overlap_detected(self):
        self.rows['train'][0]['appid']=1001; self.seal()
        with self.assertRaisesRegex(ValueError,'GROUP_OVERLAP'): self.load()

    def test_normalized_text_overlap_detected_without_changing_body(self):
        body=self.rows['validation'][0]['text'].upper().replace(' ', '\t')
        self.rows['train'][0].update(text=body,text_sha256=m.s.digest(body)); self.seal()
        with self.assertRaisesRegex(ValueError,'TEXT_OVERLAP'): self.load()

    def test_validation_gold_is_not_replaceable(self):
        val=self.validation(); val[0]['gold']=[]
        with self.assertRaisesRegex(ValueError,'VALIDATION_BODY_OR_GOLD_CHANGED'): self.load(val)

    def test_missing_review_or_wrong_split_or_unknown_label_is_rejected(self):
        self.rows['train'][0]['split']='test'; self.seal()
        with self.assertRaisesRegex(ValueError,'APPROVED_TEXT_ONLY'): self.load()
        del self.rows['train'][0]['split']
        self.rows['train'][0]['labels']=['NOT_REGISTERED::긍정']; self.seal()
        with self.assertRaises(ValueError): self.load()
        self.rows['train']=self.rows['train'][1:]; self.seal()
        with self.assertRaisesRegex(ValueError,'EXACT_HUMAN'): self.load()

    def test_label_order_identity_comes_from_dataset_not_caller_map_order(self):
        _, first=self.load()
        _, second=self.load(mapping=dict(reversed(list(self.mapping.items()))))
        self.assertEqual(first,second)


if __name__=='__main__': unittest.main()
