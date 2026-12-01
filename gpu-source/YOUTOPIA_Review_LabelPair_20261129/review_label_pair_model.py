"""Review/description pairs with a shared independent-positive/negative head.

This module never imports reviews, changes taxonomy, or evaluates any split by itself.
"""
import re
from collections import OrderedDict

import numpy as np
import torch
from torch import nn

from ml.reviews.common import digest, fingerprint


DESCRIPTION_FIELDS = ('category.label', 'category.include', 'category.boundary', 'leaf.label', 'leaf.boundary')
DESCRIPTION_POLICY = {
    'version': 'review-label-description-view-v1', 'fields': list(DESCRIPTION_FIELDS),
    'sentence_split_regex': r'(?<=[.!?。])(?:\s+|$)', 'case_reference_regex': r'\d+\s*번',
    'case_reference_action': 'drop whole sentence; never strip only its review number',
    'retained_sentence_join': 'single space', 'source_taxonomy_changed': False,
    'codes_and_ids_in_model_text': False,
}


def _render_field(value):
    sentences = [part.strip() for part in re.split(DESCRIPTION_POLICY['sentence_split_regex'], value)
                 if part.strip()]
    dropped = [sentence for sentence in sentences
               if re.search(DESCRIPTION_POLICY['case_reference_regex'], sentence)]
    kept = [sentence for sentence in sentences if sentence not in dropped]
    if not kept:
        raise ValueError('NO_GENERIC_DESCRIPTION_AFTER_CASE_REFERENCE_EXCLUSION')
    return ' '.join(kept), [digest(sentence) for sentence in dropped]


def _label_indices(labels):
    if not labels or len(set(labels)) != len(labels):
        raise ValueError('UNIQUE_TARGET_LABELS_REQUIRED')
    mapping = OrderedDict()
    for index, label in enumerate(labels):
        if not isinstance(label, str) or label.count('::') != 1:
            raise ValueError('INVALID_TARGET_LABEL')
        leaf, polarity = label.split('::')
        if not leaf or polarity not in ('긍정', '부정'):
            raise ValueError('INDEPENDENT_BINARY_POLARITIES_REQUIRED')
        mapping.setdefault(leaf, {})[polarity] = index
    if any(set(pair) != {'긍정', '부정'} for pair in mapping.values()):
        raise ValueError('BOTH_POLARITIES_REQUIRED_FOR_EVERY_LEAF')
    return mapping


def build_descriptions(tax, labels):
    """Freeze existing dictionary prose only; codes/IDs stay in metadata, not input."""
    indices = _label_indices(labels)
    available = {}
    for category in tax['categories']:
        for leaf in category['subaspects']:
            leaf_id = leaf['leaf_id']
            if leaf_id in available:
                raise ValueError('DUPLICATE_TAXONOMY_LEAF')
            values = [category.get(key) for key in ('label', 'include', 'boundary')]
            values += [leaf.get(key) for key in ('label', 'boundary')]
            if any(not isinstance(value, str) or not value.strip() for value in values):
                raise ValueError('EXISTING_DESCRIPTION_FIELDS_REQUIRED')
            rendered = [_render_field(value) for value in values]
            texts = [item[0] for item in rendered]
            text = ('상위 항목: ' + texts[0] + '\n상위 항목 범위: ' + texts[1]
                    + '\n상위 항목 경계: ' + texts[2] + '\n평가 항목: ' + texts[3]
                    + '\n평가 항목 경계: ' + texts[4])
            if re.search(DESCRIPTION_POLICY['case_reference_regex'], text):
                raise ValueError('CASE_REFERENCE_REMAINED_IN_MODEL_DESCRIPTION')
            available[leaf_id] = {'text': text, 'dropped_sentences': [
                {'field': field, 'sha256': checksum} for field, (_, checksums)
                in zip(DESCRIPTION_FIELDS, rendered) for checksum in checksums]}
    if set(available) != set(indices):
        raise ValueError('TAXONOMY_TARGET_LABEL_SET_MISMATCH')
    return [{'leaf_id': leaf, **available[leaf], 'positive_index': pair['긍정'],
             'negative_index': pair['부정'], 'sha256': digest(available[leaf]['text']),
             'rendering_policy_sha256': fingerprint(DESCRIPTION_POLICY),
             'source_taxonomy_fingerprint': fingerprint(tax)}
            for leaf, pair in indices.items()]


class PairClassifier(nn.Module):
    """Same encoder for every leaf; two sigmoid outputs, never a polarity softmax."""
    def __init__(self, base, pretrained=True):
        super().__init__()
        from transformers import AutoConfig, AutoModel
        config = AutoConfig.from_pretrained(base, local_files_only=True, trust_remote_code=False)
        if config.model_type != 'electra':
            raise ValueError('ELECTRA_REQUIRED')
        self.encoder = (AutoModel.from_pretrained(base, local_files_only=True, trust_remote_code=False,
                                                 use_safetensors=True) if pretrained
                        else AutoModel.from_config(config))
        self.dropout = nn.Dropout(.1)
        self.head = nn.Linear(config.hidden_size, 2)

    def forward(self, inputs):
        hidden = self.encoder(**inputs).last_hidden_state[:, 0]
        return self.head(self.dropout(hidden))


def _description_text(description):
    text = description['text'] if isinstance(description, dict) else description
    if not isinstance(text, str) or not text.strip():
        raise ValueError('NONEMPTY_EXISTING_DESCRIPTION_REQUIRED')
    if isinstance(description, dict) and description.get('sha256') != digest(text):
        raise ValueError('FROZEN_DESCRIPTION_TEXT_CHANGED')
    return text


def _token_ids(tokenizer, text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError('EMPTY_MODEL_INPUT')
    return tokenizer(text, add_special_tokens=False, truncation=False, verbose=False)['input_ids']


def cache_inputs(tokenizer, texts, descriptions):
    """Tokenize unmodified bodies/descriptions once; caller binds caches to its manifest."""
    if not texts or not descriptions:
        raise ValueError('NONEMPTY_PAIR_INPUTS_REQUIRED')
    return {'body_ids': [_token_ids(tokenizer, text) for text in texts],
            'description_ids': [_token_ids(tokenizer, _description_text(d)) for d in descriptions]}


def _checked_ids(ids):
    if (not isinstance(ids, (list, tuple)) or not ids
            or any(type(value) is not int or value < 0 for value in ids)):
        raise ValueError('INVALID_OR_EMPTY_CACHED_TOKEN_IDS')
    return list(ids)


def encode_pair_windows(tokenizer, text, description, max_tokens=512, overlap=64,
                        body_ids=None, description_ids=None):
    """Cover body tokens fully; repeat the fixed description, never a review target."""
    if type(max_tokens) is not int or not 8 <= max_tokens <= 512 or type(overlap) is not int or overlap < 0:
        raise ValueError('INVALID_PAIR_WINDOW_POLICY')
    if not isinstance(text, str) or not text.strip():
        raise ValueError('EMPTY_MODEL_INPUT')
    description_text = _description_text(description)
    body = _checked_ids(_token_ids(tokenizer, text) if body_ids is None else body_ids)
    desc = _checked_ids(_token_ids(tokenizer, description_text) if description_ids is None else description_ids)
    special = tokenizer.num_special_tokens_to_add(pair=True)
    capacity = max_tokens - special - len(desc)
    if capacity < 1 or overlap >= capacity:
        raise ValueError('DESCRIPTION_LEAVES_INSUFFICIENT_BODY_WINDOW_CAPACITY')
    step = capacity - overlap
    windows = []
    for start in range(0, len(body), step):
        part = body[start:start + capacity]
        input_ids = tokenizer.build_inputs_with_special_tokens(part, desc)
        token_types = tokenizer.create_token_type_ids_from_sequences(part, desc)
        if len(input_ids) > max_tokens or len(token_types) != len(input_ids):
            raise ValueError('INVALID_NATIVE_PAIR_ENCODING')
        windows.append({'input_ids': input_ids, 'token_type_ids': token_types,
                        'attention_mask': [1] * len(input_ids)})
        if start + capacity >= len(body):
            break
    return windows


def _cached(tokenizer, texts, descriptions, body_ids, description_ids):
    if not texts or not descriptions:
        raise ValueError('NONEMPTY_PAIR_INPUTS_REQUIRED')
    bodies = ([_token_ids(tokenizer, text) for text in texts] if body_ids is None else body_ids)
    descs = ([_token_ids(tokenizer, _description_text(d)) for d in descriptions]
             if description_ids is None else description_ids)
    if len(bodies) != len(texts) or len(descs) != len(descriptions):
        raise ValueError('TOKEN_CACHE_ALIGNMENT_CHANGED')
    return bodies, descs


def pair_logits(model, tokenizer, texts, descriptions, max_tokens=512, overlap=64,
                device='cpu', pair_batch_size=8, body_ids=None, description_ids=None):
    """Return [reviews, supplied leaf chunk, 2], max-pooling each complete review/leaf."""
    if type(pair_batch_size) is not int or pair_batch_size < 1:
        raise ValueError('INVALID_PAIR_FORWARD_BATCH_SIZE')
    bodies, descs = _cached(tokenizer, texts, descriptions, body_ids, description_ids)
    windows, owners = [], []
    leaf_count = len(descriptions)
    for review, text in enumerate(texts):
        for leaf, description in enumerate(descriptions):
            encoded = encode_pair_windows(tokenizer, text, description, max_tokens, overlap,
                                          body_ids=bodies[review], description_ids=descs[leaf])
            windows.extend(encoded)
            owners.extend([review * leaf_count + leaf] * len(encoded))
    logits = []
    for start in range(0, len(windows), pair_batch_size):
        batch = tokenizer.pad(windows[start:start + pair_batch_size], padding=True,
                              return_tensors='pt', verbose=False)
        result = model({key: value.to(device) for key, value in batch.items()})
        if result.shape != (len(windows[start:start + pair_batch_size]), 2):
            raise ValueError('PAIR_CLASSIFIER_MUST_HAVE_TWO_INDEPENDENT_OUTPUTS')
        logits.append(result)
    all_logits = torch.cat(logits)
    owner_ids = torch.tensor(owners, device=device)
    pooled = torch.stack([all_logits[owner_ids == owner].amax(dim=0)
                          for owner in range(len(texts) * leaf_count)])
    return pooled.reshape(len(texts), leaf_count, 2)


def _ordered_indices(descriptions, labels):
    mapping = _label_indices(labels)
    if len(descriptions) != len(mapping) or {d['leaf_id'] for d in descriptions} != set(mapping):
        raise ValueError('DESCRIPTION_LEAF_SET_CHANGED')
    indices = []
    for description in descriptions:
        _description_text(description)
        expected = mapping[description['leaf_id']]
        if (description.get('positive_index') != expected['긍정']
                or description.get('negative_index') != expected['부정']):
            raise ValueError('DESCRIPTION_POLARITY_MAPPING_CHANGED')
        indices.append([expected['긍정'], expected['부정']])
    return indices


def train_batch(model, optimizer, tokenizer, texts, truth, weights, descriptions, labels,
                max_tokens=512, overlap=64, device='cpu', leaf_chunk_size=8, pair_batch_size=8,
                body_ids=None, description_ids=None):
    """Backprop each leaf chunk; exactly one globally normalized review-batch update."""
    if type(leaf_chunk_size) is not int or leaf_chunk_size < 1:
        raise ValueError('INVALID_LEAF_CHUNK_SIZE')
    indices = _ordered_indices(descriptions, labels)
    expected = torch.as_tensor(truth, dtype=torch.float32, device=device)
    loss_weights = torch.as_tensor(weights, dtype=torch.float32, device=device)
    if (tuple(expected.shape) != (len(texts), len(labels)) or not torch.isfinite(expected).all()
            or not ((expected == 0) | (expected == 1)).all()
            or tuple(loss_weights.shape) != (len(labels),) or not torch.isfinite(loss_weights).all()
            or (loss_weights < 1).any() or (loss_weights > 50).any()):
        raise ValueError('INVALID_PAIR_TARGETS_OR_TRAIN_ONLY_WEIGHTS')
    bodies, descs = _cached(tokenizer, texts, descriptions, body_ids, description_ids)
    denominator = len(texts) * len(labels)
    optimizer.zero_grad(set_to_none=True)
    total = 0.
    for start in range(0, len(descriptions), leaf_chunk_size):
        take = descriptions[start:start + leaf_chunk_size]
        index = torch.tensor(indices[start:start + leaf_chunk_size], device=device)
        logits = pair_logits(model, tokenizer, texts, take, max_tokens, overlap, device,
                             pair_batch_size, body_ids=bodies,
                             description_ids=descs[start:start + leaf_chunk_size])
        chunk_loss = nn.functional.binary_cross_entropy_with_logits(
            logits, expected[:, index], pos_weight=loss_weights[index], reduction='sum') / denominator
        if not torch.isfinite(chunk_loss):
            raise ValueError('NONFINITE_PAIR_TRAINING_LOSS')
        total += chunk_loss.detach().item()
        chunk_loss.backward()
    nn.utils.clip_grad_norm_(model.parameters(), 1., error_if_nonfinite=True)
    optimizer.step()
    return total


def score(model, tokenizer, texts, descriptions, labels, max_tokens=512, overlap=64,
          device='cpu', batch_size=4, leaf_chunk_size=8, pair_batch_size=8,
          body_ids=None, description_ids=None, constants=None):
    """Assemble uncalibrated sigmoid scores in the original, explicit label order."""
    if type(batch_size) is not int or batch_size < 1 or type(leaf_chunk_size) is not int or leaf_chunk_size < 1:
        raise ValueError('INVALID_PAIR_SCORE_BATCH_SIZE')
    indices = _ordered_indices(descriptions, labels)
    bodies, descs = _cached(tokenizer, texts, descriptions, body_ids, description_ids)
    result = np.zeros((len(texts), len(labels)), dtype=np.float32)
    model.eval()
    with torch.inference_mode():
        for batch_start in range(0, len(texts), batch_size):
            batch_texts = texts[batch_start:batch_start + batch_size]
            for start in range(0, len(descriptions), leaf_chunk_size):
                logits = pair_logits(model, tokenizer, batch_texts,
                                     descriptions[start:start + leaf_chunk_size], max_tokens, overlap,
                                     device, pair_batch_size,
                                     body_ids=bodies[batch_start:batch_start + batch_size],
                                     description_ids=descs[start:start + leaf_chunk_size])
                values = logits.sigmoid().cpu().numpy()
                for offset, (positive, negative) in enumerate(indices[start:start + leaf_chunk_size]):
                    result[batch_start:batch_start + len(batch_texts), positive] = values[:, offset, 0]
                    result[batch_start:batch_start + len(batch_texts), negative] = values[:, offset, 1]
    if constants is not None:
        if len(constants) != len(labels) or any(value not in (None, 0, 1) for value in constants):
            raise ValueError('INVALID_TRAIN_SUPPORT_CONSTANTS')
        for index, value in enumerate(constants):
            if value is not None:
                result[:, index] = value
    if not np.isfinite(result).all():
        raise ValueError('NONFINITE_PAIR_MODEL_SCORES')
    return result
