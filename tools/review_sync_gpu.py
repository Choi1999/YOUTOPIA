"""Consume the local GPU PostgreSQL inbox with a verified, existing inference worker.

Models remain in place. Private job/result folders are retained for audit; the
daemon never reclaims a claim, removes a GPU lock, trains, or calls a provider.
"""
import argparse
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import review_sync_store as sync

CONFIG_SCHEMA = 'youtopia.review-sync.gpu-config.v1'
CONFIG_FIELDS = {'schema', 'expectedModelKey', 'profilePath', 'workerPath', 'workDirectory'}
POLL_SECONDS = 10
PSQL = ('/usr/sbin/runuser', '-u', 'postgres', '--', '/usr/bin/psql',
        '-h', '/var/run/postgresql', '-U', 'postgres', '-d', 'youtopia_analyzer',
        '-X', '-w', '-qAt', '-v', 'ON_ERROR_STOP=1')


class GpuSyncError(ValueError):
    def __init__(self, code, fatal=False):
        super().__init__(code)
        self.code = code
        self.fatal = fatal


def require(condition, code, fatal=False):
    if not condition:
        raise GpuSyncError(code, fatal)


def _path(value):
    require(isinstance(value, str) and value.startswith('/') and '\x00' not in value,
            'SYNC_GPU_ABSOLUTE_PATH_REQUIRED', True)
    path = Path(value)
    require('..' not in path.parts and not path.is_symlink()
            and not any(parent.is_symlink() for parent in path.parents),
            'SYNC_GPU_REGULAR_PATH_REQUIRED', True)
    return path


def _owned(path, directory=False):
    path = _path(str(path))
    try:
        info = path.stat(follow_symlinks=False)
    except OSError:
        raise GpuSyncError('SYNC_GPU_PRIVATE_PATH_REQUIRED', True) from None
    require((stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
            and info.st_uid in (0, os.geteuid()) and not info.st_mode & 0o022,
            'SYNC_GPU_PRIVATE_PATH_REQUIRED', True)
    return path


def _read(path, maximum):
    path = _owned(path)
    require(path.stat().st_size <= maximum, 'SYNC_GPU_BOUNDED_FILE_REQUIRED', True)
    try:
        return sync.pipeline.parse(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, ValueError):
        raise GpuSyncError('SYNC_GPU_INVALID_JSON', True) from None


def load_config(path):
    config = _read(_path(path), 65536)
    require(isinstance(config, dict) and set(config) == CONFIG_FIELDS
            and config.get('schema') == CONFIG_SCHEMA,
            'SYNC_GPU_EXACT_CONFIG_REQUIRED', True)
    require(isinstance(config['expectedModelKey'], str)
            and re.fullmatch('[0-9a-f]{64}', config['expectedModelKey']),
            'SYNC_GPU_MODEL_KEY_REQUIRED', True)
    _owned(_path(config['profilePath']))
    _owned(_path(config['workerPath']))
    work = _owned(_path(config['workDirectory']), directory=True)
    require(not work.is_relative_to(HERE.parent), 'SYNC_GPU_PRIVATE_WORK_DIRECTORY_REQUIRED', True)
    return config


def safe_environment(offline=False):
    sensitive = {'OPENAI_API_KEY', 'GEMINI_API_KEY', 'GOOGLE_API_KEY', 'HF_TOKEN',
                 'HUGGING_FACE_HUB_TOKEN', 'HUGGINGFACEHUB_API_TOKEN'}
    result = {key: value for key, value in os.environ.items()
              if not key.startswith(('PG', 'DB_', 'YOUTOPIA_')) and key not in sensitive}
    if offline:
        result.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
                      HF_DATASETS_OFFLINE='1', TOKENIZERS_PARALLELISM='false')
    else:
        result['PATH'] = '/usr/sbin:/usr/bin:/sbin:/bin'
    return result


def local_sql(sql):
    require(os.geteuid() == 0, 'SYNC_GPU_ROOT_REQUIRED', True)
    try:
        result = subprocess.run(PSQL, input=sql, text=True, encoding='utf-8',
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=safe_environment(), timeout=120, check=False)
    except (OSError, subprocess.SubprocessError):
        raise GpuSyncError('SYNC_GPU_DATABASE_UNAVAILABLE') from None
    require(result.returncode == 0, 'SYNC_GPU_DATABASE_UNAVAILABLE')
    return result.stdout


@contextmanager
def quiet():
    # Inspectors may import runtime libraries. Neither their output nor an
    # exception containing model input is allowed into daemon/journal output.
    with tempfile.TemporaryFile(mode='w+', encoding='utf-8') as output:
        with redirect_stdout(output), redirect_stderr(output):
            yield


def _profile(config):
    profile = _read(config['profilePath'], 1024 * 1024)
    require(isinstance(profile, dict)
            and hashlib.sha256(sync.canonical(profile).encode()).hexdigest() == config['expectedModelKey'],
            'SYNC_GPU_MODEL_PROFILE_CHANGED', True)
    settings = profile.get('settings')
    require(isinstance(settings, dict), 'SYNC_GPU_MODEL_PROFILE_CHANGED', True)
    worker = _owned(config['workerPath'])
    require(worker.suffix == '.py' and worker.stat().st_size <= 2 * 1024 * 1024
            and hashlib.sha256(worker.read_bytes()).hexdigest() == settings.get('workerSha256'),
            'SYNC_GPU_WORKER_CHANGED', True)
    return profile


def verify_profile(config):
    profile = _profile(config)
    # Load the configured, hash-verified file, not the similarly named worker
    # imported by the queue's contract validator from this source directory.
    try:
        with quiet():
            source = _owned(config['workerPath']).read_bytes()
            require(hashlib.sha256(source).hexdigest() == profile['settings']['workerSha256'],
                    'SYNC_GPU_WORKER_CHANGED', True)
            spec = importlib.util.spec_from_file_location(
                'review_sync_pinned_' + profile['settings']['workerSha256'], config['workerPath'])
            selected = importlib.util.module_from_spec(spec)
            # Execute exactly the inspected bytes; a stale .pyc cache must not
            # substitute a different program with the same source mtime/size.
            exec(compile(source, config['workerPath'], 'exec'), selected.__dict__)
            selected.build_from_spec(profile)
    except Exception:
        raise GpuSyncError('SYNC_GPU_MODEL_ARTIFACTS_CHANGED', True) from None
    require(_profile(config) == profile, 'SYNC_GPU_MODEL_PROFILE_CHANGED', True)
    return profile


def run_worker(config, job, output, log):
    _profile(config)
    fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as captured:
        try:
            result = subprocess.run((sys.executable, '-B', config['workerPath'], '--stage', 'run',
                                     '--job', str(job), '--out', str(output)),
                                    stdin=subprocess.DEVNULL, stdout=captured, stderr=captured,
                                    env=safe_environment(offline=True), cwd=str(job.parent), check=False)
        except (OSError, subprocess.SubprocessError):
            raise GpuSyncError('SYNC_GPU_WORKER_FAILED') from None
    require(result.returncode == 0, 'SYNC_GPU_WORKER_FAILED')


class GpuWorker:
    def __init__(self, config, store, checker=verify_profile, runner=run_worker):
        self.config, self.store, self.checker, self.runner = config, store, checker, runner
        with quiet():
            self.model = self.checker(config)
        registration = store.register_model(self.model)
        require(isinstance(registration, dict)
                and registration.get('modelKey') == config['expectedModelKey']
                and registration.get('status') == 'REGISTERED', 'SYNC_GPU_MODEL_REGISTRATION_FAILED', True)

    def verify(self):
        with quiet():
            actual = self.checker(self.config)
        require(actual == self.model, 'SYNC_GPU_MODEL_PROFILE_CHANGED', True)

    def step(self):
        claim = self.store.claim_next(self.config['expectedModelKey'])
        if claim is None:
            return {'status': 'IDLE'}
        require(isinstance(claim, dict) and set(claim) == {'jobId', 'claimId', 'packet'},
                'SYNC_GPU_CLAIM_INVALID', True)
        ident, claim_id, packet = claim['jobId'], claim['claimId'], claim['packet']
        sync.job_id(ident); sync.job_id(claim_id)
        try:
            self.verify()
            require(packet.get('jobId') == ident and packet.get('modelKey') == self.config['expectedModelKey'],
                    'SYNC_GPU_JOB_IDENTITY_CHANGED')
            sync.validate_packet(packet, 'JOB')
            work = _owned(self.config['workDirectory'], directory=True)
            parent = work / ident
            if not parent.exists():
                parent.mkdir(mode=0o700)
            _owned(parent, directory=True)
            run = parent / claim_id
            require(not run.exists(), 'SYNC_GPU_CLAIM_DIRECTORY_ALREADY_EXISTS')
            run.mkdir(mode=0o700)
            job = sync.unpack_packet(packet, run / 'job')
            output = run / 'results'
            with quiet():
                self.runner(self.config, job, output, run / 'worker.log')
            results = sync.pack_folder(output, 'RESULTS')
            require(results['jobId'] == ident and results['modelKey'] == self.config['expectedModelKey'],
                    'SYNC_GPU_RESULT_IDENTITY_CHANGED')
            self.verify()
            completed = self.store.complete_job(ident, claim_id, results)
            require(isinstance(completed, dict) and completed.get('state') == 'COMPLETE'
                    and completed.get('jobId') == ident and completed.get('modelKey') == self.config['expectedModelKey'],
                    'SYNC_GPU_COMPLETION_UNCONFIRMED')
            return {'status': 'COMPLETE', 'jobId': ident}
        except Exception as error:
            code = error.code if isinstance(error, GpuSyncError) else 'SYNC_GPU_JOB_FAILED'
            try:
                failed = self.store.fail_job(ident, claim_id, code)
                require(isinstance(failed, dict) and failed.get('jobId') == ident
                        and failed.get('state') == 'FAILED' and failed.get('errorCode') == code,
                        'SYNC_GPU_FAILURE_UNCONFIRMED', True)
            except Exception:
                raise GpuSyncError('SYNC_GPU_FAILURE_UNCONFIRMED', True) from None
            if isinstance(error, GpuSyncError) and error.fatal:
                raise
            return {'status': 'FAILED', 'jobId': ident, 'errorCode': code}


def main(argv=None, store_factory=None, checker=verify_profile, runner=run_worker, sleep=time.sleep):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--once', action='store_true')
    mode.add_argument('--serve', action='store_true')
    args = parser.parse_args(argv)
    try:
        if store_factory is None:
            require(os.geteuid() == 0, 'SYNC_GPU_ROOT_REQUIRED', True)
        config = load_config(args.config)
        # Apply offline policy before runtime inspection, not when merely importing this module.
        for key in ('HF_HUB_OFFLINE', 'TRANSFORMERS_OFFLINE', 'HF_DATASETS_OFFLINE'):
            os.environ[key] = '1'
        os.environ['TOKENIZERS_PARALLELISM'] = 'false'
        store = store_factory() if store_factory else sync.SyncStore(local_sql)
        worker = GpuWorker(config, store, checker, runner)
        while True:
            result = worker.step()
            print(sync.canonical(result), flush=True)
            if args.once:
                return 2 if result['status'] == 'FAILED' else 0
            sleep(POLL_SECONDS)
    except Exception as error:
        code = error.code if isinstance(error, GpuSyncError) else 'SYNC_GPU_STARTUP_OR_STORE_FAILED'
        print(json.dumps({'status': 'ERROR', 'errorCode': code}, separators=(',', ':')), flush=True)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
