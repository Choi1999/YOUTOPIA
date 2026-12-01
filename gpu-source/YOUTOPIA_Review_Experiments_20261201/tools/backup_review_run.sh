#!/usr/bin/env bash
# Snapshot a completed review run on the GPU host; never changes training files.
set -euo pipefail
export YOUTOPIA_RUN_DIR="${YOUTOPIA_RUN_DIR:-/data/youtopia-private/run-r3-sparse-20261129}"
export YOUTOPIA_CODE_DIR="${YOUTOPIA_CODE_DIR:-/data/youtopia-code/YOUTOPIA_Review_Training_r3_SparseFix_20261129}"
export YOUTOPIA_BACKUP_ROOT="${YOUTOPIA_BACKUP_ROOT:-/data/youtopia-backups}"
python_bin="${YOUTOPIA_PYTHON:-/data/youtopia-venv/bin/python}"
cd "$YOUTOPIA_CODE_DIR"
"$python_bin" -u - <<'PY'
import importlib.metadata
import os
import platform
import runpy
import subprocess
import tarfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import torch
from ml.reviews.common import file_hash, read, verify, write

run = Path(os.environ['YOUTOPIA_RUN_DIR']).resolve()
code = Path(os.environ['YOUTOPIA_CODE_DIR']).resolve()
backup_root = Path(os.environ['YOUTOPIA_BACKUP_ROOT']).resolve()
config = read(run / 'run.json')
base = Path(config['base']).resolve()
bundle = Path(config['bundle']).resolve()
for source in (run, code, base, bundle):
    if backup_root.is_relative_to(source):
        raise ValueError('BACKUP_DESTINATION_INSIDE_SOURCE')
for source in (run / 'dataset', run / 'baseline', run / 'experiment', base):
    verify(source)
code_hash = runpy.run_path(str(code / 'tools/run_review_r3.py'))['code_hash']()
if code_hash != config['code_sha256']:
    raise ValueError('RUN_CODE_CHANGED')
selection = read(run / 'experiment/selection.json')
try:
    gpu = subprocess.run(['nvidia-smi', '--query-gpu=name,driver_version,memory.total',
                          '--format=csv,noheader'], capture_output=True, text=True, timeout=10)
    gpu_description = gpu.stdout.strip() if gpu.returncode == 0 else None
except (OSError, subprocess.TimeoutExpired):
    gpu_description = None
stamp = datetime.now(ZoneInfo('Asia/Seoul')).strftime('%Y%m%d-%H%M%S-%fKST')
destination = backup_root / ('review-' + str(config['epochs']) + 'epoch-' + stamp)
destination.mkdir(parents=True, exist_ok=False)
manifest = {
    'schema': 'review-local-backup-v1', 'created_kst': stamp,
    'source_run': str(run), 'run_config': config,
    'selected_model': selection['selected_path'],
    'dataset_sha256': file_hash(run / 'dataset/READY.json'),
    'experiment_sha256': file_hash(run / 'experiment/READY.json'),
    'base_sha256': file_hash(base / 'READY.json'),
    'environment': {
        'python': platform.python_version(), 'platform': platform.platform(),
        'torch': torch.__version__, 'torch_cuda_runtime': torch.version.cuda,
        'gpu_driver': gpu_description,
        'packages': dict(sorted((d.metadata['Name'], d.version)
                                for d in importlib.metadata.distributions() if d.metadata['Name'])),
    },
    'restore_verification': 'PENDING', 'exact_training_resume_supported': False,
    'prediction_verification': 'NOT_RUN_OPTIONAL',
    'storage_scope': 'same GPU disk; not independent disaster-recovery storage',
}
write(destination / 'backup_manifest.json', manifest)
def keep(member):
    return None if any(part in ('__pycache__', '.git') for part in Path(member.name).parts) or member.name.endswith('.pyc') else member
archive = destination / 'snapshot.tar'
print('백업 대상 검증 완료. 아카이브 생성 중:', destination, flush=True)
with tarfile.open(archive, 'x') as output:
    for name, source in (('run', run), ('code', code), ('base', base), ('bundle', bundle)):
        output.add(source, arcname=name, filter=keep)
    output.add(destination / 'backup_manifest.json', arcname='backup_manifest.json')
checksum = file_hash(archive)
(destination / 'SHA256SUMS').write_text(checksum + '  snapshot.tar\n', encoding='utf-8')
(backup_root / 'LATEST_BACKUP.txt').write_text(str(destination) + '\n', encoding='utf-8')
print('백업 생성 완료:', destination)
print('크기(GiB):', round(archive.stat().st_size / 2**30, 3))
print('SHA256:', checksum)
print('다음 단계: 체크섬·복원 파일 검증. 예측 검사는 환경 변경 등 필요한 경우 별도 수행')
PY
