"""Offline SteamGauge inference on the unchanged 99-review validation cohort.

This is a parent-only transfer baseline, not the project's 73-leaf classifier.
No downloads, provider calls, parameter training, or final-test stage exist here.
"""
import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import importlib.util
import math
import os
from pathlib import Path
import re
import sys
import time

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('steamgauge_parent_scoring', HERE / 'score_review_parent_polarity.py')
s = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(s)
SCHEMA = 'review-steamgauge-validation-v1'
POLICY_VERSION = 'steamgauge-mechanical-claims-parent-union-v1'
SUBJECTS = ('accessibility', 'atmosphere', 'audio', 'bugs', 'community', 'compatibility',
            'content', 'controls', 'difficulty', 'gameplay', 'genre', 'graphics',
            'language', 'licensing', 'mods', 'monetisation', 'multiplayer', 'offtopic',
            'performance', 'policy', 'price', 'story', 'tutorial', 'updates', 'verdict', 'vr')
# These are cross-taxonomy assumptions, fixed before seeing candidate predictions.
# Broad/ambiguous subjects deliberately have no invented project subaspect.
SUBJECT_PARENT = {
    'accessibility': 'USABILITY', 'atmosphere': None, 'audio': 'SOUND',
    'bugs': 'TECHNICAL', 'community': 'SOCIAL', 'compatibility': 'TECHNICAL',
    'content': 'CONTENT', 'controls': 'USABILITY', 'difficulty': 'BALANCE',
    'gameplay': 'GAMEPLAY', 'genre': None, 'graphics': 'GRAPHICS',
    'language': 'OPERATIONS', 'licensing': None, 'mods': 'CONTENT',
    'monetisation': 'MONETIZATION', 'multiplayer': 'SOCIAL', 'offtopic': None,
    'performance': 'TECHNICAL', 'policy': 'OPERATIONS', 'price': 'MONETIZATION',
    'story': 'STORY', 'tutorial': 'USABILITY', 'updates': 'OPERATIONS',
    'verdict': None, 'vr': None,
}
POLARITIES = ('praise', 'complaint', 'neutral')
MODEL_PINS = {
    'Aureliolo/game-review-reader': {
        'revision': 'c50298ecb7bc5dd5be74fe5af9f0a5a7daf9c696',
        'files': {
            'model.onnx': '885672915399ce06fe81fe7726647bc6d4768e1a7ce7af0b64f3ae33e2f96a76',
            'reader.json': 'ad8ac3836eb45eed07ec20eb2e6ca77f8a1acbb2c0f1ff38dc3be4c5f6af0a0e',
            'tokenizer.json': '917794ae198f6d09d709b56c8a1658a49136d0c6145b4b7fd0a4df27d37be952',
        },
    },
    'Aureliolo/game-review-reader-small': {
        'revision': 'cdaef258b8a2d848e131a5d355f676d11d8b34b4',
        'files': {
            'model.onnx': '9ae4fb5b2b7305b00f1c94bf2e59e24f5ddac4e4501653a8c50b0f06058c6d3d',
            'reader.json': '857a5c6f12bd736d516a6e0e8ee1cddc643bd71def9276152c19c8de30350a1c',
            'tokenizer.json': 'd24c9d96d2abb6c6fc871861908f062fa776d433a1446925bd4bfb467598b2a3',
        },
    },
}
MODEL_FILES = ('model.onnx', 'reader.json', 'tokenizer.json')


def file_hash(path):
    path = Path(path)
    if path.is_symlink() or any(p.is_symlink() for p in path.parents) or not path.is_file():
        raise ValueError('REGULAR_FILE_REQUIRED')
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def json_read(path, maximum=16 * 1024 * 1024):
    path = Path(path)
    file_hash(path)
    if path.stat().st_size > maximum:
        raise ValueError('BOUNDED_JSON_FILE_REQUIRED')
    return s.parse(path.read_text(encoding='utf-8-sig'))


def write_new(path, value):
    s._write_new(Path(path), (s.canonical(value) + '\n').encode('utf-8'))


def code_identity():
    return {p.name: file_hash(p) for p in (Path(__file__), HERE / 'score_review_parent_polarity.py')}


def load_cohort(reference, v1, taxonomy):
    """Read only READY, taxonomy and validation; never verify an entire dataset tree."""
    mapping, names = s.load_taxonomy(taxonomy)
    sealed = s.load_model(v1, 'V1', mapping, s.MODEL_ANCHORS)
    sealed_rows = [s.parse(line) for line in s.input_bytes(Path(v1) / 'model/validation_predictions.jsonl')
                   .decode('utf-8-sig').splitlines() if line.strip()]
    original_gold = {r['key']: r['gold'] for r in sealed_rows}
    dataset = Path(reference) / 'dataset'
    if file_hash(dataset / 'READY.json') != s.DATASET_SHA256:
        raise ValueError('PINNED_DATASET_CHANGED')
    ready = json_read(dataset / 'READY.json')
    meta = ready['metadata']
    if (meta.get('synthetic') is not False
            or meta.get('split_counts') != {'train': 794, 'validation': 99, 'test': 99}
            or meta.get('comparison_task') != 'text_only-v06'
            or meta.get('steam_in_model_input') is not False
            or file_hash(dataset / 'validation.jsonl') != ready['files'].get('validation.jsonl')):
        raise ValueError('REAL_TEXT_ONLY_VALIDATION_REQUIRED')
    path = dataset / 'validation.jsonl'
    if path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError('BOUNDED_VALIDATION_REQUIRED')
    rows = [s.parse(line) for line in path.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    identities, result = sealed['identities'], []
    if len(rows) != 99 or len({r['key'] for r in rows}) != 99 or {r['key'] for r in rows} != set(identities):
        raise ValueError('EXPECTED_UNCHANGED_99_VALIDATION_KEYS')
    for row in rows:
        text = row.get('text')
        known = identities[row['key']]
        task = row.get('task_eligibility', {})
        if (not isinstance(text, str) or not text.strip() or s.digest(text) != known['text_sha256']
                or sorted(row.get('labels', [])) != known['gold']
                or row.get('eligible') is not True
                or task.get('task') != 'text_only'
                or task.get('text_only_sentiment_eligible') is not True
                or task.get('metadata_supplied_to_model') is not False):
            raise ValueError('VALIDATION_BODY_GOLD_OR_ELIGIBILITY_CHANGED')
        result.append({'key': row['key'], 'text': text, 'text_sha256': known['text_sha256'],
                       'gold': original_gold[row['key']],
                       'gold_parent': sorted({mapping[label] for label in known['gold']})})
    identity = {'dataset_sha256': s.DATASET_SHA256,
                'validation_sha256': file_hash(path),
                'cohort_alignment_sha256': s.digest(s.canonical(identities)),
                'v1_inputs': sealed['public']['input_sha256']}
    return result, list(dict.fromkeys(mapping.values())), names, identity


def claim_spans(text):
    """Mechanical source spans; delimiters retained and no linguistic claims made."""
    start = 0
    spans = []
    for match in re.finditer(r'[.!?。！？\n]+', text):
        end = match.end()
        if text[start:end].strip():
            spans.append((start, end))
        start = end
    if text[start:].strip():
        spans.append((start, len(text)))
    if not spans:
        raise ValueError('NONEMPTY_REVIEW_REQUIRED')
    if any(not char.isspace() and not any(a <= i < b for a, b in spans)
           for i, char in enumerate(text)):
        raise ValueError('CLAIM_SEGMENTATION_LOST_SOURCE_CONTENT')
    return spans


def project_native(subject, polarity, accepted):
    if subject not in SUBJECT_PARENT or polarity not in POLARITIES or type(accepted) is not bool:
        raise ValueError('INVALID_NATIVE_DECISION')
    if not accepted:
        return None, 'ABSTAIN_CONFIDENCE'
    if polarity == 'neutral':
        return None, 'NEUTRAL'
    parent = SUBJECT_PARENT[subject]
    if parent is None:
        return None, 'UNMAPPED_SUBJECT'
    return parent + '::' + ('긍정' if polarity == 'praise' else '부정'), 'MAPPED'


def aggregate_review(row, decisions):
    counts = Counter(d['status'] for d in decisions)
    predicted = sorted({d['parent_label'] for d in decisions if d['parent_label'] is not None})
    # An empty thresholded result is an abstention, never certified no-opinion.
    status = 'PREDICTED' if predicted else 'NO_MAPPED_PREDICTION_ABSTENTION'
    return {'key': row['key'], 'text_sha256': row['text_sha256'], 'split': 'validation',
            'gold': row['gold'], 'predicted': predicted, 'status': status,
            'ok': True, 'error_code': None,
            'native_status_counts': dict(sorted(counts.items())), 'windows': len(decisions)}


@contextmanager
def inference_lock(path):
    path = Path(path)
    if not path.parent.is_dir() or path.is_symlink():
        raise ValueError('REGULAR_TRAINING_LOCK_PATH_REQUIRED')
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('EXISTING_TRAINING_OR_INFERENCE_LOCK_BUSY') from None
        yield
    finally:
        os.close(fd)


def private_output(out, sources):
    out = Path(out).absolute()
    repository = HERE.parent
    if (out.exists() or out.is_symlink() or any(p.is_symlink() for p in out.parents)
            or out.resolve().is_relative_to(repository)
            or any(out.resolve().is_relative_to(Path(p).resolve())
                   or Path(p).resolve().is_relative_to(out.resolve()) for p in sources)
            or not out.parent.is_dir()):
        raise ValueError('NEW_PRIVATE_OUTPUT_OUTSIDE_CODE_AND_INPUTS_REQUIRED')
    return out


def prepare(args):
    out = private_output(args.out, (args.reference, args.v1_run, args.model_dir))
    rows, labels, names, identity = load_cohort(args.reference, args.v1_run, args.taxonomy)
    model = Path(args.model_dir).absolute()
    pin = MODEL_PINS.get(args.model)
    if pin is None or args.revision != pin['revision']:
        raise ValueError('PINNED_STEAMGAUGE_REVISION_REQUIRED')
    hashes = {name: file_hash(model / name) for name in MODEL_FILES}
    if hashes != pin['files']:
        raise ValueError('PINNED_STEAMGAUGE_MODEL_FILES_CHANGED')
    reader = json_read(model / 'reader.json')
    validate_reader(reader)
    if not 1 <= args.threads <= 4 or not 1 <= args.batch_size <= reader['max_batch']:
        raise ValueError('BOUNDED_CPU_THREADS_AND_MODEL_BATCH_REQUIRED')
    config = {'schema': SCHEMA, 'created_at_utc': datetime.now(timezone.utc).isoformat(),
              'reference': str(Path(args.reference).absolute()),
              'v1_run': str(Path(args.v1_run).absolute()), 'taxonomy': str(Path(args.taxonomy).absolute()),
              'model_dir': str(model), 'model': args.model, 'revision': args.revision,
              'model_files': hashes, 'code_identity': code_identity(), 'input_identity': identity,
              'identities': {'dataset_sha256': s.DATASET_SHA256, 'taxonomy_sha256': s.TAXONOMY_SHA256,
                             'v1_ready_sha256': s.MODEL_ANCHORS['V1'],
                             'validation_sha256': identity['validation_sha256']},
              'parent_labels': labels, 'parent_names': names,
              'provider': args.provider, 'threads': args.threads, 'batch_size': args.batch_size,
              'lock': args.lock, 'policy_version': POLICY_VERSION,
              'subject_parent': SUBJECT_PARENT, 'review_count': len(rows),
              'source_mapping': {'policy_version': POLICY_VERSION, 'subject_parent': SUBJECT_PARENT,
                                 'unsupported_parents': ['CHARACTER']},
              'scoring_scope': 'parent_polarity_24', 'native_taxonomy': '26_subjects_3_polarities',
              'leaf_predictions_available': False, 'training_executed': False,
              'claim_max_tokens': 48, 'claim_overlap_tokens': 8,
              'headset_metadata_supplied': False,
              'synthetic': False, 'final_test_opened': False, 'api_requests': 0}
    config['source_mapping_sha256'] = s.digest(s.canonical(config['source_mapping']))
    out.mkdir(mode=0o700)
    write_new(out / 'run.json', config)
    write_new(out / 'READY.json', {'schema': SCHEMA, 'files': {'run.json': file_hash(out / 'run.json')}})
    return {'stage': 'prepare', 'status': 'PREPARED', 'reviews': len(rows),
            'parent_outputs': len(labels), 'model': args.model, 'revision': args.revision,
            'model_inference_executed': False, 'final_test_opened': False, 'api_requests': 0}


def check(out):
    config = json_read(Path(out) / 'run.json')
    ready = json_read(Path(out) / 'READY.json')
    if file_hash(Path(out) / 'run.json') != ready.get('files', {}).get('run.json'):
        raise ValueError('SEALED_STEAMGAUGE_RUN_CHANGED')
    if (config.get('schema') != SCHEMA or config.get('code_identity') != code_identity()
            or config.get('policy_version') != POLICY_VERSION or config.get('subject_parent') != SUBJECT_PARENT
            or config.get('source_mapping') != {'policy_version': POLICY_VERSION,
                'subject_parent': SUBJECT_PARENT, 'unsupported_parents': ['CHARACTER']}
            or config.get('source_mapping_sha256') != s.digest(s.canonical(config.get('source_mapping')))
            or config.get('final_test_opened') is not False or config.get('api_requests') != 0):
        raise ValueError('STEAMGAUGE_RUN_OR_CODE_CHANGED')
    if config['revision'] != MODEL_PINS[config['model']]['revision']:
        raise ValueError('PINNED_STEAMGAUGE_REVISION_REQUIRED')
    if config['model_files'] != MODEL_PINS[config['model']]['files']:
        raise ValueError('PINNED_STEAMGAUGE_MODEL_FILES_CHANGED')
    if {name: file_hash(Path(config['model_dir']) / name) for name in MODEL_FILES} != config['model_files']:
        raise ValueError('STEAMGAUGE_MODEL_FILES_CHANGED')
    rows, labels, names, identity = load_cohort(config['reference'], config['v1_run'], config['taxonomy'])
    four_identities = {'dataset_sha256': s.DATASET_SHA256, 'taxonomy_sha256': s.TAXONOMY_SHA256,
                       'v1_ready_sha256': s.MODEL_ANCHORS['V1'],
                       'validation_sha256': identity['validation_sha256']}
    if (identity != config['input_identity'] or labels != config['parent_labels']
            or names != config['parent_names'] or config['identities'] != four_identities):
        raise ValueError('STEAMGAUGE_VALIDATION_COHORT_CHANGED')
    validate_reader(json_read(Path(config['model_dir']) / 'reader.json'))
    return config, rows


def validate_reader(reader):
    # The actual pinned reader format is checked before creating ONNX sessions.
    if (not isinstance(reader, dict) or reader.get('max_tokens') != 128
            or not isinstance(reader.get('max_batch'), int) or reader['max_batch'] < 1
            or tuple(reader.get('subjects', [])) != SUBJECTS
            or reader.get('context') is not True or reader.get('mark') is not False
            or reader.get('prefix') is not False or reader.get('headset_marker') is not True
            or not isinstance(reader.get('thresholds'), list) or len(reader['thresholds']) != 26
            or not isinstance(reader.get('language_thresholds'), dict)
            or type(reader['language_thresholds'].get('koreana')) not in (int, float)
            or not 0 <= reader['language_thresholds']['koreana'] <= 1
            or any(v is not None and (type(v) not in (float, int) or not math.isfinite(v) or not 0 <= v <= 1)
                   for v in reader['thresholds'])):
        raise ValueError('UNSUPPORTED_STEAMGAUGE_READER_FORMAT')


def confidence_bar(reader, subject_index, language='koreana'):
    lines = reader.get('thresholds')
    subject = (lines[subject_index] if lines and subject_index < len(lines) else reader['threshold'])
    languages = reader.get('language_thresholds')
    language_bar = languages.get(language) if languages is not None else 0.
    return max(math.inf if subject is None else subject,
               math.inf if language_bar is None else language_bar)


def softmax_best(logits):
    if not logits or any(not math.isfinite(float(value)) for value in logits):
        raise ValueError('NONFINITE_OR_EMPTY_STEAMGAUGE_LOGITS')
    best = max(range(len(logits)), key=lambda i: logits[i])
    largest = logits[best]
    return best, 1. / sum(math.exp(float(v) - float(largest)) for v in logits)


def centred_context(offsets, at, end, budget=128):
    """Port of upstream centred(), using Python Unicode offsets instead of bytes."""
    if not offsets:
        raise ValueError('STEAMGAUGE_TOKEN_OFFSETS_REQUIRED')
    first = next((i for i, (_, b) in enumerate(offsets) if b > at), 0)
    last = next((i for i, (a, _) in enumerate(offsets) if a >= end), len(offsets))
    spare = max(0, budget - 2 * max(0, last - first) - 4) // 2
    return offsets[max(0, first - spare)][0], offsets[min(len(offsets), max(1, last + spare)) - 1][1]


def token_claim_spans(text, tokenizer, maximum=48, overlap=8):
    """Keep every source character; split overlong mechanical claims with overlap."""
    if not 0 <= overlap < maximum:
        raise ValueError('INVALID_CLAIM_OVERLAP')
    result = []
    for start, end in claim_spans(text):
        encoded = tokenizer.encode(text[start:end], add_special_tokens=False)
        offsets = encoded.offsets
        if not offsets:
            raise ValueError('STEAMGAUGE_CLAIM_HAS_NO_TOKENS')
        if len(encoded.ids) <= maximum:
            result.append((start, end))
            continue
        token_start = 0
        while token_start < len(offsets):
            stop = min(len(offsets), token_start + maximum)
            left = start if token_start == 0 else start + offsets[token_start][0]
            right = end if stop == len(offsets) else start + offsets[stop - 1][1]
            while stop > token_start + 1 and len(tokenizer.encode(text[left:right], add_special_tokens=False).ids) > maximum:
                stop -= 1
                right = start + offsets[stop - 1][1]
            if right <= left:
                raise ValueError('STEAMGAUGE_INVALID_TOKEN_OFFSETS')
            result.append((left, right))
            if stop == len(offsets):
                break
            token_start = max(token_start + 1, stop - overlap)
    if any(not char.isspace() and not any(a <= i < b for a, b in result)
           for i, char in enumerate(text)):
        raise ValueError('STEAMGAUGE_WINDOWS_LOST_SOURCE_CONTENT')
    return result


class Reader:
    """Pinned upstream input/threshold adapter. Imports only at inference time."""
    def __init__(self, config):
        import numpy as np
        import onnxruntime as ort
        import tokenizers
        self.np = np
        self.config = config
        self.meta = json_read(Path(config['model_dir']) / 'reader.json')
        validate_reader(self.meta)
        self.tokenizer = tokenizers.Tokenizer.from_file(str(Path(config['model_dir']) / 'tokenizer.json'))
        # Saved trainer padding/truncation must not erase offsets at review tails.
        self.tokenizer.no_padding()
        self.tokenizer.no_truncation()
        if config['provider'] not in ort.get_available_providers():
            raise ValueError('REQUESTED_ONNX_PROVIDER_UNAVAILABLE')
        options = ort.SessionOptions()
        options.intra_op_num_threads = config['threads']
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        self.session = ort.InferenceSession(str(Path(config['model_dir']) / 'model.onnx'),
                                            sess_options=options, providers=[config['provider']])
        self.providers = self.session.get_providers()
        self.batches_executed = 0
        if self.providers[0] != config['provider']:
            raise ValueError('REQUESTED_ONNX_PROVIDER_NOT_ACTIVE')
        if ({v.name for v in self.session.get_inputs()} != {'input_ids', 'attention_mask'}
                or not {'subject_logits', 'polarity_logits'} <= {v.name for v in self.session.get_outputs()}):
            raise ValueError('STEAMGAUGE_ONNX_CONTRACT_CHANGED')
        self.runtime = {'onnxruntime': ort.__version__, 'tokenizers': tokenizers.__version__,
                        'numpy': np.__version__, 'precision': 'published ONNX graph unchanged',
                        'input': 'claim + source-centred review context',
                        'threshold': 'max(published subject threshold, published koreana threshold)',
                        'polarity_order': list(POLARITIES), 'context_budget_tokens': 128,
                        'primary_claim_truncated': False, 'headset_metadata_supplied': False}
        padding = json_read(Path(config['model_dir']) / 'tokenizer.json')['padding']
        self.pad_id = padding.get('pad_id', 1) if isinstance(padding, dict) else 1

    def spans(self, text):
        return token_claim_spans(text, self.tokenizer, self.config['claim_max_tokens'],
                                self.config['claim_overlap_tokens'])

    def window_count(self, text):
        return len(self.spans(text))

    def encode_review(self, text):
        offsets = self.tokenizer.encode(text, add_special_tokens=False).offsets
        records = []
        for start, end in self.spans(text):
            a, b = centred_context(offsets, start, end)
            # Pair-edge normalization can make the centred token estimate slightly
            # optimistic. Trim only optional context; preserve the entire claim.
            a, b = min(a, start), max(b, end)
            encoded = self.tokenizer.encode(plain(text[start:end]), plain(text[a:b]), add_special_tokens=True)
            trimmed = False
            while len(encoded.ids) > self.meta['max_tokens'] and (a < start or b > end):
                trimmed = True
                if a < start:
                    a = next((x for x, _ in offsets if a < x <= start), start)
                if b > end:
                    b = next((y for _, y in reversed(offsets) if end <= y < b), end)
                encoded = self.tokenizer.encode(plain(text[start:end]), plain(text[a:b]), add_special_tokens=True)
            if len(encoded.ids) > self.meta['max_tokens']:
                raise ValueError('STEAMGAUGE_COMPLETE_CLAIM_PAIR_EXCEEDS_BUDGET')
            records.append({'claim_start': start, 'claim_end': end, 'context_start': a, 'context_end': b,
                            'context_trimmed_to_budget': trimmed, 'pair_tokens': len(encoded.ids),
                            'ids': encoded.ids, 'mask': encoded.attention_mask})
        return records

    def predict_review(self, text):
        records = self.encode_review(text)
        decisions = []
        for begin in range(0, len(records), self.config['batch_size']):
            batch = records[begin:begin + self.config['batch_size']]
            length = max(len(row['ids']) for row in batch)
            ids = self.np.asarray([r['ids'] + [self.pad_id] * (length - len(r['ids'])) for r in batch], dtype=self.np.int64)
            mask = self.np.asarray([r['mask'] + [0] * (length - len(r['mask'])) for r in batch], dtype=self.np.int64)
            subject, polarity = self.session.run(['subject_logits', 'polarity_logits'],
                                                {'input_ids': ids, 'attention_mask': mask})
            self.batches_executed += 1
            if subject.shape != (len(batch), 26) or polarity.shape != (len(batch), 3):
                raise ValueError('STEAMGAUGE_ONNX_OUTPUT_SHAPE_CHANGED')
            for row, subject_logits, polarity_logits in zip(batch, subject.tolist(), polarity.tolist()):
                best, confidence = softmax_best(subject_logits)
                polar, polarity_confidence = softmax_best(polarity_logits)
                bar = confidence_bar(self.meta, best)
                native_subject, native_polarity = self.meta['subjects'][best], POLARITIES[polar]
                parent, status = project_native(native_subject, native_polarity, confidence >= bar)
                decisions.append({k: v for k, v in row.items() if k not in ('ids', 'mask')} | {
                    'native_subject': native_subject, 'native_polarity': native_polarity,
                    'subject_confidence': confidence, 'polarity_confidence': polarity_confidence,
                    'published_subject_language_bar': bar if math.isfinite(bar) else None,
                    'accepted': confidence >= bar, 'parent_label': parent, 'status': status,
                    'offset_unit': 'Unicode code points', 'primary_claim_truncated': False})
        return decisions


def plain(text):
    """Upstream small-capitals folding; original evidence offsets stay untouched."""
    return text.translate(SMALL_CAPITALS)


# Apache-2.0 SteamGauge src/small-capitals.json, kept verbatim as character pairs.
SMALL_CAPITALS = str.maketrans(dict(zip('ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘꞯʀꜱᴛᴜᴠᴡʏᴢ', 'abcdefghijklmnopqrstuvwyz')))


def infer_stage(out, smoke=False, reader_factory=Reader):
    config, rows = check(out)
    destination = Path(out) / ('smoke' if smoke else 'run')
    if destination.exists():
        raise ValueError('STEAMGAUGE_STAGE_ALREADY_EXISTS_USE_NEW_RUN')
    if not smoke:
        smoke_root = Path(out) / 'smoke'
        if not (smoke_root / 'READY.json').is_file():
            raise ValueError('STEAMGAUGE_SMOKE_REQUIRED_BEFORE_ALL_99')
        smoke_ready = json_read(smoke_root / 'READY.json')
        if file_hash(smoke_root / 'report.json') != smoke_ready['files'].get('report.json'):
            raise ValueError('SEALED_STEAMGAUGE_SMOKE_CHANGED')
        smoke_report = json_read(smoke_root / 'report.json')
        if (smoke_report.get('run_sha256') != file_hash(Path(out) / 'run.json')
                or smoke_report.get('status') != 'PASS'):
            raise ValueError('STEAMGAUGE_SMOKE_RUN_CHANGED')
    with inference_lock(config['lock']):
        destination.mkdir(mode=0o700)
        # The claim deliberately remains after failure; no silent overwrite/retry.
        write_new(destination / 'CLAIM.json', {'run_sha256': file_hash(Path(out) / 'run.json'),
                                             'stage': 'smoke' if smoke else 'run'})
        start = time.monotonic()
        reader = reader_factory(config)
        selected = ([min(rows, key=lambda r: len(r['text'])), max(rows, key=lambda r: len(r['text']))]
                    if smoke else rows)
        if smoke and selected[0]['key'] == selected[-1]['key']:
            selected = selected[:1]
        predictions, native, window_count = [], [], 0
        inference_start = time.monotonic()
        for index, row in enumerate(selected, 1):
            try:
                decisions = reader.predict_review(row['text'])
                if not decisions:
                    raise ValueError('STEAMGAUGE_EMPTY_INFERENCE_NOT_NO_ASPECT')
                predictions.append(aggregate_review(row, decisions))
                native.append({'key': row['key'], 'text_sha256': row['text_sha256'],
                               'split': 'validation', 'decisions': decisions})
            except ValueError as exc:
                reason = str(exc)
                reason = reason if re.fullmatch(r'[A-Z][A-Z0-9_]{2,100}', reason) else 'STEAMGAUGE_REVIEW_FAILED'
                decisions = []
                predictions.append({'key': row['key'], 'text_sha256': row['text_sha256'],
                    'split': 'validation', 'gold': row['gold'], 'predicted': None,
                    'status': 'FAILED', 'ok': False, 'error_code': reason,
                    'native_status_counts': {}, 'windows': 0})
                native.append({'key': row['key'], 'text_sha256': row['text_sha256'],
                               'split': 'validation', 'decisions': None, 'error_code': reason})
            window_count += len(decisions)
            print(s.canonical({'stage': 'steamgauge_inference', 'reviews_completed': index,
                               'reviews_requested': len(selected), 'windows_completed': window_count}), flush=True)
        elapsed = time.monotonic() - inference_start
        successful = sum(r['ok'] for r in predictions)
        report = {'schema': SCHEMA, 'stage': 'smoke' if smoke else 'run',
                  'status': 'PASS' if successful == len(selected) else 'PARTIAL_FAILURE',
                  'condition': 'steamgauge_parent_transfer',
                  'reviews': len(selected), 'windows': window_count,
                  'planned_reviews': len(selected), 'successful_reviews': successful,
                  'failed_reviews': len(selected) - successful, 'coverage': successful / len(selected),
                  'code_identity': config['code_identity'],
                  'inference_seconds': elapsed, 'including_load_seconds': time.monotonic() - start,
                  'actual_providers': reader.providers, 'runtime': reader.runtime,
                  'model': {'model_id': config['model'], 'revision': config['revision']},
                  'model_files': config['model_files'],
                  'label_space': 'parent24',
                  'identities': config['identities'],
                  'source_mapping': config['source_mapping'],
                  'source_mapping_sha256': s.digest(s.canonical(config['source_mapping'])),
                  'unsupported_parents': ['CHARACTER'],
                  'policy_version': POLICY_VERSION, 'run_sha256': file_hash(Path(out) / 'run.json'),
                  'final_test_opened': False, 'api_requests': 0, 'training_executed': False,
                  'synthetic': False, 'mocked_engine': False,
                  'model_inference_executed': getattr(reader, 'batches_executed', 0) > 0,
                  'onnx_batches_executed': getattr(reader, 'batches_executed', 0),
                  'source_text_in_stdout': False, 'gpu_peak_memory_measured': False}
        if smoke:
            counts, unavailable = [], 0
            for row in rows:
                try:
                    counts.append(reader.window_count(row['text']))
                except ValueError:
                    unavailable += 1
            report['projected_all_99_inference_seconds'] = (
                elapsed / window_count * sum(counts) if not unavailable and successful == len(selected) and window_count else None)
            report['all_99_projected_windows'] = sum(counts) if not unavailable else None
            report['projection_unavailable_reviews'] = unavailable
            report['projection_limit'] = 'Two observed review lengths only; not a runtime guarantee.'
            report['inference_weights_saved'] = False
        else:
            for name, data in (('validation_predictions.jsonl', predictions), ('native_predictions.jsonl', native)):
                s._write_new(destination / name, ''.join(s.canonical(r) + '\n' for r in data).encode('utf-8'))
        write_new(destination / 'report.json', report)
        files = {p.name: file_hash(p) for p in destination.iterdir() if p.is_file()}
        write_new(destination / 'READY.json', {'schema': SCHEMA, 'files': files})
    return report


def score(out):
    config, cohort = check(out)
    source = Path(out) / 'run'
    ready = json_read(source / 'READY.json')
    for name in ('validation_predictions.jsonl', 'native_predictions.jsonl', 'report.json', 'CLAIM.json'):
        if file_hash(source / name) != ready['files'].get(name):
            raise ValueError('SEALED_STEAMGAUGE_INFERENCE_CHANGED')
    report = json_read(source / 'report.json')
    if report.get('reviews') != 99 or report.get('run_sha256') != file_hash(Path(out) / 'run.json'):
        raise ValueError('COMPLETE_ALL_99_STEAMGAUGE_INFERENCE_REQUIRED')
    rows = [s.parse(line) for line in (source / 'validation_predictions.jsonl').read_text().splitlines() if line.strip()]
    expected = {r['key']: r for r in cohort}
    if len(rows) != 99 or len({r['key'] for r in rows}) != 99 or {r['key'] for r in rows} != set(expected):
        raise ValueError('EXPECTED_UNCHANGED_99_VALIDATION_KEYS')
    for row in rows:
        known = expected[row['key']]
        if (row['text_sha256'] != known['text_sha256'] or row['gold'] != known['gold']
                or row['split'] != 'validation' or type(row.get('ok')) is not bool):
            raise ValueError('STEAMGAUGE_OUTPUT_IDENTITY_OR_LABEL_CHANGED')
        if row['ok']:
            if (not isinstance(row['predicted'], list) or len(set(row['predicted'])) != len(row['predicted'])
                    or not set(row['predicted']) <= set(config['parent_labels']) or row['error_code'] is not None):
                raise ValueError('INVALID_STEAMGAUGE_SUCCESS_ROW')
        elif row['predicted'] is not None or not isinstance(row['error_code'], str):
            raise ValueError('STEAMGAUGE_FAILURE_IS_NOT_EMPTY_PREDICTION')
    successful = [r for r in rows if r['ok']]
    if report['successful_reviews'] != len(successful) or report['coverage'] != len(successful) / 99:
        raise ValueError('STEAMGAUGE_COVERAGE_CHANGED')
    metrics = (s.metric_sets([set(expected[r['key']]['gold_parent']) for r in successful],
                            [set(r['predicted']) for r in successful], config['parent_labels'])
               if successful else None)
    result = {'schema': SCHEMA, 'condition': 'steamgauge_parent_transfer',
              'model': config['model'], 'revision': config['revision'], 'reviews': 99,
              'coverage': len(successful) / 99, 'parent_24': metrics if len(successful) == 99 else None,
              'success_subset_parent_24': metrics, 'leaf_146': None,
              'inference': report, 'model_files': config['model_files'],
              'input_identity': config['input_identity'], 'subject_parent': SUBJECT_PARENT,
              'empty_predicted_reviews_are_abstentions': True,
              'native_status_counts': dict(sum((Counter(r['native_status_counts']) for r in rows), Counter())),
              'limits': ['Different native taxonomy: parent-only cross-taxonomy transfer baseline.',
                         'No CHARACTER subject; ambiguous subjects are not mapped.',
                         'Thresholded empty predictions are not certified absence of opinions.',
                         'Repeated development validation; not final-test performance.',
                         'Mechanical segmentation and long-claim windows differ from human atomic claims.'],
              'final_test_opened': False, 'api_requests': 0, 'training_executed': False,
              'thresholds_tuned_on_validation': False, 'statistical_significance_claimed': False}
    dest = Path(out) / 'score'
    dest.mkdir(mode=0o700)
    write_new(dest / 'report.json', result)
    write_new(dest / 'READY.json', {'schema': SCHEMA, 'files': {'report.json': file_hash(dest / 'report.json')}})
    return {k: result[k] for k in ('condition', 'model', 'reviews', 'coverage', 'parent_24', 'final_test_opened')}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=('prepare', 'check', 'smoke', 'run', 'score'), required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--model-dir')
    parser.add_argument('--model', default='Aureliolo/game-review-reader')
    parser.add_argument('--revision', default=MODEL_PINS['Aureliolo/game-review-reader']['revision'])
    parser.add_argument('--reference', default='/data/youtopia-private/run-r3-sparse-e10-20261129')
    parser.add_argument('--v1-run', default=s.DEFAULT_RUNS['V1'])
    parser.add_argument('--taxonomy', default=str(HERE / 'taxonomy.json' if (HERE / 'taxonomy.json').is_file()
                                                else HERE.parent / 'ml/reviews/taxonomy.json'))
    parser.add_argument('--provider', choices=('CPUExecutionProvider', 'CUDAExecutionProvider'), default='CPUExecutionProvider')
    parser.add_argument('--threads', type=int, default=2)
    parser.add_argument('--batch-size', type=int, default=8)
    parser.add_argument('--lock', default='/data/youtopia-private/review-training.lock')
    args = parser.parse_args(argv)
    try:
        if args.stage == 'prepare':
            if not args.model_dir:
                raise ValueError('LOCAL_MODEL_DIRECTORY_REQUIRED')
            result = prepare(args)
        elif args.stage == 'check':
            config, rows = check(args.out)
            result = {'stage': 'check', 'status': 'INPUTS_VERIFIED_INFERENCE_NOT_PROBED',
                      'reviews': len(rows), 'model': config['model'], 'final_test_opened': False, 'api_requests': 0}
        elif args.stage in ('smoke', 'run'):
            result = infer_stage(args.out, args.stage == 'smoke')
        else:
            result = score(args.out)
        print(s.canonical(result), flush=True)
        return 0
    except Exception as exc:
        reason = str(exc)
        safe = reason if re.fullmatch(r'[A-Z][A-Z0-9_]{2,100}', reason) else 'STEAMGAUGE_VALIDATION_FAILED'
        print('STEAMGAUGE_FAILED: ' + safe, file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
