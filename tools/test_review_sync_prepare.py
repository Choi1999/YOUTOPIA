"""Synthetic collection/preparation contracts; integration is confined to two owned PG DBs."""
from contextlib import redirect_stdout
from datetime import timedelta
import fcntl
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

import review_db_pipeline as pipeline
import review_sync_prepare as prepare
import review_sync_store as storage
import test_review_db_pipeline as fixtures
import test_review_sync_main as bridge

INTEGRATION = '--integration' in sys.argv


def pages(apps, quarantine=False, empty=False, clock=fixtures.NOW):
    result = {}
    for app in apps:
        rows = [] if empty else [fixtures.source_item(str(app), body='합성 게임 조작이 좋습니다.')]
        if quarantine:
            rows.append(fixtures.source_item(str(app + 1), body=''))
        result[(app, '*')] = {'success': 1, 'reviews': rows, 'cursor': 'next'}
        result[(app, 'next')] = {'success': 1, 'reviews': [], 'cursor': 'done'}
    client = fixtures.FakeClient(result)
    original = client.page
    client.calls = []
    def page(app, cursor):
        client.calls.append((app, cursor))
        payload, _, checksum = original(app, cursor)
        return payload, prepare.collector.instant(clock), checksum
    client.page = page
    return client


class PreparationContracts(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.jobs = self.root / 'jobs'; self.jobs.mkdir(mode=0o700)
        self.spec = bridge.model(); self.key = pipeline.validate_model(self.spec)
        self.config = {'expectedModelKey': self.key}
        self.remote = type('Remote', (), {'call': lambda _self, *_args, **_kwargs: self.spec})()
        self.writes = []

    def absent_schema_sql(self, sql):
        if 'FROM service.v_game_catalog' in sql:
            self.assertIn('g.steam_tracked AND c.active', sql)
            return pipeline.canonical([{'appId': 570, 'name': 'DB의 실제 합성 이름'}])
        if "'readerExists'" in sql:
            return '{"exists":false,"readerExists":true}'
        self.writes.append(sql)
        raise AssertionError('Unexpected database mutation in preflight test')

    def batch(self, **changes):
        args = dict(config=self.config, app_ids=[570], days=60, output=self.root / 'batch',
            jobs_directory=self.jobs, catalog_output=self.root / 'catalog.json',
            create_schema_if_missing=True, executor=self.absent_schema_sql,
            client=pages([570]), utc_clock=lambda: fixtures.NOW, remote=self.remote)
        args.update(changes)
        return prepare.prepare_batch(**args)

    def test_model_registry_is_verified_before_any_database_or_source_write(self):
        remote = type('Remote', (), {'call': lambda *_args, **_kwargs: None})()
        client = pages([570])
        with self.assertRaisesRegex(ValueError, 'GPU_MODEL_NOT_REGISTERED'):
            self.batch(remote=remote, client=client)
        self.assertFalse((self.root / 'batch').exists()); self.assertEqual(client.calls, [])
        self.assertEqual(self.writes, [])

    def test_source_failure_and_limits_stop_before_schema_or_ingest(self):
        class Failed:
            def page(self, *_): raise ValueError('synthetic private review and credential')
        with self.assertRaisesRegex(ValueError, 'SOURCE_COLLECTION_INCOMPLETE'):
            self.batch(client=Failed())
        status = pipeline.read(self.root / 'batch/collection-status.json')
        self.assertEqual(status['apps'][0]['state'], 'SOURCE_ERROR')
        self.assertEqual(self.writes, [])
        log = (self.root / 'batch/collection.log').read_text()
        self.assertNotIn('credential', log); self.assertNotIn('private review', log)
        with patch.object(prepare, 'MAX_PAGES', 1):
            with self.assertRaisesRegex(ValueError, 'SOURCE_COLLECTION_INCOMPLETE'):
                self.batch(output=self.root / 'page-limit')
        with patch.object(prepare, 'MAX_REVIEWS_PER_APP', 1):
            with self.assertRaisesRegex(ValueError, 'SOURCE_COLLECTION_INCOMPLETE'):
                self.batch(output=self.root / 'review-limit')
        self.assertEqual(self.writes, [])

    def test_untracked_apps_missing_schema_and_invalid_window_never_collect(self):
        client = pages([570])
        with self.assertRaisesRegex(ValueError, 'ALL_APPS_MUST_BE_CURRENT_CCU_TARGETS'):
            self.batch(executor=lambda _: '[]', client=client)
        with self.assertRaisesRegex(ValueError, 'MISSING_USE_EXPLICIT_FLAG'):
            self.batch(create_schema_if_missing=False, client=client)
        for days in (0, 61, True):
            with self.assertRaisesRegex(ValueError, 'BOUNDED_60_DAY'):
                self.batch(days=days, client=client)
        self.assertFalse((self.root / 'batch').exists()); self.assertEqual(client.calls, [])

    def test_catalog_merge_preserves_other_games_and_is_private_atomic_and_protected(self):
        path = self.root / 'catalog.json'
        existing = {'schema': 'youtopia.review-game-catalog.v1', 'games': [
            {'appId': 730, 'name': '이전 합성 게임', 'genres': [{'id': '1', 'name': '실제 원천 장르'}]}]}
        requested = {'schema': existing['schema'], 'games': [{'appId': 570, 'name': 'DB 합성 이름', 'genres': []}]}
        prepare.merge_catalog(path, existing)
        merged = prepare.merge_catalog(path, requested)
        self.assertEqual([game['appId'] for game in merged['games']], [570, 730])
        self.assertEqual(merged['games'][1], existing['games'][0])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertFalse(list(self.root.glob('*.tmp-*')))
        before = path.read_bytes(); path.chmod(0o666)
        with self.assertRaisesRegex(ValueError, 'PROTECTED_CONFIG'):
            prepare.merge_catalog(path, requested)
        self.assertEqual(path.read_bytes(), before)
        path.chmod(0o600)
        descriptor = os.open(self.root / '.catalog.json.lock', os.O_RDWR)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(ValueError, 'CATALOG_UPDATE_BUSY'):
                prepare.merge_catalog(path, requested)
        finally: os.close(descriptor)
        link = self.root / 'linked.json'; link.symlink_to(path)
        with self.assertRaisesRegex(ValueError, 'PRIVATE_CATALOG_PATH'):
            prepare.merge_catalog(link, requested)
        self.assertEqual(path.read_bytes(), before)

    def test_cli_failure_prints_only_a_safe_code(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = prepare.main(['--config', str(self.root / 'private-credential-value'),
                '--app-ids', '570', '--out', str(self.root / 'out'),
                '--jobs-dir', str(self.jobs), '--catalog-out', str(self.root / 'catalog.json')])
        self.assertEqual(code, 2)
        self.assertNotIn('private-credential-value', output.getvalue())
        self.assertEqual(pipeline.parse(output.getvalue())['status'], 'ERROR')


@unittest.skipUnless(INTEGRATION, 'Use --integration for the owned temporary PostgreSQL databases')
class OwnedPreparation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import test_services
        cls.services = test_services; cls.state = test_services.load_state()
        token = uuid.uuid4().hex[:10]
        cls.main_db = 'ytp_prep_main_' + token; cls.gpu_db = 'ytp_prep_gpu_' + token
        cls.reader = 'ytp_prep_reader_' + token; cls.peer = 'ytp_prep_peer_' + token
        cls.argv = test_services.DOCKER + ['exec', '-i', cls.state['postgres'], 'psql', '-X', '-qAt', '-w',
            '-U', 'postgres', '-v', 'ON_ERROR_STOP=1', '-d']
        if not cls.state['postgres'].startswith('youtopia-test-pg-') or 'youtopia-postgres' in cls.argv:
            raise AssertionError('OWNED_SYNTHETIC_CONTAINER_REQUIRED')
        cls.databases = []; cls.roles = []; cls.addClassCleanup(cls.cleanup_owned)
        for database in (cls.main_db, cls.gpu_db):
            cls.sql('postgres', 'CREATE DATABASE ' + database + ';'); cls.databases.append(database)
        for role in (cls.reader, cls.peer):
            cls.sql('postgres', 'CREATE ROLE ' + role + ' NOLOGIN;'); cls.roles.append(role)

    @classmethod
    def cleanup_owned(cls):
        for database in reversed(cls.databases): cls.sql('postgres', 'DROP DATABASE ' + database + ';')
        for role in reversed(cls.roles): cls.sql('postgres', 'DROP ROLE ' + role + ';')

    @classmethod
    def sql(cls, database, sql):
        if database not in ('postgres', cls.main_db, cls.gpu_db):
            raise AssertionError('OWNED_SYNTHETIC_DATABASE_REQUIRED')
        result = cls.services.run(cls.argv + [database], input=sql, timeout=60, check=False)
        if result.returncode: raise ValueError('SYNTHETIC_PREPARATION_SQL_FAILED')
        return result.stdout

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name); self.jobs = self.root / 'jobs'; self.jobs.mkdir(mode=0o700)
        self.main_sql = lambda sql: self.sql(self.main_db, sql)
        self.gpu_sql = lambda sql: self.sql(self.gpu_db, sql)
        self.main_sql('DROP SCHEMA IF EXISTS youtopia_review CASCADE; DROP SCHEMA IF EXISTS service CASCADE; '
                      'DROP SCHEMA IF EXISTS collector CASCADE; CREATE SCHEMA service; CREATE SCHEMA collector; '
                      'CREATE TABLE service.catalog_fixture(app_id bigint PRIMARY KEY,steam_name text,steam_tracked boolean); '
                      'CREATE VIEW service.v_game_catalog AS SELECT * FROM service.catalog_fixture; '
                      'CREATE TABLE collector.steam_ccu_target(app_id bigint PRIMARY KEY,active boolean); '
                      "INSERT INTO service.catalog_fixture VALUES(570,'실제 DB 합성 A',true),(730,'실제 DB 합성 B',true); "
                      'INSERT INTO collector.steam_ccu_target VALUES(570,true),(730,true);')
        self.gpu_sql('DROP SCHEMA IF EXISTS review_sync CASCADE;')
        self.gpu_sql(storage.schema_sql(self.peer))
        self.spec = bridge.model(); self.key = pipeline.validate_model(self.spec)
        self.store = storage.SyncStore(self.gpu_sql); self.store.register_model(self.spec)
        peer = storage.SyncStore(lambda sql: self.gpu_sql('SET ROLE ' + self.peer + ';\n' + sql))
        self.runner = bridge.GatewayRunner(self.key, peer)
        self.config = bridge.transport_config(self.key)
        self.remote = bridge.main.RemoteStore(self.config, self.runner)

    def batch(self, **changes):
        args = dict(config=self.config, app_ids=[570, 730], days=60, output=self.root / 'batch',
            jobs_directory=self.jobs, catalog_output=self.root / 'catalog.json', create_schema_if_missing=True,
            reader_role=self.reader, executor=self.main_sql, client=pages([570, 730]),
            utc_clock=lambda: fixtures.NOW, remote=self.remote)
        args.update(changes)
        return prepare.prepare_batch(**args)

    def test_actual_collector_to_new_schema_registered_gpu_job_and_repeat_catalog_merge(self):
        receipt = self.batch()
        self.assertEqual(receipt['status'], 'FRESH_SOURCE_JOB_QUEUED_FOR_GPU')
        self.assertEqual(receipt['sourceReviews'], 2); self.assertTrue(receipt['schemaCreated'])
        self.assertFalse(receipt['modelTransferred']); self.assertEqual(receipt['paidApiRequests'], 0)
        self.assertEqual(receipt['window'], {'from': '2026-09-26T00:00:00Z', 'to': '2026-11-25T00:00:00Z'})
        self.assertEqual(self.store.status(receipt['jobId'])['state'], 'PENDING')
        catalog = pipeline.read(self.root / 'catalog.json')
        self.assertEqual([game['name'] for game in catalog['games']], ['실제 DB 합성 A', '실제 DB 합성 B'])
        self.assertTrue(all(game['genres'] == [] for game in catalog['games']))
        self.main_sql("INSERT INTO service.catalog_fixture VALUES(999,'DB의 새 합성 게임',true); "
                      'INSERT INTO collector.steam_ccu_target VALUES(999,true);')
        statements = []
        def record(sql): statements.append(sql); return self.main_sql(sql)
        second = self.batch(app_ids=[999], client=pages([999]), output=self.root / 'second', executor=record)
        self.assertFalse(second['schemaCreated'])
        self.assertFalse(any('CREATE SCHEMA' in sql or 'GRANT ' in sql for sql in statements))
        merged = pipeline.read(self.root / 'catalog.json')
        self.assertEqual([game['appId'] for game in merged['games']], [570, 730, 999])
        self.assertEqual(self.main_sql('SELECT count(*) FROM youtopia_review.analysis_job;').strip(), '2')
        self.assertEqual(self.gpu_sql('SELECT count(*) FROM review_sync.job;').strip(), '2')
        self.assertEqual(self.main_sql('SELECT count(*) FROM youtopia_review.v_review_current;').strip(), '3')

    def test_quarantined_terminal_collection_stays_partial_and_is_not_blocked_as_budget_truncation(self):
        receipt = self.batch(app_ids=[570], client=pages([570], quarantine=True))
        self.assertEqual(receipt['sourceReviews'], 1)
        self.assertEqual(receipt['apps'], [{'appId': 570, 'reviews': 1, 'coverage': 'PARTIAL', 'quarantined': 1}])
        self.assertEqual(self.main_sql('SELECT coverage FROM youtopia_review.analysis_job_scope;').strip(), 'PARTIAL')

    def test_lookalike_existing_schema_is_never_migrated_or_granted(self):
        self.main_sql('CREATE SCHEMA youtopia_review; CREATE TABLE youtopia_review.keep_me(value text);')
        client = pages([570, 730])
        with self.assertRaisesRegex(ValueError, 'REVIEW_SCHEMA_CONTRACT_REQUIRED'):
            self.batch(client=client)
        self.assertEqual(client.calls, []); self.assertFalse((self.root / 'batch').exists())
        self.assertEqual(self.main_sql("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='youtopia_review';").strip(), '1')

    def test_changed_dictionary_and_missing_existing_reader_grants_are_refused(self):
        self.main_sql(pipeline.schema_sql(self.reader))
        self.main_sql("DELETE FROM youtopia_review.label_registry WHERE label='GAMEPLAY.COMBAT::긍정' AND granularity='LEAF';")
        client = pages([570, 730])
        with self.assertRaisesRegex(ValueError, 'LABEL_DICTIONARY_CHANGED'):
            self.batch(client=client)
        self.assertEqual(client.calls, [])
        self.main_sql('DROP SCHEMA youtopia_review CASCADE;')
        self.main_sql(pipeline.schema_sql())
        with self.assertRaisesRegex(ValueError, 'EXISTING_REVIEW_READER_GRANTS_REQUIRED'):
            self.batch(client=client)
        self.assertEqual(client.calls, [])

    def test_lost_gpu_put_ack_leaves_one_registered_job_for_watcher_retry(self):
        self.runner.drop_after_put = True
        receipt = self.batch()
        self.assertEqual(receipt['status'], 'MAIN_DB_JOB_READY_SYNC_RETRY_PENDING')
        self.assertEqual(self.main_sql('SELECT count(*) FROM youtopia_review.analysis_job;').strip(), '1')
        self.assertEqual(self.gpu_sql('SELECT count(*) FROM review_sync.job;').strip(), '1')
        self.assertTrue((Path(receipt['jobDirectory']) / 'READY.json').is_file())


if __name__ == '__main__':
    if INTEGRATION: sys.argv.remove('--integration')
    unittest.main(verbosity=2)
