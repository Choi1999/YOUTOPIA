"""Release AI silver using frozen identities; never opens gold test/inventory.

No package code is imported or executed. All source files remain unchanged.
The separate private policy binds the known error-key receipt and whole-review
exclusions; semantic correctness and human approval are never manufactured.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import shutil
import unicodedata

SCHEMA = 'review-ai-silver-release-v1'
FORBIDDEN = {'test.jsonl', 'source-inventory.jsonl', 'reviews_001_1000.jsonl'}
CONTRACT_FILES = ('contract/taxonomy.json', 'contract/GUIDELINES_KO.md',
                  'contract/education_effect_exclusion_v1.json',
                  'contract/training_role_policy_v1.json', 'contract/label_schema.json')


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode('utf-8')).hexdigest()


def _pairs(values):
    result = {}
    for key, value in values:
        if key in result:
            raise ValueError('DUPLICATE_JSON_FIELD')
        result[key] = value
    return result


def _parse(value):
    def reject(_):
        raise ValueError('NONFINITE_JSON')
    return json.loads(value, object_pairs_hook=_pairs, parse_constant=reject)


def _regular(path):
    path = Path(path)
    if path.name in FORBIDDEN:
        raise ValueError('FORBIDDEN_GOLD_TEST_OR_INVENTORY_READ')
    if path.is_symlink() or not path.is_file():
        raise ValueError('REGULAR_INPUT_FILE_REQUIRED')
    return path


def file_hash(path):
    result = hashlib.sha256()
    with _regular(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def read(path):
    return _parse(_regular(path).read_text(encoding='utf-8-sig'))


def rows(path):
    return [_parse(line) for line in _regular(path).read_text(encoding='utf-8-sig').splitlines() if line.strip()]


def write(path, value):
    Path(path).write_text(canonical(value) + '\n', encoding='utf-8')


def write_rows(path, values):
    Path(path).write_text(''.join(canonical(value) + '\n' for value in values), encoding='utf-8')


def _sha(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def member(root, relative):
    root = Path(root).resolve()
    relative = Path(relative)
    if relative.is_absolute() or not relative.parts or '..' in relative.parts:
        raise ValueError('UNSAFE_INPUT_MEMBER')
    path = root / relative
    if (not path.resolve().is_relative_to(root)
            or any((root / part).is_symlink() for part in relative.parents)):
        raise ValueError('UNSAFE_INPUT_MEMBER')
    return _regular(path)


def _used(root, relative):
    ready = read(member(root, 'READY.json'))
    expected = ready.get('files', {}).get(relative)
    path = member(root, relative)
    if not _sha(expected) or file_hash(path) != expected:
        raise ValueError('USED_REFERENCE_FILE_HASH_MISMATCH:' + relative)
    return path


def normalized_hash(text):
    normalized = ''.join(c for c in unicodedata.normalize('NFKC', text).lower() if c.isalnum())
    return digest(normalized)


def _package_manifest(package, expected):
    path = member(package, 'SHA256SUMS')
    if not _sha(expected) or file_hash(path) != expected:
        raise ValueError('PINNED_PACKAGE_MANIFEST_CHANGED')
    files = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        checksum, relative = line.split('  ', 1)
        if relative in files or not _sha(checksum) or file_hash(member(package, relative)) != checksum:
            raise ValueError('PACKAGE_FILE_HASH_MISMATCH:' + relative)
        files[relative] = checksum
    if not files:
        raise ValueError('EMPTY_PACKAGE_MANIFEST')
    actual = {str(path.relative_to(package)) for path in Path(package).rglob('*')
              if path.is_file() and path.name != 'SHA256SUMS'}
    if actual != set(files):
        raise ValueError('PACKAGE_MANIFEST_FILE_SET_MISMATCH')
    return files


def _gold_state(package, gold, reference, lock, policy):
    """Bind protected TEST identities through the original, already-frozen manifest.

    Test and merged files themselves are deliberately NOT opened or rehashed.
    Active train/validation bytes and static contracts are checked directly.
    """
    ready = read(member(reference / 'dataset', 'READY.json'))
    metadata = ready['metadata']
    manifest_path = member(gold, 'manifest.json')
    if file_hash(manifest_path) != metadata.get('source_manifest_sha256'):
        raise ValueError('FROZEN_R3_SOURCE_MANIFEST_CHANGED')
    source_manifest = read(manifest_path)
    entries = {}
    for item in source_manifest.get('files', []):
        name = item['path']
        if name in entries or not _sha(item.get('sha256')):
            raise ValueError('INVALID_GOLD_SOURCE_MANIFEST')
        entries[name] = item['sha256']
    protected = lock.get('protected_source_files_sha256', {})
    if (not protected or any(entries.get(name) != value for name, value in protected.items())
            or protected != policy['pinned_criteria']['protected_source_files_sha256']):
        raise ValueError('PROTECTED_GOLD_MANIFEST_IDENTITY_MISMATCH')
    contracts = lock.get('package_contract_files_sha256', {})
    if (set(contracts) != set(CONTRACT_FILES)
            or contracts != policy['pinned_criteria']['package_contract_files_sha256']):
        raise ValueError('PINNED_CONTRACT_LOCK_MISMATCH')
    for name, expected in contracts.items():
        source_name = 'dataset/label_schema.json' if name == 'contract/label_schema.json' else name
        if (protected.get(source_name) != expected or file_hash(member(package, name)) != expected
                or file_hash(member(gold, source_name)) != expected):
            raise ValueError('FROZEN_CRITERIA_FILE_MISMATCH:' + name)
    schema = read(member(package, 'contract/label_schema.json'))
    labels = [label.replace('::POSITIVE', '::긍정').replace('::NEGATIVE', '::부정') for label in schema['labels']]
    if (metadata.get('source_format') != 'youtopia-training-export-r3'
            or metadata.get('labels') != labels
            or metadata.get('label_schema_sha256') != digest(canonical(labels))
            or metadata.get('label_to_id_sha256') != digest(canonical({s: i for i, s in enumerate(labels)}))
            or schema.get('label_to_id') != {s: i for i, s in enumerate(schema['labels'])}):
        raise ValueError('GOLD_LABEL_SCHEMA_OR_ORDER_CHANGED')
    tax = read(member(package, 'contract/taxonomy.json'))
    if metadata.get('taxonomy') != tax:
        raise ValueError('GOLD_TAXONOMY_CHANGED')
    loaded = {}; keys = set(); games = {}
    for split in ('train', 'validation'):
        name = f'dataset/{split}.jsonl'
        original_path = member(gold, name)
        if file_hash(original_path) != protected.get(name):
            raise ValueError('ORIGINAL_GOLD_TRAIN_VALIDATION_CHANGED')
        original = rows(original_path)
        active = rows(_used(reference / 'dataset', split + '.jsonl'))
        if len(original) != len(active) or len(active) != metadata['split_counts'][split]:
            raise ValueError('GOLD_SPLIT_COUNT_CHANGED')
        games[split] = set(); loaded[split] = active
        for previous, current in zip(original, active):
            translated = [l.replace('::POSITIVE', '::긍정').replace('::NEGATIVE', '::부정') for l in previous['labels']]
            if (any(current.get(k) != previous.get(k) for k in ('key', 'appid', 'text', 'text_sha256'))
                    or current.get('labels') != translated or current['key'] in keys
                    or digest(current['text']) != current['text_sha256']):
                raise ValueError('GOLD_ACTIVE_ROW_PROJECTION_CHANGED')
            keys.add(current['key']); games[split].add(str(current['appid']))
    if games['train'] & games['validation']:
        raise ValueError('GOLD_TRAIN_VALIDATION_GAME_OVERLAP')
    if not metadata.get('synthetic') and (len(labels) != 146 or metadata['split_counts'] != {'train': 794, 'validation': 99, 'test': 99}):
        raise ValueError('ORIGINAL_R3_SPLITS_REQUIRED')
    return metadata, loaded, games, file_hash(reference / 'dataset/READY.json')


def _receipt(policy_path, spec):
    if not isinstance(spec, dict) or not _sha(spec.get('sha256')):
        raise ValueError('PINNED_RECEIPT_REQUIRED')
    path = member(policy_path.parent, spec['path'])
    if file_hash(path) != spec['sha256']:
        raise ValueError('PINNED_RECEIPT_CHANGED')
    return read(path)


def _error_gate(policy_path, policy, key_file, expected, validation, blocked):
    actual_hash = file_hash(key_file)
    if not _sha(expected) or expected != policy.get('expected_error37_keys_sha256') or actual_hash != expected:
        raise ValueError('KNOWN_ERROR37_KEY_FILE_CHANGED')
    keys = [line.strip() for line in _regular(key_file).read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    if len(keys) != 37 or len(set(keys)) != 37 or any(not re.fullmatch(r'\d+:\d+', key) for key in keys):
        raise ValueError('EXACT_37_DISTINCT_KEYS_REQUIRED')
    by_key = {row['key']: row for row in validation}
    if not set(keys) <= set(by_key):
        raise ValueError('KNOWN_ERROR37_NOT_IN_FROZEN_VALIDATION')
    receipt = _receipt(policy_path, policy['collector_receipt'])
    identities = receipt.get('case_identities', [])
    if (receipt.get('schema') != 'review-known-error37-collector-receipt-v1'
            or receipt.get('error37_keys_sha256') != expected or receipt.get('case_count') != 37
            or len(identities) != 37 or {r.get('key') for r in identities} != set(keys)
            or receipt.get('identity_join_source_sha256') != policy['source_identities']['existing1000_identity_index_sha256']
            or receipt.get('new_inference') is not False or receipt.get('final_test_opened') is not False):
        raise ValueError('KNOWN_ERROR37_COLLECTOR_RECEIPT_MISMATCH')
    for identity in identities:
        row = by_key[identity['key']]
        original = blocked[identity['key']]
        if (identity.get('text_sha256') != row['text_sha256']
                or identity.get('text_sha256') != original['text_sha256']
                or str(identity.get('appid')) != str(row['appid'])
                or identity.get('key') != f"{identity.get('appid')}:{identity.get('review_id')}"):
            raise ValueError('KNOWN_ERROR37_IDENTITY_JOIN_MISMATCH')
    source_audit = _receipt(policy_path, policy['source_audit_receipt'])
    if (source_audit.get('error37_exact_keys_supplied_and_verified') is not True
            or source_audit.get('error37_key_file_sha256') != expected
            or source_audit.get('error37_key_overlap') != 0
            or source_audit.get('holdout34_game_overlap') != 0
            or source_audit.get('final_test_rows_read') is not False
            or source_audit.get('r3_source_inventory_read') is not False):
        raise ValueError('PRIOR_SOURCE_AUDIT_RECEIPT_MISMATCH')
    return set(keys), receipt, source_audit


def _span(spec, text):
    if isinstance(spec, str):
        start = text.find(spec)
        if not spec or start < 0 or text.find(spec, start + 1) >= 0:
            raise ValueError('MISSING_OR_AMBIGUOUS_SOURCE_EVIDENCE')
        value = spec
    elif isinstance(spec, dict):
        start, value = spec.get('start'), spec.get('text')
    else:
        raise ValueError('INVALID_SOURCE_EVIDENCE_SPEC')
    if (type(start) is not int or not isinstance(value, str) or not value
            or start < 0 or text[start:start + len(value)] != value):
        raise ValueError('INVALID_SOURCE_EVIDENCE_OFFSET')
    return {'text': value, 'start': start, 'end': start + len(value)}


def _verified_decision(package, row, package_files, cache):
    generation = row.get('generation', {})
    name = generation.get('shard_decision_file', '')
    if not re.fullmatch(r'decisions/shard_\d+\.json', name) or name not in package_files:
        raise ValueError('PINNED_DECISION_SHARD_REQUIRED')
    verification_name = name.replace('decisions/', 'verification/', 1)
    if verification_name not in package_files:
        raise ValueError('PINNED_VERIFICATION_SHARD_REQUIRED')
    for path in (name, verification_name):
        if path not in cache:
            values = read(member(package, path))
            if not isinstance(values, list):
                raise ValueError('DECISION_SHARD_ARRAY_REQUIRED')
            mapping = {v['index']: v for v in values}
            if len(mapping) != len(values):
                raise ValueError('DUPLICATE_DECISION_OR_VERIFIER_INDEX')
            cache[path] = mapping
    original = cache[name].get(row['index'])
    verification = cache[verification_name].get(row['index'])
    if (not isinstance(original, dict) or not isinstance(verification, dict)
            or original.get('key') != row['key'] or verification != row.get('verification')
            or verification.get('key') != row['key']
            or verification.get('reviewed_decision_sha256') != digest(canonical(original))
            or generation.get('original_decision_sha256') != digest(canonical(original))
            or not verification.get('reviewer_agent')
            or verification['reviewer_agent'] == generation.get('annotator_agent')):
        raise ValueError('DECISION_VERIFIER_PROVENANCE_MISMATCH')
    if verification.get('verdict') not in ('PASS', 'REVISE'):
        raise ValueError('SILVER_SEMANTIC_REVIEW_NOT_PASSED')
    effective = verification.get('replacement') if verification.get('replacement') is not None else original
    if (verification['verdict'] == 'REVISE' and verification.get('replacement') is None
            or effective.get('key') != row['key'] or effective.get('index') != row['index']
            or generation.get('decision_sha256') != digest(canonical(effective))
            or effective.get('status') != row['analysis_status'] or effective.get('unresolved', [])):
        raise ValueError('FINAL_DECISION_REPLACEMENT_MISMATCH')
    expected = []
    for opinion in effective.get('opinions', []):
        if not isinstance(opinion, list) or len(opinion) != 6:
            raise ValueError('INVALID_SOURCE_OPINION')
        leaf, polarity, target, evidence, detail, scope = opinion
        expected.append({'leaf_id': leaf, 'polarity': polarity, 'target': target,
                         'detail': detail, 'scope': scope, 'evidence': [_span(evidence, row['text'])]})
    annotations = row.get('annotations')
    if not isinstance(annotations, list) or len(annotations) != len(expected):
        raise ValueError('ANNOTATION_DECISION_PROJECTION_MISMATCH')
    ids = set(); identities = set()
    for annotation, projected in zip(annotations, expected):
        if (any(annotation.get(key) != value for key, value in projected.items())
                or not isinstance(annotation.get('id'), str) or not annotation['id'] or annotation['id'] in ids
                or any(not isinstance(annotation.get(k), str) or not annotation[k].strip() for k in ('target', 'detail'))):
            raise ValueError('ANNOTATION_DECISION_PROJECTION_MISMATCH')
        identity = canonical({k: annotation[k] for k in ('leaf_id', 'polarity', 'target', 'evidence')})
        if identity in identities:
            raise ValueError('DUPLICATE_OPINION_IDENTITY')
        ids.add(annotation['id']); identities.add(identity)
    excluded = [{**_span(spec, row['text']), 'reason': reason,
                 'retain_in_model_input': True, 'span_negative_training_eligible': False}
                for spec, reason in effective.get('exclusions', [])]
    if excluded != row.get('excluded_spans', []) or effective.get('reason', '') != row.get('decision_reason', ''):
        raise ValueError('EXCLUSION_OR_DECISION_REASON_PROJECTION_MISMATCH')
    return len(expected), sum(len(a['evidence']) for a in expected), len(excluded)


def _source_evidence(package, package_files):
    relative = 'source_evidence/selected_review_responses.jsonl'
    if relative not in package_files:
        raise ValueError('SELECTED_STEAM_SOURCE_EVIDENCE_REQUIRED')
    values = rows(member(package, relative))
    mapping = {r['key']: r for r in values}
    if len(mapping) != len(values):
        raise ValueError('DUPLICATE_ORIGINAL_SOURCE_IDENTITY')
    return mapping


def release(package, gold_root, reference_run, error37_keys, output_dir,
            error37_sha256, release_policy):
    package, gold, reference, key_file, output, policy_path = map(lambda p: Path(p).resolve(),
        (package, gold_root, reference_run, error37_keys, output_dir, release_policy))
    repository = Path(__file__).resolve().parents[1]
    if output.exists():
        raise FileExistsError('SILVER_OUTPUT_ALREADY_EXISTS')
    if (output.is_relative_to(repository) or any(output.is_relative_to(p) or p.is_relative_to(output)
            for p in (package, gold, reference, policy_path.parent, key_file))):
        raise ValueError('SILVER_OUTPUT_MUST_NOT_OVERLAP_INPUTS_OR_CODE')
    policy = read(policy_path)
    if (policy.get('schema') != 'review-silver-release-policy-v1'
            or policy.get('human_reviewed') is not False or policy.get('label_origin') != 'AI_AUTOLABELED_SILVER'
            or policy.get('exclusion_only_policy') is not True or policy.get('gold_labels_changed') is not False):
        raise ValueError('EXCLUSION_ONLY_SILVER_RELEASE_POLICY_REQUIRED')
    package_files = _package_manifest(package, policy.get('package_manifest_sha256'))
    required = {'contract_lock.json', 'SUMMARY.json', 'silver_labels_pending_split_gate.jsonl',
                'exclusions/existing_1000.keys_and_hashes.jsonl', 'exclusions/holdout_games.json', *CONTRACT_FILES}
    if not required <= set(package_files) or file_hash(package / 'contract_lock.json') != policy.get('contract_lock_sha256'):
        raise ValueError('PINNED_PACKAGE_RELEASE_MEMBERS_REQUIRED')
    summary = read(package / 'SUMMARY.json')
    if summary.get('stage') != 'ANNOTATED_AND_SEPARATELY_REVIEWED':
        raise ValueError('ANNOTATED_PACKAGE_REQUIRED')
    lock = read(package / 'contract_lock.json')
    metadata, gold_rows, games, dataset_hash = _gold_state(package, gold, reference, lock, policy)
    source_ids = policy.get('source_identities', {})
    bound_files = {'existing1000_identity_index_sha256': 'exclusions/existing_1000.keys_and_hashes.jsonl',
                   'holdout34_games_sha256': 'exclusions/holdout_games.json',
                   'source_accepted_silver_sha256': 'silver_labels_pending_split_gate.jsonl',
                   'source_all_annotations_sha256': 'auto_annotations_all.jsonl'}
    if any(package_files.get(name) != source_ids.get(key) for key, name in bound_files.items()):
        raise ValueError('PRIOR_UNLABELED_SOURCE_IDENTITIES_CHANGED')
    blocked_rows = rows(member(package, 'exclusions/existing_1000.keys_and_hashes.jsonl'))
    blocked = {r['key']: r for r in blocked_rows}
    if len(blocked) != len(blocked_rows) or not blocked or (not metadata.get('synthetic') and len(blocked) != 1000):
        raise ValueError('COMPLETE_EXISTING_GOLD_IDENTITY_INDEX_REQUIRED')
    for split in ('train', 'validation'):
        for row in gold_rows[split]:
            if blocked.get(row['key'], {}).get('text_sha256') != row['text_sha256']:
                raise ValueError('GOLD_IDENTITY_INDEX_JOIN_MISMATCH')
    errors, collector, source_audit = _error_gate(policy_path, policy, key_file, error37_sha256,
                                                gold_rows['validation'], blocked)
    blocked_games = {str(x) for x in read(member(package, 'exclusions/holdout_games.json'))['appid']}
    if not games['validation'] <= blocked_games or blocked_games & games['train']:
        raise ValueError('HELDOUT_GAME_REGISTRY_MISMATCH')
    if not metadata.get('synthetic') and len(blocked_games) != 34:
        raise ValueError('EXPECTED_34_HELDOUT_GAMES_REQUIRED')
    evidence = _source_evidence(package, package_files)
    candidates = rows(member(package, 'silver_labels_pending_split_gate.jsonl'))
    if (len(candidates) != policy.get('expected_source_silver_count')
            or len(candidates) != summary.get('semantic_check_passed')
            or source_audit.get('original_input_rows_exactly_matched') != summary.get('actual_annotations')
            or len(evidence) != summary.get('actual_annotations')):
        raise ValueError('SILVER_SOURCE_COUNTS_CHANGED')
    exclusions = policy.get('exclusions', [])
    excluded = {e['key']: e for e in exclusions}
    if len(excluded) != len(exclusions) or any(e.get('label_changes') is not None or e.get('new_human_approval') is not False
           or not isinstance(e.get('reason'), str) or not e['reason'].strip() or not _sha(e.get('text_sha256')) for e in exclusions):
        raise ValueError('WHOLE_REVIEW_EXCLUSION_POLICY_REQUIRED')
    if not metadata.get('synthetic') and (len(candidates) != 5674 or len(exclusions) != 2
                                       or policy.get('expected_released_count') != 5672):
        raise ValueError('EXPECTED_RELEASE_POLICY_COUNTS_REQUIRED')
    labels = metadata['labels']; english = {l.replace('::긍정', '::POSITIVE').replace('::부정', '::NEGATIVE'): l for l in labels}
    blocked_ids = {str(r['review_id']) for r in blocked_rows}
    blocked_hashes = {r['text_sha256'] for r in blocked_rows}
    blocked_normalized = {r['normalized_text_sha256'] for r in blocked_rows}
    seen = set(); seen_hashes = set(); seen_normalized = set(); matched_exclusions = set()
    output_rows = []; origin_rows = []; withheld = []; cache = {}; span_counts = [0, 0, 0]
    for row in candidates:
        key = row.get('key'); appid = row.get('appid'); review_id = row.get('review_id')
        if (type(appid) is not int or appid <= 0 or not isinstance(review_id, str)
                or not re.fullmatch(r'\d+', review_id) or key != f'{appid}:{review_id}'
                or type(row.get('index')) is not int or not isinstance(row.get('text'), str) or not row['text'].strip()):
            raise ValueError('INVALID_SILVER_REVIEW_IDENTITY_OR_TEXT')
        text = row['text']; text_hash = digest(text); normalized = normalized_hash(text)
        if (key in errors or key in blocked or review_id in blocked_ids or key in seen
                or text_hash in blocked_hashes | seen_hashes or normalized in blocked_normalized | seen_normalized
                or str(appid) in blocked_games or str(appid) not in games['train']):
            raise ValueError('DUPLICATE_OR_HELDOUT_SILVER_REVIEW')
        seen.add(key); seen_hashes.add(text_hash); seen_normalized.add(normalized)
        if (row.get('text_sha256') != text_hash or row.get('human_reviewed') is not False
                or row.get('learning_eligible') is not False or row.get('label_origin') != 'AI_AUTOLABELED_SILVER'
                or row.get('semantic_correctness_proven') is not False or row.get('semantic_export_eligible') is not True
                or row.get('taxonomy_version') != lock.get('taxonomy_version')
                or row.get('guideline_version') != lock.get('guideline_version')
                or row.get('analysis_status') not in ('ANALYZABLE', 'NO_IN_SCOPE_EVALUATION')
                or row.get('language_scope') != 'IN_SCOPE_KOREAN' or row.get('unresolved_opinions') != []
                or row.get('automatic_checks', {}).get('separate_semantic_review') != 'PASS'):
            raise ValueError('SILVER_REVIEW_NOT_COMPLETE_OR_MACHINE_PROVENANCE_CHANGED')
        generation = row.get('generation', {})
        if (generation.get('exact_model_id') is not None or generation.get('model_id_status') != 'NOT_EXPOSED_BY_RUNTIME'
                or generation.get('external_provider_api_call') is not False
                or generation.get('taxonomy_sha256') != lock['package_contract_files_sha256']['contract/taxonomy.json']
                or generation.get('guidelines_sha256') != lock['package_contract_files_sha256']['contract/GUIDELINES_KO.md']
                or generation.get('actual_protocol_sha256') != package_files.get('instructions/ACTUAL_ANNOTATION_PROTOCOL_KO.md')):
            raise ValueError('SILVER_GENERATION_PROVENANCE_CHANGED')
        original = evidence.get(key, {})
        api = original.get('original_review', {})
        source = row.get('source', {})
        if (str(api.get('recommendationid')) != review_id or api.get('review') != text
                or original.get('original_snapshot_sha256') != source.get('raw_sha256')
                or original.get('original_review_array_index') != source.get('review_array_index')
                or source.get('bundled_review_key') != key
                or source.get('bundled_review_evidence') != 'source_evidence/selected_review_responses.jsonl'):
            raise ValueError('ORIGINAL_STEAM_ITEM_JOIN_MISMATCH')
        counts = _verified_decision(package, row, package_files, cache)
        span_counts = [a + b for a, b in zip(span_counts, counts)]
        projected = sorted({a['leaf_id'] + '::' + a['polarity'] for a in row['annotations']})
        if row.get('labels') != projected or not set(projected) <= set(english):
            raise ValueError('SILVER_LABEL_PROJECTION_CHANGED')
        if ((row['analysis_status'] == 'ANALYZABLE') != bool(row['annotations'])
                or (not row['annotations'] and not row.get('decision_reason', '').strip())):
            raise ValueError('SILVER_COMPLETE_REVIEW_STATUS_MISMATCH')
        if key in excluded:
            item = excluded[key]
            if item.get('index') != row['index'] or item['text_sha256'] != text_hash:
                raise ValueError('RELEASE_EXCLUSION_IDENTITY_MISMATCH')
            matched_exclusions.add(key); withheld.append({'key': key, 'source_record': row, 'exclusion': item})
            continue
        output_rows.append({'key': key, 'appid': appid, 'review_id': review_id, 'text': text,
            'text_sha256': text_hash, 'labels': [l for l in labels if l in {english[p] for p in projected}],
            'analysis_status': 'ANALYZABLE' if row['annotations'] else 'NO_CONCRETE_EVALUATION',
            'source_analysis_status': row['analysis_status'], 'source_index': row['index'],
            'label_origin': 'AI_AUTOLABELED_SILVER', 'human_reviewed': False,
            'learning_eligible': True, 'provenance_ref': key})
        origin_rows.append({'key': key, 'source_record': row,
            'release': {'learning_eligible': True, 'human_reviewed': False,
                        'status': 'RELEASED_AFTER_FROZEN_IDENTITY_AND_POLICY_CHECK'}})
    if matched_exclusions != set(excluded) or len(output_rows) != policy.get('expected_released_count'):
        raise ValueError('EXACT_RELEASE_EXCLUSIONS_OR_COUNT_MISMATCH')
    output.mkdir(parents=True, mode=0o700)
    write_rows(output / 'silver_train.jsonl', output_rows)
    write_rows(output / 'released_annotations.jsonl', origin_rows)
    write_rows(output / 'withheld_by_release_policy.jsonl', withheld)
    shutil.copyfile(policy_path, output / 'release_policy.json')
    for key in ('collector_receipt', 'source_audit_receipt'):
        relative = policy[key]['path']
        source = member(policy_path.parent, relative)
        destination = output / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    status_counts = Counter(r['analysis_status'] for r in output_rows)
    release_meta = {'schema': SCHEMA, 'synthetic': bool(metadata.get('synthetic')),
        'gold_dataset_sha256': dataset_hash, 'gold_source_manifest_sha256': file_hash(gold / 'manifest.json'),
        'labels': labels, 'label_schema_sha256': metadata['label_schema_sha256'],
        'label_to_id_sha256': metadata['label_to_id_sha256'], 'taxonomy_sha256': metadata['taxonomy_sha256'],
        'taxonomy_version': lock['taxonomy_version'], 'guideline_version': lock['guideline_version'],
        'source_contract_hashes': metadata.get('source_contract_hashes', {}),
        'human_reviewed': False, 'label_origin': 'AI_AUTOLABELED_SILVER',
        'released_reviews': len(output_rows), 'counts': {'silver_train': len(output_rows),
            'analyzable': status_counts['ANALYZABLE'], 'no_concrete_evaluation': status_counts['NO_CONCRETE_EVALUATION']},
        'source_silver_sha256': package_files['silver_labels_pending_split_gate.jsonl'],
        'source_package_manifest_sha256': policy['package_manifest_sha256'], 'release_policy_sha256': file_hash(policy_path),
        'error37_keys_file_sha256': file_hash(key_file), 'collector_receipt_sha256': policy['collector_receipt']['sha256'],
        'silver_train_sha256': file_hash(output / 'silver_train.jsonl'),
        'released_annotations_sha256': file_hash(output / 'released_annotations.jsonl'),
        'input_fields': ['text'], 'target_test_opened': False, 'final_test_opened': False,
        'gold_changed': False, 'labels_changed': False, 'semantic_accuracy_guarantee': False,
        'runtime_whole_original_snapshots_rehashed': False, 'api_requests': 0}
    audit = {'schema': SCHEMA, 'status': 'RELEASED', 'released_reviews': len(output_rows),
        'source_accepted_reviews': len(candidates), 'policy_withheld_reviews': len(withheld),
        'package_manifest_files_verified': len(package_files), 'opinions_checked': span_counts[0],
        'opinion_evidence_spans_checked': span_counts[1], 'excluded_spans_checked': span_counts[2],
        'error37_keys_checked': 37, 'error37_exact_cached_identities_matched': True,
        'reported_collector_dataset_sha256': collector.get('dataset_ready_sha256'),
        'gold_dataset_sha256': dataset_hash, 'protected_source_manifest_identities_matched': True,
        'current_gold_train_validation_bytes_verified': True, 'current_gold_test_bytes_rehashed': False,
        'gold_test_and_inventory_opened': False, 'runtime_original_source_item_joins': len(candidates),
        'prior_source_audit_receipt_sha256': policy['source_audit_receipt']['sha256'],
        'prior_snapshot_verification_count_reported': source_audit.get('whole_original_snapshots_verified_from_previous_source_bundle'),
        'human_reviewed': False, 'labels_changed': False, 'gold_changed': False,
        'semantic_accuracy_guarantee': False, 'training_performed': False, 'api_requests': 0}
    write(output / 'release_audit.json', audit)
    write(output / 'READY.json', {'metadata': release_meta, 'files': {
        str(p.relative_to(output)): file_hash(p) for p in sorted(output.rglob('*')) if p.is_file() and p.name != 'READY.json'}})
    return audit


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('package', 'gold-root', 'reference-run', 'error37-keys', 'error37-sha256', 'release-policy', 'output-dir'):
        parser.add_argument('--' + name, required=True)
    args = parser.parse_args(argv)
    result = release(args.package, args.gold_root, args.reference_run, args.error37_keys,
                     args.output_dir, args.error37_sha256, args.release_policy)
    print(canonical(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
