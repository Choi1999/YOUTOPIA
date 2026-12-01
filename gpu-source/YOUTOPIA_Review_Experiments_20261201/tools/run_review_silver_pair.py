"""Frozen public-NLI encoder -> one silver epoch -> final gold-only fine-tuning.

Existing experiment/core files are read-only. No stage reads test.jsonl or the
original source inventory. Comparison uses cached validation predictions only.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import gc
import hashlib
import importlib.util
import math
from pathlib import Path
import re
import sys
import time

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('silver_pair_v1_dependency', HERE / 'run_review_label_pair.py')
p1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(p1)
d = p1.d
SCHEMA = 'review-silver-pair-run-v2'
MODEL_SCHEMA = 'review-silver-pair-model-v2'
SILVER_SCHEMA = 'review-ai-silver-release-v1'
PINNED_PRIOR_PAIR = '62cf6589d07e688dfd33a42441a987c4a68e94589c68e8b0cdedd0401854be2c'
PINNED_DATASET = '9e5e095d138dd63f9c1efbe8b6a9b6b6bcfe3c382cdf730b8612f2d5a0d4a52c'
DEFAULT_OUT = '/data/youtopia-private/run-r3-silver-pair-v2-20261129'
DESCRIPTION_POLICY_V2 = {
    'version': 'review-label-description-view-v2',
    'fields': ['category.label', 'category.include', 'category.boundary', 'leaf.label', 'leaf.boundary'],
    'sentence_split_regex': r'(?<=[.!?。])(?:\s+|$)',
    'case_reference_regex': r'\d+\s*번|(?:사례|파일럿|표본|리뷰)\s*\d+(?:\s*[/,·]\s*\d+)*|(?<!\d)\d+\s*의',
    'case_reference_action': 'drop whole sentence; never only remove a case number',
    'retained_sentence_join': 'single space', 'source_taxonomy_changed': False,
    'codes_and_ids_in_model_text': False,
}


def _write(path, value):
    Path(path).write_text(d.canonical(value) + '\n', encoding='utf-8')


def _hash(path):
    path = Path(path)
    if path.name in ('test.jsonl', 'source-inventory.jsonl'):
        raise ValueError('FINAL_TEST_OR_SOURCE_INVENTORY_READ_FORBIDDEN')
    if path.is_symlink() or not path.is_file():
        raise ValueError('REGULAR_INPUT_FILE_REQUIRED')
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def _artifact(root, verify_files=True):
    """Local artifact verification; never follows a reference into a gold dataset."""
    root = Path(root).resolve()
    ready = d.read(root / 'READY.json')
    if not ready.get('files'):
        raise ValueError('EMPTY_ARTIFACT')
    if verify_files:
        actual = {str(p.relative_to(root)) for p in root.rglob('*') if p.is_file() and p.name != 'READY.json'}
        if actual != set(ready['files']):
            raise ValueError('ARTIFACT_FILE_SET_CHANGED')
        for name, expected in ready['files'].items():
            relative = Path(name)
            path = root / relative
            if (relative.is_absolute() or '..' in relative.parts or not path.resolve().is_relative_to(root)
                    or any((root / parent).is_symlink() for parent in relative.parents)
                    or _hash(path) != expected):
                raise ValueError('ARTIFACT_HASH_MISMATCH:' + name)
    return ready['metadata']


def code_identity(code):
    old = p1.code_identity(code)
    files = dict(old['new_tool_files'])
    files['run_review_silver_pair.py'] = _hash(__file__)
    value = {'prior_code_identity': old, 'new_tool_files': files}
    value['combined_sha256'] = d.digest(d.canonical(value))
    return value


def build_descriptions(tax, labels):
    """Isolated v2 input view. Existing v1 module and policy are never mutated."""
    indices = {}
    if not labels or len(labels) != len(set(labels)):
        raise ValueError('UNIQUE_TARGET_LABELS_REQUIRED')
    for index, label in enumerate(labels):
        if not isinstance(label, str) or label.count('::') != 1:
            raise ValueError('INVALID_TARGET_LABEL')
        leaf, polarity = label.split('::')
        if not leaf or polarity not in ('긍정', '부정'):
            raise ValueError('BINARY_POLARITY_LABELS_REQUIRED')
        indices.setdefault(leaf, {})[polarity] = index
    if any(set(value) != {'긍정', '부정'} for value in indices.values()):
        raise ValueError('BOTH_POLARITIES_REQUIRED')
    available = {}
    for category in tax['categories']:
        for leaf in category['subaspects']:
            key = leaf['leaf_id']
            if key in available:
                raise ValueError('DUPLICATE_DESCRIPTION_LEAF')
            fields = [category.get(k) for k in ('label', 'include', 'boundary')]
            fields.extend(leaf.get(k) for k in ('label', 'boundary'))
            rendered = []; dropped = []
            for field, value in zip(DESCRIPTION_POLICY_V2['fields'], fields):
                if not isinstance(value, str) or not value.strip():
                    raise ValueError('EXISTING_DESCRIPTION_FIELD_REQUIRED')
                kept = []
                for sentence in re.split(DESCRIPTION_POLICY_V2['sentence_split_regex'], value):
                    sentence = sentence.strip()
                    if not sentence:
                        continue
                    if re.search(DESCRIPTION_POLICY_V2['case_reference_regex'], sentence):
                        dropped.append({'field': field, 'sha256': d.digest(sentence)})
                    else:
                        kept.append(sentence)
                if not kept:
                    raise ValueError('NO_GENERIC_DESCRIPTION_AFTER_CASE_EXCLUSION')
                rendered.append(' '.join(kept))
            text = ('상위 항목: ' + rendered[0] + '\n상위 항목 범위: ' + rendered[1]
                    + '\n상위 항목 경계: ' + rendered[2] + '\n평가 항목: ' + rendered[3]
                    + '\n평가 항목 경계: ' + rendered[4])
            available[key] = {'text': text, 'dropped_sentences': dropped}
    if set(available) != set(indices):
        raise ValueError('DESCRIPTION_TAXONOMY_LABEL_MISMATCH')
    return [{'leaf_id': key, **available[key], 'positive_index': pair['긍정'], 'negative_index': pair['부정'],
             'sha256': d.digest(available[key]['text']), 'rendering_policy_sha256': d.digest(d.canonical(DESCRIPTION_POLICY_V2)),
             'source_taxonomy_fingerprint': d.digest(d.canonical(tax))} for key, pair in indices.items()]


def _cached_reference(code, reference, base=None):
    """Validate train/validation and cached original reports without opening weights."""
    common, _, optimization, _ = p1._runtime(code)
    reference = Path(reference).resolve(); config = d.read(reference / 'run.json')
    if (p1.code_identity(code)['auxiliary_code_sha256'] != p1.EXPECTED_AUXILIARY_CODE
            or config.get('schema') != 'review-r3-local-run-v3' or config.get('seeds') != [42]
            or config.get('optimization_profile') != optimization.R3_OPTIMIZATION):
        raise ValueError('UNCHANGED_SPARSE_REFERENCE_REQUIRED')
    if any((reference / name).exists() for name in ('experiment.FINAL_TEST_CLAIM.json', 'baseline.FINAL_TEST_CLAIM.json', 'final')):
        raise ValueError('REFERENCE_FINAL_TEST_ALREADY_OPENED')
    dataset, metadata, rows = d.dataset_inputs(reference)
    from ml.reviews.r3 import validate_metadata
    validate_metadata(metadata)
    base = Path(base or config['base']).resolve()
    if (_hash(base / 'READY.json') != metadata['base_sha256']
            or d.read(base / 'READY.json')['metadata'] != metadata['base']):
        raise ValueError('PINNED_BASE_IDENTITY_CHANGED')
    dataset_hash = _hash(dataset / 'READY.json')
    if not metadata['synthetic'] and dataset_hash != PINNED_DATASET:
        raise ValueError('PINNED_R3_DATASET_CHANGED')
    model = d._bound_reference_model(reference, 'experiment', 'full', 42, dataset_hash)
    support = Counter(label for row in rows['train'] for label in row['labels'])
    d.model_diagnosis('original_full', model, metadata, dataset_hash, rows['validation'], support)
    report = d.read(d.used(model, 'report.json'))
    if (report.get('kind') != 'full' or report.get('seed') != 42
            or report.get('optimization_profile') != optimization.R3_OPTIMIZATION
            or report.get('dataset') != metadata or report.get('test_used_for_selection') is not False
            or report.get('encoder_initialization') is not None):
        raise ValueError('ORIGINAL_REFERENCE_REPORT_CHANGED')
    if not metadata['synthetic'] and (metadata['split_counts'] != {'train': 794, 'validation': 99, 'test': 99}
            or len(metadata['labels']) != 146 or config.get('epochs') != 10 or config.get('batch_size') != 4):
        raise ValueError('ORIGINAL_794_99_99_REFERENCE_REQUIRED')
    identities = {'reference_run_sha256': _hash(reference / 'run.json'), 'dataset_sha256': dataset_hash,
        'train_sha256': _hash(dataset / 'train.jsonl'), 'validation_sha256': _hash(dataset / 'validation.jsonl'),
        'base_sha256': _hash(base / 'READY.json'), 'base_vocab_sha256': _hash(base / 'vocab.txt'),
        'reference_full_sha256': _hash(model / 'READY.json'), 'reference_report_sha256': _hash(model / 'report.json'),
        'label_schema_sha256': metadata['label_schema_sha256'],
        'source_taxonomy_file_sha256': metadata['source_contract_hashes']['taxonomy.json']}
    return {'reference_run': str(reference), 'dataset': str(dataset), 'base': str(base), 'reference_full': str(model),
            'identities': identities, 'synthetic': metadata['synthetic'], 'split_counts': metadata['split_counts']}, metadata, rows


def _cached_validation(model, metadata, validation):
    model = Path(model)
    report = d.read(d.used(model, 'report.json'))
    predictions = d.rows(d.used(model, 'validation_predictions.jsonl'))
    if len(predictions) != len(validation):
        raise ValueError('CACHED_VALIDATION_COUNT_CHANGED')
    gold = []; selected = []
    for row, saved in zip(validation, predictions):
        if (any(saved.get(k) != row[k] for k in ('key', 'text_sha256')) or saved.get('split') != 'validation'
                or set(saved.get('gold', [])) != set(row['labels'])):
            raise ValueError('CACHED_VALIDATION_ALIGNMENT_CHANGED')
        gold.append(set(row['labels'])); selected.append(d._labels(saved['predicted'], set(metadata['labels'])))
    d._check_saved_metrics(report['validation'], d.metrics(gold, selected, metadata['labels']))
    return report


def _prior_state(root, state, metadata, validation):
    root = Path(root).resolve(); config = d.read(root / 'run.json')
    if (_hash(root / 'run.json') != d.read(root / 'RUN_SHA256.json')['run_json_sha256']
            or config.get('schema') != p1.SCHEMA or config.get('identities') != state['identities']):
        # The newer runner adds base vocabulary identity; the existing run does not.
        original = {k: v for k, v in state['identities'].items() if k != 'base_vocab_sha256'}
        if (config.get('schema') != p1.SCHEMA or config.get('identities') != original
                or _hash(root / 'run.json') != d.read(root / 'RUN_SHA256.json')['run_json_sha256']):
            raise ValueError('PRIOR_PAIR_RUN_IDENTITY_CHANGED')
    if config.get('code_identity') != p1.code_identity(config['code']):
        raise ValueError('PRIOR_PAIR_CODE_CHANGED')
    model = root / 'model'; ready = _hash(model / 'READY.json')
    if not metadata['synthetic'] and ready != PINNED_PRIOR_PAIR:
        raise ValueError('PINNED_PRIOR_PAIR_CHECKPOINT_CHANGED')
    report = _cached_validation(model, metadata, validation)
    if (report.get('schema') != p1.MODEL_SCHEMA or report.get('dataset') != metadata
            or report.get('dataset_sha256') != state['identities']['dataset_sha256']
            or report.get('run_sha256') != _hash(root / 'run.json') or report.get('test_used_for_selection') is not False
            or report.get('code_identity') != config['code_identity']):
        raise ValueError('PRIOR_PAIR_MODEL_LINEAGE_CHANGED')
    return {'prior_pair_run': str(root), 'prior_pair_ready_sha256': ready,
            'prior_pair_report_sha256': _hash(model / 'report.json'), 'prior_pair_run_sha256': _hash(root / 'run.json')}


def _auxiliary_state(encoder, state, metadata, verify_weights=False):
    encoder = Path(encoder).resolve(); ready = d.read(encoder / 'READY.json'); value = ready['metadata']
    if (value.get('schema') != 'review-auxiliary-encoder-v1' or value.get('task') != 'nli'
            or value.get('parent_base_sha256') != state['identities']['base_sha256']
            or value.get('target_dataset_sha256') != state['identities']['dataset_sha256']
            or value.get('tokenizer_vocab_sha256') != state['identities']['base_vocab_sha256']
            or value.get('synthetic') != metadata['synthetic']
            or not re.fullmatch('[0-9a-f]{64}', value.get('auxiliary_dataset_sha256', ''))
            or not re.fullmatch('[0-9a-f]{64}', ready.get('files', {}).get('model.safetensors', ''))):
        raise ValueError('PUBLIC_NLI_ENCODER_LINEAGE_CHANGED')
    if verify_weights:
        import torch
        from safetensors import safe_open
        from transformers import AutoConfig, AutoModel
        _artifact(encoder)
        cfg = AutoConfig.from_pretrained(state['base'], local_files_only=True, trust_remote_code=False)
        with torch.device('meta'):
            expected = AutoModel.from_config(cfg)
        shapes = {name: tuple(t.shape) for name, t in expected.state_dict().items()}
        del expected
        with safe_open(str(encoder / 'model.safetensors'), framework='pt', device='cpu') as stream:
            if set(stream.keys()) != set(shapes):
                raise ValueError('PUBLIC_NLI_ENCODER_PARAMETER_SET_CHANGED')
            for name, shape in shapes.items():
                if tuple(stream.get_slice(name).get_shape()) != shape or not torch.isfinite(stream.get_tensor(name)).all().item():
                    raise ValueError('PUBLIC_NLI_ENCODER_SHAPE_OR_FINITE_CHECK_FAILED')
    return {'auxiliary_encoder': str(encoder), 'auxiliary_encoder_sha256': _hash(encoder / 'READY.json'),
            'auxiliary_weight_sha256': ready['files']['model.safetensors'],
            'public_auxiliary_task': 'nli', 'public_auxiliary_dataset_sha256': value['auxiliary_dataset_sha256']}


def _silver_state(release, state, metadata):
    release = Path(release).resolve(); value = _artifact(release)
    if (value.get('schema') != SILVER_SCHEMA
            or value.get('gold_dataset_sha256') != state['identities']['dataset_sha256']
            or value.get('labels') != metadata['labels'] or value.get('label_schema_sha256') != metadata['label_schema_sha256']
            or value.get('label_to_id_sha256') != metadata['label_to_id_sha256']
            or value.get('taxonomy_sha256') != metadata['taxonomy_sha256']
            or value.get('source_contract_hashes') != metadata['source_contract_hashes']
            or value.get('human_reviewed') is not False or value.get('final_test_opened') is not False
            or value.get('silver_train_sha256') != _hash(release / 'silver_train.jsonl')):
        raise ValueError('RELEASED_AI_SILVER_CONTRACT_CHANGED')
    records = d.rows(release / 'silver_train.jsonl'); allowed = set(metadata['labels'])
    if len(records) != value['released_reviews'] or not records:
        raise ValueError('SILVER_RELEASE_COUNT_CHANGED')
    seen = set()
    for row in records:
        if (not isinstance(row.get('key'), str) or row['key'] in seen or not row.get('text', '').strip()
                or d.digest(row['text']) != row.get('text_sha256') or row.get('human_reviewed') is not False
                or row.get('learning_eligible') is not True or row.get('label_origin') != 'AI_AUTOLABELED_SILVER'
                or row.get('provenance_ref') != row['key']):
            raise ValueError('INVALID_RELEASED_SILVER_ROW')
        d._labels(row.get('labels'), allowed); seen.add(row['key'])
    return {'silver_release': str(release), 'silver_ready_sha256': _hash(release / 'READY.json'),
            'silver_train_sha256': _hash(release / 'silver_train.jsonl'), 'silver_reviews': len(records),
            'release_policy_sha256': value['release_policy_sha256']}, records


def prepare_run(code, reference, prior_pair_run, auxiliary_encoder, silver, destination, base=None,
                device='cuda', epochs=10, batch_size=4, leaf_chunk_size=1, pair_batch_size=2,
                learning_rate=2e-5, patience=2, silver_epochs=1):
    if (device not in ('cpu', 'cuda') or type(epochs) is not int or not 1 <= epochs <= 10
            or silver_epochs != 1 or any(type(v) is not int or v < 1
                for v in (batch_size, leaf_chunk_size, pair_batch_size, patience))
            or not math.isfinite(learning_rate) or not 0 < learning_rate <= .001):
        raise ValueError('INVALID_SILVER_PAIR_SETTINGS')
    target = p1._private(destination, (code, reference, prior_pair_run, auxiliary_encoder, silver))
    if target.exists():
        raise FileExistsError('USE_NEW_SILVER_PAIR_RUN_DIRECTORY')
    state, metadata, rows = _cached_reference(code, reference, base)
    common, _, _, _ = p1._runtime(code)
    common.verify(state['base'])  # Base only. Never verify the gold dataset tree.
    prior = _prior_state(prior_pair_run, state, metadata, rows['validation'])
    auxiliary = _auxiliary_state(auxiliary_encoder, state, metadata, verify_weights=True)
    silver_state, silver_rows = _silver_state(silver, state, metadata)
    protected_keys = {r['key'] for part in rows.values() for r in part}
    protected_texts = {' '.join(r['text'].split()) for part in rows.values() for r in part}
    if (protected_keys & {r['key'] for r in silver_rows}
            or protected_texts & {' '.join(r['text'].split()) for r in silver_rows}
            or {str(r['appid']) for r in rows['validation']} & {str(r['appid']) for r in silver_rows}):
        raise ValueError('SILVER_OVERLAPS_FROZEN_GOLD_INPUTS')
    p1._private(target, (state['base'], state['dataset']))
    descriptions = build_descriptions(metadata['taxonomy'], metadata['labels'])
    settings = {'seed': 42, 'device': device, 'epochs': epochs, 'silver_epochs': 1,
        'batch_size': batch_size, 'leaf_chunk_size': leaf_chunk_size, 'pair_batch_size': pair_batch_size,
        'learning_rate': learning_rate, 'patience': patience, 'max_tokens': metadata['max_tokens'],
        'overlap': metadata['window_policy']['overlap_tokens'], 'positive_weight_cap': 50.,
        'negative_sampling': False, 'all_leaves_each_review': True, 'precision': 'float32'}
    config = {'schema': SCHEMA, 'code': str(Path(code).resolve()), 'code_identity': code_identity(code),
        **state, **prior, **auxiliary, **silver_state, 'settings': settings,
        'phase_order': ['verified_public_nli_encoder', 'ai_silver_one_epoch', 'gold794_final_finetuning'],
        'description_rendering_policy': DESCRIPTION_POLICY_V2,
        'public_auxiliary_selection': 'native sentence-pair pre-task candidate; YOUTOPIA benefit unproven',
        'final_test_opened': False, 'api_requests': 0}
    target.mkdir(parents=True, mode=0o700)
    (target / 'inputs').mkdir()
    _write(target / 'inputs/descriptions.json', descriptions)
    common.seal(target / 'inputs', {'schema': 'review-label-descriptions-v2',
        'rendering_policy': DESCRIPTION_POLICY_V2, 'source_taxonomy_file_sha256': state['identities']['source_taxonomy_file_sha256']})
    config['descriptions_sha256'] = _hash(target / 'inputs/READY.json')
    _write(target / 'run.json', config)
    _write(target / 'RUN_SHA256.json', {'run_json_sha256': _hash(target / 'run.json')})
    _write(target / 'status.json', {'stage': 'prepare', 'status': 'PREPARED', 'final_test_opened': False})
    return {'stage': 'prepare', 'status': 'PREPARED', 'silver_reviews': len(silver_rows),
            'human_train_reviews': len(rows['train']), 'description_count': len(descriptions),
            'training_executed': False, 'final_test_opened': False}


def check_run(root, require_smoke=False, verify_runtime=True):
    root = p1._private(root); config = d.read(root / 'run.json')
    if (config.get('schema') != SCHEMA or _hash(root / 'run.json') != d.read(root / 'RUN_SHA256.json')['run_json_sha256']
            or config.get('code_identity') != code_identity(config['code'])):
        raise ValueError('FROZEN_SILVER_PAIR_RUN_OR_CODE_CHANGED')
    p1._private(root, (config['code'], config['reference_run'], config['base'], config['dataset'],
                      config['prior_pair_run'], config['auxiliary_encoder'], config['silver_release']))
    state, metadata, rows = _cached_reference(config['code'], config['reference_run'], config['base'])
    current = {**state, **_prior_state(config['prior_pair_run'], state, metadata, rows['validation']),
               **_auxiliary_state(config['auxiliary_encoder'], state, metadata)}
    silver, silver_rows = _silver_state(config['silver_release'], state, metadata)
    current.update(silver)
    if any(config.get(k) != value for k, value in current.items()):
        raise ValueError('FROZEN_SILVER_PAIR_INPUT_IDENTITY_CHANGED')
    _artifact(root / 'inputs')
    descriptions = build_descriptions(metadata['taxonomy'], metadata['labels'])
    if (_hash(root / 'inputs/READY.json') != config['descriptions_sha256']
            or d.read(root / 'inputs/descriptions.json') != descriptions):
        raise ValueError('FROZEN_V2_DESCRIPTION_VIEW_CHANGED')
    rows['silver'] = silver_rows
    if verify_runtime:
        common, _, _, _ = p1._runtime(config['code'])
        common.verify(config['base'])
        _auxiliary_state(config['auxiliary_encoder'], state, metadata, verify_weights=True)
    if require_smoke:
        _smoke_gate(root, config)
    return config, metadata, rows, descriptions


def _head_hash(model):
    return d.digest(b''.join(value.detach().cpu().contiguous().numpy().tobytes()
                             for _, value in model.head.state_dict().items()))


def _new_model(config, carry=None):
    import torch
    from transformers import AutoTokenizer
    from safetensors.torch import load_file
    common, _, _, pair = p1._runtime(config['code'])
    settings = config['settings']; device = settings['device']
    if device == 'cuda' and not torch.cuda.is_available():
        raise ValueError('SILVER_PAIR_CUDA_UNAVAILABLE')
    p1._seed(settings['seed'])
    tokenizer = AutoTokenizer.from_pretrained(config['base'], local_files_only=True, trust_remote_code=False)
    if carry is None:
        common.verify(config['base'])
        model = pair.PairClassifier(config['base'], pretrained=True)
        initial_head = _head_hash(model)
        auxiliary_state = {'identities': config['identities'], 'base': config['base']}
        _auxiliary_state(config['auxiliary_encoder'], auxiliary_state,
                         {'synthetic': config['synthetic']}, verify_weights=True)
        model.encoder.load_state_dict(load_file(str(Path(config['auxiliary_encoder']) / 'model.safetensors'), device='cpu'), strict=True)
        if initial_head != _head_hash(model):
            raise ValueError('PUBLIC_AUXILIARY_HEAD_MUST_NOT_TRANSFER')
        origin = {'initialization': 'original base plus verified public-NLI encoder only',
                  'public_auxiliary_head_transferred': False, 'fresh_task_head_sha256': initial_head,
                  'auxiliary_encoder_sha256': config['auxiliary_encoder_sha256']}
    else:
        carry = Path(carry); report = _silver_gate(carry.parent, config)
        model = pair.PairClassifier(carry / 'encoder_config', pretrained=False)
        model.load_state_dict(load_file(str(carry / 'model.safetensors'), device='cpu'), strict=True)
        if _head_hash(model) != report['ending_head_sha256']:
            raise ValueError('SILVER_SHARED_HEAD_NOT_CARRIED_TO_HUMAN_PHASE')
        origin = {'initialization': 'complete silver pair checkpoint; encoder and shared two-output head',
                  'silver_checkpoint_sha256': _hash(carry / 'READY.json'), 'head_carried': True,
                  'starting_head_sha256': _head_hash(model), 'public_auxiliary_head_transferred': False}
    model.to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=settings['learning_rate'], weight_decay=.01)
    origin['optimizer_state_entries_at_phase_start'] = len(optimizer.state)
    return model, tokenizer, optimizer, origin


def _counts(rows, labels):
    import numpy as np
    def truth(records):
        return np.asarray([[float(label in row['labels']) for label in labels] for row in records], dtype=np.float32)
    silver = truth(rows['silver']); human = truth(rows['train'])
    combined = np.concatenate([silver, human])
    constants = [float(v[0]) if len(v := np.unique(combined[:, i])) == 1 else None for i in range(len(labels))]
    return silver, human, combined, constants


def _smoke_gate(root, config):
    if not (Path(root) / 'smoke/READY.json').is_file():
        raise ValueError('SEALED_SMOKE_REPORT_REQUIRED')
    _artifact(Path(root) / 'smoke')
    report = d.read(Path(root) / 'smoke/report.json')
    if (report.get('schema') != 'review-silver-pair-smoke-v2' or report.get('status') != 'PASS'
            or report.get('run_sha256') != _hash(Path(root) / 'run.json')
            or report.get('code_identity') != config['code_identity']
            or report.get('smoke_weights_saved') is not False
            or not report.get('finite_loss_and_gradients') or not report.get('encoder_parameters_changed')
            or not report.get('head_parameters_changed') or report.get('final_test_opened') is not False):
        raise ValueError('SILVER_PAIR_SMOKE_GATE_NOT_PASSED')
    return report


def _silver_gate(root, config):
    artifact = Path(root) / 'silver'
    if not (artifact / 'READY.json').is_file():
        raise ValueError('SEALED_SILVER_PHASE_CHECKPOINT_REQUIRED')
    _artifact(artifact)
    report = d.read(artifact / 'report.json')
    if (report.get('schema') != 'review-silver-pair-silver-phase-v2'
            or report.get('run_sha256') != _hash(Path(root) / 'run.json')
            or report.get('silver_release_sha256') != config['silver_ready_sha256']
            or report.get('epochs_run') != 1 or report.get('validation_used') is not False
            or report.get('human_gold_used_in_silver_phase') is not False
            or report.get('human_reviewed') is not False or report.get('final_test_opened') is not False):
        raise ValueError('SEALED_SILVER_PHASE_CHECKPOINT_REQUIRED')
    return report


def _stage_kwargs(settings):
    return {key: settings[key] for key in ('max_tokens', 'overlap', 'device', 'leaf_chunk_size', 'pair_batch_size')}


def _save_checkpoint(model, tokenizer, destination, descriptions, report, common):
    from safetensors.torch import save_file
    tokenizer.save_pretrained(destination / 'tokenizer')
    model.encoder.config.save_pretrained(destination / 'encoder_config')
    _write(destination / 'descriptions.json', descriptions)
    save_file({name: value.detach().cpu().contiguous() for name, value in model.state_dict().items()},
              str(destination / 'model.safetensors'))
    _write(destination / 'report.json', report)
    common.seal(destination, {'schema': report['schema'], 'run_sha256': report['run_sha256']})


def _run_epoch(model, optimizer, tokenizer, records, truth, weights, descriptions, labels, settings, pair, epoch, phase):
    import numpy as np
    cache = pair.cache_inputs(tokenizer, [r['text'] for r in records], descriptions)
    model.train(); total = 0.; started = time.perf_counter()
    order = np.random.permutation(len(records))
    for start in range(0, len(records), settings['batch_size']):
        take = order[start:start + settings['batch_size']].tolist()
        loss = pair.train_batch(model, optimizer, tokenizer, [records[i]['text'] for i in take], truth[take],
            weights, descriptions, labels, **_stage_kwargs(settings), **p1._cache_slice(cache, take))
        total += loss * len(take)
        if start == 0 or (start // settings['batch_size'] + 1) % 10 == 0 or start + settings['batch_size'] >= len(records):
            p1._progress('silver_pair_train', phase=phase, epoch=epoch,
                reviews_this_epoch=min(start + settings['batch_size'], len(records)), train_reviews=len(records),
                last_batch_weighted_bce=loss, elapsed_seconds=round(time.perf_counter() - started, 2))
    p1._sync(settings['device'])
    return total / len(records), time.perf_counter() - started


def smoke_run(root, config, metadata, rows, descriptions):
    import numpy as np
    import torch
    common, core, optimization, pair = p1._runtime(config['code'])
    destination = root / 'smoke'; destination.mkdir(exist_ok=False)
    settings = config['settings']; labels = metadata['labels']; device = settings['device']
    model, tokenizer, optimizer, origin = _new_model(config)
    before_head = _head_hash(model)
    encoder_name, parameter = next(model.encoder.named_parameters())
    before_encoder = parameter.detach().cpu().clone()
    if device == 'cuda':
        torch.cuda.reset_peak_memory_stats()
    details = []; workloads = {}; model.train()
    for phase, records in (('silver', rows['silver']), ('human', rows['train'])):
        cache = pair.cache_inputs(tokenizer, [r['text'] for r in records], descriptions)
        longest = max(range(len(records)), key=lambda i: (len(cache['body_ids'][i]), -i))
        mixed = [i for i, r in enumerate(records) if any(
            leaf + '::긍정' in r['labels'] and leaf + '::부정' in r['labels']
            for leaf in dict.fromkeys(label.split('::')[0] for label in labels))]
        order = list(dict.fromkeys([longest, *mixed[:1], *range(len(records))]))
        take = order[:settings['batch_size']]
        truth = core.targets(records, labels)
        weights = optimization.positive_weights(truth, cap=50.)
        p1._sync(device); started = time.perf_counter()
        loss = pair.train_batch(model, optimizer, tokenizer, [records[i]['text'] for i in take],
            truth[take], weights, descriptions, labels, **_stage_kwargs(settings), **p1._cache_slice(cache, take))
        p1._sync(device)
        finite = math.isfinite(loss) and all(torch.isfinite(p.grad).all().item()
                                           for p in model.parameters() if p.grad is not None)
        if not finite:
            raise ValueError('SILVER_PAIR_SMOKE_NONFINITE')
        row = {'phase': phase, 'reviews': len(take), 'seconds': time.perf_counter() - started,
            'weighted_bce': loss, 'longest_body_tokens': len(cache['body_ids'][longest]),
            'longest_review_included': longest in take, 'mixed_review_available': bool(mixed),
            'mixed_review_included': bool(set(mixed) & set(take)), 'finite_gradients': finite,
            'head_gradient_nonzero': any(p.grad is not None and (p.grad != 0).any().item() for p in model.head.parameters()),
            'selected_encoder_gradient_norm': float(parameter.grad.norm().item()) if parameter.grad is not None else 0.,
            'gradient_device_types': sorted({p.grad.device.type for p in model.parameters() if p.grad is not None})}
        details.append(row); workloads[phase] = p1._workload(cache, tokenizer, settings)
        p1._progress('silver_pair_smoke_batch', **row)
    head_changed = before_head != _head_hash(model)
    encoder_changed = not torch.equal(before_encoder, parameter.detach().cpu())
    if not head_changed or not encoder_changed or not all(r['head_gradient_nonzero'] and r['selected_encoder_gradient_norm'] > 0 for r in details):
        raise ValueError('SILVER_PAIR_SMOKE_NO_PARAMETER_UPDATE')
    model.eval(); probe = rows['train'][:settings['batch_size']]
    p1._sync(device); started = time.perf_counter()
    scores = pair.score(model, tokenizer, [r['text'] for r in probe], descriptions, labels,
                       batch_size=settings['batch_size'], **_stage_kwargs(settings))
    p1._sync(device); inference_seconds = time.perf_counter() - started
    if scores.shape != (len(probe), len(labels)) or not np.isfinite(scores).all():
        raise ValueError('SILVER_PAIR_SMOKE_INVALID_PROBE')
    projections = {r['phase']: r['seconds'] * math.ceil(len(rows['silver' if r['phase']=='silver' else 'train']) / settings['batch_size'])
                   for r in details}
    validation_seconds = inference_seconds / len(probe) * len(rows['validation'])
    report = {'schema': 'review-silver-pair-smoke-v2', 'status': 'PASS',
        'run_sha256': _hash(root / 'run.json'), 'code_identity': config['code_identity'], 'initialization': origin,
        'optimizer_batches': details, 'finite_loss_and_gradients': True, 'head_parameters_changed': head_changed,
        'encoder_parameters_changed': encoder_changed, 'checked_encoder_parameter': encoder_name,
        'smoke_weights_saved': False, 'training_start_policy': 'discard smoke; reset seed and reload public-NLI encoder plus fresh task head',
        'device': device, 'model_parameter_device': str(next(model.parameters()).device),
        'gpu': torch.cuda.get_device_name(0) if device == 'cuda' else None,
        'peak_allocated_gpu_bytes': torch.cuda.max_memory_allocated() if device == 'cuda' else None,
        'workload': workloads,
        'projection': {'silver_epoch_seconds': projections['silver'], 'human_epoch_seconds': projections['human'],
            'validation_epoch_seconds': validation_seconds,
            'requested_phases_seconds': projections['silver'] + settings['epochs'] * (projections['human'] + validation_seconds),
            'limit': 'rough projection from one longest/mixed-containing batch per phase; not a runtime or capacity guarantee'},
        'validation_inference_performed': False, 'human_gold_used_for_parameter_probe_only': True,
        'synthetic': metadata['synthetic'], 'final_test_opened': False, 'api_requests': 0}
    _write(destination / 'report.json', report)
    common.seal(destination, {'schema': report['schema'], 'run_sha256': report['run_sha256']})
    del model, optimizer; gc.collect()
    if device == 'cuda':
        torch.cuda.empty_cache()
    return report


def silver_run(root, config, metadata, rows, descriptions):
    common, core, optimization, pair = p1._runtime(config['code'])
    _smoke_gate(root, config)
    destination = root / 'silver'; destination.mkdir(exist_ok=False)
    model, tokenizer, optimizer, origin = _new_model(config)
    settings = config['settings']; labels = metadata['labels']; records = rows['silver']
    truth = core.targets(records, labels); weights = optimization.positive_weights(truth, cap=50.)
    import torch
    if settings['device'] == 'cuda':
        torch.cuda.reset_peak_memory_stats()
    mean_loss, seconds = _run_epoch(model, optimizer, tokenizer, records, truth, weights,
                                   descriptions, labels, settings, pair, 1, 'silver')
    report = {'schema': 'review-silver-pair-silver-phase-v2', 'kind': 'silver_label_description_pair',
        'run_sha256': _hash(root / 'run.json'), 'code_identity': config['code_identity'],
        'silver_release_sha256': config['silver_ready_sha256'], 'silver_reviews': len(records),
        'epochs_requested': 1, 'epochs_run': 1, 'train_weighted_bce': mean_loss, 'seconds': seconds,
        'peak_allocated_gpu_bytes': torch.cuda.max_memory_allocated() if settings['device'] == 'cuda' else None,
        'positive_loss_weights': weights.tolist(), 'training_positive_support': truth.sum(0).astype(int).tolist(),
        'initialization': origin, 'ending_head_sha256': _head_hash(model),
        'validation_used': False, 'human_gold_used_in_silver_phase': False, 'human_reviewed': False,
        'selection': 'fixed one epoch; no validation-dependent checkpoint choice',
        'synthetic': metadata['synthetic'], 'final_test_opened': False, 'api_requests': 0}
    _save_checkpoint(model, tokenizer, destination, descriptions, report, common)
    del model, optimizer; gc.collect()
    import torch
    if settings['device'] == 'cuda':
        torch.cuda.empty_cache()
    return report


def human_run(root, config, metadata, rows, descriptions):
    import numpy as np
    import torch
    from safetensors.torch import save_file
    common, core, optimization, pair = p1._runtime(config['code'])
    _smoke_gate(root, config); silver_report = _silver_gate(root, config)
    destination = root / 'model'; destination.mkdir(exist_ok=False)
    model, tokenizer, optimizer, origin = _new_model(config, carry=root / 'silver')
    settings = config['settings']; labels = metadata['labels']; train = rows['train']; val = rows['validation']
    silver_truth, truth, combined, constants = _counts(rows, labels)
    val_truth = core.targets(val, labels); weights = optimization.positive_weights(truth, cap=50.)
    val_cache = pair.cache_inputs(tokenizer, [r['text'] for r in val], descriptions)
    best = None; stale = 0; history = []; started = time.perf_counter()
    minimum = min(settings['epochs'], optimization.R3_OPTIMIZATION['minimum_epochs_before_early_stop'])
    if settings['device'] == 'cuda':
        torch.cuda.reset_peak_memory_stats()
    for epoch in range(1, settings['epochs'] + 1):
        loss, training_seconds = _run_epoch(model, optimizer, tokenizer, train, truth, weights,
                                            descriptions, labels, settings, pair, epoch, 'human')
        model.eval(); p1._sync(settings['device']); val_started = time.perf_counter()
        scores = pair.score(model, tokenizer, [r['text'] for r in val], descriptions, labels,
            batch_size=settings['batch_size'], constants=constants, **_stage_kwargs(settings), **val_cache)
        p1._sync(settings['device']); validation_seconds = time.perf_counter() - val_started
        scores = core.checked(scores, len(val), labels)
        chosen_epoch, candidates_epoch = core.select_threshold(val_truth, scores, labels,
                                               optimization.R3_OPTIMIZATION['threshold_candidates'])
        val_bce = optimization.validation_bce(val_truth, scores, weights)
        key = optimization.epoch_key(chosen_epoch['metrics'], val_bce)
        history.append({'epoch': epoch, 'train_bce': loss,
            'validation_macro_f1': chosen_epoch['metrics']['macro_f1_all_labels_zero_division_0'],
            'validation_micro_f1': chosen_epoch['metrics']['micro_f1'], 'validation_weighted_bce': val_bce,
            'threshold': chosen_epoch['threshold'], 'validation_predicted_labels': int((scores >= chosen_epoch['threshold']).sum()),
            'training_seconds': training_seconds, 'validation_seconds': validation_seconds})
        _write(destination / 'history.json', history); p1._progress('silver_pair_human_epoch', **history[-1])
        if best is None or key > best:
            best = key; stale = 0; best_epoch = epoch; chosen = chosen_epoch; candidates = candidates_epoch
            best_scores = scores.copy(); best_bce = val_bce
            save_file({name: value.detach().cpu().contiguous() for name, value in model.state_dict().items()},
                      str(destination / 'model.safetensors'))
        else:
            stale += 1
        if epoch >= minimum and stale >= settings['patience']:
            break
    predicted = core.decode(best_scores, chosen['threshold'], labels)
    common.write_rows(destination / 'validation_predictions.jsonl', [{'key': row['key'],
        'text_sha256': row['text_sha256'], 'split': 'validation', 'gold': row['labels'],
        'predicted': [label for label, value in zip(labels, predicted[i]) if value]} for i, row in enumerate(val)])
    common.write_rows(destination / 'validation_errors.jsonl', [row for row in common.rows(destination / 'validation_predictions.jsonl')
                                                              if set(row['gold']) != set(row['predicted'])])
    np.savez_compressed(destination / 'validation_scores.npz', scores=best_scores, labels=np.asarray(labels))
    tokenizer.save_pretrained(destination / 'tokenizer'); model.encoder.config.save_pretrained(destination / 'encoder_config')
    _write(destination / 'descriptions.json', descriptions)
    report = {'schema': MODEL_SCHEMA, 'kind': 'silver_then_gold_label_description_pair', 'dataset': metadata,
        'dataset_sha256': config['identities']['dataset_sha256'], 'run_sha256': _hash(root / 'run.json'),
        'code_identity': config['code_identity'], 'descriptions_sha256': config['descriptions_sha256'],
        'settings': settings, 'seed': settings['seed'], 'device': settings['device'],
        'best_epoch': best_epoch, 'epochs_requested': settings['epochs'], 'epochs_run': len(history),
        'threshold': chosen['threshold'], 'threshold_candidates': candidates, 'validation': chosen['metrics'],
        'validation_weighted_bce': best_bce, 'positive_loss_weights': weights.tolist(),
        'phase_training_support': {'silver': silver_truth.sum(0).astype(int).tolist(), 'human': truth.sum(0).astype(int).tolist(),
                                   'combined': combined.sum(0).astype(int).tolist()},
        'constant_output_policy': 'constant only if combined silver-plus-human training targets have a single value',
        'constants': constants, 'initialization': origin, 'optimizer_reset_between_phases': True,
        'silver_checkpoint_sha256': _hash(root / 'silver/READY.json'), 'silver_release_sha256': config['silver_ready_sha256'],
        'silver_reviews': len(rows['silver']), 'human_train_reviews': len(train), 'human_reviewed_silver': False,
        'silver_phase_seconds': silver_report['seconds'], 'seconds': time.perf_counter() - started,
        'peak_allocated_gpu_bytes': torch.cuda.max_memory_allocated() if settings['device'] == 'cuda' else None,
        'minimum_epochs_before_early_stop': minimum, 'optimization_profile': optimization.R3_OPTIMIZATION,
        'description_rendering_policy': DESCRIPTION_POLICY_V2,
        'limits': ['AI-labeled silver is not human gold or an accuracy certification',
                  'public auxiliary, silver data, description view and additional compute all change together',
                  'single seed repeated-validation experiment; no final-test performance claim',
                  'review-level label presence only, not opinion or evidence extraction',
                  'final 794-only phase may forget rare silver-only targets despite preserved inference mask'],
        'synthetic': metadata['synthetic'], 'test_used_for_selection': False, 'final_test_opened': False, 'api_requests': 0}
    _write(destination / 'report.json', report)
    common.seal(destination, {'schema': MODEL_SCHEMA, 'run_sha256': report['run_sha256']})
    del model, optimizer; gc.collect()
    if settings['device'] == 'cuda':
        torch.cuda.empty_cache()
    return report


def compare_run(root, config, metadata, rows):
    common, _, _, _ = p1._runtime(config['code'])
    report = _cached_validation(root / 'model', metadata, rows['validation'])
    if (report.get('schema') != MODEL_SCHEMA or report.get('dataset') != metadata
            or report.get('dataset_sha256') != config['identities']['dataset_sha256']
            or report.get('code_identity') != config['code_identity']
            or report.get('run_sha256') != _hash(root / 'run.json')
            or report.get('descriptions_sha256') != config['descriptions_sha256']
            or report.get('test_used_for_selection') is not False or report.get('final_test_opened') is not False):
        raise ValueError('V2_MODEL_CACHED_REPORT_LINEAGE_CHANGED')
    original = d.read(d.used(config['reference_full'], 'report.json'))
    prior = _cached_validation(Path(config['prior_pair_run']) / 'model', metadata, rows['validation'])
    before, first_pair, current = map(p1._summary, (original, prior, report))
    destination = root / 'comparison'; destination.mkdir(exist_ok=False)
    result = {'schema': 'review-silver-pair-validation-comparison-v2',
        'original_full': before, 'original_pair': first_pair, 'public_aux_silver_human_pair': current,
        'delta_vs_original_pair': {'macro_f1': current['macro_f1'] - first_pair['macro_f1'],
                                    'micro_f1': current['micro_f1'] - first_pair['micro_f1']},
        'delta_vs_original_full': {'macro_f1': current['macro_f1'] - before['macro_f1'],
                                    'micro_f1': current['micro_f1'] - before['micro_f1']},
        'dataset_sha256': config['identities']['dataset_sha256'],
        'prior_pair_ready_sha256': config['prior_pair_ready_sha256'],
        'v2_model_ready_sha256': _hash(root / 'model/READY.json'),
        'silver_release_sha256': config['silver_ready_sha256'],
        'silver_reviews': config['silver_reviews'], 'human_train_reviews': len(rows['train']),
        'limits': report['limits'], 'synthetic': metadata['synthetic'],
        'inference_performed': False, 'model_weight_files_read': False,
        'final_test_opened': False, 'api_requests': 0}
    _write(destination / 'comparison.json', result)
    common.seal(destination, {'schema': result['schema'], 'dataset_sha256': result['dataset_sha256']})
    return result


def _claim(root, stage, config):
    with (root / (stage + '.CLAIM.json')).open('x', encoding='utf-8') as stream:
        stream.write(d.canonical({'stage': stage, 'run_sha256': _hash(root / 'run.json'),
            'code_sha256': config['code_identity']['combined_sha256'],
            'started_utc': datetime.now(timezone.utc).isoformat()}) + '\n')


def execute_stage(root, stage, require_smoke=False):
    root = p1._private(root); owned = False
    try:
        owned = (d.read(root / 'run.json').get('schema') == SCHEMA
                 and (root / 'RUN_SHA256.json').is_file() and (root / 'inputs/READY.json').is_file())
        config, metadata, rows, descriptions = check_run(root, require_smoke=require_smoke,
                                                         verify_runtime=stage != 'compare')
        if stage == 'check':
            return {'stage': 'check', 'status': 'SMOKE_AND_INPUTS_VERIFIED' if require_smoke else 'INPUTS_VERIFIED',
                    'silver_reviews': len(rows['silver']), 'human_train_reviews': len(rows['train']), 'final_test_opened': False}
        if stage not in ('smoke', 'silver', 'human', 'compare'):
            raise ValueError('UNSUPPORTED_SILVER_PAIR_STAGE')
        _claim(root, stage, config)
        _write(root / 'status.json', {'stage': stage, 'status': 'RUNNING', 'final_test_opened': False})
        if stage == 'smoke':
            result = smoke_run(root, config, metadata, rows, descriptions)
        elif stage == 'silver':
            report = silver_run(root, config, metadata, rows, descriptions)
            result = {'stage': stage, 'status': 'TRAINED_ONE_FIXED_EPOCH', 'silver_reviews': report['silver_reviews'],
                      'weighted_bce': report['train_weighted_bce'], 'seconds': report['seconds'],
                      'human_gold_training_started': False, 'final_test_opened': False}
        elif stage == 'human':
            report = human_run(root, config, metadata, rows, descriptions)
            result = {'stage': stage, 'status': 'TRAINED', 'validation': p1._summary(report),
                      'human_train_reviews': report['human_train_reviews'], 'silver_reviews': report['silver_reviews'],
                      'final_test_opened': False}
        else:
            result = compare_run(root, config, metadata, rows)
        _write(root / 'status.json', {'stage': stage, 'status': 'PASS', 'final_test_opened': False})
        return result
    except Exception as exc:
        if owned:
            _write(root / 'status.json', {'stage': stage, 'status': 'FAILED', 'error': str(exc), 'final_test_opened': False})
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=('prepare', 'check', 'smoke', 'silver', 'human', 'compare'), required=True)
    parser.add_argument('--out', default=DEFAULT_OUT)
    parser.add_argument('--code'); parser.add_argument('--reference-run'); parser.add_argument('--prior-pair-run')
    parser.add_argument('--auxiliary-encoder'); parser.add_argument('--silver'); parser.add_argument('--base')
    parser.add_argument('--device', choices=('cpu', 'cuda')); parser.add_argument('--epochs', type=int)
    parser.add_argument('--silver-epochs', type=int); parser.add_argument('--batch-size', type=int)
    parser.add_argument('--leaf-chunk-size', type=int); parser.add_argument('--pair-batch-size', type=int)
    parser.add_argument('--learning-rate', type=float); parser.add_argument('--patience', type=int)
    parser.add_argument('--require-smoke', action='store_true')
    args = parser.parse_args(argv)
    if args.stage == 'prepare':
        if not all((args.code, args.reference_run, args.prior_pair_run, args.auxiliary_encoder, args.silver)):
            parser.error('prepare requires --code --reference-run --prior-pair-run --auxiliary-encoder --silver')
        if args.require_smoke:
            parser.error('--require-smoke is only valid for check')
        result = prepare_run(args.code, args.reference_run, args.prior_pair_run, args.auxiliary_encoder, args.silver,
            args.out, base=args.base, device=args.device or 'cuda', epochs=args.epochs if args.epochs is not None else 10,
            batch_size=args.batch_size if args.batch_size is not None else 4,
            leaf_chunk_size=args.leaf_chunk_size if args.leaf_chunk_size is not None else 1,
            pair_batch_size=args.pair_batch_size if args.pair_batch_size is not None else 2,
            learning_rate=args.learning_rate if args.learning_rate is not None else 2e-5,
            patience=args.patience if args.patience is not None else 2,
            silver_epochs=args.silver_epochs if args.silver_epochs is not None else 1)
    else:
        if args.require_smoke and args.stage != 'check':
            parser.error('--require-smoke is only valid for check')
        if any(getattr(args, name) is not None for name in ('code', 'reference_run', 'prior_pair_run', 'auxiliary_encoder',
                'silver', 'base', 'device', 'epochs', 'silver_epochs', 'batch_size', 'leaf_chunk_size',
                'pair_batch_size', 'learning_rate', 'patience')):
            parser.error('later stages use frozen settings; supply only --stage --out [--require-smoke for check]')
        result = execute_stage(args.out, args.stage, require_smoke=args.require_smoke)
    print(d.canonical(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
