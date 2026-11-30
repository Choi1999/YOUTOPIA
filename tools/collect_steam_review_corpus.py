"""Cursor-based, resumable public Korean Steam review collection.

Collection is explicit CLI work. This module never calls Steam on import, uses no
API key/GPU, and keeps original text plus publication/update/observation times.
Only private SQLite/export paths are accepted. Tests inject the HTTP transport.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import ssl
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener
import uuid

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROW_SCHEMA = 'youtopia.review-corpus.row.v1'
TRANSFER_SCHEMA = 'youtopia.review-corpus.transfer.v1'
COLLECTION_SCHEMA = 'youtopia.review-corpus.collection.v1'
REQUEST_POLICY = {'language': 'koreana', 'filter': 'recent', 'num_per_page': 100,
                  'review_type': 'all', 'purchase_type': 'all', 'filter_offtopic_activity': 0}
REVISION_FIELDS = ('appId', 'reviewId', 'language', 'text', 'textSha256', 'createdAt',
                   'updatedAt', 'votedUp', 'playtimeAtReviewMinutes')
RESUMABLE = {'RUNNING', 'PAGE_LIMIT', 'REVIEW_LIMIT', 'SOURCE_ERROR'}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode('utf-8')).hexdigest()


def source_digest(value):
    # Escaped canonical source JSON can identify even a rejected lone surrogate.
    return digest(json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False))


def parse(value):
    def pairs(items):
        result = {}
        for key, item in items:
            if key in result:
                raise ValueError('DUPLICATE_JSON_FIELD')
            result[key] = item
        return result
    def invalid(_):
        raise ValueError('NONFINITE_JSON')
    return json.loads(value, object_pairs_hook=pairs, parse_constant=invalid)


def instant(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset().total_seconds() != 0:
        raise ValueError('ACTUAL_UTC_CLOCK_REQUIRED')
    return value.isoformat(timespec='microseconds' if value.microsecond else 'seconds').replace('+00:00', 'Z')


def utc(value):
    if not isinstance(value, str) or not value.endswith('Z'):
        raise ValueError('UTC_INSTANT_REQUIRED')
    try:
        result = datetime.fromisoformat(value[:-1] + '+00:00')
    except ValueError:
        raise ValueError('UTC_INSTANT_REQUIRED') from None
    instant(result)
    return result


def now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def epoch(value):
    if type(value) is not int or value < 0:
        raise ValueError('NONNEGATIVE_INTEGER_UNIX_SECONDS_REQUIRED')
    try:
        return datetime.fromtimestamp(value, timezone.utc)
    except (ValueError, OSError, OverflowError):
        raise ValueError('SOURCE_TIMESTAMP_OUT_OF_RANGE') from None


def app_id(value):
    if type(value) is not int or not 1 <= value <= 4294967295:
        raise ValueError('VALID_STEAM_APP_ID_REQUIRED')
    return value


def minutes(value):
    if value is not None and (type(value) is not int or not 0 <= value <= 2**63 - 1):
        raise ValueError('NONNEGATIVE_PLAYTIME_MINUTES_REQUIRED')
    return value


def normalize_review(item, appid, fetched_at, collected_at, collection_id, page_id):
    """Publication time is never replaced with collection or inference time."""
    app_id(appid); fetched, collected = utc(fetched_at), utc(collected_at)
    if collected < fetched or not isinstance(item, dict):
        raise ValueError('INVALID_SOURCE_OBSERVATION')
    review_id = item.get('recommendationid'); body = item.get('review')
    if (not isinstance(review_id, str) or not re.fullmatch(r'[0-9]{1,20}', review_id)
            or item.get('language') != 'koreana' or not isinstance(body, str)
            or not body.strip() or len(body) > 50000 or type(item.get('voted_up')) is not bool):
        raise ValueError('INVALID_KOREAN_SOURCE_REVIEW')
    try:
        body.encode('utf-8', errors='strict')
    except UnicodeError:
        raise ValueError('INVALID_SOURCE_UNICODE') from None
    created, updated = epoch(item.get('timestamp_created')), epoch(item.get('timestamp_updated'))
    if not created <= updated <= fetched:
        raise ValueError('SOURCE_TIMESTAMP_ORDER_OR_FUTURE_ERROR')
    author = item.get('author', {})
    if not isinstance(author, dict):
        raise ValueError('INVALID_PLAYTIME_CONTAINER')
    row = {'schema': ROW_SCHEMA, 'appId': appid, 'reviewId': review_id, 'language': 'korean',
           'text': body, 'textSha256': digest(body), 'createdAt': instant(created), 'updatedAt': instant(updated),
           'fetchedAt': fetched_at, 'collectedAt': collected_at, 'votedUp': item['voted_up'],
           'playtimeAtReviewMinutes': minutes(author.get('playtime_at_review')),
           'playtimeTotalMinutes': minutes(author.get('playtime_forever')),
           'source': {'platform': 'STEAM', 'sourceLanguage': 'koreana', 'timestampUnit': 'unix_seconds',
                      'collectionId': collection_id, 'pageId': page_id}}
    row['revisionSha256'] = digest(canonical({key: row[key] for key in REVISION_FIELDS}))
    return row


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('PUBLIC_STEAM_REDIRECT_REJECTED')


def public_http(url, timeout):
    if not re.fullmatch(r'https://api\.steampowered\.com/IUserReviewsService/GetAppReviews/v1/\?input_json=.+', url):
        raise ValueError('PUBLIC_STEAM_ENDPOINT_REQUIRED')
    opener = build_opener(ProxyHandler({}), NoRedirect(), HTTPSHandler(context=ssl.create_default_context()))
    request = Request(url, headers={'User-Agent': 'YOUTOPIA-Review-Corpus/1.0', 'Accept': 'application/json'})
    with opener.open(request, timeout=timeout) as response:
        body = response.read(32 * 1024 * 1024 + 1)
    if len(body) > 32 * 1024 * 1024:
        raise ValueError('SOURCE_PAGE_TOO_LARGE')
    return parse(body.decode('utf-8', errors='strict'))


class SteamClient:
    def __init__(self, transport=public_http, clock=time.monotonic, sleeper=time.sleep, utc_clock=now,
                 timeout=10, interval=1., attempts=3, publication_since=None, as_of=None):
        if (type(timeout) is not int or not 1 <= timeout <= 30 or type(attempts) is not int
                or not 1 <= attempts <= 3 or not math.isfinite(interval) or interval < 1):
            raise ValueError('BOUNDED_PUBLIC_REQUEST_SETTINGS_REQUIRED')
        self.transport, self.clock, self.sleep, self.utc_clock = transport, clock, sleeper, utc_clock
        self.timeout, self.interval, self.attempts, self.last = timeout, interval, attempts, None
        self.publication_since, self.as_of = publication_since, as_of

    def page(self, appid, cursor):
        app_id(appid)
        if not isinstance(cursor, str) or not cursor or len(cursor) > 8192:
            raise ValueError('BOUNDED_STEAM_CURSOR_REQUIRED')
        params = {'appid': appid, 'filter': 1, 'languages': ['koreana'], 'num_per_page': 100,
                  'review_type': 0, 'purchase_type': 1, 'filter_offtopic_activity': False, 'cursor': cursor}
        if self.as_of is not None:
            params['date_range_start'] = math.ceil(utc(self.publication_since).timestamp()) if self.publication_since else 0
            params['date_range_end'] = math.ceil(utc(self.as_of).timestamp()) - 1
        url = 'https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/?' + urlencode({'input_json': canonical(params)})
        for attempt in range(self.attempts):
            if self.last is not None:
                self.sleep(max(0, self.interval - (self.clock() - self.last)))
            self.last = self.clock()
            try:
                payload = self.transport(url, self.timeout)
                result = payload.get('response', payload) if isinstance(payload, dict) else None
                if (not isinstance(result, dict) or 'success' in result
                        or not isinstance(result.get('query_summary'), dict)
                        or not isinstance(result.get('cursor'), str)
                        or not isinstance(result.get('reviews', []), list) or len(result.get('reviews', [])) > 100):
                    raise ValueError('INVALID_STEAM_PAGE_CONTRACT')
                # The service API has no success field. An HTTP-successful,
                # validated service page is adapted to the internal page shape.
                result = {**result, 'reviews': result.get('reviews', []), 'success': 1}
                fetched = instant(self.utc_clock())
                return result, fetched, source_digest(result)
            except HTTPError as exc:
                retryable = exc.code in (408, 429, 500, 502, 503, 504)
            except (TimeoutError, URLError, OSError):
                retryable = True
            if not retryable or attempt + 1 == self.attempts:
                raise ValueError('BOUNDED_STEAM_REQUEST_FAILED') from None
            self.sleep(min(2 ** attempt, 4))
        raise ValueError('BOUNDED_STEAM_REQUEST_FAILED')


def private_path(path, must_exist=False):
    path = Path(path).absolute()
    if (path.is_symlink() or any(p.is_symlink() for p in path.parents)
            or path.is_relative_to(HERE.parent) or (must_exist and not path.is_dir())):
        raise ValueError('PRIVATE_REGULAR_PATH_OUTSIDE_REPOSITORY_REQUIRED')
    return path


def write_new(path, value):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        stream.write(canonical(value) + '\n'); stream.flush(); os.fsync(stream.fileno())


def database(root):
    path = private_path(root, True) / 'corpus.sqlite3'
    if path.is_symlink():
        raise ValueError('REGULAR_CORPUS_DATABASE_REQUIRED')
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys=ON')
    connection.execute('PRAGMA synchronous=FULL')
    return connection


def prepare(root, app_ids, publication_since=None, as_of=None, utc_clock=now):
    root = private_path(root)
    if root.exists() or not app_ids or len(app_ids) > 20 or len(set(app_ids)) != len(app_ids):
        raise ValueError('NEW_PRIVATE_CORPUS_AND_UNIQUE_APPS_REQUIRED')
    for value in app_ids: app_id(value)
    started = utc_clock(); upper = utc(as_of) if as_of else started
    lower = utc(publication_since) if publication_since else None
    if upper > started or (lower and lower >= upper):
        raise ValueError('NONFUTURE_ORDERED_PUBLICATION_WINDOW_REQUIRED')
    config = {'schema': COLLECTION_SCHEMA, 'collectionId': str(uuid.uuid4()), 'appIds': app_ids,
              'createdAt': instant(started), 'asOf': instant(upper),
              'publicationSince': instant(lower) if lower else None, 'publicationBefore': instant(upper),
              'requestPolicy': REQUEST_POLICY, 'atomicSourceSnapshot': False,
              'revisionHashFields': list(REVISION_FIELDS), 'timestampUnit': 'unix_seconds',
              'collectorVersion': 'steam-korean-service-v2',
              'collectorCodeSha256': digest(Path(__file__).read_bytes())}
    root.mkdir(parents=True, mode=0o700)
    write_new(root / 'collection.json', config)
    write_new(root / 'READY.json', {'schema': COLLECTION_SCHEMA, 'collectionSha256': digest(canonical(config) + '\n')})
    with database(root) as db:
        db.executescript('''
CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE app (app_id INTEGER PRIMARY KEY, cursor TEXT NOT NULL, state TEXT NOT NULL,
 pages INTEGER NOT NULL DEFAULT 0, ordering_verified INTEGER NOT NULL DEFAULT 1,
 last_created INTEGER, no_progress INTEGER NOT NULL DEFAULT 0, cursor_exhausted INTEGER NOT NULL DEFAULT 0,
 error_code TEXT);
CREATE TABLE page (page_id TEXT PRIMARY KEY, app_id INTEGER NOT NULL REFERENCES app(app_id),
 cursor_in TEXT NOT NULL, cursor_out TEXT, fetched_at TEXT NOT NULL, response_sha256 TEXT NOT NULL,
 accepted INTEGER NOT NULL, quarantined INTEGER NOT NULL, outside_window INTEGER NOT NULL,
 UNIQUE(app_id,cursor_in));
CREATE TABLE revision (app_id INTEGER NOT NULL, review_id TEXT NOT NULL, revision_sha256 TEXT NOT NULL,
 created_at TEXT NOT NULL, json TEXT NOT NULL, PRIMARY KEY(app_id,review_id,revision_sha256));
CREATE TABLE current_review (app_id INTEGER NOT NULL, review_id TEXT NOT NULL, revision_sha256 TEXT NOT NULL,
 updated_at TEXT NOT NULL, collected_at TEXT NOT NULL, json TEXT NOT NULL, PRIMARY KEY(app_id,review_id));
CREATE TABLE observation (page_id TEXT NOT NULL REFERENCES page(page_id), row_index INTEGER NOT NULL,
 app_id INTEGER NOT NULL, review_id TEXT NOT NULL, revision_sha256 TEXT NOT NULL, json TEXT NOT NULL,
 PRIMARY KEY(page_id,row_index));
CREATE TABLE quarantine (page_id TEXT NOT NULL REFERENCES page(page_id), row_index INTEGER NOT NULL,
 app_id INTEGER NOT NULL, reason TEXT NOT NULL, source_row_sha256 TEXT NOT NULL,
 PRIMARY KEY(page_id,row_index));
''')
        db.execute('INSERT INTO metadata VALUES (?,?)', ('collection_sha256', digest(canonical(config) + '\n')))
        db.executemany('INSERT INTO app(app_id,cursor,state) VALUES (?,\'*\',\'RUNNING\')', [(x,) for x in app_ids])
    os.chmod(root / 'corpus.sqlite3', 0o600)
    return config


def configuration(root):
    root = private_path(root, True)
    for name in ('collection.json', 'READY.json', 'corpus.sqlite3'):
        if (root / name).is_symlink() or not (root / name).is_file():
            raise ValueError('COMPLETE_REGULAR_CORPUS_REQUIRED')
    payload = (root / 'collection.json').read_bytes(); ready = parse((root / 'READY.json').read_text())
    config = parse(payload.decode('utf-8'))
    if (ready.get('schema') != COLLECTION_SCHEMA or ready.get('collectionSha256') != digest(payload)
            or config.get('requestPolicy') != REQUEST_POLICY
            or config.get('collectorCodeSha256') != digest(Path(__file__).read_bytes())):
        raise ValueError('CORPUS_COLLECTION_IDENTITY_CHANGED')
    with database(root) as db:
        if db.execute('SELECT value FROM metadata WHERE key=?', ('collection_sha256',)).fetchone()[0] != digest(payload):
            raise ValueError('CORPUS_DATABASE_IDENTITY_CHANGED')
    return config


@contextmanager
def collection_lock(root):
    path = Path(root) / 'collect.lock'
    if path.is_symlink(): raise ValueError('REGULAR_COLLECTION_LOCK_REQUIRED')
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: raise ValueError('CORPUS_COLLECTION_ALREADY_RUNNING') from None
        yield
    finally:
        os.close(fd)


def commit_page(db, config, app, payload, fetched_at, response_hash, collected_at):
    """Rows/revisions/observations and cursor move are one SQLite transaction."""
    appid = app['app_id']; page_id = str(uuid.uuid4()); records = payload['reviews']
    cursor_out = payload.get('cursor')
    if cursor_out is not None and (not isinstance(cursor_out, str) or not cursor_out or len(cursor_out) > 8192):
        raise ValueError('INVALID_NEXT_STEAM_CURSOR')
    accepted, bad, outside, created, new_revisions = [], [], 0, [], 0
    page_publication_dates = {}
    lower = utc(config['publicationSince']) if config['publicationSince'] else None
    upper = utc(config['publicationBefore'])
    for index, item in enumerate(records):
        try:
            row = normalize_review(item, appid, fetched_at, collected_at, config['collectionId'], page_id)
            source_created = utc(row['createdAt']); created.append(int(source_created.timestamp()))
            if not ((lower is None or lower <= source_created) and source_created < upper):
                outside += 1; continue
            old = db.execute('SELECT created_at FROM revision WHERE app_id=? AND review_id=? LIMIT 1',
                             (appid, row['reviewId'])).fetchone()
            if ((old is not None and old['created_at'] != row['createdAt'])
                    or (row['reviewId'] in page_publication_dates and page_publication_dates[row['reviewId']] != row['createdAt'])):
                raise ValueError('SAME_REVIEW_PUBLICATION_TIME_CHANGED')
            page_publication_dates[row['reviewId']] = row['createdAt']
            accepted.append((index, row))
        except (ValueError, TypeError, OverflowError):
            bad.append((index, 'INVALID_OR_CONFLICTING_SOURCE_ROW', source_digest(item)))
    ordered = bool(app['ordering_verified']) and not bad
    previous = app['last_created']
    for value in created:
        if previous is not None and value > previous: ordered = False
        previous = value
    state = 'RUNNING'; exhausted = not records
    if exhausted: state = 'HISTORY_EXHAUSTED'
    elif lower is not None and ordered and created and all(x < int(lower.timestamp()) for x in created): state = 'WINDOW_BOUND_REACHED'
    elif cursor_out is None: state = 'CURSOR_UNAVAILABLE'
    elif cursor_out == app['cursor'] or db.execute('SELECT 1 FROM page WHERE app_id=? AND cursor_in=?', (appid, cursor_out)).fetchone(): state = 'CURSOR_LOOP'
    db.execute('BEGIN IMMEDIATE')
    try:
        db.execute('INSERT INTO page VALUES (?,?,?,?,?,?,?,?,?)',
                   (page_id, appid, app['cursor'], cursor_out, fetched_at, response_hash, len(accepted), len(bad), outside))
        for index, row in accepted:
            encoded = canonical(row)
            cur = db.execute('INSERT OR IGNORE INTO revision VALUES (?,?,?,?,?)',
                (appid, row['reviewId'], row['revisionSha256'], row['createdAt'], encoded))
            new_revisions += cur.rowcount
            db.execute('INSERT INTO observation VALUES (?,?,?,?,?,?)',
                (page_id, index, appid, row['reviewId'], row['revisionSha256'], encoded))
            previous_row = db.execute('SELECT updated_at,collected_at FROM current_review WHERE app_id=? AND review_id=?',
                                      (appid, row['reviewId'])).fetchone()
            if (previous_row is None or (utc(row['updatedAt']), utc(row['collectedAt'])) >=
                    (utc(previous_row['updated_at']), utc(previous_row['collected_at']))):
                db.execute('''INSERT INTO current_review VALUES (?,?,?,?,?,?) ON CONFLICT(app_id,review_id) DO UPDATE SET
 revision_sha256=excluded.revision_sha256,updated_at=excluded.updated_at,collected_at=excluded.collected_at,json=excluded.json''',
                    (appid, row['reviewId'], row['revisionSha256'], row['updatedAt'], row['collectedAt'], encoded))
        db.executemany('INSERT INTO quarantine VALUES (?,?,?,?,?)',
                       [(page_id, index, appid, reason, checksum) for index, reason, checksum in bad])
        # A historical request must traverse newer pages before reaching its
        # publication window. Those intentionally excluded rows are progress,
        # not repeated in-window revisions. Cursor/page budgets still bound it.
        no_progress = app['no_progress'] + 1 if records and not new_revisions and not outside else 0
        if state == 'RUNNING' and no_progress >= 3: state = 'NO_NEW_REVISION_PROGRESS'
        db.execute('''UPDATE app SET cursor=?,state=?,pages=pages+1,ordering_verified=?,last_created=?,
 no_progress=?,cursor_exhausted=?,error_code=NULL WHERE app_id=?''',
            (cursor_out or app['cursor'], state, int(ordered), previous, no_progress, int(exhausted), appid))
        db.commit()
    except BaseException:
        db.rollback(); raise
    return {'appId': appid, 'state': state, 'acceptedObservations': len(accepted),
            'newRevisions': new_revisions, 'quarantined': len(bad), 'outsideWindow': outside}


def collect(root, client=None, max_pages_per_app=1000, review_budget_per_app=100000, utc_clock=now):
    if (type(max_pages_per_app) is not int or not 1 <= max_pages_per_app <= 10000
            or type(review_budget_per_app) is not int or not 1 <= review_budget_per_app <= 1000000):
        raise ValueError('BOUNDED_COLLECTION_BUDGET_REQUIRED')
    config = configuration(root); client = client or SteamClient(publication_since=config['publicationSince'], as_of=config['publicationBefore'])
    with collection_lock(root), database(root) as db:
        for appid in config['appIds']:
            initial = db.execute('SELECT * FROM app WHERE app_id=?', (appid,)).fetchone()
            if initial['state'] not in RESUMABLE: continue
            for _ in range(max_pages_per_app):
                app = db.execute('SELECT * FROM app WHERE app_id=?', (appid,)).fetchone()
                count = db.execute('SELECT count(*) FROM current_review WHERE app_id=?', (appid,)).fetchone()[0]
                if count >= review_budget_per_app:
                    db.execute('UPDATE app SET state=? WHERE app_id=?', ('REVIEW_LIMIT', appid)); db.commit(); break
                try:
                    payload, fetched, response_hash = client.page(appid, app['cursor'])
                    event = commit_page(db, config, app, payload, fetched, response_hash, instant(utc_clock()))
                except (ValueError, OSError, TimeoutError):
                    db.rollback()
                    db.execute('UPDATE app SET state=?,error_code=? WHERE app_id=?', ('SOURCE_ERROR', 'SOURCE_PAGE_FAILED', appid)); db.commit()
                    print(canonical({'appId': appid, 'state': 'SOURCE_ERROR', 'errorCode': 'SOURCE_PAGE_FAILED'}), flush=True)
                    break
                print(canonical(event), flush=True)
                if event['state'] != 'RUNNING': break
            else:
                db.execute('UPDATE app SET state=? WHERE app_id=?', ('PAGE_LIMIT', appid)); db.commit()
    return status(root)


def status(root):
    config = configuration(root); apps = []
    with database(root) as db:
        db.execute('BEGIN')
        for row in db.execute('SELECT * FROM app ORDER BY app_id'):
            appid = row['app_id']
            unique = db.execute('SELECT count(*) FROM current_review WHERE app_id=?', (appid,)).fetchone()[0]
            revisions = db.execute('SELECT count(*),min(created_at),max(created_at) FROM revision WHERE app_id=?', (appid,)).fetchone()
            rejected = db.execute('SELECT count(*) FROM quarantine WHERE app_id=?', (appid,)).fetchone()[0]
            complete = row['state'] in ('HISTORY_EXHAUSTED', 'WINDOW_BOUND_REACHED') and rejected == 0
            apps.append({'appId': appid, 'state': row['state'], 'coverage': 'COMPLETE_FOR_QUERY' if complete else 'PARTIAL',
                         'cursorExhausted': bool(row['cursor_exhausted']),
                         'fullHistory': complete and config['publicationSince'] is None and bool(row['cursor_exhausted']),
                         'pages': row['pages'], 'uniqueReviews': unique, 'revisions': revisions[0], 'quarantined': rejected,
                         'createdAtMin': revisions[1], 'createdAtMax': revisions[2], 'createdOrderVerified': bool(row['ordering_verified']),
                         'errorCode': row['error_code']})
    return {'schema': COLLECTION_SCHEMA, 'collectionId': config['collectionId'], 'asOf': config['asOf'],
            'publicationSince': config['publicationSince'], 'publicationBefore': config['publicationBefore'],
            'requestPolicy': config['requestPolicy'], 'atomicSourceSnapshot': False, 'apps': apps,
            'allQueriesComplete': all(x['coverage'] == 'COMPLETE_FOR_QUERY' for x in apps),
            'fullHistoryForEveryApp': all(x['fullHistory'] for x in apps), 'apiKeyUsed': False, 'gpuUsed': False}


def export(root, output):
    config = configuration(root); output = private_path(output)
    source = Path(root).absolute()
    if output.exists() or output.is_relative_to(source) or source.is_relative_to(output):
        raise ValueError('NEW_PRIVATE_EXPORT_OUTSIDE_CORPUS_REQUIRED')
    output.mkdir(parents=True, mode=0o700); files = {}
    with collection_lock(root), database(root) as db:
        db.execute('BEGIN')
        queries = {'reviews.jsonl': 'SELECT json FROM current_review ORDER BY app_id,review_id',
                   'revisions.jsonl': 'SELECT json FROM revision ORDER BY app_id,review_id,revision_sha256',
                   'observations.jsonl': 'SELECT json FROM observation ORDER BY page_id,row_index',
                   'quarantine.jsonl': 'SELECT page_id,row_index,app_id,reason,source_row_sha256 FROM quarantine ORDER BY page_id,row_index'}
        for name, query in queries.items():
            checksum = hashlib.sha256(); count = 0; size = 0
            fd = os.open(output / name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, 'wb') as stream:
                for row in db.execute(query):
                    value = row[0] if name != 'quarantine.jsonl' else canonical(dict(row))
                    payload = (value + '\n').encode('utf-8'); stream.write(payload); checksum.update(payload)
                    count += 1; size += len(payload)
                stream.flush(); os.fsync(stream.fileno())
            files[name] = {'sha256': checksum.hexdigest(), 'bytes': size, 'rows': count}
        db.commit()
        summary = status(root)
    manifest = {'schema': TRANSFER_SCHEMA, **{k: v for k, v in summary.items() if k != 'schema'},
                'sourceCreatedAt': config['createdAt'], 'exportedAt': instant(now()), 'files': files,
                'revisionHashFields': list(REVISION_FIELDS),
                'collectorVersion': config['collectorVersion'], 'collectorCodeSha256': config['collectorCodeSha256'],
                'limits': ['Live public API traversal is not an atomic historical snapshot.',
                           'Deleted/private/unavailable reviews and edits outside refreshed pages cannot be certified.',
                           'Recent-window completion does not mean full review history was collected.']}
    write_new(output / 'manifest.json', manifest)
    write_new(output / 'READY.json', {'schema': TRANSFER_SCHEMA, 'manifestSha256': digest(canonical(manifest) + '\n')})
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=('collect', 'status', 'export'), required=True)
    parser.add_argument('--out', required=True, help='Private corpus/checkpoint directory')
    parser.add_argument('--app-ids', nargs='+', type=int)
    parser.add_argument('--since', help='Inclusive publication cutoff, UTC Z; omission requests history')
    parser.add_argument('--as-of', help='Exclusive publication cutoff, UTC Z; default actual start')
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--max-pages-per-app', type=int, default=1000)
    parser.add_argument('--review-budget-per-app', type=int, default=100000)
    parser.add_argument('--export-out')
    args = parser.parse_args(argv)
    try:
        if args.stage == 'collect':
            if args.resume:
                config = configuration(args.out)
                if ((args.app_ids is not None and args.app_ids != config['appIds'])
                        or (args.since is not None and args.since != config['publicationSince'])
                        or (args.as_of is not None and args.as_of != config['asOf'])):
                    raise ValueError('RESUME_CANNOT_CHANGE_PUBLICATION_SCOPE')
            else:
                prepare(args.out, args.app_ids or [], args.since, args.as_of)
            result = collect(args.out, max_pages_per_app=args.max_pages_per_app, review_budget_per_app=args.review_budget_per_app)
        elif args.stage == 'status': result = status(args.out)
        else:
            if not args.export_out: raise ValueError('NEW_EXPORT_DIRECTORY_REQUIRED')
            result = export(args.out, args.export_out)
        print(canonical(result), flush=True)
        return 0 if result.get('allQueriesComplete') else 2
    except (ValueError, OSError, sqlite3.Error) as exc:
        code = str(exc)
        safe = code if re.fullmatch(r'[A-Z][A-Z0-9_]{2,100}', code) else type(exc).__name__
        print(canonical({'status': 'ERROR', 'errorCode': safe}), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
