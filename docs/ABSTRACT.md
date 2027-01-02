# CareGap Radar — Abstract Submission

## 1. Problem understanding

In the US, emergency departments and primary-care clinics carry an unsustainable volume of acute visits, many of which are preventable exacerbations of chronic disease. For a person with Type 2 diabetes, essential hypertension, asthma, or another chronic condition, the warning signs are usually already in the EHR: a missed follow-up, a slowly rising HbA1c, a falling eGFR, a medication list that no longer matches the problem list. They are difficult to see because they are scattered across visits, encounters, conditions, medications, procedures, and observations collected over years.

The clinical task is not simply to raise an alarm. It is to turn a fragmented longitudinal record into a **pre-visit decision brief** that (a) identifies patients at highest risk of an unplanned emergency encounter or acute inpatient admission in the next 6–12 months, (b) surfaces actionable care gaps and clinical red flags, and (c) gives a busy clinician an interpretable 30-second summary whose every claim can be checked against a source record. Trust demands that the system never silently turns a missing lab into a normal lab, and never invents a citation.

## 2. Proposed AI/ML approach

**Temporal risk model.** The model family is selected on patient-grouped out-of-fold predictions from historical training landmarks only: an L2-regularized logistic regression against fixed-hyperparameter random forest, extra trees, and histogram gradient boosting. **Extra trees (500 trees)** won on OOF ROC-AUC and is the deployed model. All candidates use the same eight features: procedures in 12 months, all encounters in 24 months, active conditions, unplanned acute encounters in 24 months, ambulatory visits in 12 months, eGFR <60, LDL ≥130 mg/dL, and an abnormal lab/vital flag count (eGFR<60, LDL≥130, BMI≥30); count features are log(1+x) transformed. Explanations are **exact TreeSHAP values in probability space** — base risk + Σ feature contributions = predicted probability, verified in tests. Age, comorbidity count, medication burden, worsening-trend count, and HbA1c/SBP control flags were tested in an offline ablation and did not improve held-out discrimination at this cohort size.

**Validation.** The outcome is an emergency encounter or non-elective acute inpatient admission strictly within 365 days after the snapshot; planned surveillance, rehabilitation, gynecology/surgical, and neoplasm-related admissions are excluded. Training uses 3,553 historical annual landmarks (2013–2017) whose outcome windows end by 2018-01-01; evaluation uses 742 future snapshots (2018-01-27 through 2019-04-29, 105 events, 14.15%). There is no outcome-window overlap. Model family and hyperparameters are selected on training OOF only; the final dashboard model is refit on 4,295 rows. Temporal ROC-AUC is 0.687, PR-AUC 0.387, Brier 0.108 (model comparison: L2 logistic OOF AUC 0.665 / test 0.678; random forest OOF 0.675 / test 0.685; extra trees OOF 0.675 / test 0.687; histogram gradient boosting OOF 0.671 / test 0.658). The High-tier cutoff is selected on training OOF for PPV ≥40% and sensitivity ≥25%, then frozen: at test it flags 9.7% of snapshots with 44.4% PPV, 30.5% sensitivity, 93.7% specificity and 89.1% NPV. A patient-disjoint check (no patient on both sides, 742 snapshots, 105 events) gives extra trees AUC 0.664 / PR-AUC 0.366 / Brier 0.109 and L2 logistic AUC 0.669 / PR-AUC 0.331 / Brier 0.111. Tier bands: Low <12%, Medium 12–<20.25%, High ≥20.25%.

**Care-gap logic.** A deterministic rule engine operates on the same locked snapshot and surfaces: diabetes monitoring/control/therapy gaps, blood-pressure monitoring/control/therapy gaps, lipid therapy and LDL elevation, renal monitoring and reduced eGFR, respiratory therapy omission, follow-up discontinuity, polypharmacy, and rising HbA1c/SBP or declining eGFR trends. Each flag carries severity, detail, action, and evidence keys.

**Hallucination control.** The 30-second brief is composed from structured facts, and every sentence carries evidence keys that resolve to source records (CSV row, timestamp, value). In the bundled build, all 742 briefs were rewritten with `gpt-4o-mini` under a strict one-fact-at-a-time contract: every numeric value, time window, and negation must be preserved exactly, every fact must be rewritten once, and accepted text inherits the original source-record citations. Invalid output triggers corrective retries, then deterministic fallback. No key is stored in the repository.

## 3. Dataset understanding and assumptions

We use the open **Synthea sample CSV cohort** (1,171 synthetic patients, 53,346 encounters). Patients are linked by `PATIENT`; encounters by `Id`; all other tables attach to patient and encounter identifiers. Observation descriptions are mapped to canonical concepts (SBP, DBP, HbA1c, eGFR, LDL, BMI, glucose, creatinine, etc.); non-numeric and unrecognized values are excluded from numeric features and flagged as missing. Conditions are active when `START ≤ snapshot` and `STOP` is null or after the snapshot. Medications are active under the same rule; active medication burden deduplicates by description.

Cohort assumptions: adults ≥18, alive at snapshot, and at least one encounter in the prior 730 days. The final dashboard/validation cohort is 742 snapshots (2018-01-27 to 2019-04-29) with a 14.15% observed 12-month unplanned event rate. Missing labs are mean-imputed inside the model pipeline and explicitly marked as imputed; the gap layer separately reports absent/overdue measurements. Three lab/vital flags (eGFR<60, LDL≥130, abnormal flag count) are model inputs; HbA1c/SBP control and worsening-trend rules remain in the care-gap and trend layer. Utilization features dominate the ensemble's attribution mass — an honest limitation of this synthetic cohort.

## 4. Model architecture / pipeline

1. **Ingest and align** — read Synthea CSVs (or FHIR R4 Bundles converted by `pipeline/fhir_ingest.py`), normalize timestamps to UTC, map observations to canonical clinical concepts, and attach source row numbers.
2. **Per-patient temporal snapshot** — choose the landmark, discard every row after it from features, gaps, trends, timeline, and evidence.
3. **Feature and gap layer** — compute log-scaled utilization/burden and lab/vital features, exact deterministic care gaps, and evidence keys.
4. **Risk and attribution** — select the model family on training OOF (linear vs tree ensembles); predict probability, assign absolute tier, and compute exact TreeSHAP additive contributions in probability space with evidence keys.
5. **Brief and dashboard export** — compose a structured brief, validate citations, and write cohort summary, metrics, per-patient JSON, and an auditable evaluation CSV.
6. **Clinician app** — Flask JSON API plus static vanilla JS/SVG dashboard: roster, patient inspector, 30-second brief, reasoning and gaps, trends, active problems/medications, filterable encounter timeline, evidence drawer, cohort overview, and model card.
7. **Live scoring surfaces** — a what-if risk simulator that calls the persisted model artifact (`model.joblib`) on raw pre-snapshot inputs and reproduces stored patient risk; a FHIR intake path that normalizes an uploaded R4 Bundle, locks its snapshot at the latest recorded event, and returns risk, drivers, and care gaps.
8. **Closure workflow** — outreach tasks created from care-gap cards or the task queue, with owner, priority, due date, inline status updates, local JSON persistence, and an append-only activity trail for task and FHIR events.

## 5. Expected output

- **Risk tiers** (Low / Medium / High) with calibrated 12-month probability for every eligible patient.
- **Feature-level explanations** as exact TreeSHAP probability-point drivers and protective factors, with source-record links.
- **Actionable care-gap cards** with severity, plain-language detail, and recommended action.
- **Longitudinal trend charts** for SBP, HbA1c, eGFR, and LDL with goal/reference lines and clickable source points.
- **Chronological encounter timeline** with unscheduled/acute and routine filters.
- **Citation-backed 30-second pre-visit brief** with per-sentence citations, a grounding badge, and a slide-over evidence inspector resolving each claim to a source table row.
- **Model and validation view** with temporal holdout metrics, model comparison, patient-disjoint check, calibration table, threshold performance, feature contribution strength, leakage guardrails, and known limitations.
- **What-if risk simulator** with sliders and typed inputs for the 8 model features, presets, patient baseline loading, and live exact TreeSHAP contributions.
- **Live FHIR R4 intake** that scores an uploaded Bundle into risk, drivers, and care gaps without leaving the local process.
- **Outreach task queue and activity trail** that turn flagged gaps into assigned, trackable follow-up work.

The working prototype, source, test suite, sample FHIR bundle, and this write-up are in the repository.
