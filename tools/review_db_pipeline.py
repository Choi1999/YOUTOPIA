"""Canonical review dates and immutable CPU/GPU batches in an isolated schema.

SQL is generated into a new private directory. Database writes require --execute.
The fixed Docker/psql transport never receives passwords or arbitrary shell text.
"""
import argparse
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

SCHEMA = 'youtopia_review'
CORPUS_SCHEMA = 'youtopia.review-corpus.transfer.v1'
ROW_SCHEMA = 'youtopia.review-corpus.row.v1'
MODEL_SCHEMA = 'youtopia.review-model-spec.v1'
JOB_SCHEMA = 'youtopia.review-analysis.job.v1'
RESULTS_SCHEMA = 'youtopia.review-analysis.results.v1'
HASH = re.compile(r'[0-9a-f]{64}')
HERE = Path(__file__).resolve().parent
TAXONOMY = HERE.parent / 'src/main/resources/review-insights-taxonomy-v06.json'
REVISION_FIELDS = ('appId', 'reviewId', 'language', 'text', 'textSha256', 'createdAt',
                   'updatedAt', 'votedUp', 'playtimeAtReviewMinutes')
ROW_FIELDS = set(REVISION_FIELDS) | {'schema', 'collectedAt', 'fetchedAt',
    'playtimeTotalMinutes', 'revisionSha256', 'source'}
SOURCE_FIELDS = {'platform', 'sourceLanguage', 'timestampUnit', 'pageId', 'collectionId'}
STATUSES = {'ANALYZED', 'NO_ASPECT_PREDICTED', 'FAILED', 'ABSTAINED'}
FAMILIES = {'STEAMGAUGE_NATIVE', 'STEAMGAUGE_HUMAN_HEAD', 'QWEN_PUBLIC', 'QWEN_QLORA'}
PSQL = ['docker', 'exec', '--user', 'postgres', '-i', 'youtopia-postgres',
        'psql', '-X', '-w', '-U', 'postgres', '-d', 'youtopia', '-v', 'ON_ERROR_STOP=1', '-qAt']


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode('utf-8')).hexdigest()


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError('DUPLICATE_JSON_FIELD')
        result[key] = value
    return result


def parse(value):
    def reject(_):
        raise ValueError('NONFINITE_JSON')
    return json.loads(value, object_pairs_hook=_pairs, parse_constant=reject)


def regular(path, maximum=None):
    path = Path(path).absolute()
    if (path.is_symlink() or any(p.is_symlink() for p in path.parents) or not path.is_file()
            or (maximum is not None and path.stat().st_size > maximum)):
        raise ValueError('BOUNDED_REGULAR_PRIVATE_FILE_REQUIRED')
    if path.name in ('train.jsonl', 'test.jsonl', 'validation.jsonl', 'source-inventory.jsonl'):
        raise ValueError('TRAINING_GOLD_OR_TEST_INPUT_FORBIDDEN')
    return path


def file_hash(path):
    h = hashlib.sha256()
    with regular(path).open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def read(path):
    return parse(regular(path, 32 * 1024 * 1024).read_text(encoding='utf-8'))


def instant(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z', value):
        raise ValueError('UTC_SOURCE_TIMESTAMP_REQUIRED')
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise ValueError('UTC_SOURCE_TIMESTAMP_REQUIRED') from None
    if result.year < 1970:
        raise ValueError('SOURCE_TIMESTAMP_BEFORE_UNIX_EPOCH')
    return result


def iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def valid_uuid(value):
    if not isinstance(value, str) or str(uuid.UUID(value)) != value:
        raise ValueError('CANONICAL_UUID_REQUIRED')
    return value


def valid_hash(value):
    if not isinstance(value, str) or not HASH.fullmatch(value):
        raise ValueError('SHA256_REQUIRED')
    return value


def app_id(value):
    if type(value) is not int or not 1 <= value <= 4294967295:
        raise ValueError('STEAM_APP_ID_REQUIRED')
    return value


def minutes(value):
    if value is not None and (type(value) is not int or not 0 <= value <= 9223372036854775807):
        raise ValueError('NONNEGATIVE_PLAYTIME_OR_NULL_REQUIRED')


def registry(path=TAXONOMY):
    tax = read(path)
    leaves = [x['leafId'] for x in tax['leaves']]
    labels = [leaf + '::' + polarity for leaf in leaves for polarity in ('긍정', '부정')]
    if (len(leaves) != 73 or len(set(leaves)) != 73 or len(labels) != 146
            or digest(canonical(labels)) != tax['labelSchemaSha256']):
        raise ValueError('FROZEN_146_LABEL_DICTIONARY_REQUIRED')
    parent = list(dict.fromkeys(x.split('.')[0] for x in leaves))
    parents = [name + '::' + polarity for name in parent for polarity in ('긍정', '부정')]
    return tax, labels, parents


def revision_hash(row):
    return digest(canonical({name: row[name] for name in REVISION_FIELDS}))


def validate_row(row, collection_id=None):
    if not isinstance(row, dict) or set(row) != ROW_FIELDS or row.get('schema') != ROW_SCHEMA:
        raise ValueError('EXACT_CORPUS_ROW_CONTRACT_REQUIRED')
    app_id(row['appId'])
    if (not isinstance(row['reviewId'], str) or not re.fullmatch(r'[0-9]{1,40}', row['reviewId'])
            or row['language'] != 'korean' or type(row['votedUp']) is not bool
            or not isinstance(row['text'], str) or not row['text'].strip()
            or len(row['text']) > 50000 or '\x00' in row['text']
            or any(0xD800 <= ord(c) <= 0xDFFF for c in row['text'])):
        raise ValueError('VALID_KOREAN_SOURCE_REVIEW_REQUIRED')
    if digest(row['text']) != valid_hash(row['textSha256']) or revision_hash(row) != valid_hash(row['revisionSha256']):
        raise ValueError('SOURCE_TEXT_OR_REVISION_DIGEST_CHANGED')
    created, updated, collected, fetched = [instant(row[k]) for k in ('createdAt', 'updatedAt', 'collectedAt', 'fetchedAt')]
    for name, value in zip(('createdAt','updatedAt','collectedAt','fetchedAt'), (created,updated,collected,fetched)):
        canonical_time = value.isoformat(timespec='microseconds' if value.microsecond else 'seconds').replace('+00:00','Z')
        if row[name] != canonical_time:
            raise ValueError('CANONICAL_COLLECTOR_SOURCE_TIMESTAMP_REQUIRED')
    if not created <= updated <= fetched <= collected:
        raise ValueError('SOURCE_TIMESTAMP_ORDER_INVALID')
    minutes(row['playtimeAtReviewMinutes']); minutes(row['playtimeTotalMinutes'])
    source = row['source']
    if (not isinstance(source, dict) or set(source) != SOURCE_FIELDS or source.get('platform') != 'STEAM'
            or source.get('sourceLanguage') != 'koreana' or source.get('timestampUnit') != 'unix_seconds'):
        raise ValueError('STEAM_SOURCE_PROVENANCE_REQUIRED')
    valid_uuid(source['pageId']); valid_uuid(source['collectionId'])
    if collection_id is not None and source['collectionId'] != collection_id:
        raise ValueError('SOURCE_COLLECTION_ID_CHANGED')
    return row


def validate_model(model):
    fields = {'schema', 'family', 'id', 'version', 'taxonomyVersion', 'labelSchemaSha256',
              'granularity', 'decisionKind', 'threshold', 'settings', 'settingsSha256'}
    if (not isinstance(model, dict) or set(model) != fields or model['schema'] != MODEL_SCHEMA
            or model['family'] not in FAMILIES or model['taxonomyVersion'] != 'v0.6'
            or not isinstance(model['id'], str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/+-]{0,159}', model['id'])
            or model['granularity'] not in ('LEAF', 'PARENT') or not isinstance(model['settings'], dict)):
        raise ValueError('EXPLICIT_MODEL_SPEC_REQUIRED')
    valid_hash(model['version']); valid_hash(model['settingsSha256'])
    if digest(canonical(model['settings'])) != model['settingsSha256']:
        raise ValueError('MODEL_SETTINGS_DIGEST_CHANGED')
    _, labels, parents = registry()
    expected = digest(canonical(labels if model['granularity'] == 'LEAF' else parents))
    if model['labelSchemaSha256'] != expected:
        raise ValueError('MODEL_LABEL_GRANULARITY_OR_DICTIONARY_CHANGED')
    if model['decisionKind'] == 'SIGMOID_MULTILABEL':
        if (type(model['threshold']) not in (float, int) or not math.isfinite(model['threshold'])
                or not 0 < model['threshold'] < 1):
            raise ValueError('ACTUAL_SIGMOID_THRESHOLD_REQUIRED')
    elif model['decisionKind'] in ('GENERATION_LABELS', 'NATIVE_SUBJECT_POLARITY'):
        if model['threshold'] is not None:
            raise ValueError('NON_SIGMOID_THRESHOLD_MUST_BE_NULL')
    else:
        raise ValueError('EXPLICIT_DECISION_KIND_REQUIRED')
    expected_kind = {
        'STEAMGAUGE_NATIVE': ('PARENT', 'NATIVE_SUBJECT_POLARITY'),
        'STEAMGAUGE_HUMAN_HEAD': ('LEAF', 'SIGMOID_MULTILABEL'),
        'QWEN_PUBLIC': ('LEAF', 'GENERATION_LABELS'),
        'QWEN_QLORA': ('LEAF', 'GENERATION_LABELS'),
    }[model['family']]
    if (model['granularity'], model['decisionKind']) != expected_kind:
        raise ValueError('MODEL_FAMILY_OUTPUT_CONTRACT_CHANGED')
    return digest(canonical(model))


def new_directory(path):
    path = Path(path).absolute()
    if (path.exists() or path.is_symlink() or any(x.is_symlink() for x in path.parents)
            or path.is_relative_to(HERE.parent) or not path.parent.is_dir()):
        raise ValueError('NEW_PRIVATE_OUTPUT_OUTSIDE_SOURCE_REQUIRED')
    path.mkdir(mode=0o700)
    return path


def write_new(path, value):
    payload = value if isinstance(value, bytes) else value.encode('utf-8')
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(payload); stream.flush(); os.fsync(stream.fileno())


def sql_literal(value):
    if not isinstance(value, str) or '\x00' in value:
        raise ValueError('VALID_SQL_TEXT_LITERAL_REQUIRED')
    if '\r' in value or '\n' in value:
        # Text-file readers normalize line endings; carry exact UTF-8 through SQL.
        encoded = base64.b64encode(value.encode('utf-8')).decode('ascii')
        return "convert_from(decode('" + encoded + "','base64'),'UTF8')"
    return "'" + value.replace("'", "''") + "'"


def sql_json(value):
    return sql_literal(canonical(value)) + '::jsonb'


def execute_sql(sql, executor=None):
    """One fixed database/container; raw DB errors never reach shared logs."""
    if executor is not None:
        return executor(sql)
    result = subprocess.run(PSQL, input=sql, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=600, check=False)
    if result.returncode:
        raise ValueError('DATABASE_OPERATION_FAILED_NO_SOURCE_TEXT_LOGGED')
    return result.stdout


def schema_sql(reader_role=None):
    if reader_role is not None and not re.fullmatch(r'[a-z_][a-z0-9_$]{0,62}', reader_role):
        raise ValueError('SAFE_EXISTING_READER_ROLE_REQUIRED')
    _, leaves, parents = registry()
    seed = ',\n'.join('('+sql_literal(label)+','+sql_literal(level)+')' for level, values in
                       [('LEAF', leaves), ('PARENT', parents)] for label in values)
    sql = r'''BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
SET LOCAL standard_conforming_strings=on;
CREATE SCHEMA youtopia_review;
REVOKE ALL ON SCHEMA youtopia_review FROM PUBLIC;
CREATE TABLE youtopia_review.collection_batch (
 batch_id uuid PRIMARY KEY, collection_id uuid NOT NULL, manifest_sha256 text NOT NULL UNIQUE CHECK(manifest_sha256 ~ '^[0-9a-f]{64}$'),
 as_of timestamptz NOT NULL, publication_since timestamptz, manifest jsonb NOT NULL, imported_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE TABLE youtopia_review.collection_scope (
 batch_id uuid NOT NULL REFERENCES youtopia_review.collection_batch, app_id bigint NOT NULL CHECK(app_id>0),
 window_from timestamptz NOT NULL, window_to timestamptz NOT NULL, coverage text NOT NULL CHECK(coverage IN('PARTIAL','COMPLETE_FOR_QUERY')),
 state text NOT NULL, cursor_exhausted boolean NOT NULL, full_history boolean NOT NULL,
 PRIMARY KEY(batch_id,app_id), CHECK(window_from<window_to));
CREATE TABLE youtopia_review.collection_checkpoint (
 collection_id uuid NOT NULL, app_id bigint NOT NULL, checkpoint jsonb NOT NULL, observed_at timestamptz NOT NULL,
 PRIMARY KEY(collection_id,app_id));
CREATE TABLE youtopia_review.review_identity (
 app_id bigint NOT NULL CHECK(app_id>0), review_id text NOT NULL CHECK(review_id ~ '^[0-9]{1,40}$'),
 created_at timestamptz NOT NULL, first_collected_at timestamptz NOT NULL, last_collected_at timestamptz NOT NULL,
 PRIMARY KEY(app_id,review_id));
CREATE TABLE youtopia_review.review_revision (
 app_id bigint NOT NULL, review_id text NOT NULL, revision_sha256 text NOT NULL CHECK(revision_sha256 ~ '^[0-9a-f]{64}$'),
 text text NOT NULL CHECK(length(text)>0), text_sha256 text NOT NULL CHECK(text_sha256 ~ '^[0-9a-f]{64}$'),
 language text NOT NULL CHECK(language='korean'), created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,
 voted_up boolean NOT NULL, playtime_at_review_minutes bigint CHECK(playtime_at_review_minutes>=0),
 PRIMARY KEY(app_id,review_id,revision_sha256), FOREIGN KEY(app_id,review_id) REFERENCES youtopia_review.review_identity,
 CHECK(created_at<=updated_at));
CREATE TABLE youtopia_review.review_observation (
 observation_sha256 text PRIMARY KEY CHECK(observation_sha256 ~ '^[0-9a-f]{64}$'), batch_id uuid NOT NULL REFERENCES youtopia_review.collection_batch,
 app_id bigint NOT NULL, review_id text NOT NULL, revision_sha256 text NOT NULL, collected_at timestamptz NOT NULL,
 fetched_at timestamptz NOT NULL, playtime_total_minutes bigint CHECK(playtime_total_minutes>=0), source jsonb NOT NULL,
 FOREIGN KEY(app_id,review_id,revision_sha256) REFERENCES youtopia_review.review_revision, CHECK(fetched_at<=collected_at),
 UNIQUE(observation_sha256,app_id,review_id,revision_sha256));
CREATE TABLE youtopia_review.review_current (
 app_id bigint NOT NULL, review_id text NOT NULL, revision_sha256 text NOT NULL, observation_sha256 text NOT NULL REFERENCES youtopia_review.review_observation,
 source_updated_at timestamptz NOT NULL, fetched_at timestamptz NOT NULL, PRIMARY KEY(app_id,review_id),
 FOREIGN KEY(app_id,review_id,revision_sha256) REFERENCES youtopia_review.review_revision,
 FOREIGN KEY(observation_sha256,app_id,review_id,revision_sha256) REFERENCES youtopia_review.review_observation(observation_sha256,app_id,review_id,revision_sha256));
CREATE INDEX review_identity_created ON youtopia_review.review_identity(app_id,created_at DESC,review_id);
CREATE INDEX review_revision_updated ON youtopia_review.review_revision(app_id,updated_at DESC,review_id);
CREATE TABLE youtopia_review.label_registry(label text NOT NULL,granularity text NOT NULL,PRIMARY KEY(label,granularity));
INSERT INTO youtopia_review.label_registry(label,granularity) VALUES
''' + seed + r''';
CREATE TABLE youtopia_review.analysis_model (
 model_key text PRIMARY KEY CHECK(model_key ~ '^[0-9a-f]{64}$'), spec jsonb NOT NULL,
 granularity text NOT NULL CHECK(granularity IN('LEAF','PARENT')), created_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE TABLE youtopia_review.analysis_job (
 job_id uuid PRIMARY KEY,model_key text NOT NULL REFERENCES youtopia_review.analysis_model,
 state text NOT NULL CHECK(state IN('PREPARING','READY','IMPORTED')), prepared_at timestamptz NOT NULL,
 window_from timestamptz NOT NULL,window_to timestamptz NOT NULL,input_sha256 text CHECK(input_sha256 ~ '^[0-9a-f]{64}$'),
 manifest jsonb,review_count integer NOT NULL CHECK(review_count>=0),completed_at timestamptz,CHECK(window_from<window_to),UNIQUE(job_id,model_key));
CREATE TABLE youtopia_review.analysis_job_item (
 job_id uuid NOT NULL REFERENCES youtopia_review.analysis_job, ordinal integer NOT NULL CHECK(ordinal>=0),
 app_id bigint NOT NULL,review_id text NOT NULL,revision_sha256 text NOT NULL,
 observation_sha256 text NOT NULL REFERENCES youtopia_review.review_observation,
 PRIMARY KEY(job_id,app_id,review_id),UNIQUE(job_id,ordinal),UNIQUE(job_id,app_id,review_id,revision_sha256),
 FOREIGN KEY(app_id,review_id,revision_sha256) REFERENCES youtopia_review.review_revision,
 FOREIGN KEY(observation_sha256,app_id,review_id,revision_sha256) REFERENCES youtopia_review.review_observation(observation_sha256,app_id,review_id,revision_sha256));
CREATE TABLE youtopia_review.analysis_job_scope (
 job_id uuid NOT NULL REFERENCES youtopia_review.analysis_job,app_id bigint NOT NULL,
 coverage text NOT NULL CHECK(coverage IN('PARTIAL','COMPLETE_FOR_QUERY')),collected_at timestamptz,
 PRIMARY KEY(job_id,app_id));
CREATE TABLE youtopia_review.analysis_result (
 job_id uuid NOT NULL,app_id bigint NOT NULL,review_id text NOT NULL,revision_sha256 text NOT NULL,
 model_key text NOT NULL REFERENCES youtopia_review.analysis_model, result_sha256 text NOT NULL,
 status text NOT NULL CHECK(status IN('ANALYZED','NO_ASPECT_PREDICTED','FAILED','ABSTAINED')),
 labels jsonb NOT NULL CHECK(jsonb_typeof(labels)='array'), parent_labels jsonb NOT NULL CHECK(jsonb_typeof(parent_labels)='array'),
 inferred_at timestamptz NOT NULL,error_code text,PRIMARY KEY(job_id,app_id,review_id),
 FOREIGN KEY(job_id,app_id,review_id,revision_sha256) REFERENCES youtopia_review.analysis_job_item(job_id,app_id,review_id,revision_sha256),
 FOREIGN KEY(job_id,model_key) REFERENCES youtopia_review.analysis_job(job_id,model_key),
 CHECK((status='ANALYZED' AND (jsonb_array_length(labels)>0 OR jsonb_array_length(parent_labels)>0) AND error_code IS NULL)
 OR(status='NO_ASPECT_PREDICTED' AND labels='[]'::jsonb AND parent_labels='[]'::jsonb AND error_code IS NULL)
 OR(status IN('FAILED','ABSTAINED') AND labels='[]'::jsonb AND parent_labels='[]'::jsonb AND error_code IS NOT NULL)));
CREATE TABLE youtopia_review.publication (
 snapshot_id uuid PRIMARY KEY,job_id uuid NOT NULL REFERENCES youtopia_review.analysis_job,app_id bigint NOT NULL,
 generated_at timestamptz NOT NULL,snapshot_json text NOT NULL,snapshot_sha256 text NOT NULL CHECK(snapshot_sha256 ~ '^[0-9a-f]{64}$'),
 coverage text NOT NULL CHECK(coverage IN('PARTIAL','COMPLETE_FOR_QUERY')),
 CHECK((snapshot_json::jsonb->>'snapshotId')::uuid=snapshot_id),CHECK((snapshot_json::jsonb->'game'->>'appId')::bigint=app_id),
 CHECK(encode(sha256(convert_to(snapshot_json,'UTF8')),'hex')=snapshot_sha256));
CREATE TABLE youtopia_review.current_publication (
 app_id bigint PRIMARY KEY,snapshot_id uuid NOT NULL REFERENCES youtopia_review.publication);
CREATE FUNCTION youtopia_review.reject_immutable_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'IMMUTABLE_REVIEW_HISTORY_OR_PUBLICATION'; END $$;
CREATE TRIGGER immutable_revision BEFORE UPDATE OR DELETE ON youtopia_review.review_revision FOR EACH ROW EXECUTE FUNCTION youtopia_review.reject_immutable_change();
CREATE TRIGGER immutable_observation BEFORE UPDATE OR DELETE ON youtopia_review.review_observation FOR EACH ROW EXECUTE FUNCTION youtopia_review.reject_immutable_change();
CREATE TRIGGER immutable_result BEFORE UPDATE OR DELETE ON youtopia_review.analysis_result FOR EACH ROW EXECUTE FUNCTION youtopia_review.reject_immutable_change();
CREATE TRIGGER immutable_publication BEFORE UPDATE OR DELETE ON youtopia_review.publication FOR EACH ROW EXECUTE FUNCTION youtopia_review.reject_immutable_change();
CREATE TRIGGER immutable_model BEFORE UPDATE OR DELETE ON youtopia_review.analysis_model FOR EACH ROW EXECUTE FUNCTION youtopia_review.reject_immutable_change();
CREATE TRIGGER immutable_job_item BEFORE UPDATE OR DELETE ON youtopia_review.analysis_job_item FOR EACH ROW EXECUTE FUNCTION youtopia_review.reject_immutable_change();
CREATE TRIGGER immutable_job_scope BEFORE UPDATE OR DELETE ON youtopia_review.analysis_job_scope FOR EACH ROW EXECUTE FUNCTION youtopia_review.reject_immutable_change();
CREATE TRIGGER immutable_collection_batch BEFORE UPDATE OR DELETE ON youtopia_review.collection_batch FOR EACH ROW EXECUTE FUNCTION youtopia_review.reject_immutable_change();
CREATE TRIGGER immutable_collection_scope BEFORE UPDATE OR DELETE ON youtopia_review.collection_scope FOR EACH ROW EXECUTE FUNCTION youtopia_review.reject_immutable_change();
CREATE VIEW youtopia_review.v_review_current AS
 SELECT c.app_id,c.review_id,c.revision_sha256,c.observation_sha256,r.text,r.text_sha256,r.language,r.created_at,r.updated_at,
 i.first_collected_at,i.last_collected_at,o.collected_at,o.fetched_at,r.voted_up,r.playtime_at_review_minutes,o.playtime_total_minutes,o.batch_id
 FROM youtopia_review.review_current c JOIN youtopia_review.review_identity i USING(app_id,review_id)
 JOIN youtopia_review.review_revision r USING(app_id,review_id,revision_sha256)
 JOIN youtopia_review.review_observation o ON o.observation_sha256=c.observation_sha256;
CREATE VIEW youtopia_review.v_review_revision_history AS
 SELECT r.*,i.first_collected_at,i.last_collected_at FROM youtopia_review.review_revision r JOIN youtopia_review.review_identity i USING(app_id,review_id);
CREATE VIEW youtopia_review.v_review_daily_activity AS
 SELECT app_id,(created_at AT TIME ZONE 'Asia/Seoul')::date AS publication_date_kst,count(*) AS review_count,
 count(*) FILTER(WHERE voted_up) AS recommended_reviews,count(*) FILTER(WHERE NOT voted_up) AS not_recommended_reviews,
 max(last_collected_at) AS last_collected_at FROM youtopia_review.v_review_current GROUP BY app_id,(created_at AT TIME ZONE 'Asia/Seoul')::date;
CREATE VIEW youtopia_review.v_review_collection_scope AS
 SELECT s.*,b.as_of,b.imported_at FROM youtopia_review.collection_scope s JOIN youtopia_review.collection_batch b USING(batch_id);
CREATE VIEW youtopia_review.v_current_review_snapshot AS SELECT app_id,snapshot_id FROM youtopia_review.current_publication;
CREATE VIEW youtopia_review.v_published_review_snapshot AS
 SELECT p.snapshot_id,p.app_id,p.snapshot_json,p.snapshot_sha256,(c.snapshot_id=p.snapshot_id) AS is_current
 FROM youtopia_review.publication p LEFT JOIN youtopia_review.current_publication c ON c.app_id=p.app_id;
CREATE VIEW youtopia_review.v_published_review_game AS
 SELECT p.snapshot_id,p.generated_at,p.app_id,p.snapshot_json::jsonb->'game'->>'name' AS game_name,
 p.snapshot_json::jsonb->'game'->'genres' AS genres,
 (p.snapshot_json::jsonb->'window'->>'from')::timestamptz AS window_from,(p.snapshot_json::jsonb->'window'->>'to')::timestamptz AS window_to,
 (p.snapshot_json::jsonb->'source'->>'collectedAt')::timestamptz AS collected_at,
 p.snapshot_json::jsonb->'source'->>'selection' AS selection,'korean'::text AS language,
 p.snapshot_json::jsonb->'model'->>'id' AS model_id,p.snapshot_json::jsonb->'model'->>'version' AS model_version,
 p.snapshot_json::jsonb->'model'->>'taxonomyVersion' AS taxonomy_version,p.snapshot_json::jsonb->'model'->>'labelSchemaSha256' AS label_schema_sha256,
 (p.snapshot_json::jsonb->'model'->>'threshold')::double precision AS threshold,'EXPERIMENTAL'::text AS quality_status,
 jsonb_array_length(p.snapshot_json::jsonb->'reviews') AS review_count,p.coverage,p.snapshot_sha256
 FROM youtopia_review.publication p;
CREATE VIEW youtopia_review.v_published_review_row AS
 SELECT p.snapshot_id,p.app_id,r->>'reviewId' AS review_id,r->>'text' AS text,r->>'textSha256' AS text_sha256,
 (r->>'createdAt')::timestamptz AS created_at,(r->>'updatedAt')::timestamptz AS updated_at,(r->>'votedUp')::boolean AS voted_up,
 (r->>'playtimeAtReviewMinutes')::bigint AS playtime_at_review_minutes,(r->>'playtimeTotalMinutes')::bigint AS playtime_total_minutes,
 r->>'status' AS status,r->'labels' AS labels,i.revision_sha256 FROM youtopia_review.publication p
 CROSS JOIN LATERAL jsonb_array_elements(p.snapshot_json::jsonb->'reviews') AS v(r)
 JOIN youtopia_review.analysis_job_item i ON i.job_id=p.job_id AND i.app_id=p.app_id AND i.review_id=(r->>'reviewId');
REVOKE ALL ON ALL TABLES IN SCHEMA youtopia_review FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA youtopia_review FROM PUBLIC;
'''
    if reader_role:
        sql += 'GRANT USAGE ON SCHEMA youtopia_review TO ' + reader_role + ';\n'
        sql += 'GRANT SELECT ON ' + ','.join(SCHEMA+'.'+v for v in (
            'v_published_review_snapshot','v_current_review_snapshot','v_published_review_game','v_published_review_row',
            'v_review_current','v_review_daily_activity','v_review_revision_history','v_review_collection_scope')) + ' TO ' + reader_role + ';\n'
    return sql + 'COMMIT;\n'


def corpus(root):
    root = Path(root).absolute()
    manifest = read(root / 'manifest.json'); ready = read(root / 'READY.json')
    checksum = file_hash(root / 'manifest.json')
    if (manifest.get('schema') != CORPUS_SCHEMA or ready.get('schema') != CORPUS_SCHEMA
            or ready.get('manifestSha256') != checksum or manifest.get('atomicSourceSnapshot') is not False
            or manifest.get('apiKeyUsed') is not False or manifest.get('gpuUsed') is not False):
        raise ValueError('SEALED_CORPUS_TRANSFER_REQUIRED')
    valid_uuid(manifest['collectionId']); end = instant(manifest['asOf'])
    if instant(manifest['publicationBefore']) != end:
        raise ValueError('CORPUS_PUBLICATION_CUTOFF_CHANGED')
    start = instant(manifest['publicationSince']) if manifest['publicationSince'] else datetime(1970, 1, 1, tzinfo=timezone.utc)
    if start >= end:
        raise ValueError('CORPUS_PUBLICATION_WINDOW_INVALID')
    apps = manifest.get('apps')
    if not isinstance(apps, list) or not apps or len({a.get('appId') for a in apps}) != len(apps):
        raise ValueError('EXPLICIT_UNIQUE_CORPUS_APPS_REQUIRED')
    for app in apps:
        app_id(app['appId'])
        if (app.get('coverage') not in ('PARTIAL', 'COMPLETE_FOR_QUERY')
                or type(app.get('cursorExhausted')) is not bool or type(app.get('fullHistory')) is not bool
                or not isinstance(app.get('state'), str)
                or any(type(app.get(name)) is not int or app[name]<0 for name in ('pages','uniqueReviews','revisions','quarantined'))):
            raise ValueError('EXPLICIT_CORPUS_COVERAGE_REQUIRED')
        if app['coverage'] == 'COMPLETE_FOR_QUERY' and (
                app.get('quarantined') != 0 or app['pages']==0 or not (app['cursorExhausted'] or
                (manifest['publicationSince'] is not None and app.get('createdOrderVerified') is True
                 and app['state'] == 'WINDOW_BOUND_REACHED'))):
            raise ValueError('UNSUPPORTED_COLLECTION_COMPLETENESS_CLAIM')
        if app['fullHistory'] and not (app['cursorExhausted'] and manifest['publicationSince'] is None):
            raise ValueError('LIMITED_WINDOW_IS_NOT_FULL_HISTORY')
    files = manifest.get('files', {})
    expected = {'reviews.jsonl', 'revisions.jsonl', 'observations.jsonl', 'quarantine.jsonl'}
    if not isinstance(files, dict) or set(files) != expected:
        raise ValueError('EXACT_CORPUS_TRANSFER_FILES_REQUIRED')
    for name, info in files.items():
        p = regular(root / name)
        if (not isinstance(info, dict) or p.stat().st_size != info.get('bytes')
                or file_hash(p) != info.get('sha256') or type(info.get('rows')) is not int or info['rows'] < 0):
            raise ValueError('SEALED_CORPUS_MEMBER_CHANGED')
    return manifest, checksum


def iter_corpus_rows(root, manifest):
    """Observations retain playtime drift; revisions/reviews are verified separately."""
    apps = {a['appId'] for a in manifest['apps']}
    for name in ('revisions.jsonl', 'reviews.jsonl', 'observations.jsonl'):
        count = 0
        with regular(Path(root) / name).open(encoding='utf-8') as stream:
            for line in stream:
                if not line.strip():
                    raise ValueError('BLANK_CORPUS_ROW_FORBIDDEN')
                row = validate_row(parse(line), manifest['collectionId'])
                if row['appId'] not in apps or not (instant(manifest['publicationSince']) if manifest['publicationSince'] else
                        datetime(1970, 1, 1, tzinfo=timezone.utc)) <= instant(row['createdAt']) < instant(manifest['asOf']):
                    raise ValueError('CORPUS_ROW_OUTSIDE_DECLARED_SCOPE')
                count += 1
                yield row
        if count != manifest['files'][name]['rows']:
            raise ValueError('CORPUS_DECLARED_ROW_COUNT_CHANGED')


def ingest_row_sql(batch_id, row):
    validate_row(row)
    app, review, revision = row['appId'], sql_literal(row['reviewId']), sql_literal(row['revisionSha256'])
    created, updated, collected, fetched = [sql_literal(row[k])+'::timestamptz' for k in ('createdAt','updatedAt','collectedAt','fetchedAt')]
    at_review = 'NULL' if row['playtimeAtReviewMinutes'] is None else str(row['playtimeAtReviewMinutes'])
    total = 'NULL' if row['playtimeTotalMinutes'] is None else str(row['playtimeTotalMinutes'])
    observation = sql_literal(digest(canonical(row)))
    return f'''DO $review_date_guard$ BEGIN
 IF EXISTS(SELECT 1 FROM {SCHEMA}.review_identity WHERE app_id={app} AND review_id={review} AND created_at<>{created})
 THEN RAISE EXCEPTION 'ORIGINAL_PUBLICATION_DATE_CHANGED'; END IF;
END $review_date_guard$;
INSERT INTO {SCHEMA}.review_identity VALUES({app},{review},{created},{collected},{collected})
 ON CONFLICT(app_id,review_id) DO UPDATE SET first_collected_at=LEAST({SCHEMA}.review_identity.first_collected_at,EXCLUDED.first_collected_at),
 last_collected_at=GREATEST({SCHEMA}.review_identity.last_collected_at,EXCLUDED.last_collected_at);
INSERT INTO {SCHEMA}.review_revision VALUES({app},{review},{revision},{sql_literal(row['text'])},{sql_literal(row['textSha256'])},'korean',
 {created},{updated},{str(row['votedUp']).lower()},{at_review}) ON CONFLICT DO NOTHING;
INSERT INTO {SCHEMA}.review_observation VALUES({observation},{sql_literal(batch_id)}::uuid,{app},{review},{revision},{collected},{fetched},{total},{sql_json(row['source'])}) ON CONFLICT DO NOTHING;
INSERT INTO {SCHEMA}.review_current VALUES({app},{review},{revision},{observation},{updated},{fetched})
 ON CONFLICT(app_id,review_id) DO UPDATE SET revision_sha256=EXCLUDED.revision_sha256,observation_sha256=EXCLUDED.observation_sha256,
 source_updated_at=EXCLUDED.source_updated_at,fetched_at=EXCLUDED.fetched_at
 WHERE (EXCLUDED.source_updated_at,EXCLUDED.fetched_at,EXCLUDED.observation_sha256)>
 ({SCHEMA}.review_current.source_updated_at,{SCHEMA}.review_current.fetched_at,{SCHEMA}.review_current.observation_sha256);
'''


def ingest_corpus(root, output, execute=False, executor=None):
    manifest, checksum = corpus(root)
    out = new_directory(output)
    batch = str(uuid.uuid5(uuid.NAMESPACE_URL, 'youtopia-review-corpus:' + checksum))
    sql_path = out / 'ingest.sql'; count = 0
    fd = os.open(sql_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        stream.write('BEGIN;\nSET LOCAL standard_conforming_strings=on;\nSET LOCAL lock_timeout=\'5s\';\n')
        since = 'NULL' if manifest['publicationSince'] is None else sql_literal(manifest['publicationSince'])+'::timestamptz'
        stream.write(f'INSERT INTO {SCHEMA}.collection_batch(batch_id,collection_id,manifest_sha256,as_of,publication_since,manifest) VALUES('
                     f'{sql_literal(batch)}::uuid,{sql_literal(manifest["collectionId"])}::uuid,{sql_literal(checksum)},'
                     f'{sql_literal(manifest["asOf"])}::timestamptz,{since},{sql_json(manifest)}) ON CONFLICT DO NOTHING;\n')
        for app in manifest['apps']:
            start = manifest['publicationSince'] or '1970-01-01T00:00:00Z'
            stream.write(f'INSERT INTO {SCHEMA}.collection_scope VALUES({sql_literal(batch)}::uuid,{app["appId"]},'
                         f'{sql_literal(start)}::timestamptz,{sql_literal(manifest["asOf"])}::timestamptz,'
                         f'{sql_literal(app["coverage"])},{sql_literal(app["state"])},{str(app["cursorExhausted"]).lower()},'
                         f'{str(app["fullHistory"]).lower()}) ON CONFLICT DO NOTHING;\n')
            stream.write(f'INSERT INTO {SCHEMA}.collection_checkpoint VALUES({sql_literal(manifest["collectionId"])}::uuid,'
                         f'{app["appId"]},{sql_json(app)},{sql_literal(manifest["exportedAt"])}::timestamptz) '
                         f'ON CONFLICT(collection_id,app_id) DO UPDATE SET checkpoint=EXCLUDED.checkpoint,observed_at=EXCLUDED.observed_at '
                         f'WHERE EXCLUDED.observed_at>{SCHEMA}.collection_checkpoint.observed_at;\n')
        for row in iter_corpus_rows(root, manifest):
            stream.write(ingest_row_sql(batch, row)); count += 1
        stream.write('COMMIT;\n'); stream.flush(); os.fsync(stream.fileno())
    receipt = {'schema': 'youtopia.review-db-ingest.v1', 'batchId': batch, 'sourceManifestSha256': checksum,
               'observationStatements': count, 'sqlSha256': file_hash(sql_path), 'databaseExecuted': False}
    if execute:
        execute_sql(sql_path.read_text(), executor); receipt['databaseExecuted'] = True
    write_new(out / 'receipt.json', canonical(receipt)+'\n')
    return receipt


def _query_json(sql, executor=None):
    output = execute_sql(sql, executor)
    lines = [x for x in output.splitlines() if x.strip()]
    if len(lines) != 1:
        raise ValueError('EXACT_SINGLE_DATABASE_JSON_RESULT_REQUIRED')
    return parse(lines[0])


def _sql_source_instant(column):
    # Reproduce collector.instant exactly; .000000 must not change revision SHA.
    return "regexp_replace(to_char("+column+" AT TIME ZONE 'UTC','YYYY-MM-DD\"T\"HH24:MI:SS.US'), '\\.000000$', '')||'Z'"


def _job_db(job_id, executor=None):
    valid_uuid(job_id)
    return _query_json(f'''SELECT jsonb_build_object('jobId',j.job_id,'modelKey',j.model_key,'model',m.spec,
 'state',j.state,'preparedAt',to_char(j.prepared_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
 'window',jsonb_build_object('from',to_char(j.window_from AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
 'to',to_char(j.window_to AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"')),
 'inputSha256',j.input_sha256,'manifest',j.manifest,'completedAt',CASE WHEN j.completed_at IS NULL THEN NULL ELSE {_sql_source_instant('j.completed_at')} END,
 'rows',COALESCE((SELECT jsonb_agg(jsonb_build_object(
 'schema','youtopia.review-analysis.input.v1','jobId',i.job_id,'ordinal',i.ordinal,'appId',i.app_id,'reviewId',i.review_id,
 'revisionSha256',i.revision_sha256,'textSha256',r.text_sha256,'text',r.text,'source',jsonb_build_object(
 'createdAt',{_sql_source_instant('r.created_at')},
 'updatedAt',{_sql_source_instant('r.updated_at')},
 'collectedAt',{_sql_source_instant('o.collected_at')},
 'fetchedAt',{_sql_source_instant('o.fetched_at')},
 'votedUp',r.voted_up,'playtimeAtReviewMinutes',r.playtime_at_review_minutes,'playtimeTotalMinutes',o.playtime_total_minutes,
 'language',r.language,'observationSha256',o.observation_sha256)) ORDER BY i.ordinal)
 FROM {SCHEMA}.analysis_job_item i JOIN {SCHEMA}.review_revision r USING(app_id,review_id,revision_sha256)
 JOIN {SCHEMA}.review_observation o ON o.observation_sha256=i.observation_sha256 WHERE i.job_id=j.job_id),'[]'::jsonb))
 FROM {SCHEMA}.analysis_job j JOIN {SCHEMA}.analysis_model m USING(model_key) WHERE j.job_id={sql_literal(job_id)}::uuid;''', executor)


def export_job(apps, start, end, model, output, execute=False, executor=None):
    apps = sorted(set(app_id(x) for x in apps))
    if not apps or not instant(start) < instant(end) or instant(end)-instant(start)>timedelta(days=62):
        raise ValueError('EXPLICIT_APPS_AND_BOUNDED_62_DAY_JOB_REQUIRED')
    model_key = validate_model(model); out = new_directory(output)
    job = str(uuid.uuid4()); prepared = iso(datetime.now(timezone.utc))
    sql = f'''BEGIN ISOLATION LEVEL REPEATABLE READ;
SET LOCAL standard_conforming_strings=on;
INSERT INTO {SCHEMA}.analysis_model(model_key,spec,granularity) VALUES({sql_literal(model_key)},{sql_json(model)},{sql_literal(model['granularity'])}) ON CONFLICT DO NOTHING;
INSERT INTO {SCHEMA}.analysis_job(job_id,model_key,state,prepared_at,window_from,window_to,review_count)
VALUES({sql_literal(job)}::uuid,{sql_literal(model_key)},'PREPARING',{sql_literal(prepared)}::timestamptz,
 {sql_literal(start)}::timestamptz,{sql_literal(end)}::timestamptz,0);
INSERT INTO {SCHEMA}.analysis_job_item(job_id,ordinal,app_id,review_id,revision_sha256,observation_sha256)
 SELECT {sql_literal(job)}::uuid,(row_number() OVER(ORDER BY app_id,created_at,review_id)-1)::integer,
 app_id,review_id,revision_sha256,observation_sha256 FROM {SCHEMA}.v_review_current
 WHERE app_id IN({','.join(map(str,apps))}) AND created_at>={sql_literal(start)}::timestamptz AND created_at<{sql_literal(end)}::timestamptz;
UPDATE {SCHEMA}.analysis_job SET review_count=(SELECT count(*) FROM {SCHEMA}.analysis_job_item WHERE job_id={sql_literal(job)}::uuid) WHERE job_id={sql_literal(job)}::uuid;
INSERT INTO {SCHEMA}.analysis_job_scope(job_id,app_id,coverage,collected_at)
 SELECT {sql_literal(job)}::uuid,x.app_id,
 CASE WHEN EXISTS(SELECT 1 FROM {SCHEMA}.collection_scope s WHERE s.app_id=x.app_id AND s.coverage='COMPLETE_FOR_QUERY'
 AND s.window_from<={sql_literal(start)}::timestamptz AND s.window_to>={sql_literal(end)}::timestamptz)
 THEN 'COMPLETE_FOR_QUERY' ELSE 'PARTIAL' END,
 GREATEST((SELECT max((b.manifest->>'exportedAt')::timestamptz) FROM {SCHEMA}.collection_scope s
 JOIN {SCHEMA}.collection_batch b USING(batch_id)
 CROSS JOIN LATERAL jsonb_array_elements(b.manifest->'apps') AS a(value)
 WHERE s.app_id=x.app_id AND (a.value->>'appId')::bigint=x.app_id AND (a.value->>'pages')::integer>0),
 (SELECT max(o.collected_at) FROM {SCHEMA}.analysis_job_item i JOIN {SCHEMA}.review_observation o USING(observation_sha256)
 WHERE i.job_id={sql_literal(job)}::uuid AND i.app_id=x.app_id))
 FROM unnest(ARRAY[{','.join(map(str,apps))}]::bigint[]) x(app_id);
COMMIT;
'''
    write_new(out / 'prepare-job.sql', sql)
    write_new(out / 'job-plan.json', canonical({'jobId': job, 'modelKey': model_key, 'appIds': apps, 'databaseExecuted': execute})+'\n')
    if not execute:
        return {'jobId': job, 'status': 'PLAN_ONLY', 'databaseExecuted': False}
    execute_sql(sql, executor)
    saved = _job_db(job, executor)
    if saved is None or saved.get('model') != model or saved.get('state') != 'PREPARING':
        raise ValueError('PREPARED_DATABASE_JOB_CHANGED')
    payload = ''.join(canonical(row)+'\n' for row in saved['rows']).encode('utf-8')
    write_new(out / 'inputs.jsonl', payload)
    manifest = {'schema': JOB_SCHEMA, 'jobId': job, 'preparedAt': saved['preparedAt'], 'window': saved['window'], 'appIds': apps,
                'modelKey': model_key, 'model': model, 'count': len(saved['rows']),
                'files': {'inputs.jsonl': {'sha256': digest(payload), 'bytes': len(payload), 'rows': len(saved['rows'])}}}
    write_new(out / 'manifest.json', canonical(manifest)+'\n')
    finalize = f'''BEGIN; UPDATE {SCHEMA}.analysis_job SET state='READY',input_sha256={sql_literal(digest(payload))},manifest={sql_json(manifest)}
 WHERE job_id={sql_literal(job)}::uuid AND state='PREPARING'; COMMIT;'''
    write_new(out / 'finalize-job.sql', finalize); execute_sql(finalize, executor)
    confirmation = _job_db(job, executor)
    if confirmation is None or confirmation.get('state') != 'READY' or confirmation.get('inputSha256') != digest(payload):
        raise ValueError('DATABASE_JOB_READY_SEAL_NOT_CONFIRMED')
    write_new(out / 'READY.json', canonical({'schema': JOB_SCHEMA, 'manifestSha256': file_hash(out/'manifest.json')})+'\n')
    return {'jobId': job, 'status': 'READY', 'reviews': len(saved['rows']), 'modelKey': model_key,
            'databaseExecuted': True, 'modelExecuted': False}


def validate_result(row, expected, model, model_key):
    fields = {'schema','jobId','ordinal','appId','reviewId','revisionSha256','textSha256','modelKey',
              'status','labels','parentLabels','inferredAt','errorCode'}
    if not isinstance(row, dict) or set(row) != fields or row['schema'] != 'youtopia.review-analysis.result.v1':
        raise ValueError('EXACT_ANALYSIS_RESULT_CONTRACT_REQUIRED')
    if type(row['ordinal']) is not int or type(row['appId']) is not int:
        raise ValueError('EXACT_RESULT_SOURCE_ID_TYPES_REQUIRED')
    if any(row[name] != expected[name] for name in ('jobId','ordinal','appId','reviewId','revisionSha256','textSha256')) or row['modelKey'] != model_key:
        raise ValueError('RESULT_SOURCE_REVISION_OR_MODEL_CHANGED')
    _, allowed, parent_allowed = registry()
    for field, values in [('labels', allowed), ('parentLabels', parent_allowed)]:
        labels = row[field]
        if (not isinstance(labels, list) or any(not isinstance(x, str) for x in labels)
                or len(set(labels)) != len(labels) or not set(labels) <= set(values)):
            raise ValueError('REGISTERED_INDEPENDENT_POLARITY_LABELS_REQUIRED')
    if model['granularity'] == 'PARENT':
        if row['labels']:
            raise ValueError('PARENT_MODEL_CANNOT_INVENT_LEAF_LABELS')
    else:
        projection = {label.split('.')[0]+'::'+label.split('::')[-1] for label in row['labels']}
        if set(row['parentLabels']) != projection:
            raise ValueError('LEAF_TO_PARENT_POLARITY_PROJECTION_CHANGED')
    if row['status'] not in STATUSES:
        raise ValueError('EXPLICIT_ANALYSIS_STATUS_REQUIRED')
    present = bool(row['labels'] or row['parentLabels'])
    if row['status'] == 'ANALYZED':
        if not present or row['errorCode'] is not None:
            raise ValueError('ANALYZED_REQUIRES_PREDICTION_AND_NO_ERROR')
    elif row['status'] == 'NO_ASPECT_PREDICTED':
        if present or row['errorCode'] is not None:
            raise ValueError('EMPTY_PREDICTION_MUST_BE_EXPLICIT')
    elif present or not isinstance(row['errorCode'], str) or not re.fullmatch(r'[A-Z][A-Z0-9_]{2,100}', row['errorCode']):
        raise ValueError('FAILURE_OR_ABSTENTION_IS_NOT_NEGATIVE_GOLD')
    instant(row['inferredAt'])
    return row


def load_results(root, saved):
    root = Path(root).absolute(); manifest = read(root / 'manifest.json'); ready = read(root / 'READY.json')
    if (manifest.get('schema') != RESULTS_SCHEMA or ready.get('schema') != RESULTS_SCHEMA
            or ready.get('manifestSha256') != file_hash(root/'manifest.json')
            or manifest.get('jobId') != saved['jobId'] or manifest.get('modelKey') != saved['modelKey']
            or manifest.get('model') != saved['model'] or manifest.get('inputSha256') != saved['inputSha256']
            or manifest.get('trainingExecuted') is not False or type(manifest.get('apiRequests')) is not int
            or manifest.get('apiRequests') != 0
            or set(manifest.get('files', {})) != {'results.jsonl'}):
        raise ValueError('SEALED_RESULT_JOB_MODEL_OR_INPUT_CHANGED')
    member = manifest['files']['results.jsonl']; path = regular(root/'results.jsonl')
    if path.stat().st_size != member.get('bytes') or file_hash(path) != member.get('sha256'):
        raise ValueError('SEALED_RESULT_ROWS_CHANGED')
    rows = [parse(line) for line in path.read_text().splitlines() if line.strip()]
    expected = saved['rows']
    if len(rows) != len(expected) or len(rows) != member.get('rows'):
        raise ValueError('EVERY_JOB_REVIEW_REQUIRES_EXPLICIT_RESULT_STATUS')
    for row, source in zip(rows, expected):
        validate_result(row, source, saved['model'], saved['modelKey'])
        if instant(row['inferredAt']) < instant(saved['preparedAt']):
            raise ValueError('RESULT_CANNOT_PRECEDE_JOB_PREPARATION')
    return manifest, rows


def import_results(root, job_id, output, execute=False, executor=None):
    saved = _job_db(job_id, executor)
    if saved is None or saved.get('state') not in ('READY','IMPORTED'):
        raise ValueError('READY_DATABASE_JOB_REQUIRED')
    if validate_model(saved['model']) != saved['modelKey']:
        raise ValueError('DATABASE_MODEL_SPEC_CHANGED')
    source_payload = ''.join(canonical(r)+'\n' for r in saved['rows']).encode()
    if digest(source_payload) != saved['inputSha256']:
        raise ValueError('DATABASE_JOB_INPUT_ROWS_CHANGED')
    manifest, rows = load_results(root, saved); out = new_directory(output)
    sql = ['BEGIN;\nSET LOCAL standard_conforming_strings=on;\n']
    for row in rows:
        key = f"job_id={sql_literal(job_id)}::uuid AND app_id={row['appId']} AND review_id={sql_literal(row['reviewId'])}"
        checksum = digest(canonical(row))
        sql.append(f'''DO $result_guard$ BEGIN IF EXISTS(SELECT 1 FROM {SCHEMA}.analysis_result WHERE {key} AND result_sha256<>{sql_literal(checksum)})
 THEN RAISE EXCEPTION 'IMMUTABLE_RESULT_ALREADY_DIFFERS'; END IF; END $result_guard$;
INSERT INTO {SCHEMA}.analysis_result VALUES({sql_literal(job_id)}::uuid,{row['appId']},{sql_literal(row['reviewId'])},
 {sql_literal(row['revisionSha256'])},{sql_literal(saved['modelKey'])},{sql_literal(checksum)},{sql_literal(row['status'])},
 {sql_json(row['labels'])},{sql_json(row['parentLabels'])},{sql_literal(row['inferredAt'])}::timestamptz,
 {'NULL' if row['errorCode'] is None else sql_literal(row['errorCode'])}) ON CONFLICT DO NOTHING;
''')
    sql.append(f"UPDATE {SCHEMA}.analysis_job SET state='IMPORTED',completed_at=COALESCE(completed_at,clock_timestamp()) WHERE job_id={sql_literal(job_id)}::uuid AND state IN('READY','IMPORTED');\nCOMMIT;\n")
    payload = ''.join(sql); write_new(out/'import-results.sql',payload)
    receipt = {'schema':'youtopia.review-db-result-import.v1','jobId':job_id,'reviews':len(rows),
               'sourceManifestSha256':file_hash(Path(root)/'manifest.json'),'databaseExecuted':False,
               'statuses':{status:sum(row['status']==status for row in rows) for status in sorted(STATUSES)}}
    if execute:
        execute_sql(payload,executor);receipt['databaseExecuted']=True
    write_new(out/'receipt.json',canonical(receipt)+'\n');return receipt


def validate_catalog(value):
    if not isinstance(value,dict) or set(value) != {'schema','games'} or value['schema']!='youtopia.review-game-catalog.v1':
        raise ValueError('EXPLICIT_SOURCE_GAME_CATALOG_REQUIRED')
    result={}
    for game in value['games']:
        if not isinstance(game,dict) or set(game)!={'appId','name','genres'}:
            raise ValueError('EXACT_SOURCE_GAME_METADATA_REQUIRED')
        app_id(game['appId'])
        if (game['appId'] in result or not isinstance(game['name'],str) or not game['name'].strip()
                or len(game['name'])>240 or not isinstance(game['genres'],list) or len(game['genres'])>32):
            raise ValueError('UNIQUE_SOURCE_GAME_NAME_AND_GENRES_REQUIRED')
        ids=set()
        for genre in game['genres']:
            if (not isinstance(genre,dict) or set(genre)!={'id','name'} or any(not isinstance(genre[k],str)
                    or not genre[k].strip() for k in ('id','name')) or not re.fullmatch(r'[0-9]{1,64}',genre['id'])
                    or len(genre['name'])>120 or genre['id'] in ids):
                raise ValueError('REAL_DISTINCT_GENRE_METADATA_REQUIRED')
            ids.add(genre['id'])
        result[game['appId']]=game
    return result


def build_snapshot(saved, results, game, coverage, generated_at=None, source_collected_at=None):
    model=saved['model'];validate_model(model)
    if model['granularity']!='LEAF':
        raise ValueError('PARENT_RESULT_REQUIRES_PARENT_AWARE_SERVICE_CONTRACT')
    window=saved['window'];start,end=instant(window['from']),instant(window['to'])
    if not start<end or end-start>timedelta(days=62) or coverage not in ('PARTIAL','COMPLETE_FOR_QUERY'):
        raise ValueError('BOUNDED_PUBLISHED_REVIEW_WINDOW_REQUIRED')
    if len(results) != len(saved['rows']):
        raise ValueError('EVERY_FROZEN_JOB_REVIEW_MUST_BE_PUBLISHED')
    if sum(row['appId']==game['appId'] for row in saved['rows'])>5000:
        raise ValueError('PUBLICATION_REVIEW_LIMIT_EXCEEDED_NOT_TRUNCATED')
    rows=[];times=[];inference_times=[]
    for source,result in zip(saved['rows'],results):
        if source['appId']!=game['appId']:
            continue
        validate_result(result,source,model,saved['modelKey'])
        inference_times.append(instant(result['inferredAt']))
        metadata=source['source'];times.append(instant(metadata['collectedAt']))
        if (not start <= instant(metadata['createdAt']) < end
                or not re.fullmatch(r'[1-9][0-9]{0,19}',source['reviewId'])
                or (metadata['playtimeAtReviewMinutes'] is not None and metadata['playtimeTotalMinutes'] is not None
                    and metadata['playtimeTotalMinutes'] < metadata['playtimeAtReviewMinutes'])):
            raise ValueError('PUBLISHED_SOURCE_FIELDS_OUTSIDE_SERVICE_CONTRACT')
        rows.append({'reviewId':source['reviewId'],'text':source['text'],'textSha256':source['textSha256'],
            'createdAt':metadata['createdAt'],'updatedAt':metadata['updatedAt'],'votedUp':metadata['votedUp'],
            'playtimeAtReviewMinutes':metadata['playtimeAtReviewMinutes'],'playtimeTotalMinutes':metadata['playtimeTotalMinutes'],
            'status':result['status'],'labels':result['labels']})
    if len(rows)>5000 or len({r['reviewId'] for r in rows})!=len(rows):
        raise ValueError('PUBLICATION_REVIEW_LIMIT_EXCEEDED_NOT_TRUNCATED')
    generated_at=generated_at or saved.get('completedAt') or iso(datetime.now(timezone.utc))
    generated=instant(generated_at)
    if source_collected_at is None:
        if not times:
            raise ValueError('EMPTY_PUBLICATION_REQUIRES_ACTUAL_COLLECTION_EVIDENCE')
        collected=max(times)
    else:
        collected=max([instant(source_collected_at)]+times)
    if collected < end or generated < collected or any(t>generated for t in inference_times):
        raise ValueError('ACTUAL_COLLECTION_AND_GENERATION_CANNOT_PRECEDE_WINDOW')
    snapshot={'schema':'youtopia.review-insights.snapshot.v1',
        'snapshotId':str(uuid.uuid5(uuid.UUID(saved['jobId']),'app:'+str(game['appId']))),
        'generatedAt':generated_at,'game':game,'language':'korean','window':window,
        'source':{'platform':'STEAM','collectedAt':iso(collected),
                  'selection':'DATABASE_KOREAN_WINDOW','coverage':coverage},
        'model':{'id':model['id'],'version':model['version'],'taxonomyVersion':model['taxonomyVersion'],
                 'labelSchemaSha256':model['labelSchemaSha256'],'threshold':model['threshold'],
                 'decisionKind':model['decisionKind'],'qualityStatus':'EXPERIMENTAL'},'reviews':rows}
    payload=canonical(snapshot)
    if len(payload.encode())>32*1024*1024:
        raise ValueError('PUBLICATION_BYTE_LIMIT_EXCEEDED_NOT_TRUNCATED')
    return snapshot,payload,digest(payload)


def publish_job(job_id, catalog, output, execute=False, executor=None):
    saved=_job_db(job_id,executor)
    if saved is None or saved.get('state')!='IMPORTED':
        raise ValueError('IMPORTED_JOB_REQUIRED_BEFORE_PUBLICATION')
    games=validate_catalog(catalog);model=saved['model']
    if (validate_model(model)!=saved['modelKey'] or
            digest(''.join(canonical(r)+'\n' for r in saved['rows']))!=saved['inputSha256']):
        raise ValueError('DATABASE_JOB_INPUT_OR_MODEL_CHANGED')
    if model['granularity']!='LEAF':
        raise ValueError('PARENT_RESULT_REQUIRES_PARENT_AWARE_SERVICE_CONTRACT')
    apps=saved['manifest']['appIds']
    if not set(apps)<=set(games):
        raise ValueError('SOURCE_CATALOG_MUST_COVER_EVERY_JOB_APP')
    records=_query_json(f'''SELECT COALESCE(jsonb_agg(jsonb_build_object('schema','youtopia.review-analysis.result.v1',
 'jobId',r.job_id,'ordinal',i.ordinal,'appId',r.app_id,'reviewId',r.review_id,'revisionSha256',r.revision_sha256,
 'textSha256',v.text_sha256,'modelKey',r.model_key,'status',r.status,'labels',r.labels,'parentLabels',r.parent_labels,
 'inferredAt',{_sql_source_instant('r.inferred_at')},'errorCode',r.error_code) ORDER BY i.ordinal),'[]'::jsonb)
 FROM {SCHEMA}.analysis_result r JOIN {SCHEMA}.analysis_job_item i USING(job_id,app_id,review_id,revision_sha256)
 JOIN {SCHEMA}.review_revision v USING(app_id,review_id,revision_sha256) WHERE r.job_id={sql_literal(job_id)}::uuid;''',executor)
    if len(records)!=len(saved['rows']):
        raise ValueError('EVERY_FROZEN_JOB_REVIEW_MUST_BE_PUBLISHED')
    coverage_rows=_query_json(f'''SELECT COALESCE(jsonb_agg(jsonb_build_object('appId',app_id,'coverage',coverage,
 'collectedAt',CASE WHEN collected_at IS NULL THEN NULL ELSE {_sql_source_instant('collected_at')} END)),'[]'::jsonb)
 FROM {SCHEMA}.analysis_job_scope WHERE job_id={sql_literal(job_id)}::uuid;''',executor)
    scopes={x['appId']:x for x in coverage_rows}
    if set(scopes)!=set(apps) or any(scopes[app]['collectedAt'] is None for app in apps):
        raise ValueError('ACTUAL_COLLECTION_EVIDENCE_REQUIRED_FOR_EVERY_JOB_APP')
    out=new_directory(output);sql=['BEGIN;\nSET LOCAL standard_conforming_strings=on;\n'];ids=[]
    for app in apps:
        snapshot,payload,checksum=build_snapshot(saved,records,games[app],scopes[app]['coverage'],
                                               source_collected_at=scopes[app]['collectedAt'])
        identity=snapshot['snapshotId'];ids.append(identity)
        write_new(out/(identity+'.json'),payload)
        write_new(out/(identity+'.sha256'),checksum+'\n')
        sql.append(f'''DO $publication_guard$ BEGIN IF EXISTS(SELECT 1 FROM {SCHEMA}.publication WHERE snapshot_id={sql_literal(identity)}::uuid
 AND snapshot_sha256<>{sql_literal(checksum)}) THEN RAISE EXCEPTION 'IMMUTABLE_PUBLICATION_ALREADY_DIFFERS'; END IF; END $publication_guard$;
INSERT INTO {SCHEMA}.publication VALUES({sql_literal(identity)}::uuid,{sql_literal(job_id)}::uuid,{app},{sql_literal(snapshot['generatedAt'])}::timestamptz,
 {sql_literal(payload)},{sql_literal(checksum)},{sql_literal(snapshot['source']['coverage'])}) ON CONFLICT DO NOTHING;
INSERT INTO {SCHEMA}.current_publication VALUES({app},{sql_literal(identity)}::uuid) ON CONFLICT(app_id) DO UPDATE SET snapshot_id=EXCLUDED.snapshot_id
 WHERE (SELECT ((p.snapshot_json::jsonb->'window'->>'to')::timestamptz,p.generated_at) FROM {SCHEMA}.publication p WHERE p.snapshot_id=EXCLUDED.snapshot_id) >
 (SELECT ((p.snapshot_json::jsonb->'window'->>'to')::timestamptz,p.generated_at) FROM {SCHEMA}.publication p WHERE p.snapshot_id={SCHEMA}.current_publication.snapshot_id);
''')
    sql.append('COMMIT;\n');payload=''.join(sql);write_new(out/'publish.sql',payload)
    receipt={'schema':'youtopia.review-db-publication.v1','jobId':job_id,'snapshots':ids,'databaseExecuted':False}
    if execute:
        execute_sql(payload,executor);receipt['databaseExecuted']=True
    write_new(out/'receipt.json',canonical(receipt)+'\n');return receipt


def inspect_activity(apps, as_of, executor=None):
    apps=sorted(set(app_id(x) for x in apps));instant(as_of)
    if not apps:
        raise ValueError('EXPLICIT_ACTIVITY_APPS_REQUIRED')
    # Counts are source publication events, independent of model execution dates/status.
    return _query_json(f'''WITH scope AS(SELECT unnest(ARRAY[{','.join(map(str,apps))}]::bigint[]) AS app_id),
 periods AS(SELECT d FROM unnest(ARRAY[7,30]) AS v(d)), facts AS(
 SELECT s.app_id,p.d,count(r.review_id) FILTER(WHERE r.created_at>={sql_literal(as_of)}::timestamptz-make_interval(days=>p.d)) AS current_count,
 count(r.review_id) FILTER(WHERE r.created_at<{sql_literal(as_of)}::timestamptz-make_interval(days=>p.d)) AS previous_count,
 EXISTS(SELECT 1 FROM {SCHEMA}.collection_scope c WHERE c.app_id=s.app_id AND c.coverage='COMPLETE_FOR_QUERY'
 AND c.window_from<={sql_literal(as_of)}::timestamptz-make_interval(days=>p.d) AND c.window_to>={sql_literal(as_of)}::timestamptz) AS current_complete,
 EXISTS(SELECT 1 FROM {SCHEMA}.collection_scope c WHERE c.app_id=s.app_id AND c.coverage='COMPLETE_FOR_QUERY'
 AND c.window_from<={sql_literal(as_of)}::timestamptz-make_interval(days=>2*p.d) AND c.window_to>={sql_literal(as_of)}::timestamptz) AS previous_complete
 FROM scope s CROSS JOIN periods p LEFT JOIN {SCHEMA}.v_review_current r ON r.app_id=s.app_id
 AND r.created_at>={sql_literal(as_of)}::timestamptz-make_interval(days=>2*p.d) AND r.created_at<{sql_literal(as_of)}::timestamptz
 GROUP BY s.app_id,p.d)
 SELECT COALESCE(jsonb_agg(jsonb_build_object('appId',app_id,'days',d,'asOf',{sql_literal(as_of)},
 'currentObserved',current_count,'previousObserved',previous_count,'currentCoverage',CASE WHEN current_complete THEN 'COMPLETE_FOR_QUERY' ELSE 'PARTIAL' END,
 'previousCoverage',CASE WHEN previous_complete THEN 'COMPLETE_FOR_QUERY' ELSE 'PARTIAL' END,
 'change',CASE WHEN current_complete AND previous_complete THEN current_count-previous_count ELSE NULL END,
 'changePercent',CASE WHEN current_complete AND previous_complete AND previous_count>0 THEN round((current_count-previous_count)*100.0/previous_count,4) ELSE NULL END,
 'comparisonState',CASE WHEN NOT(current_complete AND previous_complete) THEN 'COVERAGE_INSUFFICIENT' WHEN previous_count=0 THEN 'ZERO_BASELINE' ELSE 'READY' END)
 ORDER BY app_id,d),'[]'::jsonb) FROM facts;''',executor)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    schema=sub.add_parser('prepare-schema');schema.add_argument('--out',required=True);schema.add_argument('--reader-role')
    ingest=sub.add_parser('ingest-corpus');ingest.add_argument('--corpus',required=True);ingest.add_argument('--out',required=True);ingest.add_argument('--execute',action='store_true')
    export=sub.add_parser('export-job');export.add_argument('--app-ids',nargs='+',type=int,required=True)
    export.add_argument('--from',dest='start',required=True);export.add_argument('--to',dest='end',required=True)
    export.add_argument('--model-spec',required=True);export.add_argument('--out',required=True);export.add_argument('--execute',action='store_true')
    result=sub.add_parser('import-results');result.add_argument('--results',required=True);result.add_argument('--job-id',required=True)
    result.add_argument('--out',required=True);result.add_argument('--execute',action='store_true')
    publish=sub.add_parser('publish-job');publish.add_argument('--job-id',required=True);publish.add_argument('--catalog',required=True)
    publish.add_argument('--out',required=True);publish.add_argument('--execute',action='store_true')
    inspect=sub.add_parser('inspect-activity');inspect.add_argument('--app-ids',nargs='+',type=int,required=True);inspect.add_argument('--as-of',required=True)
    args=parser.parse_args(argv)
    try:
        if args.command=='prepare-schema':
            out=new_directory(args.out);sql=schema_sql(args.reader_role);write_new(out/'install.sql',sql)
            receipt={'schema':'youtopia.review-db-schema-plan.v1','database':'youtopia','namespace':SCHEMA,
                     'sqlSha256':file_hash(out/'install.sql'),'databaseExecuted':False,'existingSchemasModified':False}
            write_new(out/'receipt.json',canonical(receipt)+'\n')
        elif args.command=='ingest-corpus':receipt=ingest_corpus(args.corpus,args.out,args.execute)
        elif args.command=='export-job':receipt=export_job(args.app_ids,args.start,args.end,read(args.model_spec),args.out,args.execute)
        elif args.command=='import-results':receipt=import_results(args.results,args.job_id,args.out,args.execute)
        elif args.command=='publish-job':receipt=publish_job(args.job_id,read(args.catalog),args.out,args.execute)
        else:receipt={'source':'publication_time_not_collection_time','activity':inspect_activity(args.app_ids,args.as_of)}
        print(canonical(receipt),flush=True);return 0
    except subprocess.TimeoutExpired:
        print(canonical({'status':'ERROR','errorCode':'DATABASE_TIMEOUT_CHECK_COMMIT_STATUS_BEFORE_RETRY'}),file=sys.stderr);return 2
    except (OSError,ValueError,KeyError,TypeError) as exc:
        text=str(exc);safe=text if re.fullmatch(r'[A-Z][A-Z0-9_]{2,120}',text) else 'REVIEW_DB_PIPELINE_FAILED'
        print(canonical({'status':'ERROR','errorCode':safe}),file=sys.stderr);return 2


if __name__=='__main__':raise SystemExit(main())
