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

PLANNED_ADMISSION_DESCRIPTION = re.compile(
    r"(?i)screening|surveillance|gynecology|rehabilitation|detoxification|"
    r"surgical department|non-urgent|elective|scheduled|therapy|check.?up|"
    r"follow.?up|wellness"
)
PLANNED_ADMISSION_REASON = re.compile(
    r"(?i)neoplasm|malignant|cancer|screening|gynecology|rehabilitation|"
    r"detox|chronic pain|migraine"
)
ACUTE_ADMISSION_REASON = re.compile(
    r"(?i)heart failure|pneumonia|injury|rupture|fracture|myocardial|stroke|"
    r"sepsis|infection|appendicitis|cholecystitis|pancreatitis|hemorrhage|"
    r"embolism|infarction|exacerbation|asthma|copd|renal failure|kidney injury|"
    r"dehydration|syncope|chest pain|dyspnea|arrhythmia|fibrillation|"
    r"hypertensive crisis|ketoacidosis|hypoglycemia"
)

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


def tier_for_probability(probability: float, cuts: Dict[str, float] | None = None) -> str:
    rules = cuts or TIER_CUTS
    if probability >= rules["high_min"]:
        return "High"
    if probability >= rules["low_max"]:
        return "Medium"
    return "Low"


def is_unplanned_acute_encounter(
    encounter_class: str | None,
    description: str | None,
    reason: str | None,
) -> bool:
    """Identify an emergency visit or a non-elective acute inpatient admission.

    Inpatient encounters in Synthea include planned surveillance/screening,
    rehabilitation, gynecology/surgical admissions, and neoplasm-related
    admissions. Those carry planned keywords or a non-acute reason and are not
    counted as the acute outcome. An inpatient "problem" encounter without a
    recorded reason is treated as an acute admission unless its description is
    explicitly planned.
    """

    cls = str(encounter_class or "").lower()
    if cls == "emergency":
        return True
    if cls != "inpatient":
        return False
    desc = str(description or "")
    reason_text = str(reason or "")
    if PLANNED_ADMISSION_DESCRIPTION.search(desc):
        return False
    if reason_text and PLANNED_ADMISSION_REASON.search(reason_text):
        return False
    if not reason_text:
        return True
    return bool(ACUTE_ADMISSION_REASON.search(reason_text))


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
