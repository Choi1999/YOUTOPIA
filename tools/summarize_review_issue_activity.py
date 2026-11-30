"""Count dated Korean Steam publications, current recommendation flags and literal mentions.

Reads a sealed collector export only. Does not load a model, infer sentiment,
contact any service, modify a database or turn an event marker into a cause.
"""
import argparse
import csv
from datetime import datetime, timedelta, timezone
import io
import os
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo

import prepare_review_file_job as source

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
SCHEMA = 'youtopia.review-issue-activity.v1'
KST = ZoneInfo('Asia/Seoul')
COUNT_FIELDS = ('reviews', 'notRecommendedReviews', 'keywordMentionReviews',
                'keywordNotRecommendedReviews')
PERCENT_FIELDS = ('notRecommendedPercent', 'keywordMentionPercent',
                  'keywordNotRecommendedPercent')
LIMITATIONS = [
    '한국어(koreana) 공개 Steam 리뷰 중 수집한 조회 모집단입니다. 베트남어 반응이나 전체 이용자를 대표하지 않습니다.',
    '리뷰 수는 최초 작성일(createdAt) 기준의 고유 리뷰 수입니다. 수정·수집·분석 시각을 신규 작성일로 쓰지 않습니다.',
    '비추천은 최신 수집 수정본의 Steam votedUp=false입니다. 작성 당시 추천 상태의 시계열이 아니라 현재 수집한 추천 상태를 최초 작성일로 묶은 값입니다.',
    '키워드는 명시한 문자열의 대소문자를 무시한 단순 포함 여부입니다. 부정 감성·불만 항목·사건 관련성의 모델 판정이 아니며 동명이의·오탐·누락이 있을 수 있습니다.',
    '비추천·언급·작성량의 변화는 관심 변화의 관측 단서입니다. 사건의 원인 효과나 게임 품질 하락을 입증하지 않습니다.',
    'eventAt은 사용자가 지정한 표시일일 뿐 해당 사건이 실제로 발생했거나 원인이라는 검증이 아닙니다.',
    'Steam 커서 조회는 원자적 과거 스냅샷이 아닙니다. 삭제·비공개 리뷰와 수집하지 않은 수정 이력을 복원하지 않습니다.',
    '부분 수집 건수는 관측된 값입니다. 확보 범위 밖을 0건으로 채우거나 부분 수집에서 전체 증감률을 만들지 않습니다.',
    '날짜 또는 원천 계약이 잘못되어 격리된 행은 일별 집계에 넣지 않습니다. 격리가 있으면 완전 수집으로 표시하지 않습니다.',
]


def iso(value): return source.collector.instant(value.astimezone(timezone.utc))


def keywords_checked(values):
    if not isinstance(values, list) or not 1 <= len(values) <= 32:
        raise ValueError('EXPLICIT_BOUNDED_LITERAL_KEYWORDS_REQUIRED')
    result = []
    for value in values:
        if (not isinstance(value, str) or not 1 <= len(value.strip()) <= 80
                or any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value)):
            raise ValueError('VALID_LITERAL_KEYWORD_REQUIRED')
        term = value.strip()
        if term.casefold() in {x.casefold() for x in result}:
            raise ValueError('DISTINCT_LITERAL_KEYWORDS_REQUIRED')
        result.append(term)
    return result


def percent(part, whole): return round(100.0 * part / whole, 4) if whole else None


def counts(rows, keywords):
    negative = sum(not row['votedUp'] for row in rows)
    topic = [row for row in rows if any(term.casefold() in row['text'].casefold() for term in keywords)]
    topic_negative = sum(not row['votedUp'] for row in topic)
    return {'reviews': len(rows), 'notRecommendedReviews': negative,
            'notRecommendedPercent': percent(negative, len(rows)),
            'keywordMentionReviews': len(topic), 'keywordMentionPercent': percent(len(topic), len(rows)),
            'keywordNotRecommendedReviews': topic_negative,
            'keywordNotRecommendedPercent': percent(topic_negative, len(topic))}


def summarize(manifest, rows, app_id, start, end, keywords, event_at=None):
    source.collector.app_id(app_id)
    lower, upper = source.utc(start), source.utc(end)
    if not lower < upper or upper - lower > timedelta(days=366):
        raise ValueError('BOUNDED_POSITIVE_PUBLICATION_WINDOW_REQUIRED')
    keywords = keywords_checked(keywords)
    event = source.utc(event_at) if event_at else None
    if event is not None and not lower <= event < upper:
        raise ValueError('EVENT_MARKER_MUST_BE_WITHIN_SELECTED_WINDOW')
    app = next((a for a in manifest['apps'] if a['appId'] == app_id), None)
    if app is None:
        raise ValueError('EXPLICIT_APP_NOT_IN_COLLECTOR_EXPORT')
    available_from = source.utc(manifest['publicationSince']) if manifest['publicationSince'] else datetime(1970, 1, 1, tzinfo=timezone.utc)
    available_to = source.utc(manifest['publicationBefore'])
    selected = [row for row in rows if row['appId'] == app_id]
    has_observation = app['pages'] > 0
    complete = app['coverage'] == 'COMPLETE_FOR_QUERY' and has_observation

    def period(begin, finish):
        lo, hi = max(begin, available_from), min(finish, available_to)
        available = has_observation and lo < hi
        covered = has_observation and available_from <= begin < finish <= available_to
        subset = [r for r in selected if lo <= source.utc(r['createdAt']) < hi] if available else []
        state = 'UNAVAILABLE' if not available else 'COMPLETE_FOR_QUERY' if covered and complete else 'PARTIAL'
        return {'window': {'from': iso(begin), 'to': iso(finish)},
                'observedWindow': {'from': iso(lo), 'to': iso(hi)} if available else None,
                'windowCovered': covered, 'state': state,
                'observedCounts': counts(subset, keywords) if available else None}, subset

    current, current_rows = period(lower, upper)
    previous, _ = period(lower - (upper - lower), lower)
    if current['observedWindow'] is None:
        comparison_state = 'CURRENT_WINDOW_UNAVAILABLE'
    elif not current['windowCovered']:
        comparison_state = 'CURRENT_WINDOW_PARTIAL'
    elif not previous['windowCovered']:
        comparison_state = 'PREVIOUS_WINDOW_UNAVAILABLE'
    elif not complete:
        comparison_state = 'PARTIAL_SOURCE'
    else:
        comparison_state = 'READY' if previous['observedCounts']['reviews'] else 'ZERO_BASELINE'
    comparable = comparison_state in ('READY', 'ZERO_BASELINE')
    deltas = {}
    for name in COUNT_FIELDS:
        before = previous['observedCounts'][name] if comparable else None
        after = current['observedCounts'][name] if comparable else None
        change = after - before if comparable else None
        deltas[name] = {'change': change, 'changePercent': percent(change, before) if comparable else None}
    share_changes = {name: round(current['observedCounts'][name] - previous['observedCounts'][name], 4)
                     if comparable and current['observedCounts'][name] is not None and previous['observedCounts'][name] is not None else None
                     for name in PERCENT_FIELDS}
    daily = []
    day = lower.astimezone(KST).date()
    while day_start(day) < upper:
        start_of_day = day_start(day); end_of_day = day_start(day + timedelta(days=1))
        entry, _ = period(max(start_of_day, lower), min(end_of_day, upper))
        daily.append({'date': day.isoformat(), **entry,
                      'calendarDayComplete': lower <= start_of_day and end_of_day <= upper,
                      'eventDate': event is not None and event.astimezone(KST).date() == day})
        day += timedelta(days=1)
    per_keyword = []
    for term in keywords:
        matched = [r for r in current_rows if term.casefold() in r['text'].casefold()]
        per_keyword.append({'keyword': term, 'observedReviews': len(matched) if current['observedWindow'] else None,
                            'observedNotRecommendedReviews': sum(not r['votedUp'] for r in matched) if current['observedWindow'] else None})
    return {'schema': SCHEMA, 'appId': app_id, 'language': 'korean', 'timezone': KST.key,
            'timeBasis': 'REVIEW_CREATED_AT',
            'recommendationBasis': 'LATEST_COLLECTED_VOTED_UP_REBUCKETED_BY_CREATED_AT',
            'keywordPolicy': 'CASEFOLD_LITERAL_ANY_UNIQUE_REVIEW_V1', 'keywords': keywords,
            'event': {'at': event_at, 'dateKst': event.astimezone(KST).date().isoformat(),
                      'source': 'USER_SUPPLIED_MARKER', 'causalityEstablished': False} if event else None,
            'source': {'coverage': app['coverage'], 'state': app['state'], 'pages': app['pages'],
                       'quarantined': app['quarantined'], 'fullHistory': app['fullHistory'],
                       'publicationWindow': {'from': iso(available_from), 'to': iso(available_to)},
                       'publicationCutoff': manifest['asOf'], 'exportedAt': manifest['exportedAt'],
                       'atomicHistoricalSnapshot': False},
            'current': current, 'previous': previous,
            'comparison': {'state': comparison_state, 'windowLengthSeconds': int((upper - lower).total_seconds()),
                           'deltas': deltas, 'percentagePointChanges': share_changes},
            'daily': daily, 'perKeyword': per_keyword,
            'facts': {'modelInferencePerformed': False, 'paidApiCalls': 0, 'databaseUsed': False,
                      'causalityEstablished': False, 'modelSentimentClaimed': False},
            'limitations': LIMITATIONS}


def day_start(day): return datetime.combine(day, datetime.min.time(), KST).astimezone(timezone.utc)


def write_file(path, payload):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(payload); stream.flush(); os.fsync(stream.fileno())


def save(report, output, corpus_folder):
    out, corpus = Path(output).absolute(), Path(corpus_folder).absolute()
    if (out.exists() or out.is_symlink() or any(p.is_symlink() for p in out.parents)
            or not out.parent.is_dir() or out.is_relative_to(HERE.parent)
            or out.is_relative_to(corpus) or corpus.is_relative_to(out)):
        raise ValueError('NEW_PRIVATE_ISSUE_OUTPUT_OUTSIDE_SOURCE_REQUIRED')
    out.mkdir(mode=0o700)
    write_file(out / 'report.json', (source.canonical(report) + '\n').encode())
    daily = io.StringIO(newline=''); writer = csv.writer(daily)
    writer.writerow(['dateKst', 'fromUtc', 'toUtc', 'state', 'calendarDayComplete', 'eventDate',
                     *COUNT_FIELDS, *PERCENT_FIELDS])
    for row in report['daily']:
        values = row['observedCounts'] or {}
        writer.writerow([row['date'], row['window']['from'], row['window']['to'], row['state'],
                         row['calendarDayComplete'], row['eventDate'],
                         *(values.get(name) for name in (*COUNT_FIELDS, *PERCENT_FIELDS))])
    write_file(out / 'daily.csv', daily.getvalue().encode('utf-8-sig'))
    table = io.StringIO(newline=''); writer = csv.writer(table)
    writer.writerow(['metric', 'comparisonState', 'currentObserved', 'previousObserved', 'change', 'changePercent'])
    for name in COUNT_FIELDS:
        writer.writerow([name, report['comparison']['state'], (report['current']['observedCounts'] or {}).get(name),
                         (report['previous']['observedCounts'] or {}).get(name),
                         report['comparison']['deltas'][name]['change'], report['comparison']['deltas'][name]['changePercent']])
    write_file(out / 'comparison.csv', table.getvalue().encode('utf-8-sig'))
    files = {name: source.file_hash(out / name) for name in ('report.json', 'daily.csv', 'comparison.csv')}
    write_file(out / 'READY.json', (source.canonical({'schema': SCHEMA, 'files': files}) + '\n').encode())


def run(corpus_folder, app_id, start, end, keywords, output, event_at=None):
    manifest, rows = source.check_corpus(corpus_folder)
    report = summarize(manifest, rows, app_id, start, end, keywords, event_at)
    report['source']['manifestSha256'] = source.file_hash(Path(corpus_folder) / 'manifest.json')
    report['scorerSha256'] = source.digest(Path(__file__).read_bytes())
    save(report, output, corpus_folder)
    return {'schema': SCHEMA, 'status': 'WRITTEN', 'appId': app_id,
            'comparisonState': report['comparison']['state'],
            'observedCounts': report['current']['observedCounts'],
            'sourceCoverage': report['source']['coverage'], 'output': str(Path(output).absolute()),
            'modelInferencePerformed': False, 'paidApiCalls': 0, 'databaseUsed': False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--corpus', required=True); parser.add_argument('--app-id', type=int, default=578080)
    parser.add_argument('--from', dest='start', required=True); parser.add_argument('--to', dest='end', required=True)
    parser.add_argument('--event-at'); parser.add_argument('--keyword', action='append', required=True)
    parser.add_argument('--out', required=True)
    args = parser.parse_args(argv)
    try:
        result = run(args.corpus, args.app_id, args.start, args.end, args.keyword, args.out, args.event_at)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        reason = str(exc); safe = reason if re.fullmatch('[A-Z][A-Z0-9_]{2,120}', reason) else 'ISSUE_ACTIVITY_INPUT_OR_OUTPUT_INVALID'
        print(source.canonical({'status': 'ERROR', 'errorCode': safe}), file=sys.stderr); return 2
    print(source.canonical(result)); return 0


if __name__ == '__main__': raise SystemExit(main())
