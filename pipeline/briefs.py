"""Grounded 30-second brief composition.

The deterministic composer is always available. It is deliberately extractive:
every sentence is assembled from structured facts and carries evidence keys.
`llm_brief.py` can replace the prose with an LLM while reusing the same
sentence/citation contract and validator.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List

import pandas as pd

from .domain import condition_display_label


def _date(ts) -> str:
    if ts is None or pd.isna(ts):
        return "unknown date"
    return pd.Timestamp(ts).strftime("%b %d, %Y")


def _num(value: float | None, decimals: int = 0, sign: bool = False) -> str:
    if value is None:
        return "—"
    if sign:
        return f"{value:+.{decimals}f}"
    return f"{value:.{decimals}f}"


def _clean_condition(desc: str) -> str:
    return condition_display_label(desc)


def _pct(value: float) -> str:
    return f"{value * 100:.0f}%"


def _dedupe(keys: Iterable[str]) -> List[str]:
    seen, out = set(), []
    for key in keys:
        if key and key not in seen:
            seen.add(key)
            out.append(key)
    return out


def feature_narrative(expl: Dict[str, Any], state: Dict[str, Any]) -> str:
    key = expl["feature"]
    val = expl.get("raw_value", expl.get("value"))
    if val is None:
        return expl["label"]
    if key == "age":
        return f"age {_num(val, 0)}"
    if key == "female":
        return "female sex" if val >= 0.5 else "male sex"
    if key == "comorbidity_count":
        return f"{_num(val, 0)} active chronic condition{'s' if val != 1 else ''}"
    if key == "active_condition_count":
        return f"{_num(val, 0)} active condition{'s' if val != 1 else ''} on the problem list"
    if key == "log_enc_180":
        return f"{_num(val, 0)} encounter{'s' if val != 1 else ''} in the prior 6 months"
    if key == "log_enc_730":
        return f"{_num(val, 0)} encounter{'s' if val != 1 else ''} in the prior 24 months"
    if key == "log_unplanned_730":
        if val and val > 0:
            return f"{_num(val, 0)} unplanned acute encounter{'s' if val != 1 else ''} in the prior 24 months"
        return "no unplanned acute encounters in the prior 24 months"
    if key == "log_active_med_count":
        return f"{_num(val, 0)} active medication{'s' if val != 1 else ''}"
    if key == "log_proc_365":
        return f"{_num(val, 0)} procedure{'s' if val != 1 else ''} in the prior 12 months"
    if key in {"amb_365", "log_amb_365"}:
        return f"{_num(val, 0)} ambulatory visit{'s' if val != 1 else ''} in the prior 12 months"
    if key == "log_obs_365":
        return f"{_num(val, 0)} structured measurement{'s' if val != 1 else ''} in the prior 12 months"
    if key == "hba1c_uncontrolled":
        return "HbA1c at or above 8.0%" if val >= 0.5 else "HbA1c below 8.0%"
    if key == "egfr_low":
        return "eGFR below 60" if val >= 0.5 else "eGFR at or above 60"
    if key == "sbp_high":
        return "systolic blood pressure at or above 140 mmHg" if val >= 0.5 else "systolic blood pressure below 140 mmHg"
    if key == "ldl_high":
        return "LDL at or above 130 mg/dL" if val >= 0.5 else "LDL below 130 mg/dL"
    if key == "bmi_high":
        return "BMI at or above 30" if val >= 0.5 else "BMI below 30"
    if key == "clinical_red_flag_count":
        return f"{_num(val, 0)} abnormal lab or vital flag{'s' if val != 1 else ''}"
    if key == "worsening_trend_count":
        return f"{_num(val, 0)} worsening lab or vital trend{'s' if val != 1 else ''}"
    if key == "active_diabetes":
        return "active diabetes" if val >= 0.5 else "no active diabetes"
    if key == "active_hypertension":
        return "active hypertension" if val >= 0.5 else "no active hypertension"
    if key == "prior_ed_12m":
        return (
            f"{_num(val)} ED visit{'s' if val != 1 else ''} in the prior 12 months"
            if val > 0
            else "no ED visits in the prior 12 months"
        )
    if key == "prior_inpatient_12m":
        return (
            f"{_num(val)} inpatient admission{'s' if val != 1 else ''} in the prior 12 months"
            if val > 0
            else "no inpatient admissions in the prior 12 months"
        )
    if key == "prior_urgent_12m":
        return (
            f"{_num(val)} urgent-care visit{'s' if val != 1 else ''} in the prior 12 months"
            if val > 0
            else "no urgent-care visits in the prior 12 months"
        )
    if key == "prior_encounters_12m":
        return f"{_num(val)} encounters in the prior 12 months"
    if key == "active_med_count":
        return f"{_num(val)} active medication{'s' if val != 1 else ''}"
    if key == "care_gap_count":
        return f"{_num(val)} open care gap{'s' if val != 1 else ''}"
    if key == "uncontrolled_htn":
        return "blood pressure above target" if val >= 0.5 else "blood pressure at target"
    if key == "no_visit_180d":
        return "no visit in the prior 180 days" if val >= 0.5 else "a visit within the prior 180 days"
    if key.startswith("latest_"):
        meta = expl.get("unit") or ""
        point = state.get("latest", {}).get(key.removeprefix("latest_"))
        when = f" ({_date(point['t'])})" if point else ""
        decimals = 1 if key in {"latest_hba1c", "latest_bmi"} else 0
        return f"{expl['label'].lower()} {_num(val, decimals)} {meta}{when}".strip()
    if key.endswith("_delta_12m"):
        meta = expl.get("unit") or ""
        decimals = 1 if key == "hba1c_delta_12m" else 0
        label = {
            "hba1c_delta_12m": "HbA1c change",
            "sbp_delta_12m": "systolic BP change",
            "egfr_delta_12m": "eGFR change",
        }.get(key, expl["label"].lower())
        return f"{label} {_num(val, decimals, sign=True)} {meta} over 12 months".strip()
    return f"{expl['label'].lower()} {_num(val, 2)}".strip()


def build_grounded_brief(
    *,
    patient: Dict[str, Any],
    state: Dict[str, Any],
    risk: Dict[str, Any],
    base_rate: float | None = None,
    generator: str = "CareGap Radar grounded composer",
) -> Dict[str, Any]:
    """Compose a short, citation-carrying pre-visit brief."""

    snapshot = state["snapshot"]
    patient_key = f"patient:{patient['id']}"
    blocks: List[Dict[str, Any]] = []

    # -------- Snapshot -----------------------------------------------------
    chronic = sorted(
        state["active_chronic"],
        key=lambda c: (c["t"], c["description"]),
    )
    labels: List[str] = []
    label_keys: List[str] = []
    seen_labels = set()
    for cond in chronic:
        label = _clean_condition(cond["description"])
        if label not in seen_labels:
            seen_labels.add(label)
            labels.append(label)
            label_keys.append(cond["k"])
    if labels:
        names = labels[:4]
        more = f" and {len(labels) - 4} more" if len(labels) > 4 else ""
        condition_text = ", ".join(names) + more
        snap_text = (
            f"{patient['name']} is a {_num(state['age'], 0)}-year-old "
            f"{'female' if state['female'] else 'male'} with active {condition_text}, "
            f"reviewed as of {_date(snapshot)}."
        )
        snap_cites = [patient_key] + label_keys[:5]
    else:
        snap_text = (
            f"{patient['name']} is a {_num(state['age'], 0)}-year-old "
            f"{'female' if state['female'] else 'male'} with no active chronic condition "
            f"documented as of {_date(snapshot)}."
        )
        snap_cites = [patient_key]
    blocks.append(
        {"heading": "Clinical snapshot", "statements": [{"text": snap_text, "citations": _dedupe(snap_cites)}]}
    )

    # -------- Risk posture -------------------------------------------------
    drivers = [d for d in risk.get("top_drivers", []) if d["feature"] != "care_gap_count"]
    drivers = [d for d in drivers if d.get("evidence_keys")]
    protective = [d for d in risk.get("protective_factors", []) if d.get("evidence_keys")]
    risk_probability = risk.get("probability", risk.get("risk_probability"))
    risk_tier = risk.get("tier", risk.get("risk_tier"))
    risk_statement = (
        f"Estimated 12-month risk of an unplanned ED visit or inpatient admission is "
        f"{_pct(risk_probability)} ({risk_tier} tier"
        + (f"; cohort base rate {_pct(base_rate)}" if base_rate is not None else "")
        + ")."
    )
    risk_cites = _dedupe(k for d in drivers[:3] for k in d["evidence_keys"])
    risk_statements = [{"text": risk_statement, "citations": risk_cites or [patient_key]}]
    if drivers:
        narrative_bits = []
        for d in drivers[:3]:
            narrative_bits.append(feature_narrative(d, state))
        sentence = "Main risk drivers: " + "; ".join(narrative_bits) + "."
        cites = _dedupe(k for d in drivers[:3] for k in d["evidence_keys"])
        risk_statements.append({"text": sentence, "citations": cites})
    if protective:
        p_bits = [feature_narrative(d, state) for d in protective[:2]]
        sentence = "Protective context: " + "; ".join(p_bits) + "."
        cites = _dedupe(k for d in protective[:2] for k in d["evidence_keys"])
        risk_statements.append({"text": sentence, "citations": cites})
    blocks.append({"heading": "Risk posture", "statements": risk_statements})

    # -------- Care gaps ----------------------------------------------------
    gaps = state.get("gaps", [])
    gap_statements = []
    for gap in gaps[:3]:
        cites = gap.get("evidence_keys") or [patient_key]
        gap_statements.append(
            {
                "text": f"{gap['title']}: {gap['detail']}",
                "citations": _dedupe(cites),
            }
        )
    if not gaps:
        all_ev = [patient_key] + [c["k"] for c in state["active_conditions"][:4]] + [
            m["k"] for m in state["active_medications"][:4]
        ]
        gap_statements.append(
            {
                "text": "Structured gap checks found no overdue monitoring, therapy gap, or care-continuity flag.",
                "citations": _dedupe(all_ev) or [patient_key],
            }
        )
    blocks.append({"heading": "Care gaps", "statements": gap_statements})

    # -------- Recent trajectory -------------------------------------------
    traj_statements = []
    latest_bits = []
    latest_cites = []
    for key in ("hba1c", "sbp", "egfr", "ldl"):
        point = state["latest"].get(key)
        if point is None:
            continue
        decimals = 1 if key == "hba1c" else 0
        config = {
            "hba1c": ("HbA1c", "%"),
            "sbp": ("systolic BP", "mmHg"),
            "egfr": ("eGFR", "mL/min/1.73m²"),
            "ldl": ("LDL", "mg/dL"),
        }[key]
        latest_bits.append(
            f"{config[0]} {_num(point['v'], decimals)} {config[1]} ({_date(point['t'])})"
        )
        latest_cites.append(point["k"])
    if latest_bits:
        traj_statements.append(
            {
                "text": "Latest measurements: " + "; ".join(latest_bits) + ".",
                "citations": _dedupe(latest_cites),
            }
        )
    # Utilization in the prior year.
    util_bits = []
    util_cites = []
    if state["ed_12m"]:
        util_bits.append(f"{len(state['ed_12m'])} ED visit{'s' if len(state['ed_12m']) != 1 else ''}")
        util_cites += [e["k"] for e in state["ed_12m"]]
    if state["inpatient_12m"]:
        util_bits.append(
            f"{len(state['inpatient_12m'])} inpatient admission{'s' if len(state['inpatient_12m']) != 1 else ''}"
        )
        util_cites += [e["k"] for e in state["inpatient_12m"]]
    if util_bits:
        traj_statements.append(
            {
                "text": "Prior 12-month acute utilization: " + " and ".join(util_bits) + ".",
                "citations": _dedupe(util_cites),
            }
        )
    if not traj_statements:
        traj_statements.append(
            {
                "text": "No recent canonical vital or laboratory measurements are available for trend review.",
                "citations": [patient_key],
            }
        )
    blocks.append({"heading": "Recent trajectory", "statements": traj_statements})

    # -------- Suggested focus ---------------------------------------------
    action_statements = []
    for gap in gaps[:2]:
        action_statements.append(
            {
                "text": f"{gap['action']} ({gap['title'].lower()})",
                "citations": _dedupe(gap.get("evidence_keys") or [patient_key]),
            }
        )
    if not action_statements:
        action_statements.append(
            {
                "text": "Review active problems and medication reconciliation; no automated action gap was flagged.",
                "citations": [patient_key]
                + [c["k"] for c in state["active_chronic"][:2]],
            }
        )
    blocks.append({"heading": "Suggested focus", "statements": action_statements})

    # Validate that every statement has at least one citation.
    total = 0
    cited = 0
    for block in blocks:
        for statement in block["statements"]:
            total += 1
            if statement["citations"]:
                cited += 1
    return {
        "generator": generator,
        "read_seconds": 30,
        "blocks": blocks,
        "grounding": {
            "statements": total,
            "cited_statements": cited,
            "ungrounded": total - cited,
        },
    }


def filter_and_validate_brief(brief: Dict[str, Any], valid_evidence_keys: set[str]) -> Dict[str, Any]:
    """Drop citations that do not resolve to a source record; never invent evidence."""
    out_blocks = []
    total = cited = dropped_claims = 0
    for block in brief.get("blocks", []):
        statements = []
        for statement in block.get("statements", []):
            total += 1
            cites = [k for k in statement.get("citations", []) if k in valid_evidence_keys]
            if not cites:
                dropped_claims += 1
                continue
            cited += 1
            statements.append({"text": statement["text"], "citations": cites})
        if statements:
            out_blocks.append({"heading": block["heading"], "statements": statements})
    brief = dict(brief)
    brief["blocks"] = out_blocks
    brief["grounding"] = {
        "statements": total - dropped_claims,
        "cited_statements": cited,
        "ungrounded": dropped_claims,
        "dropped_claims": dropped_claims,
    }
    return brief
