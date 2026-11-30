"""Pinned public auxiliary tasks. Target text is used for exclusion only.

NLI/whole-review sentiment labels never become the project's leaf/polarity gold.
No network access, tokenizer fitting, model training, or final-test inference here.
"""
from collections import Counter, defaultdict
from pathlib import Path
import random
import shutil

from .common import digest, file_hash, fingerprint, read, rows, seal, verify, write, write_rows
from .dataset import normalized

SCHEMA = 'review-auxiliary-dataset-v1'
NLI_LABELS = {'entailment': 0, 'neutral': 1, 'contradiction': 2}
SOURCE_FILES = {
    'steam': {
        'README.md': 'e0d2e7bef38ec14b83e48b98ac953acd890ed0fd5c2f059bcd7d9a1ab268a740',
        'sentiment/README.md': 'aeab09a799aaded60b68f5fc0b301eb92443f92bcac9cb7a59e14070f59fd78c',
        'sentiment/steam.txt': '5c5438a1c8c819127e57735101331a9ba67a40c0ccb85ca25cbd12f19ae15fe8',
    },
    'nli': {
        'README.md': '1f87facecc35feabf8ad25ecd2eda75bab8ea3ad074569b5239b4d57197ea059',
        'klue_benchmark/klue-nli-v1.1/klue-nli-v1.1_train.json':
            '8d32e7e4ff97804a23f277fee8740f1341ac82e1c0c7b34f1be21952e4813996',
        'klue_benchmark/klue-nli-v1.1/klue-nli-v1.1_dev.json':
            '0699db82be17766b26e199864e6260443e17ec6e91d1870e876419e388f245b1',
    },
}
SOURCES = {
    'steam': {'repository': 'bab2min/corpus', 'revision': '62f3097b6c6974cecda5571f2cd2b64aa3b7f01e',
              'license': 'Public Domain', 'url': 'https://github.com/bab2min/corpus/tree/master/sentiment'},
    'nli': {'repository': 'KLUE-benchmark/KLUE', 'revision': '3efd98708a40ff49251fddde35453f8fbb11f536',
            'license': 'CC-BY-SA-4.0', 'url': 'https://github.com/KLUE-benchmark/KLUE'},
}
SCREENING = {'normalization': 'NFC-whitespace-v1', 'near_method': 'character-5gram-set-jaccard',
             'near_threshold': .9, 'near_minimum_characters': 20,
             'target_labels_used': False, 'semantic_overlap_checked': False,
             'target_scope': 'complete source inventory, including excluded target reviews'}
RECORD_FIELDS = {'key', 'text', 'text_pair', 'label', 'text_sha256', 'pair_sha256', 'group_sha256'}


def _source(root, task, synthetic):
    marker = root / 'synthetic-source.json'
    if marker.exists():
        if (not synthetic or read(marker) != {'schema': 'review-auxiliary-synthetic-source-v1',
                                             'synthetic': True, 'task': task}):
            raise ValueError('SYNTHETIC_AUXILIARY_SOURCE_REQUIRES_SYNTHETIC_TARGET')
        hashes = {name: file_hash(root / name) for name in SOURCE_FILES[task]}
        return {'repository': 'synthetic-test-only', 'revision': 'synthetic-v1',
                'license': 'synthetic-test-only', 'synthetic': True, 'files_sha256': hashes}
    hashes = {}
    for relative, expected in SOURCE_FILES[task].items():
        path = root / relative
        if path.is_symlink() or not path.resolve().is_relative_to(root) or file_hash(path) != expected:
            raise ValueError('PINNED_AUXILIARY_SOURCE_CHANGED')
        hashes[relative] = expected
    return {**SOURCES[task], 'synthetic': False, 'files_sha256': hashes}


def _grams(text):
    return {text[i:i + 5] for i in range(len(text) - 4)}


def target_matches(texts, protected):
    """Return exact and near row indices; no labels or target token vocabulary used.

    Sparse columns contain only reference grams, but Jaccard denominators count
    ALL candidate grams. Otherwise unrelated text appended to a copied prefix
    could be incorrectly treated as an almost-identical review.
    """
    import numpy as np
    from scipy.sparse import csr_matrix
    values = [normalized(text) for text in texts]
    references = {normalized(text) for text in protected}
    exact = {i for i, text in enumerate(values) if text in references}
    refs = [_grams(text) for text in sorted(references) if len(text) >= SCREENING['near_minimum_characters']]
    near = set()
    if not refs:
        return exact, near
    vocabulary = {gram: i for i, gram in enumerate(sorted(set().union(*refs)))}

    def matrix(sets):
        indices, indptr = [], [0]
        for grams in sets:
            indices.extend(sorted(vocabulary[g] for g in grams if g in vocabulary))
            indptr.append(len(indices))
        return csr_matrix((np.ones(len(indices), dtype=np.float32),
                           np.asarray(indices, dtype=np.int32), np.asarray(indptr, dtype=np.int32)),
                          shape=(len(sets), len(vocabulary)))

    reference_matrix = matrix(refs).T.tocsr()
    reference_sizes = np.asarray([len(grams) for grams in refs])
    candidates = [i for i, text in enumerate(values)
                  if i not in exact and len(text) >= SCREENING['near_minimum_characters']]
    for start in range(0, len(candidates), 500):
        batch = candidates[start:start + 500]
        sets = [_grams(values[i]) for i in batch]
        overlap = (matrix(sets) @ reference_matrix).tocoo()
        unions = np.asarray([len(g) for g in sets])[overlap.row] + reference_sizes[overlap.col] - overlap.data
        matched = overlap.row[overlap.data / unions >= SCREENING['near_threshold']]
        near.update(batch[int(i)] for i in matched)
    return exact, near


def _record(key, text, text_pair, label):
    return {'key': key, 'text': text, 'text_pair': text_pair, 'label': label,
            'text_sha256': digest(text), 'pair_sha256': fingerprint([text, text_pair]),
            'group_sha256': digest(normalized(text))}


def _steam(source, protected, seed, limit):
    groups = defaultdict(list)
    counts = Counter()
    for number, line in enumerate((source / 'sentiment/steam.txt').read_text(encoding='utf-8').splitlines(), 1):
        parts = line.split('\t', 1)
        if len(parts) != 2 or parts[0] not in ('0', '1') or not parts[1].strip():
            raise ValueError('INVALID_STEAM_AUXILIARY_ROW')
        label, text = int(parts[0]), parts[1]
        counts[label] += 1
        groups[normalized(text)].append(_record('steam:' + str(number), text, None, label))
    conflicts = {text for text, group in groups.items() if len({r['label'] for r in group}) != 1}
    texts = list(groups)
    exact, near = target_matches(texts, protected)
    blocked = conflicts | {texts[i] for i in exact | near}
    eligible = [group[0] for text, group in groups.items() if text not in blocked]
    by_label = {label: [r for r in eligible if r['label'] == label] for label in (0, 1)}
    if any(len(group) < limit // 2 for group in by_label.values()):
        raise ValueError('INSUFFICIENT_CLEAN_STEAM_ROWS_FOR_FROZEN_LIMIT')
    rng = random.Random(seed)
    train, validation = [], []
    per_label = limit // 2
    validation_per_label = max(1, per_label // 20)
    for label in (0, 1):
        rng.shuffle(by_label[label])
        selected = by_label[label][:per_label]
        validation.extend(selected[:validation_per_label])
        train.extend(selected[validation_per_label:])
    rng.shuffle(train); rng.shuffle(validation)
    audit = {'raw_rows': sum(counts.values()), 'raw_label_counts': dict(counts),
             'normalized_unique_texts': len(groups), 'repeated_rows': sum(len(g) - 1 for g in groups.values()),
             'conflicting_text_groups': len(conflicts),
             'conflicting_rows': sum(len(groups[t]) for t in conflicts),
             'exact_target_overlap_groups': len(exact), 'near_target_overlap_groups': len(near),
             'usable_unique_texts': len(eligible),
             'usable_label_counts': dict(Counter(r['label'] for r in eligible)),
             'selected_rows': limit, 'validation_fraction_per_class': 'floor(n/20), minimum 1',
             'split_policy': 'seeded stratified sampling of unique normalized text groups',
             'game_identity_available': False, 'game_overlap_verified': False}
    return {'train': train, 'validation': validation}, audit


def _nli(source, protected):
    records = {}; raw_counts = {}; all_keys = set()
    for split, suffix in (('train', 'train'), ('validation', 'dev')):
        path = source / f'klue_benchmark/klue-nli-v1.1/klue-nli-v1.1_{suffix}.json'
        original = read(path)
        if not isinstance(original, list):
            raise ValueError('INVALID_NLI_AUXILIARY_ROWS')
        records[split] = []
        raw_counts[split] = len(original)
        for row in original:
            if (not isinstance(row, dict) or row.get('gold_label') not in NLI_LABELS
                    or not isinstance(row.get('premise'), str) or not row['premise'].strip()
                    or not isinstance(row.get('hypothesis'), str) or not row['hypothesis'].strip()
                    or not isinstance(row.get('guid'), str) or not row['guid'] or row['guid'] in all_keys):
                raise ValueError('INVALID_NLI_AUXILIARY_ROW')
            all_keys.add(row['guid'])
            records[split].append(_record('nli:' + row['guid'], row['premise'], row['hypothesis'],
                                          NLI_LABELS[row['gold_label']]))
    pair_groups = defaultdict(list)
    for split, values in records.items():
        for row in values:
            pair_groups[(normalized(row['text']), normalized(row['text_pair']))].append(row)
    conflict_premises = {normalized(pair[0]) for pair, group in pair_groups.items()
                         if len({r['label'] for r in group}) > 1}
    all_rows = [r for values in records.values() for r in values]
    components = [text for row in all_rows for text in (row['text'], row['text_pair'])]
    exact, near = target_matches(components, protected)
    matched_groups = {all_rows[i // 2]['group_sha256'] for i in exact | near}
    conflict_groups = {digest(text) for text in conflict_premises}
    result = {}; duplicates = {}; discarded = {}
    for split, values in records.items():
        unique = {}; discarded[split] = 0
        for row in values:
            pair = normalized(row['text']), normalized(row['text_pair'])
            if row['group_sha256'] in matched_groups | conflict_groups:
                discarded[split] += 1
                continue
            unique.setdefault(pair, row)
        duplicates[split] = len(values) - discarded[split] - len(unique)
        result[split] = list(unique.values())
    validation_groups = {r['group_sha256'] for r in result['validation']}
    crossed = [r for r in result['train'] if r['group_sha256'] in validation_groups]
    result['train'] = [r for r in result['train'] if r['group_sha256'] not in validation_groups]
    audit = {'raw_rows': raw_counts, 'duplicate_pairs_removed': duplicates,
             'conflicting_pair_groups': sum(len({r['label'] for r in g}) > 1 for g in pair_groups.values()),
             'conflicting_premise_groups_removed': len(conflict_groups),
             'exact_target_overlap_components': len(exact), 'near_target_overlap_components': len(near),
             'target_overlap_premise_groups_removed': len(matched_groups), 'discarded_rows': discarded,
             'train_rows_removed_for_validation_premise_overlap': len(crossed),
             'split_policy': 'original dev preserved; remove complete contaminated/shared premise groups from train',
             'game_identity_available': False, 'game_overlap_verified': False}
    return result, audit


def prepare(source_dir, target_dataset, destination, task='nli', seed=42, steam_limit=20000):
    """Prepare one task outside the repository without changing the r3 dataset."""
    if task not in SOURCES or type(seed) is not int or not 0 <= seed <= 2**32 - 1:
        raise ValueError('INVALID_AUXILIARY_TASK_OR_SEED')
    if type(steam_limit) is not int or steam_limit < 40 or steam_limit % 2:
        raise ValueError('EVEN_STEAM_LIMIT_AT_LEAST_40_REQUIRED')
    repository = Path(__file__).resolve().parents[2]
    source, target, destination = map(lambda p: Path(p).resolve(), (source_dir, target_dataset, destination))
    if (any(path.is_relative_to(repository) for path in (source, target, destination))
            or destination.is_relative_to(source) or source.is_relative_to(destination)
            or destination.is_relative_to(target) or target.is_relative_to(destination)):
        raise ValueError('AUXILIARY_AND_TARGET_DATA_MUST_BE_SEPARATE_PRIVATE_DIRECTORIES')
    if destination.exists():
        raise FileExistsError('DESTINATION_ALREADY_EXISTS')
    target_metadata = verify(target)
    from .r3 import SOURCE_FORMAT, validate_metadata
    if target_metadata.get('source_format') != SOURCE_FORMAT:
        raise ValueError('FROZEN_REVIEWED_R3_TARGET_REQUIRED')
    validate_metadata(target_metadata)
    inventory_path = target / 'source-inventory.jsonl'
    if file_hash(inventory_path) != target_metadata['source_inventory_sha256']:
        raise ValueError('TARGET_INVENTORY_CHANGED')
    protected = []
    for row in rows(inventory_path):
        text = row.get('raw_text')
        if not isinstance(text, str) or not text.strip() or digest(text) != row.get('text_sha256'):
            raise ValueError('INVALID_TARGET_REFERENCE_TEXT')
        protected.append(text)
    if not protected:
        raise ValueError('COMPLETE_TARGET_INVENTORY_REQUIRED')
    synthetic = target_metadata['synthetic']
    provenance = _source(source, task, synthetic)
    values, audit = (_nli(source, protected) if task == 'nli'
                     else _steam(source, protected, seed, steam_limit))
    if any(not part for part in values.values()):
        raise ValueError('EMPTY_CLEAN_AUXILIARY_SPLIT')
    screening = {**SCREENING, 'protected_target_rows': len(protected),
                 'protected_target_inventory_sha256': file_hash(inventory_path)}
    metadata = {'schema': SCHEMA, 'task': task, 'class_count': 3 if task == 'nli' else 2,
                'label_to_id': NLI_LABELS if task == 'nli' else {'negative': 0, 'positive': 1},
                'input_mode': 'pair' if task == 'nli' else 'single',
                'target_dataset_sha256': file_hash(target / 'READY.json'),
                'base_sha256': target_metadata['base_sha256'], 'seed': seed, 'synthetic': synthetic,
                'counts': {split: len(part) for split, part in values.items()}, 'source': provenance,
                'screening': screening, 'game_overlap_verified': False}
    audit.update({'schema': SCHEMA, 'task': task, 'source': provenance, 'screening': screening,
                  'target_dataset_sha256': metadata['target_dataset_sha256'],
                  'counts': metadata['counts'], 'training_executed': False,
                  'target_labels_used': False, 'final_test_inference_performed': False})
    destination.mkdir(parents=True)
    for split, part in values.items():
        write_rows(destination / (split + '.jsonl'), part)
    shutil.copyfile(source / 'README.md', destination / 'SOURCE_README.md')
    if task == 'steam':
        shutil.copyfile(source / 'sentiment/README.md', destination / 'SOURCE_DATA_README.md')
    write(destination / 'audit.json', audit)
    seal(destination, metadata)
    load_auxiliary(destination, 'train')
    return audit


def load_auxiliary(root, split):
    if split not in ('train', 'validation'):
        raise ValueError('AUXILIARY_HAS_NO_FINAL_TEST_SPLIT')
    root = Path(root)
    metadata = verify(root)
    task = metadata.get('task')
    if (metadata.get('schema') != SCHEMA or task not in SOURCES
            or metadata.get('class_count') != (3 if task == 'nli' else 2)
            or metadata.get('input_mode') != ('pair' if task == 'nli' else 'single')
            or metadata.get('label_to_id') != (NLI_LABELS if task == 'nli' else {'negative': 0, 'positive': 1})
            or {k: metadata.get('screening', {}).get(k) for k in SCREENING} != SCREENING):
        raise ValueError('AUXILIARY_CONTRACT_CHANGED')
    loaded = {}; keys = set(); groups = {}
    for name in ('train', 'validation'):
        loaded[name] = rows(root / (name + '.jsonl'))
        if not loaded[name] or len(loaded[name]) != metadata['counts'].get(name):
            raise ValueError('AUXILIARY_SPLIT_COUNT_CHANGED')
        pairs = set(); groups[name] = set()
        for row in loaded[name]:
            pair = row.get('text_pair')
            if (set(row) != RECORD_FIELDS or not isinstance(row.get('key'), str) or not row['key']
                    or row['key'] in keys or not isinstance(row.get('text'), str) or not row['text'].strip()
                    or (task == 'nli' and (not isinstance(pair, str) or not pair.strip()))
                    or (task == 'steam' and pair is not None)
                    or type(row.get('label')) is not int or not 0 <= row['label'] < metadata['class_count']
                    or row.get('text_sha256') != digest(row['text'])
                    or row.get('pair_sha256') != fingerprint([row['text'], pair])
                    or row.get('group_sha256') != digest(normalized(row['text']))):
                raise ValueError('INVALID_AUXILIARY_RECORD')
            identity = normalized(row['text']), normalized(pair) if pair is not None else None
            if identity in pairs:
                raise ValueError('DUPLICATE_AUXILIARY_TEXT_OR_PAIR')
            pairs.add(identity); keys.add(row['key']); groups[name].add(row['group_sha256'])
    if groups['train'] & groups['validation']:
        raise ValueError('AUXILIARY_PREMISE_OR_TEXT_GROUP_LEAKAGE')
    return loaded[split], metadata
