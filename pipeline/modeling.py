"""Interpretable temporal risk model and exact linear explanations."""

from __future__ import annotations

from typing import Any, Dict, List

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
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .domain import TIER_CUTS, tier_for_probability
from .features import FEATURE_KEYS, FEATURE_META


FEATURE_BY_KEY = {item["key"]: item for item in FEATURE_META}


def _frame(rows: List[Dict[str, Any]]) -> pd.DataFrame:
    records = []
    for row in rows:
        rec = {key: row["features"].get(key, np.nan) for key in FEATURE_KEYS}
        records.append(rec)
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


def _metrics(X_test: pd.DataFrame, y_test: np.ndarray, prob: np.ndarray) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    out["n"] = int(len(y_test))
    out["events"] = int(y_test.sum())
    out["event_rate"] = round(float(y_test.mean()), 4)
    out["roc_auc"] = round(float(roc_auc_score(y_test, prob)), 4)
    out["pr_auc"] = round(float(average_precision_score(y_test, prob)), 4)
    out["brier"] = round(float(brier_score_loss(y_test, prob)), 4)
    out["log_loss"] = round(float(log_loss(y_test, prob)), 4)
    high_t = TIER_CUTS["high_min"]
    flagged = prob >= high_t
    tp = int(((y_test == 1) & flagged).sum())
    fn = int(((y_test == 1) & ~flagged).sum())
    fp = int(((y_test == 0) & flagged).sum())
    tn = int(((y_test == 0) & ~flagged).sum())
    out["high_threshold"] = {
        "threshold": high_t,
        "flagged": int(flagged.sum()),
        "flag_rate": round(float(flagged.mean()), 4),
        "sensitivity": round(tp / (tp + fn), 4) if (tp + fn) else None,
        "specificity": round(tn / (tn + fp), 4) if (tn + fp) else None,
        "ppv": round(tp / (tp + fp), 4) if (tp + fp) else None,
        "npv": round(tn / (tn + fn), 4) if (tn + fn) else None,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
    }
    # Case capture in the top-risk decile.
    k = max(1, int(np.ceil(len(prob) * 0.10)))
    top_idx = np.argsort(prob)[-k:]
    out["top_decile_case_capture"] = round(float(y_test[top_idx].sum() / max(y_test.sum(), 1)), 4)

    # Calibration by quintile of predicted risk.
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


def train_and_explain(
    rows: List[Dict[str, Any]],
    split_date: str = "2019-01-01",
    c_grid: tuple[float, ...] = (0.01, 0.03, 0.1, 0.3, 1.0),
) -> Dict[str, Any]:
    """Train on pre-split snapshots, evaluate prospectively, then refit on all rows."""

    X = _frame(rows)
    y = np.array([int(r["label"]) for r in rows], dtype=int)
    snapshots = np.array([r["snapshot"] for r in rows])
    split_ts = pd.Timestamp(split_date, tz="UTC")
    train_mask = snapshots < split_ts
    test_mask = ~train_mask

    if train_mask.sum() < 30 or test_mask.sum() < 30:
        raise RuntimeError(
            f"Temporal split {split_date} leaves too few rows: "
            f"{int(train_mask.sum())} train / {int(test_mask.sum())} test"
        )
    if len(np.unique(y[train_mask])) < 2 or len(np.unique(y[test_mask])) < 2:
        raise RuntimeError("Temporal split must contain both outcome classes on both sides")

    # Choose C by stratified CV inside the historical training partition only.
    skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    best_c, best_cv_auc = None, -1.0
    for cand in c_grid:
        pipe = _make_pipeline(cand)
        oof = cross_val_predict(pipe, X.iloc[np.where(train_mask)[0]], y[train_mask], cv=skf, method="predict_proba")[:, 1]
        auc = roc_auc_score(y[train_mask], oof)
        if auc > best_cv_auc:
            best_c, best_cv_auc = cand, auc
    assert best_c is not None

    temporal_model = _make_pipeline(best_c)
    temporal_model.fit(X.iloc[np.where(train_mask)[0]], y[train_mask])
    test_prob = temporal_model.predict_proba(X.iloc[np.where(test_mask)[0]])[:, 1]
    temporal_metrics = _metrics(
        X.iloc[np.where(test_mask)[0]], y[test_mask], test_prob
    )
    temporal_metrics["split_date"] = split_date
    temporal_metrics["train_n"] = int(train_mask.sum())
    temporal_metrics["train_events"] = int(y[train_mask].sum())
    temporal_metrics["train_event_rate"] = round(float(y[train_mask].mean()), 4)
    temporal_metrics["cv_selected_C"] = best_c
    temporal_metrics["inner_cv_auc"] = round(float(best_cv_auc), 4)

    # Patient-disjoint-ish stratified CV on all rows (out-of-fold estimate).
    final_cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=2027)
    oof_all = cross_val_predict(
        _make_pipeline(best_c), X, y, cv=final_cv, method="predict_proba"
    )[:, 1]
    cv_metrics = {
        "roc_auc": round(float(roc_auc_score(y, oof_all)), 4),
        "pr_auc": round(float(average_precision_score(y, oof_all)), 4),
        "brier": round(float(brier_score_loss(y, oof_all)), 4),
        "folds": 5,
    }

    final_model = _make_pipeline(best_c)
    final_model.fit(X, y)

    imputer = final_model.named_steps["imputer"]
    scaler = final_model.named_steps["scaler"]
    logistic = final_model.named_steps["logistic"]
    coefficients = logistic.coef_[0]
    intercept = float(logistic.intercept_[0])
    means = imputer.statistics_.astype(float)
    scale_means = scaler.mean_.astype(float)
    scales = scaler.scale_.astype(float)
    scales = np.where(scales == 0, 1.0, scales)

    # Exact linear explanation on the final model.
    raw_matrix = X.to_numpy(dtype=float)
    filled = np.where(np.isnan(raw_matrix), means[None, :], raw_matrix)
    z = (filled - scale_means[None, :]) / scales[None, :]
    contrib = z * coefficients[None, :]
    logits = intercept + contrib.sum(axis=1)
    probs = expit(logits)
    check = final_model.predict_proba(X)[:, 1]
    if not np.allclose(probs, check, atol=1e-6):
        raise RuntimeError("Explanation logits do not reproduce model probabilities")

    for i, row in enumerate(rows):
        row["risk_probability"] = round(float(probs[i]), 6)
        row["risk_tier"] = tier_for_probability(float(probs[i]))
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
        "target_definition": "Any emergency or inpatient encounter in the 365 days after the snapshot.",
        "feature_count": len(FEATURE_KEYS),
        "training_rows_all": len(rows),
        "training_events_all": int(y.sum()),
        "training_event_rate_all": round(float(y.mean()), 4),
        "selected_C": best_c,
        "intercept": round(intercept, 5),
        "tier_cuts": TIER_CUTS,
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
    }
    return {"final_model": final_model, "summary": model_summary}
