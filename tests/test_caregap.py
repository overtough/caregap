from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from pipeline.data_io import load_tables
from pipeline.domain import TIER_CUTS, is_unplanned_acute_encounter, tier_for_probability
from pipeline.features import extract_patient_snapshot, prepare_canonical_observations
from pipeline.fhir_ingest import convert_fhir


ROOT = Path(__file__).resolve().parents[1]
UTC = "UTC"


def _ts(value: str) -> pd.Timestamp:
    return pd.Timestamp(value, tz=UTC)


class TemporalLeakageTests(unittest.TestCase):
    def _build_case(self):
        snapshot = _ts("2024-04-01")
        patient = pd.Series(
            {
                "Id": "p-test",
                "BIRTHDATE": _ts("1960-01-01"),
                "DEATHDATE": pd.NaT,
                "GENDER": "M",
                "ROW": 2,
            }
        )
        encounters = pd.DataFrame(
            [
                {
                    "Id": "e-prior-ed",
                    "START": _ts("2023-10-01T10:00:00Z"),
                    "STOP": _ts("2023-10-01T14:00:00Z"),
                    "PATIENT": "p-test",
                    "ENCOUNTERCLASS": "emergency",
                    "CODE": "50849002",
                    "DESCRIPTION": "Emergency department visit",
                    "REASONDESCRIPTION": "Chest pain",
                    "TOTAL_CLAIM_COST": 900.0,
                    "ROW": 2,
                },
                {
                    "Id": "e-prior-amb",
                    "START": _ts("2024-03-20T09:00:00Z"),
                    "STOP": _ts("2024-03-20T09:20:00Z"),
                    "PATIENT": "p-test",
                    "ENCOUNTERCLASS": "ambulatory",
                    "CODE": "185345009",
                    "DESCRIPTION": "Encounter for symptom",
                    "REASONDESCRIPTION": "Hypertension",
                    "TOTAL_CLAIM_COST": 120.0,
                    "ROW": 3,
                },
                {
                    "Id": "e-future-ed",
                    "START": _ts("2024-05-15T10:00:00Z"),
                    "STOP": _ts("2024-05-15T12:00:00Z"),
                    "PATIENT": "p-test",
                    "ENCOUNTERCLASS": "emergency",
                    "CODE": "50849002",
                    "DESCRIPTION": "Future emergency visit",
                    "REASONDESCRIPTION": "Future event",
                    "TOTAL_CLAIM_COST": 1500.0,
                    "ROW": 4,
                },
            ]
        )
        conditions = pd.DataFrame(
            [
                {
                    "START": _ts("2022-01-01"),
                    "STOP": pd.NaT,
                    "PATIENT": "p-test",
                    "ENCOUNTER": "e-prior-amb",
                    "CODE": "44054006",
                    "DESCRIPTION": "Type 2 diabetes mellitus",
                    "ROW": 2,
                },
                {
                    "START": _ts("2021-01-01"),
                    "STOP": pd.NaT,
                    "PATIENT": "p-test",
                    "ENCOUNTER": "e-prior-amb",
                    "CODE": "38341003",
                    "DESCRIPTION": "Hypertension",
                    "ROW": 3,
                },
                {
                    "START": _ts("2024-05-01"),  # future diagnosis: must be ignored
                    "STOP": pd.NaT,
                    "PATIENT": "p-test",
                    "ENCOUNTER": "e-future-ed",
                    "CODE": "709044004",
                    "DESCRIPTION": "Chronic kidney disease",
                    "ROW": 4,
                },
            ]
        )
        medications = pd.DataFrame(
            [
                {
                    "START": _ts("2023-01-01"),
                    "STOP": pd.NaT,
                    "PATIENT": "p-test",
                    "ENCOUNTER": "e-prior-amb",
                    "CODE": "860975",
                    "DESCRIPTION": "Metformin 500 MG Oral Tablet",
                    "ROW": 2,
                },
                {
                    "START": _ts("2023-02-01"),
                    "STOP": pd.NaT,
                    "PATIENT": "p-test",
                    "ENCOUNTER": "e-prior-amb",
                    "CODE": "314076",
                    "DESCRIPTION": "Lisinopril 10 MG Oral Tablet",
                    "ROW": 3,
                },
                {
                    "START": _ts("2024-05-02"),  # future medication: must be ignored
                    "STOP": pd.NaT,
                    "PATIENT": "p-test",
                    "ENCOUNTER": "e-future-ed",
                    "CODE": "123",
                    "DESCRIPTION": "Future medication",
                    "ROW": 4,
                },
            ]
        )
        observations = pd.DataFrame(
            [
                {
                    "DATE": _ts("2024-02-01T08:00:00Z"),
                    "PATIENT": "p-test",
                    "ENCOUNTER": "e-prior-amb",
                    "CODE": "4548-4",
                    "DESCRIPTION": "Hemoglobin A1c/Hemoglobin.total in Blood",
                    "VALUE": "8.6",
                    "UNITS": "%",
                    "TYPE": "numeric",
                    "ROW": 2,
                },
                {
                    "DATE": _ts("2024-05-10T08:00:00Z"),
                    "PATIENT": "p-test",
                    "ENCOUNTER": "e-future-ed",
                    "CODE": "4548-4",
                    "DESCRIPTION": "Hemoglobin A1c/Hemoglobin.total in Blood",
                    "VALUE": "11.0",
                    "UNITS": "%",
                    "TYPE": "numeric",
                    "ROW": 3,
                },
                {
                    "DATE": _ts("2024-03-01T08:00:00Z"),
                    "PATIENT": "p-test",
                    "ENCOUNTER": "e-prior-amb",
                    "CODE": "8480-6",
                    "DESCRIPTION": "Systolic Blood Pressure",
                    "VALUE": "150",
                    "UNITS": "mm[Hg]",
                    "TYPE": "numeric",
                    "ROW": 4,
                },
                {
                    "DATE": _ts("2024-03-01T08:00:00Z"),
                    "PATIENT": "p-test",
                    "ENCOUNTER": "e-prior-amb",
                    "CODE": "8462-4",
                    "DESCRIPTION": "Diastolic Blood Pressure",
                    "VALUE": "95",
                    "UNITS": "mm[Hg]",
                    "TYPE": "numeric",
                    "ROW": 5,
                },
            ]
        )
        procedures = pd.DataFrame(
            [
                {
                    "DATE": _ts("2024-03-01"),
                    "PATIENT": "p-test",
                    "ENCOUNTER": "e-prior-amb",
                    "DESCRIPTION": "Blood pressure monitoring",
                    "CODE": "46973005",
                    "BASE_COST": 20.0,
                    "ROW": 2,
                }
            ]
        )
        return (
            patient,
            encounters,
            conditions,
            medications,
            prepare_canonical_observations(observations),
            procedures,
            snapshot,
        )

    def test_future_records_never_enter_features_or_gaps(self):
        patient, encounters, conditions, medications, observations, procedures, snapshot = self._build_case()
        state = extract_patient_snapshot(
            patient=patient,
            patient_encounters=encounters,
            patient_conditions=conditions,
            patient_medications=medications,
            patient_observations=observations,
            patient_procedures=procedures,
            snapshot=snapshot,
        )
        self.assertEqual([e["id"] for e in state["prior_encounters"]], ["e-prior-ed", "e-prior-amb"])
        self.assertNotIn("e-future-ed", {e["id"] for e in state["prior_encounters"]})
        self.assertEqual(state["latest"]["hba1c"]["v"], 8.6)
        self.assertNotIn("chronic kidney disease", {c["description"].lower() for c in state["active_conditions"]})
        self.assertNotIn("Future medication", {m["description"] for m in state["active_medications"]})
        self.assertEqual(state["features"]["unplanned_730_count"], 1.0)
        self.assertTrue(all(e["t"] <= snapshot for e in state["prior_encounters"]))
        self.assertTrue(all(p["t"] <= snapshot for p in state["series"]["hba1c"]))
        gap_ids = {g["id"] for g in state["gaps"]}
        self.assertIn("diabetes-control", gap_ids)
        self.assertIn("hypertension-control", gap_ids)
        self.assertNotIn("diabetes-therapy", gap_ids)
        self.assertNotIn("hypertension-therapy", gap_ids)
        self.assertEqual(state["features"]["care_gap_count"], float(len(state["gaps"])))

    def test_tier_thresholds(self):
        self.assertEqual(tier_for_probability(TIER_CUTS["high_min"]), "High")
        self.assertEqual(tier_for_probability(TIER_CUTS["high_min"] - 0.001), "Medium")
        self.assertEqual(tier_for_probability(TIER_CUTS["low_max"]), "Medium")
        self.assertEqual(tier_for_probability(TIER_CUTS["low_max"] - 0.001), "Low")

    def test_planned_inpatients_are_not_acute_outcomes(self):
        self.assertTrue(is_unplanned_acute_encounter("emergency", "Emergency visit", ""))
        self.assertTrue(is_unplanned_acute_encounter("inpatient", "Inpatient stay", "Pneumonia"))
        self.assertTrue(is_unplanned_acute_encounter("inpatient", "Encounter for problem", ""))
        self.assertFalse(is_unplanned_acute_encounter("inpatient", "Screening surveillance", ""))
        self.assertFalse(is_unplanned_acute_encounter("inpatient", "Gynecology service", ""))
        self.assertFalse(
            is_unplanned_acute_encounter(
                "inpatient", "Encounter for problem", "Malignant neoplasm of breast"
            )
        )
        self.assertFalse(is_unplanned_acute_encounter("ambulatory", "Office visit", ""))


class ProcessedArtifactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cohort_path = ROOT / "data" / "processed" / "cohort.json"
        if not cls.cohort_path.exists():
            raise unittest.SkipTest("Run pipeline.build_dataset before artifact tests")
        cls.cohort = json.loads(cls.cohort_path.read_text())
        cls.metrics = json.loads((ROOT / "data" / "processed" / "metrics.json").read_text())
        cls.first = cls.cohort["patients"][0]
        cls.patient = json.loads(
            (ROOT / "data" / "processed" / "patients" / f"{cls.first['id']}.json").read_text()
        )

    def test_brief_is_fully_grounded_and_resolvable(self):
        evidence = self.patient["evidence"]
        brief = self.patient["brief"]
        self.assertGreaterEqual(brief["grounding"]["statements"], 3)
        self.assertEqual(brief["grounding"]["ungrounded"], 0)
        for block in brief["blocks"]:
            for statement in block["statements"]:
                self.assertTrue(statement["citations"], statement["text"])
                for key in statement["citations"]:
                    self.assertIn(key, evidence)

    def test_timeline_and_evidence_obey_snapshot_cutoff(self):
        snapshot = self.patient["patient"]["snapshot_date"]
        for item in self.patient["timeline"]:
            self.assertLessEqual(item["date"], snapshot)
        for item in self.patient["evidence"].values():
            timestamp = item.get("timestamp")
            if timestamp:
                self.assertLessEqual(str(timestamp)[:10], snapshot)

    def test_risk_payload_is_consistent(self):
        risk = self.patient["risk"]
        cuts = self.metrics.get("tier_cuts") or self.cohort["meta"].get("tier_cuts")
        self.assertEqual(risk["tier"], tier_for_probability(risk["probability"], cuts))
        self.assertIn(risk["tier"], {"High", "Medium", "Low"})
        evidence = self.patient["evidence"]
        for factor in risk["top_drivers"] + risk["protective_factors"]:
            for key in factor["evidence_keys"]:
                self.assertIn(key, evidence)

    def test_temporal_validation_has_no_window_overlap_and_lab_features(self):
        tv = self.metrics["temporal_validation"]
        self.assertLess(tv["train_window_end_max"], tv["test_snapshot_min"])
        self.assertLessEqual(tv["train_snapshot_max"], "2017-01-01")
        self.assertIn("planned", self.metrics["target_definition"].lower())
        feature_keys = {f["key"] for f in self.metrics["features"]}
        self.assertTrue({"egfr_low", "ldl_high", "clinical_red_flag_count"}.issubset(feature_keys))
        self.assertGreater(tv["high_threshold"]["ppv"], 0.40)


class FhirIngestionTests(unittest.TestCase):
    def test_sample_bundle_converts_to_canonical_tables(self):
        sample = ROOT / "examples" / "fhir_bundle_sample.json"
        with tempfile.TemporaryDirectory() as tmp:
            counts = convert_fhir(sample, tmp)
            self.assertEqual(counts["patients"], 1)
            self.assertEqual(counts["encounters"], 2)
            self.assertEqual(counts["conditions"], 2)
            self.assertEqual(counts["medications"], 2)
            self.assertEqual(counts["observations"], 5)
            tables = load_tables(tmp)
            self.assertEqual(tables["patients"].iloc[0]["FIRST"], "Meera")
            classes = set(tables["encounters"]["ENCOUNTERCLASS"])
            self.assertEqual(classes, {"ambulatory", "emergency"})
            obs_desc = set(tables["observations"]["DESCRIPTION"])
            self.assertIn("Systolic Blood Pressure", obs_desc)
            self.assertIn("Hemoglobin A1c/Hemoglobin.total in Blood", obs_desc)


if __name__ == "__main__":
    unittest.main()
