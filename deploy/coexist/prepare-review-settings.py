#!/usr/bin/env python3
"""Prepare review settings and explicit optional features; never apply or restart."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat

TARGETS = {b'YOUTOPIA_INSIGHTS_STORAGE': b'jdbc', b'YOUTOPIA_REVIEW_ACTIVITY_ENABLED': b'true'}
OPTIONAL_TARGETS = {'enable_insight_chat': b'YOUTOPIA_INSIGHT_CHAT_ENABLED',
                    'enable_eda': b'YOUTOPIA_EDA_ENABLED',
                    'enable_eda_chat': b'YOUTOPIA_EDA_CHAT_ENABLED'}
ASSIGNMENT = re.compile(rb'^[ \t]*([A-Za-z_][A-Za-z0-9_]*)[ \t]*=(.*)', re.DOTALL)
CHECKOUT = next((p for p in Path(__file__).resolve().parents if (p / '.git').exists()), None)


def require(value, code):
    if not value:
        raise ValueError(code)


def regular_path(value):
    path = Path(value).absolute()
    require('..' not in path.parts and not path.is_symlink()
            and not any(p.is_symlink() for p in path.parents), 'REVIEW_SETTINGS_REGULAR_PATH_REQUIRED')
    return path


def logical_lines(raw):
    """Keep multiline unrelated values intact without interpreting their contents."""
    parts, key, quote, pending = [], None, None, False
    for line in raw.splitlines(keepends=True):
        first = not parts
        parts.append(line)
        body = line.rstrip(b'\r\n')
        if first:
            match = ASSIGNMENT.match(body.removeprefix(b'\xef\xbb\xbf'))
            key = match[1] if match else None
            body = match[2].lstrip(b' \t') if match else b''
            if body[:1] in (b'"', b"'"):
                quote, body = body[0], body[1:]
        if quote is not None:
            escaped = False
            for character in body:
                if quote == 34 and character == 92 and not escaped:
                    escaped = True
                elif character == quote and not escaped:
                    quote = None
                    break
                else:
                    escaped = False
            pending = quote is not None
        else:
            pending = key is not None and (len(body) - len(body.rstrip(b'\\'))) % 2 == 1
        if not pending:
            yield key, b''.join(parts)
            parts, key = [], None
    require(not parts, 'REVIEW_SETTINGS_UNTERMINATED_VALUE')


def updated(raw, *, enable_insight_chat=False, enable_eda=False, enable_eda_chat=False):
    targets = dict(TARGETS)
    options = {'enable_insight_chat': enable_insight_chat, 'enable_eda': enable_eda,
               'enable_eda_chat': enable_eda_chat}
    require(all(type(value) is bool for value in options.values()), 'REVIEW_SETTINGS_BOOLEAN_OPT_IN_REQUIRED')
    targets.update({OPTIONAL_TARGETS[name]: b'true' for name, enabled in options.items() if enabled})
    raw.decode('utf-8')
    require(b'\x00' not in raw, 'REVIEW_SETTINGS_NUL_REJECTED')
    ending = b'\r\n' if b'\r\n' in raw else b'\n'
    result, seen, changed = [], set(), []
    for key, block in logical_lines(raw):
        if key not in targets:
            result.append(block)
            continue
        require(key not in seen, 'REVIEW_SETTINGS_DUPLICATE_TARGET')
        require(len(block.splitlines()) == 1, 'REVIEW_SETTINGS_TARGET_SINGLE_LINE_REQUIRED')
        seen.add(key)
        suffix = b'\r\n' if block.endswith(b'\r\n') else b'\n' if block.endswith(b'\n') else b''
        prefix = b'\xef\xbb\xbf' if block.startswith(b'\xef\xbb\xbf') else b''
        replacement = prefix + key + b'=' + targets[key] + suffix
        result.append(replacement)
        if replacement != block:
            changed.append(key.decode())
    value = b''.join(result)
    for key in targets:
        if key in seen:
            continue
        if value and not value.endswith(b'\n'):
            value += ending
        value += key + b'=' + targets[key] + ending
        changed.append(key.decode())
    return value, sorted(changed)


def write_new(path, raw):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'wb') as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def prepare(existing, out, *, enable_insight_chat=False, enable_eda=False, enable_eda_chat=False):
    existing, out = regular_path(existing), regular_path(out)
    require(out.parent.is_dir() and not out.exists()
            and (CHECKOUT is None or not out.is_relative_to(CHECKOUT)),
            'REVIEW_SETTINGS_NEW_OUTPUT_OUTSIDE_CHECKOUT_REQUIRED')
    require(existing.is_file(), 'REVIEW_SETTINGS_PROTECTED_ENV_REQUIRED')
    descriptor = os.open(existing, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, 'rb') as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid in (0, os.geteuid())
                and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size <= 512 * 1024,
                'REVIEW_SETTINGS_PROTECTED_ENV_REQUIRED')
        old = stream.read(512 * 1024 + 1)
    require(len(old) <= 512 * 1024, 'REVIEW_SETTINGS_ENV_SIZE_LIMIT')
    new, keys = updated(old, enable_insight_chat=enable_insight_chat,
                        enable_eda=enable_eda, enable_eda_chat=enable_eda_chat)
    digest = lambda value: hashlib.sha256(value).hexdigest()
    receipt = {'schema': 'youtopia.review-settings-plan.v1', 'status': 'PREPARED_NOT_APPLIED',
               'changedKeys': keys, 'files': {'previous-app.env': digest(old), 'app.env': digest(new)}}
    out.mkdir(mode=0o700)
    out.chmod(0o700)
    write_new(out / 'previous-app.env', old)
    write_new(out / 'app.env', new)
    write_new(out / 'receipt.json', (json.dumps(receipt, sort_keys=True) + '\n').encode())
    descriptor = os.open(out, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return receipt


class EnableOnce(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, False):
            parser.error('duplicate option: ' + option_string)
        setattr(namespace, self.dest, True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--existing-env', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    for name in OPTIONAL_TARGETS:
        parser.add_argument('--' + name.replace('_', '-'), action=EnableOnce, nargs=0, default=False)
    args = parser.parse_args()
    try:
        print(json.dumps(prepare(args.existing_env, args.out,
            enable_insight_chat=args.enable_insight_chat, enable_eda=args.enable_eda,
            enable_eda_chat=args.enable_eda_chat), sort_keys=True))
    except (OSError, ValueError, UnicodeError):
        raise SystemExit('REVIEW_SETTINGS_PREPARATION_FAILED; values suppressed') from None
