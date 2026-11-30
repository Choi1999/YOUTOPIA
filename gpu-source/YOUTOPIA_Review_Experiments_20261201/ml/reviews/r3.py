"""Import a private, reviewed r3 export without changing approvals or its split."""
import shutil
from pathlib import Path
from .common import digest, file_hash, fingerprint, read, rows, seal, verify, write, write_rows
from .contract import R3_POLICY, labels
from .taxonomy import taxonomy, require_frozen_taxonomy

SOURCE_FORMAT = 'youtopia-training-export-r3'
POLARITY_MAP = {'POSITIVE': '긍정', 'NEGATIVE': '부정'}
SPLITS = ('train', 'validation', 'test')


def local_contract():
    root = Path(__file__).parent
    source = read(root / 'labeling/SOURCE.json')
    if source['guideline_version'] != 'v1.3.2' or source['origin_only_exclusions'] is not False:
        raise ValueError('LATEST_ROLE_POLICY_REQUIRED')
    files = {'taxonomy.json': (root / 'taxonomy.json', source['taxonomy_file_sha256']),
             'GUIDELINES_KO.md': (root / 'labeling' / source['guidelines_file'], source['guidelines_file_sha256']),
             'training_role_policy_v1.json': (root / 'labeling' / source['training_role_policy_file'], source['training_role_policy_sha256']),
             'education_effect_exclusion_v1.json': (root / 'labeling' / source['scope_policy_file'], source['scope_policy_sha256'])}
    if any(file_hash(path) != expected for path, expected in files.values()):
        raise ValueError('LOCAL_CONTRACT_HASH_CHANGED')
    return files


def window_policy(max_tokens=512, overlap=64):
    if type(max_tokens) is not int or not 8 <= max_tokens <= 512 or type(overlap) is not int or not 0 <= overlap < max_tokens - 2:
        raise ValueError('INVALID_WINDOW_POLICY')
    return {'version': 'review-token-windows-v1', 'max_tokens': max_tokens, 'overlap_tokens': overlap,
            'pooling': 'elementwise_max_logits', 'loss_unit': 'complete_review', 'truncate': False}


def validate_metadata(metadata):
    expected = window_policy(metadata['max_tokens'], metadata['window_policy']['overlap_tokens'])
    if metadata['window_policy'] != expected or metadata.get('policy_sha256') != fingerprint(R3_POLICY):
        raise ValueError('R3_WINDOW_OR_POLICY_CHANGED')
    contract = {name: checksum for name, (_, checksum) in local_contract().items()}
    if metadata.get('source_contract_hashes') != contract:
        raise ValueError('R3_SOURCE_CONTRACT_CHANGED')
    source_labels = metadata.get('source_labels', [])
    translated = [translate(label) for label in source_labels]
    if translated != metadata['labels'] or metadata.get('source_label_schema_sha256') is None:
        raise ValueError('R3_LABEL_TRANSLATION_CHANGED')


def translate(label):
    leaf, polarity = label.split('::')
    return leaf + '::' + POLARITY_MAP[polarity]


def import_export(bundle, base, destination, max_tokens=512, overlap=64):
    from transformers import AutoConfig, AutoTokenizer
    from .dataset import check_leakage
    bundle = Path(bundle).resolve()
    target = Path(destination).resolve()
    repository = Path(__file__).resolve().parents[2]
    if target.is_relative_to(repository) or bundle.is_relative_to(repository):
        raise ValueError('PRIVATE_DATA_MUST_STAY_OUTSIDE_REPOSITORY')
    if target.exists():
        raise FileExistsError('DESTINATION_ALREADY_EXISTS')
    current = read(bundle / 'CURRENT.json')
    if current.get('schema') != 'youtopia_training_checkpoint_v3' or current.get('ready_for_training') is not True or current.get('new_user_decisions_required') != []:
        raise ValueError('REVIEWED_R3_EXPORT_REQUIRED')
    def inside(relative):
        path = bundle / relative
        if path.is_symlink() or not path.resolve().is_relative_to(bundle) or not path.is_file():
            raise ValueError('UNSAFE_BUNDLE_PATH')
        return path
    manifest = read(inside('manifest.json'))
    manifest_paths = set()
    for item in manifest['files']:
        path = inside(item['path'])
        if item['path'] in manifest_paths or path.stat().st_size != item['bytes'] or file_hash(path) != item['sha256']:
            raise ValueError('BUNDLE_CHECKSUM_MISMATCH')
        manifest_paths.add(item['path'])
    required = {'CURRENT.json', 'merged/reviews_001_1000.jsonl', 'dataset/manifest.json', 'dataset/label_schema.json',
                'contract/training_export_r3.json', *(f'dataset/{s}.jsonl' for s in SPLITS),
                *(f'inputs/{s}.jsonl' for s in SPLITS), *(f'contract/{n}' for n in local_contract())}
    if not required <= manifest_paths:
        raise ValueError('R3_MANIFEST_COVERAGE_INCOMPLETE')
    if current.get('records') not in manifest_paths:
        raise ValueError('R3_INVENTORY_NOT_IN_MANIFEST')
    contracts = local_contract()
    for name, (_, checksum) in contracts.items():
        if file_hash(inside('contract/' + name)) != checksum:
            raise ValueError('BUNDLE_CONTRACT_MISMATCH')
    tax = taxonomy(read(inside('contract/taxonomy.json')))
    base_meta = verify(base)
    if not base_meta.get('synthetic', False):
        from .assets import REPO, REVISION, BIN_SHA256, PINNED_FILES
        if (base_meta.get('repo') != REPO or base_meta.get('revision') != REVISION
                or base_meta.get('source_weight_sha256') != BIN_SHA256
                or base_meta.get('source_config_tokenizer_sha256') != PINNED_FILES):
            raise ValueError('PINNED_BASE_PROVENANCE_REQUIRED')
    require_frozen_taxonomy(tax, base_meta.get('synthetic', False))
    config = AutoConfig.from_pretrained(base, local_files_only=True, trust_remote_code=False)
    policy = window_policy(max_tokens, overlap)
    if max_tokens > config.max_position_embeddings:
        raise ValueError('WINDOW_EXCEEDS_ENCODER_CAPACITY')
    tokenizer = AutoTokenizer.from_pretrained(base, local_files_only=True, trust_remote_code=False)
    ds = read(inside('dataset/manifest.json'))
    schema = read(inside('dataset/label_schema.json'))
    if (ds.get('format_version') != 3 or ds.get('readiness_status') != 'READY_FOR_TRAINING'
            or ds.get('review_process_status') != 'USER_REVIEWED_AND_EXISTING_RULES_RECONCILED'
            or file_hash(inside('dataset/label_schema.json')) != ds['label_schema_sha256']
            or schema['taxonomy_sha256'] != file_hash(inside('contract/taxonomy.json'))):
        raise ValueError('R3_DATASET_CONTRACT_MISMATCH')
    if bool(ds.get('demo_only', False)) != bool(base_meta.get('synthetic', False)):
        raise ValueError('SYNTHETIC_REAL_INPUT_MISMATCH')
    expected = labels(tax)
    source_labels = schema['labels']
    if ([translate(label) for label in source_labels] != expected
            or len(set(source_labels)) != len(expected)
            or schema['label_to_id'] != {s: i for i, s in enumerate(source_labels)}
            or schema['id_to_label'] != {str(i): s for i, s in enumerate(source_labels)}):
        raise ValueError('R3_LABEL_ORDER_MISMATCH')
    export = read(inside('contract/training_export_r3.json'))
    inp = export['input_policy']
    if (inp.get('model_fields') != ['text'] or inp.get('include_steam_recommendation') is not False
            or inp.get('include_annotation_or_exclusion_reason') is not False
            or export.get('splits_frozen') is not True or export.get('new_user_decisions_required') != []):
        raise ValueError('R3_TEXT_ONLY_FROZEN_SPLIT_REQUIRED')
    inventory = rows(inside(current['records']))
    by_key = {r['key']: r for r in inventory}
    if len(by_key) != len(inventory) or file_hash(inside(current['records'])) != ds['source_inventory_sha256']:
        raise ValueError('R3_INVENTORY_CHANGED')
    for record in inventory:
        text = record['raw_text']
        if digest(text) != record['text_sha256']:
            raise ValueError('R3_SOURCE_TEXT_HASH_MISMATCH')
        for group in ('annotations', 'held_annotations', 'excluded_spans'):
            for annotation in record.get(group, []):
                span = annotation.get('evidence', annotation)
                start, end = span.get('start'), span.get('end')
                if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text)
                        or text[start:end] != span.get('text')):
                    raise ValueError('R3_EVIDENCE_OFFSETS_MISMATCH')
    converted = {}; source_splits = {}; seen = set(); seen_games = set(); token_counts = []
    for split in SPLITS:
        source_path = inside(f'dataset/{split}.jsonl')
        if file_hash(source_path) != ds['files_sha256'][split]:
            raise ValueError('R3_SPLIT_HASH_MISMATCH')
        source_rows = rows(source_path); projected = rows(inside(f'inputs/{split}.jsonl'))
        if len(source_rows) != ds['counts'][split]['reviews'] or len(source_rows) != len(projected) or not source_rows:
            raise ValueError('R3_SPLIT_COUNT_MISMATCH')
        game_set = {r['appid'] for r in source_rows}
        if seen_games & game_set:
            raise ValueError('R3_GAME_LEAKAGE')
        seen_games |= game_set
        converted[split] = []; source_splits[split] = source_rows
        for row, model_input in zip(source_rows, projected):
            key = row['key']; original = by_key[key]
            if key in seen or key != str(row['appid']) + ':' + str(row['review_id']):
                raise ValueError('R3_DUPLICATE_OR_INVALID_REVIEW_KEY')
            seen.add(key)
            active = sorted({a['leaf_id'] + '::' + a['polarity'] for a in original['annotations']})
            if (row['text'] != original['raw_text'] or digest(row['text']) != row['text_sha256']
                    or row['labels'] != active or len(row['labels']) != len(set(row['labels']))
                    or not set(row['labels']) <= set(source_labels)
                    or model_input != {'key': key, 'text': row['text']}
                    or original['held_annotations'] or original['resolution']['user_action_required'] is not False
                    or original['split'] != split or original['learning_eligible'] is not True
                    or row['analysis_status'] != original['analysis_status']
                    or row['analysis_status'] not in ('ANALYZABLE', 'NO_CONCRETE_EVALUATION')
                    or (row['analysis_status'] == 'NO_CONCRETE_EVALUATION') != (not row['labels'])):
                raise ValueError('R3_REVIEW_TARGET_OR_INPUT_MISMATCH')
            token_count = len(tokenizer(row['text'], add_special_tokens=True, truncation=False, verbose=False)['input_ids'])
            token_counts.append(token_count)
            converted[split].append({**row, 'labels': [translate(l) for l in row['labels']], 'eligible': True,
                                     'token_count': token_count,
                                     'task_eligibility': {'task': 'text_only', 'text_only_sentiment_eligible': True,
                                                          'metadata_supplied_to_model': False}})
    excluded_numbers = set(export['accepted_hold_exclusions']) | set(export['metadata_assisted_exclusions'])
    if ({r['display_number'] for records in source_splits.values() for r in records}
            != {r['display_number'] for r in inventory} - excluded_numbers
            or len(seen) != export['included_reviews']):
        raise ValueError('R3_INCLUDED_REVIEW_SET_CHANGED')
    check_leakage(converted)
    target.mkdir(parents=True)
    write(target / 'taxonomy.json', tax)
    for split, records in converted.items():
        write_rows(target / (split + '.jsonl'), records)
    # Preserve the original approval/resolution lineage privately, not as new approvals.
    shutil.copyfile(inside(current['records']), target / 'source-inventory.jsonl')
    shutil.copyfile(inside('dataset/manifest.json'), target / 'source-manifest.json')
    shutil.copyfile(inside('dataset/label_schema.json'), target / 'source-label-schema.json')
    shutil.copyfile(inside('contract/training_export_r3.json'), target / 'source-export-policy.json')
    metadata = {'contract': 'review-training-v06', 'source_format': SOURCE_FORMAT,
                'classification_unit': 'leaf_id', 'comparison_task': 'text_only-v06',
                'taxonomy': tax, 'taxonomy_sha256': fingerprint(tax), 'labels': expected,
                'label_schema_sha256': fingerprint(expected),
                'label_to_id_sha256': fingerprint({label: i for i, label in enumerate(expected)}),
                'source_labels': source_labels, 'source_label_schema_sha256': ds['label_schema_sha256'],
                'source_contract_hashes': {name: checksum for name, (_, checksum) in contracts.items()},
                'policy_sha256': fingerprint(R3_POLICY), 'window_policy': policy,
                'input_scope': {**inp, 'body': 'text', 'truncate': False, 'offset_unit': 'Unicode code points'},
                'preprocessing_version': 'preserved-full-review-r3',
                'source_manifest_sha256': file_hash(inside('manifest.json')),
                'source_inventory_sha256': ds['source_inventory_sha256'], 'seed': ds['seed'],
                'split_counts': {s: len(r) for s, r in converted.items()},
                'game_counts': {s: len({r['appid'] for r in records}) for s, records in converted.items()},
                'synthetic': base_meta.get('synthetic', False), 'base_sha256': file_hash(Path(base) / 'READY.json'),
                'base': base_meta, 'max_tokens': max_tokens, 'steam_in_model_input': False,
                'excluded_reviews': len(excluded_numbers), 'new_human_approvals': 0,
                'source_split_policy': ds['split_group'], 'independent_blind_gold': False}
    validate_metadata(metadata)
    result = {'status': 'PASS', 'split_counts': metadata['split_counts'], 'game_counts': metadata['game_counts'],
              'inventory': len(inventory), 'exported': len(seen), 'excluded': len(excluded_numbers),
              'max_review_tokens': max(token_counts), 'reviews_requiring_windows': sum(n > max_tokens for n in token_counts),
              'window_policy': policy, 'source_splits_preserved': True, 'new_human_approvals': 0,
              'training_executed': False, 'api_requests': 0}
    write(target / 'import-audit.json', result)
    seal(target, metadata)
    return result


def readiness(dataset, base=None):
    """Check train/validation and pinned assets; do not open test rows or CUDA."""
    import importlib.metadata
    from .dataset import load
    checks = []
    for package in ('torch', 'transformers', 'tokenizers', 'safetensors', 'numpy', 'scipy', 'scikit-learn', 'matplotlib'):
        try:
            version = importlib.metadata.version(package)
            checks.append({'name': package, 'status': 'PASS', 'version': version})
        except importlib.metadata.PackageNotFoundError:
            checks.append({'name': package, 'status': 'BLOCKED'})
    try:
        train, meta = load(dataset, 'train')
        val, other = load(dataset, 'validation')
        if meta != other or meta.get('source_format') != SOURCE_FORMAT:
            raise ValueError('R3_DATASET_REQUIRED')
        validate_metadata(meta)
        checks.append({'name': 'frozen_r3', 'status': 'SYNTHETIC_ONLY' if meta['synthetic'] else 'PASS',
                       'split_counts': meta['split_counts'], 'train_reviews': len(train),
                       'validation_reviews': len(val), 'window_policy': meta['window_policy']})
        if base is None or verify(base) != meta['base'] or file_hash(Path(base) / 'READY.json') != meta['base_sha256']:
            raise ValueError('BASE_IDENTITY_CHANGED_OR_MISSING')
        checks.append({'name': 'base', 'status': 'SYNTHETIC_ONLY' if meta['synthetic'] else 'PASS'})
    except (OSError, ValueError, KeyError, TypeError, ImportError) as exc:
        checks.append({'name': 'frozen_r3', 'status': 'BLOCKED', 'reason': type(exc).__name__})
    ready = all(c['status'] == 'PASS' for c in checks)
    return {'schema': 'review-training-readiness-r3', 'status': 'READY_OFFLINE_INPUTS' if ready else 'BLOCKED',
            'ready_for_local_training': ready, 'checks': checks,
            'facts': {'real_training_performed': False, 'final_test_rows_read': False,
                      'api_requests': 0, 'gpu_changes': False, 'production_changes': False},
            'remaining_runtime_validation': ['PyTorch CUDA allocation and an actual training batch on the GPU server']}
