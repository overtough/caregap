"""HL7 FHIR R4 Bundle -> Synthea-compatible CSV tables.

This is the stretch-goal interoperability path. It accepts a single Bundle
JSON file or a directory of bundle files and writes the same six CSV tables
consumed by `pipeline.build_dataset`.

Usage:
    python -m pipeline.fhir_ingest examples/fhir_bundle_sample.json \
        --out-dir examples/fhir_csv
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Tuple


SYNTHEA_HEADERS = {
    "patients": [
        "Id", "BIRTHDATE", "DEATHDATE", "SSN", "DRIVERS", "PASSPORT", "PREFIX",
        "FIRST", "LAST", "SUFFIX", "MAIDEN", "MARITAL", "RACE", "ETHNICITY",
        "GENDER", "BIRTHPLACE", "ADDRESS", "CITY", "STATE", "COUNTY", "ZIP",
        "LAT", "LON", "HEALTHCARE_EXPENSES", "HEALTHCARE_COVERAGE",
    ],
    "encounters": [
        "Id", "START", "STOP", "PATIENT", "ORGANIZATION", "PROVIDER", "PAYER",
        "ENCOUNTERCLASS", "CODE", "DESCRIPTION", "BASE_ENCOUNTER_COST",
        "TOTAL_CLAIM_COST", "PAYER_COVERAGE", "REASONCODE", "REASONDESCRIPTION",
    ],
    "conditions": ["START", "STOP", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION"],
    "medications": [
        "START", "STOP", "PATIENT", "PAYER", "ENCOUNTER", "CODE", "DESCRIPTION",
        "BASE_COST", "PAYER_COVERAGE", "DISPENSES", "TOTALCOST", "REASONCODE",
        "REASONDESCRIPTION",
    ],
    "observations": ["DATE", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE"],
    "procedures": ["DATE", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION", "BASE_COST", "REASONCODE", "REASONDESCRIPTION"],
}

ENCOUNTER_CLASS_MAP = {
    "EMER": "emergency",
    "IMP": "inpatient",
    "AMB": "ambulatory",
    "WELL": "wellness",
    "OUT": "outpatient",
    "URG": "urgentcare",
    "HH": "home",
    "SNF": "snf",
}


def _ref(value: Any) -> str:
    text = str(value or "")
    return text.rstrip("/").split("/")[-1] if text else ""


def _first_coding(concept: Any) -> Tuple[str, str]:
    if not isinstance(concept, dict):
        return "", str(concept or "")
    codings = concept.get("coding") or []
    code = ""
    display = ""
    if codings and isinstance(codings[0], dict):
        code = str(codings[0].get("code") or "")
        display = str(codings[0].get("display") or codings[0].get("text") or "")
    text = str(concept.get("text") or display or code)
    return code, text


def _first_reason(reasons: Any) -> Tuple[str, str]:
    if isinstance(reasons, list) and reasons:
        return _first_coding(reasons[0])
    if isinstance(reasons, dict):
        return _first_coding(reasons)
    return "", ""


def _us_core_text(resource: Dict[str, Any], extension_url_fragment: str) -> str:
    for ext in resource.get("extension") or []:
        if extension_url_fragment not in str(ext.get("url", "")):
            continue
        for sub in ext.get("extension") or []:
            if sub.get("url") == "text" and sub.get("valueString"):
                return str(sub["valueString"])
            if sub.get("url") == "code" and sub.get("valueCoding"):
                return str(sub["valueCoding"].get("display") or sub["valueCoding"].get("code") or "")
    return ""


def _iter_resources(path: Path) -> Iterator[Dict[str, Any]]:
    files = [path] if path.is_file() else sorted(path.glob("*.json"))
    for file in files:
        with open(file, "r", encoding="utf-8") as f:
            payload = json.load(f)
        roots = payload if isinstance(payload, list) else [payload]
        for root in roots:
            if not isinstance(root, dict):
                continue
            if root.get("resourceType") == "Bundle":
                for entry in root.get("entry") or []:
                    resource = entry.get("resource") if isinstance(entry, dict) else None
                    if isinstance(resource, dict) and resource.get("resourceType"):
                        yield resource
            elif root.get("resourceType"):
                yield root


def _patient_row(resource: Dict[str, Any]) -> Dict[str, str]:
    pid = str(resource.get("id") or "")
    names = resource.get("name") or []
    name = next((n for n in names if n.get("use") == "official"), names[0] if names else {})
    given = " ".join(str(v) for v in (name.get("given") or [])[:1])
    family = str(name.get("family") or "")
    gender = {"male": "M", "female": "F"}.get(str(resource.get("gender", "")).lower(), "U")
    addresses = resource.get("address") or []
    address = addresses[0] if addresses else {}
    return {
        "Id": pid,
        "BIRTHDATE": str(resource.get("birthDate") or ""),
        "DEATHDATE": str(resource.get("deceasedDateTime") or ""),
        "FIRST": given,
        "LAST": family,
        "RACE": _us_core_text(resource, "us-core-race") or "unknown",
        "ETHNICITY": _us_core_text(resource, "us-core-ethnicity") or "unknown",
        "GENDER": gender,
        "ADDRESS": " ".join(address.get("line") or []),
        "CITY": str(address.get("city") or ""),
        "STATE": str(address.get("state") or ""),
        "ZIP": str(address.get("postalCode") or ""),
    }


def _encounter_row(resource: Dict[str, Any]) -> Dict[str, str]:
    period = resource.get("period") or {}
    class_obj = resource.get("class") or {}
    class_code = str(class_obj.get("code") or "")
    if not class_code:
        types = resource.get("type") or []
        if types:
            class_code = _first_coding(types[0])[0]
    encounter_class = ENCOUNTER_CLASS_MAP.get(class_code.upper(), class_code.lower() or "ambulatory")
    code = ""
    description = ""
    codeable = resource.get("type") or []
    if codeable:
        code, description = _first_coding(codeable[0])
    if not description:
        description = str(class_obj.get("display") or "Encounter")
    reason_code, reason_text = _first_reason(resource.get("reasonCode"))
    return {
        "Id": str(resource.get("id") or ""),
        "START": str(period.get("start") or ""),
        "STOP": str(period.get("end") or ""),
        "PATIENT": _ref((resource.get("subject") or {}).get("reference")),
        "ENCOUNTERCLASS": encounter_class,
        "CODE": code,
        "DESCRIPTION": description,
        "REASONCODE": reason_code,
        "REASONDESCRIPTION": reason_text,
    }


def _condition_row(resource: Dict[str, Any]) -> Dict[str, str]:
    code, description = _first_coding(resource.get("code"))
    start = (
        resource.get("onsetDateTime")
        or resource.get("recordedDate")
        or ((resource.get("encounter") or {}).get("period") or {}).get("start")
        or ""
    )
    stop = resource.get("abatementDateTime") or ""
    return {
        "START": str(start),
        "STOP": str(stop),
        "PATIENT": _ref((resource.get("subject") or {}).get("reference")),
        "ENCOUNTER": _ref((resource.get("encounter") or {}).get("reference")),
        "CODE": code,
        "DESCRIPTION": description,
    }


def _medication_row(resource: Dict[str, Any]) -> Dict[str, str]:
    start = (
        resource.get("authoredOn")
        or (resource.get("effectivePeriod") or {}).get("start")
        or resource.get("effectiveDateTime")
        or ""
    )
    stop = (resource.get("effectivePeriod") or {}).get("end") or ""
    medication = resource.get("medicationCodeableConcept")
    if not isinstance(medication, dict):
        medication = {}
    code, description = _first_coding(medication)
    if not description:
        description = str((resource.get("medicationReference") or {}).get("display") or "")
    reason_code, reason_text = _first_reason(resource.get("reasonCode"))
    return {
        "START": str(start),
        "STOP": str(stop),
        "PATIENT": _ref((resource.get("subject") or {}).get("reference")),
        "ENCOUNTER": _ref((resource.get("encounter") or {}).get("reference")),
        "CODE": code,
        "DESCRIPTION": description,
        "REASONCODE": reason_code,
        "REASONDESCRIPTION": reason_text,
    }


def _observation_rows(resource: Dict[str, Any]) -> List[Dict[str, str]]:
    date = (
        resource.get("effectiveDateTime")
        or (resource.get("effectivePeriod") or {}).get("start")
        or resource.get("issued")
        or ""
    )
    if not date:
        return []
    patient = _ref((resource.get("subject") or {}).get("reference"))
    encounter = _ref((resource.get("encounter") or {}).get("reference"))
    rows: List[Dict[str, str]] = []

    def row_from_code(code_obj: Any, value: Any, units: str, logical_type: str) -> Dict[str, str]:
        code, description = _first_coding(code_obj)
        return {
            "DATE": str(date),
            "PATIENT": patient,
            "ENCOUNTER": encounter,
            "CODE": code,
            "DESCRIPTION": description,
            "VALUE": str(value),
            "UNITS": units,
            "TYPE": logical_type,
        }

    def quantity_value(quantity: Any) -> Tuple[str, str]:
        if not isinstance(quantity, dict) or quantity.get("value") is None:
            return "", ""
        unit = str(quantity.get("unit") or quantity.get("code") or "")
        return str(quantity.get("value")), unit

    # Standard scalar values.
    quantity = resource.get("valueQuantity")
    if isinstance(quantity, dict):
        value, unit = quantity_value(quantity)
        if value != "":
            rows.append(row_from_code(resource.get("code"), value, unit, "numeric"))
    elif resource.get("valueString") is not None:
        rows.append(row_from_code(resource.get("code"), resource.get("valueString"), "", "string"))
    elif resource.get("valueBoolean") is not None:
        rows.append(row_from_code(resource.get("code"), resource.get("valueBoolean"), "", "string"))
    elif resource.get("valueInteger") is not None:
        rows.append(row_from_code(resource.get("code"), resource.get("valueInteger"), "", "numeric"))
    elif resource.get("valueCodeableConcept") is not None:
        _, value = _first_coding(resource.get("valueCodeableConcept"))
        rows.append(row_from_code(resource.get("code"), value, "", "string"))
    elif resource.get("valueQuantity") is None and resource.get("component"):
        # Blood pressure and other panel observations.
        for component in resource.get("component") or []:
            component_qty = component.get("valueQuantity")
            if not isinstance(component_qty, dict):
                continue
            value, unit = quantity_value(component_qty)
            if value != "":
                rows.append(row_from_code(component.get("code"), value, unit, "numeric"))
    return rows


def _procedure_row(resource: Dict[str, Any]) -> Dict[str, str]:
    code, description = _first_coding(resource.get("code"))
    date = resource.get("performedDateTime") or (resource.get("performedPeriod") or {}).get("start") or ""
    reason_code, reason_text = _first_reason(resource.get("reasonCode"))
    return {
        "DATE": str(date),
        "PATIENT": _ref((resource.get("subject") or {}).get("reference")),
        "ENCOUNTER": _ref((resource.get("encounter") or {}).get("reference")),
        "CODE": code,
        "DESCRIPTION": description,
        "REASONCODE": reason_code,
        "REASONDESCRIPTION": reason_text,
    }


def convert_fhir(path: str | Path, out_dir: str | Path) -> Dict[str, int]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    tables: Dict[str, List[Dict[str, str]]] = {name: [] for name in SYNTHEA_HEADERS}
    for resource in _iter_resources(Path(path)):
        rt = resource.get("resourceType")
        if rt == "Patient":
            tables["patients"].append(_patient_row(resource))
        elif rt == "Encounter":
            tables["encounters"].append(_encounter_row(resource))
        elif rt == "Condition":
            tables["conditions"].append(_condition_row(resource))
        elif rt in {"MedicationRequest", "MedicationStatement", "MedicationAdministration"}:
            tables["medications"].append(_medication_row(resource))
        elif rt == "Observation":
            tables["observations"].extend(_observation_rows(resource))
        elif rt == "Procedure":
            tables["procedures"].append(_procedure_row(resource))
    counts: Dict[str, int] = {}
    for name, headers in SYNTHEA_HEADERS.items():
        rows = tables[name]
        counts[name] = len(rows)
        with open(out / f"{name}.csv", "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=headers, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert FHIR R4 bundles to Synthea-style CSV tables")
    parser.add_argument("input", help="FHIR Bundle JSON file or a directory of bundle JSON files")
    parser.add_argument("--out-dir", default="data/fhir/csv")
    args = parser.parse_args()
    counts = convert_fhir(args.input, args.out_dir)
    print(f"Wrote {args.out_dir}: " + ", ".join(f"{k}={v}" for k, v in counts.items()))


if __name__ == "__main__":
    main()
