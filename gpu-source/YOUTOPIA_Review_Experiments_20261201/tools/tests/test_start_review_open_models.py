import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1] / 'start_review_open_models.sh'


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.tools = self.root / 'code/tools'; self.tools.mkdir(parents=True)
        self.data = self.root / 'private'; self.data.mkdir()
        self.suite = self.data / 'open-model-validation-20261201'
        (self.suite / 'launch').mkdir(parents=True)
        self.script = self.tools / SOURCE.name
        self.script.write_text(SOURCE.read_text().replace('/data/youtopia-private', str(self.data))
            .replace('/data/youtopia-open-models-venv/bin/python', str(self.root / 'fake-python')))
        (self.tools / 'setup_review_open_models.sh').write_text('exit "${FAIL_SETUP:-0}"\n')
        self.calls = self.root / 'calls.jsonl'
        fake = self.root / 'fake-python'
        fake.write_text('''#!/usr/bin/env python3
import sys, json, os
from pathlib import Path
args=sys.argv[1:]
with open(os.environ['CALLS'], 'a') as f: f.write(json.dumps(args)+'\\n')
if any('prepare_review_open_models.py' in x for x in args): sys.exit(int(os.getenv('FAIL_DOWNLOAD','0')))
if any('compare_review_open_models.py' in x for x in args): sys.exit(0)
stage=args[args.index('--stage')+1]; out=Path(args[args.index('--out')+1])
qwen=any('qwen_validation' in x for x in args)
if stage=='smoke' and qwen and os.getenv('FAIL_QWEN_SMOKE'): sys.exit(2)
if stage=='prepare': out.mkdir()
if stage=='run':
 (out/'run').mkdir()
 (out/'run/READY.json').write_text('{}')
 if qwen and os.getenv('PARTIAL_QWEN_RUN'): sys.exit(2)
''')
        fake.chmod(0o700)
        self.env = dict(os.environ, CALLS=str(self.calls))

    def run_pipeline(self, **env):
        r = subprocess.run(['bash', str(self.script), '_pipeline'], env=dict(self.env, **env),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=15)
        calls = [json.loads(x) for x in self.calls.read_text().splitlines()] if self.calls.exists() else []
        recorded = int((self.suite / 'launch/exit-code').read_text())
        self.assertEqual(r.returncode, recorded, r.stdout)
        return r, calls

    def test_setup_failure_stops_before_any_downloader_or_runner(self):
        r, calls = self.run_pipeline(FAIL_SETUP='7')
        self.assertEqual(r.returncode, 7, r.stdout)
        self.assertEqual(calls, [])

    def test_download_failure_cannot_fall_through_into_inference(self):
        r, calls = self.run_pipeline(FAIL_DOWNLOAD='8')
        self.assertEqual(r.returncode, 8, r.stdout)
        self.assertEqual(len(calls), 1)

    def test_qwen_smoke_failure_allows_other_model_but_no_full_qwen(self):
        r, calls = self.run_pipeline(FAIL_QWEN_SMOKE='1')
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertFalse(any('run_review_qwen_validation.py' in ' '.join(x) and '--stage' in x and x[x.index('--stage')+1]=='run' for x in calls))
        self.assertTrue(any('run_review_steamgauge_validation.py' in ' '.join(x) and '--stage' in x and x[x.index('--stage')+1]=='run' for x in calls))
        self.assertFalse(any('compare_review_open_models.py' in ' '.join(x) for x in calls))

    def test_partial_run_keeps_records_and_compares_but_reports_nonzero(self):
        r, calls = self.run_pipeline(PARTIAL_QWEN_RUN='1')
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertTrue(any('compare_review_open_models.py' in ' '.join(x) for x in calls))

    def test_success_runs_both_and_compares_with_separate_cpu_lock(self):
        r, calls = self.run_pipeline()
        self.assertEqual(r.returncode, 0, r.stdout)
        prep = next(x for x in calls if 'run_review_steamgauge_validation.py' in ' '.join(x) and x[x.index('--stage')+1]=='prepare')
        self.assertEqual(prep[prep.index('--provider')+1], 'CPUExecutionProvider')
        self.assertIn('steamgauge-validation.lock', prep[prep.index('--lock')+1])
        self.assertTrue(any('compare_review_open_models.py' in ' '.join(x) for x in calls))


if __name__ == '__main__': unittest.main()
