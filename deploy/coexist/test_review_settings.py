"""Synthetic private env preparation; never reads operating settings or applies them."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parent / 'prepare-review-settings.py'
spec = importlib.util.spec_from_file_location('review_settings', SOURCE)
settings = importlib.util.module_from_spec(spec)
spec.loader.exec_module(settings)


class ReviewSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='review-settings-test-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.existing = self.base / 'existing.env'
        self.out = self.base / 'prepared'

    def source(self, raw):
        self.existing.write_bytes(raw)
        self.existing.chmod(0o600)
        return raw

    def test_only_two_existing_lines_change_and_all_unrelated_secret_bytes_are_preserved(self):
        unrelated = b'# synthetic header\nYOUTOPIA_CONTROL_HMAC_KEY="literal$#` \\"quote\\""\n'
        unrelated += b'YOUTOPIA_CHAT_BUDGET_EPOCH="same-synthetic-epoch"\nYOUTOPIA_EDA_ENABLED=false\n'
        raw = self.source(unrelated + b'YOUTOPIA_INSIGHTS_STORAGE="file"\n'
                          b'YOUTOPIA_REVIEW_ACTIVITY_ENABLED="false"\n# trailing comment\n')
        receipt = settings.prepare(self.existing, self.out)
        new = (self.out / 'app.env').read_bytes()
        self.assertEqual(new, unrelated + b'YOUTOPIA_INSIGHTS_STORAGE=jdbc\n'
                         b'YOUTOPIA_REVIEW_ACTIVITY_ENABLED=true\n# trailing comment\n')
        self.assertEqual(self.existing.read_bytes(), raw)
        self.assertEqual((self.out / 'previous-app.env').read_bytes(), raw)
        self.assertEqual(receipt['changedKeys'], sorted(k.decode() for k in settings.TARGETS))
        self.assertEqual(set(receipt), {'schema', 'status', 'changedKeys', 'files'})
        self.assertNotIn('same-synthetic-epoch', json.dumps(receipt))
        for name, digest in receipt['files'].items():
            self.assertEqual(hashlib.sha256((self.out / name).read_bytes()).hexdigest(), digest)
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o700)
        self.assertTrue(all(p.stat().st_mode & 0o777 == 0o600 for p in self.out.iterdir()))

    def test_missing_flags_append_with_crlf_and_preserve_existing_unterminated_prefix(self):
        raw = self.source(b'# synthetic\r\nYOUTOPIA_CHAT_ENABLED=false')
        settings.prepare(self.existing, self.out)
        new = (self.out / 'app.env').read_bytes()
        self.assertTrue(new.startswith(raw + b'\r\n'))
        self.assertIn(b'YOUTOPIA_INSIGHTS_STORAGE=jdbc\r\n', new)
        self.assertIn(b'YOUTOPIA_REVIEW_ACTIVITY_ENABLED=true\r\n', new)
        self.assertNotIn(b'\n', new.replace(b'\r\n', b''))

    def test_duplicate_target_is_rejected_without_creating_an_output(self):
        raw = self.source(b'YOUTOPIA_INSIGHTS_STORAGE=file\n  YOUTOPIA_INSIGHTS_STORAGE =jdbc\n')
        with self.assertRaisesRegex(ValueError, 'DUPLICATE_TARGET'):
            settings.prepare(self.existing, self.out)
        self.assertFalse(self.out.exists()); self.assertEqual(self.existing.read_bytes(), raw)

    def test_multiline_unrelated_values_and_embedded_flag_text_are_unchanged(self):
        raw = self.source(b'YOUTOPIA_SYNTHETIC_NOTE="first\nYOUTOPIA_INSIGHTS_STORAGE=file\nlast"\n'
                          b'YOUTOPIA_INSIGHTS_STORAGE=file\nYOUTOPIA_REVIEW_ACTIVITY_ENABLED=true\n')
        settings.prepare(self.existing, self.out)
        new = (self.out / 'app.env').read_bytes()
        self.assertTrue(new.startswith(raw[:raw.index(b'last"\n') + len(b'last"\n')]))
        self.assertTrue(new.endswith(b'YOUTOPIA_INSIGHTS_STORAGE=jdbc\nYOUTOPIA_REVIEW_ACTIVITY_ENABLED=true\n'))

    def test_permissions_symlinks_and_new_output_boundaries_are_enforced(self):
        self.source(b'# synthetic\n')
        self.existing.chmod(0o644)
        with self.assertRaises(ValueError): settings.prepare(self.existing, self.out)
        self.existing.chmod(0o600)
        link = self.base / 'link'; link.symlink_to(self.existing)
        with self.assertRaises(ValueError): settings.prepare(link, self.out)
        fifo = self.base / 'fifo'; os.mkfifo(fifo, 0o600)
        with self.assertRaises(ValueError): settings.prepare(fifo, self.out)
        directory = self.base / 'directory'; directory.mkdir()
        alias = self.base / 'alias'; alias.symlink_to(directory, target_is_directory=True)
        with self.assertRaises(ValueError): settings.prepare(self.existing, alias / 'new')
        with patch.object(settings, 'CHECKOUT', directory):
            with self.assertRaisesRegex(ValueError, 'OUTSIDE_CHECKOUT'):
                settings.prepare(self.existing, directory / 'under-git')
        self.out.mkdir(); sentinel = self.out / 'retain'; sentinel.write_text('retain')
        with self.assertRaises(ValueError): settings.prepare(self.existing, self.out)
        self.assertEqual(sentinel.read_text(), 'retain')

    def test_invalid_utf8_nul_oversize_and_multiline_target_fail_before_output(self):
        for raw in (b'\xff', b'KEY=\x00\n', b'a' * (512 * 1024 + 1),
                    b'YOUTOPIA_INSIGHTS_STORAGE="file\ncontinued"\n'):
            self.source(raw)
            with self.subTest(size=len(raw)), self.assertRaises((ValueError, UnicodeError)):
                settings.prepare(self.existing, self.out)
            self.assertFalse(self.out.exists())

    def test_import_and_prepare_have_no_external_operations_and_cli_suppresses_values(self):
        self.source(b'# synthetic\n')
        with patch('subprocess.run', side_effect=AssertionError('no external process')):
            runpy.run_path(str(SOURCE))
            settings.prepare(self.existing, self.out)
        self.source(b'YOUTOPIA_INSIGHTS_STORAGE=file\nYOUTOPIA_INSIGHTS_STORAGE=SYNTHETIC_DO_NOT_PRINT\n')
        result = subprocess.run([sys.executable, str(SOURCE), '--existing-env', str(self.existing),
            '--out', str(self.base / 'new')], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('values suppressed', result.stderr)
        self.assertNotIn('SYNTHETIC_DO_NOT_PRINT', result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
