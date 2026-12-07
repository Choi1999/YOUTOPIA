"""Register main-DB jobs and automatically import GPU-DB results over pinned SSH."""
import argparse
from contextlib import contextmanager
import fcntl
import ipaddress
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_db_pipeline as pipeline
import review_sync_store as storage
import review_sync_gateway as gateway
import run_review_analysis_job as worker

CONFIG_SCHEMA = 'youtopia.review-sync.main-config.v1'


def require(condition, code):
    if not condition:
        raise ValueError(code)


def protected_file(path, private=False):
    path = Path(path).absolute()
    require(path.is_file() and not path.is_symlink()
            and not any(p.is_symlink() for p in path.parents), 'SYNC_REGULAR_CONFIG_REQUIRED')
    info = path.stat()
    require(info.st_uid in (0, os.geteuid()) and not stat.S_IMODE(info.st_mode) &
            (0o077 if private else 0o022), 'SYNC_PROTECTED_CONFIG_REQUIRED')
    return path


def read_config(path):
    path = protected_file(path, True)
    require(path.stat().st_size <= 65536, 'SYNC_CONFIG_SIZE_LIMIT')
    value = pipeline.read(path)
    require(isinstance(value, dict) and set(value) == {'schema', 'expectedModelKey',
            'host', 'port', 'user', 'identityFile', 'knownHostsFile'}
            and value['schema'] == CONFIG_SCHEMA, 'SYNC_EXACT_MAIN_CONFIG_REQUIRED')
    storage.model_key(value['expectedModelKey'])
    try:
        host = ipaddress.ip_address(value['host'])
    except ValueError:
        raise ValueError('SYNC_PRIVATE_IPV4_REQUIRED') from None
    require(host.version == 4 and host.is_private and not host.is_loopback
            and not host.is_unspecified and not host.is_multicast, 'SYNC_PRIVATE_IPV4_REQUIRED')
    require(type(value['port']) is int and value['port'] == 22
            and value['user'] == 'ytp_review_sync', 'SYNC_FIXED_SSH_ACCOUNT_REQUIRED')
    for name in ('identityFile', 'knownHostsFile'):
        require(isinstance(value[name], str) and Path(value[name]).is_absolute(),
                'SYNC_ABSOLUTE_TRANSPORT_PATH_REQUIRED')
        protected_file(value[name], name == 'identityFile')
    return value


class RemoteStore:
    def __init__(self, config, runner=subprocess.run):
        self.config, self.runner = config, runner

    def call(self, operation, **fields):
        cfg = self.config
        request = {'schema': gateway.REQUEST_SCHEMA, 'operation': operation,
                   'modelKey': cfg['expectedModelKey'], **fields}
        payload = pipeline.canonical(request)
        require(len(payload.encode()) <= gateway.MAX_WIRE_BYTES, 'SYNC_WIRE_SIZE_LIMIT')
        args = ['/usr/bin/ssh', '-F', '/dev/null', '-T', '-p', str(cfg['port']),
            '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', '-o', 'IdentitiesOnly=yes',
            '-o', 'StrictHostKeyChecking=yes', '-o', 'GlobalKnownHostsFile=/dev/null',
            '-o', 'UserKnownHostsFile=' + cfg['knownHostsFile'],
            '-o', 'IdentityFile=' + cfg['identityFile'], '-o', 'HostKeyAlgorithms=ssh-ed25519',
            '-o', 'ClearAllForwardings=yes', '-o', 'PasswordAuthentication=no',
            '-o', 'KbdInteractiveAuthentication=no', '-o', 'LogLevel=ERROR',
            cfg['user'] + '@' + cfg['host'], 'review-sync']
        env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}
        try:
            result = self.runner(args, input=payload, text=True, capture_output=True,
                                 timeout=120, env=env, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise RuntimeError('SYNC_TRANSPORT_UNAVAILABLE') from None
        require(len(result.stdout.encode()) <= gateway.MAX_WIRE_BYTES, 'SYNC_WIRE_SIZE_LIMIT')
        try:
            response = pipeline.parse(result.stdout)
        except (ValueError, UnicodeError):
            raise RuntimeError('SYNC_TRANSPORT_UNAVAILABLE') from None
        require(isinstance(response, dict) and response.get('schema') == gateway.RESPONSE_SCHEMA,
                'SYNC_GATEWAY_RESPONSE_REQUIRED')
        if response.get('ok') is False:
            code = response.get('errorCode', '')
            raise ValueError(code if re.fullmatch('[A-Z][A-Z0-9_]{2,100}', code)
                             else 'SYNC_GATEWAY_FAILED')
        require(result.returncode == 0 and set(response) == {'schema', 'ok', 'result'}
                and response['ok'] is True, 'SYNC_GATEWAY_RESPONSE_REQUIRED')
        return response['result']


def selected_model(remote, expected):
    spec = remote.call('MODEL')
    require(spec is not None, 'SYNC_GPU_MODEL_NOT_REGISTERED')
    require(pipeline.validate_model(spec) == expected, 'SYNC_SELECTED_MODEL_REQUIRED')
    return spec


def send_job(remote, expected, folder):
    packet = storage.pack_folder(folder, 'JOB')
    require(packet['modelKey'] == expected, 'SYNC_SELECTED_MODEL_REQUIRED')
    result = remote.call('PUT_JOB', packet=packet)
    validate_status(result, packet['jobId'], expected)
    return {'status': 'MAIN_JOB_SENT_TO_GPU_DB', 'jobId': packet['jobId'],
            'modelKey': expected, 'gpuReceipt': result}


def validate_status(value, job_id, expected):
    require(isinstance(value, dict) and set(value) ==
            {'jobId', 'modelKey', 'state', 'errorCode', 'hasResult'}
            and value['jobId'] == job_id and value['modelKey'] == expected
            and value['state'] in ('PENDING', 'RUNNING', 'COMPLETE', 'FAILED')
            and type(value['hasResult']) is bool
            and value['hasResult'] == (value['state'] == 'COMPLETE')
            and ((value['state'] == 'FAILED' and isinstance(value['errorCode'], str)
                  and re.fullmatch('[A-Z][A-Z0-9_]{2,100}', value['errorCode']))
                 or value['state'] != 'FAILED' and value['errorCode'] is None),
            'SYNC_GPU_JOB_RECEIPT_CHANGED')
    return value


def submit(remote, expected, apps, start, end, output, executor=None):
    spec = selected_model(remote, expected)
    receipt = pipeline.export_job(apps, start, end, spec, output, True, executor)
    sent = send_job(remote, expected, output)
    return {**sent, 'reviews': receipt['reviews'], 'trainingExecuted': False, 'apiRequests': 0}


def receive(remote, expected, job, catalog, output, executor=None):
    manifest, _ = worker.validate_job(job)
    require(manifest['modelKey'] == expected, 'SYNC_SELECTED_MODEL_REQUIRED')
    job_id = manifest['jobId']
    status = remote.call('STATUS', jobId=job_id)
    require(status is not None, 'SYNC_REGISTERED_GPU_JOB_REQUIRED')
    validate_status(status, job_id, expected)
    if status['state'] in ('PENDING', 'RUNNING'):
        return {'status': 'WAITING_FOR_GPU_RESULTS', 'jobId': job_id, 'gpuState': status['state']}
    require(status['state'] == 'COMPLETE' and status.get('hasResult') is True,
            'SYNC_GPU_JOB_FAILED_REVIEW_REQUIRED')
    packet = storage.validate_packet(remote.call('GET_RESULT', jobId=job_id), 'RESULTS')
    require(packet['jobId'] == job_id and packet['modelKey'] == expected,
            'SYNC_RESULT_JOB_CHANGED')
    # No operational file transfer: staging is private implementation detail.
    output = pipeline.new_directory(output)
    results = storage.unpack_packet(packet, output / 'results')
    imported = pipeline.import_results(results, job_id, output / 'import', True, executor)
    published = pipeline.publish_job(job_id, catalog, output / 'publication', True, executor)
    receipt = {'status': 'GPU_DB_RESULTS_PUBLISHED_IN_MAIN_DB', 'jobId': job_id,
               'modelKey': expected, 'packetSha256': pipeline.digest(pipeline.canonical(packet)),
               'sourceManifestSha256': pipeline.file_hash(Path(job) / 'manifest.json'),
               'statuses': imported['statuses'], 'snapshots': published['snapshots'],
               'modelTransferred': False, 'trainingExecuted': False, 'apiRequests': 0}
    pipeline.write_new(output / 'sync-receipt.json', pipeline.canonical(receipt) + '\n')
    return receipt


def watch_once(remote, expected, jobs, receipts, catalog, executor=None):
    jobs, receipts = Path(jobs).absolute(), Path(receipts).absolute()
    for folder in (jobs, receipts):
        require(folder.is_dir() and not folder.is_symlink()
                and not any(p.is_symlink() for p in folder.parents)
                and not folder.is_relative_to(Path(__file__).resolve().parent.parent),
                'SYNC_PRIVATE_STATE_DIRECTORY_REQUIRED')
    events = []
    for job in sorted(jobs.iterdir()):
        if not job.is_dir() or job.is_symlink() or not (job / 'READY.json').is_file():
            continue
        reference = pipeline.digest(str(job))
        invalid = receipts / ('input-' + reference + '.failed.json')
        if invalid.exists():
            continue
        try:
            manifest, _ = worker.validate_job(job)
            require(manifest['modelKey'] == expected, 'SYNC_SELECTED_MODEL_REQUIRED')
        except Exception as error:
            code = gateway.safe_code(error)
            pipeline.write_new(invalid, pipeline.canonical({'jobRef': reference, 'errorCode': code}) + '\n')
            events.append({'status': 'SYNC_REVIEW_REQUIRED', 'jobRef': reference, 'errorCode': code})
            continue
        job_id = storage.job_id(manifest['jobId'])
        target = receipts / job_id
        failed = receipts / (job_id + '.failed.json')
        if failed.exists():
            continue  # Ambiguous DB commits and validation failures require review.
        if target.exists():
            done = target / 'sync-receipt.json'
            if done.is_file():
                value = pipeline.read(done)
                require(value.get('jobId') == job_id and value.get('modelKey') == expected
                        and value.get('status') == 'GPU_DB_RESULTS_PUBLISHED_IN_MAIN_DB'
                        and value.get('sourceManifestSha256') == pipeline.file_hash(job / 'manifest.json'),
                        'SYNC_LOCAL_RECEIPT_CHANGED')
                continue
            pipeline.write_new(failed, pipeline.canonical({'jobId': job_id,
                'errorCode': 'SYNC_PARTIAL_IMPORT_REVIEW_REQUIRED'}) + '\n')
            events.append({'status': 'SYNC_REVIEW_REQUIRED', 'jobId': job_id})
            continue
        try:
            send_job(remote, expected, job)  # Exact-byte resend is idempotent in the GPU DB.
            events.append(receive(remote, expected, job, catalog, target, executor))
        except Exception as error:
            code = gateway.safe_code(error)
            if code != 'SYNC_TRANSPORT_UNAVAILABLE':
                pipeline.write_new(failed, pipeline.canonical({'jobId': job_id, 'errorCode': code}) + '\n')
            events.append({'status': 'SYNC_WAITING_FOR_CONNECTION' if code == 'SYNC_TRANSPORT_UNAVAILABLE'
                           else 'SYNC_REVIEW_REQUIRED', 'jobId': job_id, 'errorCode': code})
    return events


@contextmanager
def watch_lock(receipts):
    folder = Path(receipts).absolute()
    require(folder.is_dir() and not folder.is_symlink()
            and not any(p.is_symlink() for p in folder.parents), 'SYNC_PRIVATE_STATE_DIRECTORY_REQUIRED')
    descriptor = os.open(folder / '.watch.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('SYNC_MAIN_WATCH_ALREADY_RUNNING') from None
        yield
    finally:
        os.close(descriptor)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('model')
    register = commands.add_parser('submit')
    register.add_argument('--app-ids', nargs='+', type=int, required=True)
    register.add_argument('--from', dest='start', required=True)
    register.add_argument('--to', dest='end', required=True)
    register.add_argument('--out', required=True)
    resend = commands.add_parser('send'); resend.add_argument('--job', required=True)
    result = commands.add_parser('receive'); result.add_argument('--job', required=True)
    result.add_argument('--catalog', required=True); result.add_argument('--out', required=True)
    monitor = commands.add_parser('watch')
    monitor.add_argument('--jobs', required=True); monitor.add_argument('--receipts', required=True)
    monitor.add_argument('--catalog', required=True); monitor.add_argument('--once', action='store_true')
    args = parser.parse_args(argv)
    try:
        config = read_config(args.config); expected = config['expectedModelKey']; remote = RemoteStore(config)
        if args.command == 'model':
            model = selected_model(remote, expected)
            result = {'status': 'GPU_DB_MODEL_VERIFIED', 'modelKey': expected, 'family': model['family'],
                      'modelTransferred': False}
        elif args.command == 'submit':
            result = submit(remote, expected, args.app_ids, args.start, args.end, args.out)
        elif args.command == 'send':
            result = send_job(remote, expected, args.job)
        elif args.command == 'receive':
            result = receive(remote, expected, args.job, pipeline.read(args.catalog), args.out)
        else:
            with watch_lock(args.receipts):
                while True:
                    catalog = pipeline.read(protected_file(args.catalog, True))
                    pipeline.validate_catalog(catalog)
                    for event in watch_once(remote, expected, args.jobs, args.receipts, catalog):
                        print(pipeline.canonical(event), flush=True)
                    if args.once:
                        return 0
                    time.sleep(10)
        print(pipeline.canonical(result), flush=True)
        return 0
    except Exception as error:
        print(pipeline.canonical({'status': 'ERROR', 'errorCode': gateway.safe_code(error)}), flush=True)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
