#!/usr/bin/env python3
"""Reconnect an existing key locally; never create a key or generate an answer."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener
import warnings

ENV_PATH = Path("/etc/youtopia-app/app.env")
KEY_NAME = b"YOUTOPIA_CHAT_OPENAI_API_KEY"
MAX_ENV_BYTES = 1024 * 1024
MAX_BODY_BYTES = 65536
KEY_OVERRIDES = {b"YOUTOPIACHATAPIKEY", b"YOUTOPIAINSIGHTSCHATAPIKEY", b"YOUTOPIAEDACHATAPIKEY"}


class ReconnectError(Exception):
    def __init__(self, code: str, **metadata):
        super().__init__(code)
        self.code = code
        self.metadata = metadata


@dataclass(frozen=True)
class Entry:
    start: int
    end: int
    value: bytes


def normalize(name: bytes) -> bytes:
    return re.sub(rb"[^A-Z0-9]", b"", name.upper())


def parse_env(raw: bytes) -> dict[bytes, Entry]:
    entries = {}
    offset = 0
    for line in raw.splitlines(keepends=True):
        body = line[:-2] if line.endswith(b"\r\n") else line[:-1] if line.endswith(b"\n") else line
        if not body.strip() or body.lstrip().startswith((b"#", b";")):
            offset += len(line)
            continue
        match = re.fullmatch(rb"[ \t]*([A-Za-z_][A-Za-z0-9_]*)[ \t]*=(.*)", body)
        if not match or b"\x00" in body or body.endswith(b"\\"):
            raise ReconnectError("ENV_FORMAT_UNSUPPORTED")
        name = match[1]
        if name in entries:
            raise ReconnectError("DUPLICATE_ENV_KEY")
        unquote(match[2])
        entries[name] = Entry(offset + match.start(2), offset + match.end(2), match[2])
        offset += len(line)
    if KEY_NAME not in entries:
        raise ReconnectError("COMMON_KEY_SETTING_MISSING")
    if any(normalize(name) in KEY_OVERRIDES for name in entries):
        raise ReconnectError("CONFLICTING_CHAT_KEY_OVERRIDE")
    # These JVM properties bypass application.yml's shared-key placeholder.
    for name in (b"JAVA_TOOL_OPTIONS", b"JDK_JAVA_OPTIONS", b"JAVA_OPTS"):
        value = entries.get(name)
        if value and re.search(rb"youtopia[._-](?:insights[._-]|eda[._-])?chat[._-]api[._-]?key", value.value, re.I):
            raise ReconnectError("CONFLICTING_CHAT_KEY_OVERRIDE")
    if b"SPRING_APPLICATION_JSON" in entries:
        try:
            config = json.loads(unquote(entries[b"SPRING_APPLICATION_JSON"].value))
        except (ValueError, UnicodeError):
            raise ReconnectError("SPRING_JSON_NOT_INSPECTABLE") from None
        def has_override(value, prefix=b""):
            if not isinstance(value, dict):
                return False
            return any(normalize(prefix + str(key).encode()) in KEY_OVERRIDES or has_override(child, prefix + str(key).encode()) for key, child in value.items())
        if has_override(config):
            raise ReconnectError("CONFLICTING_CHAT_KEY_OVERRIDE")
    return entries


def unquote(value: bytes) -> bytes:
    value = value.strip()
    if value.startswith((b"'", b'"')):
        if len(value) < 2 or value[-1:] != value[:1]:
            raise ReconnectError("ENV_VALUE_NOT_INSPECTABLE")
        return value[1:-1]
    return value


def check_key(key: str) -> bytes:
    if not re.fullmatch(r"sk-[A-Za-z0-9_-]{16,509}", key):
        raise ReconnectError("INVALID_KEY_FORMAT")
    return key.encode("ascii")


def read_key() -> str:
    try:
        with open("/dev/tty", "w", encoding="utf-8") as terminal:
            if not terminal.isatty():
                raise ReconnectError("CONTROLLING_TTY_REQUIRED")
            terminal.write("기존 키를 /etc/youtopia-app/app.env의 YOUTOPIA_CHAT_OPENAI_API_KEY에 저장합니다.\n")
            terminal.flush()
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                return getpass.getpass("기존 OpenAI API 키 입력 (화면에 표시되지 않음): ", stream=terminal)
    except (OSError, EOFError, getpass.GetPassWarning):
        raise ReconnectError("HIDDEN_TTY_INPUT_UNAVAILABLE") from None


def safe_directory(path: Path, owner=(0, 0)):
    info = path.lstat()
    # The deployed config directory is root:youtopia-app 0750. Its group
    # grants traversal/read access, never permission to replace the private file.
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != owner[0] or stat.S_IMODE(info.st_mode) & 0o022:
        raise ReconnectError("UNSAFE_PARENT_DIRECTORY")


def identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def check_file(info, owner=(0, 0)):
    if not stat.S_ISREG(info.st_mode) or info.st_uid != owner[0] or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1:
        raise ReconnectError("ENV_FILE_NOT_PRIVATE_REGULAR_ROOT_FILE")


@contextmanager
def snapshot(path: Path, owner=(0, 0)):
    safe_directory(path.parent, owner)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise ReconnectError("ENV_FILE_OPEN_REJECTED") from None
    try:
        check_file(os.fstat(fd), owner)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ReconnectError("KEY_RECONNECT_IN_PROGRESS") from None
        before = os.fstat(fd)
        raw = os.read(fd, MAX_ENV_BYTES + 1)
        if len(raw) > MAX_ENV_BYTES:
            raise ReconnectError("ENV_FILE_TOO_LARGE")
        if len(raw) != before.st_size:
            raise ReconnectError("ENV_INCOMPLETE_READ")
        if identity(before) != identity(os.fstat(fd)):
            raise ReconnectError("ENV_CHANGED_DURING_READ")
        yield raw, before
    finally:
        os.close(fd)


def check_unchanged(path: Path, raw: bytes, before, owner=(0, 0)):
    try:
        info = path.lstat()
        check_file(info, owner)
        if identity(info) != identity(before):
            raise ReconnectError("ENV_CHANGED_CONCURRENTLY")
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
        try:
            if identity(os.fstat(fd)) != identity(before) or os.read(fd, MAX_ENV_BYTES + 1) != raw:
                raise ReconnectError("ENV_CHANGED_CONCURRENTLY")
        finally:
            os.close(fd)
    except OSError:
        raise ReconnectError("ENV_CHANGED_CONCURRENTLY") from None


def configured_models(entries: dict[bytes, Entry]) -> list[str]:
    models = []
    for name, default in ((b"YOUTOPIA_CHAT_MODEL", b""), (b"YOUTOPIA_INSIGHT_CHAT_MODEL", b"gpt-6-luna"), (b"YOUTOPIA_EDA_CHAT_MODEL", b"gpt-6-luna")):
        value = unquote(entries[name].value) if name in entries else default
        if not value and name == b"YOUTOPIA_CHAT_MODEL":
            continue
        if not re.fullmatch(rb"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", value):
            raise ReconnectError("MODEL_SETTING_NOT_INSPECTABLE")
        model = value.decode("ascii")
        if model not in models:
            models.append(model)
    return models


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ReconnectError("MODEL_METADATA_REDIRECT_REJECTED", httpStatus=code)


def check_models(key: str, models: list[str], opener=None) -> int:
    client = opener or build_opener(NoRedirect())
    count = 0
    for model in models:
        count += 1
        request = Request("https://api.openai.com/v1/models/" + quote(model, safe=""), headers={"Authorization": "Bearer " + key, "Accept": "application/json"}, method="GET")
        try:
            with client.open(request, timeout=10) as response:
                if response.status != 200:
                    raise ReconnectError("MODEL_METADATA_HTTP_ERROR", httpStatus=response.status)
                body = response.read(MAX_BODY_BYTES + 1)
                if len(body) > MAX_BODY_BYTES:
                    raise ReconnectError("MODEL_METADATA_BODY_TOO_LARGE")
            parsed = json.loads(body)
            if not isinstance(parsed, dict) or parsed.get("id") != model or parsed.get("object") != "model":
                raise ReconnectError("MODEL_METADATA_RESPONSE_INVALID")
        except HTTPError as error:
            code = {401: "EXISTING_KEY_AUTH_REJECTED", 403: "MODEL_METADATA_FORBIDDEN_RESPONSES_PERMISSION_UNKNOWN", 404: "MODEL_METADATA_NOT_FOUND", 429: "MODEL_METADATA_RATE_LIMITED"}.get(error.code, "MODEL_METADATA_HTTP_ERROR")
            error.close()
            raise ReconnectError(code, httpStatus=error.code, modelMetadataRequests=count) from None
        except (URLError, TimeoutError, OSError):
            raise ReconnectError("MODEL_METADATA_NETWORK_FAILED", modelMetadataRequests=count) from None
        except (ValueError, UnicodeError):
            raise ReconnectError("MODEL_METADATA_RESPONSE_INVALID", modelMetadataRequests=count) from None
        except ReconnectError as error:
            error.metadata["modelMetadataRequests"] = count
            raise
    return count


def private_write(path: Path, raw: bytes, owner=(0, 0)):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.fchown(fd, *owner)
        with os.fdopen(fd, "wb", closefd=False) as output:
            output.write(raw)
            output.flush()
            os.fsync(fd)
    finally:
        os.close(fd)


def reconnect(path: Path, key: str, out: Path, *, check_model_access=False, owner=(0, 0), opener=None):
    encoded = check_key(key)
    with snapshot(path, owner) as (raw, before):
        entries = parse_env(raw)
        count = check_models(key, configured_models(entries), opener) if check_model_access else 0
        entry = entries[KEY_NAME]
        changed = unquote(entry.value) != encoded
        updated = raw[:entry.start] + encoded + raw[entry.end:] if changed else raw
        safe_directory(out.parent, owner)
        try:
            out.mkdir(mode=0o700)
        except FileExistsError:
            raise ReconnectError("PRIVATE_RECORD_DIRECTORY_ALREADY_EXISTS") from None
        os.chown(out, *owner)
        os.chmod(out, 0o700)
        record = {"schema": "youtopia.chat-key-reconnect.v1", "status": "EXISTING_KEY_RECONNECTED_APP_RESTART_REQUIRED" if changed else "EXISTING_KEY_ALREADY_SET_APP_NOT_RESTARTED", "target": str(path), "changedKeys": [KEY_NAME.decode()] if changed else [], "envChanged": changed,
                  "otherEnvBytesPreserved": True, "modelMetadataRequests": count, "metadataCheck": "PASSED_MODELS_METADATA_ONLY" if check_model_access else "NOT_REQUESTED", "responsesGenerationVerified": False, "keyCreated": False, "appRestarted": False, "paidApiCalls": 0, "budgetChanges": 0, "recordDirectory": str(out), "recordedAt": datetime.now(timezone.utc).isoformat()}
        temporary = None
        applied = False
        try:
            check_unchanged(path, raw, before, owner)
            if changed:
                private_write(out / "app.env.before", raw, owner)
                fd, name = tempfile.mkstemp(prefix=".app.env.key-", dir=path.parent)
                temporary = Path(name)
                try:
                    os.fchmod(fd, 0o600)
                    os.fchown(fd, owner[0], before.st_gid)
                    with os.fdopen(fd, "wb", closefd=False) as output:
                        output.write(updated)
                        output.flush()
                        os.fsync(fd)
                finally:
                    os.close(fd)
                check_unchanged(path, raw, before, owner)
                os.replace(temporary, path)
                applied = True
                temporary = None
                parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(parent_fd)
                finally:
                    os.close(parent_fd)
                with snapshot(path, owner) as (actual, _):
                    if actual != updated:
                        raise ReconnectError("ENV_POST_WRITE_VERIFICATION_FAILED", envChanged=True)
            record["previousEnvSha256"] = hashlib.sha256(raw).hexdigest()
            record["envSha256"] = hashlib.sha256(updated).hexdigest()
            private_write(out / "receipt.json", (json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n").encode(), owner)
            return record
        except ReconnectError as error:
            error.metadata["envChanged"] = applied
            raise
        except (Exception, KeyboardInterrupt):
            raise ReconnectError("PRIVATE_WRITE_FAILED", envChanged=applied) from None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


class SafeParser(argparse.ArgumentParser):
    def error(self, message):
        raise ReconnectError("INVALID_COMMAND_ARGUMENTS")


def main():
    parser = SafeParser(description="기존 키를 숨김 입력으로 공통 챗봇 설정에 다시 연결합니다. 새 키·유료 답변·앱 재시작은 수행하지 않습니다.")
    parser.add_argument("--out", type=Path, required=True, help="새 비공개 기록 디렉터리")
    parser.add_argument("--check-model-access", action="store_true", help="선택: 설정 모델 metadata GET 확인. Responses 생성 권한 검증은 아닙니다.")
    try:
        args = parser.parse_args()
        if os.geteuid() != 0:
            raise ReconnectError("ROOT_REQUIRED")
        if not args.out.is_absolute() or args.out.exists() or args.out.is_symlink():
            raise ReconnectError("FRESH_ABSOLUTE_RECORD_DIRECTORY_REQUIRED")
        safe_directory(args.out.parent)
        # Refuse unsafe configuration before prompting for any secret.
        with snapshot(ENV_PATH) as (raw, _):
            parse_env(raw)
        key = read_key()
        try:
            result = reconnect(ENV_PATH, key, args.out, check_model_access=args.check_model_access)
        finally:
            del key
        public = {name: result[name] for name in ("status", "envChanged", "changedKeys", "metadataCheck", "modelMetadataRequests", "recordDirectory", "appRestarted", "paidApiCalls")}
        print(json.dumps(public, ensure_ascii=False, sort_keys=True))
        return 0
    except ReconnectError as error:
        print(json.dumps({"status": "ERROR", "errorCode": error.code, "envChanged": error.metadata.get("envChanged", False), "appRestarted": False, "paidApiCalls": 0, **error.metadata}, sort_keys=True))
        return 2
    except (Exception, KeyboardInterrupt):
        # Never print exception messages, reprs, requests, API bodies or tracebacks.
        print(json.dumps({"status": "ERROR", "errorCode": "RECONNECT_ABORTED", "envChanged": False, "appRestarted": False, "paidApiCalls": 0}, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
