"""Interpretable temporal risk model and exact linear explanations."""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

import numpy as np
import pandas as pd
from scipy.special import expit
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    log_loss,
    roc_auc_score,
)
from sklearn.model_selection import (
    StratifiedGroupKFold,
    StratifiedKFold,
    cross_val_predict,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .domain import TIER_CUTS, tier_for_probability
from .features import FEATURE_KEYS, FEATURE_META


FEATURE_BY_KEY = {item["key"]: item for item in FEATURE_META}


def _frame(rows: List[Dict[str, Any]]) -> pd.DataFrame:
    records = []
    for row in rows:
        records.append({key: row["features"].get(key, np.nan) for key in FEATURE_KEYS})
    return pd.DataFrame(records, columns=FEATURE_KEYS).astype(float)


def _make_pipeline(C: float, random_state: int = 42) -> Pipeline:
    return Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="mean")),
            ("scaler", StandardScaler()),
            (
                "logistic",
                LogisticRegression(
                    C=C,
                    max_iter=5000,
                    solver="lbfgs",
                    class_weight=None,
                    random_state=random_state,
                ),
            ),
        ]
    )


def _threshold_stats(y: np.ndarray, prob: np.ndarray, threshold: float) -> Dict[str, Any]:
    flagged = prob >= threshold
    tp = int(((y == 1) & flagged).sum())
    fn = int(((y == 1) & ~flagged).sum())
    fp = int(((y == 0) & flagged).sum())
    tn = int(((y == 0) & ~flagged).sum())
    ppv = tp / (tp + fp) if (tp + fp) else None
    sens = tp / (tp + fn) if (tp + fn) else None
    spec = tn / (tn + fp) if (tn + fp) else None
    npv = tn / (tn + fn) if (tn + fn) else None
    f1 = (2 * tp / (2 * tp + fp + fn)) if (2 * tp + fp + fn) else 0.0
    return {
        "threshold": round(float(threshold), 4),
        "flagged": int(flagged.sum()),
        "flag_rate": round(float(flagged.mean()), 4) if len(flagged) else 0.0,
        "sensitivity": round(float(sens), 4) if sens is not None else None,
        "specificity": round(float(spec), 4) if spec is not None else None,
        "ppv": round(float(ppv), 4) if ppv is not None else None,
        "npv": round(float(npv), 4) if npv is not None else None,
        "f1": round(float(f1), 4),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
    }


def _metrics(y_test: np.ndarray, prob: np.ndarray, tier_cuts: Dict[str, float]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    out["n"] = int(len(y_test))
    out["events"] = int(y_test.sum())
    out["event_rate"] = round(float(y_test.mean()), 4)
    out["roc_auc"] = round(float(roc_auc_score(y_test, prob)), 4)
    out["pr_auc"] = round(float(average_precision_score(y_test, prob)), 4)
    out["brier"] = round(float(brier_score_loss(y_test, prob)), 4)
    out["log_loss"] = round(float(log_loss(y_test, prob)), 4)
    out["high_threshold"] = _threshold_stats(y_test, prob, tier_cuts["high_min"])
    k = max(1, int(np.ceil(len(prob) * 0.10)))
    top_idx = np.argsort(prob)[-k:]
    out["top_decile_case_capture"] = round(float(y_test[top_idx].sum() / max(y_test.sum(), 1)), 4)
    bins = pd.qcut(prob, q=min(5, len(np.unique(prob))), duplicates="drop")
    cal = []
    for interval, idx in pd.Series(np.arange(len(prob))).groupby(bins, observed=True):
        idx = list(idx)
        cal.append(
            {
                "bin": str(interval),
                "n": int(len(idx)),
                "mean_predicted": round(float(np.mean(prob[idx])), 4),
                "observed_rate": round(float(np.mean(y_test[idx])), 4),
            }
        )
    out["calibration_quintiles"] = cal
    return out


def _select_high_threshold(
    y: np.ndarray,
    prob: np.ndarray,
    target_ppv: float = 0.40,
    min_sensitivity: float = 0.25,
) -> Tuple[float, Dict[str, Any], str]:
    """Pick an alert-burden-aware threshold on training OOF probabilities only."""
    candidates = np.unique(np.round(prob, 4))
    selected = None
    for threshold in candidates:
        stats = _threshold_stats(y, prob, float(threshold))
        if stats["flagged"] == 0 or stats["ppv"] is None or stats["sensitivity"] is None:
            continue
        if stats["ppv"] >= target_ppv and stats["sensitivity"] >= min_sensitivity:
            key = (stats["sensitivity"], -stats["flagged"], -float(threshold))
            if selected is None or key > selected[0]:
                selected = (key, float(threshold), stats)
    if selected is not None:
        return selected[1], selected[2], f"lowest threshold achieving PPV>={target_ppv:.2f} and sensitivity>={min_sensitivity:.2f} on training OOF"
    fallback = None
    for threshold in candidates:
        stats = _threshold_stats(y, prob, float(threshold))
        if stats["flagged"] == 0:
            continue
        key = (stats["f1"], stats["sensitivity"] or 0.0, -float(threshold))
        if fallback is None or key > fallback[0]:
            fallback = (key, float(threshold), stats)
    if fallback is None:
        return TIER_CUTS["high_min"], _threshold_stats(y, prob, TIER_CUTS["high_min"]), "default"
    return fallback[1], fallback[2], "max F1 fallback on training OOF"


def _cv_predictions(
    X: pd.DataFrame,
    y: np.ndarray,
    groups: np.ndarray | None,
    C: float,
    random_state: int,
) -> np.ndarray:
    n_groups = len(set(groups.tolist())) if groups is not None else 0
    if groups is not None and n_groups >= 5:
        cv = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=random_state)
        return cross_val_predict(_make_pipeline(C), X, y, cv=cv, groups=groups, method="predict_proba")[:, 1]
    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=random_state)
    return cross_val_predict(_make_pipeline(C), X, y, cv=cv, method="predict_proba")[:, 1]


def train_and_explain(
    rows: List[Dict[str, Any]],
    train_history: List[Dict[str, Any]] | None = None,
    split_date: str = "2018-01-02",
    c_grid: tuple[float, ...] = (0.01, 0.03, 0.1, 0.3, 1.0),
) -> Dict[str, Any]:
    """Train on purged historical landmarks, evaluate future 2019+ snapshots, refit final model.

    When train_history is supplied, every training outcome window must end strictly
    before the test period starts. Final rows before split_date are not used for the
    temporal holdout.
    """

    split_ts = pd.Timestamp(split_date, tz="UTC")
    test_rows = [r for r in rows if r["snapshot"] >= split_ts]
    if train_history is not None:
        train_rows = list(train_history)
        windows = [r["snapshot"] + pd.Timedelta(days=365) for r in train_rows]
        if windows and max(windows) >= split_ts:
            raise RuntimeError(
                f"Training outcome window {max(windows)} overlaps test period starting {split_ts}"
            )
    else:
        train_rows = [r for r in rows if r["snapshot"] < split_ts]

    if len(train_rows) < 30 or len(test_rows) < 30:
        raise RuntimeError(
            f"Temporal split {split_date} leaves too few rows: "
            f"{len(train_rows)} train / {len(test_rows)} test"
        )
    y_train = np.array([int(r["label"]) for r in train_rows], dtype=int)
    y_test = np.array([int(r["label"]) for r in test_rows], dtype=int)
    if len(np.unique(y_train)) < 2 or len(np.unique(y_test)) < 2:
        raise RuntimeError("Temporal split must contain both outcome classes on both sides")

    X_train = _frame(train_rows)
    X_test = _frame(test_rows)
    groups_train = (
        np.array([str(r.get("patient_id", "")) for r in train_rows])
        if any(r.get("patient_id") for r in train_rows)
        else None
    )
    if groups_train is not None and np.any(groups_train == ""):
        groups_train = None

    # Choose C on patient-grouped OOF predictions from historical training only.
    best_c, best_cv_auc, best_oof = None, -1.0, None
    for cand in c_grid:
        oof = _cv_predictions(X_train, y_train, groups_train, cand, 42)
        auc = roc_auc_score(y_train, oof)
        if auc > best_cv_auc:
            best_c, best_cv_auc, best_oof = cand, auc, oof
    assert best_c is not None and best_oof is not None

    high_t, high_oof_stats, high_method = _select_high_threshold(y_train, best_oof)
    low_max = float(TIER_CUTS["low_max"])
    tier_cuts = {"low_max": low_max, "high_min": round(float(high_t), 4)}

    temporal_model = _make_pipeline(best_c)
    temporal_model.fit(X_train, y_train)
    test_prob = temporal_model.predict_proba(X_test)[:, 1]
    for row, probability in zip(test_rows, test_prob):
        row["temporal_test_probability"] = round(float(probability), 6)
    temporal_metrics = _metrics(y_test, test_prob, tier_cuts)
    temporal_metrics.update(
        {
            "split_date": split_date,
            "validation_mode": "purged temporal: historical landmarks train; future snapshots test; no overlapping outcome windows",
            "train_n": int(len(train_rows)),
            "train_events": int(y_train.sum()),
            "train_event_rate": round(float(y_train.mean()), 4),
            "train_snapshot_min": str(min(r["snapshot"] for r in train_rows).date()),
            "train_snapshot_max": str(max(r["snapshot"] for r in train_rows).date()),
            "train_window_end_max": str(
                (max(r["snapshot"] for r in train_rows) + pd.Timedelta(days=365)).date()
            ),
            "test_snapshot_min": str(min(r["snapshot"] for r in test_rows).date()),
            "test_snapshot_max": str(max(r["snapshot"] for r in test_rows).date()),
            "test_window_end_max": str(
                (max(r["snapshot"] for r in test_rows) + pd.Timedelta(days=365)).date()
            ),
            "cv_selected_C": best_c,
            "inner_cv_auc": round(float(best_cv_auc), 4),
            "threshold_selection": {
                "method": high_method,
                "source": "patient-grouped out-of-fold training predictions only",
                "target_ppv": 0.40,
                "min_sensitivity": 0.25,
                "oof_stats": high_oof_stats,
            },
        }
    )

    # Patient-grouped OOF training metrics.
    cv_metrics = {
        "roc_auc": round(float(roc_auc_score(y_train, best_oof)), 4),
        "pr_auc": round(float(average_precision_score(y_train, best_oof)), 4),
        "brier": round(float(brier_score_loss(y_train, best_oof)), 4),
        "folds": 5,
        "grouping": "patient_id" if groups_train is not None else "row",
        "n_rows": int(len(train_rows)),
        "events": int(y_train.sum()),
        "threshold": _threshold_stats(y_train, best_oof, tier_cuts["high_min"]),
    }
    threshold_grid = sorted(
        set(
            [round(float(x), 2) for x in np.arange(0.10, 0.86, 0.05)]
            + [round(float(high_t), 4)]
        )
    )
    threshold_analysis = {
        "oof": [_threshold_stats(y_train, best_oof, threshold) for threshold in threshold_grid],
        "test": [_threshold_stats(y_test, test_prob, threshold) for threshold in threshold_grid],
    }

    # Final dashboard model: refit on historical training landmarks plus all current snapshots.
    final_fit_rows = list(train_rows) + list(rows)
    X_final_fit = _frame(final_fit_rows)
    y_final_fit = np.array([int(r["label"]) for r in final_fit_rows], dtype=int)
    final_model = _make_pipeline(best_c)
    final_model.fit(X_final_fit, y_final_fit)

    imputer = final_model.named_steps["imputer"]
    scaler = final_model.named_steps["scaler"]
    logistic = final_model.named_steps["logistic"]
    coefficients = logistic.coef_[0]
    intercept = float(logistic.intercept_[0])
    means = imputer.statistics_.astype(float)
    scale_means = scaler.mean_.astype(float)
    scales = scaler.scale_.astype(float)
    scales = np.where(scales == 0, 1.0, scales)

    X_rows = _frame(rows)
    raw_matrix = X_rows.to_numpy(dtype=float)
    filled = np.where(np.isnan(raw_matrix), means[None, :], raw_matrix)
    z = (filled - scale_means[None, :]) / scales[None, :]
    contrib = z * coefficients[None, :]
    logits = intercept + contrib.sum(axis=1)
    probs = expit(logits)
    check = final_model.predict_proba(X_rows)[:, 1]
    if not np.allclose(probs, check, atol=1e-6):
        raise RuntimeError("Explanation logits do not reproduce model probabilities")

    for i, row in enumerate(rows):
        probability = float(probs[i])
        row["risk_probability"] = round(probability, 6)
        row["risk_tier"] = tier_for_probability(probability, tier_cuts)
        expl = []
        for j, key in enumerate(FEATURE_KEYS):
            meta = FEATURE_BY_KEY[key]
            raw_val = raw_matrix[i, j]
            imputed = bool(np.isnan(raw_val))
            raw_key = meta.get("raw_key")
            raw_value = row["features"].get(raw_key) if raw_key else raw_val
            if raw_value is not None and pd.isna(raw_value):
                raw_value = None
            expl.append(
                {
                    "feature": key,
                    "label": meta["label"],
                    "unit": meta.get("unit"),
                    "kind": meta["kind"],
                    "value": None if imputed else round(float(raw_val), 4),
                    "raw_value": None if raw_value is None else round(float(raw_value), 4),
                    "imputed": imputed,
                    "contribution": round(float(contrib[i, j]), 5),
                    "z": round(float(z[i, j]), 4),
                    "evidence_keys": row.get("feature_evidence", {}).get(key, []),
                }
            )
        positives = sorted(
            [e for e in expl if e["contribution"] > 0 and not e["imputed"]],
            key=lambda e: e["contribution"],
            reverse=True,
        )
        negatives = sorted(
            [e for e in expl if e["contribution"] < 0 and not e["imputed"]],
            key=lambda e: e["contribution"],
        )
        row["explanations"] = expl
        row["top_drivers"] = positives[:6]
        row["protective_factors"] = negatives[:3]
        row["logit"] = round(float(logits[i]), 5)
        row["intercept"] = round(intercept, 5)

    model_summary = {
        "type": "L2-regularized logistic regression",
        "target_definition": (
            "Emergency encounter or non-elective acute inpatient admission strictly within "
            "365 days after the snapshot. Planned surveillance, rehabilitation, gynecology/"
            "surgical admissions, and neoplasm-related inpatient admissions are excluded."
        ),
        "feature_count": len(FEATURE_KEYS),
        "training_rows_all": int(len(final_fit_rows)),
        "training_events_all": int(y_final_fit.sum()),
        "training_event_rate_all": round(float(y_final_fit.mean()), 4),
        "final_fit_rows": int(len(final_fit_rows)),
        "selected_C": best_c,
        "intercept": round(intercept, 5),
        "tier_cuts": tier_cuts,
        "features": [
            {
                **meta,
                "coefficient": round(float(coefficients[j]), 5),
                "impute_mean": round(float(means[j]), 4),
                "scaled_mean": round(float(scale_means[j]), 4),
                "scale": round(float(scales[j]), 4),
            }
            for j, meta in enumerate(FEATURE_META)
        ],
        "temporal_validation": temporal_metrics,
        "cv_metrics": cv_metrics,
        "threshold_analysis": threshold_analysis,
    }
    return {"final_model": final_model, "summary": model_summary}
