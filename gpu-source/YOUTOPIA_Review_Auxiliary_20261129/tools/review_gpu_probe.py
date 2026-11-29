"""Read-only host/dependency check; no package install, disk format or downloads."""
import importlib.metadata
import importlib.util
import json
import platform
import shutil
import socket
import subprocess


def main():
    report = {'host': socket.gethostname(), 'python': platform.python_version(),
              'disk_root_free_gib': round(shutil.disk_usage('/').free / 2**30, 1)}
    for name, command in [('gpu', ['nvidia-smi', '--query-gpu=name,memory.total,driver_version', '--format=csv,noheader']),
                          ('storage', ['lsblk', '-o', 'NAME,SIZE,TYPE,FSTYPE,MOUNTPOINTS'])]:
        try:
            proc = subprocess.run(command, capture_output=True, text=True, timeout=10, check=False)
            report[name] = {'exit_code': proc.returncode, 'output': proc.stdout.strip()[:4000]}
        except (OSError, subprocess.TimeoutExpired):
            report[name] = {'status': 'UNAVAILABLE'}
    report['packages'] = {}
    for name in ('torch', 'transformers', 'numpy', 'scikit-learn', 'safetensors'):
        try:
            report['packages'][name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            report['packages'][name] = None
    if importlib.util.find_spec('torch'):
        try:
            import torch
            report['torch_cuda_build'] = torch.version.cuda
            report['torch_cuda_available'] = torch.cuda.is_available()
            if report['torch_cuda_available']:
                report['cuda_small_allocation'] = torch.zeros((8, 8), device='cuda').sum().item() == 0
        except Exception as exc:
            report['torch_probe_error'] = type(exc).__name__
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
