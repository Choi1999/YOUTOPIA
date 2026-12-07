"""Collect one bounded public review batch and queue it for the verified GPU model.

Only this explicit CLI performs collection/DDL. Imports never contact a source,
database or model. Original source dates and partial coverage remain unchanged.
"""
import argparse
from contextlib import redirect_stderr, redirect_stdout
from datetime import timedelta
import fcntl
import os
from pathlib import Path
import re
import stat
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect_steam_review_corpus as collector
import review_db_pipeline as pipeline
import review_sync_gateway as gateway
import review_sync_main as sync

MAX_PAGES = 100
MAX_REVIEWS_PER_APP = 5000
MAX_TOTAL_REVIEWS = 10000
READER_VIEWS = ('v_published_review_snapshot', 'v_current_review_snapshot', 'v_published_review_game',
    'v_published_review_row', 'v_review_current', 'v_review_daily_activity',
    'v_review_revision_history', 'v_review_collection_scope')


def columns(**groups):
    types = {'uuid': 'uuid', 'text': 'text', 'jsonb': 'jsonb', 'bigint': 'bigint',
             'integer': 'integer', 'boolean': 'boolean', 'date': 'date',
             'timestamp': 'timestamp with time zone', 'float': 'double precision'}
    return {name: types[kind] for kind, names in groups.items() for name in names.split()}


TABLES = {
    'collection_batch': columns(uuid='batch_id collection_id', text='manifest_sha256',
        timestamp='as_of publication_since imported_at', jsonb='manifest'),
    'collection_scope': columns(uuid='batch_id', bigint='app_id', timestamp='window_from window_to',
        text='coverage state', boolean='cursor_exhausted full_history'),
    'collection_checkpoint': columns(uuid='collection_id', bigint='app_id', jsonb='checkpoint', timestamp='observed_at'),
    'review_identity': columns(bigint='app_id', text='review_id', timestamp='created_at first_collected_at last_collected_at'),
    'review_revision': columns(bigint='app_id playtime_at_review_minutes',
        text='review_id revision_sha256 text text_sha256 language', timestamp='created_at updated_at', boolean='voted_up'),
    'review_observation': columns(text='observation_sha256 review_id revision_sha256', uuid='batch_id',
        bigint='app_id playtime_total_minutes', timestamp='collected_at fetched_at', jsonb='source'),
    'review_current': columns(bigint='app_id', text='review_id revision_sha256 observation_sha256',
        timestamp='source_updated_at fetched_at'),
    'label_registry': columns(text='label granularity'),
    'analysis_model': columns(text='model_key granularity', jsonb='spec', timestamp='created_at'),
    'analysis_job': columns(uuid='job_id', text='model_key state input_sha256', jsonb='manifest',
        integer='review_count', timestamp='prepared_at window_from window_to completed_at'),
    'analysis_job_item': columns(uuid='job_id', bigint='app_id', integer='ordinal',
        text='review_id revision_sha256 observation_sha256'),
    'analysis_job_scope': columns(uuid='job_id', bigint='app_id', text='coverage', timestamp='collected_at'),
    'analysis_result': columns(uuid='job_id', bigint='app_id',
        text='review_id revision_sha256 model_key result_sha256 status error_code',
        jsonb='labels parent_labels', timestamp='inferred_at'),
    'publication': columns(uuid='snapshot_id job_id', bigint='app_id', timestamp='generated_at',
        text='snapshot_json snapshot_sha256 coverage'),
    'current_publication': columns(bigint='app_id', uuid='snapshot_id'),
}
VIEWS = {
    'v_review_current': columns(bigint='app_id playtime_at_review_minutes playtime_total_minutes', uuid='batch_id',
        text='review_id revision_sha256 observation_sha256 text text_sha256 language',
        timestamp='created_at updated_at first_collected_at last_collected_at collected_at fetched_at', boolean='voted_up'),
    'v_review_revision_history': columns(bigint='app_id', text='review_id revision_sha256',
        timestamp='created_at updated_at first_collected_at last_collected_at'),
    'v_review_daily_activity': columns(bigint='app_id review_count recommended_reviews not_recommended_reviews',
        date='publication_date_kst', timestamp='last_collected_at'),
    'v_review_collection_scope': columns(uuid='batch_id', bigint='app_id',
        timestamp='window_from window_to as_of imported_at', text='coverage state',
        boolean='cursor_exhausted full_history'),
    'v_current_review_snapshot': columns(bigint='app_id', uuid='snapshot_id'),
    'v_published_review_snapshot': columns(uuid='snapshot_id', bigint='app_id',
        text='snapshot_json snapshot_sha256', boolean='is_current'),
    'v_published_review_game': columns(uuid='snapshot_id', bigint='app_id', jsonb='genres', integer='review_count',
        timestamp='generated_at window_from window_to collected_at', float='threshold',
        text='game_name selection language model_id model_version taxonomy_version label_schema_sha256 quality_status coverage snapshot_sha256'),
    'v_published_review_row': columns(uuid='snapshot_id', bigint='app_id playtime_at_review_minutes playtime_total_minutes',
        text='review_id text text_sha256 status revision_sha256', timestamp='created_at updated_at',
        boolean='voted_up', jsonb='labels'),
}


def require(condition, code):
    if not condition:
        raise ValueError(code)


def query(sql, executor=None):
    try:
        output = pipeline.execute_sql(sql, executor)
        lines = [line for line in output.splitlines() if line.strip()]
        require(len(lines) == 1, 'SYNC_PREPARE_SINGLE_DB_RESULT_REQUIRED')
        return pipeline.parse(lines[0])
    except Exception as error:
        code = gateway.safe_code(error)
        raise ValueError(code if code != 'SYNC_GATEWAY_FAILED' else 'SYNC_PREPARE_DATABASE_FAILED') from None


def game_catalog(app_ids, executor=None):
    games = query("SELECT COALESCE(jsonb_agg(jsonb_build_object('appId',g.app_id,'name',g.steam_name) "
        'ORDER BY g.app_id),\'[]\'::jsonb) FROM service.v_game_catalog g '
        'JOIN collector.steam_ccu_target c ON c.app_id=g.app_id '
        'WHERE g.steam_tracked AND c.active AND g.app_id IN(' + ','.join(map(str, app_ids)) + ');', executor)
    require(isinstance(games, list) and len(games) == len(app_ids)
            and all(isinstance(game, dict) and set(game) == {'appId', 'name'} for game in games)
            and {game['appId'] for game in games} == set(app_ids), 'SYNC_ALL_APPS_MUST_BE_CURRENT_CCU_TARGETS')
    catalog = {'schema': 'youtopia.review-game-catalog.v1',
               'games': [{**game, 'genres': []} for game in games]}
    pipeline.validate_catalog(catalog)
    return catalog


def schema_state(reader_role, executor=None):
    require(isinstance(reader_role, str) and re.fullmatch('[a-z_][a-z0-9_$]{0,62}', reader_role),
            'SYNC_SAFE_READER_ROLE_REQUIRED')
    state = query("SELECT jsonb_build_object('exists',to_regnamespace('youtopia_review') IS NOT NULL,"
        "'readerExists',EXISTS(SELECT 1 FROM pg_roles WHERE rolname=" + pipeline.sql_literal(reader_role) + '));', executor)
    require(isinstance(state, dict) and type(state.get('exists')) is bool
            and state.get('readerExists') is True, 'SYNC_EXISTING_APP_READER_REQUIRED')
    if state['exists']:
        validate_schema(reader_role, executor)
    return state['exists']


def validate_schema(reader_role, executor=None):
    actual = query("""SELECT COALESCE(jsonb_object_agg(c.relname,jsonb_build_object(
 'kind',c.relkind,'columns',(SELECT jsonb_object_agg(a.attname,format_type(a.atttypid,a.atttypmod))
 FROM pg_attribute a WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped))), '{}'::jsonb)
 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname='youtopia_review' AND c.relkind IN('r','p','v','m');""", executor)
    require(isinstance(actual, dict), 'SYNC_REVIEW_SCHEMA_CONTRACT_REQUIRED')
    for kind, relations in (('r', TABLES), ('v', VIEWS)):
        for name, expected in relations.items():
            relation = actual.get(name, {})
            require(isinstance(relation, dict) and relation.get('kind') == kind
                    and isinstance(relation.get('columns'), dict)
                    and all(relation['columns'].get(column) == value for column, value in expected.items()),
                    'SYNC_REVIEW_SCHEMA_CONTRACT_REQUIRED')
    labels = query("SELECT COALESCE(jsonb_agg(jsonb_build_object('label',label,'granularity',granularity)"
                   " ORDER BY granularity,label),'[]'::jsonb) FROM youtopia_review.label_registry;", executor)
    _, leaves, parents = pipeline.registry()
    expected = [{'label': label, 'granularity': level} for level, values in
                (('LEAF', leaves), ('PARENT', parents)) for label in values]
    require(isinstance(labels, list) and len(labels) == len(expected)
            and sorted(labels, key=lambda row: (row['granularity'], row['label'])) ==
            sorted(expected, key=lambda row: (row['granularity'], row['label'])),
            'SYNC_REVIEW_LABEL_DICTIONARY_CHANGED')
    role = pipeline.sql_literal(reader_role)
    ready = query("SELECT jsonb_build_object('readerReady',has_schema_privilege(" + role +
        ",'youtopia_review','USAGE') AND (SELECT count(*)=8 AND bool_and(has_table_privilege(" + role +
        ",c.oid,'SELECT')) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
        "WHERE n.nspname='youtopia_review' AND c.relname IN(" +
        ','.join(pipeline.sql_literal(view) for view in READER_VIEWS) + ')));', executor)
    require(isinstance(ready, dict) and ready.get('readerReady') is True,
            'SYNC_EXISTING_REVIEW_READER_GRANTS_REQUIRED')


def state_directory(path):
    path = Path(path).absolute()
    require(path.is_dir() and not path.is_symlink() and not any(p.is_symlink() for p in path.parents)
            and not path.is_relative_to(Path(__file__).resolve().parent.parent), 'SYNC_PRIVATE_STATE_DIRECTORY_REQUIRED')
    info = path.stat()
    require(info.st_uid in (0, os.geteuid()) and not stat.S_IMODE(info.st_mode) & 0o077,
            'SYNC_PRIVATE_STATE_DIRECTORY_REQUIRED')
    return path


def merge_catalog(path, catalog):
    pipeline.validate_catalog(catalog)
    path = Path(path).absolute()
    require(path.parent.is_dir() and not path.is_symlink() and not any(p.is_symlink() for p in path.parents)
            and not path.is_relative_to(Path(__file__).resolve().parent.parent), 'SYNC_PRIVATE_CATALOG_PATH_REQUIRED')
    parent = path.parent.stat()
    require(parent.st_uid in (0, os.geteuid()) and not stat.S_IMODE(parent.st_mode) & 0o022,
            'SYNC_PROTECTED_CATALOG_DIRECTORY_REQUIRED')
    descriptor = os.open(path.parent / ('.' + path.name + '.lock'), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    temporary = None
    try:
        try: fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: raise ValueError('SYNC_CATALOG_UPDATE_BUSY') from None
        games = {}
        if path.exists():
            sync.protected_file(path)
            existing = pipeline.read(path); pipeline.validate_catalog(existing)
            games.update({game['appId']: game for game in existing['games']})
        games.update({game['appId']: game for game in catalog['games']})
        merged = {'schema': catalog['schema'], 'games': [games[key] for key in sorted(games)]}
        temporary = path.parent / ('.' + path.name + '.tmp-' + uuid.uuid4().hex)
        pipeline.write_new(temporary, pipeline.canonical(merged) + '\n')
        if path.exists(): sync.protected_file(path)
        os.replace(temporary, path); temporary = None
        parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try: os.fsync(parent_fd)
        finally: os.close(parent_fd)
        return merged
    finally:
        if temporary is not None and temporary.exists(): temporary.unlink()
        os.close(descriptor)


def prepare_batch(config, app_ids, days, output, jobs_directory, catalog_output,
                  create_schema_if_missing=False, reader_role='ytp_app_data_ro', executor=None,
                  client=None, utc_clock=collector.now, remote=None):
    require(isinstance(app_ids, list) and 1 <= len(app_ids) <= 20
            and len(set(app_ids)) == len(app_ids), 'SYNC_EXPLICIT_UNIQUE_APPS_REQUIRED')
    apps = sorted(pipeline.app_id(app) for app in app_ids)
    require(type(days) is int and 1 <= days <= 60, 'SYNC_BOUNDED_60_DAY_WINDOW_REQUIRED')
    jobs = state_directory(jobs_directory)
    remote = remote or sync.RemoteStore(config)
    expected = config['expectedModelKey']
    sync.selected_model(remote, expected)  # Verify GPU registration before any DB write.
    catalog = game_catalog(apps, executor)
    exists = schema_state(reader_role, executor)
    require(exists or create_schema_if_missing, 'SYNC_REVIEW_SCHEMA_MISSING_USE_EXPLICIT_FLAG')
    end = utc_clock(); until = collector.instant(end)
    since = collector.instant(end - timedelta(days=days))
    out = pipeline.new_directory(output)
    corpus = out / 'collector'
    collector.prepare(corpus, apps, since, until, utc_clock=utc_clock)
    log = out / 'collection.log'
    fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as capture, redirect_stdout(capture), redirect_stderr(capture):
        status = collector.collect(corpus, client=client, max_pages_per_app=MAX_PAGES,
                                   review_budget_per_app=MAX_REVIEWS_PER_APP, utc_clock=utc_clock)
    collector.write_new(out / 'collection-status.json', status)
    require(all(app['state'] in ('HISTORY_EXHAUSTED', 'WINDOW_BOUND_REACHED')
                and app['errorCode'] is None for app in status['apps']), 'SYNC_SOURCE_COLLECTION_INCOMPLETE')
    require(all(app['uniqueReviews'] <= MAX_REVIEWS_PER_APP for app in status['apps'])
            and sum(app['uniqueReviews'] for app in status['apps']) <= MAX_TOTAL_REVIEWS,
            'SYNC_SOURCE_REVIEW_LIMIT_REVIEW_REQUIRED')
    transfer = out / 'source-transfer'; collector.export(corpus, transfer)
    manifest, checksum = pipeline.corpus(transfer)
    require(manifest['publicationSince'] == since and manifest['asOf'] == until
            and {app['appId'] for app in manifest['apps']} == set(apps), 'SYNC_COLLECTED_SCOPE_CHANGED')
    if not exists:
        pipeline.execute_sql(pipeline.schema_sql(reader_role), executor)
        validate_schema(reader_role, executor)
    ingested = pipeline.ingest_corpus(transfer, out / 'ingest', True, executor)
    merge_catalog(catalog_output, catalog)
    job = jobs / ('batch-' + end.strftime('%Y%m%dT%H%M%S%fZ') + '-' + uuid.uuid4().hex)
    transport_pending = False
    try:
        sent = sync.submit(remote, expected, apps, since, until, job, executor)
        ident = sent['jobId']
    except Exception as error:
        if gateway.safe_code(error) != 'SYNC_TRANSPORT_UNAVAILABLE' or not (job / 'READY.json').is_file():
            raise
        prepared, _ = sync.worker.validate_job(job)
        ident = prepared['jobId']; transport_pending = True
    receipt = {'schema': 'youtopia.review-sync.preparation.v1',
        'status': 'MAIN_DB_JOB_READY_SYNC_RETRY_PENDING' if transport_pending else 'FRESH_SOURCE_JOB_QUEUED_FOR_GPU',
        'appIds': apps, 'window': {'from': since, 'to': until}, 'sourceManifestSha256': checksum,
        'sourceReviews': sum(app['uniqueReviews'] for app in manifest['apps']),
        'apps': [{'appId': app['appId'], 'reviews': app['uniqueReviews'], 'coverage': app['coverage'],
                  'quarantined': app['quarantined']} for app in manifest['apps']],
        'sourceBatchId': ingested['batchId'], 'jobId': ident, 'jobDirectory': str(job),
        'modelKey': expected, 'schemaCreated': not exists, 'modelTransferred': False,
        'trainingExecuted': False, 'paidApiRequests': 0, 'modelInferenceExecuted': False}
    pipeline.write_new(out / 'preparation-receipt.json', pipeline.canonical(receipt) + '\n')
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    parser.add_argument('--app-ids', required=True, nargs='+', type=int)
    parser.add_argument('--days', type=int, default=60)
    parser.add_argument('--out', required=True)
    parser.add_argument('--jobs-dir', required=True)
    parser.add_argument('--catalog-out', required=True)
    parser.add_argument('--create-schema-if-missing', action='store_true')
    parser.add_argument('--reader-role', default='ytp_app_data_ro')
    args = parser.parse_args(argv)
    try:
        result = prepare_batch(sync.read_config(args.config), args.app_ids, args.days, args.out,
            args.jobs_dir, args.catalog_out, args.create_schema_if_missing, args.reader_role)
        print(pipeline.canonical(result), flush=True)
        return 0
    except Exception as error:
        print(pipeline.canonical({'status': 'ERROR', 'errorCode': gateway.safe_code(error)}), flush=True)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
