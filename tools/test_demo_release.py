"""Isolated source archives and synthetic external inputs; no server, keys or provider calls."""
import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tarfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
spec = importlib.util.spec_from_file_location('demo_release_test_subject', HERE / 'demo_release.py')
d = importlib.util.module_from_spec(spec);spec.loader.exec_module(d)


class FrozenDemoTests(unittest.TestCase):
    def setUp(self):
        # Persistent-looking workspace fixture; the real env validator deliberately rejects /tmp snapshots.
        self.temp = tempfile.TemporaryDirectory(prefix='frozen-demo-test-', dir=ROOT.parent)
        self.root = Path(self.temp.name).resolve()
        self.reference = self.root / 'git-reference';self.reference.mkdir()
        files = ['deploy/coexist/prepare-runtime-config.py', 'deploy/coexist/control_contract.py',
                 'deploy/coexist/app-input.example.json', 'tools/demo_release.py']
        for name in files:
            target = self.reference / name;target.parent.mkdir(parents=True, exist_ok=True);shutil.copyfile(ROOT / name, target)
        (self.reference / 'main.txt').write_text('unchanged synthetic source\n')
        def git(*args):
            return subprocess.check_output(['git', '-C', str(self.reference), *args], stderr=subprocess.DEVNULL)
        git('init', '-q');git('add', '.')
        git('-c', 'user.name=Synthetic Test', '-c', 'user.email=synthetic@example.invalid', '-c', 'commit.gpgsign=false', 'commit', '-qm', 'synthetic fixture')
        self.commit = git('rev-parse', 'HEAD').decode().strip()
        self.source = self.root / 'source';shutil.copytree(self.reference, self.source, ignore=shutil.ignore_patterns('.git'))
        self.release = self.root / 'release';(self.release / 'frontend').mkdir(parents=True)
        (self.release / 'app.jar').write_bytes(b'synthetic prebuilt reference, never executed')
        (self.release / 'frontend/index.html').write_text('<p>synthetic</p>')
        self.manifest = {'source_sha': self.commit, 'files': d.inventory(self.release)}
        (self.release / 'manifest.json').write_bytes(d.canonical(self.manifest) + b'\n')
        self.manifest_sha = d.file_hash(self.release / 'manifest.json')
        self.anchor = self.root / 'source-seal.json'
        self.sealed = d.seal(self.source, self.release, self.manifest_sha, self.anchor, self.reference)
        self.runtime = self.root / 'runtime';self.runtime.mkdir();(self.runtime / 'logs').mkdir();(self.runtime / 'exports').mkdir()
        self.app = json.loads((ROOT / 'deploy/coexist/app-input.example.json').read_text())
        for key in self.app:
            if key.endswith('_DB_PASSWORD') and 'PRIVACY' not in key:
                self.app[key] = 'synthetic-DB-secret-never-real'
        self.app.update(YOUTOPIA_ACCOUNTS_ENABLED='true', YOUTOPIA_CONTROL_ENABLED='true',
            YOUTOPIA_SESSION_REDIS_PASSWORD='synthetic-redis-secret-at-least-32bytes',
            YOUTOPIA_ACCOUNT_HMAC_KEY=base64.b64encode(b'A'*32).decode(),
            YOUTOPIA_CONTROL_HMAC_KEY=base64.b64encode(b'B'*32).decode(),
            YOUTOPIA_INSIGHTS_STORAGE='file',
            YOUTOPIA_INSIGHTS_DIRECTORY=str(self.runtime / 'exports'),
            YOUTOPIA_CHAT_OPENAI_API_KEY='synthetic-api-key-never-real')
        self.config = {'schema': d.RUNTIME_SCHEMA, 'runtime_root': str(self.runtime), 'app_input_file': str(self.runtime / 'input.json'),
            'environment_file': str(self.runtime / 'app.env'), 'environment_output_file': str(self.runtime / 'new.env'),
            'python_executable': str(Path(sys.executable).resolve()), 'java_executable': str(Path(sys.executable).resolve()),
            'snapshot_directory': str(self.runtime / 'exports'), 'log_directory': str(self.runtime / 'logs')}
        self.config_file = self.runtime / 'demo.json'
        self.write_runtime()
    def tearDown(self):
        self.temp.cleanup()
    def write_runtime(self):
        app = self.runtime / 'input.json';app.write_text(json.dumps(self.app));app.chmod(0o600)
        with d.source_module(self.source, 'prepare-runtime-config') as validator:
            env = validator.encode(self.app)
        (self.runtime / 'app.env').write_text(env);(self.runtime / 'app.env').chmod(0o600)
        self.config_file.write_text(json.dumps(self.config));self.config_file.chmod(0o600)
    def verify(self):
        return d.verify(self.source, self.release, self.manifest_sha, self.anchor, self.sealed['seal_sha256'])
    def check(self, plan=False):
        return d.check(self.source, self.release, self.manifest_sha, self.anchor, self.sealed['seal_sha256'], self.config_file, plan)
    def test_gitless_source_zip_relocation_and_cli_verification(self):
        relocated = self.root / 'relocated';relocated.mkdir();shutil.copytree(self.source, relocated / 'source');shutil.copytree(self.release, relocated / 'release');shutil.copyfile(self.anchor, relocated / 'seal.json')
        result = subprocess.run([sys.executable, '-B', str(relocated / 'source/tools/demo_release.py'), 'verify', '--source-root', str(relocated / 'source'),
            '--release-root', str(relocated / 'release'), '--manifest-sha256', self.manifest_sha, '--seal', str(relocated / 'seal.json'),
            '--seal-sha256', self.sealed['seal_sha256']], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout);self.assertEqual(report['status'], 'VERIFIED');self.assertFalse(report['git_available_in_source'])
        self.assertFalse(list((relocated / 'source').rglob('__pycache__')))
    def test_multiple_source_modifications_additions_and_removals_are_detected(self):
        (self.source / 'main.txt').write_text('changed')
        (self.source / 'new-module.py').write_text('changed too')
        with self.assertRaisesRegex(d.Invalid, 'SOURCE_CHANGED'):
            self.verify()
        (self.source / 'main.txt').write_text('unchanged synthetic source\n');(self.source / 'new-module.py').unlink()
        (self.source / '.cache').mkdir();(self.source / '.cache/hidden.py').write_text('not an ignored runtime cache')
        with self.assertRaisesRegex(d.Invalid, 'SOURCE_CHANGED'):
            self.verify()
        shutil.rmtree(self.source / '.cache');(self.source / 'main.txt').unlink()
        with self.assertRaisesRegex(d.Invalid, 'SOURCE_CHANGED'):
            self.verify()
    def test_external_runtime_models_exports_index_and_logs_can_change_without_source_change(self):
        for name in ('model.safetensors', 'export.json', 'current.json', 'output.log', 'settings.json'):
            (self.runtime / name).write_text('first external state')
        self.assertEqual(self.verify()['status'], 'VERIFIED')
        for item in self.runtime.iterdir():
            if item.is_file():
                item.write_text('different external state')
        self.assertEqual(self.verify()['status'], 'VERIFIED')
    def test_seal_hash_manifest_and_prebuilt_artifacts_are_bound_and_not_overwritten(self):
        with self.assertRaisesRegex(d.Invalid, 'NEW_EXTERNAL_SEAL_REQUIRED'):
            d.seal(self.source, self.release, self.manifest_sha, self.anchor, self.reference)
        with self.assertRaisesRegex(d.Invalid, 'SEAL_SHA256_MISMATCH'):
            d.verify(self.source, self.release, self.manifest_sha, self.anchor, 'a'*64)
        (self.release / 'frontend/injected.js').write_text('extra')
        with self.assertRaisesRegex(d.Invalid, 'RELEASE_FILE_MISMATCH'):
            self.verify()
        (self.release / 'frontend/injected.js').unlink();(self.release / 'app.jar').write_bytes(b'changed jar')
        with self.assertRaisesRegex(d.Invalid, 'RELEASE_FILE_MISMATCH'):
            self.verify()
    def test_seal_uses_committed_git_bytes_not_mutable_working_tree_or_arbitrary_new_files(self):
        (self.source / 'main.txt').write_text('changed before first seal')
        with self.assertRaisesRegex(d.Invalid, 'SOURCE_DIFFERS_FROM_GIT'):
            d.seal(self.source, self.release, self.manifest_sha, self.root / 'second.json', self.reference)
        self.assertFalse((self.root / 'second.json').exists())
    def test_versioned_crlf_archive_bytes_are_sealed_and_tampered_bytes_are_rejected(self):
        (self.reference / '.gitattributes').write_text('gradlew.bat text eol=crlf\n')
        (self.reference / 'gradlew.bat').write_bytes(b'@echo off\necho synthetic\n')
        d.git(self.reference, 'add', '.')
        d.git(self.reference, '-c', 'user.name=Synthetic Test', '-c', 'user.email=synthetic@example.invalid', '-c', 'commit.gpgsign=false', 'commit', '-qm', 'versioned CRLF archive')
        head = d.git(self.reference, 'rev-parse', 'HEAD').decode().strip()
        raw_blob = d.git(self.reference, 'show', head + ':gradlew.bat')
        self.assertNotIn(b'\r\n', raw_blob)
        shutil.rmtree(self.source);self.source.mkdir()
        with tarfile.open(fileobj=io.BytesIO(d.git(self.reference, 'archive', '--format=tar', head)), mode='r:') as archive:
            for member in archive:
                if member.isfile():
                    target = self.source / member.name;target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(archive.extractfile(member).read())
        archived = (self.source / 'gradlew.bat').read_bytes()
        self.assertIn(b'\r\n', archived);self.assertNotEqual(archived, raw_blob)
        self.manifest['source_sha'] = head
        (self.release / 'manifest.json').write_bytes(d.canonical(self.manifest) + b'\n')
        manifest_sha = d.file_hash(self.release / 'manifest.json');anchor = self.root / 'crlf-seal.json'
        sealed = d.seal(self.source, self.release, manifest_sha, anchor, self.reference)
        self.assertEqual(d.verify(self.source, self.release, manifest_sha, anchor, sealed['seal_sha256'])['status'], 'VERIFIED')
        (self.source / 'gradlew.bat').write_bytes(archived + b'echo tampered\r\n')
        with self.assertRaisesRegex(d.Invalid, 'SOURCE_CHANGED'):
            d.verify(self.source, self.release, manifest_sha, anchor, sealed['seal_sha256'])
        with self.assertRaisesRegex(d.Invalid, 'SOURCE_DIFFERS_FROM_GIT'):
            d.seal(self.source, self.release, manifest_sha, self.root / 'tampered-seal.json', self.reference)
    def test_export_ignore_cannot_silently_drop_tracked_submission_files(self):
        attributes = 'main.txt export-ignore\n'
        (self.reference / '.gitattributes').write_text(attributes);(self.source / '.gitattributes').write_text(attributes)
        d.git(self.reference, 'add', '.')
        d.git(self.reference, '-c', 'user.name=Synthetic Test', '-c', 'user.email=synthetic@example.invalid', '-c', 'commit.gpgsign=false', 'commit', '-qm', 'omission prohibited')
        with self.assertRaisesRegex(d.Invalid, 'GIT_ARCHIVE_FILE_SET_MISMATCH'):
            d.source_from_git(self.source, self.reference)
    def test_custom_git_filter_is_rejected_before_archive_is_invoked(self):
        attributes = 'main.txt filter=untrusted\n'
        (self.reference / '.gitattributes').write_text(attributes);(self.source / '.gitattributes').write_text(attributes)
        d.git(self.reference, 'add', '.')
        d.git(self.reference, '-c', 'user.name=Synthetic Test', '-c', 'user.email=synthetic@example.invalid', '-c', 'commit.gpgsign=false', 'commit', '-qm', 'filter prohibited')
        with patch.object(d, 'git', wraps=d.git) as calls:
            with self.assertRaisesRegex(d.Invalid, 'CUSTOM_GIT_FILTER_NOT_ALLOWED'):
                d.source_from_git(self.source, self.reference)
        self.assertFalse(any('archive' in call.args for call in calls.call_args_list))
    def test_source_runtime_and_seal_symlinks_or_overlaps_are_rejected(self):
        original = self.source / 'main.txt';original.unlink();original.symlink_to(self.runtime / 'app.env')
        with self.assertRaisesRegex(d.Invalid, 'SYMLINK_NOT_ALLOWED'):
            self.verify()
        original.unlink();original.write_text('unchanged synthetic source\n')
        self.config['snapshot_directory'] = str(self.source);self.write_runtime()
        with self.assertRaisesRegex(d.Invalid, 'PATH_OVERLAPS_FROZEN_INPUTS'):
            self.check()
        linked = self.root / 'linked-seal';linked.symlink_to(self.anchor)
        with self.assertRaisesRegex(d.Invalid, 'SYMLINK_NOT_ALLOWED'):
            d.verify(self.source, self.release, self.manifest_sha, linked, self.sealed['seal_sha256'])
    def test_standard_venv_python_symlink_is_preserved_and_never_resolved_to_system_invocation(self):
        venv = self.runtime / 'venv/bin';venv.mkdir(parents=True);python = venv / 'python';python.symlink_to(Path(sys.executable).resolve())
        self.config['python_executable'] = str(python);self.write_runtime();plan = self.check(True)
        self.assertEqual(plan['commands'][0]['argv'][0], str(python));self.assertIn('-B', plan['commands'][0]['argv'])
    def test_existing_service_owned_receipt_is_not_misclassified_as_missing_or_reset(self):
        receipt = self.runtime / 'existing-shared-receipt.json';receipt.write_text('{"synthetic":"existing budget preserved"}');receipt.chmod(0o600)
        before = receipt.read_bytes()
        with patch.object(os, 'geteuid', return_value=receipt.stat().st_uid + 1):
            self.assertFalse(d.private_file(receipt))
            self.assertTrue(d.existing_receipt(receipt))
        self.assertEqual(receipt.read_bytes(), before)
        receipt.chmod(0o644);self.assertFalse(d.existing_receipt(receipt))
    def test_not_prepared_is_explicit_and_plans_do_not_run_download_or_change_env_budget(self):
        before = d.inventory(self.source);env_before = (self.runtime / 'app.env').read_bytes()
        with patch.object(subprocess, 'run', side_effect=AssertionError('No command execution')):
            report = self.check(True)
        self.assertEqual(report['status'], 'NOT_PREPARED');self.assertFalse(report['service_ready_verified'])
        self.assertTrue(any(c['name'] == 'published_snapshots' and not c['ready'] for c in report['checks']))
        self.assertFalse(report['budget_initialized_or_reset']);self.assertTrue(report['plan_only'])
        self.assertEqual(d.inventory(self.source), before);self.assertEqual((self.runtime / 'app.env').read_bytes(), env_before)
        self.assertFalse((self.runtime / 'new.env').exists());self.assertFalse(list(self.source.rglob('__pycache__')))
    def test_eda_facts_only_without_review_exports_is_reference_prepared_without_claiming_database_success(self):
        self.app.update(YOUTOPIA_EDA_ENABLED='true', YOUTOPIA_EDA_CHAT_ENABLED='false',
                        YOUTOPIA_CHAT_ENABLED='false', YOUTOPIA_INSIGHT_CHAT_ENABLED='false', YOUTOPIA_INSIGHTS_DIRECTORY='')
        (self.runtime / 'exports').rmdir();self.write_runtime()
        report = self.check();rows = {row['name']: row for row in report['checks']}
        self.assertEqual(report['status'], 'INPUT_REFERENCES_PREPARED')
        self.assertEqual(rows['published_snapshots'], {'name': 'published_snapshots', 'ready': True, 'state': 'NOT_SELECTED'})
        self.assertEqual(rows['snapshot_directory']['state'], 'NOT_SELECTED')
        self.assertEqual(rows['paid_chat']['state'], 'NOT_SELECTED')
        self.assertEqual(rows['eda_facts']['state'], 'CONFIGURED_DB_NOT_CHECKED')
        self.assertFalse(report['eda_database_verified']);self.assertFalse(report['service_ready_verified'])
        self.assertFalse(report['network_access_performed']);self.assertFalse(report['budget_initialized_or_reset'])
    def test_jdbc_review_source_skips_file_references_without_claiming_database_success(self):
        self.app.update(YOUTOPIA_INSIGHTS_STORAGE='jdbc',YOUTOPIA_INSIGHTS_DIRECTORY=str(self.runtime / 'unused-exports'))
        (self.runtime / 'exports').rmdir();self.write_runtime()
        before_source=d.inventory(self.source);before_env=(self.runtime / 'app.env').read_bytes()
        with patch.object(subprocess,'run',side_effect=AssertionError('No command execution')):
            report=self.check(True)
        rows={row['name']:row for row in report['checks']}
        self.assertEqual(report['status'],'INPUT_REFERENCES_PREPARED')
        self.assertEqual(rows['review_storage_jdbc'],{'name':'review_storage_jdbc','ready':True,'state':'CONFIGURED_DB_NOT_CHECKED'})
        for name in ('snapshot_directory','published_snapshots'):
            self.assertEqual(rows[name],{'name':name,'ready':True,'state':'NOT_SELECTED_JDBC'})
        self.assertFalse(report['review_database_verified']);self.assertFalse(report['service_ready_verified'])
        self.assertFalse(report['network_access_performed']);self.assertFalse(report['budget_initialized_or_reset'])
        self.assertEqual(d.inventory(self.source),before_source);self.assertEqual((self.runtime / 'app.env').read_bytes(),before_env)
        self.assertFalse((self.runtime / 'new.env').exists())
    def test_jdbc_storage_does_not_bypass_invalid_selection_or_unused_path_security(self):
        self.app.update(YOUTOPIA_INSIGHTS_STORAGE='sqlite',YOUTOPIA_INSIGHTS_DIRECTORY='');self.write_runtime()
        report=self.check();rows={row['name']:row for row in report['checks']}
        self.assertEqual(report['status'],'NOT_PREPARED');self.assertFalse(rows['app_input']['ready'])
        self.app['YOUTOPIA_INSIGHTS_STORAGE']='jdbc'
        linked=self.runtime / 'linked-exports';linked.symlink_to(self.runtime / 'exports')
        self.config['snapshot_directory']=str(linked);self.write_runtime()
        with self.assertRaisesRegex(d.Invalid,'SYMLINK_NOT_ALLOWED'):
            self.check()
        self.config['snapshot_directory']=str(self.source);self.write_runtime()
        with self.assertRaisesRegex(d.Invalid,'PATH_OVERLAPS_FROZEN_INPUTS'):
            self.check()
    def test_eda_chat_alone_checks_existing_shared_receipt_without_creating_or_resetting_it(self):
        epoch = '11111111-1111-4111-8111-111111111111';receipt = Path('/var/lib/youtopia-app-chat') / (epoch + '.json')
        self.app.update(YOUTOPIA_EDA_ENABLED='true', YOUTOPIA_EDA_CHAT_ENABLED='true',
                        YOUTOPIA_CHAT_ENABLED='false', YOUTOPIA_INSIGHT_CHAT_ENABLED='false', YOUTOPIA_INSIGHTS_DIRECTORY='',
                        YOUTOPIA_CHAT_BUDGET_EPOCH=epoch, YOUTOPIA_CHAT_BUDGET_FILE=str(receipt))
        (self.runtime / 'exports').rmdir();self.write_runtime()
        before_source = d.inventory(self.source);before_env = (self.runtime / 'app.env').read_bytes()
        with patch.object(d, 'existing_receipt', return_value=False) as existing:
            missing = self.check();existing.assert_called_once_with(receipt)
        self.assertEqual(missing['status'], 'NOT_PREPARED')
        self.assertEqual(next(row for row in missing['checks'] if row['name'] == 'existing_shared_budget')['state'], 'MISSING_OPERATOR_REVIEW_NO_RESET')
        with patch.object(d, 'existing_receipt', return_value=True) as existing:
            prepared = self.check();existing.assert_called_once_with(receipt)
        self.assertEqual(prepared['status'], 'INPUT_REFERENCES_PREPARED')
        self.assertFalse(prepared['budget_initialized_or_reset']);self.assertFalse(prepared['eda_database_verified'])
        self.assertEqual(d.inventory(self.source), before_source);self.assertEqual((self.runtime / 'app.env').read_bytes(), before_env)
        self.assertFalse((self.runtime / 'new.env').exists())
    def test_eda_does_not_bypass_selected_review_path_matching_or_unused_path_symlink_guards(self):
        self.app['YOUTOPIA_EDA_ENABLED'] = 'true';self.app['YOUTOPIA_INSIGHTS_DIRECTORY'] = str(self.runtime / 'different-exports');self.write_runtime()
        with self.assertRaisesRegex(d.Invalid, 'SNAPSHOT_CONFIG_PATH_MISMATCH'):
            self.check()
        self.app['YOUTOPIA_INSIGHTS_DIRECTORY'] = '';linked = self.runtime / 'linked-exports';linked.symlink_to(self.runtime / 'exports')
        self.config['snapshot_directory'] = str(linked);self.write_runtime()
        with self.assertRaisesRegex(d.Invalid, 'SYMLINK_NOT_ALLOWED'):
            self.check()
    def test_secret_values_and_malformed_private_json_never_appear_in_cli_reports(self):
        def invoke():
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = d.main(['plan', '--source-root', str(self.source), '--release-root', str(self.release), '--manifest-sha256', self.manifest_sha,
                    '--seal', str(self.anchor), '--seal-sha256', self.sealed['seal_sha256'], '--runtime-config', str(self.config_file)])
            return code, output.getvalue()
        code, output = invoke();self.assertEqual(code, 2)
        for secret in ('synthetic-api-key-never-real', 'synthetic-DB-secret-never-real', self.app['YOUTOPIA_ACCOUNT_HMAC_KEY']):
            self.assertNotIn(secret, output)
        self.config_file.write_text('{"secret":"synthetic-private-parser-fragment",')
        code, output = invoke();self.assertEqual(code, 1);self.assertNotIn('synthetic-private-parser-fragment', output)
    def test_runtime_protecthome_assets_and_nonprivate_configuration_are_rejected(self):
        self.config['snapshot_directory'] = '/home/user/reviews';self.write_runtime()
        with self.assertRaisesRegex(d.Invalid, 'SERVICE_ASSET_HIDDEN_BY_PROTECT_HOME'):
            self.check()
        self.config['snapshot_directory'] = str(self.runtime / 'exports');self.write_runtime();self.config_file.chmod(0o644)
        with self.assertRaisesRegex(d.Invalid, 'PRIVATE_RUNTIME_CONFIG_REQUIRED'):
            self.check()
    def test_published_pointer_hash_check_does_not_claim_snapshot_semantic_or_service_acceptance(self):
        identifier = '11111111-1111-4111-8111-111111111111';directory = self.runtime / 'exports'
        (directory / (identifier + '.json')).write_text('{"synthetic":"reference only"}')
        (directory / (identifier + '.sha256')).write_text(d.file_hash(directory / (identifier + '.json')) + '\n')
        (directory / 'current.json').write_text(json.dumps({'schema': 'youtopia.review-insights.index.v1', 'games': {'570': identifier}}))
        report = self.check();row = next(c for c in report['checks'] if c['name'] == 'published_snapshots')
        self.assertTrue(row['ready']);self.assertFalse(report['service_ready_verified'])
        (directory / (identifier + '.json')).write_text('tampered')
        self.assertFalse(next(c for c in self.check()['checks'] if c['name'] == 'published_snapshots')['ready'])
    def prepare_update(self, enable_chat=False, output=None, existing=None):
        return d.prepare_eda_config(self.source, self.release, self.manifest_sha, self.anchor, self.sealed['seal_sha256'],
                                   existing or self.runtime / 'app.env', output or self.runtime / 'prepared', enable_chat)
    def test_existing_whole_env_without_input_json_is_preserved_in_new_private_files(self):
        (self.runtime / 'input.json').unlink();old = (self.runtime / 'app.env').read_bytes()
        report = self.prepare_update();prepared = json.loads(Path(report['input_file']).read_text())
        for key, value in self.app.items():
            if key not in ('YOUTOPIA_EDA_ENABLED', 'YOUTOPIA_EDA_CHAT_ENABLED'):
                self.assertEqual(prepared[key], value, key)
        self.assertEqual(prepared['YOUTOPIA_EDA_ENABLED'], 'true');self.assertEqual(prepared['YOUTOPIA_EDA_CHAT_ENABLED'], 'false')
        self.assertEqual((self.runtime / 'app.env').read_bytes(), old)
        self.assertEqual((self.runtime / 'prepared').stat().st_mode & 0o777, 0o700)
        self.assertEqual({p.name for p in (self.runtime / 'prepared').iterdir()}, {'app-input.json', 'app.env'})
        for file in (self.runtime / 'prepared').iterdir():
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(d.parse_environment(Path(report['environment_file']).read_text()), prepared)
        self.assertFalse(report['existing_environment_modified']);self.assertFalse(report['configuration_applied'])
    def test_legacy_unquoted_env_fills_only_optional_defaults_and_reuses_existing_model(self):
        legacy = dict(self.app)
        with d.source_module(self.source, 'prepare-runtime-config') as validator:
            optional = set(validator.OPTIONAL_INSIGHTS_DEFAULTS)
        for key in optional:
            legacy.pop(key, None)
        legacy['YOUTOPIA_CHAT_MODEL'] = 'existing-reviewed-model'
        env = self.runtime / 'app.env';env.write_text('# Original generated template\n' + ''.join(key + '=' + value + '\n' for key, value in legacy.items()))
        report = self.prepare_update();prepared = json.loads(Path(report['input_file']).read_text())
        self.assertEqual(set(prepared) - set(legacy), optional)
        self.assertEqual(prepared['YOUTOPIA_EDA_CHAT_MODEL'], 'existing-reviewed-model')
        self.assertEqual(prepared['YOUTOPIA_INSIGHTS_STORAGE'], 'file')
        self.assertEqual(report['model_source'], 'EXISTING_INTRODUCTION_MODEL')
        for key, value in legacy.items():
            self.assertEqual(prepared[key], value)
    def test_external_config_preparation_preserves_existing_jdbc_storage_selection(self):
        self.app.update(YOUTOPIA_INSIGHTS_STORAGE='jdbc',YOUTOPIA_INSIGHTS_DIRECTORY='');self.write_runtime()
        before=(self.runtime / 'app.env').read_bytes()
        report=self.prepare_update();prepared=json.loads(Path(report['input_file']).read_text())
        self.assertEqual(prepared['YOUTOPIA_INSIGHTS_STORAGE'],'jdbc')
        self.assertEqual(prepared['YOUTOPIA_INSIGHTS_DIRECTORY'],'')
        self.assertEqual(d.parse_environment(Path(report['environment_file']).read_text())['YOUTOPIA_INSIGHTS_STORAGE'],'jdbc')
        self.assertEqual((self.runtime / 'app.env').read_bytes(),before)
        self.assertFalse(report['configuration_applied']);self.assertFalse(report['network_access_performed'])
    def test_quoted_literal_secrets_roundtrip_without_shell_expansion_or_secret_stdout(self):
        marker = self.runtime / 'must-not-execute'
        secret = 'literal $(touch ' + str(marker) + ') `touch marker` # 한글 "quote" \\end'
        self.app['YOUTOPIA_MEMBER_DB_PASSWORD'] = secret;self.write_runtime()
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch.object(subprocess, 'run', side_effect=AssertionError('No shell execution')):
            status = d.main(['prepare-eda-config', '--source-root', str(self.source), '--release-root', str(self.release),
                '--manifest-sha256', self.manifest_sha, '--seal', str(self.anchor), '--seal-sha256', self.sealed['seal_sha256'],
                '--existing-env', str(self.runtime / 'app.env'), '--output-directory', str(self.runtime / 'prepared')])
        self.assertEqual(status, 0);self.assertNotIn(secret, output.getvalue());self.assertNotIn(self.app['YOUTOPIA_CHAT_OPENAI_API_KEY'], output.getvalue())
        self.assertEqual(json.loads((self.runtime / 'prepared/app-input.json').read_text())['YOUTOPIA_MEMBER_DB_PASSWORD'], secret)
        self.assertFalse(marker.exists())
    def test_requested_chat_uses_only_existing_key_and_shared_receipt_and_lock(self):
        epoch = '11111111-1111-4111-8111-111111111111';receipt = Path('/var/lib/youtopia-app-chat') / (epoch + '.json')
        self.app.update(YOUTOPIA_CHAT_BUDGET_EPOCH=epoch, YOUTOPIA_CHAT_BUDGET_FILE=str(receipt), YOUTOPIA_EDA_CHAT_MODEL='existing-market-model')
        self.write_runtime();old = dict(self.app)
        with patch.object(d, 'existing_receipt', return_value=True) as check:
            report = self.prepare_update(True)
        self.assertEqual([call.args[0] for call in check.call_args_list], [receipt, Path(str(receipt) + '.lock')])
        prepared = json.loads(Path(report['input_file']).read_text());self.assertEqual(prepared['YOUTOPIA_EDA_CHAT_ENABLED'], 'true')
        for key in ('YOUTOPIA_CHAT_OPENAI_API_KEY', 'YOUTOPIA_CHAT_BUDGET_EPOCH', 'YOUTOPIA_CHAT_BUDGET_FILE', 'YOUTOPIA_EDA_CHAT_MODEL', 'YOUTOPIA_CHAT_MODEL'):
            self.assertEqual(prepared[key], old[key])
        self.assertEqual(report['model_source'], 'EXISTING_EDA_MODEL');self.assertFalse(report['budget_initialized_or_reset'])
        self.assertFalse(report['service_started']);self.assertFalse(report['network_access_performed'])
    def test_missing_key_or_existing_budget_does_not_fake_chat_enabled(self):
        for key, reason in (('YOUTOPIA_CHAT_OPENAI_API_KEY', 'EXISTING_KEY_MISSING'),
                            ('YOUTOPIA_CHAT_BUDGET_EPOCH', 'EXISTING_SHARED_BUDGET_NOT_CONFIGURED')):
            self.app['YOUTOPIA_CHAT_OPENAI_API_KEY'] = '' if key == 'YOUTOPIA_CHAT_OPENAI_API_KEY' else 'synthetic-api-key-never-real'
            self.write_runtime();output = self.runtime / ('prepared-' + key)
            with patch.object(d, 'existing_receipt', side_effect=AssertionError('No missing-budget initialization')):
                report = self.prepare_update(True, output)
            self.assertEqual(report['status'], 'PREPARED_FACTS_ONLY_CHAT_NOT_READY');self.assertEqual(report['chat_state'], reason)
            prepared = json.loads(Path(report['input_file']).read_text());self.assertEqual(prepared['YOUTOPIA_EDA_CHAT_ENABLED'], 'false')
            self.assertEqual(prepared['YOUTOPIA_CHAT_BUDGET_EPOCH'], self.app['YOUTOPIA_CHAT_BUDGET_EPOCH'])
        epoch = '11111111-1111-4111-8111-111111111111';self.app.update(YOUTOPIA_CHAT_BUDGET_EPOCH=epoch, YOUTOPIA_CHAT_BUDGET_FILE='/var/lib/youtopia-app-chat/' + epoch + '.json');self.write_runtime()
        with patch.object(d, 'existing_receipt', return_value=False):
            report = self.prepare_update(True)
        self.assertEqual(report['chat_state'], 'EXISTING_SHARED_RECEIPT_OR_LOCK_NOT_READY')
        self.assertEqual(json.loads(Path(report['input_file']).read_text())['YOUTOPIA_EDA_CHAT_ENABLED'], 'false')
    def test_duplicate_unknown_ambiguous_or_minimal_missing_required_env_is_rejected_before_output(self):
        env = self.runtime / 'app.env';original = env.read_text()
        cases = (original + 'YOUTOPIA_DATA_DB_USER=duplicate\n', original + 'UNREVIEWED_SETTING=must-not-drop\n',
                 original + 'export EXTRA=unsupported\n', 'YOUTOPIA_CHAT_MODEL=existing-model\n')
        for index, content in enumerate(cases):
            env.write_text(content);output = self.runtime / ('rejected-' + str(index))
            with self.assertRaises(d.Invalid):
                self.prepare_update(output=output)
            self.assertFalse(output.exists());self.assertEqual(env.read_text(), content)
        for raw in ('A="bad\\ninterpretation"\n', "A='single quotes'\n", ' A=value\n', 'A=value with spaces\n'):
            with self.assertRaises(d.Invalid):
                d.parse_environment(raw)
    def test_accounts_and_existing_model_selection_are_required_without_silent_enable_or_costly_fallback(self):
        self.app['YOUTOPIA_ACCOUNTS_ENABLED'] = 'false';self.write_runtime()
        with self.assertRaisesRegex(d.Invalid, 'RUNTIME_STRUCTURE_INVALID_VALUES_SUPPRESSED'):
            self.prepare_update()
        self.assertFalse((self.runtime / 'prepared').exists())
        self.app['YOUTOPIA_ACCOUNTS_ENABLED'] = 'true';self.app.pop('YOUTOPIA_EDA_CHAT_MODEL');self.app['YOUTOPIA_CHAT_MODEL'] = '';self.write_runtime()
        with self.assertRaisesRegex(d.Invalid, 'EXISTING_MODEL_SELECTION_REQUIRED'):
            self.prepare_update()
        self.assertFalse((self.runtime / 'prepared').exists())
    def test_prepared_update_does_not_overwrite_or_follow_existing_env_or_output_links(self):
        report = self.prepare_update();before = Path(report['environment_file']).read_bytes()
        with self.assertRaisesRegex(d.Invalid, 'NEW_EXTERNAL_CONFIG_DIRECTORY_REQUIRED'):
            self.prepare_update()
        self.assertEqual(Path(report['environment_file']).read_bytes(), before)
        linked = self.runtime / 'linked.env';linked.symlink_to(self.runtime / 'app.env')
        with self.assertRaisesRegex(d.Invalid, 'SYMLINK_NOT_ALLOWED'):
            self.prepare_update(existing=linked, output=self.runtime / 'second')
        linked_out = self.runtime / 'linked-output';linked_out.symlink_to(self.runtime / 'prepared')
        with self.assertRaisesRegex(d.Invalid, 'SYMLINK_NOT_ALLOWED'):
            self.prepare_update(output=linked_out)


if __name__ == '__main__':
    unittest.main()
