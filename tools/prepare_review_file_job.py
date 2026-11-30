"""Prepare a sealed local-model job from a collector export, without a database.

This tool only validates and copies explicit source files. It never imports a
model runtime, opens training gold, calls a provider, or starts inference.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import uuid

import collect_steam_review_corpus as collector
import run_review_analysis_job as worker

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
CORPUS_SCHEMA = collector.TRANSFER_SCHEMA
PROVENANCE_SCHEMA = 'youtopia.review-file-job-source.v1'
MAX_BYTES = 512 * 1024 * 1024
MAX_REVIEWS = 10000
MEMBERS = {'reviews.jsonl', 'revisions.jsonl', 'observations.jsonl', 'quarantine.jsonl'}
ROW_FIELDS = set(collector.REVISION_FIELDS) | {'schema', 'fetchedAt', 'collectedAt',
    'playtimeTotalMinutes', 'revisionSha256', 'source'}
SOURCE_FIELDS = {'platform', 'sourceLanguage', 'timestampUnit', 'collectionId', 'pageId'}
MODEL_FIELDS = {'schema','family','id','version','taxonomyVersion','labelSchemaSha256',
    'granularity','decisionKind','threshold','settings','settingsSha256'}
MANIFEST_FIELDS = {'schema','collectionId','asOf','publicationSince','publicationBefore',
    'requestPolicy','atomicSourceSnapshot','apps','allQueriesComplete','fullHistoryForEveryApp',
    'apiKeyUsed','gpuUsed','sourceCreatedAt','exportedAt','files','revisionHashFields',
    'collectorVersion','collectorCodeSha256','limits'}
APP_FIELDS = {'appId','state','coverage','cursorExhausted','fullHistory','pages',
    'uniqueReviews','revisions','quarantined','createdAtMin','createdAtMax',
    'createdOrderVerified','errorCode'}
GOLD_NAMES = {'train.json','train.jsonl','validation.json','validation.jsonl',
    'test.json','test.jsonl','source-inventory.jsonl','inventory.jsonl','merged-gold.jsonl'}


def canonical(value): return worker.canonical(value)
def digest(value): return worker.digest(value)
def utc(value):
    result = collector.utc(value)
    if value != collector.instant(result) or result.year < 1970:
        raise ValueError('CANONICAL_UTC_SOURCE_TIME_REQUIRED')
    return result


def valid_uuid(value):
    if not isinstance(value,str): raise ValueError('SOURCE_UUID_REQUIRED')
    try: result = str(uuid.UUID(value))
    except (ValueError,AttributeError): raise ValueError('SOURCE_UUID_REQUIRED') from None
    if value != result: raise ValueError('CANONICAL_SOURCE_UUID_REQUIRED')
    return result


def valid_hash(value):
    if not isinstance(value,str) or not re.fullmatch('[0-9a-f]{64}',value):
        raise ValueError('SOURCE_SHA256_REQUIRED')
    return value


def regular(path, limit=MAX_BYTES):
    path=Path(path).absolute()
    if path.name in GOLD_NAMES or any(p in ('train','validation','test') for p in path.parts):
        raise ValueError('TRAINING_OR_TEST_GOLD_INPUT_FORBIDDEN')
    if path.is_symlink() or any(p.is_symlink() for p in path.parents) or not path.is_file() or path.stat().st_size>limit:
        raise ValueError('REGULAR_BOUNDED_SOURCE_FILE_REQUIRED')
    return path


def file_hash(path):
    value=hashlib.sha256()
    with regular(path).open('rb') as stream:
        for part in iter(lambda:stream.read(1024*1024),b''): value.update(part)
    return value.hexdigest()


def read(path, limit=1024*1024): return collector.parse(regular(path,limit).read_text(encoding='utf-8'))


def jsonl(path, expected):
    path=regular(path)
    if set(expected)!={'sha256','bytes','rows'} or type(expected['bytes']) is not int or type(expected['rows']) is not int:
        raise ValueError('EXACT_SOURCE_MEMBER_RECEIPT_REQUIRED')
    if expected['rows']<0 or expected['bytes']<0 or expected['bytes']!=path.stat().st_size:
        raise ValueError('SEALED_CORPUS_MEMBER_CHANGED')
    valid_hash(expected['sha256']); count=0; actual=hashlib.sha256(); size=0
    with path.open('rb') as stream:
        for line in stream:
            if not line.strip(): raise ValueError('BLANK_SOURCE_JSONL_ROW_REJECTED')
            count+=1;size+=len(line);actual.update(line)
            yield collector.parse(line.decode('utf-8'))
    if actual.hexdigest()!=expected['sha256'] or size!=expected['bytes']:
        raise ValueError('SEALED_CORPUS_MEMBER_CHANGED')
    if count!=expected['rows']: raise ValueError('SOURCE_MEMBER_ROW_COUNT_CHANGED')


def validate_row(row, collection_id):
    if not isinstance(row,dict) or set(row)!=ROW_FIELDS or row.get('schema')!=collector.ROW_SCHEMA:
        raise ValueError('EXACT_COLLECTOR_ROW_REQUIRED')
    collector.app_id(row['appId'])
    if (not isinstance(row['reviewId'],str) or re.fullmatch('[0-9]{1,20}',row['reviewId']) is None
            or row['language']!='korean' or type(row['votedUp']) is not bool
            or not isinstance(row['text'],str) or not row['text'].strip() or len(row['text'])>50000
            or '\x00' in row['text'] or any(0xD800<=ord(c)<=0xDFFF for c in row['text'])):
        raise ValueError('ORIGINAL_KOREAN_REVIEW_REQUIRED')
    if digest(row['text'])!=valid_hash(row['textSha256']) or digest(canonical({k:row[k] for k in collector.REVISION_FIELDS}))!=valid_hash(row['revisionSha256']):
        raise ValueError('ORIGINAL_SOURCE_TEXT_OR_REVISION_CHANGED')
    created,updated,fetched,collected=(utc(row[k]) for k in ('createdAt','updatedAt','fetchedAt','collectedAt'))
    if not created<=updated<=fetched<=collected or created.microsecond or updated.microsecond:
        raise ValueError('SOURCE_TIMESTAMP_ORDER_CHANGED')
    collector.minutes(row['playtimeAtReviewMinutes']); collector.minutes(row['playtimeTotalMinutes'])
    source=row['source']
    if (not isinstance(source,dict) or set(source)!=SOURCE_FIELDS or source.get('platform')!='STEAM'
            or source.get('sourceLanguage')!='koreana' or source.get('timestampUnit')!='unix_seconds'
            or source.get('collectionId')!=collection_id): raise ValueError('ORIGINAL_STEAM_COLLECTION_REQUIRED')
    valid_uuid(source['pageId']); valid_uuid(source['collectionId'])
    return row


def check_corpus(folder):
    folder=Path(folder).absolute(); manifest=read(folder/'manifest.json'); ready=read(folder/'READY.json')
    if (not isinstance(manifest,dict) or set(manifest)!=MANIFEST_FIELDS or manifest.get('schema')!=CORPUS_SCHEMA
            or ready!={'schema':CORPUS_SCHEMA,'manifestSha256':file_hash(folder/'manifest.json')}
            or manifest.get('requestPolicy')!=collector.REQUEST_POLICY
            or manifest.get('revisionHashFields')!=list(collector.REVISION_FIELDS)
            or manifest.get('collectorVersion')!='steam-korean-service-v2'
            or manifest.get('collectorCodeSha256')!=digest(Path(collector.__file__).read_bytes())
            or manifest.get('atomicSourceSnapshot') is not False or manifest.get('apiKeyUsed') is not False
            or manifest.get('gpuUsed') is not False): raise ValueError('SEALED_COMPATIBLE_COLLECTOR_EXPORT_REQUIRED')
    valid_uuid(manifest['collectionId'])
    before,started,exported=(utc(manifest[k]) for k in ('asOf','sourceCreatedAt','exportedAt'))
    if before!=utc(manifest['publicationBefore']) or not before<=started<=exported:
        raise ValueError('SOURCE_COLLECTION_TIME_SCOPE_CHANGED')
    since=utc(manifest['publicationSince']) if manifest['publicationSince'] else datetime(1970,1,1,tzinfo=timezone.utc)
    if since>=before: raise ValueError('SOURCE_PUBLICATION_WINDOW_REQUIRED')
    apps=manifest.get('apps')
    if not isinstance(apps,list) or not apps: raise ValueError('EXPLICIT_CORPUS_APPS_REQUIRED')
    app_map={}
    for app in apps:
        if not isinstance(app,dict) or set(app)!=APP_FIELDS: raise ValueError('EXACT_CORPUS_APP_SCOPE_REQUIRED')
        ident=collector.app_id(app['appId'])
        if ident in app_map: raise ValueError('DUPLICATE_CORPUS_APP')
        if (app['coverage'] not in ('PARTIAL','COMPLETE_FOR_QUERY')
                or any(type(app[k]) is not bool for k in ('cursorExhausted','fullHistory','createdOrderVerified'))
                or any(type(app[k]) is not int or app[k]<0 for k in ('pages','uniqueReviews','revisions','quarantined'))
                or app['state'] not in {'RUNNING','PAGE_LIMIT','REVIEW_LIMIT','SOURCE_ERROR','HISTORY_EXHAUSTED',
                    'WINDOW_BOUND_REACHED','NO_NEW_REVISION_PROGRESS','CURSOR_LOOP','CURSOR_UNAVAILABLE'}
                or app['errorCode'] not in (None,'SOURCE_PAGE_FAILED')
                or app['pages']==0 and any(app[k] for k in ('uniqueReviews','revisions','quarantined'))):
            raise ValueError('VALID_SOURCE_COVERAGE_REQUIRED')
        complete=(app['pages']>0 and app['quarantined']==0 and (app['state']=='HISTORY_EXHAUSTED' and app['cursorExhausted']
             or app['state']=='WINDOW_BOUND_REACHED' and manifest['publicationSince'] is not None and app['createdOrderVerified']))
        if (app['coverage']=='COMPLETE_FOR_QUERY')!=complete or app['fullHistory']!=(complete and manifest['publicationSince'] is None and app['cursorExhausted']):
            raise ValueError('UNSUPPORTED_SOURCE_COMPLETENESS_CLAIM')
        app_map[ident]=app
    if (type(manifest['allQueriesComplete']) is not bool or type(manifest['fullHistoryForEveryApp']) is not bool
            or manifest['allQueriesComplete']!=all(a['coverage']=='COMPLETE_FOR_QUERY' for a in apps)
            or manifest['fullHistoryForEveryApp']!=all(a['fullHistory'] for a in apps)):
        raise ValueError('SOURCE_COMPLETENESS_SUMMARY_CHANGED')
    files=manifest['files']
    if not isinstance(files,dict) or set(files)!=MEMBERS: raise ValueError('EXACT_FOUR_CORPUS_FILES_REQUIRED')
    revisions={}; identities={}; revision_counts=Counter(); revision_times={}
    def identity(row):
        if row['appId'] not in app_map: raise ValueError('UNDECLARED_SOURCE_APP')
        key=(row['appId'],row['reviewId'])
        if key in identities and identities[key]!=row['createdAt']: raise ValueError('IMMUTABLE_REVIEW_PUBLICATION_DATE_CHANGED')
        identities[key]=row['createdAt']
        if not started<=utc(row['fetchedAt'])<=utc(row['collectedAt'])<=exported:
            raise ValueError('SOURCE_OBSERVATION_OUTSIDE_COLLECTION')
        if not since<=utc(row['createdAt'])<before:
            raise ValueError('SOURCE_REVIEW_OUTSIDE_COLLECTOR_WINDOW')
        return key
    for row in jsonl(folder/'revisions.jsonl',files['revisions.jsonl']):
        validate_row(row,manifest['collectionId']); key=identity(row)+(row['revisionSha256'],)
        if key in revisions: raise ValueError('DUPLICATE_SOURCE_REVISION')
        revisions[key]=row['revisionSha256']; revision_counts[row['appId']]+=1
        revision_times.setdefault(row['appId'],[]).append(row['createdAt'])
    observations=set(); observed_revisions=set(); latest={}
    for row in jsonl(folder/'observations.jsonl',files['observations.jsonl']):
        validate_row(row,manifest['collectionId']); key=identity(row)
        if key+(row['revisionSha256'],) not in revisions: raise ValueError('OBSERVATION_REVISION_NOT_PRESERVED')
        observed_revisions.add(key+(row['revisionSha256'],))
        checksum=digest(canonical(row)); observations.add(checksum)
        candidate=(utc(row['updatedAt']),utc(row['collectedAt']))
        previous=latest.get(key)
        if previous is None or candidate>previous[0]: latest[key]=(candidate,{checksum})
        elif candidate==previous[0]: previous[1].add(checksum)
    if observed_revisions!=set(revisions): raise ValueError('EVERY_REVISION_REQUIRES_SOURCE_OBSERVATION')
    rows=[]; current_keys=set(); counts=Counter()
    for row in jsonl(folder/'reviews.jsonl',files['reviews.jsonl']):
        validate_row(row,manifest['collectionId']); key=identity(row); checksum=digest(canonical(row))
        if key in current_keys: raise ValueError('DUPLICATE_CURRENT_SOURCE_REVIEW')
        current_keys.add(key)
        if checksum not in observations or key not in latest or checksum not in latest[key][1]:
            raise ValueError('LATEST_SOURCE_OBSERVATION_REQUIRED')
        counts[row['appId']]+=1; rows.append(row)
    if set(latest)!=current_keys: raise ValueError('EVERY_OBSERVED_REVIEW_REQUIRES_CURRENT_ROW')
    rejected=Counter()
    for row in jsonl(folder/'quarantine.jsonl',files['quarantine.jsonl']):
        if (not isinstance(row,dict) or set(row)!={'page_id','row_index','app_id','reason','source_row_sha256'}
                or row['app_id'] not in app_map or type(row['row_index']) is not int or row['row_index']<0
                or not isinstance(row['reason'],str) or re.fullmatch('[A-Z][A-Z0-9_]{2,100}',row['reason']) is None):
            raise ValueError('METADATA_ONLY_QUARANTINE_REQUIRED')
        valid_uuid(row['page_id']);valid_hash(row['source_row_sha256']);rejected[row['app_id']]+=1
    for ident,app in app_map.items():
        times=revision_times.get(ident,[])
        if (app['uniqueReviews']!=counts[ident] or app['revisions']!=revision_counts[ident]
                or app['quarantined']!=rejected[ident]
                or app['createdAtMin']!=(min(times) if times else None) or app['createdAtMax']!=(max(times) if times else None)):
            raise ValueError('SOURCE_APP_COUNTS_OR_DATES_CHANGED')
    return manifest,rows


def validate_model(model):
    if not isinstance(model,dict) or set(model)!=MODEL_FIELDS or model.get('schema')!=worker.MODEL_SCHEMA:
        raise ValueError('EXPLICIT_MODEL_PROFILE_REQUIRED')
    family=model['family']; settings=model['settings']
    if (family not in worker.FAMILIES or not isinstance(settings,dict)
            or settings.get('outputPolicy') not in worker.POLICIES[family]
            or settings.get('workerSha256')!=worker.file_hash(Path(worker.__file__))
            or settings.get('runtimeCodeSha256')!={name:worker.RUNTIME_PINS[name] for name in worker.FAMILIES[family]}
            or digest(canonical(settings))!=valid_hash(model['settingsSha256'])
            or model['taxonomyVersion']!='v0.6' or not isinstance(model['id'],str)
            or re.fullmatch('[A-Za-z0-9][A-Za-z0-9._:/+\\-]{0,159}',model['id']) is None):
        raise ValueError('UNCHANGED_REGISTERED_MODEL_PROFILE_REQUIRED')
    valid_hash(model['version'])
    parent=family=='STEAMGAUGE_NATIVE'; sigmoid=family=='STEAMGAUGE_HUMAN_HEAD'
    if (model['granularity']!=('PARENT' if parent else 'LEAF')
            or model['labelSchemaSha256']!=(worker.PARENT_SCHEMA if parent else worker.LEAF_SCHEMA)
            or model['decisionKind']!=('NATIVE_SUBJECT_POLARITY' if parent else 'SIGMOID_MULTILABEL' if sigmoid else 'GENERATION_LABELS')):
        raise ValueError('MODEL_LABEL_GRANULARITY_CHANGED')
    threshold=model['threshold']
    if sigmoid:
        if type(threshold) not in (int,float) or not math.isfinite(threshold) or not 0<=threshold<=1:
            raise ValueError('SAVED_SIGMOID_THRESHOLD_REQUIRED')
    elif threshold is not None: raise ValueError('GENERATION_OR_NATIVE_THRESHOLD_MUST_BE_NULL')
    return digest(canonical(model))


def prepare(corpus_folder,model_spec,app_ids,start,end,output,clock=worker.now):
    manifest,source_rows=check_corpus(corpus_folder); selected=list(app_ids)
    if not selected or len(set(selected))!=len(selected): raise ValueError('EXPLICIT_UNIQUE_SELECTED_APPS_REQUIRED')
    for ident in selected: collector.app_id(ident)
    apps={a['appId']:a for a in manifest['apps']}
    if not set(selected)<=set(apps) or any(apps[a]['pages']==0 for a in selected):
        raise ValueError('ACTUAL_COLLECTION_REQUIRED_FOR_SELECTED_APPS')
    lower,upper=utc(start),utc(end)
    source_from=utc(manifest['publicationSince']) if manifest['publicationSince'] else datetime(1970,1,1,tzinfo=timezone.utc)
    if not source_from<=lower<upper<=utc(manifest['asOf']): raise ValueError('JOB_WINDOW_MUST_BE_WITHIN_COLLECTED_QUERY')
    model=read(model_spec); model_key=validate_model(model)
    chosen=sorted((r for r in source_rows if r['appId'] in selected and lower<=utc(r['createdAt'])<upper),
                  key=lambda r:(r['appId'],r['createdAt'],r['reviewId']))
    if len(chosen)>MAX_REVIEWS: raise ValueError('REVIEW_JOB_LIMIT_EXCEEDED_NO_TRUNCATION')
    prepared=clock(); utc(prepared)
    if utc(prepared)<utc(manifest['exportedAt']): raise ValueError('JOB_CANNOT_PRECEDE_SOURCE_EXPORT')
    job_id=str(uuid.uuid4());inputs=[]
    for i,row in enumerate(chosen):
        source={k:row[k] for k in ('createdAt','updatedAt','collectedAt','fetchedAt','votedUp',
            'playtimeAtReviewMinutes','playtimeTotalMinutes','language')}
        source['observationSha256']=digest(canonical(row))
        inputs.append({'schema':'youtopia.review-analysis.input.v1','jobId':job_id,'ordinal':i,
            **{k:row[k] for k in ('appId','reviewId','revisionSha256','textSha256','text')},'source':source})
    payload=''.join(canonical(row)+'\n' for row in inputs).encode('utf-8')
    if len(payload)>MAX_BYTES: raise ValueError('REVIEW_JOB_BYTE_LIMIT_EXCEEDED_NO_TRUNCATION')
    out=Path(output).absolute(); corpus_path=Path(corpus_folder).absolute()
    if (out.exists() or out.is_symlink() or any(p.is_symlink() for p in out.parents) or not out.parent.is_dir()
            or out.is_relative_to(HERE.parent) or out.is_relative_to(corpus_path) or corpus_path.is_relative_to(out)):
        raise ValueError('NEW_PRIVATE_JOB_OUTSIDE_SOURCE_REQUIRED')
    source_proof={'schema':PROVENANCE_SCHEMA,'mode':'COLLECTOR_FILE_EXPORT_NO_DATABASE',
        'collectionId':manifest['collectionId'],'manifestSha256':file_hash(corpus_path/'manifest.json'),
        'files':manifest['files'],'exportedAt':manifest['exportedAt'],
        'observationHashPolicy':'sha256-canonical-complete-collector-row-v1',
        'selectedApps':[apps[a] for a in selected],
        'note':'Source population and dates are collector observations; no DB job or human gold is claimed.'}
    value={'schema':worker.JOB_SCHEMA,'jobId':job_id,'preparedAt':prepared,'appIds':selected,
        'window':{'from':start,'to':end},'modelKey':model_key,'model':model,'count':len(inputs),
        'files':{'inputs.jsonl':{'sha256':digest(payload),'bytes':len(payload),'rows':len(inputs)}},
        'sourceCorpus':source_proof}
    out.mkdir(mode=0o700)
    fd=os.open(out/'inputs.jsonl',os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'wb') as stream:stream.write(payload);stream.flush();os.fsync(stream.fileno())
    worker.write(out/'manifest.json',value)
    worker.write(out/'READY.json',{'schema':worker.JOB_SCHEMA,'manifestSha256':file_hash(out/'manifest.json')})
    return {'status':'PREPARED','jobId':job_id,'modelKey':model_key,'reviews':len(inputs),
        'selectedApps':selected,'databaseUsed':False,'modelLoaded':False,'apiRequests':0,'trainingExecuted':False}


def check_job(folder):
    manifest,rows=worker.validate_job(folder);validate_model(manifest['model'])
    source=manifest.get('sourceCorpus',{})
    if source.get('schema')!=PROVENANCE_SCHEMA or source.get('mode')!='COLLECTOR_FILE_EXPORT_NO_DATABASE':
        raise ValueError('EXPLICIT_FILE_CORPUS_PROVENANCE_REQUIRED')
    return {'status':'INPUTS_VERIFIED_MODEL_NOT_LOADED','jobId':manifest['jobId'],'reviews':len(rows),
        'databaseUsed':False,'modelLoaded':False,'apiRequests':0,'trainingExecuted':False}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage',choices=('corpus-check','prepare','check'),required=True)
    parser.add_argument('--corpus');parser.add_argument('--model-spec');parser.add_argument('--app-ids',nargs='+',type=int)
    parser.add_argument('--from',dest='start');parser.add_argument('--to',dest='end');parser.add_argument('--out')
    args=parser.parse_args(argv)
    try:
        if args.stage=='corpus-check':
            if not args.corpus:raise ValueError('CORPUS_EXPORT_REQUIRED')
            manifest,rows=check_corpus(args.corpus)
            result={'status':'CORPUS_VERIFIED_MODEL_NOT_REQUIRED','reviews':len(rows),
                'apps':manifest['apps'],'manifestSha256':file_hash(Path(args.corpus)/'manifest.json'),
                'databaseUsed':False,'modelLoaded':False,'apiRequests':0,'trainingExecuted':False}
        elif args.stage=='prepare':
            if not all((args.corpus,args.model_spec,args.app_ids,args.start,args.end,args.out)):
                raise ValueError('CORPUS_MODEL_APPS_WINDOW_NEW_OUTPUT_REQUIRED')
            result=prepare(args.corpus,args.model_spec,args.app_ids,args.start,args.end,args.out)
        else:
            if not args.out:raise ValueError('PREPARED_JOB_DIRECTORY_REQUIRED')
            result=check_job(args.out)
        print(canonical(result),flush=True);return 0
    except (OSError,ValueError,KeyError,TypeError) as error:
        code=str(error);code=code if re.fullmatch('[A-Z][A-Z0-9_]{2,120}',code) else 'FILE_ANALYSIS_PREPARATION_FAILED'
        print(canonical({'status':'ERROR','errorCode':code}),file=sys.stderr);return 2


if __name__=='__main__':raise SystemExit(main())
