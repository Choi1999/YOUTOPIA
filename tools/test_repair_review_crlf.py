"""Synthetic-only CRLF repair contracts; --integration uses an owned PG16 DB."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from types import SimpleNamespace
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import uuid

import collect_steam_review_corpus as collector
import repair_review_crlf as repair
import review_db_pipeline as p
from test_review_db_pipeline import FakeClient, NOW, source_item

INTEGRATION = '--integration' in sys.argv


def make_corpus(root):
    work, output = root / 'collector', root / 'corpus'
    collector.prepare(work, [570], utc_clock=lambda: NOW)
    rows = [source_item('100', body="합성 CRLF\r\n'😀\r\n끝"),
            source_item('200', body="합성 원문 ' $repair_rows$ 그대로"),
            source_item('300', body='두 번째 합성\r\n끝')]
    rows[2]['author']['playtime_at_review'] = None
    pages = {(570, '*'): {'success': 1, 'reviews': rows, 'cursor': 'next'},
             (570, 'next'): {'success': 1, 'reviews': [], 'cursor': 'end'}}
    with redirect_stdout(io.StringIO()):
        collector.collect(work, FakeClient(pages), utc_clock=lambda: NOW)
        collector.export(work, output)
    return output


def fingerprint(root):
    return {path.name: p.file_hash(path) for path in root.iterdir() if path.is_file()}


class RepairContracts(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.corpus = make_corpus(self.root)

    def test_plan_is_private_does_not_connect_or_change_sealed_source(self):
        before = fingerprint(self.corpus)
        calls = []
        receipt = repair.repair(self.corpus, self.root / 'plan', executor=lambda sql: calls.append(sql))
        self.assertEqual(calls, [])
        self.assertFalse(receipt['databaseExecuted'])
        self.assertEqual(receipt['sourceRows'], 3)
        self.assertEqual(receipt['sourceCrlfRows'], 2)
        self.assertEqual(fingerprint(self.corpus), before)
        self.assertEqual((self.root / 'plan').stat().st_mode & 0o777, 0o700)
        for name in ('repair.sql', 'receipt.json'):
            self.assertEqual((self.root / 'plan' / name).stat().st_mode & 0o777, 0o600)
        self.assertEqual(receipt['sqlSha256'], p.file_hash(self.root / 'plan' / 'repair.sql'))
        self.assertNotIn('합성', json.dumps(receipt, ensure_ascii=False))
        with self.assertRaises(ValueError):
            repair.repair(self.corpus, self.root / 'plan')
        with self.assertRaises(ValueError):
            repair.repair(self.corpus, p.HERE.parent / 'forbidden-repair-output')
        with self.assertRaises(ValueError):
            repair.repair(self.corpus, self.corpus / 'repair-output')

    def test_all_sealed_members_and_source_row_hashes_are_required(self):
        (self.corpus / 'observations.jsonl').write_text('altered')
        with self.assertRaisesRegex(ValueError, 'SEALED_CORPUS_MEMBER_CHANGED'):
            repair.repair(self.corpus, self.root / 'plan')
        self.assertFalse((self.root / 'plan').exists())

    def test_cli_error_does_not_echo_private_input(self):
        error = io.StringIO()
        with redirect_stderr(error):
            status = repair.main(['--corpus', str(self.root / 'private-body-path'),
                                  '--out', str(self.root / 'plan')])
        self.assertEqual(status, 2)
        self.assertNotIn('private-body-path', error.getvalue())

    def test_isolated_cli_can_load_tools_without_site_packages(self):
        result = subprocess.run([sys.executable, '-I', '-B', str(Path(repair.__file__)), '--help'],
                                text=True, capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--corpus', result.stdout)
        self.assertIn('--execute', result.stdout)

    def test_raw_database_error_is_saved_only_to_private_file(self):
        out = p.new_directory(self.root / 'plan')
        result = SimpleNamespace(returncode=1, stderr='synthetic private SQL context', stdout='')
        with patch.object(repair.subprocess, 'run', return_value=result) as run:
            with self.assertRaisesRegex(ValueError, 'PRIVATE_ERROR_SAVED'):
                repair.local_executor(out)('synthetic SQL')
        self.assertEqual(run.call_args.args[0], p.PSQL)
        error = out / 'database-error.log'
        self.assertEqual(error.stat().st_mode & 0o777, 0o600)
        self.assertEqual(error.read_text(), result.stderr)


@unittest.skipUnless(INTEGRATION, 'Use --integration for the owned disposable PG16')
class OwnedPostgresRepair(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import test_services
        cls.services = test_services
        state = test_services.load_state()
        if not state['postgres'].startswith('youtopia-test-pg-'):
            raise AssertionError('SYNTHETIC_TEST_CONTAINER_REQUIRED')
        cls.admin = test_services.DOCKER + ['exec', '-i', state['postgres'], 'psql', '-X',
                    '-qAt', '-w', '-U', 'postgres', '-d', 'postgres', '-v', 'ON_ERROR_STOP=1']
        cls.database = 'youtopia_repair_test_' + uuid.uuid4().hex[:12]
        test_services.run(cls.admin, input='CREATE DATABASE ' + cls.database + ';')
        cls.addClassCleanup(test_services.run, cls.admin, input='DROP DATABASE ' + cls.database + ';')
        cls.argv = list(cls.admin)
        cls.argv[cls.argv.index('-d') + 1] = cls.database

    def execute(self, sql):
        result = self.services.run(self.argv, input=sql, timeout=60, check=False)
        if result.returncode:
            raise ValueError('SYNTHETIC_REPAIR_SQL_FAILED ' + result.stderr[:1500])
        return result.stdout

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.execute('DROP SCHEMA IF EXISTS youtopia_review CASCADE;')
        self.execute(p.schema_sql())
        self.corpus = make_corpus(self.root)
        p.ingest_corpus(self.corpus, self.root / 'ingest', True, self.execute)
        self.execute("BEGIN; ALTER TABLE youtopia_review.review_revision DISABLE TRIGGER immutable_revision;"
                     "UPDATE youtopia_review.review_revision SET text=replace(text,E'\\r\\n',E'\\n');"
                     "ALTER TABLE youtopia_review.review_revision ENABLE TRIGGER immutable_revision; COMMIT;")

    def snapshot(self):
        return json.loads(self.execute("SELECT json_agg(to_jsonb(r) ORDER BY review_id) "
                                       "FROM youtopia_review.review_revision r;"))

    def trigger_state(self):
        return self.execute("SELECT tgenabled FROM pg_trigger WHERE "
                            "tgrelid='youtopia_review.review_revision'::regclass "
                            "AND tgname='immutable_revision';").strip()

    def test_exact_source_bytes_restored_and_other_fields_unchanged(self):
        before = self.snapshot()
        source_before = fingerprint(self.corpus)
        receipt = repair.repair(self.corpus, self.root / 'repair', True, self.execute)
        after = self.snapshot()
        source = {row['reviewId']: row for row in
                  (json.loads(line) for line in (self.corpus / 'reviews.jsonl').read_text().splitlines())}
        for old, current in zip(before, after):
            original = source[current['review_id']]
            self.assertEqual(current['text'].encode(), original['text'].encode())
            self.assertEqual(p.digest(current['text']), current['text_sha256'])
            self.assertEqual({key: value for key, value in old.items() if key != 'text'},
                             {key: value for key, value in current.items() if key != 'text'})
        self.assertEqual(receipt['restoredRows'], 2)
        self.assertEqual(receipt['unchangedRows'], 1)
        self.assertEqual(receipt['immutableTriggerBefore'], 'O')
        self.assertEqual(receipt['immutableTriggerAfter'], 'O')
        self.assertEqual(self.trigger_state(), 'O')
        self.assertEqual(fingerprint(self.corpus), source_before)
        again = repair.repair(self.corpus, self.root / 'again', True, self.execute)
        self.assertEqual(again['restoredRows'], 0)
        with self.assertRaisesRegex(ValueError, 'IMMUTABLE_REVIEW_HISTORY'):
            self.execute("UPDATE youtopia_review.review_revision SET text='unapproved';")

    def corrupt(self, statement):
        self.execute('BEGIN; ALTER TABLE youtopia_review.review_revision DISABLE TRIGGER immutable_revision;'
                     + statement + '; ALTER TABLE youtopia_review.review_revision '
                     'ENABLE TRIGGER immutable_revision; COMMIT;')

    def assert_rejected(self, error):
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, error):
            repair.repair(self.corpus, self.root / 'repair', True, self.execute)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.trigger_state(), 'O')

    def test_late_unrecognized_text_mismatch_rejects_all(self):
        self.corrupt("UPDATE youtopia_review.review_revision SET text='unrecognized' WHERE review_id='300'")
        self.assert_rejected('REPAIR_UNRECOGNIZED_TEXT_MISMATCH')

    def test_missing_row_rejects_all(self):
        rows = [json.loads(line) for line in (self.corpus / 'reviews.jsonl').read_text().splitlines()]
        rows[-1]['reviewId'] = '999'
        rows[-1]['revisionSha256'] = p.revision_hash(rows[-1])
        self.write_current_rows(rows)
        self.assert_rejected('REPAIR_SOURCE_ROW_MISSING')

    def write_current_rows(self, rows):
        (self.corpus / 'reviews.jsonl').write_text(''.join(p.canonical(row) + '\n' for row in rows))
        manifest = p.read(self.corpus / 'manifest.json')
        file = self.corpus / 'reviews.jsonl'
        manifest['files'][file.name].update(sha256=p.file_hash(file), bytes=file.stat().st_size)
        (self.corpus / 'manifest.json').write_text(p.canonical(manifest) + '\n')
        (self.corpus / 'READY.json').write_text(p.canonical({'schema': p.CORPUS_SCHEMA,
            'manifestSha256': p.file_hash(self.corpus / 'manifest.json')}) + '\n')

    def test_nontext_metadata_mismatch_rejects_all(self):
        self.corrupt("UPDATE youtopia_review.review_revision SET voted_up=false WHERE review_id='300'")
        self.assert_rejected('REPAIR_SOURCE_METADATA_CHANGED')

    def test_later_update_failure_rolls_back_text_and_trigger_state(self):
        self.execute("CREATE FUNCTION youtopia_review.synthetic_fail() RETURNS trigger LANGUAGE plpgsql AS $$ "
                     "BEGIN IF NEW.review_id='300' THEN RAISE EXCEPTION 'SYNTHETIC_LATE_FAILURE'; "
                     "END IF; RETURN NEW; END $$; "
                     "CREATE TRIGGER synthetic_fail BEFORE UPDATE ON youtopia_review.review_revision "
                     "FOR EACH ROW EXECUTE FUNCTION youtopia_review.synthetic_fail();")
        self.assert_rejected('SYNTHETIC_LATE_FAILURE')

    def test_post_update_text_mismatch_aborts_instead_of_claiming_restoration(self):
        self.execute("CREATE FUNCTION youtopia_review.synthetic_normalize() RETURNS trigger LANGUAGE plpgsql AS $$ "
                     "BEGIN NEW.text=replace(NEW.text,E'\\r\\n',E'\\n'); RETURN NEW; END $$; "
                     "CREATE TRIGGER synthetic_normalize BEFORE UPDATE ON youtopia_review.review_revision "
                     "FOR EACH ROW EXECUTE FUNCTION youtopia_review.synthetic_normalize();")
        self.assert_rejected('REPAIR_UNRECOGNIZED_TEXT_MISMATCH')

    def test_disabled_immutable_trigger_is_rejected_without_changing_it(self):
        self.execute('ALTER TABLE youtopia_review.review_revision DISABLE TRIGGER immutable_revision;')
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, 'REPAIR_ENABLED_IMMUTABLE_TRIGGER_REQUIRED'):
            repair.repair(self.corpus, self.root / 'repair', True, self.execute)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.trigger_state(), 'D')


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0]] + [arg for arg in sys.argv[1:] if arg != '--integration'])
