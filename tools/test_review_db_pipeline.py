"""Synthetic contracts; --integration additionally uses this checkout's owned PG16."""
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timedelta, timezone
import copy
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

import collect_steam_review_corpus as collector
import review_db_pipeline as p
import run_review_analysis_job as worker

NOW = datetime(2026, 11, 25, tzinfo=timezone.utc)
INTEGRATION = '--integration' in sys.argv


def model(granularity='LEAF', decision='GENERATION_LABELS'):
    _, leaves, parents = p.registry()
    settings = {'outputPolicy': 'STRICT_CANONICAL_V1'}
    family='STEAMGAUGE_NATIVE' if granularity=='PARENT' else ('STEAMGAUGE_HUMAN_HEAD' if decision=='SIGMOID_MULTILABEL' else 'QWEN_PUBLIC')
    return {'schema':p.MODEL_SCHEMA,'family':family,
        'id':'synthetic/Qwen+human-qlora','version':'1'*64,'taxonomyVersion':'v0.6',
        'labelSchemaSha256':p.digest(p.canonical(leaves if granularity=='LEAF' else parents)),
        'granularity':granularity,'decisionKind':decision,'threshold':0.4 if decision=='SIGMOID_MULTILABEL' else None,
        'settings':settings,'settingsSha256':p.digest(p.canonical(settings))}


def source_item(ident='123', days=1, body='  합성 리뷰 원문\n😀  ', updated=None):
    return {'recommendationid':ident,'language':'koreana','review':body,
        'timestamp_created':int((NOW-timedelta(days=days)).timestamp()),
        'timestamp_updated':int((updated or NOW-timedelta(hours=1)).timestamp()),
        'voted_up':True,'author':{'playtime_at_review':120,'playtime_forever':300}}


class FakeClient:
    def __init__(self, pages): self.pages=pages
    def page(self, appid, cursor):
        item=copy.deepcopy(self.pages[(appid,cursor)])
        return item,collector.instant(NOW),collector.source_digest(item)


def make_corpus(root):
    work=root/'collector'; output=root/'corpus'
    collector.prepare(work,[570,730],utc_clock=lambda:NOW)
    old=source_item('123',body="  '); DROP SCHEMA collector; -- $review_date_guard$ 한글 😀\n  ")
    edited=source_item('123',body='수정된 합성 원문',updated=NOW)
    pages={(570,'*'):{'success':1,'reviews':[old,source_item('124',8),source_item('125',40),
                    source_item('126',2500)],'cursor':'b'},
        (570,'b'):{'success':1,'reviews':[edited],'cursor':'c'},
        (570,'c'):{'success':1,'reviews':[old],'cursor':'d'},
        (570,'d'):{'success':1,'reviews':[],'cursor':'e'},
        (730,'*'):{'success':1,'reviews':[],'cursor':'z'}}
    with redirect_stdout(io.StringIO()):
        collector.collect(work,FakeClient(pages),utc_clock=lambda:NOW+timedelta(seconds=2))
    collector.export(work,output)
    return output


def input_row(row, job, ordinal):
    return {'schema':'youtopia.review-analysis.input.v1','jobId':job,'ordinal':ordinal,
        **{k:row[k] for k in ('appId','reviewId','revisionSha256','textSha256','text')},
        'source':{**{k:row[k] for k in ('createdAt','updatedAt','collectedAt','fetchedAt','votedUp',
            'playtimeAtReviewMinutes','playtimeTotalMinutes','language')},'observationSha256':p.digest(p.canonical(row))}}


def result_row(source, spec, labels=None, status='ANALYZED'):
    labels=['GAMEPLAY.COMBAT::긍정','GAMEPLAY.COMBAT::부정'] if labels is None else labels
    return {'schema':'youtopia.review-analysis.result.v1',**{k:source[k] for k in
        ('jobId','ordinal','appId','reviewId','revisionSha256','textSha256')},'modelKey':p.validate_model(spec),
        'status':status,'labels':labels,
        'parentLabels':list(dict.fromkeys(x.split('.')[0]+'::'+x.split('::')[-1] for x in labels)),
        'inferredAt':'2026-11-25T01:00:00Z','errorCode':'INFERENCE_FAILED' if status=='FAILED' else None}


def result_packet(root,saved,rows):
    root.mkdir(); data=''.join(p.canonical(r)+'\n' for r in rows).encode()
    (root/'results.jsonl').write_bytes(data)
    m={'schema':p.RESULTS_SCHEMA,'jobId':saved['jobId'],'modelKey':saved['modelKey'],
        'inputSha256':saved['inputSha256'],'model':saved['model'],
        'trainingExecuted':False,'apiRequests':0,
        'files':{'results.jsonl':{'sha256':p.digest(data),'bytes':len(data),'rows':len(rows)}}}
    (root/'manifest.json').write_text(p.canonical(m)+'\n')
    (root/'READY.json').write_text(p.canonical({'schema':p.RESULTS_SCHEMA,
        'manifestSha256':p.file_hash(root/'manifest.json')})+'\n')


def saved_fixture(root):
    corpus=make_corpus(root)
    row=json.loads((corpus/'reviews.jsonl').read_text().splitlines()[0])
    job='12345678-1234-1234-1234-123456789abc'; spec=model(); source=input_row(row,job,0)
    return {'jobId':job,'model':spec,'modelKey':p.validate_model(spec),'rows':[source],
        'preparedAt':'2026-11-25T00:00:03Z','completedAt':'2026-11-30T01:00:00Z',
        'window':{'from':'2026-09-26T00:00:00Z','to':'2026-11-25T00:00:00Z'},
        'inputSha256':p.digest(p.canonical(source)+'\n'),'manifest':{'appIds':[570]},'state':'IMPORTED'}


class PipelineContracts(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)

    def test_actual_collector_export_is_accepted_and_original_dates_retained(self):
        root=make_corpus(self.root);m,_=p.corpus(root);rows=list(p.iter_corpus_rows(root,m))
        self.assertTrue(rows);self.assertTrue(any(p.instant(x['createdAt']).year<2021 for x in rows))
        self.assertTrue(all(p.instant(x['fetchedAt'])<p.instant(x['collectedAt']) for x in rows))
        self.assertEqual(m['apps'][0]['revisions'],5)

    def test_observation_drift_does_not_create_false_content_revision(self):
        source=collector.normalize_review(source_item(),570,collector.instant(NOW),collector.instant(NOW+timedelta(seconds=2)),
            '11111111-1111-1111-1111-111111111111','22222222-2222-2222-2222-222222222222')
        drift=copy.deepcopy(source);drift['playtimeTotalMinutes']+=100
        drift['collectedAt']='2026-11-25T00:00:03Z';self.assertEqual(p.revision_hash(source),p.revision_hash(drift))
        self.assertNotEqual(p.digest(p.canonical(source)),p.digest(p.canonical(drift)))
        p.validate_row(drift)

    def test_digest_change_wrong_clock_and_author_fields_are_rejected(self):
        source=collector.normalize_review(source_item(),570,collector.instant(NOW),collector.instant(NOW+timedelta(seconds=2)),
            '11111111-1111-1111-1111-111111111111','22222222-2222-2222-2222-222222222222')
        for changes in ({'text':'변경'}, {'collectedAt':'2026-11-24T23:59:59Z'}, {'authorSteamId':'private'},
                        {'createdAt':'2026-11-24T00:00:00.000000Z'}):
            bad={**source,**changes}
            if 'createdAt' in changes:bad['revisionSha256']=p.revision_hash(bad)
            with self.assertRaises(ValueError):p.validate_row(bad)

    def test_plan_only_never_connects_and_output_is_private(self):
        root=make_corpus(self.root);calls=[]
        receipt=p.ingest_corpus(root,self.root/'plan',executor=lambda sql:calls.append(sql))
        self.assertFalse(receipt['databaseExecuted']);self.assertEqual(calls,[])
        sql=(self.root/'plan/ingest.sql').read_text()
        self.assertIn(p.sql_literal("  '); DROP SCHEMA collector; -- $review_date_guard$ 한글 😀\n  "),sql)
        self.assertIn('EXCLUDED.source_updated_at,EXCLUDED.fetched_at',sql)
        self.assertEqual((self.root/'plan/ingest.sql').stat().st_mode&0o777,0o600)
        with self.assertRaises(ValueError):p.new_directory(p.HERE.parent/'forbidden-private-output')

    def test_sql_text_keeps_simple_quoting_and_rejects_nul(self):
        self.assertEqual(p.sql_literal("한글 ' 원문"), "'한글 '' 원문'")
        for invalid in (None, 3, '합성\x00원문', '합성\r\n\x00원문'):
            with self.subTest(value=repr(invalid)):
                with self.assertRaisesRegex(ValueError, 'VALID_SQL_TEXT_LITERAL_REQUIRED'):
                    p.sql_literal(invalid)
        for text in ('합성\r\n원문', '합성\r원문', '합성\n원문'):
            expression = p.sql_literal(text)
            self.assertNotIn('\r', expression)
            self.assertNotIn('\n', expression)

    def test_model_granularity_threshold_and_real_profile_identity(self):
        self.assertEqual(len(p.validate_model(model())),64)
        for changes in ({'threshold':0.5},{'labelSchemaSha256':'0'*64},{'settingsSha256':'0'*64}):
            with self.assertRaises(ValueError):p.validate_model({**model(),**changes})
        self.assertEqual(len(p.validate_model(model(decision='SIGMOID_MULTILABEL'))),64)

    def test_failure_empty_prediction_and_both_polarities_are_distinct(self):
        saved=saved_fixture(self.root);src=saved['rows'][0];spec=saved['model']
        mixed=result_row(src,spec);p.validate_result(mixed,src,spec,saved['modelKey'])
        self.assertEqual(set(mixed['parentLabels']),{'GAMEPLAY::긍정','GAMEPLAY::부정'})
        for status in ('NO_ASPECT_PREDICTED','FAILED'):
            p.validate_result(result_row(src,spec,[],status),src,spec,saved['modelKey'])
        bad={**mixed,'parentLabels':['GAMEPLAY::긍정']}
        with self.assertRaises(ValueError):p.validate_result(bad,src,spec,saved['modelKey'])
        bad={**mixed,'labels':['GAMEPLAY.INVENTED::긍정']}
        with self.assertRaises(ValueError):p.validate_result(bad,src,spec,saved['modelKey'])

    def test_result_seal_revision_and_every_review_are_required(self):
        saved=saved_fixture(self.root);rows=[result_row(saved['rows'][0],saved['model'])]
        folder=self.root/'result';result_packet(folder,saved,rows)
        (folder/'worker-report.json').write_text('{}');p.load_results(folder,saved)
        bad=copy.deepcopy(saved);bad['modelKey']='0'*64
        with self.assertRaises(ValueError):p.load_results(folder,bad)
        (folder/'results.jsonl').write_text('')
        with self.assertRaises(ValueError):p.load_results(folder,saved)

    def test_snapshot_retains_failed_source_and_generation_threshold_is_null(self):
        saved=saved_fixture(self.root);row=result_row(saved['rows'][0],saved['model'],[],'FAILED')
        game={'appId':570,'name':'합성 게임','genres':[{'id':'1','name':'액션'}]}
        snapshot,payload,checksum=p.build_snapshot(saved,[row],game,'PARTIAL')
        self.assertIsNone(snapshot['model']['threshold']);self.assertEqual(snapshot['reviews'][0]['status'],'FAILED')
        self.assertEqual(snapshot['reviews'][0]['createdAt'],saved['rows'][0]['source']['createdAt'])
        self.assertEqual(checksum,p.digest(payload));self.assertEqual(p.build_snapshot(saved,[row],game,'PARTIAL')[1],payload)
        with self.assertRaises(ValueError):p.build_snapshot(saved,[],game,'PARTIAL')

    def test_zero_source_and_parent_output_cannot_be_presented_as_leaf(self):
        saved=saved_fixture(self.root);game={'appId':570,'name':'합성 게임','genres':[]}
        empty={**saved,'rows':[]}
        with self.assertRaises(ValueError):p.build_snapshot(empty,[],game,'PARTIAL')
        snapshot,_,_=p.build_snapshot(empty,[],game,'COMPLETE_FOR_QUERY',source_collected_at='2026-11-25T00:00:02Z')
        self.assertEqual(snapshot['reviews'],[])
        saved['model']=model('PARENT','NATIVE_SUBJECT_POLARITY')
        with self.assertRaisesRegex(ValueError,'PARENT_RESULT'):p.build_snapshot(saved,[],game,'PARTIAL')

    def test_publication_rejects_more_than_limit_without_truncation(self):
        saved=saved_fixture(self.root);saved['rows']*=5001
        with self.assertRaisesRegex(ValueError,'NOT_TRUNCATED'):
            p.build_snapshot(saved,[{}]*5001,{'appId':570},'PARTIAL')

    def test_install_is_isolated_and_source_activity_uses_created_at(self):
        sql=p.schema_sql('ytp_app_data_ro')
        self.assertNotIn('CREATE EXTENSION',sql);self.assertNotIn('ALTER TABLE collector.',sql)
        self.assertIn('snapshot_json text NOT NULL',sql);self.assertIn('analysis_job_scope',sql)
        self.assertIn('fetched_at<=collected_at',sql);self.assertIn('created_at AT TIME ZONE',sql)
        self.assertNotIn('GRANT INSERT',sql)
        queries=[];p.inspect_activity([570],'2026-11-25T00:00:00Z',lambda s:queries.append(s) or '[]\n')
        self.assertIn('r.created_at',queries[0]);self.assertNotIn('inferred_at',queries[0])
        self.assertIn('COVERAGE_INSUFFICIENT',queries[0])
        with self.assertRaises(ValueError):p.schema_sql('postgres;DROP SCHEMA service')

    def test_cli_errors_never_echo_private_input_and_no_credential_argv(self):
        stderr=io.StringIO()
        with redirect_stderr(stderr):
            self.assertEqual(p.main(['ingest-corpus','--corpus',str(self.root/'secret-text-credential'),
                '--out',str(self.root/'out')]),2)
        self.assertNotIn('secret-text-credential',stderr.getvalue())
        self.assertNotIn('PASSWORD',' '.join(p.PSQL));self.assertIn('-w',p.PSQL)


@unittest.skipUnless(INTEGRATION, 'Use --integration for the owned disposable PG16')
class OwnedPostgresPipeline(unittest.TestCase):
    """Synthetic-only real PG16 integration; never accepts a production address."""
    @classmethod
    def setUpClass(cls):
        import test_services
        cls.services=test_services;cls.state=test_services.load_state()
        cls.argv=test_services.DOCKER+['exec','-i',cls.state['postgres'],'psql','-X','-qAt','-w',
            '-U','postgres','-d','youtopia_test','-v','ON_ERROR_STOP=1']
        if not cls.state['postgres'].startswith('youtopia-test-pg-') or 'youtopia-postgres' in cls.argv:
            raise AssertionError('SYNTHETIC_TEST_CONTAINER_REQUIRED')

    def execute(self,sql):
        result=self.services.run(self.argv,input=sql,timeout=60,check=False)
        if result.returncode:raise ValueError('SYNTHETIC_PG_SQL_FAILED '+result.stderr[:1500])
        return result.stdout

    def test_line_endings_survive_ingest_export_and_original_worker(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);root=Path(temp.name)
        self.execute('DROP SCHEMA IF EXISTS youtopia_review CASCADE;')
        self.addCleanup(self.execute,'DROP SCHEMA IF EXISTS youtopia_review CASCADE;')
        self.execute(p.schema_sql())
        text="  합성 '따옴표'\r\nCRLF 다음\r단독 CR 다음\nLF 다음 😀  "
        # Control: ingest reads its generated SQL with universal-newline decoding.
        legacy="'"+text.replace("'", "''")+"'"
        p.write_new(root/'legacy.sql','SELECT json_build_object(\'text\','+legacy+');')
        changed=json.loads(self.execute((root/'legacy.sql').read_text()))['text']
        self.assertNotEqual(p.digest(changed),p.digest(text))
        collector.prepare(root/'collector',[570],utc_clock=lambda:NOW)
        pages={(570,'*'):{'success':1,'reviews':[source_item(body=text)],'cursor':'b'},
               (570,'b'):{'success':1,'reviews':[],'cursor':'c'}}
        with redirect_stdout(io.StringIO()):
            collector.collect(root/'collector',FakeClient(pages),utc_clock=lambda:NOW+timedelta(seconds=2))
        collector.export(root/'collector',root/'corpus')
        source=json.loads((root/'corpus/reviews.jsonl').read_text().splitlines()[0])
        self.assertEqual(source['text'],text)
        p.ingest_corpus(root/'corpus',root/'ingest',True,self.execute)
        job=p.export_job([570],'2026-09-26T00:00:00Z','2026-11-25T00:00:00Z',model(),root/'job',True,self.execute)
        saved=p._job_db(job['jobId'],self.execute)
        manifest,rows=worker.validate_job(root/'job')
        self.assertEqual(manifest['count'],1)
        self.assertEqual(rows,saved['rows'])
        for row in rows:
            self.assertEqual(row['text'],text)
            self.assertEqual(row['textSha256'],p.digest(text))
            self.assertEqual(row['revisionSha256'],source['revisionSha256'])
            self.assertEqual(row['revisionSha256'],p.revision_hash({**row,**row['source']}))

    def test_complete_source_to_gpu_result_to_immutable_publication(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);root=Path(temp.name)
        self.execute('DROP SCHEMA IF EXISTS youtopia_review CASCADE;')
        self.addCleanup(self.execute,'DROP SCHEMA IF EXISTS youtopia_review CASCADE;')
        self.execute(p.schema_sql())
        corpus=make_corpus(root)
        first=p.ingest_corpus(corpus,root/'import1',True,self.execute)
        p.ingest_corpus(corpus,root/'import2',True,self.execute)
        counts=json.loads(self.execute("SELECT json_build_array((SELECT count(*) FROM youtopia_review.v_review_current),"
            "(SELECT count(*) FROM youtopia_review.review_revision));"))
        self.assertEqual(counts,[4,5])
        current=json.loads(self.execute("SELECT to_jsonb(r) FROM youtopia_review.v_review_current r WHERE review_id='123';"))
        self.assertEqual(current['text'],'수정된 합성 원문')
        old=next(json.loads(line) for line in (corpus/'revisions.jsonl').read_text().splitlines()
            if json.loads(line)['reviewId']=='123' and json.loads(line)['text']!='수정된 합성 원문')
        old['fetchedAt']='2026-11-26T00:00:00Z';old['collectedAt']='2026-11-26T00:00:01Z'
        self.execute('BEGIN; SET LOCAL standard_conforming_strings=on;'+p.ingest_row_sql(first['batchId'],old)+'COMMIT;')
        after=json.loads(self.execute("SELECT to_jsonb(r) FROM youtopia_review.v_review_current r WHERE review_id='123';"))
        self.assertEqual(after['revision_sha256'],current['revision_sha256'])
        spec=model()
        job=p.export_job([570,730],'2026-09-26T00:00:00Z','2026-11-25T00:00:00Z',spec,root/'job',True,self.execute)
        saved=p._job_db(job['jobId'],self.execute);self.assertEqual(len(saved['rows']),3)
        self.assertEqual(p.file_hash(root/'job/inputs.jsonl'),saved['inputSha256'])
        for source in saved['rows']:
            original={**source,**source['source']};self.assertEqual(source['revisionSha256'],p.revision_hash(original))
        rows=[result_row(source,spec,[],'FAILED' if i==1 else 'NO_ASPECT_PREDICTED') for i,source in enumerate(saved['rows'])]
        rows[0]=result_row(saved['rows'][0],spec)
        inferred=p.iso(datetime.now(timezone.utc))
        for row in rows:row['inferredAt']=inferred
        result_packet(root/'results',saved,rows)
        p.import_results(root/'results',saved['jobId'],root/'result-import1',True,self.execute)
        p.import_results(root/'results',saved['jobId'],root/'result-import2',True,self.execute)
        with self.assertRaisesRegex(ValueError,'IMMUTABLE'):
            self.execute("UPDATE youtopia_review.review_revision SET text='changed' WHERE review_id='123';")
        catalog={'schema':'youtopia.review-game-catalog.v1','games':[
            {'appId':570,'name':'합성 게임 A','genres':[{'id':'1','name':'액션'}]},
            {'appId':730,'name':'합성 게임 B','genres':[]}]}
        receipt=p.publish_job(saved['jobId'],catalog,root/'published1',True,self.execute)
        again=p.publish_job(saved['jobId'],catalog,root/'published2',True,self.execute)
        self.assertEqual(receipt['snapshots'],again['snapshots'])
        view=json.loads(self.execute("SELECT json_agg(v ORDER BY app_id) FROM youtopia_review.v_published_review_snapshot v;"))
        self.assertEqual(len(view),2)
        for item in view:
            self.assertTrue(item['is_current']);self.assertEqual(item['snapshot_sha256'],p.digest(item['snapshot_json']))
            snap=json.loads(item['snapshot_json']);self.assertIsNone(snap['model']['threshold'])
            self.assertEqual(snap['source']['coverage'],'COMPLETE_FOR_QUERY')
            self.assertEqual(len(snap['reviews']),3 if item['app_id']==570 else 0)
        self.assertEqual(self.execute('SELECT count(*) FROM youtopia_review.v_published_review_row;').strip(),'3')
        activity=p.inspect_activity([570,730],'2026-11-25T00:00:00Z',self.execute)
        seven=next(x for x in activity if x['appId']==570 and x['days']==7)
        self.assertEqual((seven['currentObserved'],seven['previousObserved']),(1,1))
        self.assertEqual(seven['comparisonState'],'READY')
        self.assertEqual(self.execute('SELECT sum(review_count) FROM youtopia_review.v_review_daily_activity;').strip(),'4')
        # Publishing an older window later retains history without rolling back current.
        older=p.export_job([570,730],'2026-09-26T00:00:00Z','2026-11-23T00:00:00Z',spec,root/'older-job',True,self.execute)
        older_saved=p._job_db(older['jobId'],self.execute)
        old_results=[result_row(source,spec,[],'NO_ASPECT_PREDICTED') for source in older_saved['rows']]
        for row in old_results:row['inferredAt']=p.iso(datetime.now(timezone.utc))
        result_packet(root/'older-results',older_saved,old_results)
        p.import_results(root/'older-results',older['jobId'],root/'older-import',True,self.execute)
        p.publish_job(older['jobId'],catalog,root/'older-published',True,self.execute)
        currents=json.loads(self.execute('SELECT json_agg(snapshot_id ORDER BY app_id) FROM youtopia_review.v_current_review_snapshot;'))
        self.assertEqual(currents,receipt['snapshots'])
        self.assertEqual(self.execute('SELECT count(*) FROM youtopia_review.v_published_review_snapshot;').strip(),'4')

    def test_later_collection_cannot_upgrade_frozen_partial_job_coverage(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);root=Path(temp.name)
        self.execute('DROP SCHEMA IF EXISTS youtopia_review CASCADE;')
        self.addCleanup(self.execute,'DROP SCHEMA IF EXISTS youtopia_review CASCADE;')
        self.execute(p.schema_sql())
        collector.prepare(root/'collector',[999],utc_clock=lambda:NOW)
        pages={(999,'*'):{'success':1,'reviews':[source_item()],'cursor':'b'},
               (999,'b'):{'success':1,'reviews':[],'cursor':'c'}}
        with redirect_stdout(io.StringIO()):
            collector.collect(root/'collector',FakeClient(pages),max_pages_per_app=1,
                utc_clock=lambda:NOW+timedelta(seconds=2))
        collector.export(root/'collector',root/'partial')
        p.ingest_corpus(root/'partial',root/'partial-ingest',True,self.execute)
        job=p.export_job([999],'2026-09-26T00:00:00Z','2026-11-25T00:00:00Z',model(),root/'job',True,self.execute)
        with redirect_stdout(io.StringIO()):
            collector.collect(root/'collector',FakeClient(pages),utc_clock=lambda:NOW+timedelta(seconds=2))
        collector.export(root/'collector',root/'complete')
        p.ingest_corpus(root/'complete',root/'complete-ingest',True,self.execute)
        saved=p._job_db(job['jobId'],self.execute)
        rows=[result_row(source,saved['model']) for source in saved['rows']]
        for row in rows:row['inferredAt']=p.iso(datetime.now(timezone.utc))
        result_packet(root/'results',saved,rows)
        p.import_results(root/'results',saved['jobId'],root/'import',True,self.execute)
        catalog={'schema':'youtopia.review-game-catalog.v1','games':[{'appId':999,'name':'합성 게임','genres':[]}]}
        p.publish_job(saved['jobId'],catalog,root/'pub',True,self.execute)
        self.assertEqual(self.execute('SELECT coverage FROM youtopia_review.v_published_review_game;').strip(),'PARTIAL')
        raw=p.inspect_activity([999],'2026-11-25T00:00:00Z',self.execute)
        self.assertTrue(all(row['currentCoverage']=='COMPLETE_FOR_QUERY' for row in raw))


if __name__=='__main__':
    if INTEGRATION:sys.argv.remove('--integration')
    unittest.main(verbosity=2)
