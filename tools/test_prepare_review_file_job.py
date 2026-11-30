"""Real collector/export contracts with fake HTTP and fake model inference only."""
from contextlib import redirect_stdout
import copy
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

import prepare_review_file_job as p

c=p.collector; w=p.worker
NOW=datetime(2026,11,25,tzinfo=timezone.utc)


class FakeClient:
    def __init__(self,pages):self.pages=pages
    def page(self,app,cursor):
        value=copy.deepcopy(self.pages[(app,cursor)])
        return value,c.instant(NOW),c.source_digest(value)


class FakePredictor:
    calls=[]
    def __init__(self,model,runtime):pass
    def predict(self,text):
        self.calls.append(text)
        return {'labels':['SOUND.MUSIC_BGM::긍정'],'parentLabels':['SOUND::긍정'],
                'status':'ANALYZED','errorCode':None}


class FileJobTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.work=self.root/'collector';self.corpus=self.root/'export'
        self.model_file=self.root/'selected-model.json';self.job=self.root/'job'
        c.prepare(self.work,[244210,578080],utc_clock=lambda:NOW)
        def review(ident,days,body,updated=None):
            return {'recommendationid':ident,'review':body,'language':'koreana','voted_up':False,
                'timestamp_created':int((NOW-timedelta(days=days)).timestamp()),
                'timestamp_updated':int((updated or NOW-timedelta(hours=1)).timestamp()),
                'author':{'steamid':'DO_NOT_EXPORT','playtime_at_review':120,'playtime_forever':180}}
        pages={(244210,'*'):{'success':1,'reviews':[review('11',1,'  합성 음악 원문\n😀  '),review('12',10,'오래된 합성 평가')],'cursor':'a'},
               (244210,'a'):{'success':1,'reviews':[review('11',1,'  수정한 합성 음악\n😀  ',NOW)],'cursor':'b'},
               (244210,'b'):{'success':1,'reviews':[],'cursor':'c'},
               (578080,'*'):{'success':1,'reviews':[],'cursor':'z'}}
        with redirect_stdout(io.StringIO()):c.collect(self.work,FakeClient(pages),utc_clock=lambda:NOW+timedelta(seconds=1))
        c.export(self.work,self.corpus)
        self.profile=self.model()
        self.model_file.write_text(p.canonical(self.profile))
        self.prepared=p.utc(p.read(self.corpus/'manifest.json')['exportedAt'])+timedelta(seconds=1)

    def model(self,family='QWEN_QLORA'):
        parent=family=='STEAMGAUGE_NATIVE';sigmoid=family=='STEAMGAUGE_HUMAN_HEAD'
        settings={'runtimeTools':'/synthetic/tools','outputPolicy':sorted(w.POLICIES[family])[0],
            'workerSha256':w.file_hash(Path(w.__file__)),
            'runtimeCodeSha256':{name:w.RUNTIME_PINS[name] for name in w.FAMILIES[family]}}
        return {'schema':w.MODEL_SCHEMA,'family':family,'id':'synthetic/Qwen+human-qlora','version':'a'*64,
            'taxonomyVersion':'v0.6','labelSchemaSha256':w.PARENT_SCHEMA if parent else w.LEAF_SCHEMA,
            'granularity':'PARENT' if parent else 'LEAF',
            'decisionKind':'NATIVE_SUBJECT_POLARITY' if parent else 'SIGMOID_MULTILABEL' if sigmoid else 'GENERATION_LABELS',
            'threshold':.4 if sigmoid else None,'settings':settings,'settingsSha256':p.digest(p.canonical(settings))}

    def prepare(self,**options):
        args={'corpus_folder':self.corpus,'model_spec':self.model_file,'app_ids':[244210,578080],
            'start':'2026-11-18T00:00:00Z','end':'2026-11-25T00:00:00Z','output':self.job,
            'clock':lambda:c.instant(self.prepared)}
        args.update(options)
        with patch.object(socket,'socket',side_effect=AssertionError('NETWORK_FORBIDDEN')):
            return p.prepare(**args)

    def rewrite(self,name,rows):
        data=''.join(p.canonical(row)+'\n' for row in rows).encode()
        (self.corpus/name).write_bytes(data)
        manifest=p.read(self.corpus/'manifest.json');manifest['files'][name]={'sha256':p.digest(data),'bytes':len(data),'rows':len(rows)}
        (self.corpus/'manifest.json').write_text(p.canonical(manifest)+'\n')
        (self.corpus/'READY.json').write_text(p.canonical({'schema':c.TRANSFER_SCHEMA,
            'manifestSha256':p.file_hash(self.corpus/'manifest.json')})+'\n')

    def rows(self,name):return [p.collector.parse(line) for line in (self.corpus/name).read_text().splitlines()]

    def test_collector_to_file_job_to_worker_keeps_only_text_in_model_and_source_dates(self):
        result=self.prepare();self.assertEqual(result['reviews'],1);self.assertFalse(result['databaseUsed'])
        manifest,rows=w.validate_job(self.job)
        self.assertEqual(manifest['appIds'],[244210,578080]);self.assertEqual(len(rows),1)
        source=rows[0];original=self.rows('reviews.jsonl')[0]
        self.assertEqual(source['text'],'  수정한 합성 음악\n😀  ')
        for field in ('createdAt','updatedAt','fetchedAt','collectedAt','votedUp','playtimeAtReviewMinutes','playtimeTotalMinutes'):
            self.assertEqual(source['source'][field],original[field])
        self.assertEqual(source['source']['observationSha256'],p.digest(p.canonical(original)))
        self.assertEqual(manifest['sourceCorpus']['mode'],'COLLECTOR_FILE_EXPORT_NO_DATABASE')
        self.assertEqual(manifest['sourceCorpus']['manifestSha256'],p.file_hash(self.corpus/'manifest.json'))
        runtime={'leaves':['SOUND.MUSIC_BGM::긍정'],'parents':['SOUND::긍정'],
            'mapping':{'SOUND.MUSIC_BGM::긍정':'SOUND::긍정'}}
        FakePredictor.calls=[]
        with redirect_stdout(io.StringIO()),patch.object(socket,'socket',side_effect=AssertionError('NETWORK_FORBIDDEN')):
            report=w.run_job(self.job,self.root/'results',predictor_factory=FakePredictor,
                model_loader=lambda model:runtime,clock=lambda:c.instant(self.prepared+timedelta(seconds=1)),lock=str(self.root/'lock'))
        self.assertEqual(FakePredictor.calls,[source['text']]);self.assertEqual(report['apiRequests'],0)
        self.assertFalse(report['trainingExecuted']);self.assertTrue((self.root/'results/READY.json').is_file())
        self.assertEqual(p.check_job(self.job)['reviews'],1)
        self.assertNotIn('DO_NOT_EXPORT',''.join(x.read_text() for x in self.job.iterdir()))

    def test_corpus_check_needs_no_profile_or_runtime(self):
        self.model_file.unlink()
        with patch.object(w,'build_from_spec',side_effect=AssertionError('NO MODEL LOADING')):
            manifest,rows=p.check_corpus(self.corpus)
        self.assertEqual(len(rows),2);self.assertEqual(manifest['apps'][1]['uniqueReviews'],0)

    def test_all_four_files_and_all_row_counts_are_verified(self):
        for name in p.MEMBERS:
            original=(self.corpus/name).read_bytes();(self.corpus/name).write_bytes(original+b' ')
            with self.assertRaises(ValueError):p.check_corpus(self.corpus)
            (self.corpus/name).write_bytes(original)
        manifest=p.read(self.corpus/'manifest.json');manifest['files']['reviews.jsonl']['rows']+=1
        (self.corpus/'manifest.json').write_text(p.canonical(manifest)+'\n')
        (self.corpus/'READY.json').write_text(p.canonical({'schema':c.TRANSFER_SCHEMA,'manifestSha256':p.file_hash(self.corpus/'manifest.json')}))
        with self.assertRaisesRegex(ValueError,'ROW_COUNT_CHANGED'):p.check_corpus(self.corpus)

    def test_duplicate_current_review_or_revision_rejected_even_with_resealed_files(self):
        for name in ('reviews.jsonl','revisions.jsonl'):
            original=self.rows(name);self.rewrite(name,original+[original[0]])
            with self.assertRaisesRegex(ValueError,'DUPLICATE'):p.check_corpus(self.corpus)
            self.rewrite(name,original)

    def test_invalid_or_changed_dates_text_and_extra_author_fields_rejected(self):
        original=self.rows('reviews.jsonl')
        for change in ('date','text','author','revision'):
            rows=copy.deepcopy(original)
            if change=='date':rows[0]['fetchedAt']='1970-01-01T00:00:00Z'
            if change=='text':rows[0]['text']+=' changed'
            if change=='author':rows[0]['author']='DO_NOT_COPY'
            if change=='revision':rows[0]['revisionSha256']='f'*64
            self.rewrite('reviews.jsonl',rows)
            with self.assertRaises(ValueError):p.check_corpus(self.corpus)
        self.rewrite('reviews.jsonl',original)

    def test_old_revision_cannot_replace_current_even_with_valid_source_hash(self):
        old=self.rows('revisions.jsonl')[0];rows=self.rows('reviews.jsonl');rows[0]=old
        self.rewrite('reviews.jsonl',rows)
        with self.assertRaisesRegex(ValueError,'LATEST_SOURCE'):p.check_corpus(self.corpus)

    def test_missing_ready_missing_member_and_symlink_never_load_a_model(self):
        ready=(self.corpus/'READY.json').read_bytes();(self.corpus/'READY.json').unlink()
        with self.assertRaises(ValueError):self.prepare()
        (self.corpus/'READY.json').write_bytes(ready)
        path=self.corpus/'quarantine.jsonl';data=path.read_bytes();path.unlink()
        outside=self.root/'elsewhere';outside.write_bytes(data);path.symlink_to(outside)
        with self.assertRaises(ValueError):self.prepare()

    def test_explicit_apps_window_and_observed_empty_app_are_preserved(self):
        self.prepare(app_ids=[578080]);manifest,rows=w.validate_job(self.job)
        self.assertEqual(manifest['appIds'],[578080]);self.assertEqual(rows,[])
        for options in ({'app_ids':[999]},{'app_ids':[244210,244210]},
                        {'start':'2026-11-26T00:00:00Z'},{'end':'2026-11-26T00:00:00Z'}):
            with self.assertRaises(ValueError):self.prepare(output=self.root/'other',**options)

    def test_model_family_granularity_and_threshold_cannot_be_relabelled(self):
        for family in w.FAMILIES:self.assertTrue(p.validate_model(self.model(family)))
        for key,value in [('granularity','PARENT'),('threshold',.5),('labelSchemaSha256',w.PARENT_SCHEMA),('version','wrong')]:
            model=self.model();model[key]=value
            with self.assertRaises(ValueError):p.validate_model(model)
        model=self.model();model['settings']['workerSha256']='f'*64;model['settingsSha256']=p.digest(p.canonical(model['settings']))
        with self.assertRaises(ValueError):p.validate_model(model)

    def test_limits_reject_instead_of_silently_truncating_and_output_is_private(self):
        with patch.object(p,'MAX_REVIEWS',0):
            with self.assertRaisesRegex(ValueError,'NO_TRUNCATION'):self.prepare()
        with patch.object(p,'MAX_BYTES',1):
            with self.assertRaisesRegex(ValueError,'NO_TRUNCATION'):self.prepare()
        self.prepare()
        self.assertEqual(self.job.stat().st_mode&0o777,0o700)
        for member in self.job.iterdir():self.assertEqual(member.stat().st_mode&0o777,0o600)
        with self.assertRaises(ValueError):self.prepare()
        with self.assertRaises(ValueError):self.prepare(output=self.corpus/'job')

    def test_gold_input_and_cli_errors_do_not_echo_private_source(self):
        hidden=self.root/'train.jsonl';hidden.write_text('private body')
        with self.assertRaisesRegex(ValueError,'GOLD_INPUT_FORBIDDEN'):p.read(hidden)
        errors=io.StringIO()
        with redirect_stdout(io.StringIO()),patch('sys.stderr',errors):
            rc=p.main(['--stage','prepare','--corpus',str(self.corpus),'--model-spec',str(hidden),
                '--app-ids','244210','--from','2026-11-18T00:00:00Z','--to','2026-11-25T00:00:00Z','--out',str(self.job)])
        self.assertEqual(rc,2);self.assertNotIn('private body',errors.getvalue());self.assertNotIn(str(hidden),errors.getvalue())


if __name__=='__main__':unittest.main(verbosity=2)
