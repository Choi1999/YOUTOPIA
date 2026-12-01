"""Synthetic Korean publication/recommendation/keyword counts; no external access."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import copy
import io
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

import collect_steam_review_corpus as c
import summarize_review_issue_activity as s

NOW = datetime(2026, 11, 25, tzinfo=timezone.utc)
EVENT = '2026-09-16T15:00:00Z'
END = '2026-09-23T15:00:00Z'
FULL_FROM = '2026-08-31T15:00:00Z'
FULL_TO = '2026-10-07T15:00:00Z'


def review(ident, created, text, up=True, updated=None):
    created = c.utc(created)
    return {'recommendationid': ident, 'language': 'koreana', 'review': text,
            'timestamp_created': int(created.timestamp()),
            'timestamp_updated': int((updated or created + timedelta(seconds=1)).timestamp()),
            'voted_up': up, 'author': {'steamid': 'NEVER_EXPORT_AUTHOR', 'playtime_at_review': 1}}


class Client:
    def __init__(self, pages): self.pages = pages
    def page(self, app_id, cursor):
        value = copy.deepcopy(self.pages[(app_id, cursor)])
        return value, c.instant(NOW + timedelta(seconds=1)), c.source_digest(value)


class IssueActivityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); self.corpus = self.root / 'corpus'
        work = self.root / 'collector'
        c.prepare(work, [578080, 730], FULL_FROM, FULL_TO, utc_clock=lambda: NOW)
        rows = [
            review('14', END, 'DO_NOT_LEAK_LAST_BOUNDARY'),
            review('13', '2026-09-23T14:59:59Z', '베트남 방플 DO_NOT_LEAK_BOTH', False),
            review('12', '2026-09-20T00:00:00Z', 'Stream Snipe DO_NOT_LEAK_ENGLISH', False),
            review('11', EVENT, '방플 DO_NOT_LEAK_OLD_VOTE', True),
            review('10', '2026-09-16T14:59:59Z', '방플 DO_NOT_LEAK_PREVIOUS', True),
            review('9', '2026-09-12T00:00:00Z', '다른 주제 DO_NOT_LEAK_OTHER', False),
            review('8', '2026-09-02T00:00:00Z', '게임 평가 DO_NOT_LEAK_OLDER', True),
        ]
        changed = review('11', EVENT, '방플 DO_NOT_LEAK_NEW_VOTE', False, NOW)
        pages = {(578080, '*'): {'success': 1, 'reviews': rows, 'cursor': 'a'},
                 (578080, 'a'): {'success': 1, 'reviews': [changed], 'cursor': 'b'},
                 (578080, 'b'): {'success': 1, 'reviews': [], 'cursor': 'c'},
                 (730, '*'): {'success': 1, 'reviews': [], 'cursor': 'z'}}
        with redirect_stdout(io.StringIO()):
            c.collect(work, Client(pages), utc_clock=lambda: NOW + timedelta(seconds=2))
        c.export(work, self.corpus)

    def report(self, **options):
        manifest, rows = s.source.check_corpus(self.corpus)
        args = {'manifest': manifest, 'rows': rows, 'app_id': 578080,
                'start': EVENT, 'end': END, 'keywords': ['방플', '베트남', 'stream snipe'], 'event_at': EVENT}
        args.update(options); return s.summarize(**args)

    def reseal_manifest(self, mutate):
        path = self.corpus / 'manifest.json'; value = s.source.read(path); mutate(value)
        path.write_text(s.source.canonical(value) + '\n')
        (self.corpus / 'READY.json').write_text(s.source.canonical({'schema': c.TRANSFER_SCHEMA,
            'manifestSha256': s.source.file_hash(path)}) + '\n')

    def test_kst_boundaries_unique_revisions_and_latest_recommendation_are_distinct_from_publication(self):
        report = self.report(); current = report['current']['observedCounts']
        self.assertEqual(current['reviews'], 3); self.assertEqual(current['notRecommendedReviews'], 3)
        self.assertEqual(current['notRecommendedPercent'], 100.)
        self.assertEqual(report['previous']['observedCounts']['reviews'], 2)
        self.assertEqual(report['daily'][0]['date'], '2026-09-17')
        self.assertEqual(report['daily'][0]['observedCounts']['reviews'], 1)
        self.assertEqual(report['daily'][-1]['date'], '2026-09-23')
        self.assertTrue(all(row['calendarDayComplete'] for row in report['daily']))
        self.assertEqual(report['recommendationBasis'], 'LATEST_COLLECTED_VOTED_UP_REBUCKETED_BY_CREATED_AT')

    def test_keyword_any_counts_each_review_once_and_casefold_is_literal_not_a_sentiment_model(self):
        report = self.report()
        self.assertEqual(report['current']['observedCounts']['keywordMentionReviews'], 3)
        self.assertEqual(report['current']['observedCounts']['keywordNotRecommendedReviews'], 3)
        self.assertEqual([x['observedReviews'] for x in report['perKeyword']], [2, 1, 1])
        self.assertGreater(sum(x['observedReviews'] for x in report['perKeyword']), 3)
        self.assertFalse(report['facts']['modelSentimentClaimed'])
        self.assertEqual(self.report(keywords=['[.*]'])['current']['observedCounts']['keywordMentionReviews'], 0)

    def test_complete_equal_previous_window_comparison_keeps_raw_volume_and_share_changes(self):
        report = self.report(); comparison = report['comparison']
        self.assertEqual(comparison['state'], 'READY')
        self.assertEqual(comparison['windowLengthSeconds'], 7 * 86400)
        self.assertEqual(comparison['deltas']['reviews'], {'change': 1, 'changePercent': 50.})
        self.assertEqual(comparison['deltas']['notRecommendedReviews'], {'change': 2, 'changePercent': 200.})
        self.assertEqual(comparison['percentagePointChanges']['notRecommendedPercent'], 50.)

    def test_partial_collection_retains_observed_counts_but_comparison_is_null(self):
        def mutate(value):
            next(app for app in value['apps'] if app['appId'] == 578080).update(
                state='PAGE_LIMIT', coverage='PARTIAL', cursorExhausted=False, fullHistory=False)
            value['allQueriesComplete'] = False; value['fullHistoryForEveryApp'] = False
        self.reseal_manifest(mutate); report = self.report()
        self.assertEqual(report['current']['observedCounts']['reviews'], 3)
        self.assertEqual(report['comparison']['state'], 'PARTIAL_SOURCE')
        self.assertTrue(all(x['change'] is None and x['changePercent'] is None for x in report['comparison']['deltas'].values()))
        self.assertTrue(all(x['state'] == 'PARTIAL' for x in report['daily']))

    def test_unavailable_previous_period_is_not_filled_with_zero(self):
        report = self.report(start=FULL_FROM, end=FULL_TO)
        self.assertEqual(report['comparison']['state'], 'PREVIOUS_WINDOW_UNAVAILABLE')
        self.assertIsNone(report['previous']['observedCounts'])
        self.assertIsNone(report['comparison']['deltas']['reviews']['change'])
        self.assertEqual(report['current']['observedCounts']['reviews'], 7)

    def test_partial_calendar_day_and_outside_query_are_explicit(self):
        report = self.report(start='2026-08-30T15:00:00Z', end='2026-09-17T03:00:00Z')
        self.assertEqual(report['comparison']['state'], 'CURRENT_WINDOW_PARTIAL')
        self.assertEqual(report['daily'][0]['state'], 'UNAVAILABLE')
        self.assertIsNone(report['daily'][0]['observedCounts'])
        self.assertFalse(report['daily'][-1]['calendarDayComplete'])

    def test_empty_completed_query_is_real_zero_but_zero_denominator_percent_is_null(self):
        report = self.report(app_id=730)
        self.assertEqual(report['current']['observedCounts']['reviews'], 0)
        self.assertIsNone(report['current']['observedCounts']['notRecommendedPercent'])
        self.assertEqual(report['comparison']['state'], 'ZERO_BASELINE')
        self.assertEqual(report['comparison']['deltas']['reviews']['change'], 0)
        self.assertIsNone(report['comparison']['deltas']['reviews']['changePercent'])

    def test_never_fetched_app_does_not_invent_zero_publications(self):
        work = self.root / 'unfetched'; exported = self.root / 'unfetched-export'
        c.prepare(work, [578080], FULL_FROM, FULL_TO, utc_clock=lambda: NOW)
        c.export(work, exported)
        manifest, rows = s.source.check_corpus(exported)
        report = s.summarize(manifest, rows, 578080, EVENT, END, ['방플'], EVENT)
        self.assertIsNone(report['current']['observedCounts'])
        self.assertEqual(report['comparison']['state'], 'CURRENT_WINDOW_UNAVAILABLE')

    def test_event_is_only_a_user_marker_and_never_changes_periods_or_causal_claims(self):
        with_marker, no_marker = self.report(), self.report(event_at=None)
        self.assertEqual(with_marker['current'], no_marker['current'])
        self.assertEqual(with_marker['comparison'], no_marker['comparison'])
        self.assertEqual(sum(row['eventDate'] for row in with_marker['daily']), 1)
        self.assertFalse(with_marker['event']['causalityEstablished'])
        self.assertEqual(with_marker['event']['source'], 'USER_SUPPLIED_MARKER')

    def test_output_has_no_reviews_ids_or_text_and_ready_binds_all_files_without_network(self):
        output = self.root / 'summary'
        with patch.object(socket, 'socket', side_effect=AssertionError('NETWORK_FORBIDDEN')):
            result = s.run(self.corpus, 578080, EVENT, END, ['방플'], output, EVENT)
        self.assertEqual(result['paidApiCalls'], 0); self.assertFalse(result['databaseUsed'])
        ready = s.source.read(output / 'READY.json')
        for name, checksum in ready['files'].items(): self.assertEqual(s.source.file_hash(output / name), checksum)
        all_text = ''.join(path.read_text(encoding='utf-8-sig') for path in output.iterdir())
        self.assertNotIn('DO_NOT_LEAK', all_text); self.assertNotIn('NEVER_EXPORT_AUTHOR', all_text)
        self.assertNotIn('reviewId', all_text); self.assertNotIn('revisionSha256', all_text)
        self.assertEqual((output / 'report.json').stat().st_mode & 0o777, 0o600)
        with self.assertRaisesRegex(ValueError, 'NEW_PRIVATE'): s.run(self.corpus, 578080, EVENT, END, ['방플'], output)

    def test_tampered_source_and_unsafe_output_fail_before_report_is_ready(self):
        path = self.corpus / 'observations.jsonl'; original = path.read_bytes(); path.write_bytes(original + b' ')
        output = self.root / 'bad'
        with self.assertRaises(ValueError): s.run(self.corpus, 578080, EVENT, END, ['방플'], output)
        self.assertFalse(output.exists()); path.write_bytes(original)
        with self.assertRaisesRegex(ValueError, 'NEW_PRIVATE'):
            s.run(self.corpus, 578080, EVENT, END, ['방플'], self.corpus / 'nested')

    def test_invalid_scopes_keywords_and_cli_errors_never_echo_source_text(self):
        for options in ({'keywords': []}, {'keywords': ['A', 'a']}, {'keywords': ['secret\nrow']},
                        {'start': END, 'end': EVENT}, {'event_at': END}, {'app_id': 999}):
            with self.assertRaises(ValueError): self.report(**options)
        output = io.StringIO()
        with redirect_stderr(output):
            code = s.main(['--corpus', str(self.corpus), '--from', END, '--to', EVENT,
                           '--keyword', 'DO_NOT_LEAK_USER_KEYWORD', '--out', str(self.root / 'error')])
        self.assertEqual(code, 2); self.assertNotIn('DO_NOT_LEAK', output.getvalue())


if __name__ == '__main__': unittest.main(verbosity=2)
