#!/usr/bin/env python3
"""Seal source and check external demo inputs. Never deploy, start, download or call an API."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tarfile

sys.dont_write_bytecode = True
SCHEMA = 'youtopia-source-frozen-demo-v1'
RUNTIME_SCHEMA = 'youtopia-source-frozen-demo-runtime-v1'
SHA = re.compile(r'[0-9a-f]{64}')
COMMIT = re.compile(r'[0-9a-f]{40}')
MAX_FILES = 20000


class Invalid(Exception):
    """Only the fixed code is printable; never include input values."""


def require(value, code):
    if not value:
        raise Invalid(code)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


def digest(value):
    return hashlib.sha256(value).hexdigest()


def absolute(value):
    require(isinstance(value, (str, Path)), 'INVALID_PATH')
    raw = str(value)
    require(raw and not any(ord(c) < 32 or ord(c) == 127 for c in raw), 'INVALID_PATH')
    path = Path(raw)
    require(path.is_absolute() and path != Path('/') and '..' not in path.parts
            and str(path) == raw and not raw.startswith('//'), 'ABSOLUTE_CANONICAL_PATH_REQUIRED')
    # Check every existing component, including dangling links. resolve() alone misses the latter.
    for member in (path, *path.parents):
        require(not member.is_symlink(), 'SYMLINK_NOT_ALLOWED')
    require(path.resolve() == path, 'ABSOLUTE_CANONICAL_PATH_REQUIRED')
    return path


def executable_path(value, source, release):
    """Keep a venv's invocation path: resolving bin/python changes its package environment."""
    require(isinstance(value, str) and value and not any(ord(c) < 32 or ord(c) == 127 for c in value), 'INVALID_EXECUTABLE_PATH')
    path = Path(value)
    require(path.is_absolute() and str(path) == value and '..' not in path.parts and not value.startswith('//'), 'INVALID_EXECUTABLE_PATH')
    for parent in path.parents:
        require(not parent.is_symlink(), 'SYMLINK_NOT_ALLOWED')
    outside(path, source, release);outside(path.resolve(), source, release)
    return path


def outside(path, *roots):
    require(all(path != root and not path.is_relative_to(root) and not root.is_relative_to(path)
                for root in roots), 'PATH_OVERLAPS_FROZEN_INPUTS')


def read_bytes(path, maximum=None):
    path = absolute(path)
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode), 'REGULAR_FILE_REQUIRED')
        require(maximum is None or info.st_size <= maximum, 'FILE_LIMIT')
        return stream.read()


def file_hash(path):
    path = absolute(path)
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    result = hashlib.sha256()
    with os.fdopen(fd, 'rb') as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), 'REGULAR_FILE_REQUIRED')
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def unique(pairs):
    value = {}
    for key, item in pairs:
        require(key not in value, 'DUPLICATE_JSON_KEY')
        value[key] = item
    return value


def load_json(path):
    try:
        return json.loads(read_bytes(path, 8 * 1024 * 1024), object_pairs_hook=unique)
    except Invalid:
        raise
    except Exception:
        raise Invalid('INVALID_JSON') from None


def relative(value):
    require(isinstance(value, str) and value and '\\' not in value and '\x00' not in value, 'INVALID_MEMBER')
    member = PurePosixPath(value)
    require(not member.is_absolute() and str(member) == value and '..' not in member.parts
            and '.' not in member.parts and member.parts[0] != '.git', 'INVALID_MEMBER')
    return value


def inventory(root, ignored=()):
    """Exact files, including dotfiles/untracked additions; no broad build/cache exclusions."""
    result = {}
    def walk(directory):
        for item in sorted(directory.iterdir()):
            name = item.relative_to(root).as_posix()
            if name in ignored:
                continue
            require(not item.is_symlink(), 'SYMLINK_NOT_ALLOWED')
            mode = item.lstat().st_mode
            if stat.S_ISDIR(mode):
                walk(item)
            else:
                require(stat.S_ISREG(mode), 'SPECIAL_FILE_NOT_ALLOWED')
                require(len(result) < MAX_FILES, 'SOURCE_FILE_LIMIT')
                result[relative(name)] = file_hash(item)
    require(root.is_dir(), 'DIRECTORY_REQUIRED')
    walk(root)
    return result


def git(reference, *args):
    try:
        return subprocess.check_output(['git', '-c', 'core.fsmonitor=false', '-c', 'core.attributesFile=' + os.devnull,
            '-c', 'core.autocrlf=false', '-c', 'core.eol=lf', '-C', str(reference), *args],
            stderr=subprocess.DEVNULL, env={'PATH': os.environ.get('PATH', os.defpath),
            'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_ATTR_NOSYSTEM': '1'})
    except Exception:
        raise Invalid('GIT_REFERENCE_REQUIRED_FOR_SEAL') from None


def source_from_git(source, reference):
    head = git(reference, 'rev-parse', 'HEAD').decode().strip()
    require(COMMIT.fullmatch(head), 'UNSUPPORTED_GIT_OBJECT_FORMAT')
    entries = git(reference, 'ls-tree', '-r', '-z', head).split(b'\0')
    tracked = {}
    for entry in entries:
        if not entry:
            continue
        header, raw_name = entry.split(b'\t', 1)
        mode, kind, oid = header.decode().split(' ')
        name = relative(raw_name.decode('utf-8'))
        require(mode in ('100644', '100755') and kind == 'blob', 'GIT_LINK_OR_SUBMODULE_NOT_ALLOWED')
        tracked[name] = oid
    require(tracked, 'EMPTY_SOURCE')
    # Attribute conversion is part of standard git archive (e.g. versioned eol=crlf).
    # It is not an excuse to accept arbitrary working-tree bytes or local filters.
    info = Path(git(reference, 'rev-parse', '--git-path', 'info/attributes').decode().strip())
    info = info if info.is_absolute() else reference / info
    require(not info.exists() or not read_bytes(info.resolve()).strip(), 'UNVERSIONED_GIT_ATTRIBUTES_NOT_ALLOWED')
    attributes = git(reference, 'check-attr', '--source=' + head, '--all', '-z', '--', *tracked).split(b'\0')
    for offset in range(0, len(attributes) - 1, 3):
        require(attributes[offset + 1] != b'filter' or attributes[offset + 2] == b'unset', 'CUSTOM_GIT_FILTER_NOT_ALLOWED')
    result = {}
    with tarfile.open(fileobj=io.BytesIO(git(reference, 'archive', '--format=tar', head)), mode='r:') as archive:
        for member in archive:
            if member.isdir():
                relative(member.name.rstrip('/'));continue
            name = relative(member.name)
            require(member.isfile() and name not in result, 'INVALID_GIT_ARCHIVE_MEMBER')
            require(name in tracked, 'GIT_ARCHIVE_FILE_SET_MISMATCH')
            raw = archive.extractfile(member).read()
            expected = digest(raw)
            require(file_hash(source / name) == expected, 'SOURCE_DIFFERS_FROM_GIT')
            result[name] = expected
    require(set(result) == set(tracked), 'GIT_ARCHIVE_FILE_SET_MISMATCH')
    require(inventory(source, ('.git',)) == result, 'SOURCE_ADDITION_OR_REMOVAL')
    return head, result


def release_state(root, expected):
    require(SHA.fullmatch(expected or ''), 'MANIFEST_SHA256_REQUIRED')
    require(file_hash(root / 'manifest.json') == expected, 'RELEASE_MANIFEST_SHA256_MISMATCH')
    manifest = load_json(root / 'manifest.json')
    require(isinstance(manifest, dict) and COMMIT.fullmatch(manifest.get('source_sha', '')), 'INVALID_RELEASE_MANIFEST')
    files = manifest.get('files')
    require(isinstance(files, dict) and {'app.jar', 'frontend/index.html'} <= set(files), 'PREBUILT_JAR_AND_STATIC_REQUIRED')
    for name, value in files.items():
        relative(name)
        require(SHA.fullmatch(value or '') and (name == 'app.jar' or name.startswith('frontend/')), 'INVALID_RELEASE_FILE')
    require(inventory(root, ('manifest.json',)) == files, 'RELEASE_FILE_MISMATCH')
    provenance = manifest.get('build_provenance')
    if provenance is not None:
        require(isinstance(provenance, dict) and provenance.get('files') == files
                and COMMIT.fullmatch(provenance.get('build_source_sha', '')), 'BUILD_PROVENANCE_MISMATCH')
    return {'source_sha': manifest['source_sha'], 'manifest_sha256': expected, 'files': files,
            'build_provenance_present': provenance is not None}


def seal(source_root, release_root, expected, output, git_reference=None):
    source, release, target = map(absolute, (source_root, release_root, output))
    outside(release, source);outside(target, source, release)
    require(target.parent.is_dir() and not target.exists(), 'NEW_EXTERNAL_SEAL_REQUIRED')
    head, files = source_from_git(source, absolute(git_reference or source))
    artifacts = release_state(release, expected)
    require(artifacts['source_sha'] == head, 'SOURCE_RELEASE_VERSION_MISMATCH')
    value = {'schema': SCHEMA, 'source_sha': head, 'source_files': files,
             'source_inventory_sha256': digest(canonical(files)), 'release': artifacts,
             'source_git_tree_sha256': digest(git(absolute(git_reference or source), 'ls-tree', '-r', '-z', head)),
             'source_archive_policy': 'builtin-git-archive-tar-v1',
             'ignored_source_root_entries': ['.git'], 'policy': 'EXACT_SOURCE_FILES_EXTERNAL_RUNTIME_ONLY'}
    raw = canonical(value) + b'\n'
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(raw);stream.flush();os.fsync(stream.fileno())
    return {'status': 'SEALED', 'seal_file': str(target), 'seal_sha256': digest(raw),
            'source_sha': head, 'source_files': len(files), 'service_ready_verified': False}


def verify(source_root, release_root, expected, seal_file, seal_sha256):
    source, release, anchor = map(absolute, (source_root, release_root, seal_file))
    outside(release, source);outside(anchor, source, release)
    require(SHA.fullmatch(seal_sha256 or ''), 'SEAL_SHA256_REQUIRED')
    require(file_hash(anchor) == seal_sha256, 'SEAL_SHA256_MISMATCH')
    saved = load_json(anchor)
    require(isinstance(saved, dict) and set(saved) == {'schema', 'source_sha', 'source_files', 'source_inventory_sha256',
            'release', 'source_git_tree_sha256', 'source_archive_policy', 'ignored_source_root_entries', 'policy'} and saved['schema'] == SCHEMA
            and saved['ignored_source_root_entries'] == ['.git']
            and SHA.fullmatch(saved['source_git_tree_sha256']) and saved['source_archive_policy'] == 'builtin-git-archive-tar-v1'
            and saved['policy'] == 'EXACT_SOURCE_FILES_EXTERNAL_RUNTIME_ONLY', 'INVALID_SOURCE_SEAL')
    files = saved['source_files']
    require(isinstance(files, dict) and files and saved['source_inventory_sha256'] == digest(canonical(files)), 'INVALID_SOURCE_INVENTORY')
    for name, value in files.items():
        relative(name);require(SHA.fullmatch(value or ''), 'INVALID_SOURCE_INVENTORY')
    require(inventory(source, ('.git',)) == files, 'SOURCE_CHANGED')
    if (source / '.git').exists():
        require(git(source, 'rev-parse', 'HEAD').decode().strip() == saved['source_sha'], 'SOURCE_GIT_VERSION_CHANGED')
        require(digest(git(source, 'ls-tree', '-r', '-z', saved['source_sha'])) == saved['source_git_tree_sha256'], 'SOURCE_GIT_TREE_CHANGED')
    artifacts = release_state(release, expected)
    require(artifacts == saved['release'] and artifacts['source_sha'] == saved['source_sha'], 'SEALED_RELEASE_MISMATCH')
    return {'status': 'VERIFIED', 'source_sha': saved['source_sha'], 'source_files': len(files),
            'git_available_in_source': (source / '.git').exists(), 'service_ready_verified': False}


@contextlib.contextmanager
def source_module(source, name):
    """Reuse the frozen runtime validator without importing a bytecode cache into source."""
    directory = source / 'deploy/coexist'
    spec = importlib.util.spec_from_file_location('_frozen_' + name, directory / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    previous = list(sys.path)
    previous_contract = sys.modules.pop('control_contract', None)
    try:
        sys.path.insert(0, str(directory));spec.loader.exec_module(module)
        yield module
    finally:
        sys.path[:] = previous
        sys.modules.pop('control_contract', None)
        if previous_contract is not None:
            sys.modules['control_contract'] = previous_contract


def private_file(path):
    info = path.stat()
    return stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o600


def existing_receipt(path):
    """Root checks the path; the valid receipt may be owned by the application account."""
    path = absolute(path)
    return path.is_file() and stat.S_IMODE(path.stat().st_mode) == 0o600


def parse_environment(raw):
    """Read only the reviewed single-line EnvironmentFile grammar; never shell-expand."""
    require(isinstance(raw, str), 'ENVIRONMENT_FORMAT_UNSUPPORTED')
    values = {}
    for line in raw.splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        match = re.fullmatch(r'([A-Z_][A-Z0-9_]*)=(.*)', line)
        require(match is not None, 'ENVIRONMENT_FORMAT_UNSUPPORTED')
        name, value = match.groups()
        require(name not in values, 'DUPLICATE_ENVIRONMENT_ENTRY')
        require(not any(ord(c) < 32 or ord(c) == 127 for c in value), 'ENVIRONMENT_FORMAT_UNSUPPORTED')
        if value.startswith('"'):
            require(len(value) >= 2 and value.endswith('"'), 'ENVIRONMENT_FORMAT_UNSUPPORTED')
            offset = 1
            while offset < len(value) - 1:
                if value[offset] == '\\':
                    require(offset + 1 < len(value) - 1 and value[offset + 1] in ('\\', '"'), 'ENVIRONMENT_FORMAT_UNSUPPORTED')
                    offset += 2
                else:
                    require(value[offset] != '"', 'ENVIRONMENT_FORMAT_UNSUPPORTED');offset += 1
            try:
                value = json.loads(value)
            except Exception:
                raise Invalid('ENVIRONMENT_FORMAT_UNSUPPORTED') from None
        else:
            require(not any(c.isspace() or c in "\\\"'" for c in value), 'ENVIRONMENT_FORMAT_UNSUPPORTED')
        require(isinstance(value, str), 'ENVIRONMENT_FORMAT_UNSUPPORTED')
        values[name] = value
    require(values, 'EMPTY_ENVIRONMENT_FILE')
    return values


def prepare_eda_config(source_root, release_root, expected, seal_file, seal_sha256,
                       existing_env, output_directory, enable_chat=False):
    """Prepare new private files only. Keep the live env, all secrets and budget stores untouched."""
    frozen = verify(source_root, release_root, expected, seal_file, seal_sha256)
    source, release, existing, output = map(absolute, (source_root, release_root, existing_env, output_directory))
    outside(existing, source, release);outside(output, source, release, existing)
    require(existing.is_file() and private_file(existing), 'PRIVATE_EXISTING_ENVIRONMENT_REQUIRED')
    require(output.parent.is_dir() and not output.exists(), 'NEW_EXTERNAL_CONFIG_DIRECTORY_REQUIRED')
    original_raw = read_bytes(existing, 512 * 1024)
    try:
        original = parse_environment(original_raw.decode('utf-8'))
    except UnicodeDecodeError:
        raise Invalid('ENVIRONMENT_FORMAT_UNSUPPORTED') from None
    config = dict(original)
    template = load_json(source / 'deploy/coexist/app-input.example.json')
    with source_module(source, 'prepare-runtime-config') as validator:
        reviewed_keys = set(template) | set(validator.OPTIONAL_INSIGHTS_DEFAULTS)
    require(set(original) <= reviewed_keys, 'EXISTING_ENVIRONMENT_ENTRIES_REQUIRE_REVIEW')
    model = original.get('YOUTOPIA_EDA_CHAT_MODEL')
    model_source = 'EXISTING_EDA_MODEL'
    if model is None:
        model = original.get('YOUTOPIA_CHAT_MODEL', '')
        model_source = 'EXISTING_INTRODUCTION_MODEL'
    require(isinstance(model, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', model), 'EXISTING_MODEL_SELECTION_REQUIRED')
    config['YOUTOPIA_EDA_CHAT_MODEL'] = model
    config['YOUTOPIA_EDA_ENABLED'] = 'true'
    config['YOUTOPIA_EDA_CHAT_ENABLED'] = 'false'
    chat_state = 'NOT_REQUESTED'
    if enable_chat:
        if not config.get('YOUTOPIA_CHAT_OPENAI_API_KEY'):
            chat_state = 'EXISTING_KEY_MISSING'
        elif not config.get('YOUTOPIA_CHAT_BUDGET_EPOCH') or not config.get('YOUTOPIA_CHAT_BUDGET_FILE'):
            chat_state = 'EXISTING_SHARED_BUDGET_NOT_CONFIGURED'
        else:
            receipt = absolute(config['YOUTOPIA_CHAT_BUDGET_FILE']);outside(receipt, source, release)
            lock = absolute(str(receipt) + '.lock');outside(lock, source, release)
            if not existing_receipt(receipt) or not existing_receipt(lock):
                chat_state = 'EXISTING_SHARED_RECEIPT_OR_LOCK_NOT_READY'
            else:
                config['YOUTOPIA_EDA_CHAT_ENABLED'] = 'true'
                chat_state = 'ENABLED_CONFIGURATION_ONLY_PROVIDER_AND_REDIS_NOT_CHECKED'
    try:
        with source_module(source, 'prepare-runtime-config') as validator:
            optional = validator.OPTIONAL_INSIGHTS_DEFAULTS
            require(set(template) - set(original) <= set(optional), 'REQUIRED_EXISTING_ENVIRONMENT_ENTRY_MISSING')
            config = validator.validate(config, template)
            encoded = validator.encode(config)
    except Invalid:
        raise
    except Exception:
        raise Invalid('RUNTIME_STRUCTURE_INVALID_VALUES_SUPPRESSED') from None
    require(parse_environment(encoded) == config, 'ENVIRONMENT_ROUNDTRIP_FAILED')
    allowed_changes = {'YOUTOPIA_EDA_ENABLED', 'YOUTOPIA_EDA_CHAT_ENABLED'}
    require(all(config[name] == value for name, value in original.items() if name not in allowed_changes), 'EXISTING_VALUE_NOT_PRESERVED')
    require(file_hash(existing) == digest(original_raw), 'EXISTING_ENVIRONMENT_CHANGED_DURING_PREPARATION')
    output.mkdir(mode=0o700);output.chmod(0o700)
    for name, raw in (('app-input.json', canonical(config) + b'\n'), ('app.env', encoded.encode('utf-8'))):
        fd = os.open(output / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
    incomplete = enable_chat and config['YOUTOPIA_EDA_CHAT_ENABLED'] != 'true'
    return {'status': 'PREPARED_FACTS_ONLY_CHAT_NOT_READY' if incomplete else 'PREPARED_EXTERNAL_CONFIG',
            'source': frozen, 'output_directory': str(output), 'input_file': str(output / 'app-input.json'),
            'environment_file': str(output / 'app.env'), 'chat_state': chat_state, 'model_source': model_source,
            'changed_existing_keys': sorted(k for k in allowed_changes if k in original and original[k] != config[k]),
            'added_optional_keys': sorted(set(config) - set(original)), 'existing_entries_preserved_except_requested_flags': True,
            'existing_environment_modified': False, 'secrets_printed': False, 'budget_initialized_or_reset': False,
            'service_started': False, 'configuration_applied': False, 'network_access_performed': False}


def runtime_state(source, release, config_file):
    path = absolute(config_file);outside(path, source, release)
    require(path.is_file() and private_file(path), 'PRIVATE_RUNTIME_CONFIG_REQUIRED')
    config = load_json(path)
    required = {'schema', 'runtime_root', 'app_input_file', 'environment_file', 'environment_output_file',
                'python_executable', 'java_executable', 'snapshot_directory', 'log_directory'}
    optional = {'requirements_lock', 'wheelhouse_directory', 'required_files', 'model_cache_directory', 'transfer_directory'}
    require(isinstance(config, dict) and required <= set(config) and set(config) <= required | optional
            and config['schema'] == RUNTIME_SCHEMA, 'INVALID_RUNTIME_CONFIG')
    paths = {}
    for name in required - {'schema'} | (set(config) & {'wheelhouse_directory', 'model_cache_directory', 'transfer_directory'}):
        paths[name] = executable_path(config[name], source, release) if name in ('python_executable', 'java_executable') else absolute(config[name])
        outside(paths[name], source, release)
    for name in ('snapshot_directory', 'model_cache_directory', 'transfer_directory', 'log_directory'):
        if name in paths:
            require(not any(paths[name] == Path(p) or paths[name].is_relative_to(p) for p in ('/root', '/home', '/run/user')),
                    'SERVICE_ASSET_HIDDEN_BY_PROTECT_HOME')
    root = paths['runtime_root']
    for name in ('environment_output_file', 'snapshot_directory', 'log_directory', 'wheelhouse_directory', 'model_cache_directory', 'transfer_directory'):
        if name in paths:
            require(paths[name].is_relative_to(root), 'RUNTIME_OUTPUT_MUST_STAY_EXTERNAL_ROOT')
    require(paths['environment_file'] != paths['environment_output_file'] and paths['app_input_file'] not in
            (paths['environment_file'], paths['environment_output_file']), 'RUNTIME_CONFIG_OUTPUT_CONFLICT')
    checks = []
    def add(name, ready, status):
        checks.append({'name': name, 'ready': bool(ready), 'state': status})
    for name in ('runtime_root', 'log_directory'):
        add(name, paths[name].is_dir(), 'PRESENT' if paths[name].is_dir() else 'MISSING')
    for name in ('python_executable', 'java_executable'):
        ready = paths[name].is_file() and os.access(paths[name], os.X_OK)
        add(name, ready, 'PRESENT_NOT_EXECUTED' if ready else 'MISSING_OR_NOT_EXECUTABLE')
    app = None
    review_selected = None
    review_storage = None
    if paths['app_input_file'].is_file() and private_file(paths['app_input_file']):
        app = load_json(paths['app_input_file'])
        try:
            with source_module(source, 'prepare-runtime-config') as validator:
                app = validator.validate(app, load_json(source / 'deploy/coexist/app-input.example.json'))
                encoded = validator.encode(app).encode()
            review_storage = app.get('YOUTOPIA_INSIGHTS_STORAGE', 'file')
            review_selected = review_storage == 'file' and bool(app['YOUTOPIA_INSIGHTS_DIRECTORY'])
            if review_selected:
                require(app['YOUTOPIA_INSIGHTS_DIRECTORY'] == str(paths['snapshot_directory']), 'SNAPSHOT_CONFIG_PATH_MISMATCH')
            if review_storage == 'jdbc':
                add('review_storage_jdbc', True, 'CONFIGURED_DB_NOT_CHECKED')
            add('app_input', True, 'STRUCTURE_VALIDATED_VALUES_SUPPRESSED')
            env_ready = paths['environment_file'].is_file() and private_file(paths['environment_file'])
            env_ready = env_ready and read_bytes(paths['environment_file'], 512 * 1024) == encoded
            add('environment_file', env_ready, 'MATCHES_VALIDATED_INPUT' if env_ready else 'MISSING_OR_REQUIRES_REVIEW')
            add('eda_facts', True, 'CONFIGURED_DB_NOT_CHECKED' if app.get('YOUTOPIA_EDA_ENABLED', 'false') == 'true' else 'NOT_SELECTED')
            enabled = any(app.get(name, 'false') == 'true' for name in ('YOUTOPIA_CHAT_ENABLED', 'YOUTOPIA_INSIGHT_CHAT_ENABLED', 'YOUTOPIA_EDA_CHAT_ENABLED'))
            if enabled:
                receipt = absolute(app['YOUTOPIA_CHAT_BUDGET_FILE']);outside(receipt, source, release)
                # The root-only configuration and the service-owned receipt intentionally have different owners.
                exists = existing_receipt(receipt)
                add('existing_shared_budget', exists, 'PRESENT_OWNERSHIP_REDIS_FENCE_NOT_CHECKED' if exists else 'MISSING_OPERATOR_REVIEW_NO_RESET')
            else:
                add('paid_chat', True, 'NOT_SELECTED')
        except Invalid:
            raise
        except Exception:
            add('app_input', False, 'STRUCTURE_INVALID_VALUES_SUPPRESSED')
    else:
        add('app_input', False, 'MISSING_OR_NOT_OWNER_ONLY')
    if review_selected:
        add('snapshot_directory', paths['snapshot_directory'].is_dir(), 'PRESENT' if paths['snapshot_directory'].is_dir() else 'MISSING')
        pointer = paths['snapshot_directory'] / 'current.json'
        # This is a preparation/reference check. Java/publisher remains the authoritative snapshot validator.
        try:
            index = load_json(pointer)
            ready = isinstance(index, dict) and index.get('schema') == 'youtopia.review-insights.index.v1' and isinstance(index.get('games'), dict) and bool(index['games'])
            if ready:
                import uuid
                for key, identifier in index['games'].items():
                    require(str(int(key)) == key and int(key) > 0 and str(uuid.UUID(identifier)) == identifier, 'INVALID_PUBLISHED_INDEX')
                    snapshot = paths['snapshot_directory'] / (identifier + '.json')
                    checksum = paths['snapshot_directory'] / (identifier + '.sha256')
                    expected_snapshot = read_bytes(checksum, 256).decode().strip()
                    require(SHA.fullmatch(expected_snapshot) and file_hash(snapshot) == expected_snapshot, 'PUBLISHED_REFERENCE_HASH_MISMATCH')
            add('published_snapshots', ready, 'REFERENCES_AND_HASHES_CHECKED_NOT_SERVICE_ACCEPTANCE' if ready else 'EMPTY_OR_INVALID_INDEX')
        except (Invalid, OSError, ValueError, TypeError):
            add('published_snapshots', False, 'MISSING_OR_INVALID_REFERENCES')
    else:
        state = 'NOT_SELECTED_JDBC' if review_storage == 'jdbc' else 'NOT_SELECTED' if review_selected is False else 'SOURCE_SELECTION_UNCONFIRMED'
        add('snapshot_directory', review_selected is False, state)
        add('published_snapshots', review_selected is False, state)
    files = config.get('required_files', [])
    require(isinstance(files, list) and len(files) <= 64, 'INVALID_EXTERNAL_FILES')
    for index, member in enumerate(files):
        require(isinstance(member, dict) and set(member) == {'path', 'sha256'} and SHA.fullmatch(member['sha256'] or ''), 'INVALID_EXTERNAL_FILES')
        external = absolute(member['path']);outside(external, source, release)
        ready = external.is_file() and file_hash(external) == member['sha256']
        add('external_file_' + str(index + 1), ready, 'HASH_VERIFIED' if ready else 'MISSING_OR_HASH_MISMATCH')
    requirement = config.get('requirements_lock')
    if requirement is not None:
        require(isinstance(requirement, dict) and set(requirement) == {'path', 'sha256'} and SHA.fullmatch(requirement['sha256'] or ''), 'INVALID_REQUIREMENTS_LOCK')
        requirement_path = absolute(requirement['path']);outside(requirement_path, source, release)
        ready = requirement_path.is_file() and file_hash(requirement_path) == requirement['sha256']
        add('requirements_lock', ready, 'HASH_VERIFIED_NOT_INSTALLED' if ready else 'MISSING_OR_HASH_MISMATCH')
        require('wheelhouse_directory' in paths, 'WHEELHOUSE_PATH_REQUIRED')
    report = {'status': 'INPUT_REFERENCES_PREPARED' if all(c['ready'] for c in checks) else 'NOT_PREPARED',
              'checks': checks, 'paths': {k: str(v) for k, v in sorted(paths.items())},
              'runtime_config_file': str(path), 'service_ready_verified': False, 'network_access_performed': False,
              'eda_database_verified': False,
              'review_database_verified': False,
              'keys_printed': False, 'budget_initialized_or_reset': False,
              'limits': ['Paths and hashes do not prove DB/Redis/TLS/auth/provider/model compatibility.',
                         'EDA enable flags are configuration only; no EDA view, query, permission or live source was checked.',
                         'Review storage selects immutable published file or JDBC snapshots; JDBC contracts and read permissions are checked by the backend, not this tool.',
                         'Lexical retrieval needs no new semantic worker or vector index here.',
                         'No service start, deployment, provider request, package installation or download was performed.']}
    return report, config, paths


def check(source_root, release_root, expected, seal_file, seal_sha256, runtime_config, plan=False):
    state = verify(source_root, release_root, expected, seal_file, seal_sha256)
    source, release = absolute(source_root), absolute(release_root)
    report, config, paths = runtime_state(source, release, runtime_config)
    report['source'] = state
    if plan:
        python = str(paths['python_executable'])
        env = {'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPYCACHEPREFIX': str(paths['runtime_root'] / 'cache/pycache'),
               'PIP_CACHE_DIR': str(paths['runtime_root'] / 'cache/pip'), 'HF_HOME': str(paths['runtime_root'] / 'cache/huggingface'),
               'XDG_CACHE_HOME': str(paths['runtime_root'] / 'cache')}
        commands = [{'name': 'prepare_new_environment_file', 'argv': [python, '-B', str(source / 'deploy/coexist/prepare-runtime-config.py'),
                    str(paths['app_input_file']), str(paths['environment_output_file'])], 'env': env,
                    'precondition': 'Explicit operator action only; destination must not exist. Existing environment file remains untouched.'}]
        requirement = config.get('requirements_lock')
        if requirement:
            commands.append({'name': 'download_pinned_external_dependencies', 'argv': [python, '-B', '-m', 'pip', 'download', '--require-hashes',
                '--dest', str(paths['wheelhouse_directory']), '-r', requirement['path']], 'env': env,
                'precondition': 'Optional external requirements selected by operator; network and package compatibility not verified.'})
            commands.append({'name': 'install_pinned_external_dependencies', 'argv': [python, '-B', '-m', 'pip', 'install', '--no-index', '--require-hashes',
                '--find-links', str(paths['wheelhouse_directory']), '-r', requirement['path']], 'env': env,
                'precondition': 'Run only in the separate external virtual environment; not executed by this tool.'})
        commands.append({'name': 'application_process_reference', 'argv': [str(paths['java_executable']), '-jar', str(release / 'app.jar')],
                         'environment_file_reference': str(paths['environment_file']), 'env': env,
                         'precondition': 'Not a deployment/start instruction. Existing reviewed service manager must load its environment and preserve budget state.'})
        report['plan_only'] = True;report['commands'] = commands
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('seal', 'verify', 'check', 'plan', 'prepare-eda-config'))
    parser.add_argument('--source-root', required=True);parser.add_argument('--release-root', required=True)
    parser.add_argument('--manifest-sha256', required=True);parser.add_argument('--seal', required=True)
    parser.add_argument('--seal-sha256');parser.add_argument('--git-reference');parser.add_argument('--runtime-config')
    parser.add_argument('--existing-env');parser.add_argument('--output-directory');parser.add_argument('--enable-chat', action='store_true')
    args = parser.parse_args(argv)
    try:
        if args.stage == 'seal':
            report = seal(args.source_root, args.release_root, args.manifest_sha256, args.seal, args.git_reference)
        elif args.stage == 'verify':
            report = verify(args.source_root, args.release_root, args.manifest_sha256, args.seal, args.seal_sha256)
        elif args.stage == 'prepare-eda-config':
            require(args.existing_env is not None and args.output_directory is not None, 'EXISTING_ENV_AND_NEW_DIRECTORY_REQUIRED')
            report = prepare_eda_config(args.source_root, args.release_root, args.manifest_sha256, args.seal, args.seal_sha256,
                                        args.existing_env, args.output_directory, args.enable_chat)
        else:
            require(args.runtime_config is not None, 'RUNTIME_CONFIG_REQUIRED')
            report = check(args.source_root, args.release_root, args.manifest_sha256, args.seal, args.seal_sha256, args.runtime_config, args.stage == 'plan')
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        return 2 if report['status'] in ('NOT_PREPARED', 'PREPARED_FACTS_ONLY_CHAT_NOT_READY') else 0
    except Invalid as error:
        print(json.dumps({'status': 'FAILED', 'code': str(error), 'values_suppressed': True}));return 1
    except Exception:
        print(json.dumps({'status': 'FAILED', 'code': 'CHECK_FAILED_VALUES_SUPPRESSED', 'values_suppressed': True}));return 1


if __name__ == '__main__':
    raise SystemExit(main())
