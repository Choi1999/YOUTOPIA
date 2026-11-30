"""Download only pinned public data/weight files. No API keys or model execution."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
MANIFEST_SHA256 = '6d68785c2bc547a1e5e4ec21da30b556c7e4525326a8804567979c9b4d994b34'


def emit(value):
    print(json.dumps(value, ensure_ascii=False, sort_keys=True), flush=True)


def hashes(path):
    path = Path(path)
    sha, git = hashlib.sha256(), hashlib.sha1()
    git.update(('blob %s\0' % path.stat().st_size).encode())
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            sha.update(block); git.update(block)
    return sha.hexdigest(), git.hexdigest()


def verify_file(path, spec):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size != spec['size']:
        raise ValueError('MODEL_FILE_SIZE_OR_TYPE_MISMATCH')
    sha, git = hashes(path)
    if ((spec.get('sha256') and sha != spec['sha256'])
            or (spec.get('git_blob_sha1') and git != spec['git_blob_sha1'])):
        raise ValueError('MODEL_FILE_DIGEST_MISMATCH')
    return sha


def load_manifest():
    payload = (HERE / 'review_open_models_manifest.json').read_bytes()
    if hashlib.sha256(payload).hexdigest() != MANIFEST_SHA256:
        raise ValueError('PINNED_DOWNLOAD_MANIFEST_CHANGED')
    result = json.loads(payload)
    if result['schema'] != 'review-open-model-downloads-v1':
        raise ValueError('DOWNLOAD_MANIFEST_SCHEMA_CHANGED')
    for model in result['models'].values():
        if len(model['revision']) != 40 or any(c not in '0123456789abcdef' for c in model['revision']):
            raise ValueError('IMMUTABLE_REVISION_REQUIRED')
        for spec in model['files']:
            if Path(spec['name']).name != spec['name'] or not (spec.get('sha256') or spec.get('git_blob_sha1')):
                raise ValueError('UNSAFE_OR_UNPINNED_FILE')
    return result['models']


def download_file(root, model, spec, opener=urlopen):
    """Atomic completion, bounded stream, exact digest. Partial transfers can resume."""
    root = Path(root); target = root / spec['name']
    if target.exists() or target.is_symlink():
        sha = verify_file(target, spec)
        emit({'stage': 'download', 'file': spec['name'], 'status': 'EXISTING_VERIFIED'})
        return spec['name'], sha
    part = root / (spec['name'] + '.part')
    if part.is_symlink() or (part.exists() and not part.is_file()):
        raise ValueError('UNSAFE_PARTIAL_FILE')
    url = 'https://huggingface.co/%s/resolve/%s/%s' % (model['model_id'], model['revision'], spec['name'])
    for attempt in range(3):
        try:
            offset = part.stat().st_size if part.exists() else 0
            if offset > spec['size']:
                raise ValueError('PARTIAL_FILE_TOO_LARGE')
            if offset == spec['size']:
                sha = verify_file(part, spec)
                os.replace(part, target)
                return spec['name'], sha
            headers = {'User-Agent': 'YOUTOPIA-open-model-validation/1'}
            if offset:
                headers['Range'] = 'bytes=%d-' % offset
            emit({'stage': 'download', 'model': model['model_id'], 'file': spec['name'], 'resume_bytes': offset})
            with opener(Request(url, headers=headers), timeout=60) as response:
                status = getattr(response, 'status', 200)
                if offset and status == 206:
                    if not response.headers.get('Content-Range', '').startswith('bytes %d-' % offset):
                        raise ValueError('INVALID_RESUME_RANGE')
                    mode = 'ab'
                elif status == 200:
                    offset = 0; mode = 'wb'
                else:
                    raise ValueError('UNEXPECTED_DOWNLOAD_STATUS')
                downloaded = offset
                last_progress = time.monotonic()
                with part.open(mode) as stream:
                    os.chmod(part, 0o600)
                    while True:
                        block = response.read(4 * 1024 * 1024)
                        if not block:
                            break
                        downloaded += len(block)
                        if downloaded > spec['size']:
                            raise ValueError('DOWNLOAD_EXCEEDS_PINNED_SIZE')
                        stream.write(block)
                        if time.monotonic() - last_progress >= 30:
                            emit({'stage': 'download_progress', 'file': spec['name'], 'bytes': downloaded, 'total': spec['size']})
                            last_progress = time.monotonic()
                    stream.flush(); os.fsync(stream.fileno())
            sha = verify_file(part, spec)
            os.replace(part, target)
            emit({'stage': 'download', 'file': spec['name'], 'status': 'VERIFIED'})
            return spec['name'], sha
        except ValueError:
            raise
        except (OSError, TimeoutError):
            if attempt == 2:
                raise RuntimeError('PUBLIC_MODEL_DOWNLOAD_FAILED') from None
            time.sleep(2 * (attempt + 1))
    raise RuntimeError('PUBLIC_MODEL_DOWNLOAD_FAILED')


def cache(root, model, download=False):
    root = Path(root).absolute()
    if root.is_symlink() or any(p.is_symlink() for p in root.parents):
        raise ValueError('REGULAR_MODEL_CACHE_REQUIRED')
    if download:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not root.is_dir():
        raise ValueError('MODEL_CACHE_NOT_PREPARED')
    allowed = {x['name'] for x in model['files']} | {'READY.json'}
    if any(p.name not in allowed and not p.name.endswith('.part') for p in root.iterdir()):
        raise ValueError('UNEXPECTED_MODEL_CACHE_FILE')
    ready_path = root / 'READY.json'
    if download and not ready_path.exists():
        missing = sum(x['size'] for x in model['files'] if not (root / x['name']).exists())
        if shutil.disk_usage(root).free < missing + 1024 ** 3:
            raise ValueError('INSUFFICIENT_MODEL_CACHE_SPACE')
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda x: download_file(root, model, x), model['files']))
        # A ready cache contains only complete files; no partial-file guesses.
        if any(p.name.endswith('.part') for p in root.iterdir()):
            raise ValueError('UNEXPECTED_PARTIAL_FILE_REMAINS')
        ready = {'schema': 'review-open-model-cache-v1', 'model_id': model['model_id'],
                 'revision': model['revision'], 'files': dict(sorted(results))}
        with ready_path.open('x', encoding='utf-8') as stream:
            os.chmod(ready_path, 0o600)
            json.dump(ready, stream, sort_keys=True, indent=2); stream.write('\n')
    if ready_path.is_symlink():
        raise ValueError('REGULAR_MODEL_CACHE_RECEIPT_REQUIRED')
    ready = json.loads(ready_path.read_text())
    actual = {x['name']: verify_file(root / x['name'], x) for x in model['files']}
    expected = {'schema': 'review-open-model-cache-v1', 'model_id': model['model_id'],
                'revision': model['revision'], 'files': actual}
    if ready != expected:
        raise ValueError('MODEL_CACHE_RECEIPT_CHANGED')
    emit({'stage': 'cache', 'model': model['model_id'], 'revision': model['revision'],
          'status': 'PASS', 'bytes': sum(x['size'] for x in model['files']), 'path': str(root)})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=('download', 'check'), required=True)
    parser.add_argument('--models', nargs='+', choices=('qwen', 'steamgauge'), default=['qwen', 'steamgauge'])
    parser.add_argument('--root', default='/data/youtopia-private/open-models')
    args = parser.parse_args(argv)
    models = load_manifest()
    for name in args.models:
        model = models[name]
        cache(Path(args.root) / model['cache_directory'], model, args.stage == 'download')
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError) as exc:
        emit({'status': 'ERROR', 'error_code': str(exc)})
        raise SystemExit(1)
