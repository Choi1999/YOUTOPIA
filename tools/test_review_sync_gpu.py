"""GPU daemon orchestration using invented private files and fake queue/runner only."""
import copy
from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

import review_sync_gpu as gpu
import review_sync_store as sync
import test_review_sync_store as fixtures


class FakeStore:
    def __init__(self, claim=None):
        self.pending = claim
        self.registered = []
        self.claimed_keys = []
        self.completed = []
        self.failed = []
        self.complete_error = None

    def register_model(self, model):
        self.registered.append(copy.deepcopy(model))
        return {'modelKey': sync.pipeline.validate_model(model), 'status': 'REGISTERED'}

    def claim_next(self, key):
        self.claimed_keys.append(key)
        claim, self.pending = self.pending, None
        return claim

    def complete_job(self, ident, claim, packet):
        if self.complete_error:
            raise self.complete_error
        self.completed.append((ident, claim, packet))
        return {'jobId': ident, 'modelKey': packet['modelKey'], 'state': 'COMPLETE'}

    def fail_job(self, ident, claim, code):
        self.failed.append((ident, claim, code))
        return {'jobId': ident, 'state': 'FAILED', 'errorCode': code}


class GpuSyncTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.work = self.root / 'work'; self.work.mkdir(mode=0o700)
        self.artifact = self.root / 'owned-synthetic-model.bin'
        self.artifact.write_bytes(b'owned synthetic model bytes; never a real model')
        self.artifact.chmod(0o600)
        self.worker_path = self.root / 'pinned_worker.py'
        self.worker_path.write_text('''from pathlib import Path
import hashlib
def build_from_spec(model):
    print("PRIVATE_SYNTHETIC_INSPECTOR_OUTPUT")
    settings = model['settings']
    content = Path(settings['syntheticArtifact']).read_bytes()
    if hashlib.sha256(content).hexdigest() != settings['syntheticArtifactSha256']:
        raise ValueError('PRIVATE_SYNTHETIC_ERROR_INPUT')
    return {'synthetic': True}
''')
        self.worker_path.chmod(0o600)
        self.saved, _, self.source = fixtures.make_job(self.root / 'source')
        settings = self.saved['model']['settings']
        settings.update(workerSha256=sync.pipeline.file_hash(self.worker_path),
                        syntheticArtifact=str(self.artifact),
                        syntheticArtifactSha256=sync.pipeline.file_hash(self.artifact))
        self.saved['model']['settingsSha256'] = sync.pipeline.digest(sync.canonical(settings))
        self.key = self.saved['modelKey'] = sync.pipeline.validate_model(self.saved['model'])
        manifest = sync.pipeline.read(self.source / 'manifest.json')
        manifest.update(model=self.saved['model'], modelKey=self.key)
        (self.source / 'manifest.json').write_text(sync.canonical(manifest) + '\n')
        (self.source / 'READY.json').write_text(sync.canonical({'schema': sync.worker.JOB_SCHEMA,
            'manifestSha256': sync.pipeline.file_hash(self.source / 'manifest.json')}) + '\n')
        self.packet = sync.pack_folder(self.source, 'JOB')
        self.claim = {'jobId': self.saved['jobId'], 'claimId': str(uuid.uuid4()), 'packet': self.packet}
        self.config_path = self.root / 'gpu.json'
        self.config = {'schema': gpu.CONFIG_SCHEMA, 'expectedModelKey': self.key,
                       'profilePath': str(self.root / 'profile.json'), 'workerPath': str(self.worker_path),
                       'workDirectory': str(self.work)}
        Path(self.config['profilePath']).write_text(sync.canonical(self.saved['model']))
        Path(self.config['profilePath']).chmod(0o600)
        self.write_config()
        self.runs = []

    def write_config(self):
        self.config_path.write_text(sync.canonical(self.config))
        self.config_path.chmod(0o600)

    def runner(self, config, job, output, log):
        # Intentional invented noisy output tests the daemon's privacy boundary.
        print('PRIVATE_SYNTHETIC_REVIEW_BODY')
        print('PRIVATE_SYNTHETIC_ERROR_BODY', file=sys.stderr)
        self.runs.append((config, job, output, log))
        fixtures.make_result(output, self.saved)

    def test_startup_verifies_and_registers_the_pinned_profile_but_idle_never_runs_a_model(self):
        store = FakeStore()
        captured = io.StringIO()
        with redirect_stdout(captured), redirect_stderr(captured):
            daemon = gpu.GpuWorker(gpu.load_config(str(self.config_path)), store, runner=self.runner)
            self.assertEqual(daemon.step(), {'status': 'IDLE'})
        self.assertEqual(store.registered, [self.saved['model']])
        self.assertEqual(store.claimed_keys, [self.key])
        self.assertEqual(self.runs, [])
        self.assertEqual(captured.getvalue(), '')

    def test_claim_roundtrip_keeps_source_bytes_and_model_in_place_without_stdout_rows(self):
        before = self.artifact.read_bytes()
        store = FakeStore(copy.deepcopy(self.claim)); captured = io.StringIO()
        with redirect_stdout(captured), redirect_stderr(captured):
            daemon = gpu.GpuWorker(gpu.load_config(str(self.config_path)), store, runner=self.runner)
            result = daemon.step()
        self.assertEqual(result, {'status': 'COMPLETE', 'jobId': self.claim['jobId']})
        self.assertEqual(captured.getvalue(), '')
        self.assertEqual(store.failed, [])
        self.assertEqual(len(store.completed), 1)
        ident, claim, packet = store.completed[0]
        self.assertEqual((ident, claim), (self.claim['jobId'], self.claim['claimId']))
        self.assertEqual(set(packet['files']), sync.MEMBERS['RESULTS'])
        self.assertEqual(packet['modelKey'], self.key)
        job = self.work / ident / claim / 'job'
        for member in sync.MEMBERS['JOB']:
            self.assertEqual((job / member).read_bytes(), (self.source / member).read_bytes())
            self.assertEqual((job / member).stat().st_mode & 0o777, 0o600)
        self.assertEqual(job.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.artifact.read_bytes(), before)
        self.assertTrue(self.artifact.is_file())

    def test_runtime_crash_marks_only_the_claimed_job_failed_with_a_fixed_safe_code(self):
        def crash(*_):
            raise RuntimeError('PRIVATE_SYNTHETIC_REVIEW_BODY password=never-output')
        store = FakeStore(copy.deepcopy(self.claim)); captured = io.StringIO()
        with redirect_stdout(captured), redirect_stderr(captured):
            result = gpu.GpuWorker(self.config, store, runner=crash).step()
        self.assertEqual(result['errorCode'], 'SYNC_GPU_JOB_FAILED')
        self.assertEqual(store.failed, [(self.claim['jobId'], self.claim['claimId'], 'SYNC_GPU_JOB_FAILED')])
        self.assertEqual(store.completed, [])
        self.assertNotIn('PRIVATE_', captured.getvalue())
        self.assertNotIn('password', captured.getvalue())

    def test_worker_profile_and_model_mutation_cannot_complete_or_silently_process_another_job(self):
        for change in ('worker', 'profile', 'artifact'):
            with self.subTest(change=change):
                store = FakeStore(copy.deepcopy(self.claim))
                daemon = gpu.GpuWorker(self.config, store, runner=self.runner)
                path = self.worker_path if change == 'worker' else Path(self.config['profilePath']) if change == 'profile' else self.artifact
                previous = path.read_bytes()
                path.write_bytes(previous + b'\nchanged')
                try:
                    with self.assertRaises(gpu.GpuSyncError) as caught:
                        daemon.step()
                    self.assertTrue(caught.exception.fatal)
                    self.assertEqual(store.failed[0][:2], (self.claim['jobId'], self.claim['claimId']))
                    self.assertEqual(store.completed, [])
                    self.assertEqual(self.runs, [])
                finally:
                    path.write_bytes(previous)

    def test_changes_during_inference_are_detected_before_result_registration(self):
        def mutate(config, job, output, log):
            self.runner(config, job, output, log)
            self.artifact.write_bytes(b'changed owned synthetic model')
        store = FakeStore(copy.deepcopy(self.claim))
        with self.assertRaises(gpu.GpuSyncError) as caught:
            gpu.GpuWorker(self.config, store, runner=mutate).step()
        self.assertTrue(caught.exception.fatal)
        self.assertEqual(store.failed[0][2], 'SYNC_GPU_MODEL_ARTIFACTS_CHANGED')
        self.assertEqual(store.completed, [])

    def test_wrong_job_identity_or_unsealed_results_never_complete(self):
        wrong = copy.deepcopy(self.claim); wrong['packet']['jobId'] = str(uuid.uuid4())
        store = FakeStore(wrong)
        result = gpu.GpuWorker(self.config, store, runner=self.runner).step()
        self.assertEqual(result['status'], 'FAILED'); self.assertEqual(self.runs, [])
        self.assertEqual(store.failed[0][2], 'SYNC_GPU_JOB_IDENTITY_CHANGED')
        store = FakeStore(copy.deepcopy(self.claim))
        def incomplete(config, job, output, log):
            output.mkdir(mode=0o700)
            (output / 'results.jsonl').write_text('private partial output')
        result = gpu.GpuWorker(self.config, store, runner=incomplete).step()
        self.assertEqual(result['status'], 'FAILED'); self.assertEqual(store.completed, [])

    def test_unconfirmed_database_failure_never_claims_success_or_reuses_an_attempt(self):
        store = FakeStore(copy.deepcopy(self.claim)); store.complete_error = RuntimeError('private DB detail')
        result = gpu.GpuWorker(self.config, store, runner=self.runner).step()
        self.assertEqual(result['status'], 'FAILED')
        store = FakeStore(copy.deepcopy(self.claim))
        result = gpu.GpuWorker(self.config, store, runner=self.runner).step()
        self.assertEqual(result['errorCode'], 'SYNC_GPU_CLAIM_DIRECTORY_ALREADY_EXISTS')

    def test_config_rejects_symlinks_relative_paths_permissions_unknown_fields_and_foreign_ownership(self):
        self.assertEqual(gpu.load_config(str(self.config_path)), self.config)
        with self.assertRaises(gpu.GpuSyncError): gpu.load_config('gpu.json')
        link = self.root / 'linked.json'; link.symlink_to(self.config_path)
        with self.assertRaises(gpu.GpuSyncError): gpu.load_config(str(link))
        self.config_path.chmod(0o666)
        with self.assertRaises(gpu.GpuSyncError): gpu.load_config(str(self.config_path))
        self.config_path.chmod(0o600)
        self.config['unknownJobArgument'] = '/private/not-allowed'
        self.write_config()
        with self.assertRaises(gpu.GpuSyncError): gpu.load_config(str(self.config_path))
        self.config.pop('unknownJobArgument'); self.write_config()
        if self.config_path.stat().st_uid != 0:
            with patch.object(gpu.os, 'geteuid', return_value=self.config_path.stat().st_uid + 1):
                with self.assertRaises(gpu.GpuSyncError): gpu.load_config(str(self.config_path))

    def test_fixed_native_psql_has_no_remote_host_or_inherited_database_secrets(self):
        with patch.dict(os.environ, {'PGPASSWORD': 'private', 'PGHOST': 'remote.invalid',
                                   'DB_HOST': 'remote.invalid', 'YOUTOPIA_SSH_PRIVATE_KEY': 'private'}):
            with patch.object(gpu.os, 'geteuid', return_value=0), patch.object(gpu.subprocess, 'run') as run:
                run.return_value = subprocess.CompletedProcess([], 0, 'null\n', 'private stderr')
                self.assertEqual(gpu.local_sql('SELECT NULL;'), 'null\n')
                args, kwargs = run.call_args
                self.assertEqual(args[0], gpu.PSQL)
                self.assertIn('/var/run/postgresql', args[0]); self.assertIn('youtopia_analyzer', args[0])
                self.assertEqual(kwargs['input'], 'SELECT NULL;')
                self.assertFalse(any(key.startswith(('PG', 'DB_', 'YOUTOPIA_')) for key in kwargs['env']))
                self.assertIs(kwargs['stderr'], subprocess.PIPE)
                run.return_value = subprocess.CompletedProcess([], 1, '', 'PRIVATE_REVIEW_TEXT')
                with self.assertRaisesRegex(gpu.GpuSyncError, '^SYNC_GPU_DATABASE_UNAVAILABLE$'):
                    gpu.local_sql('SELECT NULL;')

    def test_original_worker_subprocess_uses_the_running_venv_and_offline_environment(self):
        job = self.work / 'owned-job'; job.mkdir(mode=0o700)
        with patch.object(gpu.subprocess, 'run') as run:
            run.return_value = subprocess.CompletedProcess([], 0)
            gpu.run_worker(self.config, job, self.work / 'new-results', self.work / 'private.log')
            args, kwargs = run.call_args
            self.assertEqual(args[0], (sys.executable, '-B', str(self.worker_path), '--stage', 'run',
                                      '--job', str(job), '--out', str(self.work / 'new-results')))
            self.assertEqual(kwargs['env']['HF_HUB_OFFLINE'], '1')
            self.assertEqual(kwargs['env']['TRANSFORMERS_OFFLINE'], '1')
            self.assertEqual(kwargs['env']['HF_DATASETS_OFFLINE'], '1')
            self.assertIs(kwargs['stdout'], kwargs['stderr'])
            self.assertEqual((self.work / 'private.log').stat().st_mode & 0o777, 0o600)

    def test_once_cli_emits_only_status_and_never_a_profile_or_review(self):
        store = FakeStore(copy.deepcopy(self.claim)); captured = io.StringIO()
        with patch.dict(os.environ, {}, clear=False), redirect_stdout(captured), redirect_stderr(captured):
            code = gpu.main(['--config', str(self.config_path), '--once'], store_factory=lambda: store,
                            runner=self.runner)
        self.assertEqual(code, 0)
        self.assertEqual(sync.pipeline.parse(captured.getvalue()), {'status': 'COMPLETE', 'jobId': self.claim['jobId']})
        self.assertNotIn('PRIVATE_', captured.getvalue()); self.assertNotIn('settings', captured.getvalue())

    def test_serve_polls_after_ten_seconds_without_reclaim_or_a_busy_loop(self):
        store = FakeStore(); waits = []; captured = io.StringIO()
        def stop_after_poll(seconds):
            waits.append(seconds)
            raise KeyboardInterrupt()
        with patch.dict(os.environ, {}, clear=False), redirect_stdout(captured), redirect_stderr(captured):
            with self.assertRaises(KeyboardInterrupt):
                gpu.main(['--config', str(self.config_path), '--serve'], store_factory=lambda: store,
                         runner=self.runner, sleep=stop_after_poll)
        self.assertEqual(waits, [10]); self.assertEqual(store.claimed_keys, [self.key])
        self.assertEqual(store.failed, []); self.assertEqual(self.runs, [])
        self.assertEqual(sync.pipeline.parse(captured.getvalue()), {'status': 'IDLE'})

    def test_isolated_cli_help_bootstraps_without_a_database_model_or_runtime_dependency(self):
        result = subprocess.run((sys.executable, '-I', '-B', str(gpu.HERE / 'review_sync_gpu.py'), '--help'),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--config', result.stdout)
        self.assertIn('--once', result.stdout); self.assertIn('--serve', result.stdout)


if __name__ == '__main__':
    unittest.main()
