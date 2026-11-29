"""Export real Steam review inference using an existing sealed pair checkpoint.

No training/gold/test access. Steam reads happen only in an explicitly invoked
CLI without --input-jsonl; tests inject HTTP. Original review text is private.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import importlib.machinery
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener
import ssl
import uuid

# The immutable source appendix must stay byte-for-byte unchanged even when the
# operator invokes plain ``python`` instead of ``python -B``.
sys.dont_write_bytecode = True


SCHEMA = 'youtopia.review-insights.snapshot.v1'
TRANSFER_SCHEMA = 'youtopia.review-insights.transfer.v1'
LABEL_SCHEMA_SHA256 = 'fd57280d3da50cb5c4c1ea4b8ff1e8308db7f404311696ba58cbd4d9ce3f562c'
FAMILIES = {'review-label-description-pair-run-v1': 'review-label-description-pair-model-v1',
            'review-silver-pair-run-v2': 'review-silver-pair-model-v2',
            'review-precision-pair-run-v1': 'review-precision-pair-model-v1'}
FORBIDDEN = {'train.jsonl', 'validation.jsonl', 'test.jsonl', 'source-inventory.jsonl',
             'reviews_001_1000.jsonl', 'validation_predictions.jsonl', 'validation_scores.npz'}
INPUT_KEYS = {'appId', 'gameName', 'genres', 'language', 'reviewId', 'text', 'createdAt', 'updatedAt',
              'votedUp', 'playtimeAtReviewMinutes', 'playtimeTotalMinutes', 'collectedAt'}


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


def parse(text):
    def reject(_):
        raise ValueError('NONFINITE_JSON')
    return json.loads(text, object_pairs_hook=_pairs, parse_constant=reject)


def regular(path):
    path = Path(path)
    if path.name in FORBIDDEN or path.suffix in ('.pkl', '.pickle', '.pt', '.bin'):
        raise ValueError('TRAIN_GOLD_TEST_OR_PICKLE_READ_FORBIDDEN')
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents) or not path.is_file():
        raise ValueError('REGULAR_NON_SYMLINK_FILE_REQUIRED')
    return path


def file_hash(path):
    h = hashlib.sha256()
    with regular(path).open('rb') as stream:
        for part in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(part)
    return h.hexdigest()


def read(path):
    return parse(regular(path).read_text(encoding='utf-8'))


def member(root, name):
    relative = Path(name); root = Path(root)
    if relative.is_absolute() or '..' in relative.parts:
        raise ValueError('UNSAFE_MODEL_MEMBER')
    path = root / relative
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError('UNSAFE_MODEL_MEMBER')
    expected = read(root / 'READY.json').get('files', {}).get(relative.as_posix())
    if not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected) or file_hash(path) != expected:
        raise ValueError('MODEL_MEMBER_HASH_MISMATCH')
    return path


def utc(value):
    if not isinstance(value, str) or not value.endswith('Z'):
        raise ValueError('UTC_INSTANT_REQUIRED')
    try:
        result = datetime.fromisoformat(value[:-1] + '+00:00')
    except ValueError:
        raise ValueError('UTC_INSTANT_REQUIRED') from None
    if result.utcoffset() != timedelta(0):
        raise ValueError('UTC_INSTANT_REQUIRED')
    return result


def instant(value):
    return value.astimezone(timezone.utc).isoformat(timespec='microseconds' if value.microsecond else 'seconds').replace('+00:00', 'Z')


def epoch(value):
    if type(value) is not int or value < 0:
        raise ValueError('STEAM_TIMESTAMP_REQUIRED')
    try:
        return instant(datetime.fromtimestamp(value, timezone.utc))
    except (ValueError, OSError, OverflowError):
        raise ValueError('STEAM_TIMESTAMP_OUT_OF_RANGE') from None


def app_id(value):
    if type(value) is not int or not 1 <= value <= 4294967295:
        raise ValueError('INVALID_STEAM_APP_ID')
    return value


def playtime(value):
    if value is not None and (type(value) is not int or not 0 <= value <= 2**63 - 1):
        raise ValueError('INVALID_PLAYTIME')
    return value


def review(value, lower, upper, collected):
    expected = {'reviewId', 'text', 'createdAt', 'updatedAt', 'votedUp', 'playtimeAtReviewMinutes', 'playtimeTotalMinutes'}
    if not isinstance(value, dict) or set(value) != expected:
        raise ValueError('INVALID_REVIEW_FIELDS')
    if (not isinstance(value['reviewId'], str) or not re.fullmatch('[0-9]{1,20}', value['reviewId'])
            or not isinstance(value['text'], str) or not value['text'].strip() or len(value['text']) > 50000
            or type(value['votedUp']) is not bool):
        raise ValueError('INVALID_SOURCE_REVIEW')
    try:
        value['text'].encode('utf-8', errors='strict')
    except UnicodeError:
        raise ValueError('INVALID_SOURCE_UNICODE') from None
    created, updated = utc(value['createdAt']), utc(value['updatedAt'])
    if not lower <= created < upper or not created <= updated <= collected:
        raise ValueError('REVIEW_OUTSIDE_SOURCE_WINDOW')
    return {**value, 'textSha256': digest(value['text']),
            'playtimeAtReviewMinutes': playtime(value['playtimeAtReviewMinutes']),
            'playtimeTotalMinutes': playtime(value['playtimeTotalMinutes'])}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('STEAM_REDIRECT_REJECTED')


def steam_http(url, timeout):
    # Explicit public endpoints only. No cookies, credentials, proxies or retry.
    if not re.fullmatch(r'https://store\.steampowered\.com/(?:appreviews/[0-9]+|api/appdetails)\?.+', url):
        raise ValueError('STEAM_ENDPOINT_REJECTED')
    opener = build_opener(ProxyHandler({}), _NoRedirect(), HTTPSHandler(context=ssl.create_default_context()))
    with opener.open(Request(url, headers={'User-Agent': 'YOUTOPIA-Review-Insights/1.0',
                                          'Accept': 'application/json'}), timeout=timeout) as response:
        payload = response.read(2 * 1024 * 1024 + 1)
    if len(payload) > 2 * 1024 * 1024:
        raise ValueError('STEAM_RESPONSE_TOO_LARGE')
    return parse(payload.decode('utf-8', errors='strict'))


class SteamReader:
    def __init__(self, transport=steam_http, timeout=10, interval=1., max_requests=60, clock=time.monotonic, sleeper=time.sleep,
                 utc_clock=lambda: datetime.now(timezone.utc).replace(microsecond=0)):
        if (type(timeout) is not int or not 1 <= timeout <= 30 or type(max_requests) is not int
                or not 1 <= max_requests <= 60 or not math.isfinite(interval) or interval < 1):
            raise ValueError('INVALID_STEAM_READ_BUDGET')
        self.transport, self.timeout, self.interval = transport, timeout, interval
        self.max_requests, self.clock, self.sleeper = max_requests, clock, sleeper
        self.utc_clock = utc_clock; self.collected_at = None
        self.requests = 0; self.last = None

    def get(self, path, params):
        if self.requests >= self.max_requests:
            raise ValueError('STEAM_READ_REQUEST_BUDGET_EXHAUSTED')
        if self.last is not None:
            delay = self.interval - (self.clock() - self.last)
            if delay > 0:
                self.sleeper(delay)
        self.requests += 1; self.last = self.clock()
        try:
            return self.transport('https://store.steampowered.com/' + path + '?' + urlencode(params), self.timeout)
        except Exception:
            raise ValueError('STEAM_READ_FAILED_NO_RETRY') from None

    def collect(self, appid, lower, upper, limit=100, max_pages=5):
        app_id(appid)
        if type(limit) is not int or not 1 <= limit <= 200 or type(max_pages) is not int or not 1 <= max_pages <= 5:
            raise ValueError('INVALID_GAME_COLLECTION_LIMIT')
        details = self.get('api/appdetails', {'appids': appid, 'l': 'koreana'})
        entry = details.get(str(appid)) if isinstance(details, dict) else None
        data = entry.get('data') if isinstance(entry, dict) and entry.get('success') is True else None
        if not isinstance(data, dict) or not isinstance(data.get('name'), str) or not data['name'].strip():
            raise ValueError('STEAM_GAME_METADATA_UNAVAILABLE')
        genres = []; official_genres = data.get('genres')
        if official_genres is None:
            official_genres = []
        if not isinstance(official_genres, list):
            raise ValueError('INVALID_OFFICIAL_STEAM_GENRES')
        for value in official_genres:
            if not isinstance(value, dict) or not isinstance(value.get('id'), str) or not isinstance(value.get('description'), str):
                raise ValueError('INVALID_OFFICIAL_STEAM_GENRE')
            genres.append({'id': value['id'], 'name': value['description']})
        game = {'appId': appid, 'name': data['name'], 'genres': genres}
        chosen = {}; cursor = '*'; seen_cursors = set()
        for _ in range(max_pages):
            if cursor in seen_cursors:
                break
            seen_cursors.add(cursor)
            payload = self.get('appreviews/' + str(appid), {'json': 1, 'filter': 'recent', 'language': 'koreana',
                'num_per_page': 100, 'cursor': cursor, 'review_type': 'all', 'purchase_type': 'all', 'filter_offtopic_activity': 0})
            if not isinstance(payload, dict) or payload.get('success') != 1 or not isinstance(payload.get('reviews'), list):
                raise ValueError('INVALID_STEAM_REVIEW_RESPONSE')
            self.collected_at = self.utc_clock()
            if (not isinstance(self.collected_at, datetime) or self.collected_at.tzinfo is None
                    or self.collected_at.utcoffset() != timedelta(0) or self.collected_at < upper):
                raise ValueError('ACTUAL_COLLECTION_PREDATES_WINDOW_END')
            for item in payload['reviews']:
                if not isinstance(item, dict) or item.get('language') != 'koreana':
                    raise ValueError('STEAM_KOREAN_LANGUAGE_MISMATCH')
                created = utc(epoch(item.get('timestamp_created')))
                if not lower <= created < upper:
                    continue
                author = item.get('author')
                if not isinstance(author, dict):
                    raise ValueError('STEAM_REVIEW_PLAYTIME_CONTAINER_REQUIRED')
                row = review({'reviewId': item.get('recommendationid'), 'text': item.get('review'),
                    'createdAt': instant(created), 'updatedAt': epoch(item.get('timestamp_updated')),
                    'votedUp': item.get('voted_up'), 'playtimeAtReviewMinutes': author.get('playtime_at_review'),
                    'playtimeTotalMinutes': author.get('playtime_forever')}, lower, upper, self.collected_at)
                previous = chosen.get(row['reviewId'])
                if previous and previous != row:
                    if previous['updatedAt'] == row['updatedAt']:
                        raise ValueError('CONFLICTING_REVIEW_REVISION')
                    if utc(previous['updatedAt']) > utc(row['updatedAt']):
                        continue
                chosen[row['reviewId']] = row
                if len(chosen) >= limit:
                    break
            if len(chosen) >= limit or not payload['reviews']:
                break
            next_cursor = payload.get('cursor')
            if not isinstance(next_cursor, str) or not next_cursor or len(next_cursor) > 4096:
                raise ValueError('STEAM_CURSOR_REQUIRED')
            cursor = next_cursor
        return game, list(chosen.values())


def provided(path, lower, upper, per_game_limit, total_limit):
    path = regular(path)
    if path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError('INPUT_JSONL_TOO_LARGE')
    games = {}; collected = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        value = parse(line)
        if not isinstance(value, dict) or set(value) != INPUT_KEYS or value['language'] != 'korean':
            raise ValueError('PROVIDED_REVIEW_FIELDS_OR_LANGUAGE_INVALID')
        appid = app_id(value['appId']); at = utc(value['collectedAt'])
        if at < upper:
            raise ValueError('PROVIDED_COLLECTION_PREDATES_WINDOW_END')
        game = {'appId': appid, 'name': value['gameName'], 'genres': value['genres']}
        if appid not in games:
            if len(games) >= 10:
                raise ValueError('TOO_MANY_PROVIDED_GAMES')
            games[appid] = (game, {})
        elif games[appid][0] != game:
            raise ValueError('CONFLICTING_PROVIDED_GAME_METADATA')
        row = review({key: value[key] for key in ('reviewId', 'text', 'createdAt', 'updatedAt', 'votedUp',
            'playtimeAtReviewMinutes', 'playtimeTotalMinutes')}, lower, upper, at)
        previous = games[appid][1].get(row['reviewId'])
        if previous is not None and previous != row:
            raise ValueError('CONFLICTING_PROVIDED_REVIEW_REVISION')
        games[appid][1][row['reviewId']] = row
        collected[appid] = max(collected.get(appid, at), at)
        if len(games[appid][1]) > per_game_limit or sum(len(item[1]) for item in games.values()) > total_limit:
            raise ValueError('PROVIDED_REVIEW_LIMIT_EXCEEDED')
    if not games:
        raise ValueError('PROVIDED_REVIEWS_EMPTY')
    return [(game, list(records.values()), collected[appid]) for appid, (game, records) in games.items()]


def _values(node, key):
    values = []
    if isinstance(node, dict):
        for name, value in node.items():
            if name == key:
                values.append(value)
            values.extend(_values(value, key))
    return values


def _verify_runtime(code, tools, identity):
    # Legacy core fingerprints exclude the top-level package marker. The public
    # source appendix has an empty marker; the original working tree uses a
    # namespace package. Accept only these two non-executable forms.
    top_init = code / 'ml/__init__.py'
    if (top_init.exists() or top_init.is_symlink()) and file_hash(top_init) != digest(b''):
        raise ValueError('NONEMPTY_TOP_LEVEL_ML_PACKAGE_FORBIDDEN')
    expected = set(_values(identity, 'review_code_sha256'))
    if len(expected) != 1:
        raise ValueError('SAVED_CORE_CODE_IDENTITY_REQUIRED')
    files = [*sorted((code / 'ml/reviews').rglob('*.py')), *sorted((code / 'ml/reviews/labeling').glob('*.json')),
             code / 'ml/reviews/taxonomy.json', code / 'tools/run_review_r3.py']
    if digest(canonical({str(path.relative_to(code)): file_hash(path) for path in files})) not in expected:
        raise ValueError('ORIGINAL_ML_CORE_CODE_CHANGED')
    expected_helpers = {value['review_label_pair_model.py'] for value in _values(identity, 'new_tool_files')
                        if isinstance(value, dict) and 'review_label_pair_model.py' in value}
    helper = tools / 'review_label_pair_model.py'
    if len(expected_helpers) != 1 or file_hash(helper) not in expected_helpers:
        raise ValueError('SAVED_PAIR_HELPER_CODE_CHANGED')
    return helper


def _runtime_common(code):
    """Bind the verified local package before importing; never search ambient ml."""
    for name, relative in (('ml.reviews', 'ml/reviews/__init__.py'), ('ml.reviews.common', 'ml/reviews/common.py')):
        cached = sys.modules.get(name)
        if cached is not None and (not getattr(cached, '__file__', None)
                or Path(cached.__file__).resolve() != code / relative):
            raise ValueError('WRONG_MODEL_CORE_IMPORTED')
    package = sys.modules.get('ml')
    if package is not None:
        if getattr(package, '__file__', None) and Path(package.__file__).resolve() != code / 'ml/__init__.py':
            raise ValueError('WRONG_MODEL_CORE_IMPORTED')
    else:
        spec = importlib.machinery.PathFinder.find_spec('ml', [str(code)])
        if spec is None or list(spec.submodule_search_locations or []) != [str(code / 'ml')]:
            raise ValueError('LOCAL_VERIFIED_ML_PACKAGE_REQUIRED')
        package = importlib.util.module_from_spec(spec); sys.modules['ml'] = package
        if spec.loader is not None:
            spec.loader.exec_module(package)
    package.__path__ = [str(code / 'ml')]
    if 'ml.reviews' in sys.modules:
        sys.modules['ml.reviews'].__path__ = [str(code / 'ml/reviews')]
    from ml.reviews import common
    if Path(common.__file__).resolve() != code / 'ml/reviews/common.py':
        raise ValueError('WRONG_MODEL_CORE_IMPORTED')
    return common


@contextmanager
def training_lock(path):
    path = Path(path)
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise ValueError('TRAINING_LOCK_SYMLINK_REJECTED')
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('TRAINING_ACTIVE_EXPORT_NOT_STARTED') from None
        yield
    finally:
        os.close(fd)


class SavedPair:
    def __init__(self, model_run, pair_tools, device='cuda', allow_synthetic=False, runtime_code=None):
        self.run = Path(model_run).resolve(); tools = Path(pair_tools).resolve()
        config = read(self.run / 'run.json'); root = self.run / 'model'
        if (config.get('schema') not in FAMILIES
                or file_hash(self.run / 'run.json') != read(self.run / 'RUN_SHA256.json').get('run_json_sha256')):
            raise ValueError('SUPPORTED_SEALED_PAIR_RUN_REQUIRED_ORIGINAL_FULL_UNSUPPORTED')
        report = read(member(root, 'report.json')); meta = report.get('dataset', {}); labels = meta.get('labels')
        if (report.get('schema') != FAMILIES[config['schema']] or report.get('run_sha256') != file_hash(self.run / 'run.json')
                or report.get('code_identity') != config.get('code_identity') or report.get('settings') != config.get('settings')
                or report.get('dataset_sha256') != config.get('identities', {}).get('dataset_sha256')
                or report.get('final_test_opened') is not False or report.get('test_used_for_selection') is not False
                or (meta.get('synthetic') is not False and not allow_synthetic)
                or not isinstance(labels, list) or len(labels) != 146 or len(set(labels)) != 146
                or any(not isinstance(label, str) or not re.fullmatch(r'[A-Z_]+\.[A-Z_]+::(?:긍정|부정)', label) for label in labels)
                or meta.get('label_schema_sha256') != digest(canonical(labels))
                or meta.get('label_schema_sha256') != LABEL_SCHEMA_SHA256
                or meta.get('label_to_id_sha256') != digest(canonical({label: i for i, label in enumerate(labels)}))
                or meta.get('taxonomy', {}).get('version') != 'v0.6'):
            raise ValueError('MODEL_REPORT_SCHEMA_OR_LINEAGE_CHANGED')
        threshold = report.get('threshold'); constants = report.get('constants'); settings = report['settings']
        if (type(threshold) not in (int, float) or not math.isfinite(threshold) or not 0 < threshold < 1
                or not isinstance(constants, list) or len(constants) != len(labels)
                or any(value not in (None, 0, 1) for value in constants)
                or type(settings.get('max_tokens')) is not int or not 4 <= settings['max_tokens'] <= 512
                or type(settings.get('overlap')) is not int or not 0 <= settings['overlap'] < settings['max_tokens']):
            raise ValueError('MODEL_INFERENCE_POLICY_REQUIRED')
        # Relocate an immutable source appendix without rewriting the sealed run.
        # The replacement must have exactly the saved core fingerprint; this is
        # a path override, never a code-version or model-identity override.
        code = Path(runtime_code if runtime_code is not None else config['code']).resolve()
        helper = _verify_runtime(code, tools, config['code_identity'])
        descriptions = read(member(root, 'descriptions.json'))
        members = read(root / 'READY.json')['files']
        expected_auxiliary = {name for name in members if name.startswith(('tokenizer/', 'encoder_config/'))}
        actual_auxiliary = {str(path.relative_to(root)) for folder in ('tokenizer', 'encoder_config')
                            for path in (root / folder).rglob('*') if path.is_file()}
        if actual_auxiliary != expected_auxiliary:
            raise ValueError('TOKENIZER_OR_MODEL_CONFIG_FILE_SET_CHANGED')
        for relative in members:
            if relative.startswith(('tokenizer/', 'encoder_config/')):
                member(root, relative)
        member(root, 'tokenizer/tokenizer_config.json'); member(root, 'encoder_config/config.json')
        weights = member(root, 'model.safetensors')
        os.environ['HF_HUB_OFFLINE'] = '1'; os.environ['TRANSFORMERS_OFFLINE'] = '1'
        sys.path.insert(0, str(code))
        common = _runtime_common(code)
        import torch
        from safetensors.torch import load_file
        from transformers import AutoTokenizer
        spec = importlib.util.spec_from_file_location('export_saved_pair_helper', helper)
        pair = importlib.util.module_from_spec(spec); spec.loader.exec_module(pair)
        pair._ordered_indices(descriptions, labels)
        if device not in ('cpu', 'cuda') or device == 'cuda' and not torch.cuda.is_available():
            raise ValueError('REQUESTED_MODEL_DEVICE_UNAVAILABLE')
        tokenizer = AutoTokenizer.from_pretrained(root / 'tokenizer', local_files_only=True, trust_remote_code=False)
        network = pair.PairClassifier(root / 'encoder_config', pretrained=False)
        state = load_file(str(weights), device='cpu')
        if any(not torch.isfinite(value).all().item() for value in state.values()):
            raise ValueError('NONFINITE_MODEL_WEIGHTS')
        network.load_state_dict(state, strict=True); network.to(device); network.eval()
        self.labels, self.threshold = labels, threshold
        self.model = {'id': self.run.name, 'version': file_hash(root / 'READY.json'), 'taxonomyVersion': 'v0.6',
            'labelSchemaSha256': meta['label_schema_sha256'], 'threshold': threshold, 'qualityStatus': 'EXPERIMENTAL'}
        self.network, self.tokenizer, self.pair = network, tokenizer, pair
        self.options = {'device': device, 'max_tokens': settings['max_tokens'], 'overlap': settings['overlap'],
            'batch_size': 4, 'leaf_chunk_size': 1, 'pair_batch_size': 2, 'constants': constants}
        self.descriptions = descriptions

    def predict(self, texts):
        scores = self.pair.score(self.network, self.tokenizer, texts, self.descriptions, self.labels, **self.options)
        if (scores.shape != (len(texts), len(self.labels)) or not __import__('numpy').isfinite(scores).all()
                or (scores < 0).any() or (scores > 1).any()):
            raise ValueError('INVALID_INFERENCE_SCORES')
        return [[label for label, score in zip(self.labels, values) if score >= self.threshold] for values in scores]


def infer(records, predictor, batch_size=4):
    result = []
    for start in range(0, len(records), batch_size):
        batch = records[start:start + batch_size]
        try:
            predictions = predictor.predict([row['text'] for row in batch])
            if (not isinstance(predictions, list) or len(predictions) != len(batch)
                    or any(not isinstance(value, list) or len(value) != len(set(value))
                           or not set(value) <= set(predictor.labels) for value in predictions)):
                raise ValueError('INVALID_INFERENCE_LABELS')
            result.extend({**row, 'status': 'ANALYZED' if labels else 'NO_ASPECT_PREDICTED', 'labels': labels}
                          for row, labels in zip(batch, predictions))
        except (RuntimeError, ValueError):
            result.extend({**row, 'status': 'FAILED', 'labels': []} for row in batch)
    return result


def _publisher():
    spec = importlib.util.spec_from_file_location('review_insights_transfer_validator', Path(__file__).with_name('publish_review_insights.py'))
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def export(predictor, destination, *, app_ids=None, input_jsonl=None, days=30, per_game_limit=100,
           total_limit=500, reader=None, now=None, clock=None):
    clock = clock or (lambda: datetime.now(timezone.utc).replace(microsecond=0))
    if now is None and input_jsonl:
        supplied = regular(input_jsonl)
        if supplied.stat().st_size > 32 * 1024 * 1024:
            raise ValueError('INPUT_JSONL_TOO_LARGE')
        collection_times = [utc(parse(line)['collectedAt']) for line in supplied.read_text(encoding='utf-8').splitlines() if line.strip()]
        if not collection_times:
            raise ValueError('PROVIDED_REVIEWS_EMPTY')
        now = min(collection_times)
    now = now or clock()
    if now.tzinfo is None or now.utcoffset() != timedelta(0):
        raise ValueError('UTC_NOW_REQUIRED')
    if now > clock():
        raise ValueError('SOURCE_WINDOW_END_IN_FUTURE')
    if (days not in (7, 30) or type(per_game_limit) is not int or not 1 <= per_game_limit <= 200
            or type(total_limit) is not int or not 1 <= total_limit <= 500
            or bool(app_ids) == bool(input_jsonl)):
        raise ValueError('SELECT_APP_IDS_OR_INPUT_JSONL_AND_VALID_LIMITS')
    target = Path(destination)
    if target.exists() or target.is_symlink() or any(p.is_symlink() for p in target.parents):
        raise FileExistsError('NEW_PRIVATE_EXPORT_DIRECTORY_REQUIRED')
    target = target.resolve(); scripts = Path(__file__).resolve().parent; possible_repo = scripts.parent
    protected = [scripts]
    git_marker = possible_repo / '.git'
    build_marker = any((possible_repo / marker).is_file() for marker in ('build.gradle', 'pom.xml'))
    if (git_marker.is_file() or (git_marker / 'HEAD').is_file()
            or build_marker and (possible_repo / 'ml/reviews/taxonomy.json').is_file()):
        protected.append(possible_repo)
    if (any(target.is_relative_to(root) or root.is_relative_to(target) for root in protected)
            or getattr(predictor, 'run', None) and target.is_relative_to(predictor.run)):
        raise ValueError('EXPORT_MUST_BE_OUTSIDE_REPOSITORY_AND_MODEL')
    lower, upper = now - timedelta(days=days), now
    if app_ids:
        if len(app_ids) != len(set(app_ids)) or not 1 <= len(app_ids) <= 10:
            raise ValueError('ONE_TO_TEN_DISTINCT_APP_IDS_REQUIRED')
        reader = reader or SteamReader(); batches = []; remaining = total_limit
        for appid in app_ids:
            if remaining == 0:
                raise ValueError('TOTAL_LIMIT_WOULD_SKIP_SELECTED_GAME')
            game, records = reader.collect(app_id(appid), lower, upper, min(per_game_limit, remaining))
            remaining -= len(records); batches.append((game, records, getattr(reader, 'collected_at', None) or now))
        selection = 'RECENT_KOREAN_LIMITED'
    else:
        batches = provided(input_jsonl, lower, upper, per_game_limit, total_limit)
        selection = 'PROVIDED_KOREAN_LIMITED'
    validator = _publisher(); snapshots = []
    for game, records, collected in batches:
        analyzed = infer(records, predictor)
        generated = clock()
        value = {'schema': SCHEMA, 'snapshotId': str(uuid.uuid4()), 'generatedAt': instant(generated),
            'game': game, 'language': 'korean', 'window': {'from': instant(lower), 'to': instant(upper)},
            'source': {'platform': 'STEAM', 'collectedAt': instant(collected), 'selection': selection, 'coverage': 'PARTIAL'},
            'model': predictor.model, 'reviews': analyzed}
        validator.validate_snapshot(value, predictor.labels, expected_label_schema_sha256=predictor.model['labelSchemaSha256'])
        if len((canonical(value) + '\n').encode('utf-8')) > validator.MAX_BYTES:
            raise ValueError('SNAPSHOT_EXCEEDS_TRANSFER_SIZE_LIMIT')
        snapshots.append(value)
    target.mkdir(parents=True, mode=0o700)
    manifest = {'schema': TRANSFER_SCHEMA, 'labelSchema': predictor.labels, 'snapshots': []}
    for value in snapshots:
        name = value['snapshotId'] + '.json'; raw = (canonical(value) + '\n').encode('utf-8'); checksum = digest(raw)
        for filename, payload in ((name, raw), (value['snapshotId'] + '.sha256', (checksum + '\n').encode('ascii'))):
            fd = os.open(target / filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(payload); stream.flush(); os.fsync(stream.fileno())
        manifest['snapshots'].append({'snapshotId': value['snapshotId'], 'appId': value['game']['appId'], 'file': name, 'sha256': checksum})
    fd = os.open(target / 'transfer-manifest.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        stream.write(canonical(manifest) + '\n'); stream.flush(); os.fsync(stream.fileno())
    directory_fd = os.open(target, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)
    counts = {state: sum(row['status'] == state for value in snapshots for row in value['reviews'])
              for state in ('ANALYZED', 'NO_ASPECT_PREDICTED', 'FAILED', 'ABSTAINED')}
    return {'schema': TRANSFER_SCHEMA, 'status': 'EXPORTED_NOT_PUBLISHED', 'games': len(snapshots),
        'reviews': sum(len(value['reviews']) for value in snapshots), 'states': counts,
        'snapshots': [value['snapshotId'] for value in snapshots], 'sourceSelection': selection,
        'modelVersion': predictor.model['version'], 'coverage': 'PARTIAL', 'trainingExecuted': False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--app-ids', nargs='+', type=int); source.add_argument('--input-jsonl')
    parser.add_argument('--model-run', required=True); parser.add_argument('--pair-tools', required=True)
    parser.add_argument('--runtime-code', help='Extracted original ML source root; must match the saved code hash exactly. '
                        'Defaults to the unchanged sealed run.json code path.')
    parser.add_argument('--out', required=True); parser.add_argument('--days', type=int, choices=(7, 30), default=30)
    parser.add_argument('--per-game-limit', type=int, default=100); parser.add_argument('--total-limit', type=int, default=500)
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cuda')
    parser.add_argument('--as-of', help='UTC Z window end; JSONL defaults to its earliest collectedAt, Steam defaults to now')
    parser.add_argument('--training-lock', default='/data/youtopia-private/review-training.lock')
    args = parser.parse_args(argv)
    with training_lock(args.training_lock):
        predictor = SavedPair(args.model_run, args.pair_tools, args.device, runtime_code=args.runtime_code)
        result = export(predictor, args.out, app_ids=args.app_ids, input_jsonl=args.input_jsonl,
                        days=args.days, per_game_limit=args.per_game_limit, total_limit=args.total_limit,
                        now=utc(args.as_of) if args.as_of else None)
    print(canonical(result))


if __name__ == '__main__':
    main()
