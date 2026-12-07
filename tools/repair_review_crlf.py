"""Restore only transport-normalized CRLF from a verified local source corpus.

The default writes a private plan. --execute uses the fixed main Docker DB only.
Original corpus files, revision keys, hashes and other history remain unchanged.
"""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_db_pipeline as p

TABLE = 'youtopia_review.review_revision'


def source_rows(root, manifest):
    rows, seen = [], set()
    apps = {app['appId'] for app in manifest['apps']}
    start = p.instant(manifest['publicationSince'] or '1970-01-01T00:00:00Z')
    end = p.instant(manifest['asOf'])
    with p.regular(Path(root) / 'reviews.jsonl').open(encoding='utf-8') as stream:
        for line in stream:
            row = p.validate_row(p.parse(line), manifest['collectionId'])
            key = row['appId'], row['reviewId']
            if key in seen or row['appId'] not in apps or not start <= p.instant(row['createdAt']) < end:
                raise ValueError('REPAIR_SOURCE_SCOPE_OR_UNIQUENESS_INVALID')
            seen.add(key)
            rows.append(row)
    if not rows or len(rows) != manifest['files']['reviews.jsonl']['rows']:
        raise ValueError('REPAIR_SOURCE_ROW_COUNT_INVALID')
    return rows


def row_sql(row, restore=True, require_original=False):
    literal = p.sql_literal
    key = (f"app_id={row['appId']} AND review_id={literal(row['reviewId'])} "
           f"AND revision_sha256={literal(row['revisionSha256'])}")
    metadata = [('text_sha256', literal(row['textSha256'])), ('language', literal(row['language'])),
                ('created_at', literal(row['createdAt']) + '::timestamptz'),
                ('updated_at', literal(row['updatedAt']) + '::timestamptz'),
                ('voted_up', str(row['votedUp']).lower()),
                ('playtime_at_review_minutes', 'NULL' if row['playtimeAtReviewMinutes'] is None
                 else str(row['playtimeAtReviewMinutes']))]
    guard = ' OR '.join(f'current_row.{name} IS DISTINCT FROM {value}' for name, value in metadata)
    original = literal(row['text'])
    normalized = row['text'].replace('\r\n', '\n')
    recognized = ('false' if require_original or normalized == row['text'] else
                  f"convert_to(current_row.text,'UTF8')=convert_to({literal(normalized)},'UTF8')")
    update = f'UPDATE {TABLE} SET text={original} WHERE {key};' if restore else 'NULL;'
    return f"""
 SELECT * INTO current_row FROM {TABLE} WHERE {key};
 IF NOT FOUND THEN RAISE EXCEPTION 'REPAIR_SOURCE_ROW_MISSING'; END IF;
 IF {guard} THEN RAISE EXCEPTION 'REPAIR_SOURCE_METADATA_CHANGED'; END IF;
 IF convert_to(current_row.text,'UTF8')=convert_to({original},'UTF8') THEN
   NULL;
 ELSIF {recognized} THEN
   {update}
   restored := restored + 1;
 ELSE RAISE EXCEPTION 'REPAIR_UNRECOGNIZED_TEXT_MISMATCH'; END IF;
 checked := checked + 1;
"""


def repair_sql(rows):
    body = ''.join(row_sql(row) for row in rows)
    guards = ''.join(row_sql(row, restore=False) for row in rows)
    verified = ''.join(row_sql(row, restore=False, require_original=True) for row in rows)
    delimiter = '$repair_rows$'
    while delimiter in body:
        delimiter = delimiter[:-1] + '_$'
    return f"""BEGIN;
SET LOCAL standard_conforming_strings=on;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='5min';
LOCK TABLE {TABLE} IN ACCESS EXCLUSIVE MODE;
DO $repair_trigger_guard$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_trigger t JOIN pg_proc f ON f.oid=t.tgfoid
   JOIN pg_namespace n ON n.oid=f.pronamespace
   WHERE t.tgrelid='{TABLE}'::regclass AND t.tgname='immutable_revision'
   AND NOT t.tgisinternal AND t.tgtype=27 AND t.tgenabled='O' AND n.nspname='youtopia_review'
   AND f.proname='reject_immutable_change')
 THEN RAISE EXCEPTION 'REPAIR_ENABLED_IMMUTABLE_TRIGGER_REQUIRED'; END IF;
END $repair_trigger_guard$;
DO {delimiter} DECLARE current_row {TABLE}%ROWTYPE; restored bigint := 0; checked bigint := 0;
BEGIN {guards} END {delimiter};
ALTER TABLE {TABLE} DISABLE TRIGGER immutable_revision;
DO {delimiter} DECLARE current_row {TABLE}%ROWTYPE; restored bigint := 0; checked bigint := 0;
BEGIN
{body}
 PERFORM set_config('youtopia.crlf_checked',checked::text,true);
 PERFORM set_config('youtopia.crlf_restored',restored::text,true);
END {delimiter};
ALTER TABLE {TABLE} ENABLE TRIGGER immutable_revision;
DO {delimiter} DECLARE current_row {TABLE}%ROWTYPE; restored bigint := 0; checked bigint := 0;
BEGIN {verified} END {delimiter};
SELECT json_build_object('checkedRows',current_setting('youtopia.crlf_checked')::bigint,
 'restoredRows',current_setting('youtopia.crlf_restored')::bigint,
 'unchangedRows',current_setting('youtopia.crlf_checked')::bigint-current_setting('youtopia.crlf_restored')::bigint,
 'immutableTriggerBefore','O','immutableTriggerAfter',
 (SELECT tgenabled FROM pg_trigger WHERE tgrelid='{TABLE}'::regclass AND tgname='immutable_revision'));
COMMIT;
"""


def local_executor(out):
    def execute(sql):
        result = subprocess.run(p.PSQL, input=sql, text=True, capture_output=True, timeout=600, check=False)
        if result.returncode:
            # PostgreSQL context can contain source text; retain it only beside the private plan.
            p.write_new(out / 'database-error.log', result.stderr)
            raise ValueError('REPAIR_DATABASE_FAILED_PRIVATE_ERROR_SAVED')
        return result.stdout
    return execute


def repair(corpus, output, execute=False, executor=None):
    manifest, checksum = p.corpus(corpus)
    rows = source_rows(corpus, manifest)
    if '..' in Path(output).parts or Path(output).absolute().is_relative_to(Path(corpus).absolute()):
        raise ValueError('REPAIR_OUTPUT_MUST_BE_OUTSIDE_SOURCE_CORPUS')
    out = p.new_directory(output)
    sql = repair_sql(rows)
    p.write_new(out / 'repair.sql', sql)
    if p.corpus(corpus)[1] != checksum:
        raise ValueError('REPAIR_SOURCE_CHANGED_DURING_PREPARATION')
    receipt = {'schema': 'youtopia.review-crlf-repair.v1', 'sourceManifestSha256': checksum,
               'sqlSha256': p.file_hash(out / 'repair.sql'), 'sourceRows': len(rows),
               'sourceCrlfRows': sum('\r\n' in row['text'] for row in rows),
               'databaseExecuted': False, 'status': 'PLAN_ONLY'}
    if execute:
        counts = p._query_json(sql, executor or local_executor(out))
        if (set(counts) != {'checkedRows', 'restoredRows', 'unchangedRows',
                           'immutableTriggerBefore', 'immutableTriggerAfter'}
                or any(type(counts[key]) is not int or counts[key] < 0
                       for key in ('checkedRows', 'restoredRows', 'unchangedRows'))
                or counts['checkedRows'] != len(rows)
                or counts['restoredRows'] + counts['unchangedRows'] != len(rows)
                or counts['restoredRows'] > receipt['sourceCrlfRows']
                or counts['immutableTriggerBefore'] != 'O' or counts['immutableTriggerAfter'] != 'O'):
            raise ValueError('REPAIR_DATABASE_COUNTS_INVALID')
        receipt.update(counts, databaseExecuted=True, status='RESTORED')
    receipt['recordedAt'] = p.iso(datetime.now(timezone.utc))
    p.write_new(out / 'receipt.json', p.canonical(receipt) + '\n')
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--corpus', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args(argv)
    try:
        print(p.canonical(repair(args.corpus, args.out, args.execute)))
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print('{"status":"ERROR","errorCode":"CRLF_REPAIR_FAILED_NO_SOURCE_TEXT_LOGGED"}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
