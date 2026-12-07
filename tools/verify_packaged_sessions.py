#!/usr/bin/env python3
"""Isolated packaged-JAR HTTP test. Uses disposable local fixtures, never production variables."""
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import argparse
import socket
import sys
from test_services import load_state

arguments = argparse.ArgumentParser(description=__doc__)
arguments.add_argument('--with-browser', action='store_true', help='Run saved React browser E2E against these isolated JAR processes')
arguments.add_argument('--with-db-link-browser', action='store_true', help='Include the paired frontend publication flow')
arguments.add_argument('--current-frontend', type=Path, help='Independent latest React checkout for opt-in Chromium and real packaged Spring USER-session E2E')
arguments.add_argument('--deployment-redis-state', type=Path, help='Owned disposable deployment Redis descriptor; never a production endpoint')
arguments = arguments.parse_args()

root = Path(__file__).resolve().parent.parent
reports = root / 'build/reports/packaged-sessions'
reports.mkdir(parents=True, exist_ok=True)
services = load_state()
jdbc_prefix = 'jdbc:postgresql://127.0.0.1:' + str(services['postgres_port']) + '/'
with socket.socket() as first_socket, socket.socket() as second_socket, socket.socket() as web_socket:
    first_socket.bind(('127.0.0.1', 0)); second_socket.bind(('127.0.0.1', 0)); web_socket.bind(('127.0.0.1', 0))
    FIRST_PORT = first_socket.getsockname()[1]; SECOND_PORT = second_socket.getsockname()[1]
    WEB_PORT = web_socket.getsockname()[1]
cli = ['docker', '--host=unix:///var/run/docker.sock', 'exec', '-i', services['postgres'],
       'psql', '-X', '-q', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-d']

def isolated_sql(database, query):
    assert database in {'youtopia_test', 'youtopia_auth_test', 'youtopia_control_test'}
    result = subprocess.run(cli + [database], input=query, text=True, capture_output=True, timeout=15)
    if result.returncode:
        raise AssertionError('Isolated smoke fixture setup failed')

generation = str(uuid.uuid4())
fingerprint = hmac.new(bytes(32), b'journal-key-v1\0p0-smoke', hashlib.sha256).hexdigest()
isolated_sql('youtopia_auth_test', "TRUNCATE auth.service_user,auth.admin_account,auth.security_operation,security.security_audit_event,telemetry.product_event,service.signup_daily_count CASCADE; UPDATE service.restore_marker SET journal_sequence=0,generation='" + generation + "';")
isolated_sql('youtopia_control_test', "DELETE FROM restore_control.deletion_journal WHERE service_key='p0-smoke'; DELETE FROM restore_control.restore_run WHERE service_key='p0-smoke'; DELETE FROM restore_control.service_fence WHERE service_key='p0-smoke'; INSERT INTO restore_control.service_fence(service_key,state,generation,key_fingerprint) VALUES('p0-smoke','OPEN','" + generation + "',decode('" + fingerprint + "','hex')); ")
isolated_sql('youtopia_test', "TRUNCATE service.game_catalog_fixture,collector.ccu_fixture; INSERT INTO service.game_catalog_fixture(app_id,steam_name,developers,steam_tracked) VALUES(570,'Packaged Synthetic Game','[]',true); INSERT INTO collector.ccu_fixture(observation_id,app_id,scheduled_at,observed_at,player_count) VALUES(1,570,current_timestamp-interval '10 minutes',current_timestamp-interval '10 minutes',0);")
# Flat, invented EDA results only. The HTTP service must read the persisted result
# views as its restricted reader; this is not a production refresh or migration.
isolated_sql('youtopia_test', """
    BEGIN;
    TRUNCATE youtopia_eda.market_current_fixture,
             youtopia_eda.market_benchmark_fixture,youtopia_eda.market_summary_fixture;
    INSERT INTO youtopia_eda.market_summary_fixture(
        profile,run_id,tag_id,tag_name,as_of,membership_captured_at,
        window_from,window_to,previous_from,compare_previous,requested_tag_ids,
        target_games,eligible_games,excluded_games,complete_slots,complete_slot_coverage,state,
        mean_total_ccu,median_game_ccu,q25_game_ccu,q75_game_ccu,top1_share,top3_share,
        paired_slots,paired_slot_coverage,comparison_state,
        comparison_current_mean,comparison_previous_mean,change_absolute,change_percent,
        ascending_games,descending_games,unchanged_games,ascending_game_fraction)
    VALUES('packaged-market-7d',9001,19,'합성 시장 태그',
        '2026-11-30T00:00:00Z','2026-11-30T00:01:00Z',
        '2026-11-23T00:00:00Z','2026-11-30T00:00:00Z','2026-11-16T00:00:00Z',true,ARRAY[19],
        3,2,1,168,1,'READY',40.125,20.0625,15.09375,25.03125,30::numeric/40.125,1,
        168,1,'READY',40.125,50,-9.875,-19.75,0,2,0,0);
    INSERT INTO youtopia_eda.market_benchmark_fixture(
        profile,run_id,tag_id,as_of,membership_captured_at,window_from,window_to,
        app_id,game_name,aligned_slots,aligned_mean_ccu,share_of_tag,benchmark_fraction,
        paired_slots,comparison_current_mean,comparison_previous_mean,change_absolute,change_percent)
    SELECT 'packaged-market-7d',9001,19,'2026-11-30T00:00:00Z'::timestamptz,
           '2026-11-30T00:01:00Z'::timestamptz,'2026-11-23T00:00:00Z'::timestamptz,
           '2026-11-30T00:00:00Z'::timestamptz,app_id,game_name,168,current_mean,
           current_mean/40.125,cdf,168,current_mean,previous_mean,current_mean-previous_mean,
           100*(current_mean-previous_mean)/previous_mean
    FROM (VALUES(570::bigint,'Packaged Synthetic Game',10.125::numeric,15::numeric,0.5::numeric),
                (730::bigint,'Packaged Synthetic Second',30::numeric,35::numeric,1::numeric))
         AS games(app_id,game_name,current_mean,previous_mean,cdf);
    INSERT INTO youtopia_eda.market_current_fixture VALUES('packaged-market-7d',19,9001);
    COMMIT;
""")
env = {k: v for k, v in os.environ.items() if not k.startswith(('DB_', 'PG', 'YOUTOPIA_', 'DOCKER_HOST', 'DOCKER_CONTEXT', 'DOCKER_TLS', 'DOCKER_CERT_PATH'))}
env.update(YOUTOPIA_DATA_JDBC_URL=jdbc_prefix + 'youtopia_test',
    YOUTOPIA_DATA_DB_USER='ytp_test_data_ro', YOUTOPIA_DATA_DB_PASSWORD='',
    YOUTOPIA_SESSION_REDIS_HOST='127.0.0.1', YOUTOPIA_SESSION_REDIS_PORT=str(services['redis_port']),
    YOUTOPIA_SESSION_REDIS_TLS='false', YOUTOPIA_ACCOUNTS_ENABLED='true',
    YOUTOPIA_GAMES_ENABLED='true', YOUTOPIA_EDA_ENABLED='true', YOUTOPIA_EDA_CHAT_ENABLED='false',
    YOUTOPIA_ACCOUNT_HMAC_KEY=base64.b64encode(bytes(32)).decode(),
    YOUTOPIA_CONTROL_ENABLED='true', YOUTOPIA_CONTROL_SERVICE_KEY='p0-smoke',
    YOUTOPIA_CONTROL_HMAC_KEY=base64.b64encode(bytes(32)).decode(),
    YOUTOPIA_CONTROL_JDBC_URL=jdbc_prefix + 'youtopia_control_test',
    YOUTOPIA_CONTROL_DB_USER='ytp_test_control_app', YOUTOPIA_CONTROL_DB_PASSWORD='')
# Literal invented reviews only. Exercise the shipped JAR's file reader and
# security chain without a GPU, external source, API key, or provider call.
review_fixture = tempfile.TemporaryDirectory(prefix='youtopia-synthetic-insights-')
review_directory = Path(review_fixture.name)
review_snapshot_id = str(uuid.uuid4())
review_to = '2026-11-30T00:00:00Z'
review_snapshot = {
    'schema': 'youtopia.review-insights.snapshot.v1', 'snapshotId': review_snapshot_id,
    'generatedAt': '2026-11-30T00:01:00Z', 'language': 'korean',
    'game': {'appId': 570, 'name': 'Packaged Synthetic Game',
             'genres': [{'id': '1', 'name': '합성 출처 장르'}]},
    'window': {'from': '2026-10-31T00:00:00Z', 'to': review_to},
    'source': {'platform': 'STEAM', 'collectedAt': review_to,
               'selection': 'PROVIDED_KOREAN_LIMITED', 'coverage': 'PARTIAL'},
    'model': {'id': 'synthetic-packaged-test', 'version': 'a' * 64,
              'taxonomyVersion': 'v0.6',
              'labelSchemaSha256': 'fd57280d3da50cb5c4c1ea4b8ff1e8308db7f404311696ba58cbd4d9ce3f562c',
              'threshold': .5, 'qualityStatus': 'EXPERIMENTAL'}, 'reviews': []}
for review_id, created, text, labels in [
    ('991001', '2026-11-28T00:00:00Z', '😀 합성 테스트: 음악이 좋습니다.', ['SOUND.MUSIC_BGM::긍정']),
    ('991002', '2026-11-22T00:00:00Z', '합성 테스트: 음악에 장단점이 있습니다.', ['SOUND.MUSIC_BGM::긍정', 'SOUND.MUSIC_BGM::부정']),
    ('991003', '2026-11-29T00:00:00Z', '합성 빈 예측 테스트입니다.', [])]:
    review_snapshot['reviews'].append({
        'reviewId': review_id, 'text': text, 'textSha256': hashlib.sha256(text.encode()).hexdigest(),
        'createdAt': created, 'updatedAt': created, 'votedUp': True,
        'playtimeAtReviewMinutes': 120, 'playtimeTotalMinutes': 180,
        'status': 'ANALYZED' if labels else 'NO_ASPECT_PREDICTED', 'labels': labels})
review_bytes = json.dumps(review_snapshot, ensure_ascii=False).encode()
(review_directory / (review_snapshot_id+'.json')).write_bytes(review_bytes)
(review_directory / (review_snapshot_id+'.sha256')).write_text(hashlib.sha256(review_bytes).hexdigest()+'\n')
(review_directory / 'current.json').write_text(json.dumps({
    'schema': 'youtopia.review-insights.index.v1', 'games': {'570': review_snapshot_id}}))
env.update(YOUTOPIA_INSIGHTS_DIRECTORY=str(review_directory), YOUTOPIA_INSIGHT_CHAT_ENABLED='false')
# Invented official-feed payload in the real file-envelope contract. This is
# independent of Steam/news availability and makes no external source request.
news_fixture = tempfile.TemporaryDirectory(prefix='youtopia-synthetic-news-')
news_directory = Path(news_fixture.name)
news_item = dict(id='991001', title='합성 공식 공지',
    url='https://store.steampowered.com/news/app/570/view/991001',
    publishedAt='2026-11-29T00:00:00Z', summary='격리된 브라우저 검사용 합성 공지입니다.',
    sourceFeed='steam_community_announcements')
news_payload = json.dumps(dict(schema='youtopia.game-news.snapshot.v1', appId=570, fetchedAt=review_to,
    window=dict(**{'from':'2026-10-31T00:00:00Z','to':review_to}),
    collectionStatus='BOUNDED_SAMPLE', sourceCoverage='BOUNDED_FEED_SAMPLE',
    method=dict(name='STEAM_GET_NEWS_FOR_APP',feed='steam_community_announcements',requestedCount=100,
                maxPages=3,pagesFetched=1,returnedItems=1,acceptedItems=1,discardedItems=0,stopReason='SHORT_PAGE'),
    items=[news_item]), ensure_ascii=False).encode('utf-8')
(news_directory/'570.json').write_text(json.dumps(dict(schema='youtopia.game-news.envelope.v1',
    sha256=hashlib.sha256(news_payload).hexdigest(),payloadBase64=base64.b64encode(news_payload).decode()),
    ensure_ascii=False), encoding='utf-8')
env['YOUTOPIA_GAME_NEWS_DIRECTORY'] = str(news_directory)
if arguments.deployment_redis_state:
    # Only an owned, local, loopback-published test container may override Redis.
    descriptor = json.loads(arguments.deployment_redis_state.read_text())
    import re
    assert re.fullmatch('[0-9a-f]{32}', descriptor['token'])
    assert descriptor['container'] == 'youtopia-coexist-redis-test-'+descriptor['token'][:12]
    info = json.loads(subprocess.check_output(['docker','--host=unix:///var/run/docker.sock',
        'inspect',descriptor['container']], text=True))[0]
    assert info['Config']['Labels'].get('io.youtopia.coexist-test') == descriptor['token']
    bindings = info['NetworkSettings']['Ports']['6379/tcp']
    assert len(bindings) == 1 and bindings[0]['HostIp'] == '127.0.0.1'
    assert int(bindings[0]['HostPort']) == descriptor['port']
    env.update(YOUTOPIA_SESSION_REDIS_PORT=str(descriptor['port']),
        YOUTOPIA_SESSION_REDIS_USERNAME='youtopia', YOUTOPIA_SESSION_REDIS_PASSWORD=descriptor['password'])
for kind in ['MEMBER', 'ADMIN', 'AUDIT']:
    env['YOUTOPIA_' + kind + '_JDBC_URL'] = jdbc_prefix + 'youtopia_auth_test'
    env['YOUTOPIA_' + kind + '_DB_USER'] = 'ytp_test_' + kind.lower()
    env['YOUTOPIA_' + kind + '_DB_PASSWORD'] = ''
if arguments.with_browser:
    for module, role in [('DIRECTORY', 'directory'), ('EVENT', 'event'), ('REPORT', 'report')]:
        env['YOUTOPIA_' + module + '_JDBC_URL'] = jdbc_prefix + 'youtopia_auth_test'
        env['YOUTOPIA_' + module + '_DB_USER'] = 'ytp_test_' + role
        env['YOUTOPIA_' + module + '_DB_PASSWORD'] = ''
    env.update(YOUTOPIA_DIRECTORY_ENABLED='true', YOUTOPIA_EVENTS_ENABLED='true', YOUTOPIA_REPORTING_ENABLED='true')
java = str(Path(env['JAVA_HOME']) / 'bin/java') if env.get('JAVA_HOME') else 'java'
jar = root / 'build/libs/youtopia-backend-0.1.0-SNAPSHOT.jar'
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
processes = []
logs = []
session_namespace = "youtopia:sessions" if arguments.deployment_redis_state else "youtopia:p0-smoke"

def request(port, path, method='GET', body=None, cookie=None, csrf=None):
    headers = {}
    if cookie:
        headers['Cookie'] = cookie
    if csrf:
        headers['X-CSRF-TOKEN'] = csrf
    if body is not None:
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request('http://127.0.0.1:' + str(port) + path,
        data=None if body is None else json.dumps(body).encode(), headers=headers, method=method)
    try:
        response = opener.open(req, timeout=5)
    except urllib.error.HTTPError as failure:
        response = failure
    with response:
        raw = response.read()
        try:
            body = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            if response.status < 400:
                raise
            # Session filter failures may be rendered by the servlet container.
            # Preserve the failure status without logging its response body.
            body = {'non_json_error': True}
        return response.status, body, response.headers

def start(port):
    log = (reports / ('process-' + str(port) + '-' + str(len(logs)) + '.log')).open('w')
    logs.append(log)
    process = subprocess.Popen([java, '-jar', str(jar), '--server.address=127.0.0.1',
        '--server.port=' + str(port), '--spring.session.data.redis.namespace='+session_namespace],
        env=env, stdout=log, stderr=subprocess.STDOUT)
    processes.append(process)
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        try:
            status, _, _ = request(port, '/api/v1/auth/csrf')
            if status == 200:
                return process
        except OSError:
            pass
        if process.poll() is not None:
            raise AssertionError('Packaged application stopped during startup')
        time.sleep(.25)
    raise AssertionError('Packaged application startup timed out')

def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)

cookie = None

def post(port, path, body, expected):
    global cookie
    status, token, headers = request(port, '/api/v1/auth/csrf', cookie=cookie)
    assert status == 200
    new_cookie = headers.get('Set-Cookie')
    if new_cookie:
        cookie = new_cookie.split(';', 1)[0]
    status, data, headers = request(port, path, 'POST', body, cookie, token['token'])
    assert status == expected, 'Unexpected isolated API status'
    if headers.get('Set-Cookie'):
        cookie = headers['Set-Cookie'].split(';', 1)[0]
    return data, headers

result = {'production_runtime_verified': False, 'browser_ui_verified': False, 'jar_sha256': hashlib.sha256(jar.read_bytes()).hexdigest()}
try:
    with tempfile.NamedTemporaryFile(mode='w', prefix='youtopia-fake-password-list-') as blocklist:
        blocklist.write(hashlib.sha256(b'passwordpassword').hexdigest() + '\n')
        blocklist.flush()
        env['YOUTOPIA_PASSWORD_BLOCKLIST'] = blocklist.name
        if arguments.with_browser:
            subprocess.run(['bash', str(root / 'gradlew'), '--offline', '--no-daemon', '--max-workers=2', 'prepareBrowserFixtures'], cwd=root, env=env, check=True, timeout=90)
        first = start(FIRST_PORT)
        start(SECOND_PORT)
        assert request(FIRST_PORT, '/api/v1/review-insights/chat/status')[0] == 401
        assert request(FIRST_PORT, '/api/v1/review-insights/chat/context', 'POST', {})[0] == 403
        assert request(FIRST_PORT, '/api/v1/market-insights/chat/status')[0] == 401
        assert request(FIRST_PORT, '/api/v1/market-insights/chat/context', 'POST', {})[0] == 403
        status, market_scopes, market_headers = request(FIRST_PORT, '/api/v1/market-insights/scopes')
        assert status == 200 and market_scopes['state'] == 'AVAILABLE'
        assert market_headers.get('Cache-Control') == 'no-store'
        assert [(s['profile'], s['tagId'], s['runId']) for s in market_scopes['scopes']] == [('packaged-market-7d', 19, '9001')]
        market_scope = '/api/v1/market-insights?profile=packaged-market-7d&tagId=19&runId=9001&appId=730'
        status, market_facts, market_headers = request(FIRST_PORT, market_scope)
        assert status == 200 and market_facts['state'] == 'READY'
        assert market_headers.get('Cache-Control') == 'no-store'
        assert market_facts['runId'] == '9001' and market_facts['selectedAppId'] == 730
        market_values = {metric['id']: metric for metric in market_facts['metrics']}
        assert market_values['ccu.meanTotal']['value'] == '40.125'
        assert market_values['ccu.gameMedian']['value'] == '20.0625'
        assert market_values['comparison.changeAbsolute']['value'] == '-9.875'
        assert market_values['comparison.changePercent']['value'] == '-19.75'
        assert market_facts['coverage'] == dict(targetGames=3, eligibleGames=2, excludedGames=1,
            expectedSlots=168, completeSlots=168, completeSlotCoverage='1', pairedSlots=168, pairedSlotCoverage='1')
        assert market_facts['selectedGame']['appId'] == 730
        assert len(market_facts['contextDigest']) == 64
        assert request(FIRST_PORT, '/api/v1/market-insights?profile=packaged-market-7d&tagId=19&tagId=20')[0] == 400
        assert request(FIRST_PORT, '/api/v1/market-insights?profile=packaged-market-7d&tagId=19&runId=9002')[0] == 404
        result.update(market_public_persisted_eda_read=True, market_fixed_run_context_bound=True,
                      market_decimal_and_signed_values_preserved=True, market_eligible_cohort_and_coverage=True)
        status, insight_games, _ = request(FIRST_PORT, '/api/v1/review-insights/games')
        assert status == 200 and insight_games['state'] == 'READY'
        assert [g['appId'] for g in insight_games['games']] == [570]
        status, insight7, insight_headers = request(FIRST_PORT, '/api/v1/review-insights/games/570?days=7')
        assert status == 200 and insight7['state'] == 'READY'
        assert insight_headers.get('Cache-Control') == 'no-store'
        assert insight7['counts'] == dict(collected=2, analyzed=2, labeled=1, noAspectPredicted=1, failed=0, abstained=0)
        assert insight7['snapshotId'] == review_snapshot_id and insight7['qualityStatus'] == 'EXPERIMENTAL'
        assert insight7['evidence'][0]['quote'] in review_snapshot['reviews'][0]['text']
        assert insight7['parentAspects'] == [dict(parentId='SOUND', label='사운드',
            positiveOnly=1, negativeOnly=0, mixed=0, uniqueReviews=1)]
        status, keywords, keyword_headers = request(FIRST_PORT,
            '/api/v1/review-insights/games/570/keywords?days=7&term='+urllib.parse.quote('음악이'))
        assert status == 200 and keyword_headers.get('Cache-Control') == 'no-store'
        assert keywords['snapshotId'] == review_snapshot_id and keywords['modelIndependent'] is True
        assert keywords['currentReviews'] == 2 and keywords['selectedTerm'] == '음악이'
        assert next(row for row in keywords['terms'] if row['term']=='음악이')['reviewCount'] == 1
        assert sum(row['termReviewCount'] for row in keywords['daily']) == 1
        status, news, news_headers = request(FIRST_PORT, '/api/v1/games/steam:570/events?days=7')
        assert status == 200 and news_headers.get('Cache-Control') == 'no-store'
        assert news['state'] == 'READY' and news['sourceCoverage'] == 'BOUNDED_FEED_SAMPLE'
        assert news['asOf'] == review_to and news['appId'] == 570 and news['events'] == [news_item]
        assert news['method']['name'] == 'STEAM_GET_NEWS_FOR_APP'
        missing_news = request(FIRST_PORT, '/api/v1/games/steam:730/events?days=7')
        assert missing_news[0] == 200 and missing_news[1]['state'] == 'NO_SNAPSHOT' and missing_news[1]['events'] is None
        assert request(FIRST_PORT, '/api/v1/games/steam:570/events?days=90')[0] == 400
        result.update(review_keywords_public_literal_source_query=True, game_news_keyless_envelope_query=True,
                      game_news_missing_snapshot_not_zero=True, live_news_source_requests_performed=False)
        status, insight30, _ = request(SECOND_PORT, '/api/v1/review-insights/games/570?days=30&snapshotId='+review_snapshot_id)
        assert status == 200 and insight30['counts']['collected'] == 3
        assert insight30['aspects'][0]['mixed'] == 1 and insight30['aspects'][0]['uniqueReviews'] == 2
        assert insight30['parentAspects'] == [dict(parentId='SOUND', label='사운드',
            positiveOnly=1, negativeOnly=0, mixed=1, uniqueReviews=2)]
        assert insight7['contextDigest'] != insight30['contextDigest']
        assert request(FIRST_PORT, '/api/v1/review-insights/games/570?days=7&days=30')[0] == 400
        assert request(FIRST_PORT, '/api/v1/review-insights/games/730?days=7')[1]['state'] == 'NO_DATA'
        result.update(review_snapshot_public_read=True, review_exact_period_and_unique_counts=True,
                      review_literal_unicode_excerpts=True, review_snapshot_context_bound=True,
                      review_parent_unique_polarity_counts=True)
        fake = {'email': 'packaged@example.invalid', 'password': 'fake packaged test password 1234'}
        post(FIRST_PORT, '/api/v1/auth/signup', fake, 201)
        identity, headers = post(FIRST_PORT, '/api/v1/auth/login', {'login': fake['email'], 'password': fake['password']}, 200)
        assert identity['kind'] == 'USER'
        set_cookie = headers.get('Set-Cookie', '')
        assert all(flag in set_cookie for flag in ['Secure', 'HttpOnly', 'SameSite=Lax'])
        assert request(SECOND_PORT, '/api/v1/auth/me', cookie=cookie)[0] == 200
        assert request(SECOND_PORT, '/api/v1/review-insights/chat/status', cookie=cookie)[0] == 403
        assert request(SECOND_PORT, '/api/v1/market-insights/chat/status', cookie=cookie)[0] == 403
        status, listing, _ = request(SECOND_PORT, '/api/v1/games', cookie=cookie)
        assert status == 200 and listing['page']['totalElements'] == (3 if arguments.with_browser else 1)
        assert listing['content'][0]['gameId'] == 'steam:570'
        status, detail, _ = request(FIRST_PORT, '/api/v1/games/steam:570', cookie=cookie)
        assert status == 200 and detail['game']['currentCcu']['value'] == 0
        assert detail['steamPreview']['days'] == 30
        search, _ = post(FIRST_PORT, '/api/v1/games/search', {'q': 'Browser Arena' if arguments.with_browser else 'Packaged Synthetic', 'clientEventId': str(uuid.uuid4())}, 200)
        assert search['page']['totalElements'] == 1
        assert search['searchTracking']['availability'] == ('AVAILABLE' if arguments.with_browser else 'UNAVAILABLE')
        assert request(FIRST_PORT, '/api/v1/games')[0] == 200
        assert request(FIRST_PORT, '/api/v1/me/settings')[0] == 401
        assert request(FIRST_PORT, '/api/v1/admin/members')[0] == 401
        assert request(FIRST_PORT, '/api/v1/games/search', 'POST', {'q': 'Packaged Synthetic', 'clientEventId': str(uuid.uuid4())}, cookie)[0] == 403
        result.update(game_list_detail_search=True, real_zero_preserved=True, optional_telemetry_absence_preserves_search=True, game_authorization_and_csrf=True)
        result["optional_telemetry_absence_preserves_search"] = "NOT_EXECUTED_THIS_PROFILE" if arguments.with_browser else "PASS"
        result.update(packaged_jar_started=True, real_password_login=True, csrf_and_secure_cookie=True, two_instances_share_session=True)
        if arguments.current_frontend:
            # Credentials here are synthetic and never leave the disposable local
            # test environment. Do not forward Spring DB/Redis/HMAC variables to Vite.
            browser_env = {k: v for k, v in os.environ.items() if not k.startswith(
                ('DB_', 'PG', 'YOUTOPIA_', 'DOCKER_HOST', 'DOCKER_CONTEXT', 'DOCKER_TLS', 'DOCKER_CERT_PATH'))}
            browser_env.update(
                VITE_R04AO_LOCAL_AUTH_PROXY='enabled',
                YOUTOPIA_LOCAL_AUTH_PORT=str(FIRST_PORT),
                YOUTOPIA_TEST_WEB_PORT=str(WEB_PORT),
                YOUTOPIA_E2E_MEMBER_EMAIL=fake['email'],
                YOUTOPIA_E2E_MEMBER_PASSWORD=fake['password'])
            subprocess.run([sys.executable, str(root/'tools/verify_current_react_browser.py'),
                            str(arguments.current_frontend)], cwd=root, env=browser_env,
                           timeout=240, check=True)
            result.update(current_react_real_spring_browser_e2e='PASS',
                          browser_ui_verified=True,
                          browser_scope='CURRENT_REACT_REAL_SPRING_SYNTHETIC_CHROMIUM')
        stop(first)
        start(FIRST_PORT)
        assert request(FIRST_PORT, '/api/v1/auth/me', cookie=cookie)[0] == 200
        result['restart_preserves_session'] = True
        post(SECOND_PORT, '/api/v1/auth/logout', {}, 204)
        assert request(FIRST_PORT, '/api/v1/auth/me', cookie=cookie)[0] == 401
        assert request(FIRST_PORT, '/api/v1/games', cookie=cookie)[0] == 200
        result['logout_revokes_other_instance'] = True
        if arguments.with_browser:
            admin, _ = post(FIRST_PORT, '/api/v1/admin/auth/login',
                {'login':'browser_operator','password':'synthetic browser operator password 1234'}, 200)
            assert admin['kind'] == 'ADMIN'
            status, chat_status, _ = request(FIRST_PORT, '/api/v1/review-insights/chat/status', cookie=cookie)
            assert status == 200 and chat_status['available'] is False and chat_status['state'] == 'MAINTENANCE'
            context_body = dict(appId=570, days=7, snapshotId=review_snapshot_id,
                                contextDigest=insight7['contextDigest'], questionId='SUMMARY')
            assert request(FIRST_PORT, '/api/v1/review-insights/chat/context', 'POST', context_body, cookie)[0] == 403
            prepared, _ = post(FIRST_PORT, '/api/v1/review-insights/chat/context', context_body, 200)
            assert prepared['answerable'] is True and prepared['snapshotId'] == review_snapshot_id
            assert prepared['contextDigest'] == insight7['contextDigest']
            assert len(prepared['answerContextDigest']) == 64 and prepared['evidence']
            assert not any(m['id'].startswith('aspect.') for m in prepared['metrics'])
            sources = {source['source']: source for source in prepared['sources']}
            assert len(sources) == len(prepared['sources']) == 4
            assert set(sources) == {'STEAM_REVIEW_SNAPSHOT', 'STEAM_REVIEW_PUBLICATION', 'STEAM_CCU', 'YOUTUBE_PUBLISHED_VIDEO'}
            publication = sources['STEAM_REVIEW_PUBLICATION']
            assert publication['state'] == 'PARTIAL' and publication.get('observedAt') is None
            assert publication['population'] == 'SNAPSHOT_SCOPED_DISTINCT_REVIEW_PUBLICATIONS_BY_CREATED_AT'
            assert publication['metricIds'] == ['reviews.published.currentWindow']
            publication_metrics = [metric for metric in prepared['metrics'] if metric['id'] == 'reviews.published.currentWindow']
            assert len(publication_metrics) == 1
            assert publication_metrics[0]['value'] == publication_metrics[0]['denominator'] == insight7['counts']['collected'] == 2
            assert all(s['from'] == insight7['window']['from'] and s['to'] == insight7['window']['to'] for s in prepared['sources'])
            no_match, _ = post(FIRST_PORT, '/api/v1/review-insights/chat/context',
                               {**context_body, 'questionId':'CUSTOM', 'text':'quantumxyzunmatchedtopic'}, 200)
            assert no_match['answerable'] is False and no_match['evidence'] == []
            chat_body = dict(requestId=str(uuid.uuid4()), appId=570, days=7,
                             snapshotId=review_snapshot_id, contextDigest=insight7['contextDigest'],
                             answerContextDigest=prepared['answerContextDigest'], questionId='SUMMARY')
            assert request(FIRST_PORT, '/api/v1/review-insights/chat/answers', 'POST', chat_body, cookie)[0] == 403
            post(FIRST_PORT, '/api/v1/review-insights/chat/answers', chat_body, 503)
            result.update(review_chat_admin_and_csrf_required=True, review_chat_without_key_fails_closed=True,
                          review_source_context_without_key=True, review_model_aspect_counts_excluded_from_llm_facts=True,
                          review_unmatched_question_has_no_paid_request=True, review_publication_count_context_bound=True,
                          live_review_llm_call_performed=False)
            status, market_chat_status, _ = request(FIRST_PORT, '/api/v1/market-insights/chat/status', cookie=cookie)
            assert status == 200 and market_chat_status['state'] == 'MAINTENANCE' and market_chat_status['available'] is False
            # Game 730 deliberately has no review snapshot; prepared EDA facts
            # must not borrow another game's review or require a provider key.
            assert request(FIRST_PORT, '/api/v1/review-insights/games/730?days=7')[1]['state'] == 'NO_DATA'
            market_context_body = dict(profile='packaged-market-7d', tagId=19, runId='9001', appId=730,
                                       contextDigest=market_facts['contextDigest'], questionId='BENCHMARK')
            assert request(FIRST_PORT, '/api/v1/market-insights/chat/context', 'POST', market_context_body, cookie)[0] == 403
            market_prepared, _ = post(FIRST_PORT, '/api/v1/market-insights/chat/context', market_context_body, 200)
            assert market_prepared['answerable'] is True and market_prepared['runId'] == '9001'
            assert market_prepared['appId'] == 730 and market_prepared['contextDigest'] == market_facts['contextDigest']
            assert 'evidence' not in market_prepared and 'snapshotId' not in market_prepared
            assert any(m['id'] == 'selected.game.mean' and m['value'] == '30' and m['state'] == 'AVAILABLE'
                       for m in market_prepared['metrics'])
            assert len(market_prepared['answerContextDigest']) == 64
            market_bad_context = {**market_context_body, 'contextDigest': '0'*64}
            post(FIRST_PORT, '/api/v1/market-insights/chat/context', market_bad_context, 409)
            market_answer_body = {**market_context_body, 'requestId': str(uuid.uuid4()),
                                  'answerContextDigest': market_prepared['answerContextDigest']}
            assert request(FIRST_PORT, '/api/v1/market-insights/chat/answers', 'POST', market_answer_body, cookie)[0] == 403
            post(FIRST_PORT, '/api/v1/market-insights/chat/answers', market_answer_body, 503)
            result.update(market_chat_admin_and_csrf_required=True, market_free_context_without_review_or_key=True,
                          market_chat_without_key_fails_closed=True, market_scope_mismatch_rejected_before_paid_call=True,
                          live_market_llm_call_performed=False)
            assert request(SECOND_PORT, '/api/v1/admin/members', cookie=cookie)[0] == 200
            assert request(FIRST_PORT, '/api/v1/admin/auth/me', cookie=cookie)[0] == 200
            old_admin_cookie = cookie
            post(FIRST_PORT, '/api/v1/auth/logout', {}, 204)
            assert request(SECOND_PORT, '/api/v1/admin/members', cookie=old_admin_cookie)[0] == 401
            post(FIRST_PORT, '/api/v1/auth/login', {'login':fake['email'],'password':fake['password']}, 200)
            assert request(SECOND_PORT, '/api/v1/admin/members', cookie=cookie)[0] == 403
            post(FIRST_PORT, '/api/v1/auth/logout', {}, 204)
            result['admin_api_login_directory_refresh_logout_stale_cookie_denied'] = True
            result['member_admin_api_denied'] = True
            browser_env = env.copy()
            if os.environ.get('YOUTOPIA_TEST_CHROME_PATH'):
                browser_env['YOUTOPIA_TEST_CHROME_PATH'] = os.environ['YOUTOPIA_TEST_CHROME_PATH']
            browser_env['YOUTOPIA_REAL_E2E'] = 'true'
            browser_env['YOUTOPIA_TEST_HTTP_PORT'] = str(FIRST_PORT)
            browser_env['YOUTOPIA_TEST_WEB_PORT'] = str(WEB_PORT)
            # The saved browser cases explicitly verify opted-in telemetry.
            browser_env['VITE_PRODUCT_EVENTS_ENABLED'] = 'true'
            assert not arguments.deployment_redis_state, 'Deployment ACL profile uses a fixed namespace; run browser separately'
            # Give each browser project its own real session/limiter namespace.
            # Keep the production-default request threshold; aggregate UI projects
            # must not consume each other's per-minute budget or require disabling it.
            projects = ['connected-sources-real', 'market-insights-real', 'review-insights-real', 'real-service', 'service-panels', 'collection-filters', 'visual-desktop-dark', 'visual-mobile-dark',
                        'visual-desktop-light', 'visual-mobile-light']
            if arguments.with_db_link_browser:
                projects.append('db-publications')
            projects.append('admin-security-real')
            for project in projects:
                for process in list(processes):
                    stop(process)
                if project == 'db-publications':
                    # Earlier projects verify an absent view. This last project gets a populated one.
                    isolated_sql('youtopia_test', """
                        CREATE TABLE service.browser_publication_fixture AS
                        SELECT 570::bigint AS app_id, 'abcdefghijk'::text AS video_id,
                               'Browser Arena saved video'::text AS title,
                               now() - interval '1 day' AS published_at,
                               now() - interval '2 hours' AS first_observed_at,
                               now() - interval '1 hour' AS last_observed_at;
                        CREATE VIEW service.v_game_published_video AS SELECT * FROM service.browser_publication_fixture;
                        GRANT SELECT ON service.v_game_published_video TO ytp_test_data_ro;
                    """)
                session_namespace = 'youtopia:p0-browser:' + project + ':' + uuid.uuid4().hex
                project_env = browser_env.copy()
                config = 'playwright.service.config.ts'
                report_name = 'service-results.json'
                if project == 'admin-security-real':
                    # A dedicated admin is reset only after normal browser fixtures
                    # exist. Never rotate the shared browser_operator credential.
                    from seed_admin_security_browser import seed
                    assert seed()['scope'] == 'OWNED_SYNTHETIC_LOOPBACK_ONLY'
                    project_env['YOUTOPIA_REAL_ADMIN_SECURITY_E2E'] = 'true'
                    project_env['VITE_PRODUCT_EVENTS_ENABLED'] = 'false'
                    for _ in range(8):
                        with socket.socket() as admin_web:
                            admin_web.bind(('127.0.0.1', 0))
                            admin_web_port = admin_web.getsockname()[1]
                        if admin_web_port not in {FIRST_PORT, SECOND_PORT, WEB_PORT}:
                            break
                    else:
                        raise AssertionError('A separate loopback admin browser port is required')
                    project_env['YOUTOPIA_TEST_WEB_PORT'] = str(admin_web_port)
                    config = 'playwright.admin-security.config.ts'
                    report_name = 'admin-security-real-results.json'
                start(FIRST_PORT)
                completed = subprocess.run([str(root/'frontend/node_modules/.bin/playwright'), 'test',
                    '--config='+config, '--project='+project],
                    cwd=root / 'frontend', env=project_env, timeout=240)
                import shutil
                report = root / 'frontend/test-results'/report_name
                if report.is_file():
                    shutil.copyfile(report, reports / ('browser-'+project+'.json'))
                assert completed.returncode == 0, 'Saved browser E2E failed: '+project
                if project == 'market-insights-real':
                    browser_report = json.loads(report.read_text())
                    assert browser_report['stats']['expected'] == 2 and browser_report['stats']['unexpected'] == 0
                    assert browser_report['stats']['skipped'] == 0
                    result['market_browser_ui_verified'] = True
                    result['market_browser_case_count'] = 2
                if project == 'connected-sources-real':
                    browser_report = json.loads(report.read_text())
                    assert browser_report['stats']['expected'] == 1 and browser_report['stats']['unexpected'] == 0
                    assert browser_report['stats']['skipped'] == 0
                    result['connected_sources_browser_ui_verified'] = True
                    result['connected_sources_browser_case_count'] = 1
                if project == 'admin-security-real':
                    browser_report = json.loads(report.read_text())
                    assert browser_report['stats']['expected'] == 1 and browser_report['stats']['unexpected'] == 0
                    assert browser_report['stats']['skipped'] == 0
                    result['admin_security_browser_ui_verified'] = True
                    result['admin_security_browser_case_count'] = 1
            result['browser_projects'] = projects
            result['saved_real_browser_e2e'] = True
            result['browser_ui_verified'] = True
            result['browser_scope'] = 'ISOLATED_SYNTHETIC_DATA_REAL_CHROMIUM; fault-injection cases explicitly stubbed'
        if arguments.deployment_redis_state:
            # Stop ONLY the container whose identity/ownership was validated above.
            # A Redis failure must never become successful authentication or an unlimited public query.
            csrf_status, token, csrf_headers = request(FIRST_PORT, '/api/v1/auth/csrf')
            assert csrf_status == 200
            if csrf_headers.get('Set-Cookie'):
                cookie = csrf_headers['Set-Cookie'].split(';', 1)[0]
            owned_id = info['Id']
            subprocess.run(['docker','--host=unix:///var/run/docker.sock','stop',owned_id],check=True,stdout=subprocess.DEVNULL,timeout=30)
            try:
                assert request(FIRST_PORT, '/api/v1/games')[0] >= 500, 'Public limiter bypassed Redis failure'
                status, body, _ = request(FIRST_PORT, '/api/v1/auth/login', 'POST',
                    {'login':fake['email'],'password':fake['password']}, cookie, token['token'])
                assert status >= 400, 'Authentication bypassed Redis failure'
                assert not isinstance(body, dict) or 'kind' not in body
                result['redis_outage_fails_closed'] = True
            finally:
                subprocess.run(['docker','--host=unix:///var/run/docker.sock','start',owned_id],check=True,stdout=subprocess.DEVNULL,timeout=30)
        result['status'] = 'PASS'
finally:
    for process in processes:
        stop(process)
    for log in logs:
        log.close()
    review_fixture.cleanup()
    news_fixture.cleanup()
    serialized = json.dumps(result, indent=2) + '\n'
    (reports / 'result.json').write_text(serialized)
    profile = 'browser' if arguments.with_browser else 'deployment-redis' if arguments.deployment_redis_state else 'sessions'
    (reports / ('result-' + profile + '.json')).write_text(serialized)
print(json.dumps(result))
