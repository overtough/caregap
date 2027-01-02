# CareGap Radar — Product Context

## Product

CareGap Radar is a clinician-facing pre-visit decision-support app. It turns a longitudinal Synthea EHR record into a 12-month risk tier, the exact factors behind that tier, actionable care gaps, longitudinal vital/lab trends, and a 30-second brief whose claims resolve to source rows — plus a what-if risk simulator, live FHIR R4 Bundle intake, and an outreach task queue with an activity trail.

## Who it is for

Primary-care clinicians, chronic-care nurses, and triage staff working under time pressure before an exam-room visit. They need the important change, the missing care process, and the source record in seconds — not another analytics dashboard to interpret.

## Why it matters

For people with Type 2 diabetes, hypertension, asthma, or other chronic conditions, warning signs are scattered across encounters, conditions, medications, and labs for years. The product assembles the record before the visit so a preventable acute episode can be caught earlier.

## Product truths

- Synthetic data only: the source is the public Synthea sample, not real PHI.
- Every clinical statement is tied to structured source evidence.
- Strict temporal cutoff per prediction: no post-snapshot row enters a feature, gap, trend, or brief fact.
- Risk tiers are absolute predicted probabilities with the High cutoff chosen on training OOF for alert burden (currently Low <12%, Medium 12–<20.25%, High ≥20.25%; thresholds live in `metrics.json`).
- The default brief is deterministic. An optional LLM rewrite must pass the same citation contract.
- FHIR R4 Bundles can be normalized into the same canonical tables.
- The simulator is a what-if view of the locked model (extra trees selected on patient-grouped OOF; exact TreeSHAP probability contributions), not a causal treatment effect.
- Outreach tasks are a local prototype workflow; changes are recorded in the activity trail.

## Non-goals

- Diagnosis, treatment orders, or autonomous clinical decisions.
- A general-purpose EHR replacement.
- Claims of causal effect from model attributions.
- Real-time deployment monitoring or regulatory certification.

## Success

A clinician can answer in under a minute: is this patient high risk, why, what gap should be closed before or at the visit, what changed over time, and where is the source record? Then they can test a what-if, score an incoming FHIR bundle, and assign the outreach task — all in the same workspace.
