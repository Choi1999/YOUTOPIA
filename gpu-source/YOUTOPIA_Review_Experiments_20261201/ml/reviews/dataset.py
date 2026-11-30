"""Freeze human gold, exclusion registry, tokenizer policy, and game-held-out splits."""
import random
import unicodedata
from pathlib import Path
from .common import digest, fingerprint, read, rows, seal, verify, write, write_rows, file_hash
from .contract import POLICY, labels, taxonomy, validate, training_policy
from .taxonomy import require_frozen_taxonomy


def check_registry(registry):
    if registry.get('complete') is not True or not registry.get('source_ref', '').strip():
        raise ValueError('PILOT_REGISTRY_INCOMPLETE')
    if registry.get('schema') != 'pilot-reference-registry-v2':
        raise ValueError('PILOT_REGISTRY_MIGRATION_REQUIRED')
    batches = registry['batches']
    inventory = registry.get('inventory', [])
    required = {batch['id']: batch['expected_count'] for batch in inventory}
    if (not inventory or len(required) != len(inventory) or len({b['id'] for b in batches}) != len(batches)
            or {b['id']: b['expected_count'] for b in batches} != required):
        raise ValueError('PILOT_BATCH_INVENTORY_INCOMPLETE')
    for batch in inventory:
        checksum = batch.get('source_sha256')
        if (type(batch['expected_count']) is not int or batch['expected_count'] < 1
                or not isinstance(checksum, str) or len(checksum) != 64
                or any(c not in '0123456789abcdef' for c in checksum)):
            raise ValueError('PILOT_SOURCE_INVENTORY_INVALID')
    if not registry.get('synthetic', False):
        from .pilot_v06 import PINNED_PILOT_SHA256, PINNED_KEYSET_SHA256, PINNED_BODYSET_SHA256
        source = next((batch for batch in inventory if batch['id'] == 'guideline-pilot-v0.6'), None)
        if source is None or source['expected_count'] != 100 or source['source_sha256'] != PINNED_PILOT_SHA256:
            raise ValueError('PINNED_V06_PILOT_EXCLUSION_REQUIRED')
        batch = next(batch for batch in batches if batch['id'] == 'guideline-pilot-v0.6')
        if fingerprint(sorted(batch['keys'])) != PINNED_KEYSET_SHA256:
            raise ValueError('PINNED_V06_PILOT_EXCLUSION_KEYS_CHANGED')
        reference = batch.get('reference_bodies', [])
        if (not isinstance(reference, list) or len(reference) != 100
                or any(not isinstance(r, dict) for r in reference)
                or {r.get('key') for r in reference} != set(batch['keys'])
                or any(not isinstance(r.get('text'), str) or not r['text'].strip()
                       or digest(r['text']) != r.get('text_sha256') for r in reference)
                or fingerprint(sorted([{'key': r['key'], 'text_sha256': r['text_sha256']} for r in reference],
                                      key=lambda r: r['key'])) != PINNED_BODYSET_SHA256):
            raise ValueError('PINNED_V06_PILOT_REFERENCE_BODIES_CHANGED')
    all_keys = []
    for batch in batches:
        if not batch.get('id') or len(batch['keys']) != batch['expected_count']:
            raise ValueError('PILOT_BATCH_COUNT_MISMATCH')
        all_keys.extend(batch['keys'])
    if len(set(all_keys)) != len(all_keys) or any(not isinstance(k, str) or k.count(':') != 1 for k in all_keys):
        raise ValueError('PILOT_REGISTRY_DUPLICATE_OR_INVALID_KEY')
    return set(all_keys)


def normalized(text):
    return ' '.join(unicodedata.normalize('NFC', text).split())


def reference_pilot_matches(workbench, registry):
    """Find copied reference bodies even under different IDs; do not claim semantics.

    Real builds validate the pinned body's exact hash set in check_registry.
    Normalization and similarity here are solely exclusion screening, never
    destructive preprocessing of raw texts or transfer of reference labels.
    """
    from sklearn.feature_extraction.text import TfidfVectorizer
    references = [normalized(row['text']) for batch in registry['batches']
                  for row in batch.get('reference_bodies', [])]
    if not references or not workbench:
        return {}
    exact = set(references); matches = {}
    candidates = []
    for row in workbench:
        if normalized(row['text']) in exact:
            matches[row['key']] = 'REFERENCE_PILOT_BODY_EXCLUDED'
        else:
            candidates.append(row)
    if not candidates:
        return matches
    texts = [normalized(row['text']) for row in candidates]
    # Fitting exclusion screening over candidate/reference bodies uses no gold
    # labels and cannot leak vocabulary into any learned classifier artifact.
    vectorizer = TfidfVectorizer(analyzer='char', ngram_range=(3, 5))
    try:
        matrix = vectorizer.fit_transform([*references, *texts])
    except ValueError as exc:
        if 'empty vocabulary' not in str(exc):
            raise
        return matches  # short strings were already checked exactly
    reference_matrix = matrix[:len(references)]
    candidate_matrix = matrix[len(references):]
    for start in range(0, len(candidates), 128):
        similarity = (candidate_matrix[start:start + 128] @ reference_matrix.T).tocoo()
        for i, score in zip(similarity.row, similarity.data):
            if score >= .97:
                matches[candidates[start + i]['key']] = 'NEAR_REFERENCE_PILOT_BODY_HELD'
    return matches


def audit(records, ledger, tax=None):
    tax = taxonomy(tax)
    if not isinstance(records, list) or not isinstance(ledger, list):
        raise ValueError('AUDIT_LISTS_REQUIRED')
    workbench, errors = [], []
    decisions = {}
    for entry in ledger:
        if not isinstance(entry, dict):
            return [], [{'key': None, 'reason': 'APPROVAL_OBJECT_REQUIRED'}]
        identity = tuple(entry.get(field) for field in ('key', 'scope', 'text_sha256', 'scope_sha256'))
        if identity in decisions and decisions[identity] != entry:
            return [], [{'key': entry.get('key'), 'reason': 'CONFLICTING_APPROVAL_LEDGER_ENTRIES'}]
        decisions[identity] = entry
    seen = set()
    for record in records:
        if not isinstance(record, dict):
            errors.append({'key': None, 'reason': 'RECORD_OBJECT_REQUIRED'})
            continue
        try:
            if record.get('key') in seen:
                raise ValueError('DUPLICATE_REVIEW_NEEDS_ADJUDICATION')
            seen.add(record.get('key'))
            workbench.append(validate(record, ledger, tax))
        except (ValueError, KeyError, TypeError) as exc:
            errors.append({'key': record.get('key'), 'reason': str(exc)})
    return workbench, errors


def split_games(workbench, seed):
    games = sorted({r['appid'] for r in workbench})
    if len(games) < 5:
        raise ValueError('AT_LEAST_FIVE_GAMES_REQUIRED_NO_ROW_SPLIT_FALLBACK')
    random.Random(seed).shuffle(games)
    count = max(1, round(len(games) * .2))
    groups = {'test': set(games[:count]), 'validation': set(games[count:count * 2]),
              'train': set(games[count * 2:])}
    return {split: [r for r in workbench if r['appid'] in ids] for split, ids in groups.items()}


def check_leakage(splits):
    """Exact and high-similarity text checks; NOT a claim of semantic deduplication."""
    from sklearn.feature_extraction.text import TfidfVectorizer
    names, texts, keys = [], [], []
    for split, records in splits.items():
        for record in records:
            names.append(split)
            texts.append(normalized(record['text']))
            keys.append(record['key'])
    seen = {}
    for index, text in enumerate(texts):
        if text in seen:
            raise ValueError('DUPLICATE_BODY_NEEDS_ADJUDICATION')
        seen[text] = index
    matrix = TfidfVectorizer(analyzer='char', ngram_range=(3, 5)).fit_transform(texts)
    for start in range(0, len(texts), 128):
        similarity = (matrix[start:start + 128] @ matrix.T).tocoo()
        for i, j, score in zip(similarity.row, similarity.col, similarity.data):
            i += start
            if i < j and names[i] != names[j] and score >= .97:
                raise ValueError('NEAR_DUPLICATE_CROSS_SPLIT_NEEDS_ADJUDICATION')


def build(source, approvals, registry_path, base, destination, max_tokens=256, seed=42, taxonomy_path=None):
    from transformers import AutoConfig, AutoTokenizer
    registry = read(registry_path)
    tax = taxonomy(taxonomy_path)
    if tax.get('guideline_version') == 'v1.3.2' and not registry.get('synthetic', False):
        raise ValueError('USE_IMPORT_R3_FOR_CURRENT_REVIEWED_EXPORT_NOT_LEGACY_EXCLUSIONS')
    require_frozen_taxonomy(tax, registry.get('synthetic', False))
    excluded = check_registry(registry)
    base_meta = verify(base)
    if base_meta.get('synthetic', False) != registry.get('synthetic', False):
        raise ValueError('SYNTHETIC_REAL_INPUT_MISMATCH')
    if type(max_tokens) is not int or not 8 <= max_tokens <= 512:
        raise ValueError('INVALID_INPUT_TOKEN_LIMIT')
    tokenizer = AutoTokenizer.from_pretrained(base, local_files_only=True, trust_remote_code=False)
    config = AutoConfig.from_pretrained(base, local_files_only=True, trust_remote_code=False)
    if max_tokens > config.max_position_embeddings:
        raise ValueError('INPUT_LIMIT_EXCEEDS_ENCODER_CAPACITY')
    workbench, errors = audit(read(source)['records'], rows(approvals), tax)
    if errors:
        raise ValueError('INVALID_SOURCE_RECORDS; run audit for private details')
    reference_matches = reference_pilot_matches(workbench, registry)
    included = []
    for record in workbench:
        if record['key'] in excluded:
            record['reasons'].append('REFERENCE_PILOT_EXCLUDED')
        if record['key'] in reference_matches:
            record['reasons'].append(reference_matches[record['key']])
        tokens = tokenizer(record['text'], add_special_tokens=True, truncation=False)['input_ids']
        record['token_count'] = len(tokens)
        if len(tokens) > max_tokens:
            record['reasons'].append('LONG_BODY_HELD_NO_TRUNCATION')
        record['eligible'] = not record['reasons']
        if record['eligible']:
            included.append(record)
    splits = split_games(included, seed)
    check_leakage(splits)
    target = Path(destination)
    target.mkdir(parents=True, exist_ok=False)
    write(target / 'taxonomy.json', tax)
    write_rows(target / 'workbench.jsonl', workbench)
    for split, records in splits.items():
        write_rows(target / (split + '.jsonl'), records)
    summary = {
        'input_reviews': len(workbench), 'eligible_reviews': len(included),
        'linked_human_opinion_confirmations': sum(r['human_review_evidence_count'] for r in workbench),
        'unlinked_review_confirmation_reviews': sum('REVIEW_CONFIRMATION_UNLINKED' in r['reasons'] for r in workbench),
        'note': 'Unlinked confirmations do not mean the user never reviewed these opinions.',
        'excluded': [{'key': r['key'], 'reasons': r['reasons']} for r in workbench if not r['eligible']],
    }
    write(target / 'audit.json', summary)
    metadata = {
        'contract': 'review-training-v06', 'taxonomy_sha256': fingerprint(tax), 'taxonomy': tax,
        'classification_unit': 'leaf_id', 'comparison_task': 'text_only-v06',
        'policy_sha256': fingerprint(POLICY), 'labels': labels(tax), 'label_schema_sha256': fingerprint(labels(tax)), 'seed': seed,
        'label_to_id_sha256': fingerprint({label: i for i, label in enumerate(labels(tax))}),
        'preprocessing_version': 'preserved-review-body-v1',
        'input_scope': {'body': 'clean_text', 'offset_unit': 'Unicode code points',
                        'excluded_spans_retained': True, 'steam_metadata_in_input': False, 'truncate': False},
        'synthetic': registry.get('synthetic', False), 'base_sha256': file_hash(Path(base) / 'READY.json'),
        'base': base_meta, 'max_tokens': max_tokens, 'steam_in_model_input': False,
        'taxonomy_source_file_sha256': file_hash(taxonomy_path or Path(__file__).parent / 'taxonomy.json'),
        'source_sha256': file_hash(source), 'approvals_sha256': file_hash(approvals),
        'pilot_registry_sha256': file_hash(registry_path),
        'split_counts': {key: len(value) for key, value in splits.items()},
        'game_counts': {key: len({r['appid'] for r in value}) for key, value in splits.items()},
        'dedup': 'reference exact/char3..5 cosine >= .97 hold; NFC whitespace exact + cross-split char3..5 cosine >= .97 block; no semantic guarantee',
    }
    seal(target, metadata)
    return summary


def load(root, split):
    metadata = verify(root)
    if metadata.get('contract') != 'review-training-v06' or metadata.get('classification_unit') != 'leaf_id':
        raise ValueError('LEGACY_COARSE_DATASET_REQUIRES_REBUILD')
    tax = taxonomy(read(Path(root) / 'taxonomy.json'))
    require_frozen_taxonomy(tax, metadata['synthetic'])
    if (metadata['taxonomy'] != tax or metadata['labels'] != labels(tax)
            or metadata['label_schema_sha256'] != fingerprint(labels(tax))
            or metadata.get('label_to_id_sha256') != fingerprint({label: i for i, label in enumerate(labels(tax))})
            or metadata['policy_sha256'] != fingerprint(training_policy(metadata)) or metadata['taxonomy_sha256'] != fingerprint(tax)):
        raise ValueError('DATASET_CONTRACT_CHANGED')
    if metadata.get('source_format') == 'youtopia-training-export-r3':
        from .r3 import validate_metadata
        validate_metadata(metadata)
    records = rows(Path(root) / (split + '.jsonl'))
    if not records or len(records) != metadata['split_counts'][split]:
        raise ValueError('EMPTY_OR_CHANGED_SPLIT')
    if (metadata.get('comparison_task') != 'text_only-v06' or metadata.get('steam_in_model_input') is not False
            or any(row.get('eligible') is not True
                   or row.get('task_eligibility', {}).get('task') != 'text_only'
                   or row.get('task_eligibility', {}).get('text_only_sentiment_eligible') is not True
                   or row.get('task_eligibility', {}).get('metadata_supplied_to_model') is not False
                   for row in records)):
        raise ValueError('TEXT_ONLY_DATASET_CONTAINS_INELIGIBLE_TASK')
    return records, metadata
