"""Synthetic public-HTTP fixtures, immutable publication and actual tiny CPU inference."""
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('review_export_test_target', HERE / 'export_review_insights.py')
e = importlib.util.module_from_spec(spec); spec.loader.exec_module(e)
spec = importlib.util.spec_from_file_location('review_publish_test_target', HERE / 'publish_review_insights.py')
p = importlib.util.module_from_spec(spec); spec.loader.exec_module(p)
MODEL_CODE = Path('/workspace/youtopia-r3-implementation-20261128')


class FakePredictor:
    labels = p.taxonomy_labels()
    model = {'id': 'synthetic-test-checkpoint', 'version': 'a' * 64, 'taxonomyVersion': 'v0.6',
             'labelSchemaSha256': p.digest(p.canonical(labels)), 'threshold': .5, 'qualityStatus': 'EXPERIMENTAL'}

    def predict(self, texts):
        if any('FAIL_INFERENCE' in text for text in texts):
            raise RuntimeError('synthetic failure')
        return [[self.labels[0], self.labels[1]] if '평가' in text else [] for text in texts]


class TransferTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.artifact = self.root / 'artifact'; self.destination = self.root / 'published'
        self.now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
        self.calls = []; self.tick = 0.; self.sleeps = []
        self.item = {'recommendationid': '123456', 'language': 'koreana', 'review': '실제 형식 합성 평가 😀',
            'timestamp_created': int((self.now - timedelta(days=1)).timestamp()),
            'timestamp_updated': int((self.now - timedelta(hours=1)).timestamp()), 'voted_up': False,
            'author': {'steamid': '76561199999999999', 'playtime_forever': 300, 'playtime_at_review': 120}}

    def tearDown(self):
        self.tmp.cleanup()

    def sleep(self, seconds):
        self.sleeps.append(seconds); self.tick += seconds

    def http(self, url, timeout):
        self.calls.append((url, timeout))
        if '/api/appdetails?' in url:
            return {'570': {'success': True, 'data': {'name': 'Synthetic Dota fixture',
                    'genres': [{'id': '1', 'description': '공식 출처 형식 합성 장르'}]}}}
        return {'success': 1, 'reviews': [copy.deepcopy(self.item)], 'cursor': 'next'}

    def reader(self, transport=None):
        return e.SteamReader(transport=transport or self.http, clock=lambda: self.tick, sleeper=self.sleep,
                             utc_clock=lambda: self.now)

    def export(self, **kwargs):
        return e.export(FakePredictor(), self.artifact, app_ids=[570], reader=self.reader(),
                        per_game_limit=1, now=self.now, clock=lambda: self.now, **kwargs)

    def snapshot(self):
        return {str(path.relative_to(self.artifact)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in self.artifact.iterdir() if path.is_file()}

    def rewrite_snapshot(self, change):
        manifest = p._parse((self.artifact / 'transfer-manifest.json').read_bytes())
        entry = manifest['snapshots'][0]; path = self.artifact / entry['file']
        value = p._parse(path.read_bytes()); change(value)
        raw = (p.canonical(value) + '\n').encode(); path.write_bytes(raw); checksum = p.digest(raw)
        (self.artifact / (value['snapshotId'] + '.sha256')).write_text(checksum + '\n')
        entry['sha256'] = checksum
        (self.artifact / 'transfer-manifest.json').write_text(p.canonical(manifest) + '\n')

    def artifact_from(self, name, values):
        folder = self.root / name; folder.mkdir()
        manifest = {'schema': p.TRANSFER_SCHEMA, 'labelSchema': FakePredictor.labels, 'snapshots': []}
        for value in values:
            value = copy.deepcopy(value); value['snapshotId'] = str(uuid.uuid4())
            p.validate_snapshot(value, FakePredictor.labels)
            sid = value['snapshotId']; raw = (p.canonical(value) + '\n').encode(); checksum = p.digest(raw)
            (folder / (sid + '.json')).write_bytes(raw)
            (folder / (sid + '.sha256')).write_text(checksum + '\n')
            manifest['snapshots'].append({'snapshotId': sid, 'appId': value['game']['appId'],
                'file': sid + '.json', 'sha256': checksum})
        (folder / 'transfer-manifest.json').write_text(p.canonical(manifest) + '\n')
        return folder

    def test_fake_steam_export_preserves_metadata_no_author_and_publishes_idempotently(self):
        result = self.export(); self.assertEqual(result['reviews'], 1)
        self.assertEqual(result['states']['ANALYZED'], 1)
        self.assertEqual(len(self.calls), 2); self.assertEqual(self.sleeps, [1.])
        files = p.load_artifact(self.artifact); value = files[0][2]; row = value['reviews'][0]
        self.assertEqual(row['text'], self.item['review']); self.assertEqual(row['textSha256'], e.digest(self.item['review']))
        self.assertEqual(row['playtimeAtReviewMinutes'], 120); self.assertEqual(row['playtimeTotalMinutes'], 300)
        self.assertFalse(row['votedUp']); self.assertEqual(len(row['labels']), 2)
        self.assertEqual(value['game']['genres'], [{'id': '1', 'name': '공식 출처 형식 합성 장르'}])
        self.assertNotIn('76561199999999999', e.canonical(value))
        before = self.snapshot(); published = p.publish(self.artifact, self.destination)
        current = (self.destination / 'current.json').read_bytes()
        self.assertEqual(published['status'], 'PUBLISHED')
        self.assertEqual(p.publish(self.artifact, self.destination)['status'], 'UNCHANGED')
        self.assertEqual(current, (self.destination / 'current.json').read_bytes()); self.assertEqual(before, self.snapshot())

    def test_failed_inference_and_empty_prediction_are_distinct(self):
        records = [{'text': '합성 FAIL_INFERENCE'}]
        failed = e.infer(records, FakePredictor())
        empty = e.infer([{'text': '막연한 추천'}], FakePredictor())
        self.assertEqual((failed[0]['status'], failed[0]['labels']), ('FAILED', []))
        self.assertEqual((empty[0]['status'], empty[0]['labels']), ('NO_ASPECT_PREDICTED', []))

    def test_request_failures_stop_without_retry_and_active_lock_blocks(self):
        calls = []
        def fail(url, timeout):
            calls.append(url); raise TimeoutError('must not expose response')
        with self.assertRaisesRegex(ValueError, 'NO_RETRY'):
            e.export(FakePredictor(), self.artifact, app_ids=[570], reader=self.reader(fail), now=self.now, clock=lambda: self.now)
        self.assertEqual(len(calls), 1); self.assertFalse(self.artifact.exists())
        with e.training_lock(self.root / 'training.lock'):
            with self.assertRaisesRegex(ValueError, 'TRAINING_ACTIVE'):
                with e.training_lock(self.root / 'training.lock'):
                    self.fail('second training lock acquired')

    def test_future_window_is_rejected_without_fabricating_collection_or_network_reads(self):
        reader = self.reader()
        with self.assertRaisesRegex(ValueError, 'WINDOW_END_IN_FUTURE'):
            e.export(FakePredictor(), self.artifact, app_ids=[570], reader=reader,
                     now=self.now + timedelta(days=1), clock=lambda: self.now)
        self.assertEqual(reader.requests, 0); self.assertFalse(self.artifact.exists())

    def test_provided_jsonl_uses_collection_time_and_nullable_playtime(self):
        path = self.root / 'input.jsonl'
        value = {'appId': 570, 'gameName': '합성 게임', 'genres': [], 'language': 'korean', 'reviewId': '99',
            'text': '막연한 추천', 'createdAt': e.instant(self.now - timedelta(days=1)),
            'updatedAt': e.instant(self.now - timedelta(hours=1)), 'votedUp': True,
            'playtimeAtReviewMinutes': None, 'playtimeTotalMinutes': None, 'collectedAt': e.instant(self.now)}
        path.write_text(e.canonical(value) + '\n')
        result = e.export(FakePredictor(), self.artifact, input_jsonl=path, clock=lambda: self.now)
        self.assertEqual(result['sourceSelection'], 'PROVIDED_KOREAN_LIMITED')
        snapshot = p.load_artifact(self.artifact)[0][2]
        self.assertEqual(snapshot['window']['to'], e.instant(self.now))
        self.assertIsNone(snapshot['reviews'][0]['playtimeAtReviewMinutes'])
        self.assertEqual(snapshot['reviews'][0]['status'], 'NO_ASPECT_PREDICTED')

    def test_hash_status_window_author_and_duplicate_labels_rejected(self):
        self.export(); original = self.snapshot()
        name = self.artifact / p.load_artifact(self.artifact)[0][0]; name.write_bytes(name.read_bytes() + b' ')
        with self.assertRaisesRegex(ValueError, 'SHA256'):
            p.load_artifact(self.artifact)
        self.assertFalse(self.destination.exists())
        # A structurally resealed artifact still cannot smuggle unknown/PII fields.
        self.artifact.rename(self.root / 'old'); self.artifact = self.root / 'second'; self.export()
        value = p.load_artifact(self.artifact)[0][2]
        for transform in (
            lambda x: x['reviews'][0].update(authorSteamId='forbidden'),
            lambda x: x['reviews'][0].update(status='NO_ASPECT_PREDICTED'),
            lambda x: x['reviews'][0].update(createdAt=x['window']['to']),
            lambda x: x['reviews'][0].update(labels=[FakePredictor.labels[0]] * 2),
        ):
            changed = copy.deepcopy(value); transform(changed)
            with self.assertRaises(ValueError):
                p.validate_snapshot(changed, FakePredictor.labels)

    def test_atomic_index_failure_preserves_existing_pointer_and_immutable_files(self):
        self.export(); p.publish(self.artifact, self.destination)
        previous = (self.destination / 'current.json').read_bytes()
        immutable = {x.name: x.read_bytes() for x in self.destination.iterdir() if x.name.endswith(('.json', '.sha256')) and x.name != 'current.json'}
        self.now += timedelta(hours=1)
        self.artifact = self.root / 'new-artifact'; self.export()
        with patch.object(p.os, 'replace', side_effect=OSError('synthetic interrupted publish')):
            with self.assertRaises(OSError):
                p.publish(self.artifact, self.destination)
        self.assertEqual(previous, (self.destination / 'current.json').read_bytes())
        self.assertTrue(all((self.destination / name).read_bytes() == raw for name, raw in immutable.items()))
        self.assertEqual(p.publish(self.artifact, self.destination)['status'], 'PUBLISHED')

    def test_post_commit_fsync_failure_reports_changed_pointer_without_false_rollback_claim(self):
        self.export(); p.publish(self.artifact, self.destination)
        previous = (self.destination / 'current.json').read_bytes()
        self.now += timedelta(hours=1)
        self.artifact = self.root / 'post-commit-artifact'; self.export()
        with patch.object(p, '_fsync_directory', side_effect=[None, OSError('synthetic post-rename fsync failure')]):
            result = p.publish(self.artifact, self.destination)
        self.assertEqual(result['status'], 'PUBLISHED_DURABILITY_UNCONFIRMED')
        self.assertNotEqual(previous, (self.destination / 'current.json').read_bytes())
        self.assertEqual(p.publish(self.artifact, self.destination)['status'], 'UNCHANGED')

    def test_late_old_batch_and_later_generated_old_observation_cannot_rewind_current(self):
        self.export(); older = self.artifact; old_value = p.load_artifact(older)[0][2]
        p.publish(older, self.destination)
        self.now += timedelta(hours=1); self.artifact = self.root / 'newer'; self.export()
        newer_value = p.load_artifact(self.artifact)[0][2]
        p.publish(self.artifact, self.destination)
        current = (self.destination / 'current.json').read_bytes()
        replay = p.publish(older, self.destination)
        self.assertEqual((replay['status'], replay['staleSnapshots'], replay['promotedSnapshots']), ('UNCHANGED', 1, 0))
        self.assertEqual(current, (self.destination / 'current.json').read_bytes())
        delayed = copy.deepcopy(old_value); delayed['generatedAt'] = e.instant(self.now + timedelta(days=1))
        archive = self.artifact_from('delayed-old-observation', [delayed])
        before = {x.name: x.read_bytes() for x in archive.iterdir()}
        archived = p.publish(archive, self.destination)
        self.assertEqual((archived['status'], archived['staleSnapshots']), ('ARCHIVED', 1))
        self.assertEqual(current, (self.destination / 'current.json').read_bytes())
        self.assertTrue((self.destination / (p.load_artifact(archive)[0][2]['snapshotId'] + '.json')).is_file())
        self.assertEqual(p.publish(archive, self.destination)['status'], 'UNCHANGED')
        self.assertEqual(before, {x.name: x.read_bytes() for x in archive.iterdir()})
        self.assertEqual(p._parse(current)['games']['570'], newer_value['snapshotId'])

    def test_same_window_source_collection_orders_but_generation_time_does_not(self):
        self.export(); base = p.load_artifact(self.artifact)[0][2]; p.publish(self.artifact, self.destination)
        newer = copy.deepcopy(base); newer['source']['collectedAt'] = e.instant(self.now + timedelta(hours=2))
        newer['generatedAt'] = e.instant(self.now + timedelta(hours=2))
        newer_artifact = self.artifact_from('newer-source', [newer])
        promoted = p.publish(newer_artifact, self.destination)
        self.assertEqual((promoted['status'], promoted['promotedSnapshots']), ('PUBLISHED', 1))
        current = (self.destination / 'current.json').read_bytes()
        older = copy.deepcopy(base); older['source']['collectedAt'] = e.instant(self.now + timedelta(hours=1))
        older['generatedAt'] = e.instant(self.now + timedelta(days=1))
        archived = p.publish(self.artifact_from('older-source', [older]), self.destination)
        self.assertEqual((archived['status'], archived['staleSnapshots']), ('ARCHIVED', 1))
        self.assertEqual(current, (self.destination / 'current.json').read_bytes())

    def test_same_window_model_threshold_window_and_source_changes_need_explicit_decision(self):
        self.export(); base = p.load_artifact(self.artifact)[0][2]; p.publish(self.artifact, self.destination)
        original = {x.name: x.read_bytes() for x in self.destination.iterdir()}
        changes = (
            (lambda x: x['model'].update(version='b' * 64), 'MODEL_CONFLICT'),
            (lambda x: x['model'].update(threshold=.6), 'MODEL_CONFLICT'),
            (lambda x: x['model'].update(id='different-model'), 'MODEL_CONFLICT'),
            (lambda x: x['window'].update({'from': e.instant(self.now - timedelta(days=29))}), 'WINDOW_CONFLICT'),
            (lambda x: x['source'].update(selection='PROVIDED_KOREAN_LIMITED'), 'SOURCE_POLICY_CONFLICT'),
        )
        for index, (change, error) in enumerate(changes):
            with self.subTest(change=index):
                value = copy.deepcopy(base); change(value)
                value['source']['collectedAt'] = e.instant(self.now + timedelta(hours=1))
                value['generatedAt'] = e.instant(self.now + timedelta(days=1))
                incoming = self.artifact_from('policy-conflict-' + str(index), [value])
                with self.assertRaisesRegex(ValueError, error):
                    p.publish(incoming, self.destination)
                self.assertEqual(original, {x.name: x.read_bytes() for x in self.destination.iterdir()})

    def test_equal_observation_conflicting_content_fails_before_any_batch_write(self):
        self.export(); base = p.load_artifact(self.artifact)[0][2]; p.publish(self.artifact, self.destination)
        original = {x.name: x.read_bytes() for x in self.destination.iterdir()}
        # A second game's valid update must not be partially published before a later conflict.
        other = copy.deepcopy(base); other['game']['appId'] = 730
        for index, change in enumerate((lambda x: x['game'].update(name='changed metadata'),
                lambda x: x['reviews'][0].update(labels=[FakePredictor.labels[0]]),
                lambda x: x['reviews'][0].update(playtimeTotalMinutes=999))):
            with self.subTest(change=index):
                conflict = copy.deepcopy(base); change(conflict)
                conflict['generatedAt'] = e.instant(self.now + timedelta(hours=1))
                incoming = self.artifact_from('content-conflict-' + str(index), [other, conflict])
                with self.assertRaisesRegex(ValueError, 'SAME_OBSERVATION_CONTENT_CONFLICT'):
                    p.publish(incoming, self.destination)
                self.assertEqual(original, {x.name: x.read_bytes() for x in self.destination.iterdir()})

    def test_same_payload_new_uuid_and_generation_is_archived_without_promoting(self):
        self.export(); base = p.load_artifact(self.artifact)[0][2]; p.publish(self.artifact, self.destination)
        current = (self.destination / 'current.json').read_bytes()
        base['generatedAt'] = e.instant(self.now + timedelta(hours=1))
        duplicate = self.artifact_from('equivalent-generation', [base])
        result = p.publish(duplicate, self.destination)
        self.assertEqual((result['status'], result['equivalentSnapshots'], result['promotedSnapshots']), ('ARCHIVED', 1, 0))
        self.assertEqual(current, (self.destination / 'current.json').read_bytes())
        self.assertEqual(p.publish(duplicate, self.destination)['status'], 'UNCHANGED')

    def test_stale_game_does_not_block_another_games_new_snapshot(self):
        self.export(); old = p.load_artifact(self.artifact)[0][2]
        self.now += timedelta(hours=1); self.artifact = self.root / 'current-newer'; self.export()
        latest = p.load_artifact(self.artifact)[0][2]; p.publish(self.artifact, self.destination)
        other = copy.deepcopy(latest); other['game']['appId'] = 730
        incoming = self.artifact_from('mixed-age-games', [old, other])
        result = p.publish(incoming, self.destination)
        self.assertEqual((result['status'], result['staleSnapshots'], result['promotedSnapshots']), ('PUBLISHED', 1, 1))
        index = p._parse((self.destination / 'current.json').read_bytes())['games']
        self.assertEqual(index['570'], latest['snapshotId'])
        self.assertEqual(set(index), {'570', '730'})
        self.assertEqual(p.publish(incoming, self.destination)['status'], 'UNCHANGED')

    def test_existing_index_does_not_self_approve_changed_label_schema_hash(self):
        self.export(); p.publish(self.artifact, self.destination)
        index = p._parse((self.destination / 'current.json').read_bytes()); sid = index['games']['570']
        path = self.destination / (sid + '.json'); value = p._parse(path.read_bytes())
        value['model']['labelSchemaSha256'] = 'b' * 64
        raw = (p.canonical(value) + '\n').encode(); path.write_bytes(raw)
        (self.destination / (sid + '.sha256')).write_text(p.digest(raw) + '\n')
        with self.assertRaisesRegex(ValueError, 'SCHEMA'):
            p.publish(self.artifact, self.destination)

    def test_fake_collection_uses_created_window_and_actual_later_collection_time(self):
        old = copy.deepcopy(self.item); old['recommendationid'] = '123455'
        old['timestamp_created'] = int((self.now - timedelta(days=31)).timestamp())
        self.item['timestamp_updated'] = int((self.now + timedelta(seconds=1)).timestamp())
        def transport(url, timeout):
            if '/api/appdetails?' in url:
                return self.http(url, timeout)
            return {'success': 1, 'reviews': [old, copy.deepcopy(self.item)], 'cursor': 'next'}
        reader = self.reader(transport); reader.utc_clock = lambda: self.now + timedelta(seconds=2)
        e.export(FakePredictor(), self.artifact, app_ids=[570], reader=reader, per_game_limit=1, now=self.now,
                 clock=lambda: self.now + timedelta(seconds=2))
        value = p.load_artifact(self.artifact)[0][2]
        self.assertEqual(len(value['reviews']), 1)
        self.assertEqual(value['reviews'][0]['reviewId'], '123456')
        self.assertEqual(value['window']['to'], e.instant(self.now))
        self.assertEqual(value['source']['collectedAt'], e.instant(self.now + timedelta(seconds=2)))

    def test_unavailable_official_genres_remain_empty(self):
        def transport(url, timeout):
            value = self.http(url, timeout)
            if '/api/appdetails?' in url:
                value['570']['data']['genres'] = None
            return value
        e.export(FakePredictor(), self.artifact, app_ids=[570], reader=self.reader(transport),
                 per_game_limit=1, now=self.now, clock=lambda: self.now)
        self.assertEqual(p.load_artifact(self.artifact)[0][2]['game']['genres'], [])

    def test_symlink_unsafe_manifest_and_reused_uuid_changed_bytes_rejected(self):
        self.export(); p.publish(self.artifact, self.destination)
        self.rewrite_snapshot(lambda x: x['game'].update(name='changed with same UUID'))
        with self.assertRaisesRegex(ValueError, 'IMMUTABLE_SNAPSHOT_COLLISION'):
            p.publish(self.artifact, self.destination)
        path = self.root / 'symlink'; path.symlink_to(self.artifact, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'SYMLINK'):
            p.load_artifact(path)

    def test_original_r3_full_is_explicitly_unsupported(self):
        model_run = self.root / 'original-full'; model_run.mkdir()
        config = {'schema': 'review-r3-local-run-v3'}
        (model_run / 'run.json').write_text(e.canonical(config) + '\n')
        (model_run / 'RUN_SHA256.json').write_text(e.canonical({'run_json_sha256': e.file_hash(model_run / 'run.json')}) + '\n')
        with self.assertRaisesRegex(ValueError, 'ORIGINAL_FULL_UNSUPPORTED'):
            e.SavedPair(model_run, self.root, device='cpu')

    def test_flat_two_script_delivery_does_not_mistake_parent_for_repository(self):
        folder = self.root / 'operator-tools'; folder.mkdir()
        for name in ('export_review_insights.py', 'publish_review_insights.py'):
            shutil.copyfile(HERE / name, folder / name)
        spec = importlib.util.spec_from_file_location('flat_export_test', folder / 'export_review_insights.py')
        flat = importlib.util.module_from_spec(spec); spec.loader.exec_module(flat)
        artifact = self.root / 'flat-export'
        flat.export(FakePredictor(), artifact, app_ids=[570], reader=self.reader(), per_game_limit=1, now=self.now,
                    clock=lambda: self.now)
        publisher = flat._publisher()
        result = publisher.publish(artifact, self.root / 'flat-published', taxonomy=HERE.parent / 'ml/reviews/taxonomy.json')
        self.assertEqual(result['status'], 'PUBLISHED')


@unittest.skipUnless(MODEL_CODE.is_dir() and importlib.util.find_spec('torch') and importlib.util.find_spec('transformers'),
                     'Install the documented model validation environment for the real tiny CPU loader test')
class TinySavedPairTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import torch
        from transformers import ElectraConfig, ElectraModel, ElectraTokenizerFast
        from safetensors.torch import save_file
        cls.tmp = tempfile.TemporaryDirectory(); cls.root = Path(cls.tmp.name); cls.model_run = cls.root / 'synthetic-v1'
        torch.set_num_threads(1); sys.path.insert(0, str(MODEL_CODE))
        from ml.reviews.common import file_hash, seal, write
        cls.common = sys.modules['ml.reviews.common']
        spec = importlib.util.spec_from_file_location('tiny_export_existing_pair', MODEL_CODE / 'tools/review_label_pair_model.py')
        pair = importlib.util.module_from_spec(spec); spec.loader.exec_module(pair)
        base = cls.root / 'base'; base.mkdir(); vocabulary = ['[PAD]', '[UNK]', '[CLS]', '[SEP]', '[MASK]', '음악', '좋다']
        (base / 'vocab.txt').write_text('\n'.join(vocabulary) + '\n')
        ElectraTokenizerFast(vocab_file=str(base / 'vocab.txt')).save_pretrained(base)
        config = ElectraConfig(vocab_size=len(vocabulary), embedding_size=8, hidden_size=8,
            intermediate_size=16, num_hidden_layers=1, num_attention_heads=2, max_position_embeddings=512)
        torch.manual_seed(7); ElectraModel(config).save_pretrained(base, safe_serialization=True)
        labels = p.taxonomy_labels(); tax = json.loads((MODEL_CODE / 'ml/reviews/taxonomy.json').read_text())
        model = cls.model_run / 'model'; model.mkdir(parents=True); network = pair.PairClassifier(base)
        save_file(network.state_dict(), str(model / 'model.safetensors'))
        network.encoder.config.save_pretrained(model / 'encoder_config')
        tokenizer = ElectraTokenizerFast.from_pretrained(base, local_files_only=True); tokenizer.save_pretrained(model / 'tokenizer')
        write(model / 'descriptions.json', pair.build_descriptions(tax, labels))
        files = [*sorted((MODEL_CODE / 'ml/reviews').rglob('*.py')), *sorted((MODEL_CODE / 'ml/reviews/labeling').glob('*.json')),
                 MODEL_CODE / 'ml/reviews/taxonomy.json', MODEL_CODE / 'tools/run_review_r3.py']
        identity = {'review_code_sha256': e.digest(e.canonical({str(path.relative_to(MODEL_CODE)): file_hash(path) for path in files})),
                    'new_tool_files': {'review_label_pair_model.py': file_hash(MODEL_CODE / 'tools/review_label_pair_model.py')}}
        settings = {'max_tokens': 512, 'overlap': 64}
        run = {'schema': 'review-label-description-pair-run-v1', 'code': str(MODEL_CODE),
               'code_identity': identity, 'settings': settings, 'identities': {'dataset_sha256': 'c' * 64}}
        write(cls.model_run / 'run.json', run); write(cls.model_run / 'RUN_SHA256.json', {'run_json_sha256': file_hash(cls.model_run / 'run.json')})
        meta = {'synthetic': True, 'labels': labels, 'label_schema_sha256': e.digest(e.canonical(labels)),
                'label_to_id_sha256': e.digest(e.canonical({label: i for i, label in enumerate(labels)})), 'taxonomy': tax}
        report = {'schema': 'review-label-description-pair-model-v1', 'dataset': meta, 'dataset_sha256': 'c' * 64,
            'run_sha256': file_hash(cls.model_run / 'run.json'), 'code_identity': identity, 'settings': settings,
            'test_used_for_selection': False, 'final_test_opened': False, 'threshold': .5, 'constants': [None] * 146}
        write(model / 'report.json', report); seal(model, {'synthetic': True})
        # Deliberately invalid files prove that loading does not verify the gold tree.
        for name in ('train.jsonl', 'validation.jsonl', 'test.jsonl', 'source-inventory.jsonl'):
            (cls.model_run / name).write_bytes(b'MUST NEVER OPEN')

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_actual_tiny_cpu_strict_load_inference_export_publish_without_gold_or_network(self):
        old = Path.open; opened = []
        def guard(path, *args, **kwargs):
            if path.name in e.FORBIDDEN:
                raise AssertionError('NO_TRAIN_GOLD_OR_TEST_READ')
            opened.append(path.name); return old(path, *args, **kwargs)
        with patch.object(socket.socket, 'connect', side_effect=AssertionError('NETWORK_FORBIDDEN')), patch.object(Path, 'open', guard):
            predictor = e.SavedPair(self.model_run, MODEL_CODE / 'tools', device='cpu', allow_synthetic=True)
            result = predictor.predict(['음악 좋다'])
            self.assertEqual(len(result), 1); self.assertTrue(set(result[0]) <= set(predictor.labels))
            at = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
            source = self.root / 'source.jsonl'
            row = {'appId': 570, 'gameName': '합성 CPU 추론 게임', 'genres': [], 'language': 'korean',
                'reviewId': '321', 'text': '음악 좋다', 'createdAt': e.instant(at - timedelta(days=1)),
                'updatedAt': e.instant(at - timedelta(hours=1)), 'votedUp': True,
                'playtimeAtReviewMinutes': None, 'playtimeTotalMinutes': 120, 'collectedAt': e.instant(at)}
            source.write_text(e.canonical(row) + '\n')
            artifact = self.root / 'tiny-artifact'; destination = self.root / 'tiny-published'
            exported = e.export(predictor, artifact, input_jsonl=source, clock=lambda: at)
            self.assertEqual(exported['reviews'], 1)
            self.assertEqual(p.publish(artifact, destination)['status'], 'PUBLISHED')
            with self.assertRaisesRegex(ValueError, 'MODEL_REPORT_SCHEMA'):
                e.SavedPair(self.model_run, MODEL_CODE / 'tools', device='cpu')
        self.assertIn('report.json', opened); self.assertNotIn('test.jsonl', opened)

    def test_v2_and_cap5_saved_report_families_use_existing_pair_loader(self):
        from ml.reviews.common import seal, write
        for index, (run_schema, model_schema) in enumerate(list(e.FAMILIES.items())[1:]):
            clone = self.root / ('saved-family-' + str(index)); shutil.copytree(self.model_run, clone)
            config = e.read(clone / 'run.json'); config['schema'] = run_schema
            config['code_identity'] = {'source_dependencies': config['code_identity']}
            write(clone / 'run.json', config)
            write(clone / 'RUN_SHA256.json', {'run_json_sha256': e.file_hash(clone / 'run.json')})
            report = e.read(clone / 'model/report.json')
            report.update(schema=model_schema, code_identity=config['code_identity'], run_sha256=e.file_hash(clone / 'run.json'))
            write(clone / 'model/report.json', report); seal(clone / 'model', {'synthetic': True})
            with patch.object(socket.socket, 'connect', side_effect=AssertionError('NETWORK_FORBIDDEN')):
                predictor = e.SavedPair(clone, MODEL_CODE / 'tools', device='cpu', allow_synthetic=True)
                self.assertEqual(len(predictor.predict(['음악 좋다'])), 1)


if __name__ == '__main__':
    unittest.main()
