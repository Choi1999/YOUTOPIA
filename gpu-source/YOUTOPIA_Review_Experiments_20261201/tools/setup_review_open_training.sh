#!/usr/bin/env bash
# New QLoRA runtime only. Original training/inference venvs are never install targets.
set -euo pipefail
umask 077
old_venv=${YOUTOPIA_OLD_VENV:-/data/youtopia-venv}
new_venv=${YOUTOPIA_OPEN_TRAINING_VENV:-/data/youtopia-open-training-venv}
wheelhouse=${YOUTOPIA_OPEN_TRAINING_WHEELHOUSE:-}
old_python="$old_venv/bin/python"
test -x "$old_python" || { printf 'ERROR: ORIGINAL_PYTHON_NOT_FOUND\n' >&2; exit 1; }
"$old_python" -I -B - "$old_venv" "$new_venv" <<'PY'
from pathlib import Path
import sys
old, new = (Path(x).absolute() for x in sys.argv[1:])
if (sys.version_info[:2] != (3, 12) or not old.is_dir() or old.is_symlink()
        or new.exists() or new.is_symlink() or new.is_relative_to(old) or old.is_relative_to(new)
        or any(p.is_symlink() for p in (*old.parents, *new.parents))
        or any('\n' in str(x) or '\r' in str(x) for x in (old, new))):
    raise SystemExit('NEW_SEPARATE_PY312_TRAINING_VENV_REQUIRED')
PY
audit_dir="${new_venv}.setup-$(date -u +%Y%m%dT%H%M%S)-$$"
mkdir -m 700 "$audit_dir"
trap 'printf "QLoRA 환경 준비 중단. 원래 환경 설치는 변경하지 않았습니다. 기록: %s\n" "$audit_dir" >&2' ERR
cat > "$audit_dir/snapshot.py" <<'PY'
import hashlib
import importlib
from importlib import metadata
import json
from pathlib import Path
import sys
old = Path(sys.argv[1]).absolute()
def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
expected = {'numpy':'2.3.5', 'torch':'2.15.0+cu132', 'transformers':'4.57.6'}
result = {'old_venv':str(old), 'pyvenv_cfg_sha256':sha(old/'pyvenv.cfg'), 'packages':{}}
for name, version in expected.items():
    module = importlib.import_module(name)
    dist = metadata.distribution(name)
    entry = Path(module.__file__).absolute()
    record = next((Path(dist.locate_file(x)).absolute() for x in dist.files or []
                   if str(x).endswith('.dist-info/RECORD')), None)
    if (str(module.__version__) != version or dist.version != version
            or not entry.is_relative_to(old) or record is None or not record.is_relative_to(old)):
        raise SystemExit('UNCHANGED_ORIGINAL_PACKAGES_REQUIRED:'+name)
    result['packages'][name] = {'version':version, 'module_path':str(entry),
        'module_sha256':sha(entry), 'record_path':str(record), 'record_sha256':sha(record)}
print(json.dumps(result, sort_keys=True))
PY
"$old_python" -I -B "$audit_dir/snapshot.py" "$old_venv" > "$audit_dir/before.json"
"$old_python" -I -B -m pip --isolated check > "$audit_dir/old-pip-before.txt"
"$old_python" -I -B -m venv "$new_venv"
chmod 700 "$new_venv"
new_python="$new_venv/bin/python"
old_site=$("$old_python" -I -B -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
new_site=$("$new_python" -I -B -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
printf '%s\n' "$old_site" > "$new_site/_youtopia_original_packages.pth"
pip_sources=()
if [ -n "$wheelhouse" ]; then
  test -d "$wheelhouse" || { printf 'ERROR: OFFLINE_WHEELHOUSE_NOT_FOUND\n' >&2; exit 1; }
  pip_sources=(--no-index --find-links "$wheelhouse")
fi
# Explicit --target plus --isolated makes environment PIP_TARGET/config unable to touch old venvs.
"$new_python" -I -B -m pip --isolated install --disable-pip-version-check --no-input \
  --no-cache-dir --no-deps --ignore-installed --target "$new_site" \
  "${pip_sources[@]}" peft==0.17.1 accelerate==1.11.0 bitsandbytes==0.48.2 psutil==7.1.3 \
  > "$audit_dir/install.log" 2>&1
"$old_python" -I -B "$audit_dir/snapshot.py" "$old_venv" > "$audit_dir/after-old.json"
"$new_python" -I -B "$audit_dir/snapshot.py" "$old_venv" > "$audit_dir/after-new.json"
cmp -s "$audit_dir/before.json" "$audit_dir/after-old.json" || { printf 'ERROR: ORIGINAL_ENV_CHANGED\n' >&2; exit 1; }
cmp -s "$audit_dir/before.json" "$audit_dir/after-new.json" || { printf 'ERROR: ORIGINAL_PACKAGE_REUSE_FAILED\n' >&2; exit 1; }
"$old_python" -I -B -m pip --isolated check > "$audit_dir/old-pip-after.txt"
"$new_python" -I -B -m pip --isolated check > "$audit_dir/new-pip-check.txt"
# Wheel0.48.2 contains CUDA13.0, not13.2. Select this explicitly, never silently fall back.
export BNB_CUDA_VERSION=130
printf 'export BNB_CUDA_VERSION=130\n' > "$new_venv/runtime.env"
"$new_python" -I -B - "$new_venv" "$old_venv" <<'PY' > "$audit_dir/runtime-import.json"
from importlib import metadata
import importlib.util
import json
import os
from pathlib import Path
import sys
import numpy, torch, transformers
import peft, accelerate, psutil
new, old = (Path(x).absolute() for x in sys.argv[1:])
versions = {'peft':'0.17.1', 'accelerate':'1.11.0', 'bitsandbytes':'0.48.2', 'psutil':'7.1.3'}
for module in (numpy, torch, transformers):
    if not Path(module.__file__).absolute().is_relative_to(old):
        raise SystemExit('ORIGINAL_PACKAGE_IMPORT_REQUIRED')
for name, expected in versions.items():
    dist = metadata.distribution(name)
    if dist.version != expected or not Path(dist.locate_file('')).absolute().is_relative_to(new):
        raise SystemExit('NEW_LOCAL_RUNTIME_DEPENDENCY_REQUIRED:'+name)
bnb = importlib.util.find_spec('bitsandbytes')
library = Path(bnb.origin).parent/'libbitsandbytes_cuda130.so'
if not library.is_file() or library.is_symlink() or not library.is_relative_to(new):
    raise SystemExit('PINNED_CUDA130_BITSANDBYTES_KERNEL_REQUIRED')
print(json.dumps({'status':'IMPORTS_AND_CUDA_KERNEL_FILE_VERIFIED', 'versions':versions,
    'bnb_cuda_version':os.environ['BNB_CUDA_VERSION'], 'bnb_kernel':str(library),
    'bnb_kernel_sha256':__import__('hashlib').sha256(library.read_bytes()).hexdigest(),
    'bnb_override_reason':'pinned wheel provides CUDA13.0 kernel; installed torch uses CUDA13.2',
    'gpu_4bit_runtime_probed':False, 'cuda_operation_executed':False,
    'model_inference_executed':False, 'weights_downloaded':False,
    'requires_actual_cuda_smoke':True}, sort_keys=True))
PY
"$new_python" -I -B - "$audit_dir" "$new_venv" <<'PY'
import hashlib, json
from pathlib import Path
import sys
root = Path(sys.argv[1])
files = {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.iterdir()) if p.is_file()}
with (root/'READY.json').open('x') as stream:
    json.dump({'schema':'review-open-training-runtime-setup-v1', 'new_venv':sys.argv[2],
        'files':files, 'original_environment_modified':False, 'gpu_4bit_runtime_probed':False,
        'bnb_cuda_version':'130', 'model_downloaded':False, 'paid_api_calls':0}, stream, sort_keys=True)
    stream.write('\n')
print('QLoRA 별도 실행 환경 준비 완료:',sys.argv[2])
print('기존 환경·모델 변경 없음. 실제 4bit GPU 학습은 smoke 단계에서 확인합니다.')
print('실행 전 source '+sys.argv[2]+'/runtime.env')
print('검증 기록:',root)
PY
