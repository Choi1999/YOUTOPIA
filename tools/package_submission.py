#!/usr/bin/env python3
"""Package a committed source submission. No build, model, API or deployment runs."""
from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import tarfile
import tempfile
import zipfile

sys.dont_write_bytecode = True
import demo_release as frozen

SCHEMA = 'youtopia.source-submission.v1'
PAYLOADS = ('source.zip', 'presentation.zip')
MANIFEST = 'source-manifest.json'
SUMS = 'SHA256SUMS'
MAX_BYTES = 512 * 1024 * 1024
MAX_FILE_BYTES = 64 * 1024 * 1024
BLOCKED_PARTS = frozenset({'.git', '.gradle', '.venv', 'venv', '__pycache__',
    'node_modules', 'build', 'dist', 'private', 'backups', 'raw', 'raw_outputs',
    'checkpoints', 'weights', 'secrets'})
BLOCKED_SUFFIXES = frozenset({'.jsonl', '.pt', '.pth', '.onnx', '.safetensors',
    '.ckpt', '.pkl', '.pickle', '.joblib', '.bin', '.sqlite', '.sqlite3', '.db',
    '.dump', '.zip', '.tar', '.tgz', '.gz', '.pem', '.key', '.pyc', '.pyo', '.log'})
SECRET_SHAPES = re.compile(
    rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|'
    rb'sk-(?:proj-)?[A-Za-z0-9_-]{40,}|'
    rb'AIza[A-Za-z0-9_-]{30,}|(?:ghp_|github_pat_)[A-Za-z0-9_]{30,}')


def require(value, code):
    frozen.require(value, code)


def clean_head(repository):
    require(not frozen.git(repository, 'status', '--porcelain', '--untracked-files=all').strip(),
            'CLEAN_COMMITTED_SOURCE_REQUIRED')
    head = frozen.git(repository, 'rev-parse', 'HEAD').decode().strip()
    require(frozen.COMMIT.fullmatch(head), 'UNSUPPORTED_GIT_OBJECT_FORMAT')
    return head


def public_source(name, raw):
    """Reject known runtime/private formats; this is not a semantic data audit."""
    frozen.relative(name)
    path = PurePosixPath(name)
    require(not set(path.parts) & BLOCKED_PARTS, 'PRIVATE_OR_GENERATED_PATH_REJECTED')
    require(path.suffix.lower() not in BLOCKED_SUFFIXES, 'RUNTIME_OR_DATA_FORMAT_REJECTED')
    require(path.suffix.lower() != '.jar' or name == 'gradle/wrapper/gradle-wrapper.jar',
            'BINARY_ARTIFACT_REJECTED')
    require(not (path.name == '.env' or path.name.endswith('.env')
            or path.name.startswith('.env.') and path.name != '.env.example'), 'ENVIRONMENT_FILE_REJECTED')
    require(path.suffix.lower() not in ('.csv', '.tsv') or name.startswith('docs/submission/'),
            'DATA_TABLE_OUTSIDE_PRESENTATION_REJECTED')
    require(path.suffix.lower() != '.sql' or name.startswith('src/test/fixtures/'),
            'NON_FIXTURE_SQL_REJECTED')
    require(len(raw) <= MAX_FILE_BYTES, 'SOURCE_FILE_SIZE_LIMIT')
    require(not SECRET_SHAPES.search(raw), 'SECRET_SHAPE_REJECTED')


def source_snapshot(repository, destination):
    head = clean_head(repository)
    tree = frozen.git(repository, 'rev-parse', head + '^{tree}').decode().strip()
    raw_archive = frozen.git(repository, 'archive', '--format=tar', head)
    require(len(raw_archive) <= MAX_BYTES, 'SOURCE_ARCHIVE_SIZE_LIMIT')
    modes = {}
    with tarfile.open(fileobj=io.BytesIO(raw_archive), mode='r:') as archive:
        for member in archive:
            if member.isdir():
                frozen.relative(member.name.rstrip('/'))
                continue
            name = frozen.relative(member.name)
            require(member.isfile() and name not in modes, 'INVALID_GIT_ARCHIVE_MEMBER')
            require(member.size <= MAX_FILE_BYTES, 'SOURCE_FILE_SIZE_LIMIT')
            raw = archive.extractfile(member).read()
            public_source(name, raw)
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
            modes[name] = 0o755 if member.mode & 0o111 else 0o644
    # Reuse the existing archive/attributes/file-set validator. It also rejects
    # export-ignore omissions, links, submodules and unversioned Git filters.
    verified_head, files = frozen.source_from_git(destination, repository)
    require(verified_head == head and clean_head(repository) == head, 'SOURCE_CHANGED_DURING_PACKAGE')
    return head, tree, frozen.digest(frozen.git(repository, 'ls-tree', '-r', '-z', head)), {
        name: {'sha256': value, 'bytes': (destination / name).stat().st_size, 'mode': modes[name]}
        for name, value in sorted(files.items())}


def write_zip(path, source, inventory, prefix):
    with zipfile.ZipFile(path, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for name, record in sorted(inventory.items()):
            info = zipfile.ZipInfo(prefix + name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | record['mode']) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, (source / name).read_bytes())


def package(repository, output):
    repository, output = map(frozen.absolute, (repository, output))
    frozen.outside(output, repository)
    require(output.parent.is_dir() and not output.exists(), 'NEW_EXTERNAL_OUTPUT_REQUIRED')
    require((repository / '.git').exists(), 'GIT_CHECKOUT_REQUIRED')
    with tempfile.TemporaryDirectory(prefix='youtopia-source-package-', dir=output.parent) as temporary:
        staging = Path(temporary)
        source = staging / 'source'
        source.mkdir()
        head, tree, tree_digest, files = source_snapshot(repository, source)
        documents = {name: value for name, value in files.items()
                     if name.startswith('docs/submission/') and PurePosixPath(name).suffix.lower()
                     in ('.md', '.txt', '.json', '.csv', '.tsv', '.png', '.svg', '.pdf', '.py')}
        require(documents, 'COMMITTED_PRESENTATION_DOCUMENTS_REQUIRED')
        bundle = staging / 'bundle'
        bundle.mkdir()
        write_zip(bundle / 'source.zip', source, files, 'source/')
        write_zip(bundle / 'presentation.zip', source, documents, '')
        metadata = {
            'schema': SCHEMA,
            'kind': 'SOURCE_ONLY',
            'source_sha': head,
            'git_tree': tree,
            'source_git_tree_sha256': tree_digest,
            'archive_policy': 'builtin-git-archive-tar-v1-normalized-zip-v1',
            'source_files': files,
            'source_inventory_sha256': frozen.digest(frozen.canonical(files)),
            'presentation_files': documents,
            'artifacts': {name: {'sha256': frozen.file_hash(bundle / name),
                                  'bytes': (bundle / name).stat().st_size} for name in PAYLOADS},
            'scope': {
                'application_binary_included': False,
                'runtime_assets_included': False,
                'training_or_final_test_executed': False,
                'paid_api_calls': 0,
                'service_or_production_readiness_verified': False,
                'public_synthetic_test_fixtures_included': True,
                'private_data_and_weights_must_be_supplied_separately': True,
                'path_and_secret_shape_check_is_not_semantic_data_certification': True,
            },
        }
        (bundle / MANIFEST).write_bytes(frozen.canonical(metadata) + b'\n')
        manifest_sha = frozen.file_hash(bundle / MANIFEST)
        (bundle / SUMS).write_text(''.join(
            frozen.file_hash(bundle / name) + '  ' + name + '\n'
            for name in (*PAYLOADS, MANIFEST)), encoding='utf-8')
        require(clean_head(repository) == head, 'SOURCE_CHANGED_DURING_PACKAGE')
        # Rename a complete bundle only. An existing output is never replaced.
        output.mkdir(mode=0o700, exist_ok=False)
        for name in (*PAYLOADS, MANIFEST, SUMS):
            (bundle / name).rename(output / name)
    result = verify(output, manifest_sha, repository)
    result.update(status='PACKAGED', output=str(output))
    return result


def archive_inventory(path, prefix):
    result = {}
    total = 0
    with zipfile.ZipFile(path) as archive:
        require(len(archive.infolist()) <= frozen.MAX_FILES, 'SOURCE_FILE_LIMIT')
        for member in archive.infolist():
            require(not member.is_dir() and member.filename.startswith(prefix), 'INVALID_ZIP_MEMBER')
            name = frozen.relative(member.filename[len(prefix):])
            require(name not in result and not member.flag_bits & 1, 'INVALID_ZIP_MEMBER')
            mode = member.external_attr >> 16
            require(stat.S_IFMT(mode) == stat.S_IFREG and stat.S_IMODE(mode) in (0o644, 0o755),
                    'ZIP_LINK_OR_MODE_REJECTED')
            total += member.file_size
            require(member.file_size <= MAX_FILE_BYTES and total <= MAX_BYTES, 'SOURCE_ARCHIVE_SIZE_LIMIT')
            raw = archive.read(member)
            public_source(name, raw)
            result[name] = {'sha256': frozen.digest(raw), 'bytes': len(raw), 'mode': stat.S_IMODE(mode)}
    return dict(sorted(result.items()))


def verify(output, expected_manifest_sha, repository=None):
    output = frozen.absolute(output)
    require(frozen.SHA.fullmatch(expected_manifest_sha or ''), 'MANIFEST_SHA256_REQUIRED')
    require(frozen.file_hash(output / MANIFEST) == expected_manifest_sha, 'MANIFEST_SHA256_MISMATCH')
    require(set(frozen.inventory(output)) == {*PAYLOADS, MANIFEST, SUMS}, 'SUBMISSION_FILE_SET_MISMATCH')
    metadata = frozen.load_json(output / MANIFEST)
    require(isinstance(metadata, dict) and metadata.get('schema') == SCHEMA
            and metadata.get('kind') == 'SOURCE_ONLY'
            and frozen.COMMIT.fullmatch(metadata.get('source_sha', ''))
            and frozen.COMMIT.fullmatch(metadata.get('git_tree', ''))
            and frozen.SHA.fullmatch(metadata.get('source_git_tree_sha256', ''))
            and metadata.get('archive_policy') == 'builtin-git-archive-tar-v1-normalized-zip-v1',
            'INVALID_SUBMISSION_MANIFEST')
    require(metadata['scope']['service_or_production_readiness_verified'] is False
            and metadata['scope']['application_binary_included'] is False
            and metadata['scope']['training_or_final_test_executed'] is False
            and metadata['scope']['paid_api_calls'] == 0, 'INVALID_SOURCE_ONLY_SCOPE')
    for name in PAYLOADS:
        require(metadata['artifacts'][name] == {'sha256': frozen.file_hash(output / name),
                'bytes': (output / name).stat().st_size}, 'ARCHIVE_DIGEST_MISMATCH')
    source_files = archive_inventory(output / 'source.zip', 'source/')
    documents = archive_inventory(output / 'presentation.zip', '')
    require(source_files == metadata['source_files'] and source_files
            and frozen.digest(frozen.canonical(source_files)) == metadata['source_inventory_sha256'],
            'SOURCE_INVENTORY_MISMATCH')
    require(documents == metadata['presentation_files'] and documents
            and all(name.startswith('docs/submission/') and source_files.get(name) == value
                    for name, value in documents.items()), 'PRESENTATION_SOURCE_MISMATCH')
    expected_sums = ''.join(frozen.file_hash(output / name) + '  ' + name + '\n'
                            for name in (*PAYLOADS, MANIFEST))
    require(frozen.read_bytes(output / SUMS).decode('utf-8') == expected_sums, 'CHECKSUM_FILE_MISMATCH')
    if repository is not None:
        repository = frozen.absolute(repository)
        require(clean_head(repository) == metadata['source_sha'], 'GIT_HEAD_MISMATCH')
        with tempfile.TemporaryDirectory(prefix='youtopia-source-verify-', dir=output.parent) as temporary:
            head, tree, tree_digest, files = source_snapshot(repository, Path(temporary))
        require((head, tree, tree_digest, files) == (metadata['source_sha'], metadata['git_tree'],
                metadata['source_git_tree_sha256'], source_files), 'GIT_ARCHIVE_MISMATCH')
    return {'status': 'VERIFIED', 'kind': 'SOURCE_ONLY', 'source_sha': metadata['source_sha'],
            'source_files': len(source_files), 'presentation_files': len(documents),
            'manifest_sha256': expected_manifest_sha, 'git_reference_verified': repository is not None,
            'service_or_production_readiness_verified': False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='stage', required=True)
    create = commands.add_parser('package')
    create.add_argument('--repository', required=True)
    create.add_argument('--output', required=True)
    check = commands.add_parser('verify')
    check.add_argument('--output', required=True)
    check.add_argument('--manifest-sha256', required=True)
    check.add_argument('--repository')
    args = parser.parse_args(argv)
    try:
        result = package(args.repository, args.output) if args.stage == 'package' else verify(
            args.output, args.manifest_sha256, args.repository)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0
    except frozen.Invalid as error:
        print(json.dumps({'status': 'FAILED', 'code': str(error)}))
        return 2
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile, tarfile.TarError):
        print(json.dumps({'status': 'FAILED', 'code': 'INVALID_SUBMISSION_INPUT'}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
