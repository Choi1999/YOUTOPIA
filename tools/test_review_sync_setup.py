"""Synthetic setup plans only: no package, account, service or remote operations."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import review_sync_setup as setup


class SetupTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='review-sync-setup-test-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.repo = self.base / 'source'
        self.repo.mkdir()
        for name in setup.RUNTIME_FILES:
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{"synthetic":true}\n' if name.endswith('.json')
                            else '"""Synthetic setup test; never executed."""\n')
        self.git('init', '-q')
        self.git('add', '.')
        self.git('-c', 'user.name=Synthetic', '-c', 'user.email=synthetic@example.invalid',
                 '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null',
                 'commit', '-qm', 'Synthetic runtime fixture')
        sha = self.git('rev-parse', 'HEAD').strip()
        self.key = b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + bytes(range(32))
        self.pin = 'SHA256:' + base64.b64encode(hashlib.sha256(self.key).digest()).decode().rstrip('=')
        self.options = argparse.Namespace(
            source_root=str(self.repo), source_sha=sha,
            main_host='10.20.30.6', gpu_host='10.20.30.7',
            gpu_host_key_sha256=self.pin, expected_model_key='a' * 64,
            gpu_profile_path='/data/private/selected-model.json',
            gpu_worker_path='/data/code/run_review_analysis_job.py',
            gpu_python='/data/training/bin/python',
            gpu_runtime_env='/data/training/runtime.env',
            gpu_work_directory='/data/private/review-sync',
            out=str(self.base / 'plan'))

    def git(self, *args):
        result = subprocess.run(['git', '-C', str(self.repo), *args],
                                capture_output=True, text=True, check=True)
        return result.stdout

    def generate(self):
        setup.build_plan(self.options)
        return Path(self.options.out)

    def validator(self, plan, script, *args):
        return subprocess.run([sys.executable, '-I', '-B', str(plan / script),
                               *map(str, args)], capture_output=True, text=True)

    def test_generated_scripts_parse_and_configs_match_runtime_contracts(self):
        plan = self.generate()
        for name in ('main-bootstrap.sh', 'gpu-bootstrap.sh', 'gpu-worker.sh'):
            result = subprocess.run(['bash', '-n', str(plan / name)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        for name in ('verify-plan.py', 'verify-host.py', 'verify-public-key.py'):
            compile((plan / name).read_text(), name, 'exec')
        main = json.loads((plan / 'main.json').read_text())
        gpu = json.loads((plan / 'gpu.json').read_text())
        self.assertEqual(set(main), {'schema', 'expectedModelKey', 'host', 'port',
                                    'user', 'identityFile', 'knownHostsFile'})
        self.assertEqual(set(gpu), {'schema', 'expectedModelKey', 'profilePath',
                                   'workerPath', 'workDirectory'})
        self.assertEqual(main['host'], self.options.gpu_host)
        self.assertEqual(gpu['expectedModelKey'], self.options.expected_model_key)
        self.assertEqual((plan / 'main.json').stat().st_mode & 0o777, 0o600)
        self.assertEqual(plan.stat().st_mode & 0o777, 0o700)
        self.assertFalse(json.loads((plan / 'plan.json').read_text())['unitsStarted'])
        self.assertFalse((plan / 'gpu.timer').exists())
        self.assertIn('Requires=postgresql.service', (plan / 'gpu.service').read_text())
        self.assertIn('Requires=docker.service', (plan / 'main.service').read_text())
        self.assertIn('mode="${1:---serve}"', (plan / 'gpu-worker.sh').read_text())
        self.assertIn('--config /etc/youtopia-review-sync/gpu.json "$mode"',
                      (plan / 'gpu-worker.sh').read_text())

    def test_plan_verifier_accepts_exact_bytes_and_rejects_changed_runtime(self):
        plan = self.generate()
        self.assertEqual(self.validator(plan, 'verify-plan.py', plan).returncode, 0)
        target = plan / 'runtime' / setup.RUNTIME_FILES[0]
        target.write_text('changed\n')
        result = self.validator(plan, 'verify-plan.py', plan)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('SETUP_PLAN_BYTES_CHANGED', result.stderr)

    def test_git_worktree_drift_and_uncommitted_source_are_rejected_before_output(self):
        target = self.repo / setup.RUNTIME_FILES[0]
        target.write_text('different reviewed bytes\n')
        with self.assertRaisesRegex(ValueError, 'SETUP_REVIEWED_GIT_BYTES_REQUIRED'):
            setup.build_plan(self.options)
        self.assertFalse(Path(self.options.out).exists())

    def test_source_symlink_and_output_inside_checkout_are_rejected(self):
        self.options.out = str(self.repo / 'private-plan')
        with self.assertRaisesRegex(ValueError, 'OUTSIDE_GIT'):
            setup.build_plan(self.options)
        self.options.out = str(self.base / 'plan')
        source = self.repo / setup.RUNTIME_FILES[0]
        source.unlink()
        source.symlink_to(self.repo / setup.RUNTIME_FILES[1])
        with self.assertRaisesRegex(ValueError, 'SETUP_RUNTIME_FILE_REQUIRED'):
            setup.build_plan(self.options)

    def test_existing_output_is_preserved(self):
        plan = self.generate()
        sentinel = plan / 'sentinel'
        sentinel.write_text('preserve')
        with self.assertRaisesRegex(ValueError, 'NEW_PRIVATE_OUTPUT'):
            setup.build_plan(self.options)
        self.assertEqual(sentinel.read_text(), 'preserve')

    def test_host_pin_requires_exact_host_algorithm_and_fingerprint(self):
        plan = self.generate()
        scan = self.base / 'scan'
        known = self.base / 'known'
        line = self.options.gpu_host + ' ssh-ed25519 ' + base64.b64encode(self.key).decode() + '\n'
        scan.write_text('# keyscan comment\n' + line)
        result = self.validator(plan, 'verify-host.py', self.options.gpu_host,
                                self.pin, scan, known)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(known.read_text(), line)
        known.unlink()
        for invalid in (line.replace(self.options.gpu_host, '10.20.30.8'),
                        line.replace('ssh-ed25519', 'ssh-rsa'), ''):
            scan.write_text(invalid)
            result = self.validator(plan, 'verify-host.py', self.options.gpu_host,
                                    self.pin, scan, known)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(known.exists())
        scan.write_text(line)
        result = self.validator(plan, 'verify-host.py', self.options.gpu_host,
                                'SHA256:' + 'A' * 43, scan, known)
        self.assertIn('SETUP_HOST_KEY_PIN_MISMATCH', result.stderr)
        self.assertFalse(known.exists())

    def test_public_key_validator_rejects_private_keys_and_options(self):
        plan = self.generate()
        key = self.base / 'key.pub'
        public = 'ssh-ed25519 ' + base64.b64encode(self.key).decode()
        key.write_text(public + ' synthetic-comment\n')
        result = self.validator(plan, 'verify-public-key.py', key)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), public)
        private_header = '-' * 5 + 'BEGIN OPENSSH PRIVATE KEY' + '-' * 5
        for invalid in (private_header,
                        'command="arbitrary" ' + public, public + '\n' + public):
            key.write_text(invalid)
            self.assertNotEqual(self.validator(plan, 'verify-public-key.py', key).returncode, 0)

    def test_provisioning_stays_explicit_bounded_and_stage_only(self):
        plan = self.generate()
        main = (plan / 'main-bootstrap.sh').read_text()
        gpu = (plan / 'gpu-bootstrap.sh').read_text()
        self.assertLess(main.index('"$plan/verify-host.py"'),
                        main.index('install -d -o root -g root -m 0700 /etc/youtopia-review-sync'))
        self.assertIn('if ! command -v psql', gpu)
        self.assertIn("current_setting('listen_addresses')", gpu)
        self.assertIn('SETUP_APPLICATION_DATABASE_ALREADY_EXISTS', gpu)
        self.assertIn('--shell /bin/sh', gpu)
        self.assertIn('from="10.20.30.6",restrict,command=', gpu)
        self.assertIn('chmod 0644 /home/ytp_review_sync/.ssh/authorized_keys', gpu)
        self.assertIn("schema_sql(peer_role='ytp_review_sync')", gpu)
        self.assertIn('PASSWORD NULL', gpu)
        self.assertIn('REVOKE ALL ON DATABASE youtopia_analyzer FROM PUBLIC;', gpu)
        for text in (main, gpu):
            self.assertNotIn('systemctl enable', text)
            self.assertNotIn('systemctl start', text)
            self.assertNotIn('DROP ', text)
            self.assertNotIn('accept-new', text)
        staged = list((plan / 'runtime').rglob('*'))
        self.assertEqual(sum(path.is_file() for path in staged), len(setup.RUNTIME_FILES))

    def test_invalid_hosts_paths_and_pins_never_write_output(self):
        cases = {'main_host': '8.8.8.8', 'gpu_host': '127.0.0.1',
                 'gpu_profile_path': '/data/private/../etc/config',
                 'gpu_runtime_env': '/data/runtime;touch-marker',
                 'expected_model_key': 'unsafe', 'gpu_host_key_sha256': 'SHA256:wrong'}
        for key, value in cases.items():
            original = getattr(self.options, key)
            setattr(self.options, key, value)
            with self.subTest(key=key), self.assertRaises(ValueError):
                setup.build_plan(self.options)
            self.assertFalse(Path(self.options.out).exists())
            setattr(self.options, key, original)

    def test_import_has_no_external_operations(self):
        with patch('subprocess.run', side_effect=AssertionError('unexpected process')):
            runpy.run_path(str(Path(setup.__file__)))


if __name__ == '__main__':
    unittest.main()

