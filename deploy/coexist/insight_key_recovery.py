"""Apply the pinned insight UI, then reconnect an existing OpenAI key.

Importing this module performs no filesystem, network or service operation.
The production entry point requires the main server's root operator and a TTY.
The only provider request is the key helper's optional model-metadata GET.
"""
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import socket
import stat
import subprocess
import tempfile
import zipfile

SOURCE = '347000dd178aebb5a0c402a068fe7b379b076481'
BASE = 'e2df28bf7fdb57b8d6b4eade8a34e765a0921025'
UI_NAME = 'YOUTOPIA_Insight_Summary_20261208'
UI_ZIP_SHA256 = '4de653e2f71618189b9c443fa9b9af2e5521de2f9e0eb4ff7a0813bdf5a3662e'
UI_ARCHIVE_SHA256 = '2599873c21544498b4b08e5688eeadd76eed595e3a8e7bd52adeb6c8d2a90acc'
UI_MANIFEST_SHA256 = '82c5067b9de3b6b6c3eead99cc1f7fd1f33cc5763d4c8e0b8edce543cdf27f71'
KEY_HELPER_SHA256 = 'd1787f6bb7c1718941f123dcdb1baade1a37241acaf476e2e66b47a0799e1fdc'
KEY_NAME = 'YOUTOPIA_CHAT_OPENAI_API_KEY'
APP_SERVICE = 'youtopia-app.service'
MAX_ZIP_BYTES = 4 * 1024 * 1024
UI_MEMBERS = {'apply.sh', 'apply_ui.py', 'release_provenance.py', 'README.txt',
              'ui-release.json', 'SHA256SUMS', 'frontend-' + SOURCE + '.tar.gz'}


def require(value, code):
    if not value:
        raise ValueError(code)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def safe_code(error):
    code = str(error)
    return code if re.fullmatch('[A-Z][A-Z0-9_]{2,100}', code) else 'RECOVERY_OPERATION_FAILED'


def secure_file(path, maximum=MAX_ZIP_BYTES):
    require(not path.is_symlink() and not any(p.is_symlink() for p in path.parents),
            'REGULAR_RECOVERY_FILE_REQUIRED')
    info = path.stat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
            and not info.st_mode & 0o077 and info.st_size <= maximum,
            'PRIVATE_RECOVERY_FILE_REQUIRED')
    return path.read_bytes()


def write_new(path, raw):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def private_records(parent):
    require(parent.is_absolute() and not parent.is_symlink()
            and not any(p.is_symlink() for p in parent.parents), 'PRIVATE_RECORD_PARENT_REQUIRED')
    info = parent.stat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
            and not info.st_mode & 0o077, 'PRIVATE_RECORD_PARENT_REQUIRED')
    folder = Path(tempfile.mkdtemp(prefix='youtopia-insight-recovery-', dir=parent))
    folder.chmod(0o700)
    return folder


def unpack_original_ui(kit, records):
    raw = secure_file(kit / (UI_NAME + '.zip'))
    require(digest(raw) == UI_ZIP_SHA256, 'ORIGINAL_UI_ZIP_PIN_MISMATCH')
    destination = records / UI_NAME
    destination.mkdir(mode=0o700)
    with zipfile.ZipFile(kit / (UI_NAME + '.zip')) as archive:
        require(archive.testzip() is None, 'UI_ZIP_CRC_FAILED')
        names = archive.namelist()
        require(len(names) == len(set(names)) == len(UI_MEMBERS)
                and set(names) == {UI_NAME + '/' + name for name in UI_MEMBERS},
                'EXACT_ORIGINAL_UI_ZIP_REQUIRED')
        total = 0
        for item in archive.infolist():
            name = PurePosixPath(item.filename)
            require(not name.is_absolute() and '..' not in name.parts
                    and not stat.S_ISLNK(item.external_attr >> 16)
                    and 0 <= item.file_size <= MAX_ZIP_BYTES,
                    'UNSAFE_UI_ZIP_MEMBER')
            total += item.file_size
            require(total <= 8 * 1024 * 1024, 'UI_ZIP_SIZE_LIMIT')
            write_new(destination / name.name, archive.read(item))
    return destination


def load_operator(kit):
    spec = importlib.util.spec_from_file_location('verified_insight_ui_operator', kit / 'apply_ui.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    require(module.BASE == BASE, 'ORIGINAL_UI_BASE_PIN_CHANGED')
    return module


def verify_live_target(root, ui, spec, manifest):
    """Allow the separately audited key change on an already active target UI."""
    ui.protected_paths(root)
    ui.unit_guard(root, ui.PIN)
    for name, expected in ui.PIN.get('news', {}).items():
        require(ui.file_hash(root / name) == expected, 'NEWS_CONFIGURATION_CHANGED')
    ui.regular(root / ui.ENV_PATH, maximum=512 * 1024, private=True)
    target = root / ui.APP / 'releases' / SOURCE
    current = root / ui.APP / 'current'
    require(current.is_symlink() and current.resolve() == target, 'RECOVERY_CURRENT_TARGET_REQUIRED')
    ui.verify_staged(target, spec, manifest)


def public_helper_summary(payload, expected_record):
    """Only enumerated status metadata may leave the key subprocess boundary."""
    require(isinstance(payload, dict), 'KEY_HELPER_OUTPUT_INVALID')
    status = payload.get('status')
    require(isinstance(status, str) and re.fullmatch('[A-Z][A-Z0-9_]{2,100}', status),
            'KEY_HELPER_OUTPUT_INVALID')
    require(type(payload.get('envChanged')) is bool and payload.get('appRestarted') is False
            and payload.get('paidApiCalls') == 0, 'KEY_HELPER_OUTPUT_INVALID')
    requests = payload.get('modelMetadataRequests')
    require((type(requests) is int and 0 <= requests <= 3)
            or (status == 'ERROR' and requests is None), 'KEY_HELPER_OUTPUT_INVALID')
    changed = payload.get('changedKeys', [])
    require(isinstance(changed, list) and len(changed) <= 1
            and all(name == KEY_NAME for name in changed), 'KEY_HELPER_OUTPUT_INVALID')
    if 'recordDirectory' in payload:
        require(payload['recordDirectory'] == str(expected_record), 'KEY_HELPER_RECORD_MISMATCH')
    result = {'status': status, 'envChanged': payload['envChanged'],
              'changedKeys': changed, 'modelMetadataRequests': requests,
              'appRestarted': False, 'paidApiCalls': 0}
    if 'errorCode' in payload:
        result['errorCode'] = safe_code(payload['errorCode'])
    metadata = payload.get('metadataCheck')
    if isinstance(metadata, str) and re.fullmatch('[A-Z][A-Z0-9_]{2,100}', metadata):
        result['metadataCheck'] = metadata
    return result


def child_environment():
    allowed = {'PATH', 'LANG', 'LC_ALL', 'HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY',
               'http_proxy', 'https_proxy', 'no_proxy', 'SSL_CERT_FILE', 'SSL_CERT_DIR',
               'REQUESTS_CA_BUNDLE', 'CURL_CA_BUNDLE'}
    result = {name: value for name, value in os.environ.items() if name in allowed}
    result['PATH'] = '/usr/sbin:/usr/bin:/sbin:/bin'
    result['LANG'] = 'C.UTF-8'
    return result


def key_runner(kit, output):
    raw = secure_file(kit / 'reconnect_chat_key.py', maximum=512 * 1024)
    require(re.fullmatch('[0-9a-f]{64}', KEY_HELPER_SHA256)
            and digest(raw) == KEY_HELPER_SHA256, 'KEY_HELPER_PIN_MISMATCH')
    result = subprocess.run(['/usr/bin/python3', '-I', '-B', str(kit / 'reconnect_chat_key.py'),
                             '--out', str(output), '--check-model-access'],
                            capture_output=True, text=True, check=False, env=child_environment())
    # Never echo or persist captured stderr, provider bodies or unexpected stdout.
    try:
        require(len(result.stdout) <= 32768, 'KEY_HELPER_OUTPUT_INVALID')
        payload = json.loads(result.stdout)
    except (ValueError, TypeError):
        raise ValueError('KEY_HELPER_OUTPUT_INVALID') from None
    return result.returncode, public_helper_summary(payload, output)


def restart_app():
    result = subprocess.run(['systemctl', 'restart', APP_SERVICE],
                            capture_output=True, text=True, timeout=90, check=False,
                            env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LANG': 'C.UTF-8'})
    require(result.returncode == 0, 'APP_RESTART_FAILED_AFTER_KEY_SETUP')


def verify_key_environment(root, ui, output, public):
    path = output / 'receipt.json'
    ui.regular(path, maximum=256 * 1024, private=True)
    receipt = ui.read_json(path)
    expected = receipt.get('envSha256')
    require(isinstance(expected, str) and re.fullmatch('[0-9a-f]{64}', expected)
            and receipt.get('target') == str(root / ui.ENV_PATH)
            and receipt.get('status') == public['status']
            and receipt.get('envChanged') is public['envChanged']
            and receipt.get('keyCreated') is False
            and receipt.get('appRestarted') is False
            and receipt.get('paidApiCalls') == 0,
            'PRIVATE_KEY_RECEIPT_INVALID')
    require(ui.file_hash(root / ui.ENV_PATH, maximum=512 * 1024, private=True) == expected,
            'ENV_CHANGED_AFTER_KEY_SETUP')


def recover(root, ui, ui_kit, records, run_key, restart=restart_app, probe=None, ui_run=None):
    probe = probe or ui.health
    run = ui_run or ui.command
    result = {'schema': 'youtopia.insight-recovery.v1', 'sourceSha': SOURCE,
              'status': 'RECOVERY_STARTED', 'uiStatus': 'NOT_CHECKED', 'keyStatus': 'NOT_STARTED',
              'uiActivationRestarted': False, 'keySetupAppRestarted': False,
              'envChanged': False, 'databaseChanges': 0, 'budgetChanges': 0,
              'callLimitChanges': 0, 'modelChanges': 0, 'generationRequests': 0,
              'paidApiCalls': 0, 'recordDirectory': str(records),
              'generatedAnswerVerified': False, 'recordingReady': False}
    phase = 'UI'
    try:
        spec, manifest, _ = ui.bundle(ui_kit, SOURCE, UI_ARCHIVE_SHA256, UI_MANIFEST_SHA256, ui.PIN)
        current = root / ui.APP / 'current'
        require(current.is_symlink(), 'CURRENT_RELEASE_SYMLINK_REQUIRED')
        base = root / ui.APP / 'releases' / BASE
        target = root / ui.APP / 'releases' / SOURCE
        already_active = current.resolve() == target
        if current.resolve() == base:
            for mode in ('check', 'stage', 'activate'):
                receipt = ui.apply(root, ui_kit, SOURCE, UI_ARCHIVE_SHA256, UI_MANIFEST_SHA256,
                                   mode, None if mode == 'check' else records / ('ui-' + mode),
                                   ui.PIN, run=run, probe=probe, restore_probe=probe)
                result['uiStatus'] = receipt['status']
                require(receipt['status'] in {'UI_RELEASE_CHECKED_NO_CHANGES', 'UI_RELEASE_STAGED',
                                             'ALREADY_STAGED_VERIFIED', 'UI_RELEASE_ACTIVE'},
                        'UI_ACTIVATION_FAILED_KEY_NOT_TOUCHED')
            result['uiActivationRestarted'] = True
        elif already_active:
            result['uiStatus'] = 'TARGET_UI_RECHECK_IN_PROGRESS'
        else:
            raise ValueError('UNEXPECTED_CURRENT_RELEASE_KEY_NOT_TOUCHED')
        verify_live_target(root, ui, spec, manifest)
        if already_active:
            result['uiStatus'] = 'ALREADY_ACTIVE_TARGET_UI_VERIFIED'
        phase = 'KEY'
        code, payload = run_key(records / 'key')
        key = public_helper_summary(payload, records / 'key')
        result['keyStatus'] = key['status']
        result['envChanged'] = key['envChanged']
        result['modelMetadataRequests'] = key['modelMetadataRequests']
        result['changedKeys'] = key['changedKeys']
        if code != 0:
            result['status'] = 'UI_READY_KEY_SETUP_NOT_COMPLETED'
            result['errorCode'] = key.get('errorCode', 'KEY_SETUP_FAILED')
        else:
            require(type(key['modelMetadataRequests']) is int
                    and 1 <= key['modelMetadataRequests'] <= 3
                    and key.get('metadataCheck') == 'PASSED_MODELS_METADATA_ONLY',
                    'MODEL_ACCESS_CHECK_REQUIRED')
            verify_key_environment(root, ui, records / 'key', key)
            phase = 'RESTART'
            # Always reload the key after a successful helper. A previous attempt
            # may have written the env but failed before restarting an active app.
            restart()
            result['keySetupAppRestarted'] = True
            phase = 'HEALTH'
            checked = probe(manifest)
            require(checked.get('publicReviewCatalog') == 'READY'
                    and checked.get('originTlsFrontendHashesVerified') is True,
                    'POST_KEY_APP_HEALTH_NOT_READY')
            verify_key_environment(root, ui, records / 'key', key)
            verify_live_target(root, ui, spec, manifest)
            result['publicChecks'] = {'publicReviewCatalog': 'READY',
                                      'originTlsFrontendHashesVerified': True}
            result['status'] = 'UI_AND_KEY_SETUP_APPLIED_ANSWER_NOT_VERIFIED'
    except KeyboardInterrupt:
        result['status'] = 'RECOVERY_CANCELLED_UI_PRESERVED'
        result['errorCode'] = 'OPERATOR_CANCELLED'
    except Exception as error:
        result['status'] = 'RECOVERY_BLOCKED_UI_STATE_PRESERVED'
        result['errorCode'] = safe_code(error)
    result['phase'] = phase
    result['recordedAt'] = datetime.now(timezone.utc).isoformat()
    write_new(records / 'receipt.json', (json.dumps(result, ensure_ascii=False, sort_keys=True) + '\n').encode())
    return result


def main():
    os.umask(0o077)
    require(os.geteuid() == 0 and socket.gethostname() == 'youtopia-main', 'MAIN_ROOT_OPERATOR_REQUIRED')
    require(os.isatty(0) and os.path.exists('/dev/tty'), 'INTERACTIVE_MAIN_SSH_REQUIRED')
    kit = Path(__file__).resolve().parent
    # Verify the helper before touching the current UI or asking for a key.
    require(digest(secure_file(kit / 'reconnect_chat_key.py', maximum=512 * 1024)) == KEY_HELPER_SHA256,
            'KEY_HELPER_PIN_MISMATCH')
    require(digest(secure_file(kit / (UI_NAME + '.zip'))) == UI_ZIP_SHA256, 'ORIGINAL_UI_ZIP_PIN_MISMATCH')
    records = private_records(Path('/root'))
    print('비공개 적용 기록: ' + str(records), flush=True)
    original = unpack_original_ui(kit, records)
    ui = load_operator(original)
    print('화면을 확인한 뒤 기존 OpenAI 키를 숨겨 입력받습니다. 생성 답변은 요청하지 않습니다.', flush=True)
    result = recover(Path('/'), ui, original, records, lambda output: key_runner(kit, output))
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result['status'] == 'UI_AND_KEY_SETUP_APPLIED_ANSWER_NOT_VERIFIED' else 2


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
        print(json.dumps({'status': 'RECOVERY_NOT_STARTED', 'errorCode': safe_code(error), 'paidApiCalls': 0}))
        raise SystemExit(2)
