"""Detached human-only launch, smoke gating, failure stops and shared lock."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'start_review_precision_pair.sh'


@unittest.skipUnless(shutil.which('flock'), 'Linux flock is required')
class PrecisionLauncherTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='precision launcher ')
        self.root = Path(self.temporary.name)
        self.run = self.root / 'candidate'
        self.source = self.root / 'sealed V2'
        self.source.mkdir()
        (self.source / 'unchanged').write_text('original')
        self.calls = self.root / 'calls.jsonl'
        self.lock = self.root / 'shared-training.lock'
        self.shim = self.root / 'python shim'
        self.shim.write_text('#!' + sys.executable + '\n' + '''
import json, os, pathlib, sys, time
args = sys.argv
stage = args[args.index('--stage') + 1] if '--stage' in args else 'diagnose'
with open(os.environ['PRECISION_TEST_CALLS'], 'a') as stream:
    stream.write(json.dumps({'stage': stage, 'require_smoke': '--require-smoke' in args,
        'candidate': '--candidate-run' in args, 'silver_stage': 'silver' in args}) + '\\n')
if stage == os.environ.get('PRECISION_TEST_FAIL_STAGE'):
    raise SystemExit(7)
if stage == os.environ.get('PRECISION_TEST_BLOCK_STAGE'):
    pathlib.Path(os.environ['PRECISION_TEST_BLOCK_MARKER']).write_text('locked')
    deadline = time.monotonic() + 5
    gate = pathlib.Path(os.environ['PRECISION_TEST_UNBLOCK'])
    while not gate.exists() and time.monotonic() < deadline:
        time.sleep(.02)
    if not gate.exists():
        raise SystemExit(9)
if '--out' in args:
    root = pathlib.Path(args[args.index('--out') + 1])
    if stage == 'prepare':
        root.mkdir()
        (root / 'run.json').write_text('{}')
    if stage == 'check' and '--require-smoke' in args:
        if not (root / 'smoke/READY.json').is_file():
            raise SystemExit(11)
    if stage == 'smoke':
        (root / 'smoke.CLAIM.json').write_text('{}')
        (root / 'smoke').mkdir()
        (root / 'smoke/READY.json').write_text('{}')
    if stage == 'train':
        (root / 'train.CLAIM.json').write_text('{}')
        (root / 'model').mkdir()
''')
        self.shim.chmod(0o700)
        self.environment = dict(os.environ, YOUTOPIA_PRECISION_PYTHON=str(self.shim),
            YOUTOPIA_PRECISION_SOURCE=str(self.source), YOUTOPIA_PRECISION_RUN=str(self.run),
            YOUTOPIA_PRECISION_LOCK=str(self.lock), PRECISION_TEST_CALLS=str(self.calls))

    def tearDown(self):
        self.assertEqual((self.source / 'unchanged').read_text(), 'original')
        self.temporary.cleanup()

    def launch(self, mode, **environment):
        return subprocess.run(['bash', str(SCRIPT), mode], env=dict(self.environment, **environment),
            text=True, capture_output=True, timeout=10)

    def records(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()] if self.calls.exists() else []

    def stages(self):
        return [row['stage'] for row in self.records()]

    def await_worker(self):
        path = self.run / 'train-launch/exit_code'
        deadline = time.monotonic() + 7
        while not path.exists() and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertTrue(path.exists(), 'worker did not finish')
        return int(path.read_text())

    def seed_smoke(self):
        (self.run / 'smoke').mkdir(parents=True)
        (self.run / 'run.json').write_text('{}')
        (self.run / 'smoke/READY.json').write_text('{}')

    def test_diagnostic_is_read_only_and_never_launches_training(self):
        result = self.launch('diagnose')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.stages(), ['diagnose'])
        self.assertFalse(self.run.exists())
        self.assertFalse(self.lock.exists())

    def test_probe_prepares_checks_and_probes_without_silver_training(self):
        result = self.launch('smoke')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.stages(), ['prepare', 'check', 'smoke'])
        self.assertTrue(all(not row['silver_stage'] for row in self.records()))
        self.assertFalse((self.run / 'train-launch').exists())
        self.assertEqual(self.launch('smoke').returncode, 2)
        self.assertEqual(self.stages(), ['prepare', 'check', 'smoke'])

    def test_failed_check_stops_before_probe(self):
        result = self.launch('smoke', PRECISION_TEST_FAIL_STAGE='check')
        self.assertEqual(result.returncode, 7)
        self.assertEqual(self.stages(), ['prepare', 'check'])

    def test_unprobed_run_cannot_launch_training(self):
        self.run.mkdir()
        result = self.launch('train')
        self.assertEqual(result.returncode, 11)
        self.assertFalse((self.run / 'train-launch').exists())

    def test_worker_success_and_double_launch_protection(self):
        self.seed_smoke()
        result = self.launch('train')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.await_worker(), 0)
        self.assertEqual(self.stages(), ['check', 'check', 'train', 'compare', 'diagnose'])
        self.assertTrue(self.records()[-1]['candidate'])
        self.assertEqual(self.launch('train').returncode, 2)
        self.assertIn('종료 코드: 0', self.launch('status').stdout)

    def test_training_failure_keeps_exit_without_compare_or_diagnostic(self):
        self.seed_smoke()
        self.assertEqual(self.launch('train', PRECISION_TEST_FAIL_STAGE='train').returncode, 0)
        self.assertEqual(self.await_worker(), 7)
        self.assertEqual(self.stages(), ['check', 'check', 'train'])
        self.assertEqual(self.launch('train').returncode, 2)

    def test_gpu_lock_is_inherited_until_detached_worker_finishes(self):
        self.seed_smoke()
        marker, gate = self.root / 'blocked', self.root / 'unblock'
        result = self.launch('train', PRECISION_TEST_BLOCK_STAGE='train',
            PRECISION_TEST_BLOCK_MARKER=str(marker), PRECISION_TEST_UNBLOCK=str(gate))
        self.assertEqual(result.returncode, 0, result.stderr)
        deadline = time.monotonic() + 3
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertTrue(marker.exists())
        locked = subprocess.run(['flock', '-n', str(self.lock), 'true'], timeout=3)
        self.assertNotEqual(locked.returncode, 0)
        gate.write_text('continue')
        self.assertEqual(self.await_worker(), 0)
        available = subprocess.run(['flock', '-n', str(self.lock), 'true'], timeout=3)
        self.assertEqual(available.returncode, 0)


if __name__ == '__main__':
    unittest.main()
