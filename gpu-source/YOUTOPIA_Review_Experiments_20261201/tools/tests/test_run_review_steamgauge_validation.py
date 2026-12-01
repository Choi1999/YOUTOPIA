"""Synthetic adapter tests; no reviews, model downloads, ONNX, GPU, or API calls."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    'steamgauge_validation_test_subject', Path(__file__).resolve().parents[1] / 'run_review_steamgauge_validation.py')
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)


class Encoding:
    def __init__(self, text, pair=None, specials=False):
        self.offsets = [(i, i + 1) for i in range(len(text))]
        self.ids = [5] * len(text)
        if pair is not None:
            self.ids += [7] * len(pair)
        if specials:
            self.ids += [0, 2, 2, 2]
        self.attention_mask = [1] * len(self.ids)


class CharacterTokenizer:
    def encode(self, text, pair=None, add_special_tokens=True):
        return Encoding(text, pair, add_special_tokens)


class SteamGaugeValidationTest(unittest.TestCase):
    def test_subject_mapping_does_not_fabricate_leaf_codes(self):
        self.assertEqual(m.project_native('audio', 'praise', True), ('SOUND::긍정', 'MAPPED'))
        self.assertEqual(m.project_native('audio', 'complaint', True), ('SOUND::부정', 'MAPPED'))
        self.assertEqual(set(m.SUBJECT_PARENT), set(m.SUBJECTS))
        self.assertNotIn('CHARACTER', set(m.SUBJECT_PARENT.values()))

    def test_ambiguous_native_subjects_abstain(self):
        for subject in ('atmosphere', 'genre', 'licensing', 'offtopic', 'verdict', 'vr'):
            self.assertEqual(m.project_native(subject, 'praise', True), (None, 'UNMAPPED_SUBJECT'))

    def test_neutral_is_distinct_from_confidence_abstention(self):
        self.assertEqual(m.project_native('audio', 'neutral', True), (None, 'NEUTRAL'))
        self.assertEqual(m.project_native('audio', 'praise', False), (None, 'ABSTAIN_CONFIDENCE'))
        self.assertEqual(m.project_native('audio', 'neutral', False), (None, 'ABSTAIN_CONFIDENCE'))

    def test_mixed_polarities_are_union_not_vote(self):
        row = {'key': 'synthetic', 'text_sha256': 'a' * 64, 'gold': []}
        decisions = [dict(zip(('parent_label', 'status'), m.project_native('audio', p, True)))
                     for p in ('praise', 'complaint', 'praise')]
        result = m.aggregate_review(row, decisions)
        self.assertEqual(result['predicted'], ['SOUND::긍정', 'SOUND::부정'])
        self.assertEqual(result['native_status_counts'], {'MAPPED': 3})
        self.assertEqual(result['status'], 'PREDICTED')

    def test_no_mapped_output_not_claimed_as_no_opinion(self):
        result = m.aggregate_review({'key': 'synthetic', 'text_sha256': 'a' * 64, 'gold': []},
                                    [{'parent_label': None, 'status': 'ABSTAIN_CONFIDENCE'}])
        self.assertEqual(result['predicted'], [])
        self.assertEqual(result['status'], 'NO_MAPPED_PREDICTION_ABSTENTION')

    def test_subject_and_language_bars_both_apply(self):
        reader = {'threshold': .37, 'thresholds': [.3, .8, None],
                  'language_thresholds': {'koreana': .523, 'english': .164}}
        self.assertEqual(m.confidence_bar(reader, 0), .523)
        self.assertEqual(m.confidence_bar(reader, 1), .8)
        self.assertEqual(m.confidence_bar(reader, 2), float('inf'))
        self.assertEqual(m.confidence_bar(reader, 0, 'missing'), float('inf'))

    def test_softmax_not_sigmoid_and_class_order_pinned(self):
        best, confidence = m.softmax_best([0., 0., 0.])
        self.assertEqual(best, 0)
        self.assertAlmostEqual(confidence, 1 / 3)
        self.assertEqual(m.POLARITIES, ('praise', 'complaint', 'neutral'))
        best, confidence = m.softmax_best([1000., 1002., 1001.])
        self.assertEqual(best, 1)
        self.assertLess(confidence, 1)
        for logits in ([], [float('nan')], [float('inf')]):
            with self.assertRaises(ValueError):
                m.softmax_best(logits)

    def test_small_capitals_fold_matches_official_source_without_moving_offsets(self):
        text = 'ᴏᴄᴄᴀꜱɪᴏɴᴀʟ ʙᴜɢꜱ ꞯ'
        self.assertEqual(m.plain(text), 'occasional bugs q')
        self.assertEqual(len(text), len(m.plain(text)))
        self.assertEqual(m.plain('한국어🙂 Fullwidth Ａ'), '한국어🙂 Fullwidth Ａ')

    def test_claim_spans_preserve_unicode_offsets_and_tail(self):
        text = '음악 좋음🙂. 더빙 별로!\n\n끝부분도 보존'
        spans = m.claim_spans(text)
        self.assertEqual(text[spans[0][0]:spans[0][1]], '음악 좋음🙂.')
        self.assertEqual(text[spans[-1][0]:spans[-1][1]], '끝부분도 보존')
        self.assertEqual(spans[-1][1], len(text))
        for i, char in enumerate(text):
            if not char.isspace():
                self.assertTrue(any(a <= i < b for a, b in spans))

    def test_long_claim_windows_preserve_all_chars_and_overlap(self):
        text = '가나다라마🙂' * 60
        spans = m.token_claim_spans(text, CharacterTokenizer(), maximum=48, overlap=8)
        self.assertGreater(len(spans), 1)
        self.assertEqual(spans[0][0], 0)
        self.assertEqual(spans[-1][1], len(text))
        self.assertTrue(all(b - a <= 48 for a, b in spans))
        self.assertTrue(all(right[0] < left[1] for left, right in zip(spans, spans[1:])))
        self.assertTrue(all(any(a <= i < b for a, b in spans) for i in range(len(text))))

    def test_context_centres_on_claim_at_review_tail(self):
        offsets = [(i, i + 1) for i in range(1000)]
        a, b = m.centred_context(offsets, 970, 990)
        self.assertLessEqual(a, 970)
        self.assertGreaterEqual(b, 990)
        self.assertGreater(a, 800)
        self.assertEqual((a, b), (928, 1000))

    def test_input_pair_never_silently_truncates_primary_claim(self):
        reader = m.Reader.__new__(m.Reader)
        reader.tokenizer = CharacterTokenizer()
        reader.meta = {'max_tokens': 128}
        reader.config = {'claim_max_tokens': 48, 'claim_overlap_tokens': 8}
        text = '가' * 310 + '!마지막 🙂.'
        encoded = reader.encode_review(text)
        self.assertTrue(all(row['pair_tokens'] <= 128 for row in encoded))
        self.assertEqual(encoded[-1]['claim_end'], len(text))
        self.assertTrue(all(any(row['claim_start'] <= i < row['claim_end'] for row in encoded)
                            for i, char in enumerate(text) if not char.isspace()))

    def test_lock_refuses_concurrent_training_without_deleting_lock(self):
        with tempfile.TemporaryDirectory() as temp:
            lock = Path(temp) / 'training.lock'
            with m.inference_lock(lock):
                with self.assertRaisesRegex(ValueError, 'LOCK_BUSY'):
                    with m.inference_lock(lock):
                        self.fail('second lock acquired')
            self.assertTrue(lock.is_file())
            with m.inference_lock(lock):
                pass

    def test_inference_uses_subject_softmax_and_two_independent_polarities(self):
        import numpy as np
        class Session:
            def run(self, output_names, feeds):
                self.output_names, self.feeds = output_names, feeds
                count = len(feeds['input_ids'])
                subjects = np.zeros((count, 26), dtype=np.float32)
                subjects[:, 2] = 10.
                polarities = np.zeros((count, 3), dtype=np.float32)
                polarities[0, 0] = 10.
                polarities[1, 1] = 10.
                return subjects, polarities
        reader = m.Reader.__new__(m.Reader)
        reader.tokenizer = CharacterTokenizer()
        reader.np, reader.pad_id, reader.session = np, 1, Session()
        reader.batches_executed = 0
        reader.meta = {'max_tokens': 128, 'subjects': list(m.SUBJECTS), 'thresholds': [.4] * 26,
                       'threshold': .37, 'language_thresholds': {'koreana': .523}}
        reader.config = {'claim_max_tokens': 48, 'claim_overlap_tokens': 8, 'batch_size': 8}
        decisions = reader.predict_review('음악 좋음!더빙 별로!')
        self.assertEqual([r['parent_label'] for r in decisions], ['SOUND::긍정', 'SOUND::부정'])
        self.assertEqual(reader.session.output_names, ['subject_logits', 'polarity_logits'])
        self.assertEqual(set(reader.session.feeds), {'input_ids', 'attention_mask'})
        self.assertEqual(reader.session.feeds['input_ids'].dtype, np.int64)
        self.assertEqual(reader.batches_executed, 1)
        self.assertTrue(all(r['published_subject_language_bar'] == .523 for r in decisions))

    def test_cohort_loader_reads_only_validation_and_preserves_original_gold_order(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dataset = root / 'reference/dataset'
            model = root / 'v1/model'
            dataset.mkdir(parents=True)
            model.mkdir(parents=True)
            leaves = ['SOUND.VOICE_DUBBING::부정', 'SOUND.MUSIC_BGM::긍정']
            mapping = {leaves[0]: 'SOUND::부정', leaves[1]: 'SOUND::긍정'}
            identities, rows, sealed_rows = {}, [], []
            for index in range(99):
                key, text = f'synthetic:{index}', f'PRIVATE_SYNTHETIC_{index}'
                identities[key] = {'text_sha256': m.s.digest(text), 'gold': sorted(leaves)}
                rows.append({'key': key, 'text': text, 'labels': leaves, 'eligible': True,
                             'task_eligibility': {'task': 'text_only', 'text_only_sentiment_eligible': True,
                                                  'metadata_supplied_to_model': False}})
                sealed_rows.append({'key': key, 'gold': leaves})
            validation = ''.join(m.s.canonical(r) + '\n' for r in rows).encode()
            m.s._write_new(dataset / 'validation.jsonl', validation)
            m.s._write_new(model / 'validation_predictions.jsonl',
                           ''.join(m.s.canonical(r) + '\n' for r in sealed_rows).encode())
            m.write_new(dataset / 'READY.json', {
                'metadata': {'synthetic': False, 'split_counts': {'train': 794, 'validation': 99, 'test': 99},
                             'comparison_task': 'text_only-v06', 'steam_in_model_input': False},
                'files': {'validation.jsonl': m.file_hash(dataset / 'validation.jsonl'),
                          'train.jsonl': 'NEVER_OPENED', 'test.jsonl': 'NEVER_OPENED'}})
            known = {'identities': identities, 'public': {'input_sha256': {}}}
            with patch.object(m.s, 'load_taxonomy', return_value=(mapping, {'SOUND': '사운드'})), \
                    patch.object(m.s, 'load_model', return_value=known), \
                    patch.object(m.s, 'DATASET_SHA256', m.file_hash(dataset / 'READY.json')):
                loaded, _, _, _ = m.load_cohort(root / 'reference', root / 'v1', root / 'taxonomy.json')
            self.assertEqual(len(loaded), 99)
            self.assertEqual(loaded[0]['gold'], leaves)
            self.assertEqual(loaded[0]['gold_parent'], ['SOUND::긍정', 'SOUND::부정'])
            self.assertFalse((dataset / 'train.jsonl').exists())
            self.assertFalse((dataset / 'test.jsonl').exists())

    def test_private_output_and_exclusive_writes_protect_existing_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'source').mkdir()
            out = root / 'new-run'
            self.assertEqual(m.private_output(out, (root / 'source',)), out)
            out.mkdir()
            with self.assertRaises(ValueError):
                m.private_output(out, ())
            m.write_new(out / 'record.json', {'value': 1})
            with self.assertRaises(FileExistsError):
                m.write_new(out / 'record.json', {'value': 2})
            self.assertEqual(json.loads((out / 'record.json').read_text()), {'value': 1})
            with self.assertRaises(ValueError):
                m.private_output(root / 'source' / 'new', (root / 'source',))

    def test_smoke_is_required_before_full_inference_and_no_real_model_opened(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(m, 'check', return_value=({}, [])):
                with self.assertRaisesRegex(ValueError, 'SMOKE_REQUIRED'):
                    m.infer_stage(temp, smoke=False)

    def test_synthetic_all99_inference_keeps_empty_gold_and_seals_without_raw_text(self):
        class FakeReader:
            providers = ['CPUExecutionProvider']
            runtime = {'synthetic_test': True}
            def __init__(self, _):
                pass
            def predict_review(self, _):
                return [{'parent_label': 'SOUND::긍정', 'status': 'MAPPED'}]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            m.write_new(root / 'run.json', {'synthetic': True})
            (root / 'smoke').mkdir()
            m.write_new(root / 'smoke/report.json', {'status': 'PASS', 'run_sha256': m.file_hash(root / 'run.json')})
            m.write_new(root / 'smoke/READY.json', {'files': {
                'report.json': m.file_hash(root / 'smoke/report.json')}})
            cohort = [{'key': f'synthetic-{i}', 'text': 'PRIVATE_SYNTHETIC_BODY',
                       'text_sha256': 'a' * 64, 'gold': [] if i < 44 else ['SOUND::긍정']}
                      for i in range(99)]
            config = {'lock': str(root / 'train.lock'), 'model': 'synthetic-model', 'revision': 'synthetic',
                      'model_files': {}, 'identities': {}, 'source_mapping': {}, 'code_identity': {}}
            with patch.object(m, 'check', return_value=(config, cohort)), patch('builtins.print'):
                report = m.infer_stage(root, reader_factory=FakeReader)
            self.assertEqual(report['reviews'], 99)
            self.assertFalse(report['training_executed'])
            self.assertFalse(report['final_test_opened'])
            payload = (root / 'run/validation_predictions.jsonl').read_text()
            self.assertNotIn('PRIVATE_SYNTHETIC_BODY', payload)
            rows = [json.loads(line) for line in payload.splitlines()]
            self.assertEqual(sum(not row['gold'] for row in rows), 44)
            ready = json.loads((root / 'run/READY.json').read_text())
            self.assertEqual(ready['files']['validation_predictions.jsonl'], m.file_hash(root / 'run/validation_predictions.jsonl'))
            with patch.object(m, 'check', return_value=(config, cohort)):
                with self.assertRaisesRegex(ValueError, 'STAGE_ALREADY_EXISTS'):
                    m.infer_stage(root, reader_factory=FakeReader)

    def test_failed_review_is_null_failure_and_98_other_rows_are_preserved(self):
        class FakeReader:
            providers = ['CPUExecutionProvider']
            runtime = {'synthetic_test': True}
            def __init__(self, _):
                pass
            def predict_review(self, text):
                if text == 'FAIL_ONE':
                    raise ValueError('STEAMGAUGE_COMPLETE_CLAIM_PAIR_EXCEEDS_BUDGET')
                return [{'parent_label': None, 'status': 'NEUTRAL'}]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            m.write_new(root / 'run.json', {'synthetic': True})
            (root / 'smoke').mkdir()
            m.write_new(root / 'smoke/report.json', {'status': 'PASS', 'run_sha256': m.file_hash(root / 'run.json')})
            m.write_new(root / 'smoke/READY.json', {'files': {'report.json': m.file_hash(root / 'smoke/report.json')}})
            cohort = [{'key': f'synthetic-{i}', 'text': 'FAIL_ONE' if i == 7 else 'ORDINARY',
                       'text_sha256': 'a' * 64, 'gold': []} for i in range(99)]
            config = {'lock': str(root / 'train.lock'), 'model': 'synthetic-model', 'revision': 'synthetic',
                      'model_files': {}, 'identities': {}, 'source_mapping': {}, 'code_identity': {}}
            with patch.object(m, 'check', return_value=(config, cohort)), patch('builtins.print'):
                report = m.infer_stage(root, reader_factory=FakeReader)
            self.assertEqual(report['status'], 'PARTIAL_FAILURE')
            self.assertEqual(report['successful_reviews'], 98)
            self.assertEqual(report['coverage'], 98 / 99)
            rows = [json.loads(line) for line in (root / 'run/validation_predictions.jsonl').read_text().splitlines()]
            self.assertEqual(len(rows), 99)
            self.assertIsNone(rows[7]['predicted'])
            self.assertFalse(rows[7]['ok'])
            self.assertEqual(rows[7]['error_code'], 'STEAMGAUGE_COMPLETE_CLAIM_PAIR_EXCEEDS_BUDGET')
            self.assertTrue(all(row['predicted'] == [] and row['ok'] for i, row in enumerate(rows) if i != 7))


if __name__ == '__main__':
    unittest.main()
