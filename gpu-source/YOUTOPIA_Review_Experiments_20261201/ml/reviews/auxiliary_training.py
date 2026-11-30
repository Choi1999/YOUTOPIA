"""Offline intermediate-task training, followed by encoder-only transfer.

Auxiliary CE labels are NEVER mapped to the 146 target outputs. No target
validation/test labels are opened by this module. Public inputs are prepared
separately and bound to a previously frozen target dataset and original base.
"""
import math
import os
import random
import time
from pathlib import Path

import numpy as np

from .common import file_hash, read, seal, verify, write, write_rows


def _outside_inputs(destination, *sources):
    target = Path(destination).resolve()
    repository = Path(__file__).resolve().parents[2]
    if target.is_relative_to(repository):
        raise ValueError('PRIVATE_ARTIFACT_MUST_STAY_OUTSIDE_REPOSITORY')
    if any(target.is_relative_to(Path(source).resolve()) or Path(source).resolve().is_relative_to(target)
           for source in sources):
        raise ValueError('OUTPUT_MUST_NOT_OVERLAP_INPUTS')
    if target.exists():
        raise FileExistsError('DESTINATION_ALREADY_EXISTS')
    return target


def encoder_metadata(encoder, base, target_dataset):
    """Bind intermediate encoder to original vocabulary, base, and target split."""
    encoder, base, target_dataset = map(Path, (encoder, base, target_dataset))
    meta = verify(encoder)
    base_meta = verify(base)
    target_meta = verify(target_dataset)
    if (meta.get('schema') != 'review-auxiliary-encoder-v1'
            or meta.get('task') not in ('nli', 'steam')
            or meta.get('parent_base_sha256') != file_hash(base / 'READY.json')
            or target_meta.get('base_sha256') != file_hash(base / 'READY.json')
            or meta.get('target_dataset_sha256') != file_hash(target_dataset / 'READY.json')
            or meta.get('tokenizer_vocab_sha256') != file_hash(base / 'vocab.txt')
            or meta.get('synthetic') != base_meta.get('synthetic')
            or meta.get('synthetic') != target_meta.get('synthetic')
            or not isinstance(meta.get('auxiliary_dataset_sha256'), str)
            or len(meta['auxiliary_dataset_sha256']) != 64):
        raise ValueError('AUXILIARY_ENCODER_LINEAGE_MISMATCH')
    if not (encoder / 'model.safetensors').is_file():
        raise ValueError('AUXILIARY_ENCODER_WEIGHTS_REQUIRED')
    return meta


def transfer_encoder(model, encoder, base, target_dataset):
    """Only load tensor weights; do not instantiate another RNG-consuming model."""
    import torch
    from safetensors.torch import load_file
    metadata = encoder_metadata(encoder, base, target_dataset)
    state = load_file(str(Path(encoder) / 'model.safetensors'), device='cpu')
    if any(not torch.isfinite(value).all().item() for value in state.values()):
        raise ValueError('NONFINITE_AUXILIARY_ENCODER')
    model.encoder.load_state_dict(state, strict=True)
    return metadata


def auxiliary_logits(model, tokenizer, records, max_tokens, device, policy, input_mode):
    if input_mode == 'single':
        if any(row.get('text_pair') is not None for row in records):
            raise ValueError('UNEXPECTED_AUXILIARY_TEXT_PAIR')
        from .models import review_logits
        return review_logits(model, tokenizer, [row['text'] for row in records], max_tokens, device, policy)
    if input_mode != 'pair' or any(not isinstance(row.get('text_pair'), str) or not row['text_pair'].strip()
                                   for row in records):
        raise ValueError('AUXILIARY_SENTENCE_PAIR_REQUIRED')
    # Preserve the pair separator AND segment ids. Plain concatenation or the
    # single-review window helper would turn all token_type_ids into zeroes.
    encoded = tokenizer([row['text'] for row in records], [row['text_pair'] for row in records],
                        padding=True, truncation=False, return_tensors='pt')
    if encoded['input_ids'].shape[1] > max_tokens:
        raise ValueError('AUXILIARY_PAIR_EXCEEDS_MAX_TOKENS')
    return model({key: value.to(device) for key, value in encoded.items()})


def train_auxiliary(dataset, base, destination, seed=42, epochs=1, batch_size=8, lr=2e-5,
                    device='cpu', max_tokens=512, overlap=64):
    import torch
    from torch import nn
    from sklearn.metrics import accuracy_score, f1_score
    from transformers import AutoConfig, AutoTokenizer
    from .auxiliary_data import load_auxiliary
    from .models import network
    from .r3 import window_policy

    if (type(seed) is not int or not 0 <= seed <= 2**32 - 1
            or type(epochs) is not int or not 1 <= epochs <= 10
            or type(batch_size) is not int or not 1 <= batch_size <= 256
            or not math.isfinite(lr) or not 0 < lr <= 1):
        raise ValueError('INVALID_AUXILIARY_TRAINING_SETTINGS')
    policy = window_policy(max_tokens, overlap)
    train, metadata = load_auxiliary(dataset, 'train')
    validation, val_metadata = load_auxiliary(dataset, 'validation')
    if val_metadata != metadata:
        raise ValueError('AUXILIARY_SPLIT_METADATA_MISMATCH')
    base_metadata = verify(base)
    if (file_hash(Path(base) / 'READY.json') != metadata['base_sha256']
            or metadata['synthetic'] != base_metadata.get('synthetic')):
        raise ValueError('AUXILIARY_BASE_MISMATCH')
    if device not in ('cpu', 'cuda') or (device == 'cuda' and not torch.cuda.is_available()):
        raise ValueError('REQUESTED_DEVICE_UNAVAILABLE')
    # A tiny actual allocation detects unavailable CUDA without downloading or
    # changing drivers. Real model/backward success is recorded by training.
    torch.zeros(1, device=device)
    target = _outside_inputs(destination, dataset, base)
    tokenizer = AutoTokenizer.from_pretrained(base, local_files_only=True, trust_remote_code=False)
    config = AutoConfig.from_pretrained(base, local_files_only=True, trust_remote_code=False)
    if max_tokens > config.max_position_embeddings:
        raise ValueError('AUXILIARY_WINDOW_EXCEEDS_ENCODER_CAPACITY')
    lengths = []
    for split in (train, validation):
        for start in range(0, len(split), 512):
            batch = split[start:start + 512]
            encoded = tokenizer([row['text'] for row in batch],
                                [row['text_pair'] for row in batch] if metadata['input_mode'] == 'pair' else None,
                                add_special_tokens=True, truncation=False, verbose=False)
            lengths.extend(len(ids) for ids in encoded['input_ids'])
    if metadata['input_mode'] == 'pair' and max(lengths) > max_tokens:
        raise ValueError('AUXILIARY_PAIR_EXCEEDS_MAX_TOKENS')
    os.environ.setdefault('CUBLAS_WORKSPACE_CONFIG', ':4096:8')
    random.seed(seed); np.random.seed(seed); torch.manual_seed(seed)
    torch.use_deterministic_algorithms(True)
    target.mkdir(parents=True, exist_ok=False)
    model = network('full', base, metadata['class_count'], pretrained=True).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=.01)
    criterion = nn.CrossEntropyLoss()
    settings = {'seed': seed, 'epochs': epochs, 'batch_size': batch_size, 'learning_rate': lr,
                'device': device, 'precision': 'float32', 'max_tokens': max_tokens, 'overlap': overlap,
                'window_policy': policy if metadata['input_mode'] == 'single' else None,
                'pair_policy': 'native pair tokenizer, no truncation' if metadata['input_mode'] == 'pair' else None,
                'optimizer': 'AdamW', 'weight_decay': .01, 'loss': 'cross_entropy'}
    write(target / 'settings.json', settings)
    history, best, predictions = [], None, None
    started = time.perf_counter(); optimizer_steps = 0; training_tokens = 0
    classes = list(range(metadata['class_count']))
    for epoch in range(1, epochs + 1):
        model.train(); loss_sum = 0.
        indices = np.random.permutation(len(train))
        for start in range(0, len(train), batch_size):
            take = indices[start:start + batch_size]
            batch = [train[int(i)] for i in take]
            truth = torch.tensor([row['label'] for row in batch], device=device)
            optimizer.zero_grad(set_to_none=True)
            logits = auxiliary_logits(model, tokenizer, batch, max_tokens, device, policy, metadata['input_mode'])
            loss = criterion(logits, truth)
            if not torch.isfinite(loss):
                raise ValueError('NONFINITE_AUXILIARY_LOSS')
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1., error_if_nonfinite=True)
            optimizer.step(); optimizer_steps += 1
            training_tokens += sum(lengths[int(i)] for i in take)
            loss_sum += loss.item() * len(batch)
            if start == 0 or optimizer_steps % 50 == 0:
                print(__import__('json').dumps({'stage': 'auxiliary', 'task': metadata['task'], 'epoch': epoch,
                      'optimizer_steps': optimizer_steps, 'reviews_this_epoch': min(start + batch_size, len(train)),
                      'train_reviews': len(train), 'last_batch_ce': loss.item(),
                      'elapsed_seconds': round(time.perf_counter() - started, 2)}), flush=True)
        model.eval(); selected = []; val_loss = 0.
        with torch.inference_mode():
            for start in range(0, len(validation), batch_size):
                batch = validation[start:start + batch_size]
                logits = auxiliary_logits(model, tokenizer, batch, max_tokens, device, policy, metadata['input_mode'])
                truth = torch.tensor([row['label'] for row in batch], device=device)
                val_loss += criterion(logits, truth).item() * len(batch)
                selected.extend(logits.argmax(dim=-1).cpu().tolist())
        truth = [row['label'] for row in validation]
        result = {'epoch': epoch, 'train_cross_entropy': loss_sum / len(train),
                  'auxiliary_validation_accuracy': float(accuracy_score(truth, selected)),
                  'auxiliary_validation_macro_f1': float(f1_score(truth, selected, labels=classes, average='macro', zero_division=0)),
                  'auxiliary_validation_cross_entropy': val_loss / len(validation)}
        history.append(result); write(target / 'history.json', history)
        print(__import__('json').dumps({'stage': 'auxiliary_epoch', 'task': metadata['task'], **result}), flush=True)
        key = (result['auxiliary_validation_macro_f1'], -result['auxiliary_validation_cross_entropy'])
        if best is None or key > best:
            best = key; best_epoch = epoch; predictions = selected
            # Intermediate head is deliberately NOT exported.
            model.encoder.save_pretrained(target / 'encoder', safe_serialization=True)
    seconds = time.perf_counter() - started
    encoder = target / 'encoder'
    seal(encoder, {'schema': 'review-auxiliary-encoder-v1', 'task': metadata['task'],
                  'parent_base_sha256': file_hash(Path(base) / 'READY.json'),
                  'target_dataset_sha256': metadata['target_dataset_sha256'],
                  'auxiliary_dataset_sha256': file_hash(Path(dataset) / 'READY.json'),
                  'tokenizer_vocab_sha256': file_hash(Path(base) / 'vocab.txt'),
                  'settings': settings, 'synthetic': metadata['synthetic']})
    report = {'schema': 'review-auxiliary-training-v1', 'task': metadata['task'],
              'settings': settings, 'best_epoch': best_epoch, 'epochs_run': len(history),
              'auxiliary_validation': history[best_epoch - 1],
              'auxiliary_dataset_sha256': file_hash(Path(dataset) / 'READY.json'),
              'target_dataset_sha256': metadata['target_dataset_sha256'],
              'parent_base_sha256': metadata['base_sha256'],
              'encoder_sha256': file_hash(encoder / 'READY.json'), 'synthetic': metadata['synthetic'],
              'train_reviews': len(train), 'auxiliary_validation_reviews': len(validation),
              'optimizer_steps': optimizer_steps, 'training_input_tokens_without_window_repeats': training_tokens,
              'max_input_tokens': max(lengths), 'seconds': seconds, 'torch': torch.__version__,
              'target_labels_used': False, 'final_test_inference_performed': False,
              'auxiliary_head_exported': False, 'api_requests': 0,
              'selection': 'own auxiliary validation macro F1, then lower CE; never target validation',
              'scope': 'intermediate supervised task; not language pretraining from scratch or target accuracy'}
    write(target / 'report.json', report)
    write_rows(target / 'validation_predictions.jsonl',
               [{'key': row['key'], 'label': row['label'], 'predicted': value}
                for row, value in zip(validation, predictions)])
    seal(target, {'schema': report['schema'], 'task': metadata['task'], 'synthetic': metadata['synthetic']})
    return report
