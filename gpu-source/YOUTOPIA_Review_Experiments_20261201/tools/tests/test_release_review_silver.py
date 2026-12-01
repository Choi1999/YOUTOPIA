"""Synthetic safety tests for pinned silver release, without opening gold test."""
import builtins
import copy
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('silver_release', Path(__file__).resolve().parents[1] / 'release_review_silver.py')
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)


def put(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    s.write(path, value)


def put_rows(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    s.write_rows(path, values)


class SilverReleaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.package = self.root / 'package'
        self.gold = self.root / 'gold'
        self.reference = self.root / 'reference'
        self.inputs = self.root / 'inputs'
        self.output = self.root / 'released'
        self.labels_en = ['SOUND.MUSIC::POSITIVE', 'SOUND.MUSIC::NEGATIVE']
        self.labels = ['SOUND.MUSIC::긍정', 'SOUND.MUSIC::부정']
        self.tax = {'version': 'v0.6', 'leaves': [{'id': 'SOUND.MUSIC'}]}
        contracts = {'contract/taxonomy.json': self.tax,
                     'contract/GUIDELINES_KO.md': {'version': 'v1.3.2'},
                     'contract/education_effect_exclusion_v1.json': {'excluded': True},
                     'contract/training_role_policy_v1.json': {'preserved': True},
                     'contract/label_schema.json': {'labels': self.labels_en,
                         'label_to_id': {v: i for i, v in enumerate(self.labels_en)}}}
        for name, value in contracts.items():
            put(self.package / name, value)
            target = 'dataset/label_schema.json' if name.endswith('label_schema.json') else name
            put(self.gold / target, value)
        self.train = [self.gold_row(20, str(i), 'Gold training ' + str(i)) for i in range(1, 4)]
        self.validation = [self.gold_row(30, str(i), 'Gold validation ' + str(i)) for i in range(101, 141)]
        for split, values in [('train', self.train), ('validation', self.validation)]:
            put_rows(self.gold / f'dataset/{split}.jsonl', values)
            active = [{**r, 'labels': [v.replace('::POSITIVE', '::긍정') for v in r['labels']]} for r in values]
            put_rows(self.reference / f'dataset/{split}.jsonl', active)
        # These protected files exist but must NEVER be opened by the release adapter.
        protected = {str(p.relative_to(self.gold)): s.file_hash(p) for p in self.gold.rglob('*') if p.is_file()}
        protected['dataset/test.jsonl'] = 'd' * 64
        protected['merged/reviews_001_1000.jsonl'] = 'e' * 64
        for relative in ('dataset/test.jsonl', 'merged/reviews_001_1000.jsonl'):
            path = self.gold / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('FORBIDDEN GOLD CONTENT')
        (self.reference / 'dataset/test.jsonl').write_text('FORBIDDEN FINAL TEST')
        (self.reference / 'dataset/source-inventory.jsonl').write_text('FORBIDDEN INVENTORY')
        put(self.gold / 'manifest.json', {'files': [{'path': k, 'sha256': v} for k, v in protected.items()]})
        metadata = {'source_format': 'youtopia-training-export-r3', 'synthetic': True,
            'split_counts': {'train': 3, 'validation': 40, 'test': 99}, 'taxonomy': self.tax,
            'taxonomy_sha256': s.digest(s.canonical(self.tax)),
            'source_manifest_sha256': s.file_hash(self.gold / 'manifest.json'),
            'labels': self.labels, 'label_schema_sha256': s.digest(s.canonical(self.labels)),
            'label_to_id_sha256': s.digest(s.canonical({v: i for i, v in enumerate(self.labels)}))}
        put(self.reference / 'dataset/READY.json', {'metadata': metadata, 'files': {
            f'{split}.jsonl': s.file_hash(self.reference / f'dataset/{split}.jsonl')
            for split in ('train', 'validation')}})
        self.lock = {'taxonomy_version': 'v0.6', 'guideline_version': 'v1.3.2',
            'protected_source_files_sha256': protected,
            'package_contract_files_sha256': {k: s.file_hash(self.package / k) for k in contracts}}
        put(self.package / 'contract_lock.json', self.lock)
        put(self.package / 'instructions/ACTUAL_ANNOTATION_PROTOCOL_KO.md', {'protocol': 'fixed'})
        self.candidates = []; decisions = []; verifications = []; evidence = []
        for i in range(5):
            key = f'20:{9000+i}'; text = f'음악이 좋아요 {i}. 농담 제외'
            opinion = ['SOUND.MUSIC', 'POSITIVE', '음악', '음악이 좋아요', '음악 평가', 'GENERAL']
            decision = {'index': i, 'key': key, 'status': 'ANALYZABLE', 'opinions': [opinion],
                        'exclusions': [['농담 제외', '농담']], 'unresolved': [], 'reason': ''}
            if i == 4:
                decision.update(status='NO_IN_SCOPE_EVALUATION', opinions=[], reason='평가 없음')
            replacement = None
            if i == 1:
                replacement = copy.deepcopy(decision)
                replacement['opinions'][0][4] = '별도 검증으로 수정된 설명'
            effective = replacement or decision
            verifier = {'index': i, 'key': key, 'reviewed_decision_sha256': s.digest(s.canonical(decision)),
                        'reviewer_agent': 'independent-reviewer', 'replacement': replacement,
                        'verdict': 'REVISE' if replacement else 'PASS'}
            annotations = [{'id': f'annotation-{i}', 'leaf_id': p[0], 'polarity': p[1],
                'target': p[2], 'evidence': [s._span(p[3], text)], 'detail': p[4], 'scope': p[5]}
                for p in effective['opinions']]
            row = {'index': i, 'key': key, 'appid': 20, 'review_id': str(9000+i), 'text': text,
                'text_sha256': s.digest(text), 'human_reviewed': False, 'learning_eligible': False,
                'label_origin': 'AI_AUTOLABELED_SILVER', 'semantic_correctness_proven': False,
                'semantic_export_eligible': True, 'taxonomy_version': 'v0.6', 'guideline_version': 'v1.3.2',
                'analysis_status': effective['status'], 'language_scope': 'IN_SCOPE_KOREAN',
                'unresolved_opinions': [], 'automatic_checks': {'separate_semantic_review': 'PASS'},
                'annotations': annotations, 'labels': sorted({p[0]+'::'+p[1] for p in effective['opinions']}),
                'excluded_spans': [{**s._span('농담 제외', text), 'reason': '농담',
                    'retain_in_model_input': True, 'span_negative_training_eligible': False}],
                'decision_reason': effective['reason'], 'verification': verifier,
                'generation': {'annotator_agent': 'annotator', 'shard_decision_file': 'decisions/shard_00.json',
                    'original_decision_sha256': s.digest(s.canonical(decision)),
                    'decision_sha256': s.digest(s.canonical(effective)), 'exact_model_id': None,
                    'model_id_status': 'NOT_EXPOSED_BY_RUNTIME', 'external_provider_api_call': False,
                    'taxonomy_sha256': self.lock['package_contract_files_sha256']['contract/taxonomy.json'],
                    'guidelines_sha256': self.lock['package_contract_files_sha256']['contract/GUIDELINES_KO.md'],
                    'actual_protocol_sha256': s.file_hash(self.package / 'instructions/ACTUAL_ANNOTATION_PROTOCOL_KO.md')},
                'source': {'raw_sha256': 'f'*64, 'review_array_index': i, 'bundled_review_key': key,
                    'bundled_review_evidence': 'source_evidence/selected_review_responses.jsonl'}}
            self.candidates.append(row); decisions.append(decision); verifications.append(verifier)
            evidence.append({'key': key, 'original_review': {'recommendationid': str(9000+i), 'review': text},
                             'original_snapshot_sha256': 'f'*64, 'original_review_array_index': i})
        put(self.package / 'decisions/shard_00.json', decisions)
        put(self.package / 'verification/shard_00.json', verifications)
        put_rows(self.package / 'silver_labels_pending_split_gate.jsonl', self.candidates)
        put_rows(self.package / 'auto_annotations_all.jsonl', self.candidates)
        put_rows(self.package / 'source_evidence/selected_review_responses.jsonl', evidence)
        put(self.package / 'SUMMARY.json', {'stage': 'ANNOTATED_AND_SEPARATELY_REVIEWED',
            'semantic_check_passed': 5, 'actual_annotations': 5})
        put_rows(self.package / 'exclusions/existing_1000.keys_and_hashes.jsonl', [
            {**r, 'normalized_text_sha256': s.normalized_hash(r['text'])} for r in self.train+self.validation])
        put(self.package / 'exclusions/holdout_games.json', {'appid': [30]})
        self.inputs.mkdir()
        self.key_file = self.inputs / 'error37_keys.txt'
        self.key_file.write_text(''.join(r['key']+'\n' for r in self.validation[:37]))
        self.policy_path = self.inputs / 'release_policy.json'
        self.policy = {'schema': 'review-silver-release-policy-v1', 'human_reviewed': False,
            'label_origin': 'AI_AUTOLABELED_SILVER', 'exclusion_only_policy': True, 'gold_labels_changed': False,
            'expected_error37_keys_sha256': s.file_hash(self.key_file),
            'expected_source_silver_count': 5, 'expected_released_count': 3,
            'pinned_criteria': copy.deepcopy(self.lock), 'source_identities': {},
            'exclusions': [{'key': r['key'], 'index': r['index'], 'text_sha256': r['text_sha256'],
                'reason': '모호성으로 인한 전체 리뷰 유보', 'assessment': 'UNCERTAINTY',
                'label_changes': None, 'new_human_approval': False} for r in self.candidates[:2]]}
        collector = {'schema': 'review-known-error37-collector-receipt-v1', 'case_count': 37,
            'error37_keys_sha256': s.file_hash(self.key_file), 'dataset_ready_sha256': '9'*64,
            'identity_join_source_sha256': s.file_hash(self.package / 'exclusions/existing_1000.keys_and_hashes.jsonl'),
            'new_inference': False, 'final_test_opened': False,
            'case_identities': [{k: r[k] for k in ('key','appid','review_id','text_sha256')} for r in self.validation[:37]]}
        audit = {'error37_exact_keys_supplied_and_verified': True, 'error37_key_file_sha256': s.file_hash(self.key_file),
            'error37_key_overlap': 0, 'holdout34_game_overlap': 0, 'final_test_rows_read': False,
            'r3_source_inventory_read': False, 'original_input_rows_exactly_matched': 5,
            'whole_original_snapshots_verified_from_previous_source_bundle': 2}
        for name, value in [('collector_receipt',collector), ('source_audit_receipt',audit)]:
            put(self.inputs / (name+'.json'), value)
            self.policy[name] = {'path': name+'.json', 'sha256': s.file_hash(self.inputs / (name+'.json'))}
        self.reseal()

    def tearDown(self):
        self.tmp.cleanup()

    def gold_row(self, appid, review, text):
        return {'key': f'{appid}:{review}', 'appid': appid, 'review_id': review,
                'text': text, 'text_sha256': s.digest(text), 'labels': [self.labels_en[0]]}

    def reseal(self):
        files = {str(p.relative_to(self.package)): s.file_hash(p) for p in self.package.rglob('*')
                 if p.is_file() and p.name != 'SHA256SUMS'}
        (self.package / 'SHA256SUMS').write_text(''.join(f'{v}  {k}\n' for k,v in sorted(files.items())))
        self.policy['package_manifest_sha256'] = s.file_hash(self.package / 'SHA256SUMS')
        self.policy['contract_lock_sha256'] = files['contract_lock.json']
        for key, name in {'existing1000_identity_index_sha256':'exclusions/existing_1000.keys_and_hashes.jsonl',
            'holdout34_games_sha256':'exclusions/holdout_games.json',
            'source_accepted_silver_sha256':'silver_labels_pending_split_gate.jsonl',
            'source_all_annotations_sha256':'auto_annotations_all.jsonl'}.items():
            self.policy['source_identities'][key] = files[name]
        put(self.policy_path, self.policy)

    def run_release(self, output=None):
        original_open = Path.open
        builtin_open = builtins.open
        def check(value):
            if isinstance(value, (str, Path)) and Path(value).name in s.FORBIDDEN:
                raise AssertionError('ACTUAL FORBIDDEN GOLD FILE OPEN')
        def guarded(path, *args, **kwargs):
            check(path); return original_open(path, *args, **kwargs)
        def guarded_builtin(path, *args, **kwargs):
            check(path); return builtin_open(path, *args, **kwargs)
        with patch.object(Path, 'open', guarded), patch.object(builtins, 'open', guarded_builtin):
            return s.release(self.package, self.gold, self.reference, self.key_file,
                output or self.output, self.policy['expected_error37_keys_sha256'], self.policy_path)

    def test_full_release_preserves_source_and_never_opens_gold_test(self):
        before = s.file_hash(self.package / 'SHA256SUMS')
        audit = self.run_release()
        self.assertEqual(audit['released_reviews'], 3)
        self.assertEqual(audit['policy_withheld_reviews'], 2)
        self.assertFalse(audit['gold_test_and_inventory_opened'])
        learning = s.rows(self.output / 'silver_train.jsonl')
        self.assertEqual([r['labels'] for r in learning], [[self.labels[0]], [self.labels[0]], []])
        self.assertEqual(learning[-1]['analysis_status'], 'NO_CONCRETE_EVALUATION')
        self.assertTrue(all(r['learning_eligible'] and not r['human_reviewed'] for r in learning))
        origin = s.rows(self.output / 'released_annotations.jsonl')
        self.assertEqual([r['source_record'] for r in origin], self.candidates[2:])
        self.assertEqual(s.file_hash(self.package / 'SHA256SUMS'), before)
        ready = s.read(self.output / 'READY.json')
        self.assertEqual(ready['metadata']['labels'], self.labels)
        self.assertNotEqual(audit['reported_collector_dataset_sha256'], audit['gold_dataset_sha256'])
        for name, expected in ready['files'].items():
            self.assertEqual(s.file_hash(self.output / name), expected)
        copied_policy = self.output / 'release_policy.json'
        for name in ('collector_receipt', 'source_audit_receipt'):
            self.assertTrue(s._receipt(copied_policy, self.policy[name]))

    def test_arbitrary_other_37_validation_keys_rejected(self):
        self.key_file.write_text(''.join(r['key']+'\n' for r in self.validation[3:]))
        with self.assertRaisesRegex(ValueError, 'KNOWN_ERROR37_KEY_FILE_CHANGED'):
            self.run_release()
        self.assertFalse(self.output.exists())

    def test_package_tamper_and_unlisted_file_rejected(self):
        (self.package / 'unlisted.txt').write_text('unlisted')
        with self.assertRaisesRegex(ValueError, 'PACKAGE_MANIFEST_FILE_SET_MISMATCH'):
            self.run_release()
        (self.package / 'unlisted.txt').unlink()
        (self.package / 'SUMMARY.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'PACKAGE_FILE_HASH_MISMATCH'):
            self.run_release()

    def test_matching_37_keys_cannot_hide_stale_collector_body_hash(self):
        spec = self.policy['collector_receipt']
        receipt = s.read(self.inputs / spec['path'])
        receipt['case_identities'][0]['text_sha256'] = 'a'*64
        put(self.inputs / spec['path'], receipt)
        spec['sha256'] = s.file_hash(self.inputs / spec['path'])
        put(self.policy_path, self.policy)
        with self.assertRaisesRegex(ValueError, 'KNOWN_ERROR37_IDENTITY_JOIN_MISMATCH'):
            self.run_release()

    def test_silver_cannot_be_promoted_to_human_gold(self):
        self.candidates[2]['human_reviewed'] = True
        put_rows(self.package / 'silver_labels_pending_split_gate.jsonl', self.candidates)
        self.reseal()
        with self.assertRaisesRegex(ValueError, 'MACHINE_PROVENANCE_CHANGED'):
            self.run_release()

    def test_self_consistent_source_item_mismatch_rejected(self):
        values = s.rows(self.package / 'source_evidence/selected_review_responses.jsonl')
        values[2]['original_review']['review'] += ' source changed'
        put_rows(self.package / 'source_evidence/selected_review_responses.jsonl', values)
        self.reseal()
        with self.assertRaisesRegex(ValueError, 'ORIGINAL_STEAM_ITEM_JOIN_MISMATCH'):
            self.run_release()

    def test_self_consistent_wrong_excluded_span_rejected(self):
        self.candidates[2]['excluded_spans'][0]['start'] += 1
        put_rows(self.package / 'silver_labels_pending_split_gate.jsonl', self.candidates)
        self.reseal()
        with self.assertRaisesRegex(ValueError, 'EXCLUSION_OR_DECISION_REASON_PROJECTION_MISMATCH'):
            self.run_release()

    def test_revised_decision_cannot_reuse_original_hash(self):
        self.candidates[1]['generation']['decision_sha256'] = self.candidates[1]['generation']['original_decision_sha256']
        put_rows(self.package / 'silver_labels_pending_split_gate.jsonl', self.candidates)
        self.reseal()
        with self.assertRaisesRegex(ValueError, 'FINAL_DECISION_REPLACEMENT_MISMATCH'):
            self.run_release()

    def test_policy_must_match_full_excluded_identity(self):
        self.policy['exclusions'][0]['text_sha256'] = 'a'*64
        put(self.policy_path, self.policy)
        with self.assertRaisesRegex(ValueError, 'RELEASE_EXCLUSION_IDENTITY_MISMATCH'):
            self.run_release()

    def test_source_manifest_binding_and_output_immutability(self):
        with self.assertRaises(FileExistsError):
            self.run_release(self.package)
        with self.assertRaisesRegex(ValueError, 'MUST_NOT_OVERLAP'):
            self.run_release(self.package / 'new-output')
        value = s.read(self.gold / 'manifest.json')
        value['files'][0]['sha256'] = 'a'*64
        put(self.gold / 'manifest.json', value)
        with self.assertRaisesRegex(ValueError, 'FROZEN_R3_SOURCE_MANIFEST_CHANGED'):
            self.run_release()


if __name__ == '__main__':
    unittest.main()
