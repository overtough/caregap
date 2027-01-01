"""Clinical vocabulary, thresholds and rule-engine constants."""

from __future__ import annotations

import re
from typing import Dict, Set


CHRONIC_CATEGORY_LABELS = {
    "diabetes": "Type 2 diabetes",
    "hypertension": "Essential hypertension",
    "hyperlipidemia": "Hyperlipidemia",
    "ckd": "Chronic kidney disease",
    "heart_disease": "Coronary / heart disease",
    "asthma": "Asthma",
    "copd": "COPD",
    "obesity": "Obesity",
    "stroke": "Stroke / TIA",
    "cancer": "Cancer",
    "prediabetes": "Prediabetes",
    "anemia": "Anemia",
}

CHRONIC_PATTERNS = {
    "diabetes": re.compile(r"(?i)(?<!pre)diabetes"),
    "hypertension": re.compile(r"(?i)hypertension|hypertensive"),
    "hyperlipidemia": re.compile(
        r"(?i)hyperlipidemia|hypercholesterolemia|hypertriglyceridemia|dyslipidemia"
    ),
    "ckd": re.compile(
        r"(?i)chronic kidney disease|kidney failure|renal failure|chronic renal|diabetic kidney"
    ),
    "heart_disease": re.compile(
        r"(?i)coronary heart disease|heart failure|myocardial infarction|angina|"
        r"atrial fibrillation|cardiomyopathy|coronary artery disease|ischemic heart"
    ),
    "asthma": re.compile(r"(?i)\basthma\b"),
    "copd": re.compile(
        r"(?i)chronic obstructive pulmonary disease|\bCOPD\b|emphysema|chronic bronchitis"
    ),
    "obesity": re.compile(r"(?i)obesity|body mass index 30\+"),
    "stroke": re.compile(r"(?i)stroke|transient ischemic|cerebrovascular"),
    "cancer": re.compile(r"(?i)neoplasm|cancer|malignant"),
    "prediabetes": re.compile(r"(?i)prediabetes"),
    "anemia": re.compile(r"(?i)anemia"),
}

MED_PATTERNS = {
    "antihypertensive": re.compile(
        r"(?i)hydrochlorothiazide|chlorthalidone|amlodipine|nifedipine|lisinopril|"
        r"enalapril|ramipril|benazepril|captopril|losartan|valsartan|irbesartan|"
        r"olmesartan|telmisartan|candesartan|atenolol|metoprolol|carvedilol|"
        r"bisoprolol|propranolol|spironolactone|furosemide|torsemide|clonidine|"
        r"doxazosin|hydralazine|verapamil|diltiazem"
    ),
    "glucose_lowering": re.compile(
        r"(?i)metformin|insulin|glipizide|glyburide|glimepiride|sitagliptin|"
        r"linagliptin|saxagliptin|empagliflozin|dapagliflozin|canagliflozin|"
        r"liraglutide|semaglutide|dulaglutide|pioglitazone|repaglinide"
    ),
    "statin": re.compile(
        r"(?i)simvastatin|atorvastatin|rosuvastatin|pravastatin|lovastatin|"
        r"fluvastatin|pitavastatin|ezetimibe"
    ),
    "respiratory": re.compile(
        r"(?i)albuterol|fluticasone|salmeterol|budesonide|formoterol|montelukast|"
        r"tiotropium|ipratropium|beclomethasone|mometasone"
    ),
    "anticoagulant": re.compile(
        r"(?i)warfarin|apixaban|rivaroxaban|dabigatran|enoxaparin|clopidogrel"
    ),
    "ace_arb": re.compile(
        r"(?i)lisinopril|enalapril|ramipril|benazepril|captopril|losartan|"
        r"valsartan|irbesartan|olmesartan|telmisartan|candesartan"
    ),
}

CHRONIC_CATEGORIES = {
    "diabetes",
    "hypertension",
    "hyperlipidemia",
    "ckd",
    "heart_disease",
    "asthma",
    "copd",
    "obesity",
    "stroke",
    "cancer",
}

CHRONIC_MED_CLASSES = {
    "antihypertensive",
    "glucose_lowering",
    "statin",
    "respiratory",
    "anticoagulant",
}

EMERGENCY_CLASSES = {"emergency", "inpatient", "urgentcare"}
ACUTE_UNPLANNED_CLASSES = {"emergency", "inpatient"}

TIER_CUTS = {"low_max": 0.12, "high_min": 0.30}

# Recency windows used before a lab/vital may enter the model feature vector.
LAB_RECENCY_DAYS = {
    "hba1c": 540,
    "egfr": 540,
    "ldl": 540,
    "bmi": 540,
    "sbp": 365,
    "dbp": 365,
    "glucose": 365,
    "creatinine": 540,
}


def condition_categories(description: str | None) -> Set[str]:
    desc = description or ""
    return {key for key, pattern in CHRONIC_PATTERNS.items() if pattern.search(desc)}


def medication_classes(description: str | None) -> Set[str]:
    desc = description or ""
    return {key for key, pattern in MED_PATTERNS.items() if pattern.search(desc)}


def tier_for_probability(probability: float) -> str:
    if probability >= TIER_CUTS["high_min"]:
        return "High"
    if probability >= TIER_CUTS["low_max"]:
        return "Medium"
    return "Low"


def condition_display_label(description: str | None) -> str:
    """Return a concise clinical label for a Synthea condition description."""
    desc = description or ""
    cats = condition_categories(desc)
    priority = [
        "diabetes",
        "hypertension",
        "hyperlipidemia",
        "ckd",
        "heart_disease",
        "asthma",
        "copd",
        "obesity",
        "stroke",
        "cancer",
        "prediabetes",
        "anemia",
    ]
    for cat in priority:
        if cat in cats and cat in CHRONIC_CATEGORY_LABELS:
            return CHRONIC_CATEGORY_LABELS[cat]
    return desc.replace("(disorder)", "").replace("(finding)", "").strip()
