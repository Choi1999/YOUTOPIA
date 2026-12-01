"""Temporary synthetic Git repositories; no real reviews, models or remote calls."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

sys.dont_write_bytecode = True
import package_submission as p


class SubmissionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='submission-synthetic-')
        self.root = Path(self.temp.name).resolve()
        self.repo = self.root / 'repository'
        self.repo.mkdir()
        self.git('init', '-q')
        self.write('README.md', 'Synthetic public source\n')
        self.write('.gitignore', 'build/\n__pycache__/\n*.pyc\n')
        self.write('docs/submission/README_KO.md', '합성 제출 안내\n')
        self.write('docs/submission/metrics.csv', 'condition,reviews,f1\nsynthetic,3,0.5\n')
        self.write('src/test/fixtures/00-fixture.sql', '-- synthetic fixture only\n')
        self.write('tools/synthetic.py', 'print("synthetic")\n')
        self.commit()
        self.output = self.root / 'delivery'

    def tearDown(self):
        self.temp.cleanup()

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args], stderr=subprocess.DEVNULL)

    def write(self, name, text):
        target = self.repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8')

    def commit(self):
        self.git('add', '.')
        self.git('-c', 'user.name=Synthetic Test', '-c', 'user.email=synthetic@example.invalid',
                 '-c', 'commit.gpgsign=false', 'commit', '-qm', 'synthetic source')

    def make(self):
        result = p.package(self.repo, self.output)
        self.assertEqual(result['status'], 'PACKAGED')
        self.assertFalse(result['service_or_production_readiness_verified'])
        return result

    def test_source_and_presentation_relocate_without_git_or_external_assets(self):
        result = self.make()
        relocated = self.root / 'relocated'
        shutil.copytree(self.output, relocated)
        checked = p.verify(relocated, result['manifest_sha256'])
        self.assertEqual(checked['status'], 'VERIFIED')
        self.assertFalse(checked['git_reference_verified'])
        with zipfile.ZipFile(relocated / 'source.zip') as archive:
            names = archive.namelist()
            self.assertIn('source/src/test/fixtures/00-fixture.sql', names)
            self.assertNotIn('source/.git/config', names)
            self.assertEqual(archive.read('source/README.md'), b'Synthetic public source\n')
        with zipfile.ZipFile(relocated / 'presentation.zip') as archive:
            self.assertEqual(set(archive.namelist()), {
                'docs/submission/README_KO.md', 'docs/submission/metrics.csv'})

    def test_tracked_changes_and_new_untracked_files_both_block_packaging(self):
        self.write('README.md', 'modified\n')
        with self.assertRaisesRegex(p.frozen.Invalid, 'CLEAN_COMMITTED_SOURCE_REQUIRED'):
            p.package(self.repo, self.output)
        self.assertFalse(self.output.exists())
        self.git('checkout', '--', 'README.md')
        self.write('untracked.txt', 'unknown\n')
        with self.assertRaisesRegex(p.frozen.Invalid, 'CLEAN_COMMITTED_SOURCE_REQUIRED'):
            p.package(self.repo, self.output)

    def test_presentation_generator_is_copied_with_source_hash_without_execution(self):
        marker = self.root / 'generator-must-not-run'
        generator = ('from pathlib import Path\n'
                     'Path(' + repr(str(marker)) + ').write_text("unexpected execution")\n'
                     'raise RuntimeError("packaging must never execute this source")\n')
        self.write('docs/submission/generate_figures.py', generator)
        self.write('docs/submission/FIGURES_KO.md', '[재생성 도구](generate_figures.py)\n')
        self.commit()
        result = self.make()
        self.assertFalse(marker.exists())
        name = 'docs/submission/generate_figures.py'
        with zipfile.ZipFile(self.output / 'source.zip') as source, \
                zipfile.ZipFile(self.output / 'presentation.zip') as presentation:
            raw_source = source.read('source/' + name)
            raw_presentation = presentation.read(name)
        self.assertEqual(raw_source, generator.encode())
        self.assertEqual(raw_source, raw_presentation)
        manifest = json.loads((self.output / p.MANIFEST).read_text())
        self.assertEqual(manifest['presentation_files'][name], manifest['source_files'][name])
        self.assertEqual(manifest['presentation_files'][name]['sha256'],
                         hashlib.sha256(raw_source).hexdigest())
        self.assertEqual(p.verify(self.output, result['manifest_sha256'])['status'], 'VERIFIED')
        self.assertFalse(marker.exists())

    def test_ignored_local_build_is_not_archived_and_tracked_build_is_rejected(self):
        self.write('build/local.txt', 'ignored local result\n')
        self.make()
        with zipfile.ZipFile(self.output / 'source.zip') as archive:
            self.assertFalse(any('/build/' in name for name in archive.namelist()))
        self.git('add', '-f', 'build/local.txt')
        self.git('-c', 'user.name=Synthetic Test', '-c', 'user.email=synthetic@example.invalid',
                 '-c', 'commit.gpgsign=false', 'commit', '-qm', 'prohibited build')
        with self.assertRaisesRegex(p.frozen.Invalid, 'PRIVATE_OR_GENERATED_PATH_REJECTED'):
            p.package(self.repo, self.root / 'second')

    def test_private_and_model_formats_and_real_key_shapes_are_rejected(self):
        for name, text, error in (
            ('private/unknown.txt', 'x', 'PRIVATE_OR_GENERATED_PATH_REJECTED'),
            ('model.safetensors', 'x', 'RUNTIME_OR_DATA_FORMAT_REJECTED'),
            ('reviews.jsonl', '{}\n', 'RUNTIME_OR_DATA_FORMAT_REJECTED'),
            ('.env', 'x', 'ENVIRONMENT_FILE_REJECTED'),
            ('notes.txt', 'sk-' + 'Z' * 45, 'SECRET_SHAPE_REJECTED'),
            ('operating.sql', '-- synthetic but outside fixture path', 'NON_FIXTURE_SQL_REJECTED'),
        ):
            with self.subTest(name=name):
                with self.assertRaisesRegex(p.frozen.Invalid, error):
                    p.public_source(name, text.encode())

    def test_archive_byte_tamper_fails_against_manifest(self):
        result = self.make()
        with (self.output / 'source.zip').open('ab') as stream:
            stream.write(b'changed')
        with self.assertRaisesRegex(p.frozen.Invalid, 'ARCHIVE_DIGEST_MISMATCH'):
            p.verify(self.output, result['manifest_sha256'])

    def test_source_inventory_rejects_an_extra_archive_member_even_with_new_archive_hash(self):
        result = self.make()
        source = self.output / 'source.zip'
        with zipfile.ZipFile(source, 'a') as archive:
            info = zipfile.ZipInfo('source/extra.txt')
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, 'extra')
        manifest_path = self.output / p.MANIFEST
        manifest = json.loads(manifest_path.read_text())
        manifest['artifacts']['source.zip'] = {
            'sha256': p.frozen.file_hash(source), 'bytes': source.stat().st_size}
        manifest_path.write_bytes(p.frozen.canonical(manifest) + b'\n')
        with self.assertRaisesRegex(p.frozen.Invalid, 'SOURCE_INVENTORY_MISMATCH'):
            p.verify(self.output, p.frozen.file_hash(manifest_path))

    def test_extra_missing_and_modified_checksum_files_are_rejected(self):
        result = self.make()
        self.output.joinpath('extra.txt').write_text('unexpected')
        with self.assertRaisesRegex(p.frozen.Invalid, 'SUBMISSION_FILE_SET_MISMATCH'):
            p.verify(self.output, result['manifest_sha256'])
        self.output.joinpath('extra.txt').unlink()
        self.output.joinpath(p.SUMS).write_text('changed')
        with self.assertRaisesRegex(p.frozen.Invalid, 'CHECKSUM_FILE_MISMATCH'):
            p.verify(self.output, result['manifest_sha256'])
        self.output.joinpath(p.SUMS).unlink()
        with self.assertRaisesRegex(p.frozen.Invalid, 'SUBMISSION_FILE_SET_MISMATCH'):
            p.verify(self.output, result['manifest_sha256'])

    def test_changed_manifest_cannot_authenticate_itself_with_old_anchor(self):
        result = self.make()
        manifest = self.output / p.MANIFEST
        manifest.write_bytes(manifest.read_bytes() + b' ')
        with self.assertRaisesRegex(p.frozen.Invalid, 'MANIFEST_SHA256_MISMATCH'):
            p.verify(self.output, result['manifest_sha256'])

    def test_output_is_external_new_and_never_overwritten(self):
        result = self.make()
        old = (self.output / p.MANIFEST).read_bytes()
        with self.assertRaisesRegex(p.frozen.Invalid, 'NEW_EXTERNAL_OUTPUT_REQUIRED'):
            p.package(self.repo, self.output)
        self.assertEqual((self.output / p.MANIFEST).read_bytes(), old)
        with self.assertRaisesRegex(p.frozen.Invalid, 'PATH_OVERLAPS_FROZEN_INPUTS'):
            p.package(self.repo, self.repo / 'delivery')
        with self.assertRaisesRegex(p.frozen.Invalid, 'ABSOLUTE_CANONICAL_PATH_REQUIRED'):
            p.package(self.repo, 'relative-output')
        self.assertEqual(p.verify(self.output, result['manifest_sha256'])['status'], 'VERIFIED')

    def test_crlf_attributes_are_preserved_and_repeated_packaging_is_deterministic(self):
        self.write('.gitattributes', 'gradlew.bat text eol=crlf\n')
        self.write('gradlew.bat', '@echo off\necho synthetic\n')
        self.commit()
        first = self.make()
        with zipfile.ZipFile(self.output / 'source.zip') as archive:
            self.assertIn(b'\r\n', archive.read('source/gradlew.bat'))
        second_path = self.root / 'second'
        second = p.package(self.repo, second_path)
        self.assertEqual(first['manifest_sha256'], second['manifest_sha256'])
        self.assertEqual((self.output / 'source.zip').read_bytes(), (second_path / 'source.zip').read_bytes())

    def test_export_ignored_files_cannot_silently_disappear(self):
        self.write('.gitattributes', 'README.md export-ignore\n')
        self.commit()
        with self.assertRaisesRegex(p.frozen.Invalid, 'GIT_ARCHIVE_FILE_SET_MISMATCH'):
            p.package(self.repo, self.output)
        self.assertFalse(self.output.exists())

    def test_symlink_and_custom_filters_are_rejected(self):
        self.write('.gitattributes', 'README.md filter=unknown\n')
        self.commit()
        with self.assertRaisesRegex(p.frozen.Invalid, 'CUSTOM_GIT_FILTER_NOT_ALLOWED'):
            p.package(self.repo, self.output)
        self.write('.gitattributes', '')
        (self.repo / 'link').symlink_to('README.md')
        self.commit()
        with self.assertRaisesRegex(p.frozen.Invalid, 'INVALID_GIT_ARCHIVE_MEMBER'):
            p.package(self.repo, self.output)

    def test_optional_git_reference_detects_different_commit(self):
        result = self.make()
        self.write('README.md', 'another committed version\n')
        self.commit()
        with self.assertRaisesRegex(p.frozen.Invalid, 'GIT_HEAD_MISMATCH'):
            p.verify(self.output, result['manifest_sha256'], self.repo)

    def test_cli_reports_fixed_error_codes_and_no_success_on_invalid_input(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = p.main(['verify', '--output', str(self.output), '--manifest-sha256', 'invalid'])
        self.assertEqual(status, 2)
        self.assertEqual(json.loads(output.getvalue()), {'status': 'FAILED', 'code': 'MANIFEST_SHA256_REQUIRED'})


if __name__ == '__main__':
    unittest.main()
