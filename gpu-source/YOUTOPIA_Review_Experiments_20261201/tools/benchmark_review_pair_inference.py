"""Measure a saved pair classifier on validation only, after training releases its lock.

No API calls, training, price assumptions or gold-test/inventory reads. Bodies are
tokenized afresh in each request batch; only fixed description tokens are reused.
"""
import argparse
import fcntl
import hashlib
import importlib.util
import math
import os
from pathlib import Path
import platform
import resource
import sys
import time

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('inference_probe_inputs', HERE / 'diagnose_review_validation.py')
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)
SCHEMA = 'review-pair-inference-benchmark-v1'
PINNED_DATASET = '9e5e095d138dd63f9c1efbe8b6a9b6b6bcfe3c382cdf730b8612f2d5a0d4a52c'
FORBIDDEN = {'test.jsonl', 'source-inventory.jsonl', 'reviews_001_1000.jsonl'}


def checksum(path):
    path = Path(path)
    if path.name in FORBIDDEN or path.is_symlink() or not path.is_file():
        raise ValueError('REGULAR_NON_TEST_INPUT_REQUIRED')
    result = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def write(path, value):
    Path(path).write_text(d.canonical(value) + '\n', encoding='utf-8')


def artifact(root):
    root = Path(root).resolve(); ready = d.read(root / 'READY.json')
    names = {str(p.relative_to(root)) for p in root.rglob('*') if p.is_file() and p.name != 'READY.json'}
    if not names or names != set(ready.get('files', {})):
        raise ValueError('MODEL_ARTIFACT_FILE_SET_CHANGED')
    for name, expected in ready['files'].items():
        relative = Path(name); path = root / relative
        if (relative.is_absolute() or '..' in relative.parts or not path.resolve().is_relative_to(root)
                or any((root / p).is_symlink() for p in relative.parents) or checksum(path) != expected):
            raise ValueError('MODEL_ARTIFACT_CHECKSUM_CHANGED')
    return ready


def runtime(code):
    os.environ['HF_HUB_OFFLINE'] = '1'; os.environ['TRANSFORMERS_OFFLINE'] = '1'
    os.environ.setdefault('CUBLAS_WORKSPACE_CONFIG', ':4096:8')
    code = Path(code).resolve(); sys.path.insert(0, str(code))
    from ml.reviews import common
    if not Path(common.__file__).resolve().is_relative_to(code):
        raise ValueError('WRONG_CORE_CODE_IMPORTED')
    spec = importlib.util.spec_from_file_location('inference_probe_pair', HERE / 'review_label_pair_model.py')
    pair = importlib.util.module_from_spec(spec); spec.loader.exec_module(pair)
    return common, pair


def _sync(device):
    if device == 'cuda':
        import torch
        torch.cuda.synchronize()


def benchmark(code, reference_run, model, destination, training_lock, device='cpu', threads=1,
              batch_size=4, leaf_chunk_size=1, pair_batch_size=2):
    if device not in ('cpu', 'cuda') or any(type(v) is not int or v < 1
            for v in (threads, batch_size, leaf_chunk_size, pair_batch_size)):
        raise ValueError('INVALID_INFERENCE_SETTINGS')
    code, reference, model, target, lock_path = map(lambda p: Path(p).resolve(),
        (code, reference_run, model, destination, training_lock))
    sources = (code, reference, model, HERE.parent)
    if (target.exists() or any(target.is_relative_to(p) or p.is_relative_to(target) for p in sources)
            or any(lock_path.is_relative_to(p) for p in sources) or lock_path == target):
        raise ValueError('NEW_PRIVATE_OUTPUT_AND_EXTERNAL_LOCK_REQUIRED')
    # The same lock as training, including CPU measurements: timings collected
    # alongside training are not a clean service benchmark.
    with lock_path.open('a+') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('TRAINING_ACTIVE_BENCHMARK_NOT_STARTED') from None
        dataset, metadata, rows = d.dataset_inputs(reference)
        identities = {'dataset_sha256': checksum(dataset / 'READY.json'),
                      'validation_sha256': checksum(dataset / 'validation.jsonl'),
                      'model_ready_sha256': checksum(model / 'READY.json')}
        if not metadata.get('synthetic') and identities['dataset_sha256'] != PINNED_DATASET:
            raise ValueError('PINNED_FROZEN_R3_DATASET_REQUIRED')
        started = time.perf_counter(); artifact(model)
        verify_seconds = time.perf_counter() - started
        report = d.read(model / 'report.json'); labels = metadata['labels']
        if (report.get('schema') not in ('review-label-description-pair-model-v1', 'review-silver-pair-model-v2')
                or report.get('dataset') != metadata or report.get('dataset_sha256') != identities['dataset_sha256']
                or report.get('test_used_for_selection') is not False or report.get('final_test_opened') is not False):
            raise ValueError('SAVED_PAIR_MODEL_DATASET_LINEAGE_CHANGED')
        saved_predictions = d.rows(model / 'validation_predictions.jsonl')
        if len(saved_predictions) != len(rows['validation']):
            raise ValueError('SAVED_VALIDATION_PREDICTION_COUNT_CHANGED')
        for current, saved in zip(rows['validation'], saved_predictions):
            if (any(saved.get(k) != current[k] for k in ('key', 'text_sha256'))
                    or saved.get('split') != 'validation' or set(saved.get('gold', [])) != set(current['labels'])):
                raise ValueError('SAVED_VALIDATION_ALIGNMENT_CHANGED')
            d._labels(saved.get('predicted'), set(labels))
        d._check_saved_metrics(report['validation'], d.metrics([set(r['labels']) for r in rows['validation']],
            [set(r['predicted']) for r in saved_predictions], labels))
        descriptions = d.read(model / 'descriptions.json'); constants = report.get('constants')
        threshold = report.get('threshold')
        if (not isinstance(constants, list) or len(constants) != len(labels)
                or any(v not in (None, 0, 1) for v in constants)
                or type(threshold) not in (int, float) or not math.isfinite(threshold) or not 0 < threshold < 1):
            raise ValueError('SAVED_MODEL_OUTPUT_POLICY_REQUIRED')
        settings = report['settings']; max_tokens = settings['max_tokens']; overlap = settings['overlap']
        target.mkdir(parents=True, mode=0o700)
        write(target / 'CLAIM.json', {'schema': SCHEMA, **identities, 'device': device})
        try:
            started = time.perf_counter(); common, pair = runtime(code)
            import numpy as np
            import torch
            from safetensors.torch import load_file
            from transformers import AutoTokenizer
            torch.set_num_threads(threads)
            if device == 'cuda' and not torch.cuda.is_available():
                raise ValueError('CUDA_UNAVAILABLE')
            tokenizer = AutoTokenizer.from_pretrained(model / 'tokenizer', local_files_only=True, trust_remote_code=False)
            network = pair.PairClassifier(model / 'encoder_config', pretrained=False)
            state = load_file(str(model / 'model.safetensors'), device='cpu')
            if any(not torch.isfinite(v).all().item() for v in state.values()):
                raise ValueError('NONFINITE_SAVED_MODEL_TENSOR')
            network.load_state_dict(state, strict=True); del state
            network.to(device); network.eval(); _sync(device)
            load_seconds = time.perf_counter() - started
            started = time.perf_counter()
            description_ids = tokenizer([v['text'] for v in descriptions], add_special_tokens=False,
                                         truncation=False, verbose=False)['input_ids']
            description_tokenization_seconds = time.perf_counter() - started
            options = dict(max_tokens=max_tokens, overlap=overlap, device=device,
                           leaf_chunk_size=leaf_chunk_size, pair_batch_size=pair_batch_size,
                           constants=constants, description_ids=description_ids)
            warmup = [r['text'] for r in rows['train'][:batch_size]]
            _sync(device); started = time.perf_counter()
            pair.score(network, tokenizer, warmup, descriptions, labels, batch_size=batch_size, **options)
            _sync(device); warmup_seconds = time.perf_counter() - started
            if device == 'cuda':
                torch.cuda.reset_peak_memory_stats()
            values = []; timings = []; tokenization_seconds = 0.
            _sync(device); measured_started = time.perf_counter()
            for start in range(0, len(rows['validation']), batch_size):
                texts = [r['text'] for r in rows['validation'][start:start + batch_size]]
                _sync(device); batch_started = time.perf_counter(); token_started = time.perf_counter()
                bodies = tokenizer(texts, add_special_tokens=False, truncation=False, verbose=False)['input_ids']
                tokenization_seconds += time.perf_counter() - token_started
                values.append(pair.score(network, tokenizer, texts, descriptions, labels,
                              batch_size=batch_size, body_ids=bodies, **options))
                _sync(device); timings.append({'reviews': len(texts), 'seconds': time.perf_counter() - batch_started})
            measured_seconds = time.perf_counter() - measured_started
            scores = np.concatenate(values)
            cached = np.load(model / 'validation_scores.npz', allow_pickle=False)
            if cached['labels'].tolist() != labels or cached['scores'].shape != scores.shape:
                raise ValueError('SAVED_SCORE_LABEL_ORDER_OR_SHAPE_CHANGED')
            delta = float(np.abs(cached['scores'] - scores).max())
            close = bool(np.allclose(cached['scores'], scores, rtol=1e-4, atol=1e-5))
            if not close:
                raise ValueError('RELOADED_CHECKPOINT_SCORES_DO_NOT_MATCH')
            selected = (scores >= threshold)
            gold = [set(r['labels']) for r in rows['validation']]
            predictions = [{s for s, v in zip(labels, row) if v} for row in selected]
            metrics = d.metrics(gold, predictions, labels)
            validation_count = len(rows['validation'])
            result = {'schema': SCHEMA, 'status': 'MEASURED', **identities,
                'model_schema': report['schema'], 'code_file_sha256': checksum(__file__),
                'pair_module_sha256': checksum(HERE / 'review_label_pair_model.py'),
                'device': device, 'torch': torch.__version__, 'threads': torch.get_num_threads(),
                'cpu_count': os.cpu_count(), 'platform': platform.platform(), 'reviews': validation_count,
                'settings': {'batch_size': batch_size, 'leaf_chunk_size': leaf_chunk_size,
                             'pair_batch_size': pair_batch_size, 'max_tokens': max_tokens, 'overlap': overlap},
                'model_integrity_verification_seconds': verify_seconds, 'model_load_seconds': load_seconds,
                'fixed_description_tokenization_seconds': description_tokenization_seconds,
                'train_only_warmup_seconds': warmup_seconds,
                'validation_wall_seconds': measured_seconds, 'body_tokenization_seconds': tokenization_seconds,
                'reviews_per_second': validation_count / measured_seconds,
                'average_seconds_per_review_amortized': measured_seconds / validation_count,
                'batch_timings': timings, 'process_peak_rss_bytes': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == 'darwin' else 1024),
                'peak_allocated_gpu_bytes': torch.cuda.max_memory_allocated() if device == 'cuda' else None,
                'validation_scores_match_saved': close, 'score_max_abs_difference': delta,
                'decision_difference_reviews': sum(a != b for a, b in zip(predictions,
                    [set(r['predicted']) for r in saved_predictions])),
                'validation': metrics, 'actual_cost': None, 'local_unit_cost': None,
                'training_performed': False, 'final_test_opened': False, 'api_requests': 0,
                'synthetic': metadata['synthetic'],
                'timing_scope': 'one post-warmup pass; body tokenization fresh per batch, fixed descriptions cached; excludes load/hash/warmup',
                'limits': ['sampled validation workload, not a production capacity guarantee',
                          'amortized batch seconds/review is not single-request latency',
                          'process peak RSS includes Python/libraries and earlier allocations',
                          'CPU measurements describe this host, not a different service server; CPU mode does not change GPU-instance billing',
                          'selected saved threshold/constants only; no threshold tuning',
                          'measured throughput alone does not establish server cost or savings']}
            write(target / 'report.json', result)
            common.seal(target, {'schema': SCHEMA, 'model_ready_sha256': identities['model_ready_sha256']})
            return result
        except Exception as exc:
            write(target / 'FAILED.json', {'status': 'FAILED', 'error': type(exc).__name__, 'message': str(exc)})
            raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--code', default='/data/youtopia-code/YOUTOPIA_Review_Auxiliary_20261129')
    parser.add_argument('--reference-run', default=d.DEFAULT_REFERENCE)
    parser.add_argument('--model', required=True); parser.add_argument('--out', required=True)
    parser.add_argument('--training-lock', default='/data/youtopia-private/review-training.lock')
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    for name, default in [('threads', 1), ('batch-size', 4), ('leaf-chunk-size', 1), ('pair-batch-size', 2)]:
        parser.add_argument('--' + name, type=int, default=default)
    args = parser.parse_args(argv)
    result = benchmark(args.code, args.reference_run, args.model, args.out, args.training_lock,
                       args.device, args.threads, args.batch_size, args.leaf_chunk_size, args.pair_batch_size)
    print(d.canonical({k: result[k] for k in ('schema', 'status', 'device', 'reviews', 'validation_wall_seconds',
          'reviews_per_second', 'process_peak_rss_bytes', 'validation_scores_match_saved', 'final_test_opened')}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
