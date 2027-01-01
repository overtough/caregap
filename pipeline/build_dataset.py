"""Build the CareGap Radar cohort, temporal model, explanations and dashboard JSON.

Usage:
    python -m pipeline.build_dataset \
        --raw-dir data/raw/csv \
        --out-dir data/processed
"""

from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pandas as pd

from .briefs import (
    build_grounded_brief,
    feature_narrative,
    filter_and_validate_brief,
)
from .data_io import clean_name, group_by_patient, load_tables
from .domain import (
    ACUTE_UNPLANNED_CLASSES,
    CHRONIC_CATEGORY_LABELS,
    TIER_CUTS,
    condition_display_label,
)
from .features import (
    CANONICAL_OBS,
    FEATURE_META,
    extract_patient_snapshot,
    prepare_canonical_observations,
)
from .modeling import train_and_explain
from .llm_brief import generate_llm_brief, llm_available


PRIMARY_FEATURE_KEYS = [
    "sbp",
    "hba1c",
    "egfr",
    "ldl",
    "bmi",
    "glucose",
    "creatinine",
    "dbp",
]


def _iso_date(ts) -> str | None:
    if ts is None or pd.isna(ts):
        return None
    return pd.Timestamp(ts).strftime("%Y-%m-%d")


def _iso_dt(ts) -> str | None:
    if ts is None or pd.isna(ts):
        return None
    return pd.Timestamp(ts).isoformat()


def _decimal_places(key: str) -> int:
    return 1 if key in {"hba1c", "bmi", "weight"} else 0


def _patient_display(patient: pd.Series) -> Dict[str, Any]:
    first = clean_name(patient.get("FIRST", ""))
    last = clean_name(patient.get("LAST", ""))
    name = f"{first} {last}".strip() or str(patient["Id"])[:8]
    sex = "Female" if str(patient.get("GENDER", "")).upper() == "F" else "Male"
    return {
        "name": name,
        "first": first,
        "last": last,
        "sex": sex,
        "gender_code": str(patient.get("GENDER", "")),
        "race": str(patient.get("RACE", "")),
        "ethnicity": str(patient.get("ETHNICITY", "")),
        "city": str(patient.get("CITY", "")),
        "state": str(patient.get("STATE", "")),
        "birthdate": _iso_date(patient.get("BIRTHDATE")),
    }


def _evidence_rank(kind: str) -> int:
    return {"patient": 0, "encounter": 1, "condition": 2, "medication": 3, "observation": 4}.get(kind, 5)


def _add_patient_evidence(ev: Dict[str, Any], patient: pd.Series, display: Dict[str, Any]) -> None:
    key = f"patient:{patient['Id']}"
    ev[key] = {
        "key": key,
        "table": "patients",
        "source_file": "patients.csv",
        "source_row": int(patient["ROW"]),
        "record_id": str(patient["Id"]),
        "timestamp": _iso_date(patient.get("BIRTHDATE")),
        "title": "Patient demographic record",
        "value": f"{display['sex']}, born {display['birthdate']}",
        "detail": f"{display['race']} · {display['ethnicity']} · {display['city']}, {display['state']}",
        "kind": "patient",
    }


def _add_encounter_evidence(ev: Dict[str, Any], e: Dict[str, Any]) -> None:
    ev[e["k"]] = {
        "key": e["k"],
        "table": "encounters",
        "source_file": "encounters.csv",
        "source_row": int(e["row"]),
        "record_id": e["id"],
        "timestamp": _iso_dt(e["t"]),
        "title": f"{e['encounter_class'].title()} encounter — {e['description']}",
        "value": e.get("reason") or e["description"],
        "detail": f"Encounter class: {e['encounter_class']}"
        + (f" · claim ${e['cost']:,.0f}" if e.get("cost") is not None else ""),
        "kind": "encounter",
    }


def _add_condition_evidence(ev: Dict[str, Any], c: Dict[str, Any]) -> None:
    ev[c["k"]] = {
        "key": c["k"],
        "table": "conditions",
        "source_file": "conditions.csv",
        "source_row": int(c["row"]),
        "record_id": f"row {c['row']}",
        "timestamp": _iso_dt(c["t"]),
        "title": f"Condition — {c['description']}",
        "value": f"Active at snapshot" if pd.isna(c["end"]) or c["end"] > c["t"] else "Resolved",
        "detail": f"Code {c['code']} · onset {_iso_date(c['t'])}"
        + (f" · resolved {_iso_date(c['end'])}" if not pd.isna(c["end"]) else ""),
        "kind": "condition",
    }


def _add_medication_evidence(ev: Dict[str, Any], m: Dict[str, Any]) -> None:
    classes = ", ".join(m["classes"]) if m["classes"] else "unclassified"
    ev[m["k"]] = {
        "key": m["k"],
        "table": "medications",
        "source_file": "medications.csv",
        "source_row": int(m["row"]),
        "record_id": f"row {m['row']}",
        "timestamp": _iso_dt(m["t"]),
        "title": f"Medication — {m['description']}",
        "value": f"Started {_iso_date(m['t'])}"
        + ("" if pd.isna(m["end"]) else f"; stop {_iso_date(m['end'])}"),
        "detail": f"Therapeutic class tag: {classes}",
        "kind": "medication",
    }


def _add_obs_evidence(ev: Dict[str, Any], p: Dict[str, Any]) -> None:
    cfg = CANONICAL_OBS[p["obs_key"]]
    decimals = cfg.get("decimals", 0)
    ev[p["k"]] = {
        "key": p["k"],
        "table": "observations",
        "source_file": "observations.csv",
        "source_row": int(p["row"]),
        "record_id": f"row {p['row']}",
        "timestamp": _iso_dt(p["t"]),
        "title": f"{cfg['label']} — {p['v']:.{decimals}f} {cfg['unit']}",
        "value": f"{p['v']:.{decimals}f} {cfg['unit']}",
        "detail": f"{p['description']} · code {p['code']} · encounter {p['encounter'][:8]}",
        "kind": "observation",
    }


def _add_procedure_evidence(ev: Dict[str, Any], p: Dict[str, Any]) -> None:
    ev[p["k"]] = {
        "key": p["k"],
        "table": "procedures",
        "source_file": "procedures.csv",
        "source_row": int(p["row"]),
        "record_id": f"row {p['row']}",
        "timestamp": _iso_dt(p["t"]),
        "title": f"Procedure — {p['description']}",
        "value": p["description"],
        "detail": f"Code {p['code']} · encounter {p['encounter'][:8]}",
        "kind": "procedure",
    }


def build_cohort(raw_dir: Path) -> tuple[pd.DataFrame, Dict[str, Any], Dict[str, Any]]:
    tables = load_tables(raw_dir)
    patients = tables["patients"]
    encounters = tables["encounters"]
    conditions = tables["conditions"]
    medications = tables["medications"]
    observations = tables["observations"]
    obs_canon = prepare_canonical_observations(observations)

    enc_by = group_by_patient(encounters)
    cond_by = group_by_patient(conditions)
    med_by = group_by_patient(medications)
    proc_by = group_by_patient(tables["procedures"]) if "procedures" in tables else {}
    obs_by = group_by_patient(obs_canon)
    all_obs_by = group_by_patient(observations)

    # Event horizon per patient: latest event across all event tables.
    last_event: Dict[str, pd.Timestamp] = {}
    for label, df_, date_col in [
        ("encounters", encounters, "START"),
        ("observations", observations, "DATE"),
        ("conditions", conditions, "START"),
        ("medications", medications, "START"),
    ]:
        if df_.empty:
            continue
        for pid, ts in df_.groupby("PATIENT")[date_col].max().items():
            if pd.isna(ts):
                continue
            if pid not in last_event or ts > last_event[pid]:
                last_event[pid] = ts

    snapshots: Dict[str, pd.Timestamp] = {
        pid: ts - pd.Timedelta(days=365) for pid, ts in last_event.items()
    }

    rows: List[Dict[str, Any]] = []
    states: Dict[str, Dict[str, Any]] = {}
    excluded_counts = Counter()

    for _, patient in patients.iterrows():
        pid = str(patient["Id"])
        snapshot = snapshots.get(pid)
        if snapshot is None or snapshot <= pd.Timestamp("2000-01-01", tz="UTC"):
            excluded_counts["no_recent_event_horizon"] += 1
            continue
        if pd.notna(patient.get("BIRTHDATE")):
            age = (snapshot - patient["BIRTHDATE"]).days / 365.25
        else:
            age = -1
        if age < 18:
            excluded_counts["under_18"] += 1
            continue
        death = patient.get("DEATHDATE")
        if pd.notna(death) and death <= snapshot:
            excluded_counts["deceased_before_snapshot"] += 1
            continue
        p_enc = enc_by.get(pid)
        prior_window = (
            p_enc[(p_enc["START"] <= snapshot) & (p_enc["START"] >= snapshot - pd.Timedelta(days=730))]
            if p_enc is not None
            else None
        )
        if prior_window is None or prior_window.empty:
            excluded_counts["no_encounter_in_prior_2y"] += 1
            continue
        state = extract_patient_snapshot(
            patient=patient,
            patient_encounters=p_enc,
            patient_conditions=cond_by.get(pid),
            patient_medications=med_by.get(pid),
            patient_observations=obs_by.get(pid),
            patient_procedures=proc_by.get(pid),
            snapshot=snapshot,
        )
        # Label: unplanned emergency or acute inpatient encounter strictly in the future.
        future = (
            p_enc[(p_enc["START"] > snapshot) & (p_enc["START"] <= snapshot + pd.Timedelta(days=365))]
            if p_enc is not None
            else pd.DataFrame()
        )
        label = int(
            (not future.empty)
            and future["ENCOUNTERCLASS"].isin(ACUTE_UNPLANNED_CLASSES).any()
        )
        rows.append(
            {
                "patient": patient,
                "patient_id": pid,
                "snapshot": snapshot,
                "label": label,
                "features": state["features"],
                "feature_evidence": state["feature_evidence"],
                "state": state,
            }
        )
        states[pid] = state

    print(
        f"Cohort: {len(rows)} adults with 2-year prior activity · "
        f"event rate {np.mean([r['label'] for r in rows]):.3f} · "
        f"excluded {dict(excluded_counts)}"
    )
    if len(rows) < 50:
        raise RuntimeError("Not enough eligible patients to train the model")
    return tables, {"rows": rows, "states": states, "obs_canon": obs_canon}, {"excluded": dict(excluded_counts)}


def _trend_payload(series: Dict[str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    out = []
    for key in PRIMARY_FEATURE_KEYS:
        if key not in series or not series[key]:
            continue
        cfg = CANONICAL_OBS[key]
        points = []
        for p in series[key]:
            points.append([_iso_date(p["t"]), round(float(p["v"]), 4), p["k"]])
        out.append(
            {
                "key": key,
                "label": cfg["label"],
                "short": cfg["short"],
                "unit": cfg["unit"],
                "decimals": cfg.get("decimals", 0),
                "reference_high": cfg.get("reference_high"),
                "reference_low": cfg.get("reference_low"),
                "points": points,
            }
        )
    return out


def _patient_payload(
    row: Dict[str, Any],
    *,
    base_rate: float,
    use_llm: bool = False,
) -> Dict[str, Any]:
    patient = row["patient"]
    pid = row["patient_id"]
    state = row["state"]
    display = _patient_display(patient)

    evidence: Dict[str, Any] = {}
    _add_patient_evidence(evidence, patient, display)
    for e in state["prior_encounters"]:
        _add_encounter_evidence(evidence, e)
    for c in state["active_conditions"]:
        _add_condition_evidence(evidence, c)
    for m in state["active_medications"]:
        _add_medication_evidence(evidence, m)
    for p in state["procedures_12m"]:
        _add_procedure_evidence(evidence, p)
    for pts in state["series"].values():
        for p in pts:
            _add_obs_evidence(evidence, p)

    # Enrich explanations with narrative labels for the UI and brief.
    risk_obj: Dict[str, Any] = {
        "probability": row["risk_probability"],
        "tier": row["risk_tier"],
        "logit": row.get("logit"),
        "intercept": row.get("intercept"),
        "top_drivers": [],
        "protective_factors": [],
        "factors": [],
    }
    for source, dest in (
        (row.get("top_drivers", []), "top_drivers"),
        (row.get("protective_factors", []), "protective_factors"),
    ):
        items = []
        for item in source:
            copy = dict(item)
            copy["narrative"] = feature_narrative(item, state)
            copy["evidence_keys"] = [k for k in copy.get("evidence_keys", []) if k in evidence]
            items.append(copy)
        risk_obj[dest] = items
    for item in sorted(
        row.get("explanations", []),
        key=lambda x: abs(x["contribution"]),
        reverse=True,
    ):
        copy = dict(item)
        copy["narrative"] = feature_narrative(item, state)
        copy["evidence_keys"] = [k for k in copy.get("evidence_keys", []) if k in evidence]
        risk_obj["factors"].append(copy)

    # Brief is composed from the same structured facts and then citation-validated.
    brief = build_grounded_brief(
        patient={"id": pid, "name": display["name"]},
        state=state,
        risk=risk_obj,
        base_rate=base_rate,
    )
    brief = filter_and_validate_brief(brief, set(evidence.keys()))
    if use_llm and llm_available():
        try:
            llm_brief = generate_llm_brief(
                patient_name=display["name"],
                deterministic_brief=brief,
                evidence=evidence,
            )
            llm_brief = filter_and_validate_brief(llm_brief, set(evidence.keys()))
            if (llm_brief.get("grounding", {}).get("statements", 0) >= 3) and (
                llm_brief.get("grounding", {}).get("ungrounded", 1) == 0
            ):
                brief = llm_brief
        except Exception as exc:  # keep clinician-safe deterministic fallback
            print(f"LLM brief fallback for {pid}: {exc}")

    gaps_out = []
    for gap in state["gaps"]:
        gaps_out.append(
            {
                "id": gap["id"],
                "title": gap["title"],
                "category": gap["category"],
                "severity": gap["severity"],
                "detail": gap["detail"],
                "action": gap["action"],
                "evidence_keys": [k for k in gap["evidence_keys"] if k in evidence],
                "rank": gap["rank"],
            }
        )
    for gap in gaps_out:
        if not gap["evidence_keys"]:
            gap["evidence_keys"] = [f"patient:{pid}"]

    active_problems = []
    for c in sorted(
        state["active_conditions"],
        key=lambda c: (not c["chronic"], str(c["description"])),
    ):
        active_problems.append(
            {
                "k": c["k"],
                "date": _iso_date(c["t"]),
                "description": c["description"],
                "label": condition_display_label(c["description"]),
                "chronic": c["chronic"],
                "categories": c["categories"],
            }
        )
    active_meds = [
        {
            "k": m["k"],
            "date": _iso_date(m["t"]),
            "description": m["description"],
            "classes": m["classes"],
        }
        for m in sorted(state["active_medications"], key=lambda m: str(m["description"]))
    ]
    timeline = [
        {
            "k": e["k"],
            "date": _iso_date(e["t"]),
            "timestamp": _iso_dt(e["t"]),
            "class": e["encounter_class"],
            "description": e["description"],
            "reason": e["reason"],
            "cost": round(e["cost"], 2) if e.get("cost") is not None else None,
        }
        for e in sorted(state["prior_encounters"], key=lambda x: x["t"], reverse=True)
    ]
    snapshot_date = _iso_date(state["snapshot"])
    horizon_end = _iso_date(state["snapshot"] + pd.Timedelta(days=365))

    return {
        "patient": {
            "id": pid,
            **display,
            "age": int(round(state["age"])),
            "snapshot_date": snapshot_date,
            "horizon_end": horizon_end,
            "record_count": len(evidence),
        },
        "stats": {
            "active_chronic_conditions": len(state["active_chronic"]),
            "active_conditions": len(state["active_conditions"]),
            "active_medications": len(state["active_medications"]),
            "encounters_total": len(state["prior_encounters"]),
            "encounters_12m": len(state["encounters_12m"]),
            "ed_12m": len(state["ed_12m"]),
            "inpatient_12m": len(state["inpatient_12m"]),
            "care_gaps": len(gaps_out),
            "days_since_last_visit": state["days_since_last_visit"],
            "last_encounter_date": _iso_date(state["prior_encounters"][-1]["t"])
            if state["prior_encounters"]
            else None,
            "evidence_records": len(evidence),
        },
        "risk": risk_obj,
        "care_gaps": gaps_out,
        "brief": brief,
        "trends": _trend_payload(state["series"]),
        "timeline": timeline,
        "active_problems": active_problems,
        "active_medications": active_meds,
        "evidence": evidence,
        "evidence_order": sorted(
            evidence.keys(),
            key=lambda k: (_evidence_rank(evidence[k]["kind"]), str(evidence[k]["timestamp"]), k),
        ),
    }


def _cohort_summary_row(row: Dict[str, Any]) -> Dict[str, Any]:
    state = row["state"]
    display = _patient_display(row["patient"])
    patient = row["patient"]
    gaps = state["gaps"]
    chronic_cats = sorted(
        {c for cond in state["active_chronic"] for c in cond["categories"]}
        & set(CHRONIC_CATEGORY_LABELS)
    )
    primary = [
        CHRONIC_CATEGORY_LABELS[c]
        for c in chronic_cats
    ][:4]
    if not primary:
        primary = [c["description"] for c in state["active_conditions"][:2]]
    return {
        "id": row["patient_id"],
        "name": display["name"],
        "first": display["first"],
        "last": display["last"],
        "age": int(round(state["age"])),
        "sex": display["sex"],
        "risk_probability": row["risk_probability"],
        "risk_tier": row["risk_tier"],
        "snapshot_date": _iso_date(state["snapshot"]),
        "care_gap_count": len(gaps),
        "high_gap_count": sum(1 for g in gaps if g["severity"] == "high"),
        "top_gap": gaps[0]["title"] if gaps else None,
        "top_gap_severity": gaps[0]["severity"] if gaps else None,
        "chronic_count": len(state["active_chronic"]),
        "primary_conditions": primary,
        "active_med_count": len(state["active_medications"]),
        "ed_12m": len(state["ed_12m"]),
        "inpatient_12m": len(state["inpatient_12m"]),
        "encounters_12m": len(state["encounters_12m"]),
        "last_encounter_date": _iso_date(state["prior_encounters"][-1]["t"])
        if state["prior_encounters"]
        else None,
    }


def run(
    raw_dir: Path,
    out_dir: Path,
    split_date: str = "2019-01-01",
    use_llm: bool = False,
) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    patients_dir = out_dir / "patients"
    patients_dir.mkdir(parents=True, exist_ok=True)
    # Clear stale patient JSON files so deleted/changed cohorts do not linger.
    for old in patients_dir.glob("*.json"):
        old.unlink()

    tables, bundle, diagnostics = build_cohort(raw_dir)
    rows: List[Dict[str, Any]] = bundle["rows"]
    model_out = train_and_explain(rows, split_date=split_date)
    model_summary = model_out["summary"]
    base_rate = model_summary["training_event_rate_all"]

    cohort_rows = []
    for row in rows:
        payload = _patient_payload(row, base_rate=base_rate, use_llm=use_llm)
        with open(patients_dir / f"{row['patient_id']}.json", "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if row["patient_id"] in {r["patient_id"] for r in rows}:
            cohort_rows.append(_cohort_summary_row(row))

    cohort_rows.sort(key=lambda r: (-r["risk_probability"], r["name"]))
    tier_counts = Counter(r["risk_tier"] for r in cohort_rows)
    gap_counter = Counter()
    category_counter = Counter()
    for row in rows:
        for gap in row["state"]["gaps"]:
            gap_counter[gap["title"]] += 1
            category_counter[gap["category"]] += 1
    snapshots = [r["snapshot"] for r in rows]
    cohort_meta = {
        "n_patients": len(cohort_rows),
        "tier_counts": {
            "High": tier_counts.get("High", 0),
            "Medium": tier_counts.get("Medium", 0),
            "Low": tier_counts.get("Low", 0),
        },
        "tier_cuts": TIER_CUTS,
        "mean_risk": round(float(np.mean([r["risk_probability"] for r in rows])), 4),
        "event_rate": round(float(base_rate), 4),
        "snapshot_min": _iso_date(min(snapshots)),
        "snapshot_max": _iso_date(max(snapshots)),
        "top_gaps": [
            {"title": title, "count": count} for title, count in gap_counter.most_common(8)
        ],
        "gap_categories": dict(category_counter.most_common()),
        "excluded": diagnostics.get("excluded", {}),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dataset": "Synthea synthetic patients — sample CSV April 2020",
        "snapshot_definition": (
            "Per-patient prospective landmark: 365 days before the last recorded event "
            "(encounter, observation, condition, or medication). Features use records at or "
            "before the snapshot; the label uses emergency/inpatient encounters strictly after it."
        ),
    }
    cohort_payload = {"meta": cohort_meta, "patients": cohort_rows}
    with open(out_dir / "cohort.json", "w", encoding="utf-8") as f:
        json.dump(cohort_payload, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))

    metrics = {
        **model_summary,
        "cohort": {
            "n_patients": len(cohort_rows),
            "event_rate": cohort_meta["event_rate"],
            "tier_counts": cohort_meta["tier_counts"],
            "snapshot_min": cohort_meta["snapshot_min"],
            "snapshot_max": cohort_meta["snapshot_max"],
            "tier_cuts": TIER_CUTS,
        },
        "leakage_guard": {
            "feature_cutoff": "All features, care gaps, trends, and brief facts use rows with timestamp <= snapshot.",
            "outcome_window": "Label uses encounters with START strictly > snapshot and <= snapshot + 365 days.",
            "temporal_split": f"Temporal holdout: train snapshots < {split_date}, test snapshots >= {split_date}.",
            "final_model": "Refit on all eligible snapshots after validation; no patient-level label is used as a feature.",
            "missing_values": "Imputed with the training-fold mean inside the model pipeline; missingness is flagged in explanations.",
        },
    }
    with open(out_dir / "metrics.json", "w", encoding="utf-8") as f:
        json.dump(metrics, f, ensure_ascii=False, allow_nan=False, indent=2)

    # Auditable tabular file for referees / notebooks.
    audit_rows = []
    for row in rows:
        rec = {
            "patient_id": row["patient_id"],
            "snapshot_date": _iso_date(row["snapshot"]),
            "label_unplanned_12m": row["label"],
            "risk_probability": row["risk_probability"],
            "risk_tier": row["risk_tier"],
        }
        rec.update(row["features"])
        audit_rows.append(rec)
    pd.DataFrame(audit_rows).to_csv(out_dir / "eval_cohort.csv", index=False)
    with open(out_dir / "feature_meta.json", "w", encoding="utf-8") as f:
        json.dump(FEATURE_META, f, ensure_ascii=False, indent=2)

    print("Temporal validation:", json.dumps(model_summary["temporal_validation"], indent=2))
    print("CV:", model_summary["cv_metrics"])
    print("Tier counts:", cohort_meta["tier_counts"])
    print("Top gaps:", cohort_meta["top_gaps"][:5])
    return {"cohort": cohort_meta, "metrics": metrics}


def main() -> None:
    parser = argparse.ArgumentParser(description="Build CareGap Radar data and model")
    parser.add_argument("--raw-dir", default="data/raw/csv")
    parser.add_argument("--out-dir", default="data/processed")
    parser.add_argument("--split-date", default="2019-01-01")
    parser.add_argument(
        "--use-llm",
        action="store_true",
        help="Rewrite briefs with an OpenAI-compatible endpoint (env config); falls back per patient.",
    )
    args = parser.parse_args()
    run(
        Path(args.raw_dir),
        Path(args.out_dir),
        split_date=args.split_date,
        use_llm=args.use_llm,
    )


if __name__ == "__main__":
    main()
