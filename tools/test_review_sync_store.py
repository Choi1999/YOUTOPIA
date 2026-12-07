"""Synthetic exact-byte sync contracts; --integration uses only the owned PG16 fixture."""
import base64
from collections import Counter
import copy
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import tempfile
import unittest
import uuid

import review_db_pipeline as pipeline
import review_sync_store as sync
import test_review_db_pipeline as fixtures

INTEGRATION = '--integration' in sys.argv


def make_job(root, ident=None):
    root.mkdir()
    saved = fixtures.saved_fixture(root)
    if ident is not None:
        saved['jobId'] = ident
        for row in saved['rows']:
            row['jobId'] = ident
    saved['model']['settings'].update(workerSha256='a' * 64,
        runtimeCodeSha256={'synthetic-runtime.py': 'b' * 64})
    saved['model']['settingsSha256'] = pipeline.digest(pipeline.canonical(saved['model']['settings']))
    saved['modelKey'] = pipeline.validate_model(saved['model'])
    payload = ''.join(pipeline.canonical(row) + '\n' for row in saved['rows']).encode('utf-8')
    saved['inputSha256'] = pipeline.digest(payload)
    folder = root / 'job'; folder.mkdir()
    (folder / 'inputs.jsonl').write_bytes(payload)
    manifest = {'schema': sync.worker.JOB_SCHEMA, 'jobId': saved['jobId'],
        'modelKey': saved['modelKey'], 'model': saved['model'], 'preparedAt': saved['preparedAt'],
        'window': saved['window'], 'appIds': [570], 'count': len(saved['rows']),
        'files': {'inputs.jsonl': {'sha256': pipeline.digest(payload), 'bytes': len(payload),
                                 'rows': len(saved['rows'])}}}
    (folder / 'manifest.json').write_text(pipeline.canonical(manifest) + '\n', encoding='utf-8')
    (folder / 'READY.json').write_text(pipeline.canonical({'schema': sync.worker.JOB_SCHEMA,
        'manifestSha256': pipeline.file_hash(folder / 'manifest.json')}) + '\n')
    # Real main export jobs also contain local SQL/audit files. They must not cross the channel.
    (folder / 'prepare-job.sql').write_text('-- synthetic local-only audit\n')
    return saved, sync.pack_folder(folder, 'JOB'), folder


def make_result(root, saved, row_changes=None):
    rows = [fixtures.result_row(row, saved['model']) for row in saved['rows']]
    if row_changes:
        rows[0].update(row_changes)
    fixtures.result_packet(root, saved, rows)
    report = {'schema': 'youtopia.review-analysis.worker-report.v1',
        'jobId': saved['jobId'], 'modelKey': saved['modelKey'],
        'counts': dict(Counter(row['status'] for row in rows)), 'seconds': 1.25,
        'workerSha256': saved['model']['settings']['workerSha256'],
        'runtimeCodeSha256': saved['model']['settings']['runtimeCodeSha256'],
        'mockedRuntime': False, 'modelInferenceExecuted': bool(rows),
        'trainingExecuted': False, 'apiRequests': 0, 'metadataInModelInput': False}
    (root / 'worker-report.json').write_text(pipeline.canonical(report) + '\n')
    (root / 'CLAIM.json').write_text(pipeline.canonical({'schema': sync.worker.RESULT_SCHEMA,
        'jobId': saved['jobId'], 'modelKey': saved['modelKey'], 'inputSha256': saved['inputSha256'],
        'workerSha256': saved['model']['settings']['workerSha256'], 'startedAt': saved['preparedAt']}) + '\n')
    return sync.pack_folder(root, 'RESULTS')


def replace_member(packet, name, raw):
    packet['files'][name] = {'sha256': pipeline.digest(raw), 'bytes': len(raw),
                             'base64': base64.b64encode(raw).decode('ascii')}


class SyncPacketContracts(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.saved, self.packet, self.folder = make_job(self.root / 'fixture')

    def test_roundtrip_keeps_exact_unicode_bytes_and_ignores_main_sql(self):
        self.assertEqual(set(self.packet['files']), sync.MEMBERS['JOB'])
        output = sync.unpack_packet(self.packet, self.root / 'unpacked')
        for name in sync.MEMBERS['JOB']:
            self.assertEqual((output / name).read_bytes(), (self.folder / name).read_bytes())
            self.assertEqual((output / name).stat().st_mode & 0o777, 0o600)
        self.assertEqual(output.stat().st_mode & 0o777, 0o700)
        self.assertEqual(sync.pack_folder(output, 'JOB'), self.packet)
        with self.assertRaises(ValueError): sync.unpack_packet(self.packet, output)

    def test_paths_symlinks_unknown_members_and_unbounded_sizes_are_rejected(self):
        broken = copy.deepcopy(self.packet); broken['files']['../secret'] = broken['files']['READY.json']
        with self.assertRaisesRegex(ValueError, 'EXACT_PACKET_MEMBERS'): sync.validate_packet(broken)
        broken = copy.deepcopy(self.packet); broken['files']['inputs.jsonl']['bytes'] = sync.MAX_BYTES + 1
        with self.assertRaisesRegex(ValueError, 'BOUNDED_MEMBER'): sync.validate_packet(broken)
        broken = copy.deepcopy(self.packet); broken['files']['READY.json']['bytes'] = True
        with self.assertRaisesRegex(ValueError, 'BOUNDED_MEMBER'): sync.validate_packet(broken)
        (self.folder / 'READY.json').unlink(); (self.folder / 'READY.json').symlink_to(self.folder / 'manifest.json')
        with self.assertRaises(ValueError): sync.pack_folder(self.folder, 'JOB')

    def test_content_hash_and_base64_cannot_be_changed_under_same_record(self):
        for name, value in (('sha256', '0' * 64), ('base64', '!'), ('bytes', 0)):
            packet = copy.deepcopy(self.packet); packet['files']['inputs.jsonl'][name] = value
            with self.assertRaises(ValueError): sync.validate_packet(packet)
        packet = copy.deepcopy(self.packet); packet['extra'] = 'untrusted'
        with self.assertRaisesRegex(ValueError, 'EXACT_PACKET'): sync.validate_packet(packet)

    def test_full_source_contract_is_checked_before_any_database_access(self):
        packet = copy.deepcopy(self.packet)
        raw = base64.b64decode(packet['files']['inputs.jsonl']['base64'])
        row = pipeline.parse(raw); row['text'] = '다른 합성 리뷰'
        payload = (pipeline.canonical(row) + '\n').encode('utf-8')
        replace_member(packet, 'inputs.jsonl', payload)
        manifest = pipeline.parse(base64.b64decode(packet['files']['manifest.json']['base64']))
        manifest['files']['inputs.jsonl'].update(sha256=pipeline.digest(payload), bytes=len(payload))
        manifest_bytes = (pipeline.canonical(manifest) + '\n').encode('utf-8')
        replace_member(packet, 'manifest.json', manifest_bytes)
        ready = {'schema': sync.worker.JOB_SCHEMA, 'manifestSha256': pipeline.digest(manifest_bytes)}
        replace_member(packet, 'READY.json', (pipeline.canonical(ready) + '\n').encode('utf-8'))
        calls = []; store = sync.SyncStore(lambda sql: calls.append(sql))
        with self.assertRaisesRegex(ValueError, 'SOURCE_CONTRACT_INVALID'): store.put_job(packet)
        self.assertEqual(calls, [])

    def test_paired_result_rejects_other_revision_and_other_job(self):
        result = make_result(self.root / 'result', self.saved)
        sync._validate_result(self.packet, result)
        wrong_revision = make_result(self.root / 'wrong-revision', self.saved, {'revisionSha256': '0' * 64})
        with self.assertRaisesRegex(ValueError, 'RESULT_SOURCE_CONTRACT'): sync._validate_result(self.packet, wrong_revision)
        saved, job, _ = make_job(self.root / 'other', str(uuid.uuid4()))
        other_result = make_result(self.root / 'other-result', saved)
        with self.assertRaisesRegex(ValueError, 'RESULT_JOB_CHANGED'): sync._validate_result(self.packet, other_result)

    def test_worker_report_requires_local_real_execution_and_exact_profile(self):
        packet = make_result(self.root / 'result', self.saved)
        for changes in ({'mockedRuntime': True}, {'apiRequests': 1}, {'metadataInModelInput': True},
                        {'counts': {'ANALYZED': 5}}, {'workerSha256': 'c' * 64}):
            broken = copy.deepcopy(packet)
            report = pipeline.parse(base64.b64decode(broken['files']['worker-report.json']['base64']))
            report.update(changes)
            replace_member(broken, 'worker-report.json', (pipeline.canonical(report) + '\n').encode('utf-8'))
            with self.assertRaises(ValueError): sync.validate_packet(broken)

    def test_executor_errors_are_redacted_and_identifiers_are_narrow(self):
        def fail(_): raise RuntimeError('private review and password=synthetic-secret')
        store = sync.SyncStore(fail)
        with self.assertRaisesRegex(ValueError, '^SYNC_DATABASE_OPERATION_FAILED$'): store.status(self.saved['jobId'])
        for ident in ('../escape', '12345678-1234-1234-1234-123456789ABC'):
            with self.assertRaises(ValueError): store.status(ident)
        with self.assertRaises(ValueError): sync.schema_sql('postgres; DROP DATABASE youtopia')
        sql = sync.schema_sql()
        self.assertIn('GRANT INSERT(job_id,model_key,packet_sha256,packet_text)', sql)
        self.assertNotIn('GRANT UPDATE', sql); self.assertNotIn('GRANT DELETE', sql)
        self.assertNotIn('CREATE ROLE', sql); self.assertNotIn('PASSWORD', sql)


@unittest.skipUnless(INTEGRATION, 'Use --integration for the owned disposable PG16')
class OwnedPostgresSync(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import test_services
        cls.services = test_services; cls.state = test_services.load_state()
        cls.argv = test_services.DOCKER + ['exec', '-i', cls.state['postgres'], 'psql', '-X', '-qAt', '-w',
            '-U', 'postgres', '-d', 'youtopia_test', '-v', 'ON_ERROR_STOP=1']
        if not cls.state['postgres'].startswith('youtopia-test-pg-') or 'youtopia-postgres' in cls.argv:
            raise AssertionError('SYNTHETIC_TEST_CONTAINER_REQUIRED')

    def execute(self, sql):
        result = self.services.run(self.argv, input=sql, timeout=60, check=False)
        if result.returncode: raise ValueError('SYNTHETIC_SYNC_PG_FAILED')
        return result.stdout

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.execute('DROP SCHEMA IF EXISTS review_sync CASCADE;')
        self.addCleanup(self.execute, 'DROP ROLE IF EXISTS ytp_synthetic_sync;')
        self.addCleanup(self.execute, 'DROP SCHEMA IF EXISTS review_sync CASCADE;')
        self.execute("DO $$ BEGIN IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='ytp_synthetic_sync')"
                     " THEN CREATE ROLE ytp_synthetic_sync NOLOGIN; END IF; END $$;")
        self.execute(sync.schema_sql('ytp_synthetic_sync'))
        self.store = sync.SyncStore(self.execute)
        self.saved, self.packet, _ = make_job(self.root / 'fixture')
        self.store.register_model(self.saved['model'])

    def test_immutable_resends_atomic_claim_and_claimed_result_publication(self):
        self.assertIsNone(self.store.status(self.saved['jobId']))
        self.assertIsNone(self.store.get_job(self.saved['jobId']))
        peer = sync.SyncStore(lambda sql: self.execute('SET ROLE ytp_synthetic_sync;\n' + sql))
        self.assertEqual(peer.get_model(self.saved['modelKey']), self.saved['model'])
        first = peer.put_job(self.packet)
        self.assertEqual(first['state'], 'PENDING'); self.assertFalse(first['hasResult'])
        self.assertEqual(peer.put_job(self.packet), first)
        self.assertEqual(peer.get_job(self.saved['jobId']), self.packet)
        claimed = self.store.claim_next(self.saved['modelKey'])
        self.assertEqual(claimed['packet'], self.packet)
        self.assertIsNone(self.store.claim_next(self.saved['modelKey']))
        packet = make_result(self.root / 'result', self.saved)
        with self.assertRaises(ValueError): self.store.complete_job(self.saved['jobId'], str(uuid.uuid4()), packet)
        self.assertEqual(self.store.status(self.saved['jobId'])['state'], 'RUNNING')
        completed = self.store.complete_job(self.saved['jobId'], claimed['claimId'], packet)
        self.assertEqual(completed['state'], 'COMPLETE'); self.assertTrue(completed['hasResult'])
        self.assertEqual(self.store.complete_job(self.saved['jobId'], claimed['claimId'], packet), completed)
        self.assertEqual(peer.get_result(self.saved['jobId']), packet)
        self.assertEqual(peer.put_job(self.packet)['state'], 'COMPLETE')
        other = make_result(self.root / 'different-result', self.saved,
                            {'labels': [], 'parentLabels': [], 'status': 'NO_ASPECT_PREDICTED'})
        with self.assertRaises(ValueError): self.store.complete_job(self.saved['jobId'], claimed['claimId'], other)
        self.assertEqual(peer.get_result(self.saved['jobId']), packet)
        changed = copy.deepcopy(self.packet)
        raw = base64.b64decode(changed['files']['manifest.json']['base64'])
        replace_member(changed, 'manifest.json', raw + b' ')
        ready = {'schema': sync.worker.JOB_SCHEMA, 'manifestSha256': pipeline.digest(raw + b' ')}
        replace_member(changed, 'READY.json', (pipeline.canonical(ready) + '\n').encode('utf-8'))
        with self.assertRaises(ValueError): peer.put_job(changed)
        self.assertEqual(self.store.get_job(self.saved['jobId']), self.packet)

    def test_failed_claim_never_becomes_complete_or_gets_automatically_reclaimed(self):
        self.store.put_job(self.packet); claimed = self.store.claim_next(self.saved['modelKey'])
        failed = self.store.fail_job(self.saved['jobId'], claimed['claimId'], 'GPU_RUNTIME_FAILED')
        self.assertEqual(failed['state'], 'FAILED'); self.assertFalse(failed['hasResult'])
        self.assertEqual(self.store.fail_job(self.saved['jobId'], claimed['claimId'], 'GPU_RUNTIME_FAILED'), failed)
        self.assertIsNone(self.store.claim_next(self.saved['modelKey']))
        self.assertIsNone(self.store.get_result(self.saved['jobId']))
        with self.assertRaises(ValueError): self.store.fail_job(self.saved['jobId'], claimed['claimId'], 'OTHER_FAILURE')
        packet = make_result(self.root / 'result', self.saved)
        with self.assertRaises(ValueError): self.store.complete_job(self.saved['jobId'], claimed['claimId'], packet)

    def test_transport_role_cannot_register_claim_update_delete_or_insert_results(self):
        peer = sync.SyncStore(lambda sql: self.execute('SET ROLE ytp_synthetic_sync;\n' + sql))
        peer.put_job(self.packet)
        with self.assertRaises(ValueError): peer.register_model(self.saved['model'])
        with self.assertRaises(ValueError): peer.claim_next(self.saved['modelKey'])
        for sql in ("UPDATE review_sync.job SET state='RUNNING'", 'DELETE FROM review_sync.job',
                    'INSERT INTO review_sync.result(job_id,packet_sha256,packet_text) SELECT job_id,packet_sha256,packet_text FROM review_sync.job'):
            result = self.services.run(self.argv, input='SET ROLE ytp_synthetic_sync;\n' + sql,
                                       timeout=10, check=False)
            self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.store.status(self.saved['jobId'])['state'], 'PENDING')

    def test_cross_job_result_is_rejected_before_any_result_is_saved(self):
        self.store.put_job(self.packet); claimed = self.store.claim_next(self.saved['modelKey'])
        saved, packet, _ = make_job(self.root / 'other', str(uuid.uuid4()))
        self.store.put_job(packet)
        cross = make_result(self.root / 'result', saved)
        with self.assertRaisesRegex(ValueError, 'RESULT_JOB_CHANGED'):
            self.store.complete_job(self.saved['jobId'], claimed['claimId'], cross)
        self.assertEqual(self.store.status(self.saved['jobId'])['state'], 'RUNNING')
        self.assertIsNone(self.store.get_result(self.saved['jobId']))
        second = self.store.claim_next(self.saved['modelKey'])
        self.assertEqual(second['jobId'], saved['jobId'])
        self.assertNotEqual(second['claimId'], claimed['claimId'])

    def test_concurrent_claimers_never_share_a_job(self):
        self.store.put_job(self.packet)
        saved, packet, _ = make_job(self.root / 'other', str(uuid.uuid4()))
        self.store.put_job(packet)
        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(lambda _: self.store.claim_next(self.saved['modelKey']), range(2)))
        self.assertEqual({claim['jobId'] for claim in claims}, {self.saved['jobId'], saved['jobId']})
        self.assertEqual(len({claim['claimId'] for claim in claims}), 2)
        self.assertIsNone(self.store.claim_next(self.saved['modelKey']))


if __name__ == '__main__':
    if INTEGRATION: sys.argv.remove('--integration')
    unittest.main(verbosity=2)
