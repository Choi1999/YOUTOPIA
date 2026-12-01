import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SOURCE=Path(__file__).resolve().parents[1]/'start_review_open_recovery.sh'


class RecoveryPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.tools=self.root/'tools';self.tools.mkdir()
        self.data=self.root/'private';self.data.mkdir()
        self.suite=self.data/'open-model-recovery-20261201';(self.suite/'launch').mkdir(parents=True)
        self.script=self.tools/SOURCE.name
        self.script.write_text(SOURCE.read_text().replace('/data/youtopia-private',str(self.data))
            .replace('/data/youtopia-open-models-venv/bin/python',str(self.root/'fake-python')))
        self.calls=self.root/'calls'
        self.env=dict(os.environ,CALLS=str(self.calls))
        fake=self.root/'fake-python'
        fake.write_text('''#!/usr/bin/env python3
import sys,json,os
from pathlib import Path
args=sys.argv[1:]
with open(os.environ['CALLS'],'a') as f:f.write(json.dumps(args)+'\\n')
if '--stage' not in args:
 sys.exit(int(os.getenv('FAIL_PREFLIGHT','0')) if '-' in args else 0)
stage=args[args.index('--stage')+1]
qwen=any('recover_review_qwen_baseline' in x for x in args)
if qwen:
 if stage=='diagnose':sys.exit(int(os.getenv('FAIL_DIAGNOSE','0')))
 root=Path(args[args.index('--run')+1]);(root/'run').mkdir(parents=True)
 (root/'run/READY.json').write_text('{}')
 sys.exit(int(os.getenv('PARTIAL_QWEN','0')))
else:
 if stage=='smoke' and os.getenv('FAIL_STEAM_SMOKE'):sys.exit(3)
''');fake.chmod(0o700)

    def execute(self,**env):
        result=subprocess.run(['bash',str(self.script),'_run'],env=dict(self.env,**env),
                              text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=15)
        calls=[json.loads(x) for x in self.calls.read_text().splitlines()] if self.calls.exists() else []
        self.assertEqual(result.returncode,int((self.suite/'launch/exit-code').read_text()),result.stdout)
        return result,calls

    def test_format_failures_are_recorded_without_blocking_independent_training(self):
        result,calls=self.execute(PARTIAL_QWEN='2')
        self.assertEqual(result.returncode,2,result.stdout)
        sg=[x[x.index('--stage')+1] for x in calls if any('steamgauge_head' in p for p in x)]
        q=[x[x.index('--stage')+1] for x in calls if any('recover_review_qwen_baseline' in p for p in x)]
        self.assertEqual(sg,['prepare','check','smoke','train','evaluate'])
        self.assertEqual(q,['diagnose','run'])
        self.assertTrue(any(any('compare_review_open_models.py' in p for p in x) for x in calls))

    def test_actual_diagnostic_failure_prevents_full_qwen_but_sg_completes(self):
        result,calls=self.execute(FAIL_DIAGNOSE='4')
        self.assertEqual(result.returncode,2,result.stdout)
        self.assertFalse(any('--stage' in x and x[x.index('--stage')+1]=='run' for x in calls))
        self.assertTrue(any('--stage' in x and x[x.index('--stage')+1]=='evaluate' for x in calls))

    def test_failed_sg_smoke_never_trains_but_qwen_benchmark_continues(self):
        result,calls=self.execute(FAIL_STEAM_SMOKE='1')
        self.assertEqual(result.returncode,2,result.stdout)
        self.assertFalse(any('--stage' in x and x[x.index('--stage')+1]=='train' for x in calls))
        self.assertTrue(any('--stage' in x and x[x.index('--stage')+1]=='run' for x in calls))

    def test_missing_headers_or_changed_sources_stop_before_any_gpu_or_training(self):
        result,calls=self.execute(FAIL_PREFLIGHT='7')
        self.assertEqual(result.returncode,7,result.stdout)
        self.assertFalse(any('--stage' in x for x in calls))


if __name__=='__main__':unittest.main()
