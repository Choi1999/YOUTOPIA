#!/usr/bin/env bash
# Create a separate import-only runtime. Never install into the training venv.
set -euo pipefail
umask 077

old_venv=${YOUTOPIA_OLD_VENV:-/data/youtopia-venv}
new_venv=${YOUTOPIA_OPEN_VENV:-/data/youtopia-open-models-venv}
wheelhouse=${YOUTOPIA_OPEN_MODELS_WHEELHOUSE:-}
old_python="$old_venv/bin/python"

if [ ! -x "$old_python" ]; then
  printf 'ERROR: TRAINING_PYTHON_NOT_FOUND\n' >&2
  exit 1
fi
"$old_python" -I -B - "$old_venv" "$new_venv" <<'PY'
from pathlib import Path
import sys
old, new = (Path(x).absolute() for x in sys.argv[1:])
if (not old.is_dir() or old.is_symlink() or new.exists() or new.is_symlink()
        or new.is_relative_to(old) or old.is_relative_to(new)
        or any(p.is_symlink() for p in (*old.parents, *new.parents))
        or any('\n' in str(x) or '\r' in str(x) for x in (old, new))):
    raise SystemExit('NEW_SEPARATE_REGULAR_VENV_PATH_REQUIRED')
if sys.version_info[:2] != (3, 12):
    raise SystemExit('EXPECTED_EXISTING_PYTHON_3_12')
PY

audit_dir="${new_venv}.setup-$(date -u +%Y%m%dT%H%M%S)-$$"
mkdir -m 700 "$audit_dir"
trap 'printf "별도 환경 준비 중단. 기존 환경을 업그레이드하지 않았습니다. 확인 위치: %s\n" "$audit_dir" >&2' ERR
cat > "$audit_dir/snapshot.py" <<'PY'
"""Entry points and distribution records; no CUDA/model operation."""
import hashlib
import importlib
from importlib import metadata
import json
from pathlib import Path
import sys

old = Path(sys.argv[1]).absolute()
expected = {'numpy': '2.3.5', 'torch': '2.15.0+cu132', 'transformers': '4.57.6'}
def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
result = {'old_venv': str(old), 'pyvenv_cfg_sha256': sha(old / 'pyvenv.cfg'), 'packages': {}}
for name, version in expected.items():
    module = importlib.import_module(name)
    distribution = metadata.distribution(name)
    entry = Path(module.__file__).absolute()
    record = next((Path(distribution.locate_file(x)).absolute()
                   for x in distribution.files or [] if str(x).endswith('.dist-info/RECORD')), None)
    if (str(module.__version__) != version or distribution.version != version
            or not entry.is_relative_to(old) or record is None or not record.is_relative_to(old)):
        raise SystemExit('UNCHANGED_PINNED_TRAINING_PACKAGES_REQUIRED:' + name)
    result['packages'][name] = {'version': version, 'module_path': str(entry),
        'module_sha256': sha(entry), 'record_path': str(record), 'record_sha256': sha(record)}
print(json.dumps(result, ensure_ascii=False, sort_keys=True))
PY

"$old_python" -I -B "$audit_dir/snapshot.py" "$old_venv" > "$audit_dir/before.json"
"$old_python" -I -B -m pip --isolated check > "$audit_dir/old-pip-check-before.txt"
"$old_python" -I -B -m venv "$new_venv"
chmod 700 "$new_venv"
new_python="$new_venv/bin/python"
old_site=$("$old_python" -I -B -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
new_site=$("$new_python" -I -B -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
printf '%s\n' "$old_site" > "$new_site/_youtopia_training_packages.pth"

# --target fixes all installation writes to the NEW venv, even under pip config.
# --no-deps prevents duplicate torch/numpy/transformers installation.
pip_sources=()
if [ -n "$wheelhouse" ]; then
  if [ ! -d "$wheelhouse" ]; then
    printf 'ERROR: OFFLINE_WHEELHOUSE_NOT_FOUND\n' >&2
    exit 1
  fi
  pip_sources=(--no-index --find-links "$wheelhouse")
fi
"$new_python" -I -B -m pip --isolated install --disable-pip-version-check --no-input \
  --no-cache-dir --no-deps --ignore-installed --target "$new_site" \
  "${pip_sources[@]}" onnxruntime==1.23.2 coloredlogs==15.0.1 \
  flatbuffers==25.9.23 protobuf==6.33.1 humanfriendly==10.0 \
  > "$audit_dir/install.log" 2>&1

"$old_python" -I -B "$audit_dir/snapshot.py" "$old_venv" > "$audit_dir/after-old.json"
"$new_python" -I -B "$audit_dir/snapshot.py" "$old_venv" > "$audit_dir/after-new.json"
cmp -s "$audit_dir/before.json" "$audit_dir/after-old.json" || {
  printf 'ERROR: TRAINING_ENVIRONMENT_CHANGED\n' >&2
  exit 1
}
cmp -s "$audit_dir/before.json" "$audit_dir/after-new.json" || {
  printf 'ERROR: NEW_RUNTIME_DID_NOT_REUSE_ORIGINAL_PACKAGES\n' >&2
  exit 1
}
"$old_python" -I -B -m pip --isolated check > "$audit_dir/old-pip-check-after.txt"
"$new_python" -I -B -m pip --isolated check > "$audit_dir/new-pip-check.txt"
"$new_python" -I -B - "$new_venv" "$old_venv" <<'PY' > "$audit_dir/runtime-import.json"
from importlib import metadata
import json
from pathlib import Path
import sys
import onnxruntime
import numpy
import torch
import transformers

new, old = (Path(x).absolute() for x in sys.argv[1:])
for module in (numpy, torch, transformers):
    if not Path(module.__file__).absolute().is_relative_to(old):
        raise SystemExit('ORIGINAL_TRAINING_PACKAGE_IMPORT_REQUIRED')
versions = {'onnxruntime': '1.23.2', 'coloredlogs': '15.0.1', 'flatbuffers': '25.9.23',
            'protobuf': '6.33.1', 'humanfriendly': '10.0'}
for name, expected in versions.items():
    dist = metadata.distribution(name)
    if dist.version != expected or not Path(dist.locate_file('')).absolute().is_relative_to(new):
        raise SystemExit('NEW_LOCAL_RUNTIME_DEPENDENCY_REQUIRED:' + name)
providers = onnxruntime.get_available_providers()
if 'CPUExecutionProvider' not in providers:
    raise SystemExit('CPU_ONNX_RUNTIME_PROVIDER_REQUIRED')
print(json.dumps({'status': 'IMPORT_ONLY_PASS', 'onnxruntime_version': onnxruntime.__version__,
    'available_providers': providers, 'model_inference_executed': False,
    'cuda_operation_executed': False, 'training_environment_modified': False,
    'weights_downloaded': False, 'versions': versions}, sort_keys=True))
PY
"$new_python" -I -B - "$audit_dir" "$new_venv" <<'PY'
import hashlib
import json
from pathlib import Path
import sys
root = Path(sys.argv[1])
files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.iterdir()) if p.is_file()}
with (root / 'READY.json').open('x') as stream:
    json.dump({'schema': 'review-open-model-runtime-setup-v1', 'new_venv': sys.argv[2],
        'files': files, 'model_inference_executed': False, 'cuda_operation_executed': False,
        'weights_downloaded': False, 'training_environment_modified': False}, stream, sort_keys=True)
    stream.write('\n')
print('별도 실행 환경 준비 완료:', sys.argv[2])
print('기존 환경·공유 패키지 변경 없음. import 검사만 수행했습니다.')
print('검증 영수증:', root)
PY
