"""Validate a private review artifact, then atomically publish its immutable snapshots.

No network, database, model, credential, or training-data access is performed.
Only current.json is replaceable. Existing snapshots and checksum files are not.
Current is ordered per game by observation window.to, then source.collectedAt
for the same window/model/source policy. generatedAt never establishes freshness.
Same-window model changes or conflicting equal-rank contents require an explicit
version decision; this tool provides no implicit model upgrade or rollback flag.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
import uuid


SNAPSHOT_SCHEMA = 'youtopia.review-insights.snapshot.v1'
TRANSFER_SCHEMA = 'youtopia.review-insights.transfer.v1'
INDEX_SCHEMA = 'youtopia.review-insights.index.v1'
MAX_BYTES = 32 * 1024 * 1024
MAX_REVIEWS = 500
MAX_SNAPSHOTS = 20
MAX_INDEX_GAMES = 1000
LABEL_SCHEMA_SHA256 = 'fd57280d3da50cb5c4c1ea4b8ff1e8308db7f404311696ba58cbd4d9ce3f562c'
ORDERING_POLICY = 'observation-cutoff-then-same-window-source-collection-v1'
SCRIPT_DIRECTORY = Path(__file__).resolve().parent
REPOSITORY = next((parent for parent in (SCRIPT_DIRECTORY, *SCRIPT_DIRECTORY.parents)
    if (parent / '.git').is_file() or (parent / '.git/HEAD').is_file() or (any((parent / marker).is_file()
        for marker in ('build.gradle', 'pom.xml'))
        and (parent / 'ml/reviews/taxonomy.json').is_file())), None)
DEFAULT_TAXONOMY = REPOSITORY / 'ml/reviews/taxonomy.json' if REPOSITORY is not None else None


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode('utf-8')).hexdigest()


def _error(code):
    raise ValueError(code)


def _object(value, keys, code):
    if not isinstance(value, dict) or set(value) != set(keys):
        _error(code)


def _string(value, minimum, maximum, code):
    if (not isinstance(value, str) or not minimum <= len(value) <= maximum or not value.strip()
            or any(0xD800 <= ord(char) <= 0xDFFF for char in value)):
        _error(code)
    return value


def _hash(value, code='INVALID_SHA256'):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value):
        _error(code)
    return value


def _uuid(value):
    if not isinstance(value, str):
        _error('INVALID_SNAPSHOT_UUID')
    try:
        valid = str(uuid.UUID(value)) == value
    except ValueError:
        valid = False
    if not valid:
        _error('INVALID_SNAPSHOT_UUID')
    return value


def _app(value):
    if type(value) is not int or not 1 <= value <= 4294967295:
        _error('INVALID_STEAM_APP_ID')
    return value


def _instant(value):
    if not isinstance(value, str) or len(value) > 40 or not re.fullmatch(
            r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)', value):
        _error('UTC_ISO_INSTANT_REQUIRED')
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        _error('UTC_ISO_INSTANT_REQUIRED')
    if parsed.utcoffset() != timedelta(0):
        _error('UTC_ISO_INSTANT_REQUIRED')
    return parsed


def _optional_minutes(value):
    if value is not None and (type(value) is not int or not 0 <= value <= 9223372036854775807):
        _error('INVALID_PLAYTIME_MINUTES')


def _labels(values, allowed):
    if (not isinstance(values, list) or len(values) > 146 or any(not isinstance(x, str) for x in values)
            or len(values) != len(set(values)) or not set(values) <= allowed):
        _error('INVALID_MODEL_LABELS')


def validate_label_schema(labels):
    if (not isinstance(labels, (list, tuple)) or len(labels) != 146
            or any(not isinstance(x, str) or not re.fullmatch(r'[A-Z_]+\.[A-Z_]+::(?:긍정|부정)', x) for x in labels)
            or len(set(labels)) != 146):
        _error('EXACT_146_OUTPUT_SCHEMA_REQUIRED')
    leaves = {label.split('::')[0] for label in labels}
    if len(leaves) != 73 or any({leaf + '::긍정', leaf + '::부정'} - set(labels) for leaf in leaves):
        _error('INDEPENDENT_BOTH_POLARITIES_REQUIRED')
    if digest(canonical(list(labels))) != LABEL_SCHEMA_SHA256:
        _error('FROZEN_LABEL_SCHEMA_ORDER_REQUIRED')
    return list(labels)


def validate_snapshot(value, allowed_labels, expected_label_schema_sha256=None):
    labels = validate_label_schema(allowed_labels)
    schema_hash = expected_label_schema_sha256 or digest(canonical(labels))
    _hash(schema_hash)
    if schema_hash != LABEL_SCHEMA_SHA256:
        _error('FROZEN_LABEL_SCHEMA_HASH_REQUIRED')
    _object(value, {'schema', 'snapshotId', 'generatedAt', 'game', 'language', 'window', 'source', 'model', 'reviews'},
            'INVALID_SNAPSHOT_FIELDS')
    if value['schema'] != SNAPSHOT_SCHEMA or value['language'] != 'korean':
        _error('INVALID_SNAPSHOT_SCHEMA_OR_LANGUAGE')
    _uuid(value['snapshotId']); generated = _instant(value['generatedAt'])
    _object(value['game'], {'appId', 'name', 'genres'}, 'INVALID_GAME_FIELDS')
    _app(value['game']['appId']); _string(value['game']['name'], 1, 240, 'INVALID_GAME_NAME')
    genres = value['game']['genres']
    if not isinstance(genres, list) or len(genres) > 32:
        _error('INVALID_GENRES')
    genre_ids = set()
    for genre in genres:
        _object(genre, {'id', 'name'}, 'INVALID_GENRE_FIELDS')
        genre_id = _string(genre['id'], 1, 64, 'INVALID_GENRE_ID')
        _string(genre['name'], 1, 120, 'INVALID_GENRE_NAME')
        if genre_id in genre_ids:
            _error('DUPLICATE_GENRE_ID')
        genre_ids.add(genre_id)
    _object(value['window'], {'from', 'to'}, 'INVALID_WINDOW_FIELDS')
    start, end = map(_instant, (value['window']['from'], value['window']['to']))
    if not start < end or end - start > timedelta(days=366):
        _error('INVALID_SNAPSHOT_WINDOW')
    _object(value['source'], {'platform', 'collectedAt', 'selection', 'coverage'}, 'INVALID_SOURCE_FIELDS')
    if (value['source']['platform'] != 'STEAM'
            or value['source']['selection'] not in ('RECENT_KOREAN_LIMITED', 'PROVIDED_KOREAN_LIMITED')
            or value['source']['coverage'] != 'PARTIAL'):
        _error('INVALID_STEAM_SOURCE_POLICY')
    collected = _instant(value['source']['collectedAt'])
    if not end <= collected <= generated:
        _error('SNAPSHOT_COLLECTION_TIME_ORDER')
    model = value['model']
    _object(model, {'id', 'version', 'taxonomyVersion', 'labelSchemaSha256', 'threshold', 'qualityStatus'}, 'INVALID_MODEL_FIELDS')
    _string(model['id'], 1, 160, 'INVALID_MODEL_ID')
    if not re.fullmatch(r'[A-Za-z0-9._:-]{1,160}', model['id']):
        _error('INVALID_MODEL_ID')
    _hash(model['version'])
    if (model['taxonomyVersion'] != 'v0.6' or model['qualityStatus'] != 'EXPERIMENTAL'
            or model['labelSchemaSha256'] != schema_hash or type(model['threshold']) not in (int, float)
            or not math.isfinite(model['threshold']) or not 0 < model['threshold'] < 1):
        _error('INVALID_MODEL_SCHEMA_OR_THRESHOLD')
    reviews = value['reviews']
    if not isinstance(reviews, list) or len(reviews) > MAX_REVIEWS:
        _error('INVALID_REVIEW_COUNT')
    seen = set()
    for review in reviews:
        _object(review, {'reviewId', 'text', 'textSha256', 'createdAt', 'updatedAt', 'votedUp',
                        'playtimeAtReviewMinutes', 'playtimeTotalMinutes', 'status', 'labels'}, 'INVALID_REVIEW_FIELDS')
        rid = review['reviewId']
        if not isinstance(rid, str) or not re.fullmatch(r'[0-9]{1,20}', rid) or rid in seen:
            _error('INVALID_OR_DUPLICATE_REVIEW_ID')
        seen.add(rid)
        text = _string(review['text'], 1, 50000, 'INVALID_REVIEW_TEXT')
        if digest(text) != review['textSha256']:
            _error('REVIEW_TEXT_SHA256_MISMATCH')
        created, updated = map(_instant, (review['createdAt'], review['updatedAt']))
        if not start <= created < end or not created <= updated <= collected:
            _error('REVIEW_OUTSIDE_WINDOW_OR_REVISION_TIME_ORDER')
        if type(review['votedUp']) is not bool:
            _error('STEAM_RECOMMENDATION_BOOLEAN_REQUIRED')
        _optional_minutes(review['playtimeAtReviewMinutes']); _optional_minutes(review['playtimeTotalMinutes'])
        _labels(review['labels'], set(labels)); status = review['status']
        if status not in ('ANALYZED', 'NO_ASPECT_PREDICTED', 'FAILED', 'ABSTAINED'):
            _error('INVALID_REVIEW_ANALYSIS_STATUS')
        if (status == 'ANALYZED') != bool(review['labels']):
            _error('REVIEW_STATUS_LABEL_CONFLICT')
    return value


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            _error('DUPLICATE_JSON_FIELD')
        result[key] = value
    return result


def _parse(raw):
    def reject(_):
        _error('NONFINITE_JSON')
    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=_pairs, parse_constant=reject)
    except (UnicodeError, json.JSONDecodeError):
        _error('INVALID_UTF8_JSON')


def _no_symlinks(path):
    path = Path(path).absolute()
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        _error('SYMLINK_PATH_FORBIDDEN')
    return path


def _read_file(path, max_bytes=MAX_BYTES):
    path = _no_symlinks(path)
    if not path.is_file() or path.stat().st_size > max_bytes:
        _error('BOUNDED_REGULAR_FILE_REQUIRED')
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    with os.fdopen(fd, 'rb') as stream:
        raw = stream.read(max_bytes + 1)
    if len(raw) > max_bytes:
        _error('INPUT_SIZE_LIMIT')
    return raw


def taxonomy_labels(taxonomy=None):
    path = taxonomy or DEFAULT_TAXONOMY
    if path is None:
        _error('EXPLICIT_TAXONOMY_REQUIRED_FOR_FLAT_INSTALL')
    tax = _parse(_read_file(path))
    if not isinstance(tax, dict) or tax.get('version', tax.get('taxonomy_version')) not in ('v0.6', '0.6'):
        _error('TAXONOMY_V06_REQUIRED')
    try:
        labels = [leaf['leaf_id'] + '::' + polarity for category in tax['categories']
                  for leaf in category['subaspects'] for polarity in ('긍정', '부정')]
    except (KeyError, TypeError):
        _error('INVALID_TAXONOMY')
    return validate_label_schema(labels)


def _private(path, other=None):
    path = _no_symlinks(path).resolve()
    protected = REPOSITORY if REPOSITORY is not None else SCRIPT_DIRECTORY
    if path.is_relative_to(protected) or protected.is_relative_to(path):
        _error('PRIVATE_DIRECTORY_OUTSIDE_REPOSITORY_REQUIRED')
    if other is not None and (path.is_relative_to(other) or other.is_relative_to(path)):
        _error('SOURCE_DESTINATION_OVERLAP')
    return path


def load_artifact(source, taxonomy=None):
    source = _private(source)
    if not source.is_dir():
        _error('SOURCE_DIRECTORY_REQUIRED')
    manifest = _parse(_read_file(source / 'transfer-manifest.json', 1024 * 1024))
    _object(manifest, {'schema', 'labelSchema', 'snapshots'}, 'INVALID_TRANSFER_MANIFEST_FIELDS')
    if manifest['schema'] != TRANSFER_SCHEMA:
        _error('INVALID_TRANSFER_MANIFEST_SCHEMA')
    labels = validate_label_schema(manifest['labelSchema'])
    if set(labels) != set(taxonomy_labels(taxonomy)):
        _error('MODEL_TAXONOMY_LABEL_SET_MISMATCH')
    entries = manifest['snapshots']
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_SNAPSHOTS:
        _error('INVALID_TRANSFER_SNAPSHOT_COUNT')
    schema_hash = digest(canonical(labels)); expected = {'transfer-manifest.json'}
    snapshots = []; seen_ids = set(); seen_apps = set()
    for entry in entries:
        _object(entry, {'snapshotId', 'appId', 'file', 'sha256'}, 'INVALID_TRANSFER_ENTRY')
        sid = _uuid(entry['snapshotId']); app = _app(entry['appId']); checksum = _hash(entry['sha256'])
        name = sid + '.json'
        if entry['file'] != name or sid in seen_ids or app in seen_apps:
            _error('DUPLICATE_OR_UNSAFE_TRANSFER_ENTRY')
        seen_ids.add(sid); seen_apps.add(app); expected.update((name, sid + '.sha256'))
        raw = _read_file(source / name)
        try:
            checksum_file = _read_file(source / (sid + '.sha256'), 65).decode('ascii').strip()
        except UnicodeError:
            _error('INVALID_CHECKSUM_FILE')
        if checksum_file != checksum or digest(raw) != checksum:
            _error('SNAPSHOT_SHA256_MISMATCH')
        value = validate_snapshot(_parse(raw), labels, schema_hash)
        if value['snapshotId'] != sid or value['game']['appId'] != app:
            _error('SNAPSHOT_FILENAME_OR_APP_ID_MISMATCH')
        snapshots.append((name, raw, value, checksum))
    if {path.name for path in source.iterdir()} != expected or any(not path.is_file() for path in source.iterdir()):
        _error('TRANSFER_ARTIFACT_FILE_SET_CHANGED')
    return snapshots


def _fsync_directory(path):
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _new_file(path, raw):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())
    except Exception:
        # A failed immutable file is never silently replaced on a subsequent run.
        raise


def _validate_index(value, directory, allowed):
    _object(value, {'schema', 'games'}, 'INVALID_CURRENT_INDEX_FIELDS')
    if value['schema'] != INDEX_SCHEMA or not isinstance(value['games'], dict) or len(value['games']) > MAX_INDEX_GAMES:
        _error('INVALID_CURRENT_INDEX')
    for key, sid in value['games'].items():
        if not isinstance(key, str) or not re.fullmatch(r'[1-9][0-9]{0,9}', key):
            _error('INVALID_INDEX_APP_ID')
        app = _app(int(key)); _uuid(sid)
        raw = _read_file(directory / (sid + '.json'))
        try:
            checksum = _read_file(directory / (sid + '.sha256'), 65).decode('ascii').strip()
        except UnicodeError:
            _error('INVALID_CHECKSUM_FILE')
        _hash(checksum)
        if digest(raw) != checksum:
            _error('CURRENT_SNAPSHOT_SHA256_MISMATCH')
        snapshot = _parse(raw)
        validate_snapshot(snapshot, allowed, LABEL_SCHEMA_SHA256)
        if snapshot['snapshotId'] != sid or snapshot['game']['appId'] != app:
            _error('CURRENT_INDEX_SNAPSHOT_IDENTITY_CHANGED')
    return value


def _promotion(current, incoming):
    """Return a per-game decision without changing either immutable snapshot.

    A newly generated file is not newer evidence. Older observations are kept as
    history; equal observation cutoffs require the same window and model. Only a
    later source collection breaks an otherwise comparable tie. Equal source
    times with different payloads are ambiguous, never decided by UUID/time of
    inference. Fail before writing any member of the incoming batch.
    """
    if current['snapshotId'] == incoming['snapshotId']:
        return 'CURRENT'
    current_end, incoming_end = (_instant(value['window']['to']) for value in (current, incoming))
    if incoming_end < current_end:
        return 'STALE'
    if incoming_end > current_end:
        return 'PROMOTE'
    if _instant(current['window']['from']) != _instant(incoming['window']['from']):
        _error('SAME_CUTOFF_WINDOW_CONFLICT_EXPLICIT_VERSION_DECISION_REQUIRED')
    if current['model'] != incoming['model']:
        _error('SAME_WINDOW_MODEL_CONFLICT_EXPLICIT_VERSION_DECISION_REQUIRED')
    if any(current['source'][key] != incoming['source'][key] for key in ('platform', 'selection', 'coverage')):
        _error('SAME_WINDOW_SOURCE_POLICY_CONFLICT')
    current_collected, incoming_collected = (_instant(value['source']['collectedAt']) for value in (current, incoming))
    if incoming_collected < current_collected:
        return 'STALE'
    if incoming_collected > current_collected:
        return 'PROMOTE'
    ignored = {'snapshotId', 'generatedAt'}
    if ({key: value for key, value in current.items() if key not in ignored}
            == {key: value for key, value in incoming.items() if key not in ignored}):
        return 'EQUIVALENT'
    _error('SAME_OBSERVATION_CONTENT_CONFLICT_EXPLICIT_VERSION_DECISION_REQUIRED')


@contextmanager
def _lock(directory):
    lock_path = directory / '.publish.lock'; _no_symlinks(lock_path)
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            _error('ANOTHER_PUBLISH_IS_ACTIVE')
        yield
    finally:
        os.close(fd)


def publish(source, destination, taxonomy=None):
    source = _private(source); destination = _private(destination, source)
    snapshots = load_artifact(source, taxonomy); allowed = taxonomy_labels(taxonomy)
    # Validate the complete incoming set before creating publication files.
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not destination.is_dir():
        _error('DESTINATION_DIRECTORY_REQUIRED')
    with _lock(destination):
        current = destination / 'current.json'
        _no_symlinks(current)
        index = _validate_index(_parse(_read_file(current, 1024 * 1024)), destination, allowed) if current.exists() else {
            'schema': INDEX_SCHEMA, 'games': {}}
        old_raw = _read_file(current, 1024 * 1024) if current.exists() else None
        next_index = {'schema': INDEX_SCHEMA, 'games': dict(index['games'])}; created = 0; reused = 0
        decisions = {'PROMOTE': 0, 'STALE': 0, 'EQUIVALENT': 0, 'CURRENT': 0}
        # Preflight every immutable collision before writing any new member.
        for name, raw, value, checksum in snapshots:
            target = destination / name; sidecar = destination / (value['snapshotId'] + '.sha256')
            if target.exists() or target.is_symlink():
                if _read_file(target) != raw:
                    _error('IMMUTABLE_SNAPSHOT_COLLISION')
            if sidecar.exists() or sidecar.is_symlink():
                if _read_file(sidecar, 65).decode('ascii').strip() != checksum:
                    _error('IMMUTABLE_CHECKSUM_COLLISION')
            app = str(value['game']['appId']); current_id = index['games'].get(app)
            decision = (_promotion(_parse(_read_file(destination / (current_id + '.json'))), value)
                        if current_id is not None else 'PROMOTE')
            decisions[decision] += 1
            if decision == 'PROMOTE':
                next_index['games'][app] = value['snapshotId']
        if len(next_index['games']) > MAX_INDEX_GAMES:
            _error('CURRENT_INDEX_GAME_LIMIT')
        for name, raw, value, checksum in snapshots:
            target = destination / name; sidecar = destination / (value['snapshotId'] + '.sha256')
            if not target.exists():
                _new_file(target, raw); created += 1
            else:
                reused += 1
            if not sidecar.exists():
                _new_file(sidecar, (checksum + '\n').encode('ascii'))
        _fsync_directory(destination)
        encoded = (canonical(next_index) + '\n').encode('utf-8')
        outcome = {'publishedSnapshots': created, 'reusedSnapshots': reused,
            'gamesInIndex': len(next_index['games']), 'indexSha256': digest(encoded),
            'orderingPolicy': ORDERING_POLICY, 'promotedSnapshots': decisions['PROMOTE'],
            'staleSnapshots': decisions['STALE'], 'equivalentSnapshots': decisions['EQUIVALENT']}
        if old_raw == encoded:
            return {'status': 'ARCHIVED' if created else 'UNCHANGED', **outcome}
        fd, temporary = tempfile.mkstemp(prefix='.current-', suffix='.tmp', dir=destination)
        temp_path = Path(temporary)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(encoded); stream.flush(); os.fsync(stream.fileno())
            os.replace(temp_path, current)
            try:
                _fsync_directory(destination)
            except OSError:
                # Rename is the publication commit. Reporting a generic failure here
                # would falsely imply that the previous pointer still owns the name.
                return {'status': 'PUBLISHED_DURABILITY_UNCONFIRMED', **outcome,
                    'message': 'The new index is visible; directory durability could not be confirmed. Do not assume rollback.'}
        finally:
            if temp_path.exists():
                temp_path.unlink()
        return {'status': 'PUBLISHED', **outcome}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True); parser.add_argument('--destination', required=True)
    parser.add_argument('--taxonomy')
    args = parser.parse_args(argv)
    print(canonical(publish(args.source, args.destination, args.taxonomy)))


if __name__ == '__main__':
    main()
