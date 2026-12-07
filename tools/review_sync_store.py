"""Exact-byte GPU job inbox and result outbox; no network or model starts on import."""
import base64
import binascii
from collections import Counter
import os
from pathlib import Path
import re
import tempfile
import uuid

import review_db_pipeline as pipeline
import run_review_analysis_job as worker

PACKET_SCHEMA = 'youtopia.review-sync.packet.v1'
MAX_BYTES = 128 * 1024 * 1024
MAX_ROWS = 10000
MEMBERS = {
    'JOB': frozenset(('manifest.json', 'inputs.jsonl', 'READY.json')),
    'RESULTS': frozenset(('manifest.json', 'results.jsonl', 'READY.json',
                          'worker-report.json', 'CLAIM.json')),
}


def canonical(value):
    return pipeline.canonical(value)


def require(condition, code):
    if not condition:
        raise ValueError(code)


def job_id(value):
    try:
        require(isinstance(value, str) and str(uuid.UUID(value)) == value,
                'SYNC_CANONICAL_JOB_ID_REQUIRED')
    except (AttributeError, TypeError, ValueError):
        raise ValueError('SYNC_CANONICAL_JOB_ID_REQUIRED') from None
    return value


def model_key(value):
    require(isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value),
            'SYNC_MODEL_KEY_REQUIRED')
    return value


def _decoded(packet, kind=None):
    require(isinstance(packet, dict) and set(packet) ==
            {'schema', 'kind', 'jobId', 'modelKey', 'files'}, 'SYNC_EXACT_PACKET_REQUIRED')
    require(packet['schema'] == PACKET_SCHEMA and isinstance(packet['kind'], str) and packet['kind'] in MEMBERS
            and (kind is None or packet['kind'] == kind), 'SYNC_PACKET_KIND_REQUIRED')
    job_id(packet['jobId']); model_key(packet['modelKey'])
    files = packet['files']
    require(isinstance(files, dict) and set(files) == MEMBERS[packet['kind']],
            'SYNC_EXACT_PACKET_MEMBERS_REQUIRED')
    decoded = {}; total = 0
    for name in sorted(files):
        item = files[name]
        require(isinstance(item, dict) and set(item) == {'sha256', 'bytes', 'base64'},
                'SYNC_EXACT_MEMBER_RECORD_REQUIRED')
        require(type(item['bytes']) is int and 0 <= item['bytes'] <= MAX_BYTES
                and isinstance(item['base64'], str)
                and len(item['base64']) <= 4 * ((item['bytes'] + 2) // 3),
                'SYNC_BOUNDED_MEMBER_REQUIRED')
        total += item['bytes']
        require(total <= MAX_BYTES, 'SYNC_PACKET_SIZE_LIMIT')
        try:
            raw = base64.b64decode(item['base64'], validate=True)
        except (binascii.Error, ValueError):
            raise ValueError('SYNC_CANONICAL_BASE64_REQUIRED') from None
        require(base64.b64encode(raw).decode('ascii') == item['base64'],
                'SYNC_CANONICAL_BASE64_REQUIRED')
        require(len(raw) == item['bytes'] and pipeline.digest(raw) == item['sha256'],
                'SYNC_MEMBER_BYTES_CHANGED')
        decoded[name] = raw
    return decoded


def _json(raw):
    try:
        return pipeline.parse(raw.decode('utf-8'))
    except (UnicodeError, ValueError, TypeError):
        raise ValueError('SYNC_VALID_UTF8_JSON_REQUIRED') from None


def validate_packet(packet, kind=None):
    """Validate the envelope and seals without loading a model or contacting a DB."""
    files = _decoded(packet, kind)
    manifest = _json(files['manifest.json']); ready = _json(files['READY.json'])
    require(isinstance(manifest, dict) and isinstance(ready, dict), 'SYNC_OBJECT_MANIFEST_REQUIRED')
    schema = worker.JOB_SCHEMA if packet['kind'] == 'JOB' else worker.RESULT_SCHEMA
    require(manifest.get('schema') == schema and ready.get('schema') == schema
            and ready.get('manifestSha256') == pipeline.digest(files['manifest.json'])
            and manifest.get('jobId') == packet['jobId']
            and manifest.get('modelKey') == packet['modelKey'], 'SYNC_SEALED_PACKET_IDENTITY_CHANGED')
    spec = manifest.get('model')
    require(pipeline.validate_model(spec) == packet['modelKey'], 'SYNC_MODEL_SPEC_CHANGED')
    name = 'inputs.jsonl' if packet['kind'] == 'JOB' else 'results.jsonl'
    require(isinstance(manifest.get('files'), dict) and set(manifest['files']) == {name},
            'SYNC_SEALED_ROWS_CHANGED')
    info = manifest['files'][name]
    require(isinstance(info, dict) and info.get('sha256') == pipeline.digest(files[name])
            and type(info.get('bytes')) is int and info['bytes'] == len(files[name])
            and type(info.get('rows')) is int and 0 <= info['rows'] <= MAX_ROWS,
            'SYNC_SEALED_ROWS_CHANGED')
    try:
        lines = [x for x in files[name].decode('utf-8').splitlines() if x.strip()]
    except UnicodeError:
        raise ValueError('SYNC_VALID_UTF8_ROWS_REQUIRED') from None
    require(len(lines) == info['rows'], 'SYNC_BOUNDED_ROW_COUNT_REQUIRED')
    for ordinal, line in enumerate(lines):
        row = _json(line.encode('utf-8'))
        require(isinstance(row, dict) and row.get('jobId') == packet['jobId']
                and type(row.get('ordinal')) is int and row['ordinal'] == ordinal,
                'SYNC_ROW_JOB_OR_ORDER_CHANGED')
        if packet['kind'] == 'RESULTS':
            require(isinstance(row.get('status'), str) and row['status'] in pipeline.STATUSES
                    and row.get('modelKey') == packet['modelKey'], 'SYNC_RESULT_STATUS_REQUIRED')
    if packet['kind'] == 'JOB':
        require(type(manifest.get('count')) is int and manifest['count'] == len(lines),
                'SYNC_BOUNDED_ROW_COUNT_REQUIRED')
    else:
        require(manifest.get('trainingExecuted') is False
                and type(manifest.get('apiRequests')) is int and manifest['apiRequests'] == 0,
                'SYNC_LOCAL_INFERENCE_ONLY')
        report = _json(files['worker-report.json']); claim = _json(files['CLAIM.json'])
        require(isinstance(report, dict) and isinstance(claim, dict)
                and report.get('schema') == 'youtopia.review-analysis.worker-report.v1'
                and claim.get('schema') == worker.RESULT_SCHEMA
                and all(x.get('jobId') == packet['jobId'] and x.get('modelKey') == packet['modelKey']
                        for x in (report, claim))
                and claim.get('inputSha256') == manifest.get('inputSha256')
                and report.get('mockedRuntime') is False
                and report.get('trainingExecuted') is False
                and report.get('metadataInModelInput') is False
                and type(report.get('apiRequests')) is int and report['apiRequests'] == 0
                and type(report.get('modelInferenceExecuted')) is bool
                and report['modelInferenceExecuted'] == bool(lines), 'SYNC_VERIFIED_WORKER_REPORT_REQUIRED')
        require(report.get('workerSha256') == spec['settings'].get('workerSha256')
                and claim.get('workerSha256') == report['workerSha256']
                and report.get('runtimeCodeSha256') == spec['settings'].get('runtimeCodeSha256'),
                'SYNC_WORKER_PROFILE_CHANGED')
        statuses = Counter(_json(line.encode('utf-8')).get('status') for line in lines)
        require(set(statuses) <= pipeline.STATUSES and report.get('counts') == dict(statuses),
                'SYNC_WORKER_STATUS_COUNTS_CHANGED')
    return packet


def pack_folder(folder, kind):
    require(isinstance(kind, str) and kind in MEMBERS, 'SYNC_PACKET_KIND_REQUIRED')
    folder = Path(folder).absolute()
    require(folder.is_dir() and not folder.is_symlink()
            and not any(p.is_symlink() for p in folder.parents), 'SYNC_REGULAR_FOLDER_REQUIRED')
    files = {}; total = 0
    for name in sorted(MEMBERS[kind]):
        path = pipeline.regular(folder / name, MAX_BYTES)
        total += path.stat().st_size
        require(total <= MAX_BYTES, 'SYNC_PACKET_SIZE_LIMIT')
        raw = path.read_bytes()
        files[name] = {'sha256': pipeline.digest(raw), 'bytes': len(raw),
                       'base64': base64.b64encode(raw).decode('ascii')}
    manifest = _json(base64.b64decode(files['manifest.json']['base64']))
    require(isinstance(manifest, dict), 'SYNC_OBJECT_MANIFEST_REQUIRED')
    packet = {'schema': PACKET_SCHEMA, 'kind': kind, 'jobId': manifest.get('jobId'),
              'modelKey': manifest.get('modelKey'), 'files': files}
    return validate_packet(packet, kind)


def _write_packet(packet, directory):
    for name, raw in _decoded(packet).items():
        fd = os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())


def unpack_packet(packet, newdir):
    validate_packet(packet)
    directory = pipeline.new_directory(newdir)
    _write_packet(packet, directory)
    return directory


def _validate_job(packet):
    validate_packet(packet, 'JOB')
    with tempfile.TemporaryDirectory(prefix='review-sync-job-') as temp:
        folder = Path(temp)
        _write_packet(packet, folder)
        try:
            manifest, rows = worker.validate_job(folder)
        except (ValueError, TypeError, KeyError, OSError):
            raise ValueError('SYNC_JOB_SOURCE_CONTRACT_INVALID') from None
    return manifest, rows


def _validate_result(job_packet, result_packet):
    manifest, rows = _validate_job(job_packet)
    validate_packet(result_packet, 'RESULTS')
    require(result_packet['jobId'] == job_packet['jobId']
            and result_packet['modelKey'] == job_packet['modelKey'], 'SYNC_RESULT_JOB_CHANGED')
    saved = {'jobId': manifest['jobId'], 'modelKey': manifest['modelKey'], 'model': manifest['model'],
             'inputSha256': manifest['files']['inputs.jsonl']['sha256'],
             'preparedAt': manifest['preparedAt'], 'rows': rows}
    with tempfile.TemporaryDirectory(prefix='review-sync-result-') as temp:
        folder = Path(temp)
        _write_packet(result_packet, folder)
        try:
            pipeline.load_results(folder, saved)
        except (ValueError, TypeError, KeyError, OSError):
            raise ValueError('SYNC_RESULT_SOURCE_CONTRACT_INVALID') from None


def schema_sql(peer_role='ytp_review_sync'):
    require(isinstance(peer_role, str) and re.fullmatch('[a-z_][a-z0-9_]{0,62}', peer_role),
            'SYNC_SAFE_PEER_ROLE_REQUIRED')
    return '''BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
CREATE SCHEMA review_sync;
REVOKE ALL ON SCHEMA review_sync FROM PUBLIC;
CREATE TABLE review_sync.model_profile(
 model_key text PRIMARY KEY CHECK(model_key ~ '^[0-9a-f]{64}$'),
 spec_text text NOT NULL, verified_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE TABLE review_sync.job(
 job_id uuid PRIMARY KEY, model_key text NOT NULL REFERENCES review_sync.model_profile,
 packet_sha256 text NOT NULL CHECK(packet_sha256 ~ '^[0-9a-f]{64}$'), packet_text text NOT NULL,
 state text NOT NULL DEFAULT 'PENDING' CHECK(state IN('PENDING','RUNNING','COMPLETE','FAILED')),
 claim_id uuid, error_code text CHECK(error_code ~ '^[A-Z][A-Z0-9_]{2,100}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), claimed_at timestamptz, completed_at timestamptz,
 CHECK((state='PENDING' AND claim_id IS NULL AND claimed_at IS NULL AND completed_at IS NULL AND error_code IS NULL)
 OR(state='RUNNING' AND claim_id IS NOT NULL AND claimed_at IS NOT NULL AND completed_at IS NULL AND error_code IS NULL)
 OR(state='COMPLETE' AND claim_id IS NOT NULL AND claimed_at IS NOT NULL AND completed_at IS NOT NULL AND error_code IS NULL)
 OR(state='FAILED' AND claim_id IS NOT NULL AND claimed_at IS NOT NULL AND completed_at IS NOT NULL AND error_code IS NOT NULL)));
CREATE INDEX pending_job ON review_sync.job(model_key,created_at,job_id) WHERE state='PENDING';
CREATE TABLE review_sync.result(
 job_id uuid PRIMARY KEY REFERENCES review_sync.job,
 packet_sha256 text NOT NULL CHECK(packet_sha256 ~ '^[0-9a-f]{64}$'), packet_text text NOT NULL,
 saved_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE FUNCTION review_sync.reject_change() RETURNS trigger LANGUAGE plpgsql AS $immutable$
BEGIN RAISE EXCEPTION 'SYNC_IMMUTABLE_RECORD'; END $immutable$;
CREATE TRIGGER immutable_model BEFORE UPDATE OR DELETE ON review_sync.model_profile
 FOR EACH ROW EXECUTE FUNCTION review_sync.reject_change();
CREATE TRIGGER immutable_result BEFORE UPDATE OR DELETE ON review_sync.result
 FOR EACH ROW EXECUTE FUNCTION review_sync.reject_change();
CREATE FUNCTION review_sync.guard_job() RETURNS trigger LANGUAGE plpgsql AS $job_guard$
BEGIN
 IF (NEW.job_id,NEW.model_key,NEW.packet_sha256,NEW.packet_text,NEW.created_at)
 IS DISTINCT FROM (OLD.job_id,OLD.model_key,OLD.packet_sha256,OLD.packet_text,OLD.created_at)
 THEN RAISE EXCEPTION 'SYNC_IMMUTABLE_JOB_INPUT'; END IF;
 IF NOT((OLD.state='PENDING' AND NEW.state='RUNNING') OR
        (OLD.state='RUNNING' AND NEW.state IN('COMPLETE','FAILED')))
 THEN RAISE EXCEPTION 'SYNC_INVALID_STATE_TRANSITION'; END IF;
 IF OLD.claim_id IS NOT NULL AND NEW.claim_id IS DISTINCT FROM OLD.claim_id
 THEN RAISE EXCEPTION 'SYNC_CLAIM_CHANGED'; END IF;
 RETURN NEW;
END $job_guard$;
CREATE TRIGGER immutable_job BEFORE UPDATE ON review_sync.job
 FOR EACH ROW EXECUTE FUNCTION review_sync.guard_job();
CREATE TRIGGER no_delete_job BEFORE DELETE ON review_sync.job
 FOR EACH ROW EXECUTE FUNCTION review_sync.reject_change();
REVOKE ALL ON ALL TABLES IN SCHEMA review_sync FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA review_sync FROM PUBLIC;
GRANT USAGE ON SCHEMA review_sync TO ''' + peer_role + ''';
GRANT SELECT ON review_sync.model_profile,review_sync.job,review_sync.result TO ''' + peer_role + ''';
GRANT INSERT(job_id,model_key,packet_sha256,packet_text) ON review_sync.job TO ''' + peer_role + ''';
COMMIT;
'''


class SyncStore:
    """An explicit local SQL executor; this class never chooses a remote host or credential."""
    def __init__(self, executor):
        require(callable(executor), 'SYNC_SQL_EXECUTOR_REQUIRED')
        self.executor = executor

    def _execute(self, sql):
        try:
            return self.executor(sql)
        except Exception:
            raise ValueError('SYNC_DATABASE_OPERATION_FAILED') from None

    def _query(self, sql):
        output = self._execute(sql)
        require(isinstance(output, str), 'SYNC_DATABASE_TEXT_RESULT_REQUIRED')
        lines = [x for x in output.splitlines() if x.strip()]
        require(len(lines) == 1, 'SYNC_SINGLE_DATABASE_RESULT_REQUIRED')
        return _json(lines[0].encode('utf-8'))

    def _transaction(self, sql):
        return self._execute("BEGIN; SET LOCAL standard_conforming_strings=on; "
                             "SET LOCAL lock_timeout='5s'; SET LOCAL statement_timeout='60s';\n" + sql + '\nCOMMIT;')

    def register_model(self, spec):
        key = pipeline.validate_model(spec); text = canonical(spec)
        self._transaction(f'''DO $guard$ BEGIN IF EXISTS(SELECT 1 FROM review_sync.model_profile
 WHERE model_key={pipeline.sql_literal(key)} AND spec_text<>{pipeline.sql_literal(text)})
 THEN RAISE EXCEPTION 'SYNC_MODEL_ALREADY_DIFFERS'; END IF; END $guard$;
INSERT INTO review_sync.model_profile(model_key,spec_text) VALUES(
 {pipeline.sql_literal(key)},{pipeline.sql_literal(text)}) ON CONFLICT DO NOTHING;''')
        require(self.get_model(key) == spec, 'SYNC_MODEL_NOT_REGISTERED')
        return {'modelKey': key, 'status': 'REGISTERED'}

    def get_model(self, key):
        model_key(key)
        text = self._query('SELECT COALESCE((SELECT to_json(spec_text) FROM review_sync.model_profile WHERE model_key='
                           + pipeline.sql_literal(key) + "),'null'::json);")
        if text is None:
            return None
        require(isinstance(text, str), 'SYNC_STORED_MODEL_CHANGED')
        spec = _json(text.encode('utf-8'))
        require(pipeline.validate_model(spec) == key, 'SYNC_STORED_MODEL_CHANGED')
        return spec

    def _record(self, ident):
        job_id(ident)
        return self._query("SELECT COALESCE((SELECT json_build_object('jobId',job_id,'modelKey',model_key,"
            "'state',state,'claimId',claim_id,'errorCode',error_code,'packet',packet_text,"
            "'sha256',packet_sha256,'hasResult',EXISTS(SELECT 1 FROM review_sync.result r WHERE r.job_id=j.job_id))"
            ' FROM review_sync.job j WHERE job_id=' + pipeline.sql_literal(ident) + "::uuid),'null'::json);")

    @staticmethod
    def _packet(text, sha, kind):
        require(isinstance(text, str) and pipeline.digest(text) == sha, 'SYNC_STORED_PACKET_CHANGED')
        return validate_packet(_json(text.encode('utf-8')), kind)

    def put_job(self, packet):
        manifest, _ = _validate_job(packet)
        require(self.get_model(packet['modelKey']) == manifest['model'], 'SYNC_REGISTERED_MODEL_REQUIRED')
        text = canonical(packet); sha = pipeline.digest(text)
        ident = pipeline.sql_literal(packet['jobId'])
        self._transaction(f'''DO $guard$ BEGIN IF EXISTS(SELECT 1 FROM review_sync.job
 WHERE job_id={ident}::uuid AND packet_sha256<>{pipeline.sql_literal(sha)})
 THEN RAISE EXCEPTION 'SYNC_JOB_ALREADY_DIFFERS'; END IF; END $guard$;
INSERT INTO review_sync.job(job_id,model_key,packet_sha256,packet_text) VALUES(
 {ident}::uuid,{pipeline.sql_literal(packet['modelKey'])},{pipeline.sql_literal(sha)},
 {pipeline.sql_literal(text)}) ON CONFLICT DO NOTHING;''')
        saved = self._record(packet['jobId'])
        require(saved is not None and saved['sha256'] == sha, 'SYNC_JOB_ALREADY_DIFFERS')
        return self.status(packet['jobId'])

    def get_job(self, ident):
        saved = self._record(ident)
        return None if saved is None else self._packet(saved['packet'], saved['sha256'], 'JOB')

    def claim_next(self, key):
        model_key(key)
        require(self.get_model(key) is not None, 'SYNC_REGISTERED_MODEL_REQUIRED')
        claim = str(uuid.uuid4())
        record = self._query(f'''WITH next_job AS (
 SELECT job_id FROM review_sync.job WHERE model_key={pipeline.sql_literal(key)} AND state='PENDING'
 ORDER BY created_at,job_id FOR UPDATE SKIP LOCKED LIMIT 1), claimed AS (
 UPDATE review_sync.job j SET state='RUNNING',claim_id={pipeline.sql_literal(claim)}::uuid,
 claimed_at=clock_timestamp() FROM next_job n WHERE j.job_id=n.job_id
 RETURNING j.job_id,j.packet_text,j.packet_sha256)
 SELECT COALESCE((SELECT json_build_object('jobId',job_id,'packet',packet_text,'sha256',packet_sha256) FROM claimed),'null'::json);''')
        if record is None:
            return None
        packet = self._packet(record['packet'], record['sha256'], 'JOB')
        _validate_job(packet)
        require(packet['jobId'] == record['jobId'] and packet['modelKey'] == key, 'SYNC_CLAIMED_JOB_CHANGED')
        return {'jobId': record['jobId'], 'claimId': claim, 'packet': packet}

    def complete_job(self, ident, claim, result_packet):
        job_id(ident); job_id(claim)
        saved = self._record(ident)
        require(saved is not None and saved['claimId'] == claim
                and saved['state'] in ('RUNNING', 'COMPLETE'), 'SYNC_RUNNING_CLAIM_REQUIRED')
        original = self._packet(saved['packet'], saved['sha256'], 'JOB')
        _validate_result(original, result_packet)
        text = canonical(result_packet); sha = pipeline.digest(text)
        ident_sql = pipeline.sql_literal(ident); claim_sql = pipeline.sql_literal(claim)
        self._transaction(f'''DO $guard$ DECLARE j review_sync.job%ROWTYPE; BEGIN
 SELECT * INTO j FROM review_sync.job WHERE job_id={ident_sql}::uuid FOR UPDATE;
 IF NOT FOUND OR j.claim_id IS DISTINCT FROM {claim_sql}::uuid OR j.state NOT IN('RUNNING','COMPLETE')
 THEN RAISE EXCEPTION 'SYNC_RUNNING_CLAIM_REQUIRED'; END IF;
 IF EXISTS(SELECT 1 FROM review_sync.result WHERE job_id={ident_sql}::uuid
 AND packet_sha256<>{pipeline.sql_literal(sha)}) THEN RAISE EXCEPTION 'SYNC_RESULT_ALREADY_DIFFERS'; END IF;
 END $guard$;
INSERT INTO review_sync.result(job_id,packet_sha256,packet_text) VALUES(
 {ident_sql}::uuid,{pipeline.sql_literal(sha)},{pipeline.sql_literal(text)}) ON CONFLICT DO NOTHING;
UPDATE review_sync.job SET state='COMPLETE',completed_at=clock_timestamp()
 WHERE job_id={ident_sql}::uuid AND state='RUNNING' AND claim_id={claim_sql}::uuid;''')
        return self.status(ident)

    def fail_job(self, ident, claim, code):
        job_id(ident); job_id(claim)
        require(isinstance(code, str) and re.fullmatch('[A-Z][A-Z0-9_]{2,100}', code),
                'SYNC_SAFE_ERROR_CODE_REQUIRED')
        ident_sql = pipeline.sql_literal(ident); claim_sql = pipeline.sql_literal(claim)
        self._transaction(f'''DO $guard$ DECLARE j review_sync.job%ROWTYPE; BEGIN
 SELECT * INTO j FROM review_sync.job WHERE job_id={ident_sql}::uuid FOR UPDATE;
 IF NOT FOUND OR j.claim_id IS DISTINCT FROM {claim_sql}::uuid OR
 NOT(j.state='RUNNING' OR(j.state='FAILED' AND j.error_code={pipeline.sql_literal(code)}))
 THEN RAISE EXCEPTION 'SYNC_RUNNING_CLAIM_REQUIRED'; END IF; END $guard$;
UPDATE review_sync.job SET state='FAILED',error_code={pipeline.sql_literal(code)},completed_at=clock_timestamp()
 WHERE job_id={ident_sql}::uuid AND state='RUNNING' AND claim_id={claim_sql}::uuid;''')
        return self.status(ident)

    def status(self, ident):
        saved = self._record(ident)
        if saved is None:
            return None
        return {key: saved[key] for key in ('jobId', 'modelKey', 'state', 'errorCode', 'hasResult')}

    def get_result(self, ident):
        job_id(ident)
        saved = self._query("SELECT COALESCE((SELECT json_build_object('packet',r.packet_text,'sha256',r.packet_sha256)"
            ' FROM review_sync.result r JOIN review_sync.job j USING(job_id)'
            " WHERE j.state='COMPLETE' AND r.job_id=" + pipeline.sql_literal(ident) + "::uuid),'null'::json);")
        if saved is None:
            return None
        packet = self._packet(saved['packet'], saved['sha256'], 'RESULTS')
        require(packet['jobId'] == ident, 'SYNC_STORED_RESULT_JOB_CHANGED')
        return packet
