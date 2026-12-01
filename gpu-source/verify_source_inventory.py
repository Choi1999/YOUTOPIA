#!/usr/bin/env python3
"""Verify public source preservation without importing ML code or accessing data."""
from pathlib import Path, PurePosixPath
import argparse
import hashlib
import json

ROOT = Path(__file__).resolve().parent
SNAPSHOT = ROOT / 'YOUTOPIA_Review_Experiments_20261201'
MANIFEST = ROOT / 'SUBMISSION_MANIFEST.json'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def safe_path(base, relative):
    pure = PurePosixPath(relative)
    if pure.is_absolute() or '..' in pure.parts or not pure.parts:
        raise ValueError('INVALID_SOURCE_PATH')
    path = base.joinpath(*pure.parts)
    if path.is_symlink() or any(p.is_symlink() for p in path.parents):
        raise ValueError('SYMLINK_SOURCE_NOT_ALLOWED')
    return path


def frozen_files():
    inventory = json.loads((SNAPSHOT / 'SOURCE_INVENTORY.json').read_text())
    checked = 0
    for relative, facts in inventory['files'].items():
        path = safe_path(SNAPSHOT, relative)
        if not path.is_file() or sha(path) != facts['sha256'] or path.stat().st_size != facts['bytes']:
            raise ValueError('PRESERVED_SOURCE_CHANGED: ' + relative)
        checked += 1
    for archive in inventory['archives']:
        for old_path, mapping in archive['included_mappings'].items():
            path = safe_path(SNAPSHOT, mapping['path'])
            if not path.is_file() or sha(path) != mapping['sha256']:
                raise ValueError('ORIGINAL_ARCHIVE_SOURCE_CHANGED: ' + old_path)
    canonical = ROOT / 'canonical-reference-v1.3.2'
    source = json.loads((canonical / 'SOURCE.json').read_text())
    pairs = {'taxonomy.json': 'taxonomy_file_sha256', source['guidelines_file']: 'guidelines_file_sha256',
             source['scope_policy_file']: 'scope_policy_sha256', source['training_role_policy_file']: 'training_role_policy_sha256'}
    for relative, key in pairs.items():
        if sha(safe_path(canonical, relative)) != source[key]:
            raise ValueError('CANONICAL_CRITERION_CHANGED: ' + relative)
    return checked


def source_files():
    result = {}
    for path in sorted(ROOT.rglob('*')):
        if path.is_symlink():
            raise ValueError('SYMLINK_SOURCE_NOT_ALLOWED')
        if not path.is_file() or path == MANIFEST:
            continue
        rel = path.relative_to(ROOT)
        if '__pycache__' in rel.parts or path.suffix in ('.pyc', '.pyo'):
            continue
        if path.is_symlink() or any(p.is_symlink() for p in path.parents):
            raise ValueError('SYMLINK_SOURCE_NOT_ALLOWED')
        if 'private_inputs' in rel.parts or path.suffix in ('.jsonl', '.safetensors', '.onnx', '.bin', '.pt', '.pth', '.zip', '.tar', '.env'):
            raise ValueError('RUNTIME_ASSET_IN_PUBLIC_SOURCE: ' + str(rel))
        result[rel.as_posix()] = {'sha256': sha(path), 'bytes': path.stat().st_size}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write-manifest', action='store_true', help='Seal local public files after verifying original code hashes; does not change runtime inputs')
    args = parser.parse_args()
    count = frozen_files()
    actual = source_files()
    if args.write_manifest:
        MANIFEST.write_text(json.dumps({'schema': 'youtopia.public-gpu-source-manifest.v1',
            'date_kst': '2026-12-01', 'files': actual}, ensure_ascii=False, indent=2) + '\n')
    else:
        saved = json.loads(MANIFEST.read_text())
        if saved.get('files') != actual:
            raise ValueError('PUBLIC_SOURCE_MANIFEST_MISMATCH')
    print(json.dumps({'status': 'PASS', 'public_files': len(actual), 'preserved_files': count,
        'model_loaded': False, 'raw_data_read': False, 'api_requests': 0, 'training_executed': False}))


if __name__ == '__main__':
    main()
