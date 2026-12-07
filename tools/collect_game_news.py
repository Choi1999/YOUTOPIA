"""Explicit, keyless collection of bounded official Steam announcement samples.

No network, publication, scheduler changes or other work happens on import.
The application serves only validated file snapshots; it never calls this tool.
"""
import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
from html.parser import HTMLParser
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import ssl
import stat
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener

ENDPOINT = 'https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/'
FEED = 'steam_community_announcements'
SNAPSHOT_SCHEMA = 'youtopia.game-news.snapshot.v1'
ENVELOPE_SCHEMA = 'youtopia.game-news.envelope.v1'
MAX_SOURCE_BYTES = 2 * 1024 * 1024
MAX_PAYLOAD_BYTES = 2 * 1024 * 1024
MAX_ENVELOPE_BYTES = 3 * 1024 * 1024
MAX_LENGTH = 2000
STOPS = {'EMPTY_RESPONSE', 'WINDOW_BOUNDARY', 'SHORT_PAGE', 'PAGE_LIMIT',
         'REQUEST_FAILED', 'NON_ADVANCING_CURSOR'}
REPOSITORY = Path(__file__).resolve().parent.parent


class NewsError(ValueError):
    """Only fixed diagnostics leave this boundary, never source response bodies."""


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(value).hexdigest()


def parse(value):
    def pairs(items):
        result = {}
        for key, item in items:
            if key in result:
                raise NewsError('DUPLICATE_JSON_FIELD')
            result[key] = item
        return result
    def invalid(_):
        raise NewsError('NONFINITE_JSON')
    try:
        return json.loads(value, object_pairs_hook=pairs, parse_constant=invalid)
    except (json.JSONDecodeError, UnicodeError, RecursionError):
        raise NewsError('SOURCE_JSON_INVALID') from None


def app_id(value):
    if type(value) is not int or not 1 <= value <= 4294967295:
        raise NewsError('INVALID_APP_ID')
    return value


def news_id(value):
    if (not isinstance(value, str) or re.fullmatch(r'[0-9]{1,20}', value) is None
            or not 1 <= int(value) <= 18446744073709551615):
        raise NewsError('INVALID_ANNOUNCEMENT_ID')
    return value


def instant(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise NewsError('UTC_CLOCK_REQUIRED')
    return value.isoformat(timespec='microseconds' if value.microsecond else 'seconds').replace('+00:00', 'Z')


def utc(value):
    if not isinstance(value, str) or not value.endswith('Z'):
        raise NewsError('UTC_INSTANT_REQUIRED')
    try:
        result = datetime.fromisoformat(value[:-1] + '+00:00')
    except ValueError:
        raise NewsError('UTC_INSTANT_REQUIRED') from None
    instant(result)
    return result


def epoch(value):
    if type(value) is not int or value < 0:
        raise NewsError('INVALID_SOURCE_DATE')
    try:
        return datetime.fromtimestamp(value, timezone.utc)
    except (ValueError, OverflowError, OSError):
        raise NewsError('INVALID_SOURCE_DATE') from None


def now():
    return datetime.now(timezone.utc)


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style', 'noscript', 'iframe', 'object'}:
            self.hidden.append(tag)
        elif not self.hidden and tag in {'br', 'p', 'div', 'li', 'h1', 'h2', 'h3', 'tr'}:
            self.parts.append(' ')

    def handle_endtag(self, tag):
        if tag in self.hidden:
            self.hidden = self.hidden[:self.hidden.index(tag)]
        elif not self.hidden:
            self.parts.append(' ')

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def snippet(value, maximum):
    if not isinstance(value, str) or len(value) > 100000:
        raise NewsError('INVALID_SOURCE_TEXT')
    try:
        value.encode('utf-8', errors='strict')
        parser = PlainText()
        parser.feed(value)
        parser.close()
        text = ''.join(parser.parts)
        # Steam announcements also use BBCode. Strip markup, not its visible text.
        text = re.sub(r'\[/?(?:url|img|b|i|u|strike|h[1-6]|list|olist|li|quote|code|table|tr|td)(?:=[^\]]*)?\]', ' ', text, flags=re.I)
        text = text.replace('<', ' ').replace('>', ' ')
        text = ''.join(character for character in text if character >= ' ' or character in '\n\r\t')
        return ' '.join(text.split())[:maximum]
    except (ValueError, UnicodeError):
        raise NewsError('INVALID_SOURCE_TEXT') from None


def trusted_url(value, appid, gid):
    if (not isinstance(value, str) or len(value) > 512
            or any(character < ' ' or character in '<>\\' for character in value)):
        raise NewsError('UNTRUSTED_ANNOUNCEMENT_URL')
    try:
        parts = urlsplit(value)
        if (parts.scheme != 'https' or parts.username is not None or parts.password is not None
                or parts.port is not None or parts.query or parts.fragment):
            raise NewsError('UNTRUSTED_ANNOUNCEMENT_URL')
    except ValueError:
        raise NewsError('UNTRUSTED_ANNOUNCEMENT_URL') from None
    allowed = ((parts.netloc == 'store.steampowered.com'
                and re.fullmatch(r'/news/app/' + str(appid) + r'/view/[0-9]{1,20}', parts.path))
               or (parts.netloc == 'steamcommunity.com'
                   and re.fullmatch(r'/games/' + str(appid) + r'/announcements/detail/[0-9]{1,20}', parts.path))
               or (parts.netloc == 'steamstore-a.akamaihd.net'
                   and re.fullmatch(r'/news/externalpost/steam_community_announcements/[0-9]{1,20}', parts.path)))
    if not allowed:
        raise NewsError('UNTRUSTED_ANNOUNCEMENT_URL')
    return value


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise NewsError('STEAM_REDIRECT_REJECTED')


class SteamNewsClient:
    def __init__(self, timeout=10, retries=1, sleeper=time.sleep, opener=None):
        if type(timeout) is not int or not 1 <= timeout <= 30 or retries not in (0, 1) or type(retries) is not int:
            raise NewsError('INVALID_HTTP_LIMITS')
        self.timeout = timeout
        self.retries = retries
        self.sleeper = sleeper
        self.opener = opener or build_opener(ProxyHandler({}), NoRedirect(), HTTPSHandler(context=ssl.create_default_context()))

    def fetch(self, appid, count, enddate):
        if type(count) is not int or not 1 <= count <= 100 or type(enddate) is not int or enddate < 0:
            raise NewsError('INVALID_REQUEST_LIMITS')
        parameters = {'appid': app_id(appid), 'count': count, 'maxlength': MAX_LENGTH,
                      'format': 'json', 'enddate': enddate}
        url = ENDPOINT + '?' + urlencode(parameters)
        for attempt in range(self.retries + 1):
            retry = False
            try:
                request = Request(url, headers={'Accept': 'application/json', 'Accept-Encoding': 'identity',
                                               'User-Agent': 'YOUTOPIA-News-Snapshot/1.0'})
                with self.opener.open(request, timeout=self.timeout) as response:
                    body = response.read(MAX_SOURCE_BYTES + 1)
                if len(body) > MAX_SOURCE_BYTES:
                    raise NewsError('STEAM_RESPONSE_TOO_LARGE')
                return parse(body.decode('utf-8', errors='strict'))
            except HTTPError as error:
                status = error.code
                error.close()
                retry = status == 429 or 500 <= status < 600
                code = 'STEAM_TEMPORARY_HTTP_ERROR' if retry else 'STEAM_REQUEST_REJECTED'
            except (URLError, TimeoutError, ConnectionError, HTTPException):
                retry = True
                code = 'STEAM_NETWORK_ERROR'
            except UnicodeError:
                raise NewsError('SOURCE_JSON_INVALID') from None
            if not retry or attempt == self.retries:
                raise NewsError(code) from None
            self.sleeper(.5)
        raise NewsError('STEAM_REQUEST_FAILED')


def source_page(value, appid, count, observed_at):
    if not isinstance(value, dict) or not isinstance(value.get('appnews'), dict):
        raise NewsError('INVALID_STEAM_NEWS_RESPONSE')
    page = value['appnews']
    if type(page.get('appid')) is not int or page['appid'] != appid:
        raise NewsError('SOURCE_APP_ID_MISMATCH')
    rows = page.get('newsitems')
    if not isinstance(rows, list) or len(rows) > count:
        raise NewsError('INVALID_STEAM_NEWS_ITEMS')
    accepted = []
    dates = []
    for row in rows:
        if not isinstance(row, dict):
            raise NewsError('INVALID_STEAM_NEWS_ITEMS')
        published = epoch(row.get('date'))
        if published > observed_at:
            raise NewsError('FUTURE_SOURCE_DATE')
        dates.append(published)
        # Mixed Steam news feeds can contain third-party stories about other apps.
        # Their dates still govern pagination, but they are never published.
        if row.get('feedname') != FEED:
            continue
        if type(row.get('appid')) is not int or row['appid'] != appid:
            raise NewsError('SOURCE_ITEM_APP_ID_MISMATCH')
        if type(row.get('feed_type')) is not int or row['feed_type'] != 1:
            raise NewsError('INVALID_OFFICIAL_FEED_TYPE')
        gid = news_id(row.get('gid'))
        title = snippet(row.get('title'), 300)
        if not title:
            raise NewsError('EMPTY_ANNOUNCEMENT_TITLE')
        accepted.append({'id': gid, 'title': title, 'url': trusted_url(row.get('url'), appid, gid),
                         'publishedAt': instant(published), 'summary': snippet(row.get('contents', ''), 800),
                         'sourceFeed': FEED})
    return rows, accepted, dates


def collect(appid, client=None, count=100, max_pages=2, clock=now):
    app_id(appid)
    if type(count) is not int or not 1 <= count <= 100 or type(max_pages) is not int or not 1 <= max_pages <= 3:
        raise NewsError('INVALID_COLLECTION_LIMITS')
    client = client or SteamNewsClient()
    started = clock()
    instant(started)
    cursor = int(started.timestamp()) + 1
    boundary = started - timedelta(days=30)
    seen = {}
    pages = returned = 0
    stop = 'PAGE_LIMIT'
    for _ in range(max_pages):
        try:
            raw = client.fetch(appid, count, cursor)
            rows, accepted, dates = source_page(raw, appid, count, clock())
            # Validate a complete page before mutating accepted state.
            page_seen = dict(seen)
            for item in accepted:
                if item['id'] in page_seen and page_seen[item['id']] != item:
                    raise NewsError('CONFLICTING_ANNOUNCEMENT_REVISION')
                page_seen[item['id']] = item
        except (NewsError, TimeoutError, URLError, OSError):
            if pages == 0:
                raise NewsError('FIRST_PAGE_FAILED_NO_SNAPSHOT') from None
            stop = 'REQUEST_FAILED'
            break
        pages += 1
        returned += len(rows)
        for item in accepted:
            if utc(item['publishedAt']) >= boundary:
                seen[item['id']] = item
        if not rows:
            stop = 'EMPTY_RESPONSE'
            break
        oldest = min(dates)
        if oldest < boundary:
            stop = 'WINDOW_BOUNDARY'
            break
        if len(rows) < count:
            stop = 'SHORT_PAGE'
            break
        next_cursor = int(oldest.timestamp()) + 1
        if next_cursor >= cursor:
            stop = 'NON_ADVANCING_CURSOR'
            break
        # Overlap the boundary second even for an exclusive enddate endpoint.
        # Never decrement past same-second rows just to force progress.
        cursor = next_cursor
    fetched = clock()
    if fetched < started:
        raise NewsError('CLOCK_MOVED_BACKWARDS')
    items = [item for item in seen.values() if utc(item['publishedAt']) >= fetched - timedelta(days=30)]
    items.sort(key=lambda item: (item['publishedAt'], item['id']), reverse=True)
    snapshot = {'schema': SNAPSHOT_SCHEMA, 'appId': appid, 'fetchedAt': instant(fetched),
                'window': {'from': instant(fetched - timedelta(days=30)), 'to': instant(fetched)},
                'collectionStatus': 'PARTIAL' if stop in {'REQUEST_FAILED', 'NON_ADVANCING_CURSOR'} else 'BOUNDED_SAMPLE',
                'sourceCoverage': 'BOUNDED_FEED_SAMPLE',
                'method': {'name': 'STEAM_GET_NEWS_FOR_APP', 'feed': FEED, 'requestedCount': count,
                           'maxPages': max_pages, 'pagesFetched': pages, 'returnedItems': returned,
                           'acceptedItems': len(items), 'discardedItems': returned - len(items), 'stopReason': stop},
                'items': items}
    validate_snapshot(snapshot)
    return snapshot


def validate_snapshot(snapshot):
    if not isinstance(snapshot, dict) or set(snapshot) != {'schema', 'appId', 'fetchedAt', 'window', 'collectionStatus', 'sourceCoverage', 'method', 'items'}:
        raise NewsError('INVALID_NEWS_SNAPSHOT_FIELDS')
    appid = app_id(snapshot['appId'])
    fetched = utc(snapshot['fetchedAt'])
    if (snapshot['schema'] != SNAPSHOT_SCHEMA or snapshot['sourceCoverage'] != 'BOUNDED_FEED_SAMPLE'
            or snapshot['window'] != {'from': instant(fetched - timedelta(days=30)), 'to': instant(fetched)}):
        raise NewsError('INVALID_NEWS_SNAPSHOT_SCOPE')
    method = snapshot['method']
    if not isinstance(method, dict) or set(method) != {'name', 'feed', 'requestedCount', 'maxPages', 'pagesFetched', 'returnedItems', 'acceptedItems', 'discardedItems', 'stopReason'}:
        raise NewsError('INVALID_NEWS_METHOD_FIELDS')
    limits = {'requestedCount': (1, 100), 'maxPages': (1, 3), 'pagesFetched': (1, 3),
              'returnedItems': (0, 300), 'acceptedItems': (0, 300), 'discardedItems': (0, 300)}
    if any(type(method[key]) is not int or not low <= method[key] <= high for key, (low, high) in limits.items()):
        raise NewsError('INVALID_NEWS_METHOD_LIMITS')
    if (method['name'] != 'STEAM_GET_NEWS_FOR_APP' or method['feed'] != FEED
            or method['stopReason'] not in STOPS or method['pagesFetched'] > method['maxPages']
            or method['returnedItems'] > method['pagesFetched'] * method['requestedCount']
            or method['discardedItems'] > method['returnedItems']
            or method['acceptedItems'] + method['discardedItems'] != method['returnedItems']):
        raise NewsError('INVALID_NEWS_METHOD_SCOPE')
    expected = 'PARTIAL' if method['stopReason'] in {'REQUEST_FAILED', 'NON_ADVANCING_CURSOR'} else 'BOUNDED_SAMPLE'
    if snapshot['collectionStatus'] != expected:
        raise NewsError('INVALID_NEWS_COLLECTION_STATUS')
    items = snapshot['items']
    if not isinstance(items, list) or len(items) != method['acceptedItems']:
        raise NewsError('INVALID_NEWS_ITEM_COUNT')
    seen = set()
    for item in items:
        if not isinstance(item, dict) or set(item) != {'id', 'title', 'url', 'publishedAt', 'summary', 'sourceFeed'}:
            raise NewsError('INVALID_NEWS_ITEM_FIELDS')
        gid = item['id']
        news_id(gid)
        if gid in seen:
            raise NewsError('INVALID_OR_DUPLICATE_NEWS_ID')
        seen.add(gid)
        for field, maximum, empty in (('title', 300, False), ('summary', 800, True)):
            text = item[field]
            if (not isinstance(text, str) or len(text) > maximum or (not empty and not text.strip())
                    or any(character < ' ' for character in text) or '<' in text or '>' in text):
                raise NewsError('INVALID_PLAIN_NEWS_TEXT')
            try:
                text.encode('utf-8', errors='strict')
            except UnicodeError:
                raise NewsError('INVALID_NEWS_UNICODE') from None
        published = utc(item['publishedAt'])
        if not fetched - timedelta(days=30) <= published <= fetched or item['sourceFeed'] != FEED:
            raise NewsError('INVALID_NEWS_PUBLICATION_SCOPE')
        trusted_url(item['url'], appid, gid)
    return snapshot


def envelope(snapshot):
    validate_snapshot(snapshot)
    payload = canonical(snapshot).encode('utf-8')
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise NewsError('NEWS_PAYLOAD_TOO_LARGE')
    value = {'schema': ENVELOPE_SCHEMA, 'sha256': digest(payload), 'payloadBase64': base64.b64encode(payload).decode('ascii')}
    result = (canonical(value) + '\n').encode('utf-8')
    if len(result) > MAX_ENVELOPE_BYTES:
        raise NewsError('NEWS_ENVELOPE_TOO_LARGE')
    return result


def decode_envelope(raw):
    if len(raw) > MAX_ENVELOPE_BYTES:
        raise NewsError('NEWS_ENVELOPE_TOO_LARGE')
    value = parse(raw.decode('utf-8', errors='strict'))
    if not isinstance(value, dict) or set(value) != {'schema', 'sha256', 'payloadBase64'} or value['schema'] != ENVELOPE_SCHEMA:
        raise NewsError('INVALID_NEWS_ENVELOPE')
    if not isinstance(value['sha256'], str) or not re.fullmatch(r'[a-f0-9]{64}', value['sha256']):
        raise NewsError('INVALID_NEWS_DIGEST')
    try:
        payload = base64.b64decode(value['payloadBase64'], validate=True)
    except (ValueError, TypeError, UnicodeError):
        raise NewsError('INVALID_NEWS_BASE64') from None
    if len(payload) > MAX_PAYLOAD_BYTES or digest(payload) != value['sha256']:
        raise NewsError('NEWS_DIGEST_MISMATCH')
    return validate_snapshot(parse(payload.decode('utf-8', errors='strict')))


def _directory(path):
    path = Path(path).absolute()
    if (path.is_symlink() or any(parent.is_symlink() for parent in path.parents)
            or path.resolve().is_relative_to(REPOSITORY) or REPOSITORY.is_relative_to(path.resolve())):
        raise NewsError('EXTERNAL_NEWS_DIRECTORY_REQUIRED')
    path.mkdir(mode=0o750, exist_ok=True)
    attributes = path.stat()
    if not stat.S_ISDIR(attributes.st_mode) or attributes.st_uid != os.geteuid() or attributes.st_mode & 0o022:
        raise NewsError('OWNED_NEWS_DIRECTORY_REQUIRED')
    return path


@contextmanager
def _lock(directory, appid):
    path = directory / ('.' + str(appid) + '.lock')
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o640)
    with os.fdopen(fd, 'r+b') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise NewsError('INVALID_NEWS_LOCK')
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise NewsError('NEWS_PUBLICATION_ALREADY_RUNNING') from None
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def publish(snapshot, output_dir):
    raw = envelope(snapshot)
    directory = _directory(output_dir)
    path = directory / (str(snapshot['appId']) + '.json')
    with _lock(directory, snapshot['appId']):
        if path.is_symlink():
            raise NewsError('INVALID_EXISTING_NEWS_FILE')
        if path.exists():
            attributes = path.stat()
            if not stat.S_ISREG(attributes.st_mode) or attributes.st_size > MAX_ENVELOPE_BYTES:
                raise NewsError('INVALID_EXISTING_NEWS_FILE')
            previous_raw = path.read_bytes()
            previous = decode_envelope(previous_raw)
            if previous['appId'] != snapshot['appId']:
                raise NewsError('EXISTING_NEWS_APP_MISMATCH')
            if utc(previous['fetchedAt']) > utc(snapshot['fetchedAt']):
                raise NewsError('OLDER_NEWS_SNAPSHOT_REJECTED')
            if previous['fetchedAt'] == snapshot['fetchedAt']:
                if previous != snapshot:
                    raise NewsError('SAME_TIME_NEWS_CONFLICT')
                return {'appId': snapshot['appId'], 'status': 'UNCHANGED', 'items': len(snapshot['items'])}
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=directory, prefix='.' + str(snapshot['appId']) + '.', suffix='.tmp', delete=False) as stream:
                temporary = Path(stream.name)
                os.fchmod(stream.fileno(), 0o640)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()
    return {'appId': snapshot['appId'], 'status': 'PUBLISHED', 'items': len(snapshot['items']),
            'collectionStatus': snapshot['collectionStatus'], 'sourceCoverage': snapshot['sourceCoverage']}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app-id', type=int, nargs='+', required=True)
    parser.add_argument('--output-dir', required=True)
    parser.add_argument('--count', type=int, default=100)
    parser.add_argument('--max-pages', type=int, default=2)
    parser.add_argument('--timeout', type=int, default=10)
    parser.add_argument('--retries', type=int, default=1)
    args = parser.parse_args(argv)
    if len(args.app_id) > 20 or len(set(args.app_id)) != len(args.app_id):
        parser.error('Provide 1..20 distinct Steam app IDs.')
    try:
        for appid in args.app_id:
            app_id(appid)
        client = SteamNewsClient(args.timeout, args.retries)
        for appid in args.app_id:
            snapshot = collect(appid, client, args.count, args.max_pages)
            print(canonical(publish(snapshot, args.output_dir)))
    except (NewsError, OSError, UnicodeError) as error:
        code = str(error)
        safe = code if re.fullmatch(r'[A-Z][A-Z0-9_]{2,100}', code) else 'NEWS_COLLECTION_OR_PUBLICATION_FAILED'
        print(safe, file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
