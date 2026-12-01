import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SOURCE=Path(__file__).resolve().parents[1]/'start_review_open_training.sh'


class TrainingPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.tools=self.root/'tools';self.tools.mkdir()
        self.data=self.root/'private';self.data.mkdir()
        self.suite=self.data/'open-model-training-20261201'
        self.suite.mkdir();(self.suite/'smoke').mkdir();(self.suite/'train').mkdir()
        self.script=self.tools/SOURCE.name
        self.script.write_text(SOURCE.read_text().replace('/data/youtopia-private',str(self.data))
            .replace('/data/youtopia-open-models-venv',str(self.root/'inference'))
            .replace('/data/youtopia-open-training-venv',str(self.root/'training')))
        self.calls=self.root/'calls'
        self.env=dict(os.environ,CALLS=str(self.calls),TRAIN_ENV=str(self.root/'training'))
        for name in ['inference','training']:
            binary=self.root/name/'bin/python';binary.parent.mkdir(parents=True)
            binary.write_text('''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args=sys.argv[1:]
with open(os.environ['CALLS'],'a') as f:f.write(json.dumps({'python':sys.argv[0],'args':args})+'\\n')
if any('compare_review_trained_open_models' in x for x in args):sys.exit(0)
stage=args[args.index('--stage')+1];out=Path(args[args.index('--out')+1])
is_qwen=any('qwen_lora' in x for x in args)
if stage=='prepare':out.mkdir()
if stage=='train' and not is_qwen and os.getenv('FAIL_STEAM_TRAIN'):sys.exit(3)
if stage in ('smoke','evaluate'):
 dest=out/('smoke' if stage=='smoke' else 'evaluation');dest.mkdir()
 (dest/'READY.json').write_text('{}')
''')
            binary.chmod(0o700)
        (self.root/'training/runtime.env').write_text('export BNB_CUDA_VERSION=130\n')
        (self.tools/'setup_review_open_training.sh').write_text('exit "${FAIL_SETUP:-0}"\n')

    def baselines(self):
        for name in ['run-qwen3-4b-validation-20261201','run-steamgauge-validation-20261201']:
            dest=self.data/name/'run';dest.mkdir(parents=True);(dest/'READY.json').write_text('{}')

    def smoke_outputs(self):
        for name in ['run-qwen3-4b-lora-human-20261201','run-steamgauge-head-human-20261201']:
            dest=self.data/name/'smoke';dest.mkdir(parents=True);(dest/'READY.json').write_text('{}')

    def run_stage(self, stage, **env):
        r=subprocess.run(['bash',str(self.script),'_'+stage],env=dict(self.env,**env),
            text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=15)
        calls=[json.loads(x) for x in self.calls.read_text().splitlines()] if self.calls.exists() else []
        self.assertEqual(r.returncode,int((self.suite/stage/'exit-code').read_text()),r.stdout)
        return r,calls

    def test_no_training_preparation_without_sealed_baselines(self):
        r,calls=self.run_stage('smoke')
        self.assertNotEqual(r.returncode,0);self.assertEqual(calls,[])

    def test_smoke_does_not_start_training_and_uses_separate_runtime(self):
        self.baselines();r,calls=self.run_stage('smoke')
        self.assertEqual(r.returncode,0,r.stdout)
        stages=[x['args'][x['args'].index('--stage')+1] for x in calls]
        self.assertNotIn('train',stages);self.assertNotIn('evaluate',stages)
        q=next(x for x in calls if 'qwen_lora' in ' '.join(x['args']) and 'smoke' in x['args'])
        sg=next(x for x in calls if 'steamgauge_head' in ' '.join(x['args']) and 'smoke' in x['args'])
        self.assertIn('/training/',q['python']);self.assertIn('/inference/',sg['python'])

    def test_runtime_install_failure_preserves_completed_cpu_smoke(self):
        self.baselines();r,calls=self.run_stage('smoke',FAIL_SETUP='7')
        self.assertEqual(r.returncode,2,r.stdout)
        self.assertTrue((self.data/'run-steamgauge-head-human-20261201/smoke/READY.json').exists())
        self.assertFalse(any('qwen_lora' in ' '.join(x['args']) and 'smoke' in x['args'] for x in calls))

    def test_train_requires_smoke_before_any_optimizer_command(self):
        self.baselines();r,calls=self.run_stage('train')
        self.assertNotEqual(r.returncode,0);self.assertEqual(calls,[])

    def test_both_train_then_evaluate_and_compare(self):
        self.baselines();self.smoke_outputs();r,calls=self.run_stage('train')
        self.assertEqual(r.returncode,0,r.stdout)
        for name in ['qwen_lora','steamgauge_head']:
            selected=[x for x in calls if name in ' '.join(x['args'])]
            self.assertEqual([x['args'][x['args'].index('--stage')+1] for x in selected],['train','evaluate'])
        self.assertTrue(any('compare_review_trained_open_models' in ' '.join(x['args']) for x in calls))

    def test_one_training_failure_does_not_evaluate_bad_weights_or_stop_other_model(self):
        self.baselines();self.smoke_outputs();r,calls=self.run_stage('train',FAIL_STEAM_TRAIN='1')
        self.assertEqual(r.returncode,2,r.stdout)
        self.assertFalse(any('steamgauge_head' in ' '.join(x['args']) and 'evaluate' in x['args'] for x in calls))
        self.assertTrue(any('qwen_lora' in ' '.join(x['args']) and 'evaluate' in x['args'] for x in calls))
        self.assertFalse(any('compare_review_trained_open_models' in ' '.join(x['args']) for x in calls))


if __name__=='__main__':unittest.main()
