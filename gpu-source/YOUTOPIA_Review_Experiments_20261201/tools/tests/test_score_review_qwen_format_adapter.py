"""Conservative format normalization and sealed, body-free secondary metrics."""
import builtins
import copy
import importlib.util
from pathlib import Path
import socket
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('qwen_format_adapter_test', HERE.parent / 'score_review_qwen_format_adapter.py')
r = importlib.util.module_from_spec(spec); spec.loader.exec_module(r)
spec = importlib.util.spec_from_file_location('qwen_format_existing_fixture', HERE / 'test_compare_review_open_models.py')
f = importlib.util.module_from_spec(spec); spec.loader.exec_module(f)
TAXONOMY = HERE.parents[1] / 'ml/reviews/taxonomy.json'


class ParseTest(unittest.TestCase):
    def setUp(self): self.mapping, _ = r.s.load_taxonomy(TAXONOMY)

    def test_canonical_empty_and_both_user_formats(self):
        self.assertEqual(r.adapt_output('{"labels":[]}', self.mapping), ([], 'canonical_labels'))
        self.assertEqual(r.adapt_output('{"SOUND.MUSIC_BGM":"긍정","SOUND.VOICE_DUBBING":"부정"}', self.mapping),
            (['SOUND.MUSIC_BGM::긍정', 'SOUND.VOICE_DUBBING::부정'], 'leaf_polarity_object'))
        self.assertEqual(r.adapt_output('{"GAMEPLAY.COMBAT::부정","GAMEPLAY.COMBAT::긍정"}', self.mapping),
            (['GAMEPLAY.COMBAT::긍정', 'GAMEPLAY.COMBAT::부정'], 'quoted_label_collection'))

    def test_unknown_neutral_ambiguous_and_empty_never_guessed_or_dropped(self):
        for text in ('{}', '{ }', '[]', '{"UNKNOWN":"긍정"}', '{"SOUND.MUSIC_BGM":"중립"}',
                     '{"SOUND.MUSIC_BGM":"긍정·부정"}', '{"SOUND.MUSIC_BGM::긍정","UNKNOWN::긍정"}',
                     '{"labels":[],"SOUND.MUSIC_BGM":"긍정"}', '{"SOUND.MUSIC_BGM":[]}',
                     '{"labels":["UNKNOWN::긍정"]}'):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, 'FORMAT_ADAPTER_REJECTED'):
                r.adapt_output(text, self.mapping)

    def test_duplicate_keys_or_labels_and_unsafe_python_are_rejected(self):
        for text in ('{"SOUND.MUSIC_BGM":"긍정","SOUND.MUSIC_BGM":"부정"}',
                     '{"SOUND.MUSIC_BGM::긍정","SOUND.MUSIC_BGM::긍정"}',
                     '{"labels":["SOUND.MUSIC_BGM::긍정","SOUND.MUSIC_BGM::긍정"]}',
                     '{__import__("os").system("touch /tmp/NEVER_RUN")}',
                     "{'SOUND.MUSIC_BGM::긍정'}", '```json\n{"labels":[]}\n```',
                     '{"__import__(\\"os\\")":"긍정"}'):
            with self.subTest(text=text), self.assertRaises(ValueError): r.adapt_output(text, self.mapping)


class SealedComparisonTest(unittest.TestCase):
    def setUp(self):
        self.base = f.OpenModelComparisonTest(); self.base.setUp(); self.addCleanup(self.base.tearDown)
        self.api_fixture = self.base.base; self.root = self.base.root; self.qwen = self.base.qwen
        self.patch = patch.object(r.s, 'DATASET_SHA256', self.api_fixture.dataset_hash)
        self.patch.start(); self.addCleanup(self.patch.stop)
        self.prepare_raws()

    def write(self, path, value): self.base.write(path, value)

    def seal(self):
        ready = {'schema': r.q.SCHEMA, 'files': {str(p.relative_to(self.qwen / 'run')): r.s.digest(p.read_bytes())
            for p in sorted((self.qwen / 'run').rglob('*')) if p.is_file() and p.name != 'READY.json'}}
        self.write(self.qwen / 'run/READY.json', ready)

    def prepare_raws(self):
        config = r.s.parse((self.qwen / 'run.json').read_text()); config['code_identity'] = r.q.code_identity()
        self.write(self.qwen / 'run.json', config)
        report = r.s.parse((self.qwen / 'run/report.json').read_text())
        report.update(code_identity=config['code_identity'], run_sha256=r.s.digest((self.qwen / 'run.json').read_bytes()),
                      all99_freshly_generated=True, old_two_predictions_reused=False,
                      raw_outputs_private=True, posthoc_output_repair=False)
        self.write(self.qwen / 'run/report.json', report)
        self.base.seal('qwen3_4b_prompt')
        rows = self.base.rows('qwen3_4b_prompt')
        for index, row in enumerate(rows):
            self.change_raw(index, r.s.canonical({'labels': row['predicted']}), save=False, rows=rows)
        self.base.write_rows('qwen3_4b_prompt', rows); self.finish()

    def change_raw(self, index, raw, *, save=True, rows=None, limit=False):
        if rows is None: rows = self.base.rows('qwen3_4b_prompt')
        p = self.qwen / 'run/raw_outputs' / ('%04d.txt' % index); p.parent.mkdir(exist_ok=True)
        p.write_text(raw, encoding='utf-8')
        row = rows[index]; row.update(raw_output_sha256=r.s.digest(raw), output_limit_reached=limit)
        try:
            if limit: raise ValueError('OUTPUT_LIMIT_REACHED')
            row.update(predicted=r.q.parse_output(raw, self.base.mapping), ok=True, status='SUCCESS', error_code=None)
        except ValueError as exc: row.update(predicted=None, ok=False, status='FAILED', error_code=str(exc))
        if save:
            self.base.write_rows('qwen3_4b_prompt', rows); self.finish()

    def finish(self):
        rows = self.base.rows('qwen3_4b_prompt'); successes = sum(x['ok'] for x in rows)
        p = self.qwen / 'run/report.json'; report = r.s.parse(p.read_text())
        report.update(status='PASS' if successes == 99 else 'PARTIAL_FAILURE', successful_reviews=successes, coverage=successes / 99)
        self.write(p, report); self.seal()

    def compare(self):
        return r.compare(self.api_fixture.api, self.api_fixture.runs, self.qwen, self.base.steam,
                         TAXONOMY, self.api_fixture.fixture.anchors, require_real=False)

    def test_strict_common0_does_not_gate_adapted99_and_shapes_counts_are_aggregate(self):
        for index in range(99):
            self.change_raw(index, '{"GAMEPLAY.COMBAT":"부정"}')
        self.change_raw(7, '{"GAMEPLAY.COMBAT::부정","GAMEPLAY.COMBAT::긍정"}')
        result, rows = self.compare()
        self.assertEqual(result['strict_comparison']['common_successful_subset']['reviews'], 0)
        self.assertEqual(result['secondary_comparison']['common_successful_subset']['reviews'], 99)
        adapted = result['secondary_comparison']['conditions'][-2]
        self.assertEqual(adapted['condition'], r.CONDITION)
        self.assertEqual(adapted['coverage'], 1.)
        self.assertEqual(adapted['format_shape_counts'], {'leaf_polarity_object': 98, 'quoted_label_collection': 1})
        self.assertNotIn('qwen3_4b_prompt', result['secondary_comparison']['common_successful_subset']['required_success_conditions'])
        self.assertEqual(result['format_summary']['strict_successes'], 0)
        self.assertEqual(result['format_summary']['successful_subset_prediction_counts']['leaf_predicted']['max'], 2)
        self.assertTrue(all(x['common_subset_parent_24']['reviews'] == 99 for x in result['secondary_comparison']['conditions']))
        self.assertEqual(len(rows), 99)

    def test_api_failure_and_unadaptable_row_use_common97_keep_api98_reference(self):
        records = copy.deepcopy(self.api_fixture.records)
        records[286].update(ok=False, labels=None, error_code='INVALID_OUTPUT_LABELS', unknown_charge=True)
        self.api_fixture.populate(records)
        self.change_raw(0, '{"GAMEPLAY.UNKNOWN":"부정"}')
        result, _ = self.compare()
        secondary = result['secondary_comparison']
        self.assertEqual(secondary['api_only_common_successful_subset_reference']['reviews'], 98)
        self.assertEqual(secondary['common_successful_subset']['reviews'], 97)
        self.assertTrue(all(x['common_subset_parent_24']['reviews'] == 97 for x in secondary['conditions']))

    def test_raw_seal_row_sha_order_and_original_strict_state_are_bound(self):
        raw = self.qwen / 'run/raw_outputs/0000.txt'; original = raw.read_bytes()
        raw.write_bytes(original + b' ')
        with self.assertRaisesRegex(ValueError, 'SEALED_PRIVATE_RAW_OUTPUT_CHANGED'): self.compare()
        self.seal()
        with self.assertRaisesRegex(ValueError, 'ROW_DIGEST'): self.compare()
        raw.write_bytes(original); self.seal()
        rows = self.base.rows('qwen3_4b_prompt'); rows[0], rows[1] = rows[1], rows[0]
        self.base.write_rows('qwen3_4b_prompt', rows); self.seal()
        with self.assertRaisesRegex(ValueError, 'ORIGINAL_VALIDATION_ORDER'): self.compare()
        rows[0], rows[1] = rows[1], rows[0]
        self.base.write_rows('qwen3_4b_prompt', rows); self.seal()
        self.change_raw(0, '{"GAMEPLAY.COMBAT":"부정"}')
        rows = self.base.rows('qwen3_4b_prompt'); rows[0]['error_code'] = 'INVALID_OUTPUT_LABELS'
        self.base.write_rows('qwen3_4b_prompt', rows); self.seal()
        with self.assertRaisesRegex(ValueError, 'STRICT_OUTPUT_CANNOT_BE_REPRODUCED'): self.compare()

    def test_output_limit_is_failed_even_if_raw_labels_are_parseable(self):
        self.change_raw(0, '{"labels":[]}', limit=True)
        result, rows = self.compare()
        self.assertFalse(rows[0]['ok']); self.assertIsNone(rows[0]['predicted'])
        self.assertEqual(rows[0]['error_code'], 'OUTPUT_LIMIT_REACHED')
        self.assertEqual(result['secondary_comparison']['conditions'][-2]['successes'], 98)

    def test_source_bodies_weights_model_imports_and_network_are_not_used(self):
        original_open = Path.open; original_import = builtins.__import__
        before = r.s.digest((self.api_fixture.api / 'budget.sqlite').read_bytes())
        def guard(path, *args, **kwargs):
            if Path(path).name in ('validation.json', 'validation.jsonl', 'train.jsonl', 'test.jsonl',
                                   'model.onnx', 'model.safetensors', 'head.npz'):
                raise AssertionError('NO BODY OR WEIGHT READ')
            return original_open(path, *args, **kwargs)
        def no_runtime(name, *args, **kwargs):
            if name.split('.')[0] in ('torch', 'transformers', 'peft', 'onnxruntime', 'sklearn'):
                raise AssertionError('NO MODEL RUNTIME')
            return original_import(name, *args, **kwargs)
        with patch.object(Path, 'open', guard), patch.object(builtins, '__import__', no_runtime), \
                patch.object(socket, 'socket', side_effect=AssertionError('NO NETWORK')):
            result, rows = self.compare()
        self.assertFalse(result['facts']['model_inference_executed'])
        self.assertEqual(before, r.s.digest((self.api_fixture.api / 'budget.sqlite').read_bytes()))
        out = self.root / 'adapter-results'
        sources = [self.api_fixture.api, *self.api_fixture.runs.values(), self.qwen, self.base.steam]
        r.save(result, rows, out, sources)
        with self.assertRaisesRegex(ValueError, 'NEW_PRIVATE_ADAPTER_OUTPUT'): r.save(result, rows, out, sources)
        self.assertEqual(r.s.parse((out / 'READY.json').read_text())['schema'], r.SCHEMA)

    def test_missing_full99_raw_completion_is_pending_nonzero_input(self):
        (self.qwen / 'run/READY.json').unlink()
        with self.assertRaisesRegex(ValueError, 'SEALED_FULL99_RAW_OUTPUTS_REQUIRED'): self.compare()

    def test_baseline_snapshot_changed_between_reads_is_rejected(self):
        original = r.o.compare
        def changed(*args, **kwargs):
            result = original(*args, **kwargs)
            row = next(x for x in result['conditions'] if x['condition'] == 'qwen3_4b_prompt')
            row['input_sha256']['run/READY.json'] = '0' * 64
            return result
        with patch.object(r.o, 'compare', changed), self.assertRaisesRegex(ValueError, 'QWEN_CHANGED_DURING'):
            self.compare()


if __name__ == '__main__': unittest.main()
