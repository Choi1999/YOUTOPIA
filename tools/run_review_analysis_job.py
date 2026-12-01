"""Execute an immutable main-DB review job using an explicitly selected local model."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import sys
import time
import uuid
import zipfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
JOB_SCHEMA = 'youtopia.review-analysis.job.v1'
RESULT_SCHEMA = 'youtopia.review-analysis.results.v1'
MODEL_SCHEMA = 'youtopia.review-model-spec.v1'
LEAF_SCHEMA = 'fd57280d3da50cb5c4c1ea4b8ff1e8308db7f404311696ba58cbd4d9ce3f562c'
PARENT_SCHEMA = '281521a8660207e3829d34ab28e883cf15f6a923f73e5ffc6d80be054697fd25'
TAXONOMY_SHA = '7ee7c580bdec9e851deebcc42399f2c1e56b9967c7bf3b6d9b8bcfd613abea2e'
RUNTIME_PINS = {
    'run_review_steamgauge_validation.py': '6651514ab713e159116c1c1be3768c7d4a4ab91d29bd092b9a1f2c8122b2c406',
    'run_review_steamgauge_head.py': 'f36acf0ce71a941e107c7c13c7143aabb0c9f3bc6321636af4678d31191e5cba',
    'run_review_qwen_validation.py': '2735763404006b8554e95a2c8ba860812f7c3fc7260f4c52f22c01bc98a7862b',
    'run_review_qwen_lora.py': 'e604f9dab19d6731ff88f2962b0de6b48e4ebc75a5fd89eff1c6596c9b54dec6',
    'review_open_training_data.py': '18b85f5287c973a7f3c5adeb9bae5c384a619372e8ecdd168ed7576f44da0f7e',
    'score_review_parent_polarity.py': '4b4d0519d25b71947c70d79c3d95775d676b89d173a4fd1c26e8bf96c8e577b3',
}
FAMILIES = {
    'STEAMGAUGE_NATIVE': ['run_review_steamgauge_validation.py', 'score_review_parent_polarity.py'],
    'STEAMGAUGE_HUMAN_HEAD': ['run_review_steamgauge_head.py', 'run_review_steamgauge_validation.py',
                             'score_review_parent_polarity.py', 'review_open_training_data.py'],
    'QWEN_PUBLIC': ['run_review_qwen_validation.py', 'score_review_parent_polarity.py'],
    'QWEN_QLORA': ['run_review_qwen_lora.py', 'run_review_qwen_validation.py',
                   'score_review_parent_polarity.py', 'review_open_training_data.py'],
}
POLICIES = {'STEAMGAUGE_NATIVE': {'NATIVE_PARENT_UNION_V1'},
            'STEAMGAUGE_HUMAN_HEAD': {'SIGMOID_GLOBAL_THRESHOLD_V1'},
            'QWEN_PUBLIC': {'STRICT_CANONICAL_V1', 'FORMAT_ADAPTER_V1'},
            'QWEN_QLORA': {'STRICT_CANONICAL_V1', 'FORMAT_ADAPTER_V1'}}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode()).hexdigest()


def parse(value):
    def pairs(items):
        result = {}
        for key, item in items:
            if key in result: raise ValueError('DUPLICATE_JSON_FIELD')
            result[key] = item
        return result
    def invalid(value): raise ValueError('NONFINITE_JSON')
    return json.loads(value, object_pairs_hook=pairs, parse_constant=invalid)


def instant(value):
    if not isinstance(value, str) or not value.endswith('Z'): raise ValueError('UTC_TIMESTAMP_REQUIRED')
    try: result = datetime.fromisoformat(value[:-1] + '+00:00')
    except ValueError: raise ValueError('UTC_TIMESTAMP_REQUIRED') from None
    return result


def now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def regular(path, limit=128 * 1024 * 1024):
    path = Path(path).absolute()
    if (path.is_symlink() or any(p.is_symlink() for p in path.parents) or not path.is_file()
            or path.stat().st_size > limit): raise ValueError('REGULAR_BOUNDED_FILE_REQUIRED')
    return path


def file_hash(path):
    h = hashlib.sha256()
    with regular(path, 12 * 1024 ** 3).open('rb') as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b''): h.update(chunk)
    return h.hexdigest()


def read(path): return parse(regular(path).read_text(encoding='utf-8-sig'))


def write(path, value):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        stream.write(canonical(value) + '\n'); stream.flush(); os.fsync(stream.fileno())


def member(root, relative):
    if Path(relative).is_absolute() or '..' in Path(relative).parts: raise ValueError('UNSAFE_ARTIFACT_MEMBER')
    ready = read(Path(root) / 'READY.json'); path = Path(root) / relative
    if file_hash(path) != ready.get('files', {}).get(relative): raise ValueError('SEALED_MODEL_MEMBER_CHANGED')
    return path


def emit(value): print(canonical(value), flush=True)


def verify_runtime(tools, family):
    if family not in FAMILIES: raise ValueError('EXPLICIT_SUPPORTED_MODEL_FAMILY_REQUIRED')
    tools = Path(tools).absolute()
    if any(file_hash(tools / name) != RUNTIME_PINS[name] for name in FAMILIES[family]):
        raise ValueError('PINNED_PUBLIC_RUNTIME_CODE_CHANGED')
    return tools


def module(tools, name):
    spec = importlib.util.spec_from_file_location('analysis_job_' + name.replace('.', '_'), tools / name)
    result = importlib.util.module_from_spec(spec); spec.loader.exec_module(result)
    return result


def labels_and_mapping(tools):
    taxonomy = tools / 'taxonomy.json' if (tools / 'taxonomy.json').is_file() else tools.parent / 'ml/reviews/taxonomy.json'
    if file_hash(taxonomy) != TAXONOMY_SHA: raise ValueError('PINNED_R3_TAXONOMY_REQUIRED')
    value = read(taxonomy)
    leaves = [leaf['leaf_id'] + '::' + polarity for category in value['categories']
              for leaf in category['subaspects'] for polarity in ('긍정', '부정')]
    parents = [category['code'] + '::' + polarity for category in value['categories'] for polarity in ('긍정', '부정')]
    if digest(canonical(leaves)) != LEAF_SCHEMA or digest(canonical(parents)) != PARENT_SCHEMA:
        raise ValueError('REGISTERED_LABEL_ORDER_CHANGED')
    mapping = {label: label.split('.')[0] + '::' + label.split('::')[1] for label in leaves}
    return leaves, parents, mapping


def validate_labels(labels, allowed):
    if (not isinstance(labels, list) or any(type(x) is not str or x not in allowed for x in labels)
            or len(labels) != len(set(labels))): raise ValueError('INVALID_OUTPUT_LABELS')
    return sorted(labels)


def format_adapter(text, allowed):
    """Exact same conservative secondary policy, without importing benchmark data code."""
    try: value = parse(text)
    except (ValueError, TypeError): value = None
    if isinstance(value, dict) and set(value) == {'labels'}:
        return validate_labels(value['labels'], allowed)
    leaves = {x.split('::')[0] for x in allowed}
    if isinstance(value, dict) and value:
        if all(key in leaves and type(item) is str and item in ('긍정', '부정') for key, item in value.items()):
            return validate_labels([key + '::' + item for key, item in value.items()], allowed)
        raise ValueError('FORMAT_ADAPTER_REJECTED')
    text = text.strip()
    if text.startswith('{') and text.endswith('}'):
        try: values = parse('[' + text[1:-1] + ']')
        except (ValueError, TypeError): raise ValueError('FORMAT_ADAPTER_REJECTED') from None
        if isinstance(values, list) and values: return validate_labels(values, allowed)
    raise ValueError('FORMAT_ADAPTER_REJECTED')


def public_sg_cache(native, cache):
    pin = native.MODEL_PINS['Aureliolo/game-review-reader']
    for name, sha in pin['files'].items():
        if file_hash(Path(cache) / name) != sha: raise ValueError('PINNED_STEAMGAUGE_FILES_CHANGED')
    ready = read(Path(cache) / 'READY.json')
    if (ready.get('schema') != 'review-open-model-cache-v1' or ready.get('model_id') != 'Aureliolo/game-review-reader'
            or ready.get('revision') != pin['revision'] or ready.get('files') != pin['files']):
        raise ValueError('PINNED_STEAMGAUGE_CACHE_REQUIRED')
    return {'model_dir': str(Path(cache).absolute()), 'provider': 'CPUExecutionProvider', 'threads': 2,
            'batch_size': 8, 'claim_max_tokens': 48, 'claim_overlap_tokens': 8}


def inspect_model(family, tools, policy, model_run=None, model_cache=None):
    tools = verify_runtime(tools, family)
    if policy not in POLICIES[family]: raise ValueError('EXPLICIT_SUPPORTED_OUTPUT_POLICY_REQUIRED')
    leaves, parents, mapping = labels_and_mapping(tools)
    settings = {'runtimeTools': str(tools), 'outputPolicy': policy,
                'workerSha256': file_hash(Path(__file__)),
                'runtimeCodeSha256': {name: RUNTIME_PINS[name] for name in FAMILIES[family]}}
    runtime = {'family': family, 'tools': tools, 'mapping': mapping, 'leaves': leaves, 'parents': parents}
    threshold = None
    if family == 'STEAMGAUGE_NATIVE':
        if model_cache is None or model_run is not None: raise ValueError('NATIVE_MODEL_CACHE_ONLY_REQUIRED')
        native = module(tools, 'run_review_steamgauge_validation.py')
        config = public_sg_cache(native, model_cache)
        settings.update(modelCache=str(Path(model_cache).absolute()), sourceProfile=native.POLICY_VERSION)
        runtime.update(native=native, native_config=config)
        identity, version, granularity, kind = 'Aureliolo/game-review-reader', file_hash(Path(model_cache) / 'READY.json'), 'PARENT', 'NATIVE_SUBJECT_POLARITY'
    elif family == 'STEAMGAUGE_HUMAN_HEAD':
        if model_run is None or model_cache is not None: raise ValueError('TRAINED_MODEL_RUN_REQUIRED')
        head = module(tools, 'run_review_steamgauge_head.py'); root = Path(model_run).absolute()
        config = read(member(root, 'run.json')); report = read(member(root / 'model', 'report.json'))
        mapping_saved = read(member(root, 'inputs/mapping.json'))
        if (config.get('schema') != head.SCHEMA or config.get('code_identity') != head.code_identity()
                or config.get('condition') != head.CONDITION or config.get('pooling') != head.POOLING
                or config.get('synthetic') is not False or config.get('encoder_frozen') is not True
                or config.get('provider') != 'CPUExecutionProvider' or config.get('threads') != 2
                or config.get('selection_policy') != head.SELECTION or report.get('selection_policy') != head.SELECTION
                or mapping_saved != mapping or report.get('schema') != head.MODEL_SCHEMA
                or report.get('run_sha256') != file_hash(root / 'run.json')
                or report.get('mocked_engine') is not False or report.get('synthetic') is not False
                or report.get('training_executed') is not True or report.get('training', {}).get('train_reviews') != 794
                or report.get('training', {}).get('optimizer_steps', 0) <= 0
                or report.get('training_input_identity') != config.get('training_input_identity')):
            raise ValueError('VERIFIED_HUMAN_STEAMGAUGE_HEAD_REQUIRED')
        native_config = config['native_config']; native_pin = head.n.MODEL_PINS['Aureliolo/game-review-reader']
        if (native_config.get('model') != 'Aureliolo/game-review-reader' or native_config.get('revision') != native_pin['revision']
                or native_config.get('model_files') != native_pin['files'] or native_config.get('provider') != 'CPUExecutionProvider'
                or native_config.get('threads') != 2 or native_config.get('claim_max_tokens') != 48
                or native_config.get('claim_overlap_tokens') != 8):
            raise ValueError('PINNED_NATIVE_FEATURE_PROFILE_REQUIRED')
        for name, sha in head.n.MODEL_PINS['Aureliolo/game-review-reader']['files'].items():
            if file_hash(Path(config['native_config']['model_dir']) / name) != sha:
                raise ValueError('PINNED_STEAMGAUGE_FILES_CHANGED')
        threshold = report.get('threshold')
        if type(threshold) not in (int, float) or not math.isfinite(threshold) or not 0 < threshold < 1:
            raise ValueError('SAVED_GLOBAL_THRESHOLD_REQUIRED')
        archive = member(root / 'model', 'head.npz')
        with zipfile.ZipFile(archive) as source:
            if (sum(x.file_size for x in source.infolist()) > 64 * 1024 * 1024
                    or set(source.namelist()) != {x + '.npy' for x in ('weights', 'bias', 'mean', 'scale', 'exposure_mask')}):
                raise ValueError('BOUNDED_NUMERIC_HEAD_ARCHIVE_REQUIRED')
        import numpy as np
        with np.load(archive, allow_pickle=False) as saved: state = {key: saved[key] for key in saved.files}
        dimension = len(state['mean'])
        shapes = {'weights': (146, dimension), 'bias': (146,), 'mean': (dimension,), 'scale': (dimension,), 'exposure_mask': (146,)}
        if (not dimension or any(state[k].shape != shapes[k] or state[k].dtype.kind not in 'fiu' or not np.isfinite(state[k]).all() for k in shapes)
                or (state['scale'] <= 0).any() or not np.isin(state['exposure_mask'], [0, 1]).all()):
            raise ValueError('FINITE_SAFE_HEAD_ARRAYS_REQUIRED')
        settings.update(modelRun=str(root), sourceProfile=head.POOLING)
        runtime.update(head=head, state=state, native_config=config['native_config'])
        identity, version, granularity, kind = head.CONDITION, file_hash(root / 'model/READY.json'), 'LEAF', 'SIGMOID_MULTILABEL'
    else:
        if model_run is None or model_cache is not None: raise ValueError('VERIFIED_QWEN_MODEL_RUN_REQUIRED')
        qwen = module(tools, 'run_review_qwen_validation.py'); root = Path(model_run).absolute()
        config = read(member(root, 'run.json'))
        prompt = read(member(root, 'inputs/prompt.json')); saved_mapping = read(member(root, 'inputs/parent_mapping.json'))
        if (config.get('model') != {'model_id': qwen.MODEL_ID, 'revision': qwen.MODEL_REVISION}
                or config.get('generation') != qwen.GENERATION or config.get('synthetic') is not False
                or config.get('api_requests') != 0 or config.get('final_test_opened') is not False
                or saved_mapping != mapping or not isinstance(prompt.get('instructions'), str)
                or digest(prompt['instructions']) != config.get('identities', {}).get('instructions_sha256')):
            raise ValueError('VERIFIED_QWEN_PROMPT_AND_PUBLIC_MODEL_REQUIRED')
        cache = qwen.model_manifest(config['model_path'], qwen.MODEL_REVISION)
        adapter_path = None
        if family == 'QWEN_PUBLIC':
            if config.get('schema') != qwen.SCHEMA or config.get('code_identity') != qwen.code_identity() or config.get('condition') != 'qwen3_4b_prompt':
                raise ValueError('VERIFIED_QWEN_PUBLIC_PROFILE_REQUIRED')
            identity, version = qwen.MODEL_ID, cache['cache_ready_sha256']
        else:
            lora = module(tools, 'run_review_qwen_lora.py')
            evaluation = read(member(root / 'evaluation', 'report.json')); training = read(member(root / 'training', 'report.json'))
            if (config.get('schema') != lora.SCHEMA or config.get('code_identity') != lora.code_identity()
                    or config.get('condition') != lora.CONDITION or evaluation.get('schema') != lora.SCHEMA
                    or evaluation.get('stage') != 'evaluation' or evaluation.get('code_identity') != config.get('code_identity')
                    or evaluation.get('run_sha256') != file_hash(root / 'run.json')
                    or evaluation.get('mocked_engine') is not False or evaluation.get('synthetic') is not False
                    or evaluation.get('training_executed') is not True or evaluation.get('training') != training.get('training')
                    or evaluation.get('training_input_identity') != config.get('training_input_identity')
                    or evaluation.get('training', {}).get('train_reviews') != 794
                    or evaluation.get('training', {}).get('optimizer_steps', 0) <= 0
                    or training.get('schema') != lora.SCHEMA or training.get('status') != 'PASS'
                    or training.get('mocked_engine') is not False or training.get('synthetic') is not False
                    or training.get('run_sha256') != file_hash(root / 'run.json')
                    or evaluation.get('training_ready_sha256') != file_hash(root / 'training/READY.json')):
                raise ValueError('COMPLETED_VERIFIED_QWEN_ADAPTER_REQUIRED')
            selected = evaluation.get('adapter', {}); relative = selected.get('path', '')
            if re.fullmatch(r'training/epoch-[1-3]', relative) is None: raise ValueError('SAFE_SELECTED_ADAPTER_PATH_REQUIRED')
            adapter_path = root / relative
            if (file_hash(adapter_path / 'READY.json') != selected.get('ready_sha256')
                    or read(adapter_path / 'READY.json').get('files') != selected.get('files')
                    or not {'adapter_config.json', 'adapter_model.safetensors'} <= set(selected.get('files', {}))):
                raise ValueError('VERIFIED_SELECTED_ADAPTER_RECEIPT_REQUIRED')
            for name in selected['files']:
                if Path(name).name != name or name.endswith('.bin'): raise ValueError('SAFE_ADAPTER_FILES_REQUIRED')
                member(adapter_path, name)
            identity, version = qwen.MODEL_ID + '+human-qlora', selected['ready_sha256']
        settings.update(modelRun=str(root), promptSha256=digest(prompt['instructions']), generation=qwen.GENERATION)
        runtime.update(qwen=qwen, model_path=config['model_path'], prompt=prompt['instructions'], adapter_path=adapter_path)
        granularity, kind = 'LEAF', 'GENERATION_LABELS'
    spec = {'schema': MODEL_SCHEMA, 'family': family, 'id': identity, 'version': version,
            'taxonomyVersion': 'v0.6', 'labelSchemaSha256': LEAF_SCHEMA if granularity == 'LEAF' else PARENT_SCHEMA,
            'granularity': granularity, 'decisionKind': kind, 'threshold': threshold,
            'settings': settings, 'settingsSha256': digest(canonical(settings))}
    return spec, runtime


def validate_job(folder):
    folder = Path(folder).absolute(); manifest = read(folder / 'manifest.json')
    if manifest.get('schema') != JOB_SCHEMA: raise ValueError('ANALYSIS_JOB_SCHEMA_REQUIRED')
    ready = read(folder / 'READY.json')
    if ready.get('schema') != JOB_SCHEMA or ready.get('manifestSha256') != file_hash(folder / 'manifest.json'):
        raise ValueError('SEALED_JOB_MANIFEST_REQUIRED')
    try: uuid.UUID(manifest['jobId'])
    except (ValueError, TypeError, KeyError): raise ValueError('VALID_JOB_ID_REQUIRED') from None
    instant(manifest['preparedAt']); window = manifest['window']
    if instant(window['from']) >= instant(window['to']): raise ValueError('HALF_OPEN_JOB_WINDOW_REQUIRED')
    model = manifest['model']
    if model.get('schema') != MODEL_SCHEMA or digest(canonical(model)) != manifest.get('modelKey'):
        raise ValueError('SEALED_EXPLICIT_MODEL_SPEC_REQUIRED')
    if digest(canonical(model.get('settings'))) != model.get('settingsSha256'): raise ValueError('MODEL_SETTINGS_CHANGED')
    apps = manifest.get('appIds')
    if (not isinstance(apps, list) or not apps or len(apps) != len(set(apps))
            or any(type(x) is not int or not 1 <= x <= 4294967295 for x in apps)):
        raise ValueError('EXPLICIT_UNIQUE_JOB_APP_IDS_REQUIRED')
    files = manifest.get('files', {})
    if set(files) != {'inputs.jsonl'}: raise ValueError('EXACT_JOB_INPUT_MEMBER_REQUIRED')
    path = regular(folder / 'inputs.jsonl', 512 * 1024 * 1024); info = files['inputs.jsonl']
    if file_hash(path) != info.get('sha256') or path.stat().st_size != info.get('bytes'):
        raise ValueError('JOB_INPUT_BYTES_CHANGED')
    rows = [parse(x) for x in path.read_text(encoding='utf-8').splitlines() if x.strip()]
    if (not 0 <= len(rows) <= 10000 or type(manifest.get('count')) is not int
            or len(rows) != manifest.get('count') or len(rows) != info.get('rows')):
        raise ValueError('BOUNDED_JOB_COUNT_REQUIRED')
    keys = set()
    for i, row in enumerate(rows):
        key = (row.get('appId'), row.get('reviewId'), row.get('revisionSha256'))
        if (row.get('schema') != 'youtopia.review-analysis.input.v1' or row.get('jobId') != manifest['jobId']
                or row.get('ordinal') != i or type(row.get('appId')) is not int or not 1 <= row['appId'] <= 4294967295
                or row['appId'] not in apps
                or not isinstance(row.get('reviewId'), str) or re.fullmatch('[0-9]{1,20}', row['reviewId']) is None
                or not isinstance(row.get('text'), str) or not row['text'].strip() or len(row['text']) > 50000
                or digest(row['text']) != row.get('textSha256') or key in keys
                or re.fullmatch('[0-9a-f]{64}', row.get('revisionSha256', '')) is None):
            raise ValueError('UNCHANGED_COMPLETE_JOB_ROWS_REQUIRED')
        keys.add(key)
        source = row.get('source', {})
        if (source.get('language') != 'korean' or type(source.get('votedUp')) is not bool
                or re.fullmatch('[0-9a-f]{64}', source.get('observationSha256', '')) is None):
            raise ValueError('ORIGINAL_KOREAN_SOURCE_METADATA_REQUIRED')
        created, updated, collected, fetched = (instant(source[k]) for k in ('createdAt', 'updatedAt', 'collectedAt', 'fetchedAt'))
        if not (created <= updated <= fetched <= collected) or not instant(window['from']) <= created < instant(window['to']):
            raise ValueError('SOURCE_PUBLICATION_WINDOW_OR_TIMESTAMP_ORDER_CHANGED')
        for key_name in ('playtimeAtReviewMinutes', 'playtimeTotalMinutes'):
            if source.get(key_name) is not None and (type(source[key_name]) is not int or not 0 <= source[key_name] <= 2 ** 63 - 1):
                raise ValueError('NONNEGATIVE_SOURCE_PLAYTIME_REQUIRED')
        revision = {key_name: row[key_name] for key_name in ('appId', 'reviewId', 'text', 'textSha256')}
        revision.update({key_name: source[key_name] for key_name in ('language', 'createdAt', 'updatedAt', 'votedUp', 'playtimeAtReviewMinutes')})
        if digest(canonical(revision)) != row['revisionSha256']:
            raise ValueError('SOURCE_REVIEW_REVISION_DIGEST_CHANGED')
    return manifest, rows


def build_from_spec(model):
    settings = model['settings']; family = model['family']
    actual, runtime = inspect_model(family, settings['runtimeTools'], settings['outputPolicy'],
                                    settings.get('modelRun'), settings.get('modelCache'))
    if actual != model: raise ValueError('JOB_SELECTED_MODEL_ARTIFACT_OR_PROFILE_CHANGED')
    return runtime


class Predictor:
    def __init__(self, model, runtime):
        self.model, self.runtime = model, runtime; family = model['family']
        if family == 'STEAMGAUGE_NATIVE':
            self.engine = runtime['native'].Reader(runtime['native_config'])
        elif family == 'STEAMGAUGE_HUMAN_HEAD':
            self.engine = runtime['head'].FrozenFeatures(runtime['native_config'])
        else:
            self.engine = runtime['qwen'].QwenEngine(runtime['model_path'])
            if family == 'QWEN_QLORA':
                from peft import PeftModel
                self.engine.model = PeftModel.from_pretrained(self.engine.model, str(runtime['adapter_path']),
                    local_files_only=True, is_trainable=False).eval()

    def predict(self, text):
        family = self.model['family']; rt = self.runtime
        if family == 'STEAMGAUGE_NATIVE':
            decisions = self.engine.predict_review(text)
            if not decisions: raise ValueError('EMPTY_NATIVE_INFERENCE_DECISIONS')
            labels = sorted({x['parent_label'] for x in decisions if x['parent_label'] is not None})
            validate_labels(labels, set(rt['parents']))
            return {'labels': [], 'parentLabels': labels,
                    'status': 'ANALYZED' if labels else 'ABSTAINED',
                    'errorCode': None if labels else 'NATIVE_NO_MAPPED_EVALUATION'}
        if family == 'STEAMGAUGE_HUMAN_HEAD':
            np = rt['head'].n.np if hasattr(rt['head'].n, 'np') else __import__('numpy')
            feature, audit = self.engine.feature(text)
            if feature.shape != rt['state']['mean'].shape or not np.isfinite(feature).all():
                raise ValueError('INFERENCE_FEATURE_DIMENSION_OR_VALUES_CHANGED')
            scores = rt['head'].scores(feature[None, :], rt['state'])[0]
            if scores.shape != (146,) or not np.isfinite(scores).all(): raise ValueError('NONFINITE_INFERENCE_SCORES')
            labels = [label for label, score in zip(rt['leaves'], scores) if score >= self.model['threshold']]
        else:
            output = self.engine.infer(rt['prompt'], text)
            if output.get('output_limit_reached'): raise ValueError('OUTPUT_LIMIT_REACHED')
            labels = (rt['qwen'].parse_output(output['text'], rt['mapping']) if self.model['settings']['outputPolicy'] == 'STRICT_CANONICAL_V1'
                      else format_adapter(output['text'], set(rt['leaves'])))
        labels = validate_labels(labels, set(rt['leaves']))
        parents = sorted({rt['mapping'][x] for x in labels})
        return {'labels': labels, 'parentLabels': parents, 'status': 'ANALYZED' if labels else 'NO_ASPECT_PREDICTED', 'errorCode': None}


@contextmanager
def inference_lock(path):
    path = Path(path).absolute()
    if path.is_symlink() or any(p.is_symlink() for p in path.parents) or not path.parent.is_dir():
        raise ValueError('REGULAR_INFERENCE_LOCK_REQUIRED')
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: raise ValueError('GPU_TRAINING_OR_INFERENCE_LOCK_BUSY') from None
        yield
    finally: os.close(fd)


def run_job(job, output, predictor_factory=None, model_loader=None, clock=now, lock=None):
    manifest, rows = validate_job(job); output = Path(output).absolute()
    if (output.exists() or output.is_symlink() or any(p.is_symlink() for p in output.parents)
            or output.is_relative_to(HERE.parent) or output.is_relative_to(Path(job).absolute())
            or not output.parent.is_dir()): raise ValueError('NEW_PRIVATE_RESULT_DIRECTORY_REQUIRED')
    runtime = (model_loader or build_from_spec)(manifest['model'])
    selected = manifest['model']; family = selected['family']
    lock = lock or ('/data/youtopia-private/review-training.lock' if family.startswith('QWEN')
                    else '/data/youtopia-private/steamgauge-production-inference.lock')
    with inference_lock(lock):
        output.mkdir(mode=0o700)
        write(output / 'CLAIM.json', {'schema': RESULT_SCHEMA, 'jobId': manifest['jobId'], 'modelKey': manifest['modelKey'],
                                     'inputSha256': manifest['files']['inputs.jsonl']['sha256'],
                                     'workerSha256': file_hash(Path(__file__)), 'startedAt': clock()})
        emit({'stage': 'review_job_model_loading', 'family': family, 'requestedReviews': len(rows), 'apiRequests': 0})
        predictor = (predictor_factory or Predictor)(selected, runtime) if rows else None
        counts = {}; started = time.monotonic()
        with (output / 'results.jsonl').open('x', encoding='utf-8') as stream:
            os.chmod(output / 'results.jsonl', 0o600)
            for index, row in enumerate(rows):
                result = {key: row[key] for key in ('jobId', 'ordinal', 'appId', 'reviewId', 'revisionSha256', 'textSha256')}
                result.update(schema='youtopia.review-analysis.result.v1', modelKey=manifest['modelKey'],
                              inferredAt=clock(), labels=[], parentLabels=[], status='FAILED', errorCode=None)
                try:
                    prediction = predictor.predict(row['text'])  # Metadata never enters a model call.
                    result.update(prediction)
                    validate_labels(result['labels'], set(runtime['leaves']))
                    validate_labels(result['parentLabels'], set(runtime['parents']))
                    expected = sorted({runtime['mapping'][x] for x in result['labels']})
                    if ((selected['granularity'] == 'LEAF' and result['parentLabels'] != expected)
                            or (selected['granularity'] == 'PARENT' and result['labels'])):
                        raise ValueError('EXACT_LABEL_GRANULARITY_AND_PARENT_PROJECTION_REQUIRED')
                    if result['status'] not in ('ANALYZED', 'NO_ASPECT_PREDICTED', 'ABSTAINED'):
                        raise ValueError('VALID_EXPLICIT_INFERENCE_STATUS_REQUIRED')
                    if ((result['status'] == 'ANALYZED' and (not result['parentLabels'] or result['errorCode'] is not None))
                            or (result['status'] == 'NO_ASPECT_PREDICTED' and (result['labels'] or result['parentLabels'] or result['errorCode'] is not None))
                            or (result['status'] == 'ABSTAINED' and (result['labels'] or result['parentLabels'] or not result['errorCode']))):
                        raise ValueError('INFERENCE_STATUS_AND_LABELS_DISAGREE')
                except (ValueError, RuntimeError) as exc:
                    code = str(exc)
                    result.update(labels=[], parentLabels=[], status='FAILED',
                                  errorCode=code if re.fullmatch('[A-Z][A-Z0-9_]{2,100}', code) else 'LOCAL_MODEL_INFERENCE_FAILED')
                counts[result['status']] = counts.get(result['status'], 0) + 1
                stream.write(canonical(result) + '\n'); stream.flush(); os.fsync(stream.fileno())
                emit({'stage': 'review_job_inference', 'completed': index + 1, 'planned': len(rows),
                      'status': result['status'], 'errorCode': result['errorCode']})
        path = output / 'results.jsonl'
        value = {'schema': RESULT_SCHEMA, 'jobId': manifest['jobId'], 'modelKey': manifest['modelKey'],
                 'inputSha256': manifest['files']['inputs.jsonl']['sha256'], 'model': selected,
                 'files': {'results.jsonl': {'sha256': file_hash(path), 'bytes': path.stat().st_size, 'rows': len(rows)}},
                 'trainingExecuted': False, 'apiRequests': 0}
        write(output / 'manifest.json', value)
        write(output / 'worker-report.json', {'schema': 'youtopia.review-analysis.worker-report.v1',
            'jobId': manifest['jobId'], 'modelKey': manifest['modelKey'], 'counts': counts, 'seconds': time.monotonic() - started,
            'workerSha256': file_hash(Path(__file__)), 'runtimeCodeSha256': selected['settings']['runtimeCodeSha256'],
            'mockedRuntime': predictor_factory is not None or model_loader is not None,
            'modelInferenceExecuted': bool(rows),
            'trainingExecuted': False, 'apiRequests': 0, 'metadataInModelInput': False})
        # Final marker: a CLAIM or partial results file alone is never importable.
        write(output / 'READY.json', {'schema': RESULT_SCHEMA, 'manifestSha256': file_hash(output / 'manifest.json')})
        return {'status': 'RESULTS_READY_FOR_MAIN_DB_IMPORT', 'count': len(rows), 'counts': counts,
                'trainingExecuted': False, 'apiRequests': 0, 'output': str(output)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=('profile', 'check', 'run'), required=True)
    parser.add_argument('--job'); parser.add_argument('--out'); parser.add_argument('--lock')
    parser.add_argument('--family', choices=tuple(FAMILIES)); parser.add_argument('--runtime-tools')
    parser.add_argument('--model-run'); parser.add_argument('--model-cache'); parser.add_argument('--output-policy')
    args = parser.parse_args(argv)
    os.environ['HF_HUB_OFFLINE'] = '1'; os.environ['TRANSFORMERS_OFFLINE'] = '1'; os.environ['TOKENIZERS_PARALLELISM'] = 'false'
    try:
        if args.stage == 'profile':
            if not args.family or not args.runtime_tools or not args.output_policy or not args.out:
                raise ValueError('EXPLICIT_MODEL_FAMILY_RUNTIME_POLICY_AND_PROFILE_OUTPUT_REQUIRED')
            model, _ = inspect_model(args.family, args.runtime_tools, args.output_policy, args.model_run, args.model_cache)
            target = Path(args.out).absolute()
            if (target.is_relative_to(HERE.parent) or not target.parent.is_dir()
                    or any(p.is_symlink() for p in target.parents)): raise ValueError('PRIVATE_PROFILE_OUTPUT_REQUIRED')
            write(target, model); emit({'status': 'VERIFIED_LOCAL_MODEL_PROFILE', 'modelKey': digest(canonical(model)),
                                        'family': model['family'], 'granularity': model['granularity'], 'output': str(target)})
        elif args.stage == 'check':
            manifest, rows = validate_job(args.job); build_from_spec(manifest['model'])
            emit({'status': 'JOB_AND_MODEL_VERIFIED_INFERENCE_NOT_STARTED', 'count': len(rows), 'apiRequests': 0})
        else:
            if not args.job or not args.out: raise ValueError('JOB_AND_NEW_PRIVATE_OUTPUT_REQUIRED')
            emit(run_job(args.job, args.out, lock=args.lock))
        return 0
    except Exception as exc:
        code = str(exc)
        emit({'status': 'ERROR', 'errorCode': code if re.fullmatch('[A-Z][A-Z0-9_]{2,100}', code) else type(exc).__name__})
        return 2


if __name__ == '__main__': raise SystemExit(main())
