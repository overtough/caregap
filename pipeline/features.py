"""Temporal feature engineering and deterministic care-gap detection.

Everything in this module operates on a single, explicit snapshot date.
Only records with a source timestamp <= snapshot are allowed into features.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List

import numpy as np
import pandas as pd

from .domain import (
    CHRONIC_CATEGORIES,
    CHRONIC_CATEGORY_LABELS,
    LAB_RECENCY_DAYS,
    condition_categories,
    is_unplanned_acute_encounter,
    medication_classes,
)


CANONICAL_OBS = {
    "sbp": {
        "names": ["Systolic Blood Pressure"],
        "label": "Systolic blood pressure",
        "short": "SBP",
        "unit": "mmHg",
        "decimals": 0,
        "reference_high": 140,
        "panel": True,
    },
    "dbp": {
        "names": ["Diastolic Blood Pressure"],
        "label": "Diastolic blood pressure",
        "short": "DBP",
        "unit": "mmHg",
        "decimals": 0,
        "reference_high": 90,
        "panel": False,
    },
    "hba1c": {
        "names": ["Hemoglobin A1c/Hemoglobin.total in Blood"],
        "label": "Hemoglobin A1c",
        "short": "HbA1c",
        "unit": "%",
        "decimals": 1,
        "reference_high": 7.0,
        "panel": True,
    },
    "egfr": {
        "names": [
            "Estimated Glomerular Filtration Rate",
            "Glomerular filtration rate/1.73 sq M.predicted",
        ],
        "label": "Estimated glomerular filtration rate",
        "short": "eGFR",
        "unit": "mL/min/1.73m²",
        "decimals": 0,
        "reference_low": 60,
        "panel": True,
    },
    "ldl": {
        "names": ["Low Density Lipoprotein Cholesterol"],
        "label": "LDL cholesterol",
        "short": "LDL",
        "unit": "mg/dL",
        "decimals": 0,
        "reference_high": 130,
        "panel": True,
    },
    "total_chol": {
        "names": ["Total Cholesterol"],
        "label": "Total cholesterol",
        "short": "TC",
        "unit": "mg/dL",
        "decimals": 0,
        "panel": False,
    },
    "glucose": {
        "names": ["Glucose"],
        "label": "Glucose",
        "short": "Glucose",
        "unit": "mg/dL",
        "decimals": 0,
        "panel": False,
    },
    "creatinine": {
        "names": ["Creatinine"],
        "label": "Creatinine",
        "short": "Creatinine",
        "unit": "mg/dL",
        "decimals": 1,
        "panel": False,
    },
    "bmi": {
        "names": ["Body Mass Index"],
        "label": "Body mass index",
        "short": "BMI",
        "unit": "kg/m²",
        "decimals": 1,
        "panel": False,
    },
    "weight": {
        "names": ["Body Weight"],
        "label": "Body weight",
        "short": "Weight",
        "unit": "kg",
        "decimals": 1,
        "panel": False,
    },
    "heart_rate": {
        "names": ["Heart rate"],
        "label": "Heart rate",
        "short": "HR",
        "unit": "/min",
        "decimals": 0,
        "panel": False,
    },
    "resp_rate": {
        "names": ["Respiratory rate"],
        "label": "Respiratory rate",
        "short": "RR",
        "unit": "/min",
        "decimals": 0,
        "panel": False,
    },
}

DESCRIPTION_TO_OBS_KEY = {
    name: key for key, cfg in CANONICAL_OBS.items() for name in cfg["names"]
}

FEATURE_META = [
    {
        "key": "active_condition_count",
        "label": "Active conditions (all)",
        "unit": "conditions",
        "kind": "count",
    },
    {
        "key": "log_enc_730",
        "label": "Encounters, prior 24 months (log-scaled)",
        "unit": "encounters",
        "kind": "utilization",
        "raw_key": "enc_730_count",
    },
    {
        "key": "log_unplanned_730",
        "label": "ED / inpatient encounters, prior 24 months (log-scaled)",
        "unit": "encounters",
        "kind": "utilization",
        "raw_key": "unplanned_730_count",
    },
    {
        "key": "log_proc_365",
        "label": "Procedures, prior 12 months (log-scaled)",
        "unit": "procedures",
        "kind": "utilization",
        "raw_key": "proc_365_count",
    },
    {
        "key": "log_amb_365",
        "label": "Ambulatory visits, prior 12 months (log-scaled)",
        "unit": "visits",
        "kind": "utilization",
        "raw_key": "amb_365",
    },
    {"key": "egfr_low", "label": "eGFR <60", "kind": "lab"},
    {"key": "ldl_high", "label": "LDL ≥130 mg/dL", "kind": "lab"},
    {
        "key": "clinical_red_flag_count",
        "label": "Abnormal lab / vital flags",
        "unit": "flags",
        "kind": "count",
    },
]

FEATURE_KEYS = [item["key"] for item in FEATURE_META]


def prepare_canonical_observations(obs: pd.DataFrame) -> pd.DataFrame:
    out = obs.copy()
    out["OBS_KEY"] = out["DESCRIPTION"].map(DESCRIPTION_TO_OBS_KEY)
    out["VALUE_NUM"] = pd.to_numeric(out["VALUE"], errors="coerce")
    out = out.dropna(subset=["OBS_KEY", "VALUE_NUM", "DATE"])
    out = out.sort_values(["PATIENT", "OBS_KEY", "DATE", "ROW"], kind="stable")
    return out


def patient_obs_record(row: pd.Series) -> Dict[str, Any]:
    key = row["OBS_KEY"]
    cfg = CANONICAL_OBS[key]
    return {
        "k": f"obs:{int(row['ROW'])}",
        "row": int(row["ROW"]),
        "t": row["DATE"],
        "v": float(row["VALUE_NUM"]),
        "unit": cfg["unit"],
        "obs_key": key,
        "code": str(row.get("CODE", "")),
        "description": str(row.get("DESCRIPTION", "")),
        "encounter": str(row.get("ENCOUNTER", "")),
    }


def encounter_record(row: pd.Series) -> Dict[str, Any]:
    return {
        "k": f"enc:{row['Id']}",
        "id": str(row["Id"]),
        "row": int(row["ROW"]),
        "t": row["START"],
        "end": row["STOP"],
        "encounter_class": str(row["ENCOUNTERCLASS"]),
        "description": str(row["DESCRIPTION"]),
        "reason": str(row["REASONDESCRIPTION"]) if pd.notna(row["REASONDESCRIPTION"]) else "",
        "code": str(row["CODE"]),
        "cost": float(row["TOTAL_CLAIM_COST"]) if pd.notna(row["TOTAL_CLAIM_COST"]) else None,
    }


def condition_record(row: pd.Series) -> Dict[str, Any]:
    cats = condition_categories(str(row["DESCRIPTION"]))
    return {
        "k": f"cond:{int(row['ROW'])}",
        "row": int(row["ROW"]),
        "t": row["START"],
        "end": row["STOP"],
        "description": str(row["DESCRIPTION"]),
        "code": str(row["CODE"]),
        "encounter": str(row.get("ENCOUNTER", "")),
        "categories": sorted(cats),
        "chronic": bool(cats & CHRONIC_CATEGORIES),
    }


def medication_record(row: pd.Series) -> Dict[str, Any]:
    classes = medication_classes(str(row["DESCRIPTION"]))
    return {
        "k": f"med:{int(row['ROW'])}",
        "row": int(row["ROW"]),
        "t": row["START"],
        "end": row["STOP"],
        "description": str(row["DESCRIPTION"]),
        "code": str(row["CODE"]),
        "encounter": str(row.get("ENCOUNTER", "")),
        "classes": sorted(classes),
    }


def procedure_record(row: pd.Series) -> Dict[str, Any]:
    return {
        "k": f"proc:{int(row['ROW'])}",
        "row": int(row["ROW"]),
        "t": row["DATE"],
        "description": str(row["DESCRIPTION"]),
        "code": str(row["CODE"]),
        "encounter": str(row.get("ENCOUNTER", "")),
        "cost": float(row["BASE_COST"]) if pd.notna(row.get("BASE_COST")) else None,
    }


def _days_between(later: pd.Timestamp, earlier: pd.Timestamp | None) -> int | None:
    if earlier is None or pd.isna(earlier):
        return None
    return int((later - earlier).days)


def _dedupe(keys: Iterable[str]) -> List[str]:
    seen = set()
    out: List[str] = []
    for key in keys:
        if key and key not in seen:
            seen.add(key)
            out.append(key)
    return out


def _series_delta(
    series: List[Dict[str, Any]], snapshot: pd.Timestamp, window_days: int = 365
) -> tuple[float | None, str | None, str | None]:
    """Change between first and last measurement in the prior window."""
    start = snapshot - pd.Timedelta(days=window_days)
    points = [p for p in series if start <= p["t"] <= snapshot]
    if len(points) < 2:
        return None, None, None
    first = points[0]
    last = points[-1]
    return round(float(last["v"] - first["v"]), 4), first["k"], last["k"]


def _latest_in_window(
    series: List[Dict[str, Any]] | None, snapshot: pd.Timestamp, window_days: int
):
    if not series:
        return None
    latest = series[-1]
    if _days_between(snapshot, latest["t"]) is None:
        return None
    if _days_between(snapshot, latest["t"]) > window_days:
        return None
    return latest


def _add_gap(
    gaps: List[Dict[str, Any]],
    *,
    gap_id: str,
    title: str,
    category: str,
    severity: str,
    detail: str,
    action: str,
    evidence_keys: Iterable[str],
) -> None:
    priority = {"high": 3, "medium": 2, "low": 1}[severity]
    gaps.append(
        {
            "id": gap_id,
            "title": title,
            "category": category,
            "severity": severity,
            "detail": detail,
            "action": action,
            "evidence_keys": _dedupe(evidence_keys),
            "priority": priority,
        }
    )


def _care_gaps(
    *,
    snapshot: pd.Timestamp,
    active_conditions: List[Dict[str, Any]],
    active_meds: List[Dict[str, Any]],
    encounters_12m: List[Dict[str, Any]],
    last_encounter: Dict[str, Any] | None,
    series: Dict[str, List[Dict[str, Any]]],
    latest: Dict[str, Dict[str, Any] | None],
    deltas: Dict[str, tuple],
    days_since_last_visit: int | None,
) -> List[Dict[str, Any]]:
    gaps: List[Dict[str, Any]] = []
    active_cats = {c for cond in active_conditions for c in cond["categories"]}
    active_chronic = [c for c in active_conditions if c["chronic"]]

    def conds_for(cat: str) -> List[Dict[str, Any]]:
        return [c for c in active_conditions if cat in c["categories"]]

    def cond_keys(cat: str) -> List[str]:
        return [c["k"] for c in conds_for(cat)]

    med_classes = {cls for med in active_meds for cls in med["classes"]}
    med_keys = [m["k"] for m in active_meds]
    chronic_med_keys = [m["k"] for m in active_meds if set(m["classes"]) & CHRONIC_CATEGORIES]

    def last_stopped_med(cls: str):
        stopped = [
            m
            for m in active_meds
            if cls in m["classes"]
        ]
        return stopped

    def stopped_near_snapshot(cls: str):
        """Not used for active meds; kept for clarity of the rule engine."""
        return None

    def format_date(ts) -> str:
        return pd.Timestamp(ts).strftime("%b %d, %Y")

    # ---- Diabetes monitoring / control / therapy -------------------------
    dm_conds = conds_for("diabetes")
    if dm_conds:
        dm_keys = [c["k"] for c in dm_conds]
        a1c = latest.get("hba1c")
        days = _days_between(snapshot, a1c["t"]) if a1c else None
        if a1c is None or (days is not None and days > 180):
            sev = "high" if a1c is None or (days is not None and days > 270) else "medium"
            if a1c is None:
                detail = "No HbA1c result is recorded in the structured laboratory feeds."
                ev = dm_keys
            else:
                detail = (
                    f"Last HbA1c was {a1c['v']:.1f}% on {format_date(a1c['t'])} "
                    f"({days} days before this snapshot)."
                )
                ev = dm_keys + [a1c["k"]]
            _add_gap(
                gaps,
                gap_id="diabetes-monitoring",
                title="Diabetes monitoring overdue",
                category="monitoring",
                severity=sev,
                detail=detail,
                action="Order HbA1c before or at the visit.",
                evidence_keys=ev,
            )
        if a1c is not None and a1c["v"] >= 8.0:
            sev = "high" if a1c["v"] >= 9.0 else "medium"
            _add_gap(
                gaps,
                gap_id="diabetes-control",
                title="HbA1c above target",
                category="control",
                severity=sev,
                detail=(
                    f"Latest HbA1c is {a1c['v']:.1f}% on {format_date(a1c['t'])} "
                    "(above the usual 7-8% individualized target)."
                ),
                action="Review adherence, hypoglycemia risk, and treatment intensification.",
                evidence_keys=[a1c["k"]] + dm_keys[:2],
            )
        if "glucose_lowering" not in med_classes:
            candidates = [m for m in active_meds]
            _add_gap(
                gaps,
                gap_id="diabetes-therapy",
                title="No glucose-lowering therapy documented",
                category="therapy",
                severity="medium",
                detail=(
                    "Active diabetes is documented, but no metformin, insulin, or other "
                    "glucose-lowering medication appears on the active medication list."
                ),
                action="Confirm whether therapy was stopped, declined, or is missing from the list.",
                evidence_keys=dm_keys + [m["k"] for m in candidates],
            )
        delta = deltas.get("hba1c", (None, None, None))[0]
        if delta is not None and delta >= 0.5:
            _, first_k, last_k = deltas["hba1c"]
            _add_gap(
                gaps,
                gap_id="hba1c-trend",
                title="Rising HbA1c trend",
                category="trend",
                severity="low",
                detail=f"HbA1c increased by {delta:+.1f} percentage points over the prior 12 months.",
                action="Review diet, medication adherence, and interval monitoring.",
                evidence_keys=[first_k, last_k] + dm_keys[:1],
            )

    # ---- Hypertension monitoring / control / therapy ----------------------
    htn_conds = conds_for("hypertension")
    if htn_conds:
        htn_keys = [c["k"] for c in htn_conds]
        sbp = latest.get("sbp")
        dbp = latest.get("dbp")
        bp_dates = [x["t"] for x in (sbp, dbp) if x is not None]
        bp_days = _days_between(snapshot, max(bp_dates)) if bp_dates else None
        if bp_days is None or bp_days > 180:
            sev = "high" if bp_days is None or bp_days > 365 else "medium"
            if bp_days is None:
                detail = "No blood-pressure reading is recorded in the structured vitals."
            else:
                detail = f"Last blood-pressure reading was {bp_days} days before this snapshot."
            ev = htn_keys + [x["k"] for x in (sbp, dbp) if x is not None]
            _add_gap(
                gaps,
                gap_id="hypertension-monitoring",
                title="Blood pressure monitoring overdue",
                category="monitoring",
                severity=sev,
                detail=detail,
                action="Obtain a seated blood-pressure reading at the visit.",
                evidence_keys=ev,
            )
        if (sbp is not None and sbp["v"] >= 140) or (dbp is not None and dbp["v"] >= 90):
            sev = (
                "high"
                if (sbp is not None and sbp["v"] >= 160)
                or (dbp is not None and dbp["v"] >= 100)
                else "medium"
            )
            bits = []
            if sbp:
                bits.append(f"SBP {sbp['v']:.0f} mmHg")
            if dbp:
                bits.append(f"DBP {dbp['v']:.0f} mmHg")
            _add_gap(
                gaps,
                gap_id="hypertension-control",
                title="Blood pressure above target",
                category="control",
                severity=sev,
                detail=f"Latest reading: {', '.join(bits)}.",
                action="Confirm measurement technique and review antihypertensive therapy.",
                evidence_keys=[x["k"] for x in (sbp, dbp) if x is not None] + htn_keys[:1],
            )
        if "antihypertensive" not in med_classes:
            _add_gap(
                gaps,
                gap_id="hypertension-therapy",
                title="No antihypertensive therapy documented",
                category="therapy",
                severity="medium",
                detail=(
                    "Active hypertension is documented, but no ACE inhibitor/ARB, "
                    "calcium-channel blocker, thiazide, or other antihypertensive appears "
                    "on the active medication list."
                ),
                action="Confirm diagnosis and whether therapy is missing or discontinued.",
                evidence_keys=htn_keys + med_keys,
            )

    # ---- Hyperlipidemia ----------------------------------------------------
    lipid_conds = conds_for("hyperlipidemia")
    if lipid_conds:
        lipid_keys = [c["k"] for c in lipid_conds]
        if "statin" not in med_classes:
            _add_gap(
                gaps,
                gap_id="lipid-therapy",
                title="No lipid-lowering therapy documented",
                category="therapy",
                severity="medium",
                detail=(
                    "Active hyperlipidemia is documented without a statin or ezetimibe "
                    "on the active medication list."
                ),
                action="Assess cardiovascular risk and whether lipid-lowering therapy is indicated.",
                evidence_keys=lipid_keys + med_keys,
            )
        ldl = latest.get("ldl")
        if ldl is not None and ldl["v"] >= 160:
            _add_gap(
                gaps,
                gap_id="ldl-control",
                title="LDL cholesterol elevated",
                category="control",
                severity="high" if ldl["v"] >= 190 else "medium",
                detail=f"Latest LDL is {ldl['v']:.0f} mg/dL on {format_date(ldl['t'])}.",
                action="Review lipid-lowering therapy and adherence.",
                evidence_keys=[ldl["k"]] + lipid_keys[:1],
            )

    # ---- Renal monitoring / kidney function -------------------------------
    if active_cats & {"diabetes", "hypertension", "ckd"}:
        egfr = latest.get("egfr")
        days = _days_between(snapshot, egfr["t"]) if egfr else None
        if egfr is None or (days is not None and days > 365):
            if "ckd" in active_cats or "diabetes" in active_cats:
                sev = "medium"
                detail = (
                    "No eGFR is recorded in the laboratory feeds."
                    if egfr is None
                    else f"Last eGFR was {days} days before this snapshot."
                )
                _add_gap(
                    gaps,
                    gap_id="renal-monitoring",
                    title="Renal function monitoring overdue",
                    category="monitoring",
                    severity=sev,
                    detail=detail,
                    action="Order basic metabolic panel / eGFR and review renal dosing.",
                    evidence_keys=cond_keys("ckd") + cond_keys("diabetes")[:1]
                    + ([egfr["k"]] if egfr else []),
                )
        if egfr is not None and egfr["v"] < 60:
            _add_gap(
                gaps,
                gap_id="reduced-egfr",
                title="Reduced kidney function",
                category="control",
                severity="high" if egfr["v"] < 45 else "medium",
                detail=(
                    f"Latest eGFR is {egfr['v']:.0f} mL/min/1.73m² on "
                    f"{format_date(egfr['t'])}."
                ),
                action="Review nephrotoxic medications and dose-adjust according to renal function.",
                evidence_keys=[egfr["k"]] + cond_keys("ckd")[:1],
            )

    # ---- Respiratory therapy ----------------------------------------------
    if active_cats & {"asthma", "copd"}:
        if "respiratory" not in med_classes:
            resp_keys = cond_keys("asthma") + cond_keys("copd")
            _add_gap(
                gaps,
                gap_id="respiratory-therapy",
                title="No inhaler / respiratory therapy documented",
                category="therapy",
                severity="medium",
                detail=(
                    "Active asthma or COPD is documented without a rescue or controller "
                    "inhaler on the active medication list."
                ),
                action="Confirm inhaler use, technique, and whether a prescription is missing.",
                evidence_keys=resp_keys + med_keys,
            )

    # ---- Follow-up continuity ---------------------------------------------
    if active_chronic and (days_since_last_visit is None or days_since_last_visit > 180):
        sev = "high" if days_since_last_visit is None or days_since_last_visit > 365 else "medium"
        if days_since_last_visit is None:
            detail = "No prior encounter is recorded for this patient."
        else:
            detail = (
                f"Last encounter was {days_since_last_visit} days before this snapshot "
                f"({format_date(last_encounter['t']) if last_encounter else 'unknown'})."
            )
        _add_gap(
            gaps,
            gap_id="followup-continuity",
            title="No recent chronic-care follow-up",
            category="followup",
            severity=sev,
            detail=detail,
            action="Schedule a chronic-care follow-up and confirm the patient can be reached.",
            evidence_keys=[c["k"] for c in active_chronic[:2]]
            + ([last_encounter["k"]] if last_encounter else []),
        )

    # ---- Polypharmacy / medication reconciliation -------------------------
    if len(active_meds) >= 5:
        sev = "high" if len(active_meds) >= 10 else ("medium" if len(active_meds) >= 7 else "low")
        _add_gap(
            gaps,
            gap_id="polypharmacy",
            title="Polypharmacy — medication review due",
            category="medication",
            severity=sev,
            detail=f"{len(active_meds)} active medications are on the list.",
            action="Perform medication reconciliation; check duplication, interactions, and deprescribing opportunities.",
            evidence_keys=med_keys,
        )

    # ---- Escalating trend flags for BP / eGFR ------------------------------
    sbp_delta = deltas.get("sbp", (None, None, None))[0]
    if sbp_delta is not None and sbp_delta >= 10:
        _, first_k, last_k = deltas["sbp"]
        _add_gap(
            gaps,
            gap_id="sbp-trend",
            title="Rising systolic blood pressure",
            category="trend",
            severity="low",
            detail=f"Systolic BP increased by {sbp_delta:+.0f} mmHg over the prior 12 months.",
            action="Repeat a standardized reading and review adherence, sodium, and therapy.",
            evidence_keys=[first_k, last_k],
        )
    egfr_delta = deltas.get("egfr", (None, None, None))[0]
    if egfr_delta is not None and egfr_delta <= -10:
        _, first_k, last_k = deltas["egfr"]
        _add_gap(
            gaps,
            gap_id="egfr-trend",
            title="Declining eGFR trend",
            category="trend",
            severity="medium",
            detail=f"eGFR decreased by {abs(egfr_delta):.0f} mL/min over the prior 12 months.",
            action="Repeat renal function, review volume status and nephrotoxic exposures.",
            evidence_keys=[first_k, last_k],
        )

    # De-duplicate by id, keeping the highest severity copy.
    best: Dict[str, Dict[str, Any]] = {}
    for gap in gaps:
        current = best.get(gap["id"])
        if current is None or gap["priority"] > current["priority"]:
            best[gap["id"]] = gap
    gaps = list(best.values())
    gaps.sort(key=lambda g: (-g["priority"], g["title"]))
    for idx, gap in enumerate(gaps, start=1):
        gap["rank"] = idx
    return gaps


def extract_patient_snapshot(
    *,
    patient: pd.Series,
    patient_encounters: pd.DataFrame | None,
    patient_conditions: pd.DataFrame | None,
    patient_medications: pd.DataFrame | None,
    patient_observations: pd.DataFrame | None,
    patient_procedures: pd.DataFrame | None,
    snapshot: pd.Timestamp,
) -> Dict[str, Any]:
    """Build the complete, strictly pre-snapshot state for one patient."""

    enc = patient_encounters
    if enc is None or enc.empty:
        prior_enc = []
    else:
        prior_enc = [
            encounter_record(row)
            for _, row in enc[enc["START"] <= snapshot].sort_values("START").iterrows()
        ]

    cond = patient_conditions
    if cond is None or cond.empty:
        prior_cond = []
    else:
        prior_cond = [
            condition_record(row)
            for _, row in cond[cond["START"] <= snapshot].sort_values("START").iterrows()
        ]
    active_conditions = [
        c for c in prior_cond if pd.isna(c["end"]) or c["end"] > snapshot
    ]

    med = patient_medications
    if med is None or med.empty:
        prior_meds = []
    else:
        prior_meds = [
            medication_record(row)
            for _, row in med[med["START"] <= snapshot].sort_values("START").iterrows()
        ]
    active_meds_all = [m for m in prior_meds if pd.isna(m["end"]) or m["end"] > snapshot]
    # Count unique medication descriptions for active-list purposes.
    if active_meds_all:
        active_meds = (
            pd.DataFrame(active_meds_all)
            .sort_values("t", ascending=False)
            .drop_duplicates("description", keep="first")
            .sort_values("t")
            .to_dict("records")
        )
    else:
        active_meds = []

    proc = patient_procedures
    if proc is None or proc.empty:
        prior_procs = []
    else:
        prior_procs = [
            procedure_record(row)
            for _, row in proc[proc["DATE"] <= snapshot].sort_values("DATE").iterrows()
        ]

    obs = patient_observations
    series: Dict[str, List[Dict[str, Any]]] = {}
    prior_obs = pd.DataFrame()
    if obs is not None and not obs.empty:
        prior_obs = obs[obs["DATE"] <= snapshot]
        for obs_key, part in prior_obs.groupby("OBS_KEY", sort=False):
            points = [patient_obs_record(row) for _, row in part.iterrows()]
            points.sort(key=lambda p: (p["t"], p["row"]))
            series[obs_key] = points

    latest = {
        key: (series[key][-1] if key in series and series[key] else None)
        for key in CANONICAL_OBS
    }
    deltas = {key: _series_delta(series.get(key, []), snapshot, 365) for key in CANONICAL_OBS}

    start_12m = snapshot - pd.Timedelta(days=365)
    start_180d = snapshot - pd.Timedelta(days=180)
    start_730d = snapshot - pd.Timedelta(days=730)

    encounters_12m = [e for e in prior_enc if e["t"] >= start_12m]
    encounters_180 = [e for e in prior_enc if e["t"] >= start_180d]
    encounters_730 = [e for e in prior_enc if e["t"] >= start_730d]
    ed_12m = [e for e in encounters_12m if e["encounter_class"] == "emergency"]
    inpatient_12m = [e for e in encounters_12m if e["encounter_class"] == "inpatient"]
    urgent_12m = [e for e in encounters_12m if e["encounter_class"] == "urgentcare"]
    amb_365 = [e for e in encounters_12m if e["encounter_class"] == "ambulatory"]
    unplanned_730 = [
        e
        for e in encounters_730
        if is_unplanned_acute_encounter(e["encounter_class"], e["description"], e["reason"])
    ]
    procs_365 = [p for p in prior_procs if p["t"] >= start_12m]
    obs_365 = (
        prior_obs[prior_obs["DATE"] >= start_12m] if not prior_obs.empty else pd.DataFrame()
    )
    # Include canonical observations from the prior 12 months as feature evidence.
    obs_365_keys = [f"obs:{int(row['ROW'])}" for _, row in obs_365.iterrows()] if not obs_365.empty else []

    last_encounter = prior_enc[-1] if prior_enc else None
    days_since_last_visit = _days_between(snapshot, last_encounter["t"]) if last_encounter else None

    active_cats = {c for cond in active_conditions for c in cond["categories"]}
    active_chronic = [c for c in active_conditions if c["chronic"]]
    active_chronic_keys = [c["k"] for c in active_chronic]
    active_condition_count = len({c["description"] for c in active_conditions})
    active_med_count = len(active_meds)
    egfr_recent = _latest_in_window(series.get("egfr"), snapshot, 540)
    ldl_recent = _latest_in_window(series.get("ldl"), snapshot, 540)
    bmi_recent = _latest_in_window(series.get("bmi"), snapshot, 540)
    egfr_low = 1.0 if egfr_recent and egfr_recent["v"] < 60 else 0.0
    ldl_high = 1.0 if ldl_recent and ldl_recent["v"] >= 130 else 0.0
    bmi_high = 1.0 if bmi_recent and bmi_recent["v"] >= 30 else 0.0
    clinical_red_flag_count = float(egfr_low + ldl_high + bmi_high)
    worsening_trend_count = float(
        int(deltas.get("hba1c", (None, None, None))[0] is not None and deltas["hba1c"][0] >= 0.5)
        + int(deltas.get("sbp", (None, None, None))[0] is not None and deltas["sbp"][0] >= 10)
        + int(deltas.get("egfr", (None, None, None))[0] is not None and deltas["egfr"][0] <= -10)
    )

    gaps = _care_gaps(
        snapshot=snapshot,
        active_conditions=active_conditions,
        active_meds=active_meds,
        encounters_12m=encounters_12m,
        last_encounter=last_encounter,
        series=series,
        latest=latest,
        deltas=deltas,
        days_since_last_visit=days_since_last_visit,
    )

    birthdate = patient["BIRTHDATE"]
    age = round(float((snapshot - birthdate).days) / 365.25, 2) if pd.notna(birthdate) else np.nan
    female = 1.0 if str(patient.get("GENDER", "")).upper() == "F" else 0.0

    # Model features: mostly log-scaled count features to handle heavy skew.
    features: Dict[str, float] = {
        "age": age,
        "female": female,
        "comorbidity_count": float(len(active_cats & CHRONIC_CATEGORIES)),
        "active_condition_count": float(active_condition_count),
        "log_enc_730": float(np.log1p(len(encounters_730))),
        "log_unplanned_730": float(np.log1p(len(unplanned_730))),
        "log_active_med_count": float(np.log1p(active_med_count)),
        "log_proc_365": float(np.log1p(len(procs_365))),
        "log_amb_365": float(np.log1p(len(amb_365))),
        "egfr_low": egfr_low,
        "ldl_high": ldl_high,
        "bmi_high": bmi_high,
        "clinical_red_flag_count": clinical_red_flag_count,
        "worsening_trend_count": worsening_trend_count,
        "amb_365": float(len(amb_365)),
        "log_enc_180": float(np.log1p(len(encounters_180))),
        "log_obs_365": float(np.log1p(len(obs_365))),
        "care_gap_count": float(len(gaps)),
        # Raw values are kept for readable explanations and audit exports.
        "enc_180_count": float(len(encounters_180)),
        "enc_730_count": float(len(encounters_730)),
        "unplanned_730_count": float(len(unplanned_730)),
        "active_med_count": float(active_med_count),
        "proc_365_count": float(len(procs_365)),
        "obs_365_count": float(len(obs_365)),
    }

    gap_ev_keys = _dedupe(k for gap in gaps for k in gap["evidence_keys"])
    red_flag_ev_keys = _dedupe(
        ([egfr_recent["k"]] if egfr_recent else [])
        + ([ldl_recent["k"]] if ldl_recent else [])
        + ([bmi_recent["k"]] if bmi_recent else [])
    )
    trend_ev_keys = _dedupe(
        k
        for key in ("hba1c", "sbp", "egfr")
        for k in (deltas.get(key, (None, None, None))[1], deltas.get(key, (None, None, None))[2])
        if k
    )
    feature_evidence: Dict[str, List[str]] = {
        "age": [f"patient:{patient['Id']}"],
        "female": [f"patient:{patient['Id']}"],
        "comorbidity_count": active_chronic_keys,
        "active_condition_count": [c["k"] for c in active_conditions],
        "log_enc_730": [e["k"] for e in encounters_730],
        "log_unplanned_730": [e["k"] for e in unplanned_730],
        "log_active_med_count": [m["k"] for m in active_meds],
        "log_proc_365": [p["k"] for p in procs_365],
        "log_amb_365": [e["k"] for e in amb_365],
        "egfr_low": [egfr_recent["k"]] if egfr_recent else [],
        "ldl_high": [ldl_recent["k"]] if ldl_recent else [],
        "bmi_high": [bmi_recent["k"]] if bmi_recent else [],
        "clinical_red_flag_count": red_flag_ev_keys,
        "worsening_trend_count": trend_ev_keys,
        "care_gap_count": gap_ev_keys,
    }
    feature_evidence = {k: _dedupe(v) for k, v in feature_evidence.items()}

    return {
        "snapshot": snapshot,
        "age": age,
        "female": bool(female),
        "prior_encounters": prior_enc,
        "prior_conditions": prior_cond,
        "active_conditions": active_conditions,
        "active_chronic": active_chronic,
        "prior_medications": prior_meds,
        "active_medications": active_meds,
        "prior_procedures": prior_procs,
        "procedures_12m": procs_365,
        "encounters_12m": encounters_12m,
        "encounters_180": encounters_180,
        "encounters_730": encounters_730,
        "ed_12m": ed_12m,
        "inpatient_12m": inpatient_12m,
        "urgent_12m": urgent_12m,
        "amb_365": amb_365,
        "unplanned_730": unplanned_730,
        "obs_365_count": int(len(obs_365)),
        "days_since_last_visit": days_since_last_visit,
        "series": series,
        "latest": latest,
        "deltas": deltas,
        "gaps": gaps,
        "features": features,
        "feature_evidence": feature_evidence,
    }
