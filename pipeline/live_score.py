"""Live scoring paths: what-if simulator and FHIR R4 bundle intake.

Both paths reuse the exact model artifact saved by `pipeline.build_dataset`
(`data/processed/model.joblib`) and the same snapshot feature builder used for
training (`pipeline.features`). Per-feature contributions are exact TreeSHAP
values in probability space: base_value + sum(contributions) == probability.
"""

from __future__ import annotations

import json
import math
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, List

import joblib
import numpy as np
import pandas as pd

from .data_io import clean_name, group_by_patient, load_tables
from .domain import tier_for_probability
from .features import extract_patient_snapshot, prepare_canonical_observations
from .fhir_ingest import convert_fhir


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_METRICS = ROOT / "data" / "processed" / "metrics.json"

_SHAP_LOCK = threading.Lock()
_PREDICTOR_CACHE: Dict[tuple, Dict[str, Any]] = {}

# Simulator controls. Keys are model feature keys; values are raw counts before
# the same transforms `pipeline.features.extract_patient_snapshot` applies.
SIM_INPUTS: List[Dict[str, Any]] = [
    {"key": "active_condition_count", "label": "Active conditions", "unit": "conditions", "min": 0, "max": 40, "slider_max": 20, "step": 1, "transform": "identity"},
    {"key": "log_enc_730", "label": "Encounters, prior 24 months", "unit": "encounters", "min": 0, "max": 400, "slider_max": 40, "step": 1, "transform": "log1p"},
    {"key": "log_unplanned_730", "label": "ED or inpatient visits, prior 24 months", "unit": "visits", "min": 0, "max": 60, "slider_max": 20, "step": 1, "transform": "log1p"},
    {"key": "log_proc_365", "label": "Procedures, prior 12 months", "unit": "procedures", "min": 0, "max": 200, "slider_max": 50, "step": 1, "transform": "log1p"},
    {"key": "log_amb_365", "label": "Ambulatory visits, prior 12 months", "unit": "visits", "min": 0, "max": 200, "slider_max": 30, "step": 1, "transform": "log1p"},
    {"key": "clinical_red_flag_count", "label": "Abnormal lab / vital flags", "unit": "flags", "min": 0, "max": 3, "slider_max": 3, "step": 1, "transform": "identity"},
    {"key": "egfr_low", "label": "eGFR below 60", "unit": "flag", "min": 0, "max": 1, "slider_max": 1, "step": 1, "transform": "identity"},
    {"key": "ldl_high", "label": "LDL 130 or above", "unit": "flag", "min": 0, "max": 1, "slider_max": 1, "step": 1, "transform": "identity"},
]

SIM_PRESETS: List[Dict[str, Any]] = [
    {
        "key": "routine",
        "label": "Routine care",
        "inputs": {
            "active_condition_count": 2,
            "log_enc_730": 3,
            "log_unplanned_730": 0,
            "log_proc_365": 1,
            "log_amb_365": 1,
            "clinical_red_flag_count": 0,
            "egfr_low": 0,
            "ldl_high": 0,
        },
    },
    {
        "key": "rising",
        "label": "Rising utilization",
        "inputs": {
            "active_condition_count": 5,
            "log_enc_730": 10,
            "log_unplanned_730": 3,
            "log_proc_365": 12,
            "log_amb_365": 4,
            "clinical_red_flag_count": 2,
            "egfr_low": 1,
            "ldl_high": 1,
        },
    },
    {
        "key": "controlled",
        "label": "Labs at goal",
        "inputs": {
            "active_condition_count": 5,
            "log_enc_730": 6,
            "log_unplanned_730": 1,
            "log_proc_365": 3,
            "log_amb_365": 4,
            "clinical_red_flag_count": 1,
            "egfr_low": 0,
            "ldl_high": 0,
        },
    },
]


def _cache_key(path: Path, artifact: Path) -> tuple:
    return (
        str(path.resolve()),
        path.stat().st_mtime_ns if path.exists() else None,
        str(artifact.resolve()),
        artifact.stat().st_mtime_ns if artifact.exists() else None,
    )


def load_predictor(metrics_path: str | Path | None = None) -> Dict[str, Any]:
    """Load persisted metrics + the joblib model artifact (cached by file mtime)."""

    import shap

    path = Path(metrics_path or DEFAULT_METRICS)
    if not path.exists():
        raise FileNotFoundError(f"Model metrics not found: {path}. Run pipeline.build_dataset first.")
    metrics = json.loads(path.read_text(encoding="utf-8"))
    artifact = path.parent / str(metrics.get("model_artifact") or "model.joblib")
    if not artifact.exists():
        raise FileNotFoundError(f"Model artifact not found: {artifact}. Run pipeline.build_dataset first.")
    key = _cache_key(path, artifact)
    cached = _PREDICTOR_CACHE.get(key)
    if cached is not None:
        return cached
    model = joblib.load(artifact)
    imputer = model.named_steps["imputer"]
    estimator = model.named_steps["model"]
    features = [
        {
            "key": item["key"],
            "label": item["label"],
            "unit": item.get("unit"),
            "kind": item.get("kind"),
            "importance": item.get("importance"),
        }
        for item in metrics["features"]
    ]
    predictor = {
        "model": model,
        "imputer": imputer,
        "estimator": estimator,
        "explainer": shap.TreeExplainer(estimator),
        "features": features,
        "tier_cuts": metrics["tier_cuts"],
        "base_probability": metrics.get("shap_base_probability"),
        "model_selected": metrics.get("model_selected"),
        "artifact": str(artifact),
    }
    _PREDICTOR_CACHE.clear()
    _PREDICTOR_CACHE[key] = predictor
    return predictor


def _shap_values_in_probability_space(explainer: Any, X_filled: np.ndarray, prob: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    with _SHAP_LOCK:
        sv = explainer.shap_values(X_filled)
    expected = explainer.expected_value
    if isinstance(sv, list):
        sv = sv[1]
    sv = np.asarray(sv, dtype=float)
    vals = sv[:, :, 1] if sv.ndim == 3 else sv
    exp_arr = np.asarray(expected, dtype=float)
    if exp_arr.ndim == 0:
        base_val = float(exp_arr)
    elif exp_arr.size == 2:
        base_val = float(exp_arr[1])
    else:
        base_val = float(exp_arr.reshape(-1)[0])
    base = np.full(len(prob), base_val, dtype=float)
    if not np.allclose(vals.sum(axis=1) + base, prob, atol=1e-3):
        raise RuntimeError("TreeSHAP attributions do not add up to the predicted probability")
    return vals, base


def predict(predictor: Dict[str, Any], feature_values: Dict[str, float]) -> Dict[str, Any]:
    """Score one feature vector with the persisted model and exact TreeSHAP values."""

    features = predictor["features"]
    keys = [item["key"] for item in features]
    row = {}
    for item in features:
        raw_value = feature_values.get(item["key"])
        row[item["key"]] = np.nan if raw_value is None else float(raw_value)
    frame = pd.DataFrame([row], columns=keys).astype(float)
    imputer = predictor["imputer"]
    estimator = predictor["estimator"]
    X_filled = np.asarray(imputer.transform(frame), dtype=float)
    probability = float(np.asarray(estimator.predict_proba(X_filled), dtype=float)[:, 1][0])
    values, base = _shap_values_in_probability_space(
        predictor["explainer"], X_filled, np.array([probability], dtype=float)
    )
    factors: List[Dict[str, Any]] = []
    for j, item in enumerate(features):
        raw_value = row[item["key"]]
        imputed = bool(np.isnan(raw_value))
        factors.append(
            {
                "feature": item["key"],
                "label": item["label"],
                "unit": item.get("unit"),
                "kind": item.get("kind"),
                "value": None if imputed else round(float(raw_value), 4),
                "contribution": round(float(values[0, j]), 5),
                "imputed": imputed,
            }
        )
    factors.sort(key=lambda entry: abs(entry["contribution"]), reverse=True)
    tier = tier_for_probability(probability, predictor["tier_cuts"])
    return {
        "probability": round(probability, 6),
        "tier": tier,
        "base_value": round(float(base[0]), 6),
        "top_drivers": [item for item in factors if item["contribution"] > 0],
        "protective_factors": [item for item in factors if item["contribution"] <= 0],
        "factors": factors,
    }


def simulator_config(metrics_path: str | Path | None = None) -> Dict[str, Any]:
    predictor = load_predictor(metrics_path)
    importances = {item["key"]: item.get("importance") for item in predictor["features"]}
    # Cohort defaults for the raw inputs, recovered from the persisted model's imputer means.
    means = dict(zip([item["key"] for item in predictor["features"]], predictor["imputer"].statistics_))
    defaults: Dict[str, int] = {}
    for spec in SIM_INPUTS:
        mean = float(means.get(spec["key"], 0.0))
        value = math.expm1(mean) if spec["transform"] == "log1p" else mean
        defaults[spec["key"]] = int(max(spec["min"], min(spec["max"], round(value))))
    return {
        "inputs": [
            {
                **spec,
                "default": defaults[spec["key"]],
                "importance": importances.get(spec["key"]),
            }
            for spec in SIM_INPUTS
        ],
        "presets": SIM_PRESETS,
        "defaults": defaults,
        "tier_cuts": predictor["tier_cuts"],
        "base_probability": predictor.get("base_probability"),
        "model_selected": predictor.get("model_selected"),
    }


def _clean_inputs(raw: Any) -> Dict[str, int]:
    if not isinstance(raw, dict):
        raise ValueError("inputs must be a JSON object keyed by simulator feature")
    cleaned: Dict[str, int] = {}
    for spec in SIM_INPUTS:
        value = raw.get(spec["key"], 0)
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{spec['label']} must be numeric")
        if not math.isfinite(number):
            raise ValueError(f"{spec['label']} must be finite")
        cleaned[spec["key"]] = int(max(spec["min"], min(spec["max"], round(number))))
    return cleaned


def simulate(raw_inputs: Any, metrics_path: str | Path | None = None) -> Dict[str, Any]:
    """Score a what-if set of raw count/flag inputs with the persisted model."""

    predictor = load_predictor(metrics_path)
    cleaned = _clean_inputs(raw_inputs)
    feature_values = {
        spec["key"]: (
            math.log1p(cleaned[spec["key"]]) if spec["transform"] == "log1p" else float(cleaned[spec["key"]])
        )
        for spec in SIM_INPUTS
    }
    risk = predict(predictor, feature_values)
    labels = {spec["key"]: spec["label"] for spec in SIM_INPUTS}
    units = {spec["key"]: spec["unit"] for spec in SIM_INPUTS}
    for item in risk["factors"]:
        item["label"] = labels.get(item["feature"], item["label"])
        item["unit"] = units.get(item["feature"], item.get("unit"))
    return {
        "inputs": cleaned,
        "risk": risk,
        "tier_cuts": predictor["tier_cuts"],
        "base_probability": predictor.get("base_probability"),
        "model_selected": predictor.get("model_selected"),
    }


def _serialize_gaps(gaps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {
            "id": gap.get("id"),
            "title": gap.get("title"),
            "category": gap.get("category"),
            "severity": gap.get("severity"),
            "detail": gap.get("detail"),
            "action": gap.get("action"),
            "rank": gap.get("rank"),
        }
        for gap in gaps
    ]


def _latest_event(
    patient_encounters: pd.DataFrame | None,
    patient_conditions: pd.DataFrame | None,
    patient_medications: pd.DataFrame | None,
    patient_observations: pd.DataFrame | None,
    patient_procedures: pd.DataFrame | None,
) -> pd.Timestamp | None:
    stamps: List[pd.Timestamp] = []
    for frame, columns in (
        (patient_encounters, ("START", "STOP")),
        (patient_conditions, ("START", "STOP")),
        (patient_medications, ("START", "STOP")),
        (patient_observations, ("DATE",)),
        (patient_procedures, ("DATE",)),
    ):
        if frame is None or frame.empty:
            continue
        for column in columns:
            if column in frame.columns:
                series = pd.to_datetime(frame[column], utc=True, errors="coerce").dropna()
                if not series.empty:
                    stamps.append(series.max())
    return max(stamps) if stamps else None


def _score_tables(
    tables: Dict[str, pd.DataFrame],
    counts: Dict[str, int],
    predictor: Dict[str, Any],
) -> Dict[str, Any]:
    patients = tables["patients"]
    encounters = tables["encounters"]
    conditions = tables["conditions"]
    medications = tables["medications"]
    observations = tables["observations"]
    procedures = tables.get("procedures", pd.DataFrame())
    obs_canon = prepare_canonical_observations(observations)

    enc_by = group_by_patient(encounters)
    cond_by = group_by_patient(conditions)
    med_by = group_by_patient(medications)
    obs_by = group_by_patient(obs_canon)
    proc_by = group_by_patient(procedures)

    scored: List[Dict[str, Any]] = []
    for _, patient in patients.iterrows():
        pid = str(patient["Id"])
        snapshot = _latest_event(
            enc_by.get(pid),
            cond_by.get(pid),
            med_by.get(pid),
            obs_by.get(pid),
            proc_by.get(pid),
        )
        if snapshot is None:
            continue
        state = extract_patient_snapshot(
            patient=patient,
            patient_encounters=enc_by.get(pid),
            patient_conditions=cond_by.get(pid),
            patient_medications=med_by.get(pid),
            patient_observations=obs_by.get(pid),
            patient_procedures=proc_by.get(pid),
            snapshot=snapshot,
        )
        risk = predict(predictor, state["features"])

        birthdate = patient.get("BIRTHDATE")
        age = (
            int(round((snapshot - birthdate).days / 365.25))
            if birthdate is not None and pd.notna(birthdate)
            else None
        )
        sex_code = str(patient.get("GENDER", "")).upper()
        sex = {"M": "Male", "F": "Female"}.get(sex_code, "Unknown")
        name = " ".join(part for part in (clean_name(patient.get("FIRST")), clean_name(patient.get("LAST"))) if part)
        scored.append(
            {
                "patient": {
                    "id": pid,
                    "name": name or pid,
                    "age": age,
                    "sex": sex,
                    "birthdate": str(birthdate.date()) if birthdate is not None and pd.notna(birthdate) else None,
                    "address": ", ".join(
                        part
                        for part in (
                            str(patient.get("ADDRESS") or "").strip(),
                            str(patient.get("CITY") or "").strip(),
                            str(patient.get("STATE") or "").strip(),
                        )
                        if part
                    ),
                },
                "snapshot_date": str(snapshot.date()),
                "risk": risk,
                "care_gaps": _serialize_gaps(state["gaps"]),
                "stats": {
                    "active_conditions": len(state["active_conditions"]),
                    "active_medications": len(state["active_medications"]),
                    "encounters_total": len(state["prior_encounters"]),
                    "ed_12m": len(state["ed_12m"]),
                    "inpatient_12m": len(state["inpatient_12m"]),
                },
            }
        )
    if not scored:
        raise ValueError("Bundle contains no dated clinical events to score")
    return {
        "source": "fhir_r4",
        "tables": counts,
        "tier_cuts": predictor["tier_cuts"],
        "base_probability": predictor.get("base_probability"),
        "model_selected": predictor.get("model_selected"),
        "patients": scored,
    }


def score_bundle(bundle: Any, metrics_path: str | Path | None = None) -> Dict[str, Any]:
    """Score a HL7 FHIR R4 Bundle locally: normalize, lock snapshot, predict."""

    if not isinstance(bundle, dict) or bundle.get("resourceType") != "Bundle":
        raise ValueError("Expected a FHIR R4 Bundle (resourceType: Bundle)")
    entries = bundle.get("entry")
    if not isinstance(entries, list) or not entries:
        raise ValueError("Bundle has no entries")
    predictor = load_predictor(metrics_path)
    with tempfile.TemporaryDirectory() as tmp:
        bundle_path = Path(tmp) / "bundle.json"
        bundle_path.write_text(json.dumps(bundle), encoding="utf-8")
        out_dir = Path(tmp) / "csv"
        counts = convert_fhir(bundle_path, out_dir)
        tables = load_tables(out_dir)
        return _score_tables(tables, counts, predictor)


def raw_inputs_from_patient(risk: Dict[str, Any]) -> Dict[str, int]:
    """Recover simulator raw inputs from a stored patient risk payload."""

    keys = {spec["key"] for spec in SIM_INPUTS}
    raw: Dict[str, int] = {}
    for factor in risk.get("factors", []):
        if factor.get("feature") in keys:
            value = factor.get("raw_value", factor.get("value", 0))
            raw[factor["feature"]] = int(round(float(value)))
    return raw
