"""Queue a new validated job from an already-collected, locally repaired corpus.

Run on the main server only. No collection, repair, training or model transfer is
performed. Existing failed jobs and their seals remain unchanged.
"""
import argparse
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_db_pipeline as p
import review_sync_gateway as gateway
import review_sync_main as sync
import review_sync_prepare as prepare
import review_sync_store as storage


def require(condition, code):
    if not condition:
        raise ValueError(code)


def source_rows(corpus, manifest):
    # Verify every sealed revision/observation, then select the corpus's current rows.
    for _ in p.iter_corpus_rows(corpus, manifest):
        pass
    rows = {}
    with p.regular(Path(corpus) / 'reviews.jsonl').open(encoding='utf-8') as stream:
        for line in stream:
            row = p.parse(line)
            key = row['appId'], row['reviewId']
            require(key not in rows, 'RETRY_UNIQUE_SOURCE_ROWS_REQUIRED')
            rows[key] = row
    require(0 < len(rows) <= storage.MAX_ROWS
            and len(rows) == manifest['files']['reviews.jsonl']['rows']
            and len(rows) == sum(app['uniqueReviews'] for app in manifest['apps']),
            'RETRY_EXACT_SOURCE_COUNT_REQUIRED')
    return rows


def projection(row):
    return {**{key: row[key] for key in ('appId', 'reviewId', 'revisionSha256', 'textSha256', 'text')},
            'source': {**{key: row[key] for key in ('createdAt', 'updatedAt', 'collectedAt',
                'fetchedAt', 'votedUp', 'playtimeAtReviewMinutes', 'playtimeTotalMinutes', 'language')},
                'observationSha256': p.digest(p.canonical(row))}}


def match_rows(rows, sources, allow_normalized=False):
    require(len(rows) == len(sources), 'RETRY_DATABASE_SOURCE_COUNT_CHANGED')
    seen = set()
    for row in rows:
        key = row['appId'], row['reviewId']
        require(key in sources and key not in seen, 'RETRY_DATABASE_SOURCE_IDENTITIES_CHANGED')
        seen.add(key)
        expected = projection(sources[key])
        actual = {name: row[name] for name in expected}
        if allow_normalized and actual['text'] == expected['text'].replace('\r\n', '\n'):
            actual['text'] = expected['text']
        require(actual == expected, 'RETRY_DATABASE_SOURCE_CONTENT_CHANGED')


def failed_jobs(jobs, manifest, sources, expected, executor=None):
    apps = {app['appId'] for app in manifest['apps']}
    previous = []
    for folder in sorted(jobs.iterdir()):
        if not folder.is_dir() or folder.is_symlink() or not (folder / 'READY.json').is_file():
            continue
        candidate = p.read(folder / 'manifest.json')
        if (candidate.get('modelKey') != expected or set(candidate.get('appIds', [])) != apps
                or not isinstance(candidate.get('window'), dict)
                or p.instant(candidate['window']['from']) != p.instant(manifest['publicationSince'])
                or p.instant(candidate['window']['to']) != p.instant(manifest['asOf'])):
            continue
        packet = storage.pack_folder(folder, 'JOB')  # Seal check deliberately permits the old body fault.
        rows = [p.parse(line) for line in p.regular(folder / 'inputs.jsonl').read_text().splitlines()]
        match_rows(rows, sources, allow_normalized=True)
        try:
            sync.worker.validate_job(folder)
        except ValueError as error:
            require(str(error) in ('UNCHANGED_COMPLETE_JOB_ROWS_REQUIRED',
                                  'SOURCE_REVIEW_REVISION_DIGEST_CHANGED'),
                    'RETRY_RECOGNIZED_FAILED_JOB_REQUIRED')
        else:
            raise ValueError('RETRY_VALIDATED_JOB_ALREADY_EXISTS_USE_WATCH')
        saved = p._job_db(packet['jobId'], executor)
        require(saved is not None and saved['state'] == 'READY' and saved['modelKey'] == expected
                and saved['manifest'] == candidate
                and saved['inputSha256'] == candidate['files']['inputs.jsonl']['sha256'],
                'RETRY_REGISTERED_FROZEN_JOB_REQUIRED')
        match_rows(saved['rows'], sources)  # Repair must already have restored every original body.
        previous.append({'jobId': packet['jobId'], 'manifestSha256': p.file_hash(folder / 'manifest.json'),
                         'inputSha256': saved['inputSha256']})
    require(previous, 'RETRY_MATCHING_FAILED_JOB_REQUIRED')
    return previous


@contextmanager
def retry_lock(jobs):
    descriptor = os.open(jobs / '.retry.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('RETRY_ALREADY_RUNNING') from None
        yield
    finally:
        os.close(descriptor)


def retry(config, corpus, jobs, output, executor=None, remote=None):
    jobs = prepare.state_directory(jobs)
    output = Path(output).absolute()
    require(output.parent == jobs and not output.exists() and not output.is_symlink()
            and '..' not in Path(output).parts, 'RETRY_NEW_DIRECT_JOB_DIRECTORY_REQUIRED')
    manifest, checksum = p.corpus(corpus)
    require(manifest['publicationSince'] is not None, 'RETRY_BOUNDED_SOURCE_WINDOW_REQUIRED')
    sources = source_rows(corpus, manifest)
    expected = storage.model_key(config['expectedModelKey'])
    remote = remote or sync.RemoteStore(config)
    spec = sync.selected_model(remote, expected)
    with retry_lock(jobs):
        previous = failed_jobs(jobs, manifest, sources, expected, executor)
        stage = p.new_directory(jobs / ('.retry-staging-' + uuid.uuid4().hex))
        job = stage / 'job'
        apps = sorted(app['appId'] for app in manifest['apps'])
        exported = p.export_job(apps, manifest['publicationSince'], manifest['asOf'], spec, job, True, executor)
        prepared, rows = sync.worker.validate_job(job)
        require(prepared['modelKey'] == expected and exported['reviews'] == len(sources),
                'RETRY_EXACT_SELECTED_SOURCE_JOB_REQUIRED')
        match_rows(rows, sources)
        saved = p._job_db(exported['jobId'], executor)
        require(saved is not None and saved['state'] == 'READY' and saved['manifest'] == prepared
                and saved['inputSha256'] == prepared['files']['inputs.jsonl']['sha256'],
                'RETRY_NEW_DATABASE_SEAL_CHANGED')
        match_rows(saved['rows'], sources)
        require(p.corpus(corpus)[1] == checksum, 'RETRY_SOURCE_CHANGED_DURING_EXPORT')
        receipt = {'schema': 'youtopia.review-sync.retry.v1', 'status': 'VALIDATED_MAIN_JOB_READY',
            'jobId': exported['jobId'], 'previousJobs': previous, 'modelKey': expected,
            'sourceManifestSha256': checksum, 'reviews': len(rows), 'appIds': apps,
            'window': prepared['window'], 'modelTransferred': False, 'trainingExecuted': False,
            'apiRequests': 0, 'sourceRecollected': False, 'modelInferenceExecuted': False}
        p.write_new(job / 'retry-receipt.json', p.canonical(receipt) + '\n')
        os.rename(job, output)  # A watcher can see READY only after all private checks pass.
        stage.rmdir()
        sent = sync.send_job(remote, expected, output)
        result = {**receipt, 'status': 'REPAIRED_SOURCE_JOB_QUEUED_FOR_GPU',
                  'gpuReceipt': sent['gpuReceipt']}
        p.write_new(output / 'retry-sent.json', p.canonical(result) + '\n')
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    parser.add_argument('--corpus', required=True)
    parser.add_argument('--jobs', required=True)
    parser.add_argument('--out', required=True)
    args = parser.parse_args(argv)
    try:
        print(p.canonical(retry(sync.read_config(args.config), args.corpus, args.jobs, args.out)), flush=True)
        return 0
    except Exception as error:
        print(p.canonical({'status': 'ERROR', 'errorCode': gateway.safe_code(error)}), flush=True)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
