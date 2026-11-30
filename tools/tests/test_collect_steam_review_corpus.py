"""Synthetic public-response tests. Never contact Steam, a DB server or a GPU."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import copy
import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('corpus_collector_test', HERE / 'collect_steam_review_corpus.py')
c = importlib.util.module_from_spec(spec); spec.loader.exec_module(c)


class FakeClient:
    def __init__(self, pages, clock): self.pages, self.clock, self.calls = pages, clock, []
    def page(self, appid, cursor):
        self.calls.append((appid, cursor))
        item = self.pages[(appid, cursor)]
        if isinstance(item, Exception): raise item
        result = copy.deepcopy(item)
        return result, c.instant(self.clock()), c.source_digest(result)


class CorpusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); self.corpus = self.root / 'corpus'
        self.now = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
        self.config = c.prepare(self.corpus, [570], utc_clock=lambda: self.now)
        self.output = io.StringIO(); self.capture = redirect_stdout(self.output); self.capture.__enter__()
        self.addCleanup(self.capture.__exit__, None, None, None)

    def item(self, ident='123', days=1, **changes):
        row = {'recommendationid': ident, 'language': 'koreana', 'review': '  합성 원문\n😀  ',
               'timestamp_created': int((self.now - timedelta(days=days)).timestamp()),
               'timestamp_updated': int((self.now - timedelta(hours=1)).timestamp()),
               'voted_up': True, 'author': {'steamid': '76561190000000123', 'playtime_at_review': 120, 'playtime_forever': 300}}
        row.update(changes); return row

    def collect(self, pages, **options):
        client = FakeClient(pages, lambda: self.now)
        value = c.collect(self.corpus, client, utc_clock=lambda: self.now, **options)
        return value, client

    def page(self, rows, cursor='next'):
        return {'success': 1, 'reviews': rows, 'cursor': cursor}

    def test_original_body_and_four_times_are_separate_no_author_id_export(self):
        old = self.item(days=30)
        self.collect({(570, '*'): self.page([old]), (570, 'next'): self.page([])})
        out = self.root / 'export'; manifest = c.export(self.corpus, out)
        row = json.loads((out / 'reviews.jsonl').read_text())
        self.assertEqual(row['text'], old['review'])
        self.assertEqual(row['textSha256'], c.digest(old['review']))
        self.assertEqual(row['createdAt'], c.instant(self.now - timedelta(days=30)))
        self.assertEqual(row['updatedAt'], c.instant(self.now - timedelta(hours=1)))
        self.assertEqual(row['fetchedAt'], c.instant(self.now))
        self.assertEqual(row['collectedAt'], c.instant(self.now))
        self.assertEqual(row['playtimeAtReviewMinutes'], 120)
        self.assertEqual(row['playtimeTotalMinutes'], 300)
        self.assertNotIn('76561190000000123', ''.join(p.read_text() for p in out.iterdir()))
        self.assertTrue(manifest['fullHistoryForEveryApp'])
        self.assertEqual(manifest['files']['reviews.jsonl']['rows'], 1)
        self.assertFalse(manifest['atomicSourceSnapshot'])

    def test_revision_hash_excludes_observation_time_and_total_playtime_drift(self):
        item = self.item()
        one = c.normalize_review(item, 570, c.instant(self.now), c.instant(self.now), self.config['collectionId'], 'page-a')
        item['author']['playtime_forever'] += 20
        later = c.instant(self.now + timedelta(hours=1))
        two = c.normalize_review(item, 570, later, later, self.config['collectionId'], 'page-b')
        self.assertEqual(one['revisionSha256'], two['revisionSha256'])
        item['voted_up'] = False
        three = c.normalize_review(item, 570, later, later, self.config['collectionId'], 'page-c')
        self.assertNotEqual(two['revisionSha256'], three['revisionSha256'])
        self.assertEqual(one['revisionSha256'], c.digest(c.canonical({k: one[k] for k in c.REVISION_FIELDS})))

    def test_page_limit_checkpoint_resume_does_not_restart_or_skip_rows(self):
        pages = {(570, '*'): self.page([self.item('123')], 'page2'),
                 (570, 'page2'): self.page([self.item('124', days=2)], 'page3'),
                 (570, 'page3'): self.page([])}
        first, client = self.collect(pages, max_pages_per_app=1)
        self.assertEqual(first['apps'][0]['state'], 'PAGE_LIMIT')
        self.assertEqual(first['apps'][0]['coverage'], 'PARTIAL')
        second, resumed = self.collect(pages)
        self.assertEqual(resumed.calls[0], (570, 'page2'))
        self.assertEqual(second['apps'][0]['uniqueReviews'], 2)
        self.assertEqual(second['apps'][0]['pages'], 3)
        self.assertTrue(second['allQueriesComplete'])

    def test_review_budget_stops_at_whole_page_boundary_without_silent_tail_loss(self):
        pages = {(570, '*'): self.page([self.item('123'), self.item('124')], 'page2'),
                 (570, 'page2'): self.page([])}
        one, client = self.collect(pages, review_budget_per_app=1)
        self.assertEqual(one['apps'][0]['uniqueReviews'], 2)
        self.assertEqual(one['apps'][0]['state'], 'REVIEW_LIMIT')
        self.assertEqual(client.calls, [(570, '*')])
        two, resumed = self.collect(pages, review_budget_per_app=3)
        self.assertEqual(resumed.calls, [(570, 'page2')])
        self.assertTrue(two['allQueriesComplete'])

    def test_same_review_duplicates_and_edited_revisions_never_double_current_count(self):
        original = self.item(); total_drift = copy.deepcopy(original); total_drift['author']['playtime_forever'] = 500
        edited = copy.deepcopy(original); edited.update(review='수정된 합성 원문', timestamp_updated=int(self.now.timestamp()))
        pages = {(570, '*'): self.page([original], 'b'), (570, 'b'): self.page([total_drift], 'c'),
                 (570, 'c'): self.page([edited], 'd'), (570, 'd'): self.page([original], 'e'),
                 (570, 'e'): self.page([])}
        result, _ = self.collect(pages)
        self.assertEqual(result['apps'][0]['uniqueReviews'], 1)
        self.assertEqual(result['apps'][0]['revisions'], 2)
        out = self.root / 'out'; c.export(self.corpus, out)
        row = json.loads((out / 'reviews.jsonl').read_text())
        self.assertEqual(row['text'], edited['review'])
        self.assertEqual(len((out / 'observations.jsonl').read_text().splitlines()), 4)

    def test_invalid_dates_future_bool_votes_and_metadata_are_quarantined_not_filled_with_now(self):
        invalid = [self.item('1', timestamp_created='123'), self.item('2', timestamp_created=-1),
                   self.item('3', timestamp_updated=int((self.now + timedelta(days=1)).timestamp())),
                   self.item('4', voted_up=1), self.item('5', timestamp_created=True)]
        result, _ = self.collect({(570, '*'): self.page([self.item()] + invalid), (570, 'next'): self.page([])})
        app = result['apps'][0]
        self.assertEqual(app['uniqueReviews'], 1); self.assertEqual(app['quarantined'], 5)
        self.assertTrue(app['cursorExhausted']); self.assertEqual(app['coverage'], 'PARTIAL')
        out = self.root / 'out'; c.export(self.corpus, out)
        rows = [json.loads(x) for x in (out / 'quarantine.jsonl').read_text().splitlines()]
        self.assertTrue(all(set(x) == {'page_id','row_index','app_id','reason','source_row_sha256'} for x in rows))

    def test_changed_publication_date_for_same_id_is_not_a_new_recent_review(self):
        old = self.item(); impossible = self.item(timestamp_created=int((self.now - timedelta(days=2)).timestamp()))
        result, _ = self.collect({(570, '*'): self.page([old, impossible]), (570, 'next'): self.page([])})
        self.assertEqual(result['apps'][0]['uniqueReviews'], 1)
        self.assertEqual(result['apps'][0]['quarantined'], 1)

    def test_selected_recent_window_complete_is_not_full_history(self):
        other = self.root / 'recent'
        c.prepare(other, [570], publication_since=c.instant(self.now - timedelta(days=7)), utc_clock=lambda: self.now)
        pages = {(570, '*'): self.page([self.item('1', days=1), self.item('2', days=7)], 'b'),
                 (570, 'b'): self.page([self.item('3', days=10)], 'c')}
        result = c.collect(other, FakeClient(pages, lambda: self.now), utc_clock=lambda: self.now)
        app = result['apps'][0]
        self.assertEqual(app['state'], 'WINDOW_BOUND_REACHED')
        self.assertEqual(app['coverage'], 'COMPLETE_FOR_QUERY')
        self.assertFalse(app['fullHistory']); self.assertFalse(app['cursorExhausted'])
        self.assertEqual(app['uniqueReviews'], 2)

    def test_out_of_order_source_cannot_certify_early_recent_bound(self):
        other = self.root / 'recent'
        c.prepare(other, [570], publication_since=c.instant(self.now - timedelta(days=7)), utc_clock=lambda: self.now)
        pages = {(570, '*'): self.page([self.item('1', days=10), self.item('2', days=1)], 'b'),
                 (570, 'b'): self.page([self.item('3', days=20)], 'c')}
        result = c.collect(other, FakeClient(pages, lambda: self.now), max_pages_per_app=2, utc_clock=lambda: self.now)
        self.assertEqual(result['apps'][0]['state'], 'PAGE_LIMIT')
        self.assertFalse(result['apps'][0]['createdOrderVerified'])

    def test_historical_window_traverses_newer_pages_before_accepting_source(self):
        other = self.root / 'historical'
        c.prepare(other, [570], publication_since=c.instant(self.now - timedelta(days=100)),
                  as_of=c.instant(self.now - timedelta(days=60)), utc_clock=lambda: self.now)
        pages = {(570, '*'): self.page([self.item('1', days=1)], 'b'),
                 (570, 'b'): self.page([self.item('2', days=2)], 'c'),
                 (570, 'c'): self.page([self.item('3', days=3)], 'd'),
                 (570, 'd'): self.page([self.item('4', days=4)], 'e'),
                 (570, 'e'): self.page([self.item('5', days=70)], 'f'),
                 (570, 'f'): self.page([self.item('6', days=110)], 'g')}
        client = FakeClient(pages, lambda: self.now)
        result = c.collect(other, client, utc_clock=lambda: self.now)
        app = result['apps'][0]
        self.assertEqual(len(client.calls), 6)
        self.assertEqual(app['state'], 'WINDOW_BOUND_REACHED')
        self.assertEqual(app['uniqueReviews'], 1)
        self.assertEqual(app['coverage'], 'COMPLETE_FOR_QUERY')
        out = self.root / 'historical-export'; c.export(other, out)
        rows = [json.loads(line) for line in (out / 'reviews.jsonl').read_text().splitlines()]
        self.assertEqual([row['reviewId'] for row in rows], ['5'])

    def test_cursor_cycles_are_partial_not_exhausted_or_infinite(self):
        result, client = self.collect({(570, '*'): self.page([self.item()], '*')})
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(result['apps'][0]['state'], 'CURSOR_LOOP')
        self.assertFalse(result['apps'][0]['cursorExhausted'])
        self.assertFalse(result['allQueriesComplete'])

    def test_failed_page_preserves_committed_cursor_for_resume(self):
        pages = {(570, '*'): self.page([self.item()], 'b'), (570, 'b'): ValueError('synthetic source error')}
        one, _ = self.collect(pages)
        self.assertEqual(one['apps'][0]['state'], 'SOURCE_ERROR')
        two, client = self.collect({(570, 'b'): self.page([])})
        self.assertEqual(client.calls, [(570, 'b')]); self.assertEqual(two['apps'][0]['uniqueReviews'], 1)
        self.assertTrue(two['allQueriesComplete'])

    def test_transaction_failure_rolls_back_page_rows_and_cursor_together(self):
        with c.database(self.corpus) as db:
            db.execute("CREATE TRIGGER synthetic_fail BEFORE INSERT ON observation BEGIN SELECT RAISE(ABORT,'synthetic'); END")
        with self.assertRaises(sqlite3.IntegrityError): self.collect({(570, '*'): self.page([self.item()])})
        with c.database(self.corpus) as db:
            app = db.execute('SELECT * FROM app').fetchone()
            self.assertEqual(app['cursor'], '*'); self.assertEqual(app['pages'], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM revision').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM page').fetchone()[0], 0)

    def test_export_and_config_cannot_overwrite_or_escape_private_paths(self):
        self.collect({(570, '*'): self.page([])})
        out = self.root / 'export'; c.export(self.corpus, out)
        with self.assertRaises(ValueError): c.export(self.corpus, out)
        with self.assertRaises(ValueError): c.export(self.corpus, self.corpus / 'nested')
        with self.assertRaises(ValueError): c.prepare(self.corpus, [570])
        (self.corpus / 'collection.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'IDENTITY_CHANGED'): c.status(self.corpus)

    def test_source_request_encodes_cursor_and_explicit_complete_query_parameters(self):
        seen = []; tick = [0.]; sleeps = []
        def transport(url, timeout):
            seen.append(url)
            return {'response': {'query_summary': {}, 'reviews': [], 'cursor': 'next'}}
        def sleep(value): sleeps.append(value); tick[0] += value
        client = c.SteamClient(transport=transport, clock=lambda: tick[0], sleeper=sleep, utc_clock=lambda: self.now)
        cursor = 'strange+/= cursor&한글'
        client.page(570, cursor); client.page(570, cursor)
        self.assertEqual(urlparse(seen[0]).netloc, 'api.steampowered.com')
        self.assertEqual(urlparse(seen[0]).path, '/IUserReviewsService/GetAppReviews/v1/')
        query = parse_qs(urlparse(seen[0]).query)
        self.assertEqual(set(query), {'input_json'})
        params = json.loads(query['input_json'][0])
        self.assertEqual(params['cursor'], cursor); self.assertEqual(params['languages'], ['koreana'])
        self.assertEqual(params['appid'], 570)
        self.assertEqual(params['review_type'], 0); self.assertEqual(params['purchase_type'], 1)
        self.assertEqual(params['num_per_page'], 100); self.assertEqual(params['filter'], 1)
        self.assertIs(params['filter_offtopic_activity'], False); self.assertGreaterEqual(sum(sleeps), 1)

    def test_service_date_filter_preserves_half_open_source_window(self):
        seen=[]
        def transport(url, timeout):
            seen.append(url)
            return {'response': {'query_summary': {}, 'reviews': [self.item()], 'cursor': 'next'}}
        lower='2026-08-31T15:00:00Z'; upper='2026-10-07T15:00:00Z'
        client=c.SteamClient(transport=transport,publication_since=lower,as_of=upper)
        page, _, _=client.page(578080,'*')
        params=json.loads(parse_qs(urlparse(seen[0]).query)['input_json'][0])
        self.assertEqual(params['date_range_start'],int(c.utc(lower).timestamp()))
        self.assertEqual(params['date_range_end'],int(c.utc(upper).timestamp())-1)
        self.assertEqual(page['success'],1)
        self.assertEqual(page['reviews'][0]['review'],self.item()['review'])

    def test_empty_service_envelope_or_legacy_success_cannot_certify_zero(self):
        for data in ({}, {'response': {}}, {'response': {'success':1,'query_summary':{},'cursor':'n','reviews':[]}}):
            with self.subTest(data=data), self.assertRaisesRegex(ValueError,'PAGE_CONTRACT'):
                c.SteamClient(transport=lambda *_:data).page(578080,'*')

    def test_service_default_empty_review_array_needs_valid_page_metadata(self):
        data={'response':{'query_summary':{},'cursor':'n','total_matching':0}}
        page,_,_=c.SteamClient(transport=lambda *_:data).page(578080,'*')
        self.assertEqual(page['reviews'],[])

    def test_transient_retry_is_bounded_and_contract_errors_are_not_retried(self):
        calls=[];tick=[0.]
        def fail(url, timeout): calls.append(url); raise URLError('synthetic')
        def sleep(value): tick[0] += value
        client=c.SteamClient(transport=fail,clock=lambda:tick[0],sleeper=sleep,attempts=3,utc_clock=lambda:self.now)
        with self.assertRaisesRegex(ValueError,'BOUNDED_STEAM_REQUEST_FAILED'): client.page(570,'*')
        self.assertEqual(len(calls),3)
        calls.clear()
        def invalid(url, timeout): calls.append(url);return {'success':True,'reviews':[]}
        client=c.SteamClient(transport=invalid,clock=lambda:tick[0],sleeper=sleep,utc_clock=lambda:self.now)
        with self.assertRaisesRegex(ValueError,'PAGE_CONTRACT'): client.page(570,'*')
        self.assertEqual(len(calls),1)


if __name__=='__main__': unittest.main()
