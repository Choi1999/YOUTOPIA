import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

FILE = Path(__file__).resolve().parents[1] / 'prepare_review_open_models.py'
spec = importlib.util.spec_from_file_location('open_download', FILE)
d = importlib.util.module_from_spec(spec); spec.loader.exec_module(d)


class Response(io.BytesIO):
    status = 200
    headers = {}


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.payload = b'synthetic public weight bytes'
        self.file = {'name': 'model.onnx', 'size': len(self.payload),
                     'sha256': hashlib.sha256(self.payload).hexdigest(), 'git_blob_sha1': None}
        self.model = {'model_id': 'example/public', 'revision': 'a' * 40, 'files': [self.file]}

    def test_manifest_pins_both_models_and_all_weights(self):
        models = d.load_manifest()
        self.assertEqual(set(models), {'qwen', 'steamgauge'})
        self.assertEqual(len([x for x in models['qwen']['files'] if x['name'].endswith('.safetensors')]), 3)
        self.assertTrue(all(x['sha256'] for x in models['qwen']['files'] if x['name'].endswith('.safetensors')))
        self.assertGreater(sum(x['size'] for x in models['qwen']['files']), 8_000_000_000)

    def test_download_atomic_then_valid_cache(self):
        calls = []
        def opener(request, **kwargs):
            calls.append(request.full_url)
            return Response(self.payload)
        result = d.download_file(self.root, self.model, self.file, opener)
        self.assertEqual(result, ('model.onnx', self.file['sha256']))
        self.assertFalse((self.root / 'model.onnx.part').exists())
        self.assertIn('/resolve/' + 'a' * 40 + '/', calls[0])
        d.download_file(self.root, self.model, self.file, lambda *a, **kw: self.fail('must reuse cache'))

    def test_bad_digest_never_promoted(self):
        with self.assertRaisesRegex(ValueError, 'DIGEST'):
            d.download_file(self.root, self.model, self.file, lambda *a, **kw: Response(b'x' * len(self.payload)))
        self.assertFalse((self.root / 'model.onnx').exists())

    def test_oversized_download_never_promoted(self):
        with self.assertRaisesRegex(ValueError, 'EXCEEDS'):
            d.download_file(self.root, self.model, self.file, lambda *a, **kw: Response(self.payload + b'x'))
        self.assertFalse((self.root / 'model.onnx').exists())

    def test_resume_range_validated(self):
        (self.root / 'model.onnx.part').write_bytes(self.payload[:5])
        def opener(request, **kwargs):
            self.assertEqual(request.headers['Range'], 'bytes=5-')
            response = Response(self.payload[5:]); response.status = 206
            response.headers = {'Content-Range': 'bytes 5-%d/%d' % (len(self.payload) - 1, len(self.payload))}
            return response
        d.download_file(self.root, self.model, self.file, opener)
        self.assertEqual((self.root / 'model.onnx').read_bytes(), self.payload)

    def test_range_ignored_restarts_instead_of_appending(self):
        (self.root / 'model.onnx.part').write_bytes(self.payload[:5])
        d.download_file(self.root, self.model, self.file, lambda *a, **kw: Response(self.payload))
        self.assertEqual((self.root / 'model.onnx').read_bytes(), self.payload)

    def test_git_blob_pin_and_receipt_change(self):
        p = self.root / 'model.onnx'; p.write_bytes(self.payload)
        spec = dict(self.file, sha256=None, git_blob_sha1=d.hashes(p)[1])
        self.assertEqual(d.verify_file(p, spec), self.file['sha256'])
        ready = {'schema': 'review-open-model-cache-v1', 'model_id': self.model['model_id'],
                 'revision': self.model['revision'], 'files': {'model.onnx': self.file['sha256']}}
        (self.root / 'READY.json').write_text(json.dumps(ready))
        d.cache(self.root, self.model)
        ready['revision'] = 'b' * 40
        (self.root / 'READY.json').write_text(json.dumps(ready))
        with self.assertRaisesRegex(ValueError, 'RECEIPT_CHANGED'):
            d.cache(self.root, self.model)

    def test_symlink_file_rejected(self):
        target = self.root / 'outside'; target.write_bytes(self.payload)
        link = self.root / 'model.onnx'; link.symlink_to(target)
        with self.assertRaisesRegex(ValueError, 'TYPE'):
            d.verify_file(link, self.file)


if __name__ == '__main__':
    unittest.main()
