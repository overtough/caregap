# CareGap Radar

**Proactive risk triage, actionable care-gap detection, and citation-grounded 30-second clinical briefs — built on longitudinal Synthea EHR records.**

CareGap Radar is a clinician-facing decision-support prototype for the DataForge (E-Cell, IIT Roorkee · E-Summit 2027) **CareGap Radar** problem statement, sponsored by Spark Eighteen.

The prototype turns fragmented, multi-year Synthea tables into a single pre-visit view: a calibrated 12-month risk tier, the exact factors behind that tier, overdue care processes, longitudinal vital/lab trends, and a short brief whose every claim resolves to a source record.

![Patient inspector — 30-second brief and reasoning](docs/screenshots/patient.png)

## Why this exists

For people living with Type 2 diabetes, hypertension, asthma, or other chronic conditions, the warning signs usually appear long before an emergency department visit or admission: a missed follow-up, an A1c that keeps climbing, a medication list that no longer matches the problem list. Those signals sit across encounters, conditions, medications, observations, and procedures. A busy clinician cannot assemble that history in the few minutes before walking into an exam room.

CareGap Radar does the assembly work, then makes its reasoning inspectable.

## What is in the prototype

| Requirement from the brief | Implementation |
|---|---|
| Longitudinal data pipeline with zero leakage | `pipeline/data_io.py`, `pipeline/features.py`, strict per-patient snapshot cutoff; only rows with timestamp ≤ snapshot enter features, gaps, trends, and brief facts. Every patient JSON ships with an evidence registry pointing to source CSV rows. |
| Interpretable risk engine | L2 logistic regression on 8 clinically directional pre-snapshot features including eGFR, LDL, and abnormal lab/vital flags. Exact per-feature log-odds contributions are computed for every patient; tier thresholds are absolute probabilities (Low <12%, Medium 12–<23.5%, High ≥23.5%) with the High cutoff selected for alert burden. |
| Detected care gaps / red flags | Deterministic rules in `pipeline/features.py` cover diabetes monitoring and control, blood-pressure monitoring and control, therapy omissions, renal monitoring and eGFR, lipid therapy, inhaler therapy, follow-up continuity, polypharmacy, and rising/declining trends. |
| Interactive clinician dashboard | Vanilla JS + SVG app in `static/` served by Flask (`app.py`). Patient roster, risk ring, 30-second brief, driver bars, gap cards, four-panel trend charts, active problems/medications, filterable encounter timeline, slide-over evidence drawer, cohort overview, and model card. |
| 30-second pre-visit brief grounded in citations | `pipeline/briefs.py` composes a structured brief; every sentence carries evidence keys that resolve to exact observations, encounters, conditions, medications, or procedures in the patient's `evidence` map. The UI lets a clinician click any citation chip and inspect the source row. |
| Stretch: LLM for tabular/structured data | All 742 bundled briefs are rewritten by `gpt-4o-mini` via `pipeline/llm_enrich.py`. Each grounded fact is rewritten one-for-one; strict validation rejects any added/dropped number, changed time window, flipped negation, or missing fact, with corrective retries and deterministic fallback. See [Grounded LLM rewrite](#5-stretch-goal--grounded-llm-rewrite-gpt-4o-mini). |
| Stretch: direct FHIR R4 ingestion | `pipeline/fhir_ingest.py` converts HL7 FHIR R4 Bundles (`Patient`, `Encounter`, `Condition`, `Observation` including BP panels, `MedicationRequest/Statement`, `Procedure`) into Synthea-compatible CSV tables. A sample bundle and expected output are included. |

## Quick start

### Prerequisites

- Python 3.11+ (tested on Python 3.14)
- No Node/build step is required for the app; the frontend is static HTML/CSS/JS with hand-drawn SVG charts.

### Install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Data and artifacts

This workspace already contains the Synthea sample extract (`data/raw/csv`) and built artifacts (`data/processed`). To reproduce from a fresh checkout:

```bash
mkdir -p data/raw
curl -L -o data/synthea_sample_data_csv_apr2020.zip \
  https://synthetichealth.github.io/synthea-sample-data/downloads/synthea_sample_data_csv_apr2020.zip
unzip -q data/synthea_sample_data_csv_apr2020.zip -d data/raw

python -m pipeline.build_dataset \
  --raw-dir data/raw/csv \
  --out-dir data/processed
```

The build takes roughly a minute and prints cohort exclusions, temporal-validation metrics, tier counts, and the most common care gaps.

#### Dataset links embedded in the brief PDF

The problem-statement PDF embeds two dataset links (they are annotations, so plain text extraction misses them):

1. **MITRE Box `.gz`** — `https://mitre.box.com/shared/static/3bo45m48ocpzp8fc0tp005vax7l93xji.gz`
   This is a **~22 GB compressed archive** whose tar listing starts with `synthea_1m_fhir_3_0_May_24/` (Synthea 1M patients, FHIR 3.0, nested `.tar.gz` shards). It is useful for scale testing or FHIR ingestion work, but far too large for this local prototype. The current CSV sample is sufficient for the risk model and dashboard.
2. **Official Synthea latest CSV sample** — `https://synthetichealth.github.io/synthea-sample-data/downloads/latest/synthea_sample_data_csv_latest.zip`
   A compact CSV sample; this project uses the pinned April 2020 sample (`synthea_sample_data_csv_apr2020.zip`, 1,171 patients) because the pipeline and tests were built against that exact extract.

### Run the app

```bash
python app.py
# open http://127.0.0.1:8000
```

The app is read-only and local. No PHI is involved: the input is the public Synthea synthetic patient sample.

### Run tests

```bash
python -m unittest discover -s tests -v
```

The six tests cover temporal leakage, future-record exclusion, tier thresholds, brief citation resolvability, snapshot cutoff invariants on built artifacts, and FHIR R4 conversion.

## How the problem maps to the system

![Cohort overview](docs/screenshots/cohort.png)

### 1. Longitudinal, leakage-safe data pipeline

- **Input tables.** `patients.csv`, `encounters.csv`, `conditions.csv`, `medications.csv`, `observations.csv`, and `procedures.csv` are read from the Synthea CSV extract.
- **Normalization.** Timestamps are parsed to UTC. Observation descriptions are mapped to canonical clinical concepts (`sbp`, `dbp`, `hba1c`, `egfr`, `ldl`, `bmi`, `glucose`, etc.) with explicit unit labels. Non-numeric or unrecognized entries are ignored for numeric trends and are flagged as missing instead of being silently coerced.
- **Snapshot definition.** For each adult patient with an encounter in the prior two years, a prospective landmark snapshot is placed **365 days before the last recorded event** (encounter, observation, condition, or medication). This guarantees a full 12-month follow-up window inside the extract for outcome ascertainment.
- **Strict temporal cutoff.** Only rows with source timestamp `<= snapshot` are used for:
  - model feature extraction;
  - active condition and medication lists;
  - care-gap rules;
  - trend charts;
  - timeline events; and
  - every evidence item referenced by the brief.
- **Outcome label.** An emergency encounter or a **non-elective acute inpatient admission** with `START` strictly after the snapshot and `<= snapshot + 365 days`. Planned surveillance, rehabilitation, gynecology/surgical admissions, and neoplasm-related inpatient admissions are excluded by encounter description/reason rules; urgent care is not counted.
- **Cohort filters.** Age ≥18 at snapshot, alive at snapshot, and at least one encounter in the previous 730 days. From 1,171 Synthea patients this yields 827 adults with two-year prior activity; the final dashboard/validation cohort is **742 snapshots** from 2018-01-27 through 2019-04-29 after excluding 85 pre-2018 snapshots. Observed 12-month unplanned acute event rate: **14.15%**.
- **Temporal validation.** Training uses **3,553 historical annual landmarks** from 2013-01-01 through 2017-01-01 (`502` events, 14.13%). The latest training outcome window ends **2018-01-01**. Test uses **742 future snapshots** from 2018-01-27 through 2019-04-29 (`105` events, 14.15%). No training outcome window overlaps the test period. `C` is selected by patient-grouped 5-fold CV inside historical training landmarks only; the final dashboard model is refit on 4,295 rows (historical landmarks + current snapshots).

The built artifacts include `data/processed/eval_cohort.csv` (742 current snapshots), `data/processed/train_history.csv` (3,553 purged training landmarks), and `data/processed/temporal_holdout.csv` (test probabilities) for audit.

### 2. Interpretable risk engine

![Model and validation](docs/screenshots/model.png)

The model is deliberately small and transparent: an L2-regularized logistic regression with 8 features (all count features are `log(1 + x)` to limit outlier pull):

| Feature | Final standardized coefficient | Clinical meaning |
|---|---:|---|
| Procedures, prior 12 months (log-scaled) | +0.279 | Procedure intensity adds burden signal. |
| Encounters, prior 24 months (log-scaled) | +0.238 | Overall care intensity / disease burden proxy. |
| Active conditions (all) | +0.048 | Total active problem-list burden. |
| Unplanned acute encounters, prior 24 months (log-scaled) | +0.049 | Prior acute utilization after removing planned admissions. |
| Ambulatory visits, prior 12 months (log-scaled) | +0.072 | Frequent planned contact can signal brittle chronic disease. |
| eGFR <60 | +0.076 | Renal impairment is a direct lab risk flag in the model. |
| LDL ≥130 mg/dL | +0.027 | Uncontrolled lipid burden is a direct lab feature. |
| Abnormal lab / vital flags (eGFR<60 + LDL≥130 + BMI≥30) | +0.025 | Aggregate lab/vital abnormality count. |

All eight retained coefficients are positive and clinically directional. Age, comorbidity count, medication burden, and worsening-trend count were tested but dropped after the purged refit produced non-directional or negligible coefficients; those signals remain in the care-gap layer. A coefficient is not a causal effect; it is the model's exact log-odds weight.

**Performance (purged temporal holdout, 742 future snapshots):**

| Metric | Value |
|---|---:|
| ROC-AUC | **0.678** |
| PR-AUC | **0.344** (event prevalence 14.15%) |
| Brier score | **0.110** |
| Log loss | **0.372** |
| High-tier threshold | **23.49%** (selected only on training OOF) |
| Test snapshots flagged High | **71 / 742 (9.6%)** |
| Sensitivity at High tier | **31.4%** |
| Specificity at High tier | **94.0%** |
| PPV at High tier | **46.5%** |
| NPV at High tier | **89.3%** |
| Top-decile case capture | **32.4%** |
| 5-fold patient-grouped CV ROC-AUC | **0.665** (3,553 training landmarks) |

**Risk tiers.** Absolute predicted probability, not a rank percentile:

- **Low:** `< 12%`
- **Medium:** `12% – <23.5%`
- **High:** `≥ 23.5%`

Cohort mix: **72 High · 251 Medium · 419 Low**. Mean predicted risk in the cohort (14.08%) tracks the observed 12-month unplanned event rate (14.15%). The High-tier cutoff is selected on training OOF for PPV ≥40% and sensitivity ≥25%, then frozen for the test period; at test it flags only 9.6% of snapshots while raising PPV from 34.6% to 46.5% (alert burden controlled).

**Explainability.** For every patient and every feature:

1. The raw value is shown in plain language (e.g. “23 ED or inpatient encounters in the prior 24 months”).
2. The contribution is the exact linear term `coefficient × standardized value` from the final model.
3. Values are sorted into positive drivers and protective factors in the UI, with evidence links for the underlying encounters/conditions/medications.
4. Missing lab values are mean-imputed only inside the model pipeline and flagged as `imputed`; the care-gap layer separately reports missing or overdue labs as a gap instead of pretending they are normal.

The model now includes direct lab/vital features — eGFR <60, LDL ≥130 mg/dL, and an abnormal lab/vital flag count (eGFR, LDL, BMI) — alongside utilization and active-condition burden. Sparse HbA1c/SBP measurements did not retain a stable positive direction in the synthetic data, so they remain in the deterministic care-gap and trend layer where they are explained with timestamps and values rather than forced into the score.

### 3. Care-gap and red-flag detection

Rules live in `pipeline/features.py:_care_gaps` and run on the locked pre-snapshot record. Each gap carries category, severity, plain-language detail, recommended action, and evidence keys.

- **Diabetes**
  - Monitoring overdue: no HbA1c within 180 days (high if none/older than 270 days).
  - HbA1c above target: latest HbA1c ≥8.0% (high if ≥9.0%).
  - Therapy gap: active diabetes without any glucose-lowering medication on the active list.
  - Rising trend: HbA1c increase ≥0.5 percentage points over the prior 12 months.
- **Hypertension**
  - Monitoring overdue: no BP reading within 180 days.
  - Above target: latest SBP ≥140 or DBP ≥90 mmHg (high if ≥160/100).
  - Therapy gap: active hypertension without an antihypertensive on the active list.
- **Lipids**
  - Hyperlipidemia without statin/ezetimibe.
  - LDL ≥160 mg/dL (high if ≥190).
- **Kidney / renal safety**
  - eGFR monitoring overdue in diabetes, hypertension, or CKD.
  - Reduced eGFR <60 mL/min/1.73m² (high if <45).
- **Respiratory**
  - Active asthma/COPD without a rescue/controller inhaler on the active list.
- **Continuity**
  - Active chronic condition with no encounter in 180 days.
- **Medication review**
  - Polypharmacy: ≥5 active unique medication descriptions (medium at ≥7, high at ≥10).
- **Trend flags**
  - Systolic BP rise ≥10 mmHg over 12 months.
  - eGFR decline ≥10 mL/min over 12 months.

On the current cohort the most frequent flags are: no recent chronic-care follow-up (103), polypharmacy review due (73), BP monitoring overdue (63), BP above target (48), no lipid-lowering therapy documented (45), reduced kidney function (39), rising systolic BP (22), and no glucose-lowering therapy documented (13).

### 4. 30-second clinical brief with verifiable citations

The brief is not free-form generation. `pipeline/briefs.py` composes short statements from the same structured facts used by the risk and gap engines:

- **Clinical snapshot** — age, sex, active chronic conditions.
- **Risk posture** — predicted 12-month probability, tier, cohort base rate, main drivers, protective context.
- **Care gaps** — top flagged gaps with detail.
- **Recent trajectory** — latest HbA1c, SBP, eGFR, LDL plus prior-year ED/inpatient utilization.
- **Suggested focus** — the actions attached to the top two gaps.

Every statement carries **evidence keys** such as `obs:178858`, `enc:341246…`, `cond:5104`, or `med:22156`. Those keys resolve to a source record object in the patient JSON:

```json
{
  "key": "obs:178858",
  "table": "observations",
  "source_file": "observations.csv",
  "source_row": 178858,
  "record_id": "row 178858",
  "timestamp": "2008-04-25T00:00:00+00:00",
  "title": "Estimated glomerular filtration rate — 12 mL/min/1.73m²",
  "value": "12 mL/min/1.73m²",
  "kind": "observation"
}
```

`filter_and_validate_brief` drops any sentence whose citations do not resolve to a real source record. The UI shows a `10/10 statements cited` badge, renders chips for citations, and opens a slide-over evidence drawer with the exact source table, CSV line, timestamp, record id, and value. Multi-record claims collapse to `+N` and open the full supporting record list.

### 5. Stretch goal — grounded LLM rewrite (gpt-4o-mini)

All **742 bundled patient briefs** in `data/processed` were rewritten by `gpt-4o-mini` and accepted by the strict validator; zero patients needed a deterministic fallback. The working key is stored only in the local gitignored `.env` (mode 600), or can be supplied through `CAREGAP_LLM_ENV_FILE`; it is not tracked by git and is not needed to run the app because the briefs are precomputed.

Regenerate after `python -m pipeline.build_dataset` (which resets briefs to deterministic):

```bash
# Project-root .env is loaded automatically
python -m pipeline.llm_enrich --data-dir data/processed --workers 6

# Or point at another project's env file
CAREGAP_LLM_ENV_FILE=/path/to/project/.env \
  python -m pipeline.llm_enrich --data-dir data/processed --workers 6
```

The env file (project `.env` or `CAREGAP_LLM_ENV_FILE`) is read for `CAREGAP_LLM_API_KEY`, `OPENAI_API_KEY`, or `CASESENTRY_LLM_API_KEY`; `CAREGAP_LLM_BASE_URL` can point at any OpenAI-compatible endpoint (including local Ollama/vLLM). You can also export the key directly. `python -m pipeline.build_dataset --use-llm` remains available for sequential rewrites during small builds.

How hallucination and drift are controlled:

1. The deterministic composer builds the citation-complete brief first.
2. The LLM receives each grounded fact individually (`F1…Fn`) — no raw records, no full-document prompt, no free rewriting across facts.
3. It must return one rewrite per fact ID. `pipeline/llm_brief.py` validates every rewrite against its source fact:
   - every numeric value is preserved exactly — no added or dropped numbers;
   - every time window is preserved exactly — `prior 24 months` cannot become `prior 12 months`;
   - negation is preserved — `no`, `not`, `without` cannot flip;
   - every fact is rewritten exactly once, with no unknown/duplicate fact IDs.
4. Validation failures trigger up to two corrective retries with the validator's error. If still invalid, the patient keeps the deterministic brief.
5. Accepted rewrites inherit the original fact's full source-record citation list, so the UI still shows `N/N statements cited` and every chip resolves to source rows.

Run stats for the bundled build: **742/742 accepted** (727 in the clean pass + 15 retried after transient DNS/connection/timeout errors), **0 final failures**, 458,749 input tokens and 186,066 output tokens across all briefs on `gpt-4o-mini` (~$0.18 at published rates), max brief length 202 words.

### 6. Stretch goal — direct FHIR R4 ingestion

```bash
python -m pipeline.fhir_ingest examples/fhir_bundle_sample.json --out-dir examples/fhir_csv
# Wrote examples/fhir_csv: patients=1, encounters=2, conditions=2, medications=2, observations=5, procedures=1
```

The converter normalizes:

- `Patient` → `patients.csv`
- `Encounter` → `encounters.csv`, mapping `EMER/IMP/AMB/WELL/OUT/URG` act codes to Synthea encounter classes
- `Condition` → `conditions.csv` (onset/abatement dates)
- `Observation` → `observations.csv`, including `valueQuantity`, `valueString`, `valueBoolean`, `valueInteger`, `valueCodeableConcept`, and blood-pressure **component** panels
- `MedicationRequest` / `MedicationStatement` / `MedicationAdministration` → `medications.csv`
- `Procedure` → `procedures.csv`

The output uses the same six headers as the Synthea sample extract, so a directory of FHIR bundles can be passed to:

```bash
python -m pipeline.build_dataset --raw-dir examples/fhir_csv --out-dir data/fhir_processed
```

with a sufficiently large cohort (the demo bundle is one patient and is intentionally used to test schema compatibility).

## Using the dashboard

![Patient inspector](docs/screenshots/patient.png)

1. **Roster sidebar** — search by patient or condition, filter by risk tier, see cohort counts. Press `⌘K` or use **Jump to patient** to open the command palette for patients, views, and actions.
2. **Patient header** — age/sex/location, active chronic-condition pills, predicted risk ring, tier, and the exact snapshot/horizon dates. A lock line makes clear that all facts shown are after the cutoff.
3. **30-second brief** — the first thing a clinician reads. Click any citation chip to open its source record. Copy brief copies a plain-text version.
4. **Why this score / What needs attention** — exact log-odds driver bars and protective factors beside deterministic gap cards with actions and evidence.
5. **Trends over time** — one large evidence-linked chart for the primary trend (SBP/HbA1c/eGFR/LDL, falling back to BMI/glucose/creatinine when missing) plus a quiet `Measurements` list that switches the chart. Reference/goal lines are dashed; every point opens its source observation.
6. **Active problems & medications** — clickable active lists; **Snapshot utilization** summarizes prior ED, inpatient, encounters, and last-visit recency.
7. **Encounter timeline** — chronological, newest first, with class badges and filters for All / Unscheduled-acute / Routine. Each row opens the source encounter.
8. **Cohort view** — tier mix, common gaps, 20-bin predicted-risk histogram with current tier thresholds (12% and 23.5%), high-risk queue; click a row to open that patient.
9. **Model & validation** — temporal holdout metrics, calibration table, threshold performance, coefficient card, zero-leakage contract, limitations, and end-to-end architecture.

![Evidence drawer](docs/screenshots/evidence.png)

The layout was verified in Chromium at 1440×1000 and 390×844 (mobile) with no console or page errors.

![Command palette](docs/screenshots/command_palette.png)

## Pitch deck

- [PowerPoint deck](docs/CareGap_Radar_Pitch_Deck.pptx)
- [PDF export](docs/CareGap_Radar_Pitch_Deck.pdf)

The 9-slide deck covers the clinical problem, product walkthrough, temporal architecture, validation metrics, explainability and LLM boundary, clinician path, data contract/stretch goals, and limitations/next proof.

## Design workflow: unslop + impeccable

The interface was redesigned with two workflows: **unslop** by Damir Sokolovsky (CC BY 4.0, https://github.com/heydamir/unslop) and the **impeccable** design skill. The direction and tokens are recorded in `DESIGN.md`, `PRODUCT.md`, and `.impeccable/design.json`.

The follow-up research pass checked Canva healthcare/startup pitch-deck collections, 21st.dev community dashboard components, React Bits interactions, and Mobbin’s public catalogue. Adopted patterns: a `⌘K` command palette, a true cohort risk-distribution histogram, restrained CountUp/ring-draw feedback, and a data-rich validation slide. Rejected: liquid glass, glow, gradient, tilt and spotlight effects. Full notes are in [docs/DESIGN_RESEARCH.md](docs/DESIGN_RESEARCH.md).

**Audit before the pass.** Uppercase tracked labels above every card heading; green-tinted gradient sidebar with radial washes and a noise overlay; gradient bars and a gradient brief rule; 3px colored left borders on gap cards; four equal small-multiple trend charts; 50px display headings on app surfaces; count pills; slogan copy (`The ward, at a glance`, `Transparent by construction`, `Before you walk in`); monochrome icons in inconsistent sizes.

**Direction.**

- **Product:** a pre-visit risk brief for primary-care clinicians managing chronic disease under time pressure.
- **Character:** calm, exact, quietly editorial.
- **World:** paper chart and ink on a clinic desk in daylight.
- **Moments:** the risk ring and one primary longitudinal trend chart; everything else stays quiet.
- **Signature:** numbered evidence ticks on every clinical claim that open the exact source CSV row, timestamp, and value.

**Passes applied.**

1. **Spacing** — moved the shell to a 4px rhythm: 288px neutral sidebar, 32px page gutters, 24px card padding, 16px gaps between panels, 12px inside compact rows.
2. **Color** — removed hue gradients, color washes, noise, blur, and gradient bars. One warm neutral ramp (`#f7f4ee` page, `#fdfbf7` card, `#1f1b16` ink) with a single deep sage accent and semantic risk colors only.
3. **Icons** — flat one-color radar mark, no emoji, primary UI icons aligned at 16px in one column.
4. **Copy** — removed slogan headings and trailing periods on short labels; sentence-case labels throughout; page titles are plain (`Cohort overview`, `Model & validation`); count pills became quiet meta text.
5. **Type** — weights capped at 500 (no 600/700 headings), sentence-case small labels with zero tracking, serif reserved for display and clinical brief prose, tabular numerals for data.
6. **Layout** — sidebar narrowed to 288px, product page headings brought to a 32–38px scale, and the four equal trend charts replaced by one large evidence-linked chart plus a compact `Measurements` list that switches the chart.
7. **Details** — removed colored side-bar callouts; severity is a small dot in a quiet meta line; cards use 16px radius with hairline borders and a single tiny shadow; chart uses muted mono axes, one accent line, dashed goal line, and source-linked points.
8. **Visuals** — no generated hero imagery: per unslop's dashboards guidance, the moments come from the product itself (the risk ring and the main trend chart). No filler visuals.
9. **Motion** — removed the repeated page entrance and hover transforms; only state transitions remain (hover/focus/drawer), one easing curve, 120–240ms.

**Impeccable / craft floor.** No `PRODUCT.md`/`DESIGN.md` existed at the start of the pass, so they were authored from the settled direction. The DSH edition ships no engine detector; detection was a manual grep pass over the changed UI for craft-floor bans (gradient text, blur/glass, colored left borders, uppercase tracked labels, `transition: all`, hover scale, loops, missing focus states). Render checks were done in Chromium at 1440×1000 and 390×844; no console or page errors. The unslop story-video step was not generated because it was not requested.

## Repository layout

```text
.
├── app.py                          Flask app + JSON API + static file serving
├── requirements.txt
├── static/
│   ├── index.html
│   ├── styles.css                  Warm paper / ink design system
│   └── app.js                      Vanilla JS views, SVG charts, evidence drawer
├── pipeline/
│   ├── data_io.py                  Synthea CSV readers + row bookkeeping
│   ├── domain.py                   Clinical vocabularies, thresholds, tier cuts
│   ├── features.py                 Canonical observations, snapshot features, care-gap rules
│   ├── modeling.py                 L2 logistic pipeline, temporal validation, exact attributions
│   ├── briefs.py                   Deterministic grounded composer + citation validator
│   ├── llm_brief.py                Optional OpenAI-compatible LLM rewrite + strict fallback
│   ├── llm_enrich.py               Concurrent, resumable grounded LLM batch enrichment
│   ├── fhir_ingest.py              FHIR R4 Bundle → Synthea-compatible CSV
│   └── build_dataset.py            End-to-end build CLI
├── tests/
│   └── test_caregap.py             unittest suite (leakage, brief, FHIR)
├── examples/
│   ├── fhir_bundle_sample.json     R4 sample with BP component panel
│   └── fhir_csv/                   Generated sample output
├── docs/
│   ├── ABSTRACT.md                 Abstract-phase write-up in the requested five sections
│   ├── DESIGN_RESEARCH.md          Canva / 21st.dev / React Bits / Mobbin pass notes
│   ├── CareGap_Radar_Pitch_Deck.pptx  9-slide submission deck
│   ├── CareGap_Radar_Pitch_Deck.pdf   Deck PDF export
│   └── screenshots/
├── data/
│   ├── raw/csv/                    Synthea sample extract (download in setup)
│   └── processed/                  Generated cohort, patient JSON, metrics, audit CSV
├── PRODUCT.md                      Product context
├── DESIGN.md                       Direction, palette, type, components, credits
└── .impeccable/design.json         Machine-readable design tokens
```

## Judging-criteria mapping

| Criterion | Weight | Where it is addressed |
|---|---:|---|
| Clinical & analytical rigor | 30% | Purged temporal validation (3,553 historical landmarks with windows ending ≤2018-01-01; 742 future snapshots ≥2018-01-27; no outcome-window overlap); strict ≥ snapshot feature cutoff; emergency/non-elective acute inpatient outcome excluding planned admissions; lab/vital features in the model; deterministic chronic-care gap rules; calibration table and Brier score; audit CSVs. |
| Explainability & trust | 30% | Exact linear per-feature contributions (not black-box approximations); positive vs protective drivers with plain-language strings and evidence links; absolute risk tiers; missingness flags; evidence drawer resolves to CSV line; deterministic fallback and strict validation for LLM brief; model card with limitations. |
| Usability & UX design | 20% | Scannable clinician-first hierarchy: brief first, then reasoning/gaps, trends, active lists, timeline; warm paper / deep forest editorial visual language; accessible contrast, focus states, keyboard-friendly controls, mobile responsive layout; evidence drill-down without leaving the patient. |
| Stretch goals | 20% | Optional LLM rewrite over structured EHR facts with closed evidence table and citation validator; direct FHIR R4 ingestion including BP component observations; both have executable sample paths. |

## Assumptions and limitations

- **Synthetic data.** Synthea approximates disease progression and care patterns; coefficients and event rates are not clinical truth. The sample also contains repeated/duplicated-like encounters for a few old patients, which is why count features are log-scaled and strict temporal validation is reported rather than a single optimistic random-split number.
- **Rolling-origin, not patient-disjoint.** Historical training landmarks and future test snapshots can come from the same patients, but their outcome windows never overlap. Patient-disjoint external validation remains future work. A deployed system would use a real-time cutoff and prospective monitoring.
- **Planned-admission rule is transparent, not perfect.** The outcome uses encounter class plus description/reason rules to exclude planned surveillance, rehabilitation, gynecology/surgical, and neoplasm-related admissions; residual coding misclassification is possible.
- **No causal claims.** Driver bars explain model output, not what happens if a clinician changes therapy.
- **Missingness is informative.** Lab values are sparse in Synthea; missing labs are mean-imputed only for the risk model and are never treated as normal by the care-gap layer.
- **Age and sex** are displayed for clinicians and adult eligibility is age ≥18, but neither is retained as a final model feature: under the purged refit they did not keep a positive, stable direction. Age was dropped from the final feature set.
- **Care-gap rules are deliberately conservative and transparent.** Some flags (e.g. therapy omission) depend on the active medication list and should prompt chart review rather than dictate treatment.
- **LLM grounding is strict, not a clinical trial.** Bundled briefs are `gpt-4o-mini` rewrites validated one fact at a time for exact numbers, time windows, negation, and source citations. If no key is configured, `build_dataset` creates deterministic briefs and `llm_enrich` can be rerun to restore LLM rewrites.
- **Alert burden is handled explicitly.** The High-tier cutoff is selected on patient-grouped OOF for PPV ≥40% and sensitivity ≥25%; test flagging is 9.6% with 46.5% PPV. Thresholds and operating points are stored in `metrics.json` and shown in the UI.
- **Not for clinical use.** This is a hackathon decision-support prototype built on synthetic data, not a validated medical device.

## Data attribution

Synthea synthetic patient generator and sample CSV extract:
`synthetichealth/synthea-sample-data` (sample CSV April 2020).
The project contains no real patient data.

Design workflow attribution: unslop by Damir Sokolovsky ([@heydamir](https://x.com/heydamir)), CC BY 4.0, https://github.com/heydamir/unslop; and the impeccable design skill workflow.
