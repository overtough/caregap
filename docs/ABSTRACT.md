# CareGap Radar — Abstract Submission

## 1. Problem understanding

In the US, emergency departments and primary-care clinics carry an unsustainable volume of acute visits, many of which are preventable exacerbations of chronic disease. For a person with Type 2 diabetes, essential hypertension, asthma, or another chronic condition, the warning signs are usually already in the EHR: a missed follow-up, a slowly rising HbA1c, a falling eGFR, a medication list that no longer matches the problem list. They are difficult to see because they are scattered across visits, encounters, conditions, medications, procedures, and observations collected over years.

The clinical task is not simply to raise an alarm. It is to turn a fragmented longitudinal record into a **pre-visit decision brief** that (a) identifies patients at highest risk of an unplanned emergency encounter or acute inpatient admission in the next 6–12 months, (b) surfaces actionable care gaps and clinical red flags, and (c) gives a busy clinician an interpretable 30-second summary whose every claim can be checked against a source record. Trust demands that the system never silently turns a missing lab into a normal lab, and never invents a citation.

## 2. Proposed AI/ML approach

**Temporal risk model.** We use an L2-regularized logistic regression with eight transparent features: prior ED/inpatient encounters in 24 months, all encounters in 24 months, ambulatory visits in 12 months, procedures in 12 months, active chronic-condition count, age, active medication burden, and all active conditions. Count features are log(1+x) transformed to limit outlier pull. Logistic regression was chosen over a black-box model because its per-patient explanation is exact: `contribution_i = coefficient_i × standardized_value_i`, with no surrogate or approximation. All retained coefficients are positive and clinically plausible.

**Validation.** Each patient gets one prospective landmark snapshot set 365 days before their last recorded event, guaranteeing a full follow-up window. Features use rows with timestamp ≤ snapshot; the label is any emergency or inpatient encounter strictly in the following 365 days. The temporal holdout trains only on snapshots before 2019-01-01 (`n=353`, 103 events) and evaluates on snapshots from 2019 onward (`n=474`, 105 events). Hyperparameter `C` is selected by stratified CV inside the training period only. The final dashboard model is refit on all 827 eligible snapshots. Temporal holdout ROC-AUC is 0.698, PR-AUC 0.487, Brier 0.156; 5-fold CV ROC-AUC is 0.741. Tier bands are absolute predicted probabilities: Low <12%, Medium 12–<30%, High ≥30%.

**Care-gap logic.** A deterministic rule engine operates on the same locked snapshot and surfaces: diabetes monitoring/control/therapy gaps, blood-pressure monitoring/control/therapy gaps, lipid therapy and LDL elevation, renal monitoring and reduced eGFR, respiratory therapy omission, follow-up discontinuity, polypharmacy, and rising HbA1c/SBP or declining eGFR trends. Each flag carries severity, detail, action, and evidence keys.

**Hallucination control.** The 30-second brief is composed from structured facts, and every sentence carries evidence keys that resolve to source records (CSV row, timestamp, value). In the bundled build, all 827 briefs were rewritten with `gpt-4o-mini` under a strict one-fact-at-a-time contract: every numeric value, time window, and negation must be preserved exactly, every fact must be rewritten once, and accepted text inherits the original source-record citations. Invalid output triggers corrective retries, then deterministic fallback. No key is stored in the repository.

## 3. Dataset understanding and assumptions

We use the open **Synthea sample CSV cohort** (1,171 synthetic patients, 53,346 encounters). Patients are linked by `PATIENT`; encounters by `Id`; all other tables attach to patient and encounter identifiers. Observation descriptions are mapped to canonical concepts (SBP, DBP, HbA1c, eGFR, LDL, BMI, glucose, creatinine, etc.); non-numeric and unrecognized values are excluded from numeric features and flagged as missing. Conditions are active when `START ≤ snapshot` and `STOP` is null or after the snapshot. Medications are active under the same rule; active medication burden deduplicates by description.

Cohort assumptions: adults ≥18, alive at snapshot, and at least one encounter in the prior 730 days. This yields 827 patients with an observed 12-month event rate of 25.2%. Missing labs are mean-imputed inside the model pipeline and explicitly marked as imputed; the gap layer separately reports absent/overdue measurements. Because the synthetic lab series is sparse and missingness is informative, the risk model deliberately relies on utilization and burden features, while lab/vital abnormalities are explained with timestamps in the gap and trend layers.

## 4. Model architecture / pipeline

1. **Ingest and align** — read Synthea CSVs (or FHIR R4 Bundles converted by `pipeline/fhir_ingest.py`), normalize timestamps to UTC, map observations to canonical clinical concepts, and attach source row numbers.
2. **Per-patient temporal snapshot** — choose the landmark, discard every row after it from features, gaps, trends, timeline, and evidence.
3. **Feature and gap layer** — compute log-scaled utilization/burden features, exact deterministic care gaps, and evidence keys.
4. **Risk and attribution** — fit L2 logistic regression; predict probability, assign absolute tier, and compute exact per-feature log-odds contributions with evidence keys.
5. **Brief and dashboard export** — compose a structured brief, validate citations, and write cohort summary, metrics, per-patient JSON, and an auditable evaluation CSV.
6. **Clinician app** — Flask JSON API plus static vanilla JS/SVG dashboard: roster, patient inspector, 30-second brief, reasoning and gaps, trends, active problems/medications, filterable encounter timeline, evidence drawer, cohort overview, and model card.

## 5. Expected output

- **Risk tiers** (Low / Medium / High) with calibrated 12-month probability for every eligible patient.
- **Feature-level explanations** as exact log-odds drivers and protective factors, with source-record links.
- **Actionable care-gap cards** with severity, plain-language detail, and recommended action.
- **Longitudinal trend charts** for SBP, HbA1c, eGFR, and LDL with goal/reference lines and clickable source points.
- **Chronological encounter timeline** with unscheduled/acute and routine filters.
- **Citation-backed 30-second pre-visit brief** with per-sentence citations, a grounding badge, and a slide-over evidence inspector resolving each claim to a source table row.
- **Model and validation view** with temporal holdout metrics, calibration table, threshold performance, coefficients, leakage guardrails, and known limitations.

The working prototype, source, test suite, sample FHIR bundle, and this write-up are in the repository.
