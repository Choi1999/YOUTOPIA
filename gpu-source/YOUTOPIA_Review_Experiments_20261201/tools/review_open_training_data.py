"""Read only pinned human train794 and validation99, never final-test members."""
import importlib.util
from pathlib import Path
import unicodedata

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('open_training_parent_score', HERE / 'score_review_parent_polarity.py')
s = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(s)
SCHEMA = 'review-open-human-training-inputs-v1'


def _read(dataset, name, limit=64 * 1024 * 1024):
    if name not in ('READY.json', 'train.jsonl', 'validation.jsonl'):
        raise ValueError('TRAIN_VALIDATION_ONLY_READ_POLICY')
    path = Path(dataset).absolute() / name
    if (path.is_symlink() or any(p.is_symlink() for p in path.parents)
            or not path.is_file() or path.stat().st_size > limit):
        raise ValueError('REGULAR_BOUNDED_TRAINING_INPUT_REQUIRED')
    return path.read_bytes()


def _projection(row):
    return {k: row[k] for k in ('key', 'text', 'text_sha256', 'gold', 'split')}


def _normal_hash(text):
    value = ''.join(unicodedata.normalize('NFKC', text).casefold().split())
    return s.digest(value)


def _rows(payload, split, mapping):
    result, seen = [], set()
    for line in payload.decode('utf-8-sig').splitlines():
        if not line.strip():
            continue
        row = s.parse(line)
        text, key, gold = row.get('text'), row.get('key'), row.get('labels')
        appid = row.get('appid')
        game = str(appid) if type(appid) in (int, str) else ''
        task = row.get('task_eligibility', {})
        if (not isinstance(key, str) or not key or key in seen
                or not isinstance(text, str) or not text.strip()
                or row.get('text_sha256') != s.digest(text)
                or row.get('eligible') is not True
                or task.get('task') != 'text_only'
                or task.get('text_only_sentiment_eligible') is not True
                or task.get('metadata_supplied_to_model') is not False
                or row.get('split', split) != split
                or not game.isascii() or not game.isdigit() or int(game) <= 0):
            raise ValueError('APPROVED_TEXT_ONLY_SPLIT_INPUT_REQUIRED')
        s._label_set(gold, set(mapping))
        seen.add(key)
        result.append({'key': key, 'text': text, 'text_sha256': row['text_sha256'],
                       'gold': gold, 'split': split, 'appid': str(int(game))})
    return result


def load_human_training(reference_dataset, validation_rows, mapping, require_real=True, expected_dataset=None):
    """Return (train rows, identity); caller keeps its sealed validation unchanged.

    expected_dataset is injectable only for synthetic fixtures. Dataset READY binds
    the preserved human-export approval lineage, without reopening raw inventory.
    """
    expected_dataset = expected_dataset or s.DATASET_SHA256
    if require_real and expected_dataset != s.DATASET_SHA256:
        raise ValueError('PINNED_REAL_DATASET_REQUIRED')
    ready_bytes = _read(reference_dataset, 'READY.json')
    if s.digest(ready_bytes) != expected_dataset:
        raise ValueError('PINNED_HUMAN_DATASET_CHANGED')
    ready = s.parse(ready_bytes.decode('utf-8-sig'))
    metadata = ready.get('metadata', {})
    if (metadata.get('split_counts') != {'train': 794, 'validation': 99, 'test': 99}
            or metadata.get('comparison_task') != 'text_only-v06'
            or metadata.get('steam_in_model_input') is not False
            or set(metadata.get('labels', [])) != set(mapping)
            or len(metadata.get('labels', [])) != len(mapping)
            or (require_real and metadata.get('synthetic') is not False)):
        raise ValueError('PINNED_TEXT_ONLY_HUMAN_SPLITS_REQUIRED')
    raw = {split: _read(reference_dataset, split + '.jsonl') for split in ('train', 'validation')}
    for split, payload in raw.items():
        if s.digest(payload) != ready.get('files', {}).get(split + '.jsonl'):
            raise ValueError('SEALED_HUMAN_SPLIT_CHANGED')
    rows = {split: _rows(payload, split, mapping) for split, payload in raw.items()}
    if len(rows['train']) != 794 or len(rows['validation']) != 99 or len(validation_rows) != 99:
        raise ValueError('EXACT_HUMAN_794_AND_VALIDATION_99_REQUIRED')
    expected = {r['key']: r for r in rows['validation']}
    if len({r.get('key') for r in validation_rows}) != 99 or {r.get('key') for r in validation_rows} != set(expected):
        raise ValueError('BASELINE_VALIDATION_KEYS_CHANGED')
    for caller in validation_rows:
        old = expected[caller['key']]
        if any(caller.get(k) != old[k] for k in ('key', 'text', 'text_sha256', 'gold')):
            raise ValueError('BASELINE_VALIDATION_BODY_OR_GOLD_CHANGED')
    for field in ('key', 'appid'):
        if {r[field] for r in rows['train']} & {r[field] for r in rows['validation']}:
            raise ValueError('HUMAN_TRAIN_VALIDATION_GROUP_OVERLAP')
    if {_normal_hash(r['text']) for r in rows['train']} & {_normal_hash(r['text']) for r in rows['validation']}:
        raise ValueError('HUMAN_TRAIN_VALIDATION_TEXT_OVERLAP')
    train = [_projection(r) for r in rows['train']]
    validation = [_projection(r) for r in rows['validation']]
    identity = {'schema': SCHEMA, 'dataset_sha256': expected_dataset,
                'train_sha256': s.digest(raw['train']), 'validation_sha256': s.digest(raw['validation']),
                'train_reviews': 794, 'validation_reviews': 99,
                'train_projection_sha256': s.digest(s.canonical(train)),
                'validation_projection_sha256': s.digest(s.canonical(validation)),
                'labels_sha256': s.digest(s.canonical(metadata['labels'])),
                'final_test_opened': False, 'ai_silver_used': False}
    return train, identity
