"""Synthetic main/GPU database bridge; --integration uses two owned temporary PG databases.

Protocol worker outputs below are invented fixtures. No model, external SSH, paid API,
production DB, or real review is used by these tests.
"""
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
import uuid

import review_db_pipeline as pipeline
import review_sync_gateway as gateway
import review_sync_main as main
import review_sync_store as storage
import test_review_db_pipeline as fixtures
import test_review_sync_store as packets

INTEGRATION = '--integration' in sys.argv


def model():
    spec = fixtures.model()
    spec['settings'].update(workerSha256='a' * 64,
                            runtimeCodeSha256={'synthetic-runtime.py': 'b' * 64})
    spec['settingsSha256'] = pipeline.digest(pipeline.canonical(spec['settings']))
    return spec


def transport_config(key):
    return {'expectedModelKey': key, 'host': '10.50.1.7', 'port': 22,
            'user': 'ytp_review_sync', 'identityFile': '/synthetic/private-key',
            'knownHostsFile': '/synthetic/known-hosts'}


class GatewayRunner:
    """Run the real data protocol handler locally; never execute SSH."""
    def __init__(self, key, store):
        self.key, self.store = key, store
        self.operations = []; self.drop_after_put = False

    def __call__(self, args, **kwargs):
        request = pipeline.parse(kwargs['input'])
        self.operations.append(request['operation'])
        try:
            result = gateway.handle_request(request, {'expectedModelKey': self.key}, self.store)
            response = {'schema': gateway.RESPONSE_SCHEMA, 'ok': True, 'result': result}
            code = 0
        except Exception as error:
            response = {'schema': gateway.RESPONSE_SCHEMA, 'ok': False,
                        'errorCode': gateway.safe_code(error)}
            code = 2
        if self.drop_after_put and request['operation'] == 'PUT_JOB':
            self.drop_after_put = False
            raise subprocess.TimeoutExpired('/synthetic/ssh', 120)
        return SimpleNamespace(returncode=code, stdout=pipeline.canonical(response), stderr='')


class MainSyncContracts(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_transport_pins_host_key_and_uses_no_shell_or_inherited_credentials(self):
        calls = []
        def run(args, **kwargs):
            calls.append((args, kwargs))
            return SimpleNamespace(returncode=0, stdout=pipeline.canonical({
                'schema': gateway.RESPONSE_SCHEMA, 'ok': True, 'result': None}), stderr='')
        remote = main.RemoteStore(transport_config('1' * 64), run)
        self.assertIsNone(remote.call('MODEL'))
        args, kwargs = calls[0]
        self.assertEqual(args[0], '/usr/bin/ssh'); self.assertNotIn('shell', kwargs)
        for value in ('StrictHostKeyChecking=yes', 'ClearAllForwardings=yes',
                      'BatchMode=yes', 'IdentitiesOnly=yes', 'PasswordAuthentication=no'):
            self.assertIn(value, args)
        self.assertEqual(kwargs['env'], {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'})
        self.assertEqual(args[-2:], ['ytp_review_sync@10.50.1.7', 'review-sync'])

    def test_network_failure_is_retryable_and_does_not_expose_provider_stderr(self):
        def timeout(*_, **__): raise subprocess.TimeoutExpired('synthetic-secret-command', 1)
        remote = main.RemoteStore(transport_config('1' * 64), timeout)
        with self.assertRaisesRegex(RuntimeError, '^SYNC_TRANSPORT_UNAVAILABLE$'):
            remote.call('MODEL')
        for output in ('', 'invalid synthetic private data'):
            remote = main.RemoteStore(transport_config('1' * 64), lambda *a, **k:
                SimpleNamespace(returncode=255, stdout=output, stderr='private credential data'))
            with self.assertRaisesRegex(RuntimeError, '^SYNC_TRANSPORT_UNAVAILABLE$'):
                remote.call('MODEL')

    def test_different_model_is_refused_before_main_database_registration(self):
        calls = []
        remote = SimpleNamespace(call=lambda *_args, **_kwargs: model())
        with self.assertRaisesRegex(ValueError, 'SELECTED_MODEL'):
            main.submit(remote, '0' * 64, [570], '2026-11-01T00:00:00Z', '2026-11-25T00:00:00Z',
                        self.root / 'job', lambda sql: calls.append(sql))
        self.assertEqual(calls, []); self.assertFalse((self.root / 'job').exists())

    def test_put_receipt_must_identify_the_same_job_and_model(self):
        saved, packet, folder = packets.make_job(self.root / 'fixture')
        responses = [None, {}, {'jobId': str(uuid.uuid4()), 'modelKey': saved['modelKey'],
                    'state': 'PENDING', 'hasResult': False},
                    {'jobId': saved['jobId'], 'modelKey': '0' * 64, 'state': 'PENDING', 'hasResult': False}]
        for response in responses:
            remote = SimpleNamespace(call=lambda *_args, value=response, **_kwargs: value)
            with self.assertRaises(ValueError): main.send_job(remote, saved['modelKey'], folder)

    def test_partial_local_receipt_requires_review_without_contacting_gpu(self):
        saved, packet, folder = packets.make_job(self.root / 'fixture')
        jobs = self.root / 'registered'; jobs.mkdir()
        folder.rename(jobs / 'case')
        receipts = self.root / 'receipts'; receipts.mkdir()
        (receipts / saved['jobId']).mkdir()
        (receipts / saved['jobId'] / 'partial-import.txt').write_text('synthetic interrupted local state')
        calls = []
        remote = SimpleNamespace(call=lambda *args, **kwargs: calls.append(args))
        catalog = {'schema': 'youtopia.review-game-catalog.v1', 'games': []}
        events = main.watch_once(remote, saved['modelKey'], jobs, receipts, catalog)
        self.assertEqual(events, [{'status': 'SYNC_REVIEW_REQUIRED', 'jobId': saved['jobId']}])
        self.assertTrue((receipts / (saved['jobId'] + '.failed.json')).is_file())
        self.assertEqual(main.watch_once(remote, saved['modelKey'], jobs, receipts, catalog), [])
        self.assertEqual(calls, [])

    def test_bad_sealed_job_is_isolated_and_reported_once_while_healthy_job_continues(self):
        saved, packet, folder = packets.make_job(self.root / 'fixture')
        jobs = self.root / 'registered'; jobs.mkdir()
        folder.rename(jobs / 'z-healthy')
        broken = jobs / 'a-broken'; broken.mkdir()
        (broken / 'READY.json').write_text('{}\n')
        (broken / 'manifest.json').write_text('{"schema":"synthetic-invalid-job"}\n')
        receipts = self.root / 'receipts'; receipts.mkdir()
        calls = []
        def call(operation, **fields):
            calls.append(operation)
            if operation == 'PUT_JOB':
                self.assertEqual(fields['packet'], packet)
            elif operation == 'STATUS':
                self.assertEqual(fields['jobId'], saved['jobId'])
            else:
                self.fail('Unexpected operation for a pending synthetic job')
            return {'jobId': saved['jobId'], 'modelKey': saved['modelKey'],
                    'state': 'PENDING', 'errorCode': None, 'hasResult': False}
        remote = SimpleNamespace(call=call)
        catalog = {'schema': 'youtopia.review-game-catalog.v1', 'games': []}
        events = main.watch_once(remote, saved['modelKey'], jobs, receipts, catalog)
        self.assertEqual([event['status'] for event in events],
                         ['SYNC_REVIEW_REQUIRED', 'WAITING_FOR_GPU_RESULTS'])
        reference = pipeline.digest(str(broken.absolute()))
        self.assertEqual(events[0]['jobRef'], reference)
        marker = receipts / ('input-' + reference + '.failed.json')
        self.assertTrue(marker.is_file()); original_marker = marker.read_bytes()
        self.assertEqual(calls, ['PUT_JOB', 'STATUS'])
        calls.clear()
        repeated = main.watch_once(remote, saved['modelKey'], jobs, receipts, catalog)
        self.assertEqual(repeated, [{'status': 'WAITING_FOR_GPU_RESULTS',
                                   'jobId': saved['jobId'], 'gpuState': 'PENDING'}])
        self.assertEqual(marker.read_bytes(), original_marker)
        self.assertEqual(calls, ['PUT_JOB', 'STATUS'])

    def test_watch_lock_rejects_second_watcher_and_releases_on_return_and_exception(self):
        receipts = self.root / 'receipts'; receipts.mkdir()
        with main.watch_lock(receipts):
            with self.assertRaisesRegex(ValueError, '^SYNC_MAIN_WATCH_ALREADY_RUNNING$'):
                with main.watch_lock(receipts):
                    self.fail('A second watcher acquired an occupied lock')
        with main.watch_lock(receipts):
            self.assertEqual((receipts / '.watch.lock').stat().st_mode & 0o777, 0o600)
        with self.assertRaisesRegex(RuntimeError, '^synthetic interruption$'):
            with main.watch_lock(receipts):
                raise RuntimeError('synthetic interruption')
        with main.watch_lock(receipts):
            pass


def synthetic_results(root, packet):
    """Construct protocol fixtures for the claimed bytes, with no inference execution."""
    folder = storage.unpack_packet(packet, root / 'input')
    manifest, rows = main.worker.validate_job(folder)
    saved = {'jobId': manifest['jobId'], 'modelKey': manifest['modelKey'], 'model': manifest['model'],
        'inputSha256': manifest['files']['inputs.jsonl']['sha256'], 'preparedAt': manifest['preparedAt'], 'rows': rows}
    statuses = ['ANALYZED', 'FAILED', 'NO_ASPECT_PREDICTED']
    results = [fixtures.result_row(row, manifest['model'],
        None if statuses[i % 3] == 'ANALYZED' else [], statuses[i % 3]) for i, row in enumerate(rows)]
    inferred = pipeline.iso(datetime.now(timezone.utc))
    for row in results: row['inferredAt'] = inferred
    output = root / 'results'; fixtures.result_packet(output, saved, results)
    report = {'schema': 'youtopia.review-analysis.worker-report.v1',
        'jobId': saved['jobId'], 'modelKey': saved['modelKey'],
        'counts': dict(Counter(row['status'] for row in results)), 'seconds': 1.25,
        'workerSha256': saved['model']['settings']['workerSha256'],
        'runtimeCodeSha256': saved['model']['settings']['runtimeCodeSha256'],
        'mockedRuntime': False, 'modelInferenceExecuted': bool(results),
        'trainingExecuted': False, 'apiRequests': 0, 'metadataInModelInput': False}
    (output / 'worker-report.json').write_text(pipeline.canonical(report) + '\n')
    (output / 'CLAIM.json').write_text(pipeline.canonical({'schema': main.worker.RESULT_SCHEMA,
        'jobId': saved['jobId'], 'modelKey': saved['modelKey'], 'inputSha256': saved['inputSha256'],
        'workerSha256': saved['model']['settings']['workerSha256'], 'startedAt': saved['preparedAt']}) + '\n')
    return storage.pack_folder(output, 'RESULTS')


@unittest.skipUnless(INTEGRATION, 'Use --integration for two owned disposable PostgreSQL databases')
class OwnedTwoDatabaseBridge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import test_services
        cls.services = test_services; cls.state = test_services.load_state()
        cls.token = uuid.uuid4().hex[:10]
        cls.main_db = 'ytp_sync_main_' + cls.token
        cls.gpu_db = 'ytp_sync_gpu_' + cls.token
        cls.peer_role = 'ytp_sync_peer_' + cls.token
        cls.argv = test_services.DOCKER + ['exec', '-i', cls.state['postgres'], 'psql', '-X', '-qAt', '-w',
            '-U', 'postgres', '-v', 'ON_ERROR_STOP=1', '-d']
        if not cls.state['postgres'].startswith('youtopia-test-pg-') or 'youtopia-postgres' in cls.argv:
            raise AssertionError('SYNTHETIC_TEST_CONTAINER_REQUIRED')
        cls.created_databases = []; cls.created_role = False
        cls.addClassCleanup(cls._cleanup_owned)
        for database in (cls.main_db, cls.gpu_db):
            cls._sql('postgres', 'CREATE DATABASE ' + database + ';')
            cls.created_databases.append(database)
        cls._sql('postgres', 'CREATE ROLE ' + cls.peer_role + ' NOLOGIN;')
        cls.created_role = True

    @classmethod
    def _cleanup_owned(cls):
        for database in reversed(cls.created_databases):
            cls._sql('postgres', 'DROP DATABASE ' + database + ';')
        if cls.created_role:
            cls._sql('postgres', 'DROP ROLE ' + cls.peer_role + ';')

    @classmethod
    def _sql(cls, database, sql):
        if database not in ('postgres', cls.main_db, cls.gpu_db):
            raise AssertionError('SYNTHETIC_BRIDGE_DATABASE_REQUIRED')
        result = cls.services.run(cls.argv + [database], input=sql, timeout=60, check=False)
        if result.returncode: raise ValueError('SYNTHETIC_BRIDGE_SQL_FAILED')
        return result.stdout

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.main_sql = lambda sql: self._sql(self.main_db, sql)
        self.gpu_sql = lambda sql: self._sql(self.gpu_db, sql)
        self.main_sql('DROP SCHEMA IF EXISTS youtopia_review CASCADE;')
        self.gpu_sql('DROP SCHEMA IF EXISTS review_sync CASCADE;')
        self.main_sql(pipeline.schema_sql())
        self.gpu_sql(storage.schema_sql(self.peer_role))
        corpus = fixtures.make_corpus(self.root)
        pipeline.ingest_corpus(corpus, self.root / 'source-ingest', True, self.main_sql)
        self.spec = model(); self.key = pipeline.validate_model(self.spec)
        self.gpu = storage.SyncStore(self.gpu_sql); self.gpu.register_model(self.spec)
        peer = storage.SyncStore(lambda sql: self.gpu_sql('SET ROLE ' + self.peer_role + ';\n' + sql))
        self.runner = GatewayRunner(self.key, peer)
        self.remote = main.RemoteStore(transport_config(self.key), self.runner)
        self.jobs = self.root / 'jobs'; self.jobs.mkdir()
        self.receipts = self.root / 'receipts'; self.receipts.mkdir()
        self.job = self.jobs / 'registered'
        self.catalog = {'schema': 'youtopia.review-game-catalog.v1', 'games': [
            {'appId': 570, 'name': '합성 게임 A', 'genres': [{'id': '1', 'name': '액션'}]},
            {'appId': 730, 'name': '합성 게임 B', 'genres': []}]}

    def submit(self):
        return main.submit(self.remote, self.key, [570, 730], '2026-09-26T00:00:00Z',
                           '2026-11-25T00:00:00Z', self.job, self.main_sql)

    def finish(self):
        claimed = self.gpu.claim_next(self.key)
        result = synthetic_results(self.root, claimed['packet'])
        self.gpu.complete_job(claimed['jobId'], claimed['claimId'], result)
        return claimed, result

    def test_actual_two_database_submit_wait_import_publish_and_idempotent_watch(self):
        sent = self.submit(); self.assertEqual(sent['reviews'], 3)
        self.assertEqual(sent['gpuReceipt']['state'], 'PENDING')
        events = main.watch_once(self.remote, self.key, self.jobs, self.receipts, self.catalog, self.main_sql)
        self.assertEqual(events[0]['status'], 'WAITING_FOR_GPU_RESULTS')
        self.assertEqual(self.main_sql('SELECT count(*) FROM youtopia_review.analysis_result;').strip(), '0')
        self.assertFalse((self.receipts / sent['jobId']).exists())
        claimed, packet = self.finish()
        self.assertEqual(claimed['jobId'], sent['jobId'])
        events = main.watch_once(self.remote, self.key, self.jobs, self.receipts, self.catalog, self.main_sql)
        receipt = events[0]; self.assertEqual(receipt['status'], 'GPU_DB_RESULTS_PUBLISHED_IN_MAIN_DB')
        self.assertEqual(receipt['statuses'], {'ANALYZED': 1, 'NO_ASPECT_PREDICTED': 1, 'FAILED': 1, 'ABSTAINED': 0})
        self.assertEqual(len(receipt['snapshots']), 2)
        saved = pipeline._job_db(sent['jobId'], self.main_sql)
        original = [pipeline.parse(line) for line in (self.job / 'inputs.jsonl').read_text().splitlines()]
        self.assertEqual(saved['rows'], original)
        main_ids = pipeline.parse(self.main_sql('SELECT json_agg(json_build_array(job_id,app_id,review_id,revision_sha256)'
            ' ORDER BY app_id,review_id) FROM youtopia_review.analysis_result;'))
        self.assertEqual({tuple(row) for row in main_ids},
            {(row['jobId'], row['appId'], row['reviewId'], row['revisionSha256']) for row in original})
        snapshots = pipeline.parse(self.main_sql('SELECT json_agg(snapshot_json ORDER BY app_id) '
            'FROM youtopia_review.v_published_review_snapshot;'))
        for raw in snapshots:
            snap = pipeline.parse(raw)
            self.assertEqual(snap['source']['coverage'], 'COMPLETE_FOR_QUERY')
            self.assertIsNone(snap['model']['threshold'])
        self.runner.operations.clear()
        self.assertEqual(main.watch_once(self.remote, self.key, self.jobs, self.receipts, self.catalog, self.main_sql), [])
        self.assertEqual(self.runner.operations, [])
        self.assertEqual(self.main_sql('SELECT count(*) FROM youtopia_review.analysis_job;').strip(), '1')
        self.assertEqual(self.main_sql('SELECT count(*) FROM youtopia_review.publication;').strip(), '2')

    def test_lost_put_ack_is_retried_without_duplicate_main_or_gpu_jobs(self):
        self.runner.drop_after_put = True
        with self.assertRaisesRegex(RuntimeError, 'TRANSPORT_UNAVAILABLE'): self.submit()
        self.assertTrue((self.job / 'READY.json').exists())
        self.assertEqual(self.main_sql('SELECT count(*) FROM youtopia_review.analysis_job;').strip(), '1')
        self.assertEqual(self.gpu_sql('SELECT count(*) FROM review_sync.job;').strip(), '1')
        self.runner.drop_after_put = True
        events = main.watch_once(self.remote, self.key, self.jobs, self.receipts, self.catalog, self.main_sql)
        self.assertEqual(events[0]['status'], 'SYNC_WAITING_FOR_CONNECTION')
        self.assertFalse(list(self.receipts.iterdir()))
        self.assertEqual(self.main_sql('SELECT count(*) FROM youtopia_review.analysis_job;').strip(), '1')
        self.assertEqual(self.gpu_sql('SELECT count(*) FROM review_sync.job;').strip(), '1')
        events = main.watch_once(self.remote, self.key, self.jobs, self.receipts, self.catalog, self.main_sql)
        self.assertEqual(events[0]['status'], 'WAITING_FOR_GPU_RESULTS')
        self.finish()
        events = main.watch_once(self.remote, self.key, self.jobs, self.receipts, self.catalog, self.main_sql)
        self.assertEqual(events[0]['status'], 'GPU_DB_RESULTS_PUBLISHED_IN_MAIN_DB')

    def test_missing_gpu_job_is_refused_and_failed_job_stops_for_review(self):
        exported = pipeline.export_job([570, 730], '2026-09-26T00:00:00Z', '2026-11-25T00:00:00Z',
                                      self.spec, self.job, True, self.main_sql)
        with self.assertRaisesRegex(ValueError, 'REGISTERED_GPU_JOB'):
            main.receive(self.remote, self.key, self.job, self.catalog, self.root / 'unexpected', self.main_sql)
        self.assertFalse((self.root / 'unexpected').exists())
        main.send_job(self.remote, self.key, self.job)
        claimed = self.gpu.claim_next(self.key)
        self.gpu.fail_job(claimed['jobId'], claimed['claimId'], 'SYNTHETIC_RUNTIME_FAILURE')
        events = main.watch_once(self.remote, self.key, self.jobs, self.receipts, self.catalog, self.main_sql)
        self.assertEqual(events[0]['status'], 'SYNC_REVIEW_REQUIRED')
        self.assertEqual(events[0]['errorCode'], 'SYNC_GPU_JOB_FAILED_REVIEW_REQUIRED')
        self.assertTrue((self.receipts / (exported['jobId'] + '.failed.json')).is_file())
        self.assertEqual(self.main_sql('SELECT count(*) FROM youtopia_review.analysis_result;').strip(), '0')
        self.assertEqual(main.watch_once(self.remote, self.key, self.jobs, self.receipts, self.catalog, self.main_sql), [])

    def test_import_commit_ack_loss_requires_review_and_never_repeats_publication(self):
        sent = self.submit(); self.finish(); committed = []
        def lose_commit_ack(sql):
            result = self.main_sql(sql)
            if 'INSERT INTO youtopia_review.analysis_result VALUES' in sql:
                committed.append(True)
                raise RuntimeError('SYNC_SYNTHETIC_COMMIT_ACK_LOST')
            return result
        events = main.watch_once(self.remote, self.key, self.jobs, self.receipts, self.catalog, lose_commit_ack)
        self.assertEqual(committed, [True]); self.assertEqual(events[0]['status'], 'SYNC_REVIEW_REQUIRED')
        self.assertTrue((self.receipts / (sent['jobId'] + '.failed.json')).is_file())
        self.assertEqual(self.main_sql('SELECT state FROM youtopia_review.analysis_job;').strip(), 'IMPORTED')
        self.assertEqual(self.main_sql('SELECT count(*) FROM youtopia_review.analysis_result;').strip(), '3')
        self.assertEqual(self.main_sql('SELECT count(*) FROM youtopia_review.publication;').strip(), '0')
        self.runner.operations.clear()
        self.assertEqual(main.watch_once(self.remote, self.key, self.jobs, self.receipts, self.catalog, self.main_sql), [])
        self.assertEqual(self.runner.operations, [])


if __name__ == '__main__':
    if INTEGRATION: sys.argv.remove('--integration')
    unittest.main(verbosity=2)
