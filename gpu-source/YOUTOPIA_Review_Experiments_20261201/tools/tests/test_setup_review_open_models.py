"""Run setup in real temporary venvs using synthetic offline wheels, no network/GPU."""
import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

SCRIPT = Path(__file__).resolve().parents[1] / 'setup_review_open_models.sh'


def record(files):
    stream = io.StringIO()
    writer = csv.writer(stream, lineterminator='\n')
    for name, payload in files.items():
        checksum = base64.urlsafe_b64encode(hashlib.sha256(payload).digest()).rstrip(b'=').decode()
        writer.writerow((name, 'sha256=' + checksum, len(payload)))
    return stream.getvalue().encode()


def package_files(name, version, requires=(), ort=False):
    module = name if name != 'protobuf' else 'google/protobuf'
    payload = '__version__ = ' + repr(version) + '\n'
    if ort:
        payload += 'def get_available_providers():\n    return ["CPUExecutionProvider"]\n'
    info = name.replace('-', '_') + '-' + version + '.dist-info'
    files = {module + '/__init__.py': payload.encode(),
             info + '/METADATA': ('Metadata-Version: 2.1\nName: ' + name + '\nVersion: ' + version + '\n'
                + ''.join('Requires-Dist: ' + x + '\n' for x in requires) + '\n').encode(),
             info + '/WHEEL': b'Wheel-Version: 1.0\nGenerator: synthetic-test\nRoot-Is-Purelib: true\nTag: py3-none-any\n'}
    files[info + '/RECORD'] = record(files) + (info + '/RECORD,,\n').encode()
    return files


class OpenModelsSetupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.old, self.new = self.root / 'training', self.root / 'open-models'
        self.wheels = self.root / 'wheels'; self.wheels.mkdir()
        result = subprocess.run([sys.executable, '-I', '-m', 'venv', str(self.old)], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.old_python = self.old / 'bin/python'
        self.site = Path(subprocess.check_output([self.old_python, '-I', '-c',
            'import sysconfig; print(sysconfig.get_paths()["purelib"])'], text=True).strip())
        for name, version in {'numpy': '2.3.5', 'torch': '2.15.0+cu132', 'transformers': '4.57.6',
                               'packaging': '26.4', 'sympy': '1.14.0'}.items():
            for name_in_package, payload in package_files(name, version).items():
                path = self.site / name_in_package
                path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(payload)
        versions = {'onnxruntime': '1.23.2', 'coloredlogs': '15.0.1', 'flatbuffers': '25.9.23',
                    'protobuf': '6.33.1', 'humanfriendly': '10.0'}
        for name, version in versions.items():
            requires = ('coloredlogs', 'flatbuffers', 'numpy>=1.21.6', 'packaging', 'protobuf', 'sympy') if name == 'onnxruntime' else ()
            files = package_files(name, version, requires, ort=name == 'onnxruntime')
            with zipfile.ZipFile(self.wheels / (name + '-' + version + '-py3-none-any.whl'), 'w') as archive:
                for member, payload in files.items():
                    archive.writestr(member, payload)
        self.old_files = {str(p.relative_to(self.old)): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in self.old.rglob('*') if p.is_file() and not p.is_symlink()}

    def tearDown(self):
        self.tmp.cleanup()

    def run_setup(self, **extra):
        environment = dict(os.environ, YOUTOPIA_OLD_VENV=str(self.old), YOUTOPIA_OPEN_VENV=str(self.new),
                           YOUTOPIA_OPEN_MODELS_WHEELHOUSE=str(self.wheels), **extra)
        # Isolated pip + explicit offline wheelhouse must ignore this hostile target.
        environment['PIP_TARGET'] = str(self.old / 'forbidden-target')
        return subprocess.run(['bash', str(SCRIPT)], env=environment, text=True, capture_output=True)

    def assert_old_unchanged(self):
        after = {str(p.relative_to(self.old)): hashlib.sha256(p.read_bytes()).hexdigest()
                 for p in self.old.rglob('*') if p.is_file() and not p.is_symlink()}
        self.assertEqual(self.old_files, after)
        self.assertFalse((self.old / 'forbidden-target').exists())

    def test_actual_new_venv_reuses_old_three_packages_and_installs_only_offline_runtime(self):
        result = self.run_setup()
        self.assertEqual(result.returncode, 0, result.stderr + '\n' + result.stdout)
        self.assert_old_unchanged()
        new_python = self.new / 'bin/python'
        probe = subprocess.check_output([new_python, '-I', '-B', '-c',
            'import numpy,torch,transformers,onnxruntime,json; print(json.dumps({x.__name__:x.__file__ for x in (numpy,torch,transformers,onnxruntime)}))'], text=True)
        paths = json.loads(probe)
        for name in ('numpy', 'torch', 'transformers'):
            self.assertTrue(Path(paths[name]).is_relative_to(self.old))
        self.assertTrue(Path(paths['onnxruntime']).is_relative_to(self.new))
        receipts = list(self.root.glob('open-models.setup-*'))
        self.assertEqual(len(receipts), 1)
        receipt = receipts[0]
        self.assertEqual((receipt / 'before.json').read_bytes(), (receipt / 'after-old.json').read_bytes())
        self.assertEqual((receipt / 'before.json').read_bytes(), (receipt / 'after-new.json').read_bytes())
        runtime = json.loads((receipt / 'runtime-import.json').read_text())
        self.assertFalse(runtime['model_inference_executed'])
        self.assertFalse(runtime['cuda_operation_executed'])
        self.assertEqual(runtime['available_providers'], ['CPUExecutionProvider'])
        manifest = json.loads((receipt / 'READY.json').read_text())
        for name, expected in manifest['files'].items():
            self.assertEqual(hashlib.sha256((receipt / name).read_bytes()).hexdigest(), expected)
        self.assertEqual(self.new.stat().st_mode & 0o777, 0o700)
        again = self.run_setup()
        self.assertNotEqual(again.returncode, 0)
        self.assertIn('NEW_SEPARATE_REGULAR_VENV_PATH_REQUIRED', again.stderr)
        self.assert_old_unchanged()

    def test_changed_training_version_fails_before_creating_new_environment(self):
        path = self.site / 'numpy/__init__.py'
        path.write_text('__version__ = "0.0.changed"\n')
        result = self.run_setup()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('UNCHANGED_PINNED_TRAINING_PACKAGES_REQUIRED:numpy', result.stderr)
        self.assertFalse(self.new.exists())

    def test_missing_offline_dependency_preserves_old_and_retains_failure_receipt(self):
        (self.wheels / 'onnxruntime-1.23.2-py3-none-any.whl').unlink()
        result = self.run_setup()
        self.assertNotEqual(result.returncode, 0)
        self.assert_old_unchanged()
        receipt = next(self.root.glob('open-models.setup-*'))
        self.assertTrue((receipt / 'before.json').is_file())
        self.assertTrue((receipt / 'install.log').is_file())
        self.assertFalse((receipt / 'READY.json').exists())


if __name__ == '__main__':
    unittest.main()
