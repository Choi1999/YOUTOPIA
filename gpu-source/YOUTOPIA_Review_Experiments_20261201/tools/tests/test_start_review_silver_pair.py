"""Launcher sequencing, sealed smoke gating, persistent locking and failure stops."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / 'start_review_silver_pair.sh'


@unittest.skipUnless(shutil.which('flock'), 'Linux flock is required by the launcher')
class SilverLauncherTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='silver launcher ')
        self.root = Path(self.temporary.name)
        self.run = self.root / 'run'
        self.release = self.root / 'released'
        self.calls = self.root / 'calls.jsonl'
        self.lock = self.root / 'gpu.lock'
        self.shim = self.root / 'python-shim'
        self.shim.write_text('#!' + sys.executable + '\n' + '''
import json, os, pathlib, sys, time
args = sys.argv
if '--stage' in args:
    stage = args[args.index('--stage') + 1]
    root = pathlib.Path(args[args.index('--out') + 1])
else:
    stage = 'release'
    root = pathlib.Path(args[args.index('--output-dir') + 1])
with open(os.environ['SILVER_TEST_CALLS'], 'a') as stream:
    stream.write(json.dumps({'stage': stage, 'require_smoke': '--require-smoke' in args}) + '\\n')
if stage == os.environ.get('SILVER_TEST_FAIL_STAGE'):
    raise SystemExit(7)
if stage == os.environ.get('SILVER_TEST_BLOCK_STAGE'):
    pathlib.Path(os.environ['SILVER_TEST_BLOCK_MARKER']).write_text('locked')
    deadline = time.monotonic() + 5
    gate = pathlib.Path(os.environ['SILVER_TEST_UNBLOCK'])
    while not gate.exists() and time.monotonic() < deadline:
        time.sleep(.02)
    if not gate.exists():
        raise SystemExit(9)
if stage == 'release':
    root.mkdir()
    (root / 'READY.json').write_text('{}')
if stage == 'prepare':
    root.mkdir()
    (root / 'run.json').write_text('{}')
if stage == 'smoke':
    (root / 'smoke.CLAIM.json').write_text('{}')
    (root / 'smoke').mkdir()
    (root / 'smoke/READY.json').write_text('{}')
    (root / 'smoke/report.json').write_text('{"status":"PASS"}')
if stage == 'check' and '--require-smoke' in args:
    report = root / 'smoke/report.json'
    if (not (root / 'smoke/READY.json').is_file() or not report.is_file()
            or json.loads(report.read_text()).get('status') != 'PASS'):
        raise SystemExit(11)
if stage == 'silver':
    (root / 'silver.CLAIM.json').write_text('{}')
    (root / 'silver').mkdir()
if stage == 'human':
    (root / 'human.CLAIM.json').write_text('{}')
    (root / 'model').mkdir()
''')
        self.shim.chmod(0o700)
        self.environment = dict(os.environ, YOUTOPIA_SILVER_PYTHON=str(self.shim),
            YOUTOPIA_SILVER_RUN=str(self.run), YOUTOPIA_SILVER_RELEASE=str(self.release),
            YOUTOPIA_SILVER_LOCK=str(self.lock), SILVER_TEST_CALLS=str(self.calls))

    def tearDown(self):
        self.temporary.cleanup()

    def launch(self, mode, **environment):
        return subprocess.run(['bash', str(SCRIPT), mode], env=dict(self.environment, **environment),
                              text=True, capture_output=True, timeout=10)

    def records(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()] if self.calls.exists() else []

    def stages(self):
        return [row['stage'] for row in self.records()]

    def await_worker(self):
        exit_file = self.run / 'train-launch/exit_code'
        deadline = time.monotonic() + 7
        while not exit_file.exists() and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertTrue(exit_file.exists(), 'background worker did not finish')
        return int(exit_file.read_text())

    def seed_smoke(self):
        (self.run / 'smoke').mkdir(parents=True)
        (self.run / 'run.json').write_text('{}')
        (self.run / 'smoke/READY.json').write_text('{}')
        (self.run / 'smoke/report.json').write_text('{"status":"PASS"}')

    def test_probe_releases_then_prepares_checks_smokes_without_long_training(self):
        result = self.launch('smoke')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.stages(), ['release', 'prepare', 'check', 'smoke'])
        self.assertFalse((self.run / 'train-launch').exists())
        again = self.launch('smoke')
        self.assertEqual(again.returncode, 2)
        self.assertEqual(self.stages(), ['release', 'prepare', 'check', 'smoke'])

    def test_prepared_unprobed_run_and_sealed_release_can_continue(self):
        self.release.mkdir(); (self.release / 'READY.json').write_text('{}')
        self.run.mkdir(); (self.run / 'run.json').write_text('{}')
        result = self.launch('smoke')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.stages(), ['check', 'smoke'])

    def test_incomplete_release_and_failed_release_are_preserved(self):
        self.release.mkdir()
        result = self.launch('smoke')
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.run.exists())
        self.assertEqual(self.stages(), [])
        self.release.rmdir()
        result = self.launch('smoke', SILVER_TEST_FAIL_STAGE='release')
        self.assertEqual(result.returncode, 7)
        self.assertEqual(self.stages(), ['release'])
        self.assertFalse(self.run.exists())

    def test_failed_check_never_reaches_probe(self):
        result = self.launch('smoke', SILVER_TEST_FAIL_STAGE='check')
        self.assertEqual(result.returncode, 7)
        self.assertEqual(self.stages(), ['release', 'prepare', 'check'])
        self.assertFalse((self.run / 'smoke').exists())

    def test_unsealed_or_failed_probe_cannot_detach_training(self):
        self.seed_smoke()
        (self.run / 'smoke/READY.json').unlink()
        result = self.launch('train')
        self.assertEqual(result.returncode, 11)
        self.assertEqual(self.records(), [{'stage': 'check', 'require_smoke': True}])
        self.assertFalse((self.run / 'train-launch').exists())
        (self.run / 'smoke/READY.json').write_text('{}')
        (self.run / 'smoke/report.json').write_text('{"status":"FAILED"}')
        result = self.launch('train')
        self.assertEqual(result.returncode, 11)
        self.assertFalse((self.run / 'train-launch').exists())

    def test_failed_silver_records_exit_without_human_or_compare(self):
        self.seed_smoke()
        result = self.launch('train', SILVER_TEST_FAIL_STAGE='silver')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.await_worker(), 7)
        self.assertEqual(self.stages(), ['check', 'check', 'silver'])
        self.assertTrue(all(row['require_smoke'] for row in self.records() if row['stage'] == 'check'))
        self.assertEqual(self.launch('train').returncode, 2)
        self.assertEqual(self.stages(), ['check', 'check', 'silver'])

    def test_successful_worker_preserves_phase_order_and_single_launch(self):
        self.seed_smoke()
        result = self.launch('train')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.await_worker(), 0)
        self.assertEqual(self.stages(), ['check', 'check', 'silver', 'human', 'compare'])
        status = self.launch('status')
        self.assertEqual(status.returncode, 0)
        self.assertIn('0', status.stdout)
        self.assertEqual(self.launch('train').returncode, 2)
        self.assertEqual(self.stages(), ['check', 'check', 'silver', 'human', 'compare'])

    def test_gpu_lock_stays_held_after_parent_returns_until_worker_finishes(self):
        self.seed_smoke()
        marker, gate = self.root / 'blocked', self.root / 'unblock'
        result = self.launch('train', SILVER_TEST_BLOCK_STAGE='silver',
            SILVER_TEST_BLOCK_MARKER=str(marker), SILVER_TEST_UNBLOCK=str(gate))
        self.assertEqual(result.returncode, 0, result.stderr)
        deadline = time.monotonic() + 3
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertTrue(marker.exists())
        competing = subprocess.run(['flock', '-n', str(self.lock), 'true'], timeout=3)
        self.assertNotEqual(competing.returncode, 0)
        self.assertEqual(self.launch('smoke').returncode, 2)
        gate.write_text('continue')
        self.assertEqual(self.await_worker(), 0)
        available = subprocess.run(['flock', '-n', str(self.lock), 'true'], timeout=3)
        self.assertEqual(available.returncode, 0)


if __name__ == '__main__':
    unittest.main()
