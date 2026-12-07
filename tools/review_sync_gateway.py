"""Restricted SSH data gateway for the GPU inbox/outbox; never accepts SQL or commands."""
import argparse
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_db_pipeline as pipeline
import review_sync_store as storage

REQUEST_SCHEMA = 'youtopia.review-sync.request.v1'
RESPONSE_SCHEMA = 'youtopia.review-sync.response.v1'
CONFIG_SCHEMA = 'youtopia.review-sync.gpu-config.v1'
MAX_WIRE_BYTES = 192 * 1024 * 1024


def require(condition, code):
    if not condition:
        raise ValueError(code)


def read_config(path):
    path = Path(path).absolute()
    require(path.is_file() and not path.is_symlink()
            and not any(p.is_symlink() for p in path.parents), 'SYNC_REGULAR_CONFIG_REQUIRED')
    info = path.stat()
    require(info.st_uid in (0, os.geteuid()) and not stat.S_IMODE(info.st_mode) & 0o022
            and info.st_size <= 65536, 'SYNC_PROTECTED_CONFIG_REQUIRED')
    value = pipeline.parse(path.read_text())
    require(isinstance(value, dict) and set(value) == {'schema', 'expectedModelKey',
            'profilePath', 'workerPath', 'workDirectory'} and value['schema'] == CONFIG_SCHEMA,
            'SYNC_EXACT_GPU_CONFIG_REQUIRED')
    storage.model_key(value['expectedModelKey'])
    for key in ('profilePath', 'workerPath', 'workDirectory'):
        require(isinstance(value[key], str) and Path(value[key]).is_absolute(),
                'SYNC_ABSOLUTE_RUNTIME_PATH_REQUIRED')
    return value


def peer_executor(sql):
    """The restricted Linux account authenticates to the same-name local PG role."""
    env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'PGPASSFILE': '/dev/null',
           'PGCONNECT_TIMEOUT': '5', 'PGOPTIONS': '-c statement_timeout=30000'}
    try:
        result = subprocess.run(['/usr/bin/psql', '-X', '-w', '-qAt',
            '-h', '/var/run/postgresql', '-U', 'ytp_review_sync', '-d', 'youtopia_analyzer',
            '-v', 'ON_ERROR_STOP=1'], input=sql, text=True, capture_output=True,
            timeout=35, env=env, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError('SYNC_GPU_DATABASE_UNAVAILABLE') from None
    require(result.returncode == 0, 'SYNC_GPU_DATABASE_OPERATION_FAILED')
    return result.stdout


def handle_request(request, config, store):
    require(isinstance(request, dict) and request.get('schema') == REQUEST_SCHEMA,
            'SYNC_EXACT_REQUEST_REQUIRED')
    operation = request.get('operation')
    fields = {
        'MODEL': {'schema', 'operation', 'modelKey'},
        'PUT_JOB': {'schema', 'operation', 'modelKey', 'packet'},
        'STATUS': {'schema', 'operation', 'modelKey', 'jobId'},
        'GET_RESULT': {'schema', 'operation', 'modelKey', 'jobId'},
    }
    require(isinstance(operation, str) and operation in fields
            and set(request) == fields[operation], 'SYNC_OPERATION_NOT_ALLOWED')
    require(request['modelKey'] == config['expectedModelKey'], 'SYNC_SELECTED_MODEL_REQUIRED')
    if operation == 'MODEL':
        return store.get_model(request['modelKey'])
    if operation == 'PUT_JOB':
        packet = storage.validate_packet(request['packet'], 'JOB')
        require(packet['modelKey'] == request['modelKey'], 'SYNC_SELECTED_MODEL_REQUIRED')
        return store.put_job(packet)
    job_id = storage.job_id(request['jobId'])
    status = store.status(job_id)
    require(status is None or status['modelKey'] == request['modelKey'],
            'SYNC_SELECTED_MODEL_REQUIRED')
    if operation == 'STATUS' or status is None:
        return status
    return store.get_result(job_id)


def safe_code(error):
    value = str(error)
    return value if re.fullmatch('[A-Z][A-Z0-9_]{2,100}', value) else 'SYNC_GATEWAY_FAILED'


def serve(config, source, target, store, original_command):
    try:
        require(original_command == 'review-sync', 'SYNC_FORCED_COMMAND_REQUIRED')
        raw = source.read(MAX_WIRE_BYTES + 1)
        require(len(raw) <= MAX_WIRE_BYTES, 'SYNC_WIRE_SIZE_LIMIT')
        request = pipeline.parse(raw.decode('utf-8'))
        result = handle_request(request, config, store)
        response = {'schema': RESPONSE_SCHEMA, 'ok': True, 'result': result}
        code = 0
    except Exception as error:
        response = {'schema': RESPONSE_SCHEMA, 'ok': False, 'errorCode': safe_code(error)}
        code = 2
    target.write(pipeline.canonical(response) + '\n')
    target.flush()
    return code


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    args = parser.parse_args(argv)
    try:
        config = read_config(args.config)
    except Exception as error:
        print(pipeline.canonical({'schema': RESPONSE_SCHEMA, 'ok': False,
                                  'errorCode': safe_code(error)}))
        return 2
    return serve(config, sys.stdin.buffer, sys.stdout, storage.SyncStore(peer_executor),
                 os.environ.get('SSH_ORIGINAL_COMMAND', ''))


if __name__ == '__main__':
    raise SystemExit(main())
