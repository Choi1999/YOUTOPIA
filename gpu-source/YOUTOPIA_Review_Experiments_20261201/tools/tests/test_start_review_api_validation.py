"""API launcher uses explicit billing gates, isolated threads, and its own lock."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / 'start_review_api_validation.sh'


@unittest.skipUnless(shutil.which('flock'), 'Linux flock is required by the launcher')
class APIValidationLauncherTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='api launcher ')
        self.root = Path(self.temporary.name)
        self.run = self.root / 'run'
        self.calls = self.root / 'calls.jsonl'
        self.lock = self.root / 'api-only.lock'
        self.shim = self.root / 'python-shim'
        self.shim.write_text('#!' + sys.executable + '\n' + '''
import json, os, pathlib, sys, time
args = sys.argv
stage = args[args.index('--stage') + 1] if '--stage' in args else 'compare'
root = pathlib.Path(args[args.index('--out') + 1])
record = {'stage': stage, 'require_keys': '--require-keys' in args,
          'allow_live_arg': '--allow-live' in args,
          'live_environment': os.environ.get('YOUTOPIA_REVIEW_API_ALLOW_LIVE'),
          'cuda': os.environ.get('CUDA_VISIBLE_DEVICES'),
          'omp': os.environ.get('OMP_NUM_THREADS'), 'blas': os.environ.get('OPENBLAS_NUM_THREADS')}
with open(os.environ['API_TEST_CALLS'], 'a') as stream:
    stream.write(json.dumps(record) + '\\n')
if stage == 'check' and '--require-keys' in args:
    if not os.environ.get('OPENAI_API_KEY') or not os.environ.get('GEMINI_API_KEY'):
        raise SystemExit(17)
if stage == os.environ.get('API_TEST_FAIL_STAGE'):
    raise SystemExit(7)
if stage == os.environ.get('API_TEST_BLOCK_STAGE'):
    pathlib.Path(os.environ['API_TEST_BLOCK_MARKER']).write_text('locked')
    deadline = time.monotonic() + 5
    gate = pathlib.Path(os.environ['API_TEST_UNBLOCK'])
    while not gate.exists() and time.monotonic() < deadline:
        time.sleep(.02)
    if not gate.exists():
        raise SystemExit(9)
if stage == 'prepare':
    root.mkdir()
    (root / 'run.json').write_text('{}')
if stage == 'run':
    if '--allow-live' not in args or os.environ.get('YOUTOPIA_REVIEW_API_ALLOW_LIVE') != '1':
        raise SystemExit(18)
    if os.environ.get('API_TEST_UNKNOWN_REQUEST') == '1':
        raise SystemExit(42)
    (root / 'COMPLETE.json').write_text('{"api_calls":396}')
if stage == 'compare':
    if root.exists():
        raise SystemExit(23)
    root.mkdir()
    (root / 'comparison.json').write_text('{}')
print(json.dumps({'stage': stage, 'status': 'PASS'}))
''')
        self.shim.chmod(0o700)
        self.environment = dict(os.environ, YOUTOPIA_API_PYTHON=str(self.shim),
            YOUTOPIA_API_RUN=str(self.run), YOUTOPIA_API_LOCK=str(self.lock), API_TEST_CALLS=str(self.calls),
            YOUTOPIA_REVIEW_API_ALLOW_LIVE='1', CUDA_VISIBLE_DEVICES='training-device',
            OMP_NUM_THREADS='8', OPENBLAS_NUM_THREADS='8')
        self.environment.pop('OPENAI_API_KEY', None)
        self.environment.pop('GEMINI_API_KEY', None)

    def tearDown(self):
        self.temporary.cleanup()

    def launch(self, mode, **environment):
        return subprocess.run(['bash', str(SCRIPT), mode], env=dict(self.environment, **environment),
                              text=True, capture_output=True, timeout=10)

    def records(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()] if self.calls.exists() else []

    def stages(self):
        return [r['stage'] for r in self.records()]

    def keys(self):
        # Deliberate test strings, never real provider credentials.
        return {'OPENAI_API_KEY': 'FAKE_OPENAI_DO_NOT_LOG', 'GEMINI_API_KEY': 'FAKE_GEMINI_DO_NOT_LOG'}

    def seed_run(self):
        self.run.mkdir(); (self.run / 'run.json').write_text('{}')

    def await_worker(self):
        exit_file = self.run / 'api-launch/exit_code'
        deadline = time.monotonic() + 7
        while not exit_file.exists() and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertTrue(exit_file.exists(), 'background worker did not finish')
        return int(exit_file.read_text())

    def test_prepare_and_check_work_without_keys_and_never_enable_live_calls(self):
        result = self.launch('prepare')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.stages(), ['prepare', 'check', 'budget'])
        result = self.launch('check')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.stages(), ['prepare', 'check', 'budget', 'check', 'budget'])
        self.assertTrue(all(not r['require_keys'] and not r['allow_live_arg'] and r['live_environment'] == '0'
                            for r in self.records()))
        self.assertFalse((self.run / 'api-launch').exists())
        self.assertEqual(self.launch('prepare').returncode, 2)

    def test_missing_keys_or_invalid_budget_prevent_detaching_a_paid_run(self):
        self.seed_run()
        result = self.launch('run')
        self.assertEqual(result.returncode, 17)
        self.assertEqual(self.stages(), ['check'])
        self.assertTrue(self.records()[0]['require_keys'])
        self.assertFalse((self.run / 'api-launch').exists())
        result = self.launch('run', API_TEST_FAIL_STAGE='budget', **self.keys())
        self.assertEqual(result.returncode, 7)
        self.assertEqual(self.stages(), ['check', 'check', 'budget'])
        self.assertFalse((self.run / 'api-launch').exists())

    def test_run_enables_only_live_worker_and_never_prints_or_persists_credentials(self):
        self.seed_run()
        result = self.launch('run', **self.keys())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.await_worker(), 0)
        self.assertEqual(self.stages(), ['check', 'budget', 'check', 'run'])
        self.assertTrue(all(r['cuda'] == '' and r['omp'] == '1' and r['blas'] == '1' for r in self.records()))
        live = [r for r in self.records() if r['live_environment'] == '1']
        self.assertEqual([r['stage'] for r in live], ['run'])
        self.assertTrue(live[0]['allow_live_arg'])
        status = self.launch('status')
        self.assertEqual(status.returncode, 0)
        rendered = result.stdout + result.stderr + status.stdout + status.stderr
        for value in self.keys().values():
            self.assertNotIn(value, rendered)
            self.assertNotIn(value, '\n'.join(p.read_text() for p in self.run.rglob('*') if p.is_file()))
        self.assertEqual(self.launch('run', **self.keys()).returncode, 2)
        self.assertEqual(self.stages(), ['check', 'budget', 'check', 'run'])

    def test_unknown_prior_reservation_is_recorded_and_never_automatically_resent(self):
        self.seed_run()
        result = self.launch('run', API_TEST_UNKNOWN_REQUEST='1', **self.keys())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.await_worker(), 42)
        self.assertFalse((self.run / 'COMPLETE.json').exists())
        self.assertEqual(self.launch('run', **self.keys()).returncode, 2)
        self.assertEqual(self.stages().count('run'), 1)

    def test_gpu_training_lock_can_remain_held_while_api_worker_holds_only_api_lock(self):
        import fcntl
        self.seed_run()
        gpu_lock = self.root / 'review-training.lock'
        gpu_lock.write_text('existing training state')
        marker, gate = self.root / 'api-blocked', self.root / 'api-unblock'
        with gpu_lock.open('a+') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.launch('run', API_TEST_BLOCK_STAGE='run', API_TEST_BLOCK_MARKER=str(marker),
                                 API_TEST_UNBLOCK=str(gate), **self.keys())
            self.assertEqual(result.returncode, 0, result.stderr)
            deadline = time.monotonic() + 3
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(marker.exists())
            competing = subprocess.run(['flock', '-n', str(self.lock), 'true'], timeout=3)
            self.assertNotEqual(competing.returncode, 0)
            self.assertEqual(self.launch('check').returncode, 2)
            self.assertEqual(self.launch('status').returncode, 0)
            self.assertEqual(gpu_lock.read_text(), 'existing training state')
            self.assertEqual(self.environment['CUDA_VISIBLE_DEVICES'], 'training-device')
            gate.write_text('continue')
            self.assertEqual(self.await_worker(), 0)
        self.assertEqual(subprocess.run(['flock', '-n', str(self.lock), 'true'], timeout=3).returncode, 0)

    def test_compare_is_separate_read_only_and_creates_a_new_sibling_destination(self):
        self.seed_run()
        result = self.launch('compare')
        self.assertEqual(result.returncode, 0, result.stderr)
        again = self.launch('compare')
        self.assertEqual(again.returncode, 0, again.stderr)
        outputs = list(self.root.glob('run-comparison-*'))
        self.assertEqual(len(outputs), 2)
        self.assertTrue(all((p / 'comparison.json').exists() and not p.is_relative_to(self.run) for p in outputs))
        self.assertEqual(self.stages(), ['compare', 'compare'])
        self.assertTrue(all(not r['require_keys'] and not r['allow_live_arg'] and r['live_environment'] == '0'
                            for r in self.records()))
        self.assertFalse((self.run / 'api-launch').exists())


if __name__ == '__main__':
    unittest.main()
