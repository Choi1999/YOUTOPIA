"""Synthetic retry contracts; --integration uses two owned disposable PG16 DBs."""
from contextlib import redirect_stdout
from datetime import timedelta
import io
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

import collect_steam_review_corpus as collector
import repair_review_crlf as repair
import retry_review_sync as retry
import review_db_pipeline as p
import review_sync_main as sync
import review_sync_store as storage
import test_review_db_pipeline as fixtures
import test_review_sync_main as bridge

INTEGRATION = '--integration' in sys.argv
START = collector.instant(fixtures.NOW - timedelta(days=60))
END = collector.instant(fixtures.NOW)


def make_corpus(root, body="합성 '본문'\r\n둘째 줄\n셋째 줄 😀", ident='123'):
    collector.prepare(root/'collector',[570],START,END,utc_clock=lambda:fixtures.NOW)
    pages={(570,'*'):{'success':1,'reviews':[fixtures.source_item(ident,body=body)],'cursor':'b'},
           (570,'b'):{'success':1,'reviews':[],'cursor':'c'}}
    with redirect_stdout(io.StringIO()):
        collector.collect(root/'collector',fixtures.FakeClient(pages),utc_clock=lambda:fixtures.NOW+timedelta(seconds=2))
    collector.export(root/'collector',root/'corpus')
    return root/'corpus'


class RetryContracts(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        self.jobs=self.root/'jobs';self.jobs.mkdir(mode=0o700)

    def test_bad_seal_never_contacts_remote_or_database(self):
        corpus=make_corpus(self.root)
        (corpus/'reviews.jsonl').write_text('private synthetic source fault')
        calls=[]
        remote=SimpleNamespace(call=lambda *a,**k:calls.append(a))
        with self.assertRaisesRegex(ValueError,'SEALED_CORPUS_MEMBER_CHANGED'):
            retry.retry({'expectedModelKey':'1'*64},corpus,self.jobs,self.jobs/'new',
                        lambda sql:calls.append(sql),remote)
        self.assertEqual(calls,[])

    def test_wrong_model_is_rejected_before_db_registration(self):
        corpus=make_corpus(self.root);calls=[]
        remote=SimpleNamespace(call=lambda *a,**k:bridge.model())
        with self.assertRaisesRegex(ValueError,'SELECTED_MODEL'):
            retry.retry({'expectedModelKey':'0'*64},corpus,self.jobs,self.jobs/'new',
                        lambda sql:calls.append(sql),remote)
        self.assertEqual(calls,[])
        self.assertFalse((self.jobs/'new').exists())

    def test_output_must_be_new_direct_job_child_and_lock_is_exclusive(self):
        for output in (self.root/'elsewhere',self.jobs,self.jobs/'nested'/'out'):
            with self.assertRaisesRegex(ValueError,'NEW_DIRECT_JOB_DIRECTORY'):
                retry.retry({},self.root/'unused',self.jobs,output)
        with retry.retry_lock(self.jobs):
            with self.assertRaisesRegex(ValueError,'RETRY_ALREADY_RUNNING'):
                with retry.retry_lock(self.jobs):
                    self.fail('Second retry acquired the occupied lock')
        with retry.retry_lock(self.jobs):
            pass

    def test_cli_failure_logs_only_safe_code(self):
        output=io.StringIO()
        with redirect_stdout(output):
            code=retry.main(['--config',str(self.root/'private-token-value'),
                '--corpus',str(self.root/'private-source-value'),'--jobs',str(self.jobs),'--out',str(self.jobs/'new')])
        self.assertEqual(code,2)
        self.assertNotIn('private-token-value',output.getvalue())
        self.assertNotIn('private-source-value',output.getvalue())
        self.assertEqual(p.parse(output.getvalue())['status'],'ERROR')

    def test_isolated_cli_help_imports_without_side_effects(self):
        before=set(self.root.iterdir())
        result=subprocess.run([sys.executable,'-I','-B',retry.__file__,'--help'],
            cwd=self.root,text=True,capture_output=True,timeout=10,check=False)
        self.assertEqual(result.returncode,0)
        for option in ('--config','--corpus','--jobs','--out'):self.assertIn(option,result.stdout)
        self.assertEqual(set(self.root.iterdir()),before)


@unittest.skipUnless(INTEGRATION,'Use --integration for owned disposable PostgreSQL DBs')
class OwnedRetry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import test_services
        cls.services=test_services;cls.state=test_services.load_state()
        token=uuid.uuid4().hex[:10]
        cls.main_db='ytp_retry_main_'+token;cls.gpu_db='ytp_retry_gpu_'+token
        cls.peer='ytp_retry_peer_'+token
        cls.argv=test_services.DOCKER+['exec','-i',cls.state['postgres'],'psql','-X','-qAt','-w',
            '-U','postgres','-v','ON_ERROR_STOP=1','-d']
        if not cls.state['postgres'].startswith('youtopia-test-pg-') or 'youtopia-postgres' in cls.argv:
            raise AssertionError('OWNED_SYNTHETIC_CONTAINER_REQUIRED')
        cls.databases=[];cls.role_created=False;cls.addClassCleanup(cls.cleanup_owned)
        for database in (cls.main_db,cls.gpu_db):
            cls.sql('postgres','CREATE DATABASE '+database+';');cls.databases.append(database)
        cls.sql('postgres','CREATE ROLE '+cls.peer+' NOLOGIN;');cls.role_created=True

    @classmethod
    def cleanup_owned(cls):
        for database in reversed(cls.databases):cls.sql('postgres','DROP DATABASE '+database+';')
        if cls.role_created:cls.sql('postgres','DROP ROLE '+cls.peer+';')

    @classmethod
    def sql(cls,database,sql):
        if database not in ('postgres',cls.main_db,cls.gpu_db):
            raise AssertionError('OWNED_SYNTHETIC_DATABASE_REQUIRED')
        result=cls.services.run(cls.argv+[database],input=sql,timeout=60,check=False)
        if result.returncode:raise ValueError('SYNTHETIC_RETRY_SQL_FAILED')
        return result.stdout

    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        self.main_sql=lambda sql:self.sql(self.main_db,sql)
        self.gpu_sql=lambda sql:self.sql(self.gpu_db,sql)
        self.main_sql('DROP SCHEMA IF EXISTS youtopia_review CASCADE;')
        self.gpu_sql('DROP SCHEMA IF EXISTS review_sync CASCADE;')
        self.main_sql(p.schema_sql());self.gpu_sql(storage.schema_sql(self.peer))
        self.corpus=make_corpus(self.root)
        self.jobs=self.root/'jobs';self.jobs.mkdir(mode=0o700)
        # Reproduce the shipped SQL reader defect without changing any source fixture/hash.
        def old_literal(value):
            if not isinstance(value,str) or '\x00' in value:raise ValueError('INVALID_SYNTHETIC_TEXT')
            return "'"+value.replace("'","''")+"'"
        with patch.object(p,'sql_literal',old_literal):
            p.ingest_corpus(self.corpus,self.root/'ingest-old',True,self.main_sql)
        self.spec=bridge.model();self.key=p.validate_model(self.spec)
        self.old=p.export_job([570],START,END,self.spec,self.jobs/'original',True,self.main_sql)
        self.before={name:(self.jobs/'original'/name).read_bytes() for name in
            ('READY.json','manifest.json','inputs.jsonl','prepare-job.sql','finalize-job.sql')}
        self.gpu=storage.SyncStore(self.gpu_sql);self.gpu.register_model(self.spec)
        peer=storage.SyncStore(lambda sql:self.gpu_sql('SET ROLE '+self.peer+';\n'+sql))
        self.runner=bridge.GatewayRunner(self.key,peer)
        self.remote=sync.RemoteStore(bridge.transport_config(self.key),self.runner)

    def restore(self):
        result=repair.repair(self.corpus,self.root/'repair',True,self.main_sql)
        self.assertEqual(result['restoredRows'],1)

    def run_retry(self):
        return retry.retry({'expectedModelKey':self.key},self.corpus,self.jobs,self.jobs/'retried',
                           self.main_sql,self.remote)

    def test_repaired_source_is_queued_and_old_jobs_stay_byte_identical(self):
        with self.assertRaisesRegex(ValueError,'UNCHANGED_COMPLETE_JOB_ROWS_REQUIRED'):
            sync.worker.validate_job(self.jobs/'original')
        self.restore();result=self.run_retry()
        self.assertEqual(result['status'],'REPAIRED_SOURCE_JOB_QUEUED_FOR_GPU')
        self.assertEqual(result['reviews'],1)
        self.assertEqual(result['previousJobs'][0]['jobId'],self.old['jobId'])
        self.assertNotEqual(result['jobId'],self.old['jobId'])
        for name,data in self.before.items():self.assertEqual((self.jobs/'original'/name).read_bytes(),data)
        self.assertEqual(self.runner.operations,['MODEL','PUT_JOB'])
        self.assertEqual(self.gpu.status(result['jobId'])['state'],'PENDING')
        claimed=self.gpu.claim_next(self.key)
        unpacked=storage.unpack_packet(claimed['packet'],self.root/'gpu-packet')
        _,rows=sync.worker.validate_job(unpacked)
        source=p.parse((self.corpus/'reviews.jsonl').read_text())
        self.assertEqual(rows[0]['text'],source['text'])
        self.assertEqual(rows[0]['textSha256'],source['textSha256'])
        self.assertEqual(rows[0]['revisionSha256'],source['revisionSha256'])
        self.assertFalse(result['sourceRecollected']);self.assertFalse(result['modelTransferred'])
        self.assertEqual(self.main_sql('SELECT count(*) FROM youtopia_review.analysis_job;').strip(),'2')
        self.assertEqual(self.gpu_sql('SELECT count(*) FROM review_sync.job;').strip(),'1')
        with self.assertRaisesRegex(ValueError,'VALIDATED_JOB_ALREADY_EXISTS_USE_WATCH'):
            retry.retry({'expectedModelKey':self.key},self.corpus,self.jobs,self.jobs/'duplicate',
                        self.main_sql,self.remote)
        self.assertFalse((self.jobs/'duplicate').exists())
        self.assertEqual(self.runner.operations,['MODEL','PUT_JOB','MODEL'])

    def test_unrepaired_body_is_rejected_before_new_export_or_put(self):
        with self.assertRaisesRegex(ValueError,'DATABASE_SOURCE_CONTENT_CHANGED'):self.run_retry()
        self.assertEqual(self.runner.operations,['MODEL'])
        self.assertFalse((self.jobs/'retried').exists())
        self.assertEqual(self.main_sql('SELECT count(*) FROM youtopia_review.analysis_job;').strip(),'1')
        self.assertEqual(self.gpu_sql('SELECT count(*) FROM review_sync.job;').strip(),'0')

    def test_repaired_batch_with_different_source_identity_is_rejected(self):
        self.restore()
        different=self.root/'different';different.mkdir()
        corpus=make_corpus(different,body='다른 합성 원문')
        with self.assertRaisesRegex(ValueError,'DATABASE_SOURCE_CONTENT_CHANGED'):
            retry.retry({'expectedModelKey':self.key},corpus,self.jobs,self.jobs/'retried',self.main_sql,self.remote)
        self.assertEqual(self.runner.operations,['MODEL'])
        self.assertFalse((self.jobs/'retried').exists())

    def test_extra_db_review_stops_before_watcher_visibility_or_put(self):
        self.restore()
        extra=self.root/'extra';extra.mkdir();corpus=make_corpus(extra,body='추가 합성 리뷰',ident='999')
        p.ingest_corpus(corpus,self.root/'extra-ingest',True,self.main_sql)
        with self.assertRaisesRegex(ValueError,'EXACT_SELECTED_SOURCE_JOB_REQUIRED'):self.run_retry()
        self.assertEqual(self.runner.operations,['MODEL'])
        self.assertFalse((self.jobs/'retried').exists())
        stages=list(self.jobs.glob('.retry-staging-*'))
        self.assertEqual(len(stages),1)
        self.assertFalse((stages[0]/'READY.json').exists())
        self.assertEqual(self.gpu_sql('SELECT count(*) FROM review_sync.job;').strip(),'0')

    def test_matching_failed_frozen_job_is_required(self):
        self.restore();(self.jobs/'original').rename(self.root/'archived')
        with self.assertRaisesRegex(ValueError,'MATCHING_FAILED_JOB_REQUIRED'):self.run_retry()
        self.assertEqual(self.runner.operations,['MODEL'])
        self.assertFalse((self.jobs/'retried').exists())


if __name__=='__main__':
    if INTEGRATION:sys.argv.remove('--integration')
    unittest.main(verbosity=2)
