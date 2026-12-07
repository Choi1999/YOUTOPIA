"""Generate a private native-PostgreSQL/SSH setup plan; never execute it."""
import argparse
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import shlex
import subprocess

RUNTIME_FILES = (
    'tools/review_sync_store.py', 'tools/review_sync_gateway.py',
    'tools/review_sync_gpu.py', 'tools/review_sync_main.py',
    'tools/review_sync_prepare.py', 'tools/review_db_pipeline.py',
    'tools/run_review_analysis_job.py', 'tools/collect_steam_review_corpus.py',
    'src/main/resources/review-insights-taxonomy-v06.json',
)
CONFIG_DIR = '/etc/youtopia-review-sync'
DATA_DIR = '/srv/youtopia-data/review-sync'
PEER = 'ytp_review_sync'


def require(condition, code):
    if not condition:
        raise ValueError(code)


def private_ipv4(value):
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        raise ValueError('SETUP_PRIVATE_IPV4_REQUIRED') from None
    require(address.version == 4 and address.is_private and not address.is_loopback
            and not address.is_unspecified and not address.is_multicast
            and not address.is_link_local, 'SETUP_PRIVATE_IPV4_REQUIRED')
    return str(address)


def absolute_path(value):
    require(isinstance(value, str) and re.fullmatch(r'/[A-Za-z0-9_./-]+', value)
            and '..' not in Path(value).parts and str(Path(value)) == value,
            'SETUP_SIMPLE_ABSOLUTE_PATH_REQUIRED')
    return value


def fingerprint(value):
    require(isinstance(value, str) and re.fullmatch(r'SHA256:[A-Za-z0-9+/]{43}', value),
            'SETUP_ED25519_FINGERPRINT_REQUIRED')
    return value


def verified_sources(root, sha):
    root = Path(root).absolute()
    require(re.fullmatch('[0-9a-f]{40}', sha), 'SETUP_EXACT_GIT_SHA_REQUIRED')
    require(root.is_dir() and not root.is_symlink()
            and not any(p.is_symlink() for p in root.parents), 'SETUP_REGULAR_SOURCE_REQUIRED')
    result = {}
    for name in RUNTIME_FILES:
        path = root / name
        require(path.is_file() and not path.is_symlink()
                and not any(p.is_symlink() for p in path.parents), 'SETUP_RUNTIME_FILE_REQUIRED')
        git = subprocess.run(['git', '-C', str(root), 'show', sha + ':' + name],
                             capture_output=True, timeout=20, check=False)
        raw = path.read_bytes()
        require(git.returncode == 0 and raw == git.stdout, 'SETUP_REVIEWED_GIT_BYTES_REQUIRED')
        result[name] = raw
    return root, result


VERIFY_PLAN = '''import hashlib, json, os, stat, sys
from pathlib import Path
root = Path(sys.argv[1]).absolute()
for name, digest in json.loads((root / 'checksums.json').read_text()).items():
    path = root / name
    if path.is_symlink() or any(p.is_symlink() for p in path.parents):
        raise SystemExit('SETUP_REGULAR_PLAN_REQUIRED')
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise SystemExit('SETUP_PROTECTED_PLAN_REQUIRED')
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise SystemExit('SETUP_PLAN_BYTES_CHANGED')
'''

VERIFY_HOST = '''import base64, hashlib, sys
from pathlib import Path
host, expected, source, target = sys.argv[1:]
keys = []
for line in Path(source).read_text().splitlines():
    if not line or line.startswith('#'):
        continue
    fields = line.split()
    if len(fields) != 3 or fields[0] != host or fields[1] != 'ssh-ed25519':
        raise SystemExit('SETUP_EXACT_HOST_KEY_REQUIRED')
    try:
        raw = base64.b64decode(fields[2], validate=True)
    except ValueError:
        raise SystemExit('SETUP_EXACT_HOST_KEY_REQUIRED')
    if len(raw) != 51 or raw[:19] != b'\\x00\\x00\\x00\\x0bssh-ed25519\\x00\\x00\\x00\\x20':
        raise SystemExit('SETUP_ED25519_KEY_REQUIRED')
    actual = 'SHA256:' + base64.b64encode(hashlib.sha256(raw).digest()).decode().rstrip('=')
    if actual != expected:
        raise SystemExit('SETUP_HOST_KEY_PIN_MISMATCH')
    keys.append(' '.join(fields))
if len(set(keys)) != 1:
    raise SystemExit('SETUP_SINGLE_HOST_KEY_REQUIRED')
Path(target).write_text(keys[0] + '\\n')
'''

VERIFY_PUBLIC_KEY = '''import base64, sys
from pathlib import Path
path = Path(sys.argv[1])
if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
    raise SystemExit('SETUP_PUBLIC_KEY_FILE_REQUIRED')
fields = path.read_text().strip().split()
if len(fields) not in (2, 3) or fields[0] != 'ssh-ed25519':
    raise SystemExit('SETUP_ONLY_ED25519_PUBLIC_KEY_REQUIRED')
try:
    raw = base64.b64decode(fields[1], validate=True)
except ValueError:
    raise SystemExit('SETUP_ONLY_ED25519_PUBLIC_KEY_REQUIRED')
if len(raw) != 51 or raw[:19] != b'\\x00\\x00\\x00\\x0bssh-ed25519\\x00\\x00\\x00\\x20':
    raise SystemExit('SETUP_ONLY_ED25519_PUBLIC_KEY_REQUIRED')
print(' '.join(fields[:2]))
'''


def shell_header():
    return '''#!/bin/bash
set -euo pipefail
if [ "$(id -u)" != 0 ]; then printf 'SETUP_ROOT_REQUIRED\\n'; exit 1; fi
umask 077
plan=$(cd -- "$(dirname -- "$0")" && pwd -P)
log=$(mktemp /var/log/youtopia-review-sync-setup.XXXXXXXX.log)
chmod 0600 "$log"
exec 3>&1
exec >>"$log" 2>&1
trap 'rc=$?; if [ "$rc" = 0 ]; then printf "SETUP_STAGED_UNITS_NOT_STARTED\\n" >&3; else printf "SETUP_FAILED_PRIVATE_LOG: %s\\n" "$log" >&3; fi' EXIT
/usr/bin/python3 -I -B "$plan/verify-plan.py" "$plan"
test -r /etc/os-release
. /etc/os-release
test "$ID" = ubuntu
test "$VERSION_ID" = 24.04
new_path() { test ! -e "$1" && test ! -L "$1"; }
'''


def host_check(host, code):
    return f'''/usr/bin/python3 -I -B - {shlex.quote(host)} <<'PY'
import subprocess, sys
assert sys.argv[1] in subprocess.check_output(['hostname', '-I'], text=True).split(), '{code}'
PY
'''


def stage_runtime(release):
    return f'''new_path {shlex.quote(release)}
install -d -o root -g root -m 0755 {shlex.quote(release)}
while IFS= read -r name; do
  install -d -o root -g root -m 0755 {shlex.quote(release)}/"$(dirname -- "$name")"
  install -o root -g root -m 0644 "$plan/runtime/$name" {shlex.quote(release)}/"$name"
done < "$plan/runtime-files.txt"
'''


def main_script(options, release):
    host = shlex.quote(options.gpu_host)
    pin = shlex.quote(options.gpu_host_key_sha256)
    return shell_header() + host_check(options.main_host, 'SETUP_WRONG_MAIN_HOST') + f'''new_path {CONFIG_DIR}
new_path {DATA_DIR}
new_path /etc/systemd/system/youtopia-review-sync-main.service
new_path {shlex.quote(release)}
scan=$(mktemp /run/youtopia-review-sync-host.XXXXXXXX)
pinned=$(mktemp /run/youtopia-review-sync-pin.XXXXXXXX)
timeout 15 /usr/bin/ssh-keyscan -T 5 -t ed25519 {host} > "$scan"
/usr/bin/python3 -I -B "$plan/verify-host.py" {host} {pin} "$scan" "$pinned"
# Exact host pin passes before any persistent key/config path is created.
install -d -o root -g root -m 0700 {CONFIG_DIR}
install -o root -g root -m 0600 "$pinned" {CONFIG_DIR}/known_hosts
/usr/bin/ssh-keygen -q -t ed25519 -N '' -C youtopia-review-sync -f {CONFIG_DIR}/id_ed25519
chmod 0600 {CONFIG_DIR}/id_ed25519
chmod 0644 {CONFIG_DIR}/id_ed25519.pub
install -o root -g root -m 0600 "$plan/main.json" {CONFIG_DIR}/main.json
install -d -o root -g root -m 0700 {DATA_DIR} {DATA_DIR}/jobs {DATA_DIR}/receipts
''' + stage_runtime(release) + '''install -o root -g root -m 0644 "$plan/main.service" /etc/systemd/system/youtopia-review-sync-main.service
systemctl daemon-reload
# Transfer only id_ed25519.pub once using the pinned host. No unit starts here.
'''


def gpu_script(options, release):
    command = f'/usr/bin/python3 -I -B {release}/tools/review_sync_gateway.py --config {CONFIG_DIR}/gpu.json'
    key_prefix = f'from="{options.main_host}",restrict,command="{command}" '
    paths = (options.gpu_profile_path, options.gpu_worker_path,
             options.gpu_python, options.gpu_runtime_env)
    checks = ''.join(f'test -f {shlex.quote(path)}\n' for path in paths)
    return shell_header() + host_check(options.gpu_host, 'SETUP_WRONG_GPU_HOST') + f'''test "$#" = 1
public_key=$(/usr/bin/python3 -I -B "$plan/verify-public-key.py" "$1")
new_path {CONFIG_DIR}
new_path {shlex.quote(options.gpu_work_directory)}
new_path /home/{PEER}
if getent passwd {PEER} >/dev/null; then exit 1; fi
if getent group {PEER} >/dev/null; then exit 1; fi
new_path /etc/systemd/system/youtopia-review-sync-gpu.service
new_path {shlex.quote(release)}
{checks}
if ! command -v psql >/dev/null; then
  export DEBIAN_FRONTEND=noninteractive
  timeout 1800 apt-get update
  timeout 180 apt-get -s install --no-install-recommends postgresql-16 postgresql-client-16
  timeout 1800 apt-get install -y --no-install-recommends postgresql-16 postgresql-client-16
fi
psql --version | /usr/bin/python3 -I -B -c "import sys; assert sys.stdin.read().startswith('psql (PostgreSQL) 16.'), 'SETUP_PG16_REQUIRED'"
pg() {{ /usr/sbin/runuser -u postgres -- /usr/bin/psql -X -w -qAt -h /var/run/postgresql -U postgres -d postgres -v ON_ERROR_STOP=1 "$@"; }}
# Validate an existing local-only cluster; never replace its configuration.
pg <<'SQL'
DO $guard$ BEGIN
 IF current_setting('server_version_num')::integer NOT BETWEEN 160000 AND 169999
 THEN RAISE EXCEPTION 'SETUP_PG16_REQUIRED'; END IF;
 IF current_setting('port') <> '5432' OR current_setting('listen_addresses') NOT IN ('','localhost','127.0.0.1','::1','127.0.0.1,::1')
 THEN RAISE EXCEPTION 'SETUP_LOCAL_ONLY_POSTGRES_REQUIRED'; END IF;
 IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='{PEER}')
 OR EXISTS(SELECT 1 FROM pg_database WHERE datname='youtopia_analyzer')
 THEN RAISE EXCEPTION 'SETUP_APPLICATION_DATABASE_ALREADY_EXISTS'; END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_hba_file_rules WHERE type='local' AND auth_method='peer'
 AND 'all'=ANY(database) AND 'all'=ANY(user_name))
 THEN RAISE EXCEPTION 'SETUP_EXISTING_LOCAL_PEER_RULE_REQUIRED'; END IF;
END $guard$;
SQL
''' + stage_runtime(release) + f'''install -d -o root -g root -m 0755 {CONFIG_DIR}
install -o root -g root -m 0644 "$plan/gpu.json" {CONFIG_DIR}/gpu.json
install -d -o root -g root -m 0700 {shlex.quote(options.gpu_work_directory)}
useradd --system --user-group --home-dir /home/{PEER} --no-create-home --shell /bin/sh {PEER}
# sshd reads the public key under the peer UID; root alone can replace it.
install -d -o root -g root -m 0755 /home/{PEER} /home/{PEER}/.ssh
printf '%s%s\\n' {shlex.quote(key_prefix)} "$public_key" > /home/{PEER}/.ssh/authorized_keys
chown root:root /home/{PEER}/.ssh/authorized_keys
chmod 0644 /home/{PEER}/.ssh/authorized_keys
pg <<'SQL'
CREATE ROLE {PEER} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS PASSWORD NULL;
CREATE DATABASE youtopia_analyzer OWNER postgres;
REVOKE ALL ON DATABASE youtopia_analyzer FROM PUBLIC;
GRANT CONNECT ON DATABASE youtopia_analyzer TO {PEER};
SQL
schema=$(mktemp /run/youtopia-review-sync-schema.XXXXXXXX.sql)
/usr/bin/python3 -I -B - {shlex.quote(release + '/tools')} > "$schema" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import review_sync_store
print(review_sync_store.schema_sql(peer_role='ytp_review_sync'))
PY
/usr/sbin/runuser -u postgres -- /usr/bin/psql -X -w -qAt -h /var/run/postgresql -U postgres -d youtopia_analyzer -v ON_ERROR_STOP=1 < "$schema"
/usr/sbin/runuser -u {PEER} -- /usr/bin/psql -X -w -qAt -h /var/run/postgresql -U {PEER} -d youtopia_analyzer -v ON_ERROR_STOP=1 -c 'SELECT current_user;' | grep -Fx {PEER}
install -o root -g root -m 0755 "$plan/gpu-worker.sh" {CONFIG_DIR}/gpu-worker.sh
install -o root -g root -m 0644 "$plan/gpu.service" /etc/systemd/system/youtopia-review-sync-gpu.service
systemctl daemon-reload
# No enable/start: register the verified real model before accepting jobs.
'''


def unit(description, command, dependency):
    return f'''[Unit]
Description={description}
After=network-online.target {dependency}
Wants=network-online.target
Requires={dependency}

[Service]
Type=simple
User=root
Group=root
UMask=0077
ExecStart={command}
TimeoutStartSec=infinity
StandardOutput=journal
StandardError=journal
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
'''


def build_plan(options):
    options.main_host = private_ipv4(options.main_host)
    options.gpu_host = private_ipv4(options.gpu_host)
    require(options.main_host != options.gpu_host, 'SETUP_DISTINCT_HOSTS_REQUIRED')
    fingerprint(options.gpu_host_key_sha256)
    require(re.fullmatch('[0-9a-f]{64}', options.expected_model_key), 'SETUP_MODEL_KEY_REQUIRED')
    for key in ('gpu_profile_path', 'gpu_worker_path', 'gpu_python',
                'gpu_runtime_env', 'gpu_work_directory'):
        absolute_path(getattr(options, key))
    root, sources = verified_sources(options.source_root, options.source_sha)
    out = Path(options.out).absolute()
    require(not out.exists() and not out.is_symlink() and out.parent.is_dir()
            and not any(p.is_symlink() for p in out.parents)
            and not out.is_relative_to(root), 'SETUP_NEW_PRIVATE_OUTPUT_OUTSIDE_GIT_REQUIRED')
    release = '/opt/youtopia-review-sync/releases/' + options.source_sha
    main = {'schema': 'youtopia.review-sync.main-config.v1',
            'expectedModelKey': options.expected_model_key, 'host': options.gpu_host,
            'port': 22, 'user': PEER, 'identityFile': CONFIG_DIR + '/id_ed25519',
            'knownHostsFile': CONFIG_DIR + '/known_hosts'}
    gpu = {'schema': 'youtopia.review-sync.gpu-config.v1',
           'expectedModelKey': options.expected_model_key, 'profilePath': options.gpu_profile_path,
           'workerPath': options.gpu_worker_path, 'workDirectory': options.gpu_work_directory}
    wrapper = f'''#!/bin/bash
set -euo pipefail
umask 077
source {shlex.quote(options.gpu_runtime_env)}
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_DATASETS_OFFLINE=1
export TOKENIZERS_PARALLELISM=false OMP_NUM_THREADS=2 MKL_NUM_THREADS=2
mode="${{1:---serve}}"
case "$mode" in --once|--serve) ;; *) exit 2 ;; esac
test "$#" -le 1
exec {shlex.quote(options.gpu_python)} -I -B {shlex.quote(release + '/tools/review_sync_gpu.py')} --config {CONFIG_DIR}/gpu.json "$mode"
'''
    files = {'runtime/' + name: raw for name, raw in sources.items()}
    files.update({
        'main-bootstrap.sh': main_script(options, release),
        'gpu-bootstrap.sh': gpu_script(options, release),
        'gpu-worker.sh': wrapper,
        'main.json': json.dumps(main, indent=2) + '\n',
        'gpu.json': json.dumps(gpu, indent=2) + '\n',
        'verify-plan.py': VERIFY_PLAN, 'verify-host.py': VERIFY_HOST,
        'verify-public-key.py': VERIFY_PUBLIC_KEY,
        'runtime-files.txt': '\n'.join(RUNTIME_FILES) + '\n',
        'main.service': unit('YOUTOPIA review result synchronization',
            f'/usr/bin/python3 -I -B {release}/tools/review_sync_main.py --config {CONFIG_DIR}/main.json watch --jobs {DATA_DIR}/jobs --receipts {DATA_DIR}/receipts --catalog {CONFIG_DIR}/game-catalog.json',
            'docker.service'),
        'gpu.service': unit('YOUTOPIA local GPU review inbox', CONFIG_DIR + '/gpu-worker.sh',
                            'postgresql.service'),
        'plan.json': json.dumps({'schema': 'youtopia.review-sync.setup-plan.v1',
            'sourceSha': options.source_sha, 'mainHost': options.main_host,
            'gpuHost': options.gpu_host, 'gpuHostKeySha256': options.gpu_host_key_sha256,
            'expectedModelKey': options.expected_model_key,
            'unitsStarted': False, 'installationExecuted': False}, indent=2) + '\n',
    })
    files = {name: value.encode('utf-8') if isinstance(value, str) else value
             for name, value in files.items()}
    hashes = {name: hashlib.sha256(raw).hexdigest() for name, raw in files.items()}
    files['checksums.json'] = (json.dumps(hashes, sort_keys=True, indent=2) + '\n').encode()
    out.mkdir(mode=0o700)
    for name, raw in files.items():
        path = out / name
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with path.open('xb') as stream:
            stream.write(raw)
        path.chmod(0o700 if name.endswith('.sh') else 0o600)
    return {'status': 'SETUP_PLAN_WRITTEN_NOT_EXECUTED', 'sourceSha': options.source_sha,
            'runtimeFiles': len(sources), 'output': str(out), 'unitsStarted': False}


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument('--source-root', required=True)
    result.add_argument('--source-sha', required=True)
    result.add_argument('--main-host', required=True)
    result.add_argument('--gpu-host', required=True)
    result.add_argument('--gpu-host-key-sha256', required=True)
    result.add_argument('--expected-model-key', required=True)
    result.add_argument('--gpu-profile-path', required=True)
    result.add_argument('--gpu-worker-path', required=True)
    result.add_argument('--gpu-python', required=True)
    result.add_argument('--gpu-runtime-env', required=True)
    result.add_argument('--gpu-work-directory', required=True)
    result.add_argument('--out', required=True)
    return result


def main(argv=None):
    try:
        print(json.dumps(build_plan(parser().parse_args(argv)), sort_keys=True))
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        code = str(error) if isinstance(error, ValueError) else 'SETUP_PLAN_UNAVAILABLE'
        print(json.dumps({'status': 'ERROR', 'errorCode': code}))
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

