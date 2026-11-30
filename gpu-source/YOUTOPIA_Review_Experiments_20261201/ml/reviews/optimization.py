"""Versioned sparse-label training choices; counts are taken from train only."""
import numpy as np


R3_OPTIMIZATION = {
    'version': 'review-sparse-training-v1',
    'threshold_candidates': [.01, .02, .03, .05, .07, .1, .15, .2, .3, .4, .5, .6, .7, .8, .9],
    'threshold_unit': 'one global threshold; validation only; no per-label tuning',
    'tfidf_class_weight': 'balanced',
    'positive_weight_source': 'train only',
    'positive_weight_rule': 'clip((train_reviews-positive_count)/positive_count, 1, 50); constant outputs use 1',
    'positive_weight_cap': 50.,
    'epoch_selection': ['validation_macro_f1', 'validation_micro_f1', 'lower_validation_weighted_bce'],
    'minimum_epochs_before_early_stop': 5,
    'score_interpretation': 'uncalibrated decision scores, including after class weighting',
}


def profile(metadata):
    return R3_OPTIMIZATION if metadata.get('source_format') == 'youtopia-training-export-r3' else None


def positive_weights(train_truth, cap=50.):
    values = np.asarray(train_truth)
    if (values.ndim != 2 or not all(values.shape) or not np.isfinite(values).all()
            or not np.isin(values, (0, 1)).all() or not np.isfinite(cap) or cap < 1):
        raise ValueError('INVALID_TRAIN_TARGETS_OR_WEIGHT_CAP')
    positives = values.sum(axis=0, dtype=np.float64)
    observed = (positives > 0) & (positives < len(values))
    weights = np.ones(values.shape[1], dtype=np.float64)
    weights[observed] = np.clip((len(values) - positives[observed]) / positives[observed], 1., cap)
    return weights


def validation_bce(truth, scores, weights):
    """Selection tie-break; validation never determines the positive weights."""
    truth = np.asarray(truth, dtype=np.float64)
    scores = np.clip(np.asarray(scores, dtype=np.float64), 1e-7, 1 - 1e-7)
    weights = np.asarray(weights, dtype=np.float64)
    return float(-(weights * truth * np.log(scores) + (1 - truth) * np.log1p(-scores)).mean())


def epoch_key(result, weighted_bce):
    return (result['macro_f1_all_labels_zero_division_0'], result['micro_f1'], -weighted_bce)
