"""Actual temporary venv/install tests using local synthetic wheels; no GPU/network."""
import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

SCRIPT = Path(__file__).resolve().parents[1]/'setup_review_open_training.sh'


def package(name, version, requires=(), kernel=False):
    info = name+'-'+version+'.dist-info'
    files = {name+'/__init__.py':('__version__ = '+repr(version)+'\n').encode(),
        info+'/METADATA':('Metadata-Version: 2.1\nName: '+name+'\nVersion: '+version+'\n'
            +''.join('Requires-Dist: '+x+'\n' for x in requires)+'\n').encode(),
        info+'/WHEEL':b'Wheel-Version: 1.0\nGenerator: synthetic-test\nRoot-Is-Purelib: true\nTag: py3-none-any\n'}
    if kernel:
        files[name+'/libbitsandbytes_cuda130.so'] = b'synthetic-kernel-file-never-loaded'
    record = io.StringIO(); writer = csv.writer(record, lineterminator='\n')
    for key, payload in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(payload).digest()).rstrip(b'=').decode()
        writer.writerow((key,'sha256='+digest,len(payload)))
    writer.writerow((info+'/RECORD','','')); files[info+'/RECORD'] = record.getvalue().encode()
    return files


def tree_hash(root):
    return {str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file() and not p.is_symlink()}


class TrainingRuntimeSetupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.old, self.new, self.inference = [self.root/x for x in ('old','new-training','inference')]
        subprocess.run([sys.executable,'-I','-m','venv',str(self.old)], check=True, capture_output=True)
        self.python = self.old/'bin/python'
        self.site = Path(subprocess.check_output([self.python,'-I','-c',
            'import sysconfig;print(sysconfig.get_paths()["purelib"])'],text=True).strip())
        for name,version in {'numpy':'2.3.5','torch':'2.15.0+cu132','transformers':'4.57.6',
                             'packaging':'26.4','pyyaml':'6.0.4','safetensors':'0.7.0',
                             'huggingface_hub':'0.36.2','tqdm':'4.70.1'}.items():
            for member,payload in package(name,version).items():
                p=self.site/member; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(payload)
        self.wheels=self.root/'wheels';self.wheels.mkdir()
        requirements={'peft':('numpy>=1.17','packaging>=20.0','psutil','pyyaml','torch>=1.13.0',
                              'transformers','tqdm','accelerate>=0.21.0','safetensors','huggingface_hub>=0.25.0'),
                      'accelerate':('numpy>=1.17','packaging>=20.0','psutil','pyyaml','torch>=2.0.0',
                                    'huggingface_hub>=0.21.0','safetensors>=0.4.3'),
                      'bitsandbytes':('torch>=2.3,<3','numpy>=1.17','packaging>=20.9')}
        for name,version in {'peft':'0.17.1','accelerate':'1.11.0','bitsandbytes':'0.48.2','psutil':'7.1.3'}.items():
            with zipfile.ZipFile(self.wheels/(name+'-'+version+'-py3-none-any.whl'),'w') as z:
                for member,payload in package(name,version,requirements.get(name,()),name=='bitsandbytes').items():
                    z.writestr(member,payload)
        self.inference.mkdir();(self.inference/'immutable-state').write_bytes(b'existing inference environment')
        self.before=tree_hash(self.old);self.inference_before=tree_hash(self.inference)

    def run_setup(self):
        env=dict(os.environ,YOUTOPIA_OLD_VENV=str(self.old),YOUTOPIA_OPEN_TRAINING_VENV=str(self.new),
                 YOUTOPIA_OPEN_TRAINING_WHEELHOUSE=str(self.wheels),PIP_TARGET=str(self.old/'forbidden'))
        return subprocess.run(['bash',str(SCRIPT)],env=env,text=True,capture_output=True,timeout=40)

    def unchanged(self):
        self.assertEqual(self.before,tree_hash(self.old))
        self.assertEqual(self.inference_before,tree_hash(self.inference))
        self.assertFalse((self.old/'forbidden').exists())

    def test_new_venv_reuses_original_packages_pins_cuda130_without_loading_kernel(self):
        r=self.run_setup();self.assertEqual(r.returncode,0,r.stderr+'\n'+r.stdout)
        self.unchanged()
        audit=next(self.root.glob('new-training.setup-*'))
        self.assertEqual((audit/'before.json').read_bytes(),(audit/'after-old.json').read_bytes())
        self.assertEqual((audit/'before.json').read_bytes(),(audit/'after-new.json').read_bytes())
        runtime=json.loads((audit/'runtime-import.json').read_text())
        self.assertEqual(runtime['bnb_cuda_version'],'130')
        self.assertFalse(runtime['gpu_4bit_runtime_probed'])
        self.assertTrue(runtime['requires_actual_cuda_smoke'])
        self.assertFalse(runtime['cuda_operation_executed'])
        self.assertEqual((self.new/'runtime.env').read_text(),'export BNB_CUDA_VERSION=130\n')
        ready=json.loads((audit/'READY.json').read_text())
        for name,expected in ready['files'].items():
            self.assertEqual(hashlib.sha256((audit/name).read_bytes()).hexdigest(),expected)
        paths=json.loads(subprocess.check_output([self.new/'bin/python','-I','-B','-c',
            'import numpy,torch,transformers,peft,json;print(json.dumps({m.__name__:m.__file__ for m in (numpy,torch,transformers,peft)}))'],text=True))
        for name in ('numpy','torch','transformers'):
            self.assertTrue(Path(paths[name]).is_relative_to(self.old))
        self.assertTrue(Path(paths['peft']).is_relative_to(self.new))
        self.assertEqual(self.new.stat().st_mode&0o777,0o700)
        r=self.run_setup();self.assertNotEqual(r.returncode,0)
        self.assertIn('NEW_SEPARATE_PY312_TRAINING_VENV_REQUIRED',r.stderr)
        self.unchanged()

    def test_wrong_original_version_stops_before_creating_new_venv(self):
        (self.site/'torch/__init__.py').write_text('__version__="unexpected"\n')
        r=self.run_setup();self.assertNotEqual(r.returncode,0)
        self.assertIn('UNCHANGED_ORIGINAL_PACKAGES_REQUIRED:torch',r.stderr)
        self.assertFalse(self.new.exists())

    def test_missing_wheel_cannot_change_original_environments_or_claim_ready(self):
        (self.wheels/'bitsandbytes-0.48.2-py3-none-any.whl').unlink()
        r=self.run_setup();self.assertNotEqual(r.returncode,0)
        self.unchanged()
        audit=next(self.root.glob('new-training.setup-*'))
        self.assertTrue((audit/'before.json').exists())
        self.assertTrue((audit/'install.log').exists())
        self.assertFalse((audit/'READY.json').exists())

    def test_missing_cuda130_kernel_is_not_silently_accepted(self):
        with zipfile.ZipFile(self.wheels/'bitsandbytes-0.48.2-py3-none-any.whl','w') as z:
            for member,payload in package('bitsandbytes','0.48.2').items():z.writestr(member,payload)
        r=self.run_setup();self.assertNotEqual(r.returncode,0)
        self.assertIn('PINNED_CUDA130_BITSANDBYTES_KERNEL_REQUIRED',r.stderr)
        self.unchanged()
        audit=next(self.root.glob('new-training.setup-*'));self.assertFalse((audit/'READY.json').exists())


if __name__=='__main__':unittest.main()
