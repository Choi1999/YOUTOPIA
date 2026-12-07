"""Synthetic Steam announcement transport and publication tests; no live service."""
import base64
from datetime import datetime, timedelta, timezone
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

SPEC = importlib.util.spec_from_file_location('game_news_collector_tests', Path(__file__).parents[1] / 'collect_game_news.py')
n = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(n)
NOW = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
APP = 427520


def item(gid='101', days=1, official=True, **changes):
    value = {'appid': APP, 'gid': gid, 'title': '<b>합성 공지</b>',
             'url': f'https://store.steampowered.com/news/app/{APP}/view/{gid}',
             'date': int((NOW - timedelta(days=days)).timestamp()),
             'contents': '<p>수정 &amp; 안내</p><script>NEVER DISPLAY</script><a href="https://untrusted.invalid">내용</a>',
             'feedname': n.FEED if official else 'third_party_magazine', 'feed_type': 1 if official else 0,
             'is_external_url': True}
    value.update(changes)
    return value


def page(*values):
    return {'appnews': {'appid': APP, 'newsitems': list(values)}}


class FakeClient:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = []

    def fetch(self, appid, count, enddate):
        self.calls.append((appid, count, enddate))
        value = next(self.responses)
        if isinstance(value, Exception):
            raise value
        return value


def collect(*responses, **options):
    return n.collect(APP, FakeClient(*responses), clock=options.pop('clock', lambda: NOW), **options)


class CollectorTest(unittest.TestCase):
    def test_only_official_feed_and_plain_bounded_text_are_published(self):
        snapshot = collect(page(item(), item('102', official=False)))
        self.assertEqual(snapshot['sourceCoverage'], 'BOUNDED_FEED_SAMPLE')
        self.assertEqual(snapshot['collectionStatus'], 'BOUNDED_SAMPLE')
        self.assertEqual(snapshot['method']['stopReason'], 'SHORT_PAGE')
        self.assertEqual(snapshot['method']['returnedItems'], 2)
        self.assertEqual(snapshot['method']['acceptedItems'], 1)
        self.assertEqual(snapshot['method']['discardedItems'], 1)
        event = snapshot['items'][0]
        self.assertEqual(event['title'], '합성 공지')
        self.assertEqual(event['summary'], '수정 & 안내 내용')
        self.assertNotIn('NEVER DISPLAY', n.canonical(snapshot))
        self.assertEqual(event['sourceFeed'], n.FEED)

    def test_observed_legacy_url_and_valid_external_flag_are_preserved(self):
        legacy = 'https://steamstore-a.akamaihd.net/news/externalpost/steam_community_announcements/999999'
        snapshot = collect(page(item(url=legacy, is_external_url=True)))
        self.assertEqual(snapshot['items'][0]['url'], legacy)
        self.assertEqual(n.trusted_url(f'https://steamcommunity.com/games/{APP}/announcements/detail/101', APP, '101'),
                         f'https://steamcommunity.com/games/{APP}/announcements/detail/101')

    def test_unrelated_third_party_app_is_discarded_but_its_date_drives_pagination(self):
        third_party = item('102', days=2, official=False, appid=221100,
                           url='https://third-party.invalid/story')
        client = FakeClient(page(item('101', days=1), third_party), page())
        snapshot = n.collect(APP, client, count=2, max_pages=2, clock=lambda: NOW)
        self.assertEqual([value['id'] for value in snapshot['items']], ['101'])
        self.assertEqual(snapshot['method']['returnedItems'], 2)
        self.assertEqual(snapshot['method']['acceptedItems'], 1)
        self.assertEqual(snapshot['method']['discardedItems'], 1)
        self.assertEqual(client.calls[1][2], int((NOW - timedelta(days=2)).timestamp()) + 1)
        self.assertEqual(snapshot['method']['stopReason'], 'EMPTY_RESPONSE')

    def test_official_app_and_feed_type_remain_strict_after_third_party_filter(self):
        invalid = [(item(appid=221100), 'SOURCE_ITEM_APP_ID_MISMATCH'),
                   (item(feed_type=0), 'INVALID_OFFICIAL_FEED_TYPE'),
                   (item(feed_type=True), 'INVALID_OFFICIAL_FEED_TYPE')]
        for value, code in invalid:
            with self.subTest(code=code), self.assertRaisesRegex(n.NewsError, code):
                n.source_page(page(value), APP, 100, NOW)

    def test_discarded_third_party_still_requires_valid_nonfuture_pagination_date(self):
        for value in (None, True, int(NOW.timestamp()) + 1):
            with self.subTest(date=value), self.assertRaises(n.NewsError):
                n.source_page(page(item(official=False, appid=221100, date=value)), APP, 100, NOW)

    def test_source_provenance_and_future_dates_fail_before_any_snapshot(self):
        invalid = [page(item(appid=1)), {'appnews': {'appid': 1, 'newsitems': []}},
                   page(item(date=int(NOW.timestamp()) + 1)), page(item(gid='not-a-gid')),
                   {'appnews': {'appid': APP, 'newsitems': None}}]
        for value in invalid:
            with self.subTest(value=value), self.assertRaisesRegex(n.NewsError, 'FIRST_PAGE_FAILED'):
                collect(value)

    def test_all_unsafe_official_links_are_rejected(self):
        values = ['http://store.steampowered.com/news/app/427520/view/101',
                  'https://store.steampowered.com.evil.invalid/news/app/427520/view/101',
                  'https://user@store.steampowered.com/news/app/427520/view/101',
                  'https://store.steampowered.com:443/news/app/427520/view/101',
                  'https://store.steampowered.com/news/app/1/view/101',
                  'https://store.steampowered.com/news/app/427520/view/101?redirect=evil',
                  'https://store.steampowered.com/news/app/427520/view/101#fragment',
                  'https://store.steampowered.com/news/\napp/427520/view/101',
                  'https://steamstore-a.akamaihd.net/news/externalpost/third_party/101',
                  'javascript:alert(1)']
        for value in values:
            with self.subTest(value=value), self.assertRaises(n.NewsError):
                n.trusted_url(value, APP, '101')

    def test_url_news_token_is_preserved_without_inventing_gid_identity(self):
        url = f'https://store.steampowered.com/news/app/{APP}/view/999'
        snapshot = collect(page(item(gid='101', url=url)))
        self.assertEqual(snapshot['items'][0]['id'], '101')
        self.assertEqual(snapshot['items'][0]['url'], url)

    def test_uint64_ids_remain_exact_strings_and_invalid_ranges_are_rejected(self):
        maximum = '18446744073709551615'
        snapshot = collect(page(item(gid=maximum)))
        self.assertEqual(snapshot['items'][0]['id'], maximum)
        for value in ('0', '18446744073709551616', '999999999999999999999', 101, 1.0, True):
            with self.subTest(value=value), self.assertRaises(n.NewsError):
                n.news_id(value)

    def test_window_boundary_overlap_dedup_and_observation_denominators(self):
        client = FakeClient(page(item('101', 1), item('102', 2)),
                            page(item('102', 2), item('103', 31)))
        snapshot = n.collect(APP, client, count=2, max_pages=3, clock=lambda: NOW)
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(snapshot['method']['stopReason'], 'WINDOW_BOUNDARY')
        self.assertEqual(snapshot['method']['returnedItems'], 4)
        self.assertEqual(snapshot['method']['acceptedItems'], 2)
        self.assertEqual(snapshot['method']['discardedItems'], 2)
        self.assertEqual([row['id'] for row in snapshot['items']], ['101', '102'])
        self.assertEqual(client.calls[1][2], int((NOW - timedelta(days=2)).timestamp()) + 1)
        self.assertEqual(snapshot['window'], {'from': n.instant(NOW - timedelta(days=30)), 'to': n.instant(NOW)})

    def test_failure_after_a_valid_page_is_explicit_partial_and_first_failure_has_no_output(self):
        snapshot = collect(page(item('101', 1), item('102', 2)), n.NewsError('STEAM_TEMPORARY_HTTP_ERROR'), count=2)
        self.assertEqual(snapshot['collectionStatus'], 'PARTIAL')
        self.assertEqual(snapshot['method']['stopReason'], 'REQUEST_FAILED')
        self.assertEqual(snapshot['method']['pagesFetched'], 1)
        self.assertEqual(snapshot['method']['returnedItems'], 2)
        with self.assertRaisesRegex(n.NewsError, 'FIRST_PAGE_FAILED'):
            collect(n.NewsError('STEAM_NETWORK_ERROR'))

    def test_repeated_cursor_is_partial_and_never_forces_a_skip(self):
        value = page(item('101', 1))
        snapshot = collect(value, value, count=1, max_pages=3)
        self.assertEqual(snapshot['collectionStatus'], 'PARTIAL')
        self.assertEqual(snapshot['method']['stopReason'], 'NON_ADVANCING_CURSOR')
        self.assertEqual(snapshot['method']['acceptedItems'], 1)
        self.assertEqual(snapshot['method']['discardedItems'], 1)

    def test_conflicting_duplicate_in_one_page_is_not_silently_overwritten(self):
        with self.assertRaisesRegex(n.NewsError, 'FIRST_PAGE_FAILED'):
            collect(page(item(), item(title='다른 제목')))

    def test_empty_feed_is_only_an_empty_bounded_sample(self):
        snapshot = collect(page())
        self.assertEqual(snapshot['items'], [])
        self.assertEqual(snapshot['sourceCoverage'], 'BOUNDED_FEED_SAMPLE')
        self.assertEqual(snapshot['method']['stopReason'], 'EMPTY_RESPONSE')
        self.assertNotIn('COMPLETE', n.canonical(snapshot))

    def test_title_summary_unicode_limits_markup_and_surrogates(self):
        snapshot = collect(page(item(title='🧪' * 500, contents='<style>hidden</style>' + '🧪' * 1000)))
        self.assertEqual(len(snapshot['items'][0]['title']), 300)
        self.assertEqual(len(snapshot['items'][0]['summary']), 800)
        self.assertEqual(n.snippet('&lt;script&gt;글자&lt;/script&gt;[b]본문[/b]', 100), 'script 글자 /script 본문')
        with self.assertRaises(n.NewsError):
            n.snippet('\ud800', 100)

    def test_method_count_and_coverage_cannot_be_forged(self):
        snapshot = collect(page(item()))
        snapshot['method']['acceptedItems'] = 0
        with self.assertRaises(n.NewsError):
            n.validate_snapshot(snapshot)
        snapshot = collect(page(item())); snapshot['sourceCoverage'] = 'COMPLETE'
        with self.assertRaises(n.NewsError):
            n.validate_snapshot(snapshot)


class HttpTest(unittest.TestCase):
    def response(self, body):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, maximum):
                self.maximum = maximum
                return body
        return Response()

    def test_real_request_format_is_fixed_keyless_and_bounded(self):
        outer = self
        class Opener:
            def open(self, request, timeout):
                parts = urlsplit(request.full_url)
                outer.assertEqual(parts.scheme, 'https')
                outer.assertEqual(parts.netloc, 'api.steampowered.com')
                outer.assertEqual(parts.path, '/ISteamNews/GetNewsForApp/v2/')
                outer.assertEqual(parse_qs(parts.query), {'appid': [str(APP)], 'count': ['5'],
                                                        'maxlength': ['2000'], 'format': ['json'], 'enddate': ['1000']})
                outer.assertEqual(request.get_method(), 'GET')
                outer.assertEqual(timeout, 10)
                outer.assertIsNone(request.get_header('Authorization'))
                return outer.response(n.canonical(page()).encode())
        client = n.SteamNewsClient(opener=Opener())
        self.assertEqual(client.fetch(APP, 5, 1000), page())

    def test_transient_retry_is_finite_but_auth_and_redirect_are_not_retried(self):
        for code, expected_calls in ((429, 2), (500, 2), (503, 2), (401, 1), (403, 1), (400, 1)):
            calls = []
            class Opener:
                def open(self, *args, **kwargs):
                    calls.append(1)
                    raise HTTPError('https://api.steampowered.com', code, 'private body', {}, io.BytesIO(b'private body'))
            with self.subTest(code=code), self.assertRaises(n.NewsError) as error:
                n.SteamNewsClient(opener=Opener(), sleeper=lambda _: None).fetch(APP, 5, 1000)
            self.assertEqual(len(calls), expected_calls)
            self.assertNotIn('private body', str(error.exception))
        with self.assertRaisesRegex(n.NewsError, 'REDIRECT_REJECTED'):
            n.NoRedirect().redirect_request(None, None, None, None, None, None)

    def test_malformed_large_and_duplicate_json_are_rejected_without_retry(self):
        for raw in (b'{', b'{"appnews":{},"appnews":{}}', b'NaN', b'\xff', b'x' * (n.MAX_SOURCE_BYTES + 1)):
            calls = []
            outer = self
            class Opener:
                def open(self, *args, **kwargs):
                    calls.append(1)
                    return outer.response(raw)
            with self.subTest(length=len(raw)), self.assertRaises(n.NewsError):
                n.SteamNewsClient(opener=Opener(), sleeper=lambda _: None).fetch(APP, 5, 1000)
            self.assertEqual(len(calls), 1)

    def test_import_does_not_open_http_or_write_published_data(self):
        spec = importlib.util.spec_from_file_location('news_import_without_side_effects', Path(n.__file__))
        module = importlib.util.module_from_spec(spec)
        with (patch('urllib.request.build_opener', side_effect=AssertionError('IMPORT MUST NOT PREPARE HTTP')),
              patch('os.replace', side_effect=AssertionError('IMPORT MUST NOT PUBLISH'))):
            spec.loader.exec_module(module)


class PublicationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name) / 'published'
        self.snapshot = collect(page(item()))

    def tearDown(self):
        self.temp.cleanup()

    def test_hashed_envelope_roundtrip_and_file_permissions(self):
        result = n.publish(self.snapshot, self.directory)
        path = self.directory / f'{APP}.json'
        self.assertEqual(result['status'], 'PUBLISHED')
        self.assertEqual(n.decode_envelope(path.read_bytes()), self.snapshot)
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
        self.assertEqual(n.publish(self.snapshot, self.directory)['status'], 'UNCHANGED')

    def test_hash_tampering_and_extra_envelope_fields_are_rejected(self):
        raw = json.loads(n.envelope(self.snapshot))
        raw['sha256'] = '0' * 64
        with self.assertRaisesRegex(n.NewsError, 'DIGEST_MISMATCH'):
            n.decode_envelope(n.canonical(raw).encode())
        raw = json.loads(n.envelope(self.snapshot)); raw['extra'] = True
        with self.assertRaises(n.NewsError):
            n.decode_envelope(n.canonical(raw).encode())

    def test_older_or_same_time_conflict_never_overwrites_existing(self):
        n.publish(self.snapshot, self.directory)
        path = self.directory / f'{APP}.json'; before = path.read_bytes()
        changed = json.loads(n.canonical(self.snapshot)); changed['items'][0]['title'] = '다른 내용'
        with self.assertRaisesRegex(n.NewsError, 'SAME_TIME_NEWS_CONFLICT'):
            n.publish(changed, self.directory)
        older = collect(page(item()), clock=lambda: NOW - timedelta(seconds=1))
        with self.assertRaisesRegex(n.NewsError, 'OLDER_NEWS'):
            n.publish(older, self.directory)
        self.assertEqual(before, path.read_bytes())

    def test_replace_failure_preserves_old_file_and_cleans_temp_only(self):
        n.publish(self.snapshot, self.directory)
        path = self.directory / f'{APP}.json'; before = path.read_bytes()
        newer = n.collect(APP, FakeClient(page(item())), clock=lambda: NOW + timedelta(seconds=1))
        with patch.object(n.os, 'replace', side_effect=OSError('synthetic failure')), self.assertRaises(OSError):
            n.publish(newer, self.directory)
        self.assertEqual(before, path.read_bytes())
        self.assertFalse(list(self.directory.glob('*.tmp')))

    def test_repository_and_symlink_paths_are_rejected(self):
        with self.assertRaisesRegex(n.NewsError, 'EXTERNAL_NEWS_DIRECTORY'):
            n.publish(self.snapshot, n.REPOSITORY / 'never-create-news')
        target = Path(self.temp.name) / 'target'; target.mkdir()
        self.directory.symlink_to(target, target_is_directory=True)
        with self.assertRaisesRegex(n.NewsError, 'EXTERNAL_NEWS_DIRECTORY'):
            n.publish(self.snapshot, self.directory)


if __name__ == '__main__':
    unittest.main()
