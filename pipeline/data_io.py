"""Readers and small helpers for the Synthea CSV extracts."""

from __future__ import annotations

from pathlib import Path
from typing import Dict

import numpy as np
import pandas as pd


DATE_COLUMNS = {
    "patients": ["BIRTHDATE", "DEATHDATE"],
    "encounters": ["START", "STOP"],
    "conditions": ["START", "STOP"],
    "medications": ["START", "STOP"],
    "observations": ["DATE"],
    "procedures": ["DATE"],
}

TABLE_FILES = {
    "patients": "patients.csv",
    "encounters": "encounters.csv",
    "conditions": "conditions.csv",
    "medications": "medications.csv",
    "observations": "observations.csv",
    "procedures": "procedures.csv",
}


def _read_table(name: str, path: Path) -> pd.DataFrame:
    # dtype=str avoids pandas 3 / pyarrow inferred string comparisons in mixed columns.
    df = pd.read_csv(path, dtype=str, keep_default_na=False, na_values=[""])
    for col in DATE_COLUMNS.get(name, []):
        df[col] = pd.to_datetime(df[col], utc=True, errors="coerce")
    # ROW is the 1-based physical line in the original CSV (header is line 1).
    df["ROW"] = np.arange(len(df), dtype=np.int64) + 2
    for col in ("TOTAL_CLAIM_COST", "BASE_ENCOUNTER_COST", "PAYER_COVERAGE", "BASE_COST"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def load_tables(raw_dir: str | Path) -> Dict[str, pd.DataFrame]:
    """Load the Synthea tables used by CareGap Radar.

    Underscore-prefixed files are ignored, so a FHIR-converted folder can use
    the exact same schema and filenames.
    """

    raw = Path(raw_dir)
    tables: Dict[str, pd.DataFrame] = {}
    for name, filename in TABLE_FILES.items():
        path = raw / filename
        if path.exists():
            tables[name] = _read_table(name, path)
    required = {"patients", "encounters", "conditions", "medications", "observations"}
    missing = required - set(tables)
    if missing:
        raise FileNotFoundError(
            f"Missing required Synthea tables in {raw}: {', '.join(sorted(missing))}"
        )
    return tables


def group_by_patient(df: pd.DataFrame) -> Dict[str, pd.DataFrame]:
    if df.empty:
        return {}
    return {str(pid): part for pid, part in df.groupby("PATIENT", sort=False)}


def safe_float(value) -> float | None:
    try:
        out = float(value)
        if np.isnan(out) or np.isinf(out):
            return None
        return out
    except (TypeError, ValueError):
        return None


def clean_name(value: str | None) -> str:
    if not value:
        return ""
    # Synthea appends a numeric salt to first/last names (e.g. "Milo271").
    import re

    return re.sub(r"\d+$", "", str(value)).strip()
