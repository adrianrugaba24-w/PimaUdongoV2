# Ugandan transfer: blocked state, evidence, and workaround brief

Written for a second pair of eyes. The point of this file is not a recommendation: it is a
complete, checkable statement of *why the 2025 Ugandan farmer samples cannot be given a carbon
figure today*, the five separate reasons, and the candidate routes out — each with the test that
would settle whether it works. Decide on that evidence, not on the framing.

Every figure below is copied from a file on disk or from a command whose output is reproduced in
section 11. Nothing is quoted from an older report. Where a number comes from a diagnostic script
rather than a bundle, the script is named.

Spelling and wording follow the project conventions: the target is called *total carbon* when it
means AfSIS total carbon, *soil carbon* on farmer screens, never "SOC" for a derived value; no
unqualified "accurate", "reliable", "precise" or "validated"; no "soil health"; no agronomic advice.

---

## 1. The blocked question

> Given a 2025 Ugandan farmer sample with pH, clay, sand, silt and organic matter — and no EC —
> can this project report a soil-carbon estimate for that sample?

Today: **no**. Four gaps (G1–G4) each block on their own, and a fifth (G5) stops any experiment from
being re-run until it is repaired. The dataset itself is one prepared, documented table, so this is
not a data-collection delay: it is a transfer problem the project has not yet answered.

| # | Gap | One-line evidence | Blocks a prediction? |
| --- | --- | --- | --- |
| G1 | EC is absent at source | `EC` is 0/258 populated; the shipped model needs all five inputs | Yes — hard 422 |
| G2 | The soils are unlike the training soils | clay 51.2% of rows above the AfSIS 95th percentile; training median clay 4.1%, these 23.5% | Yes — gate refuses |
| G3 | The target scale is assumed, not measured | carbon is `OM / 1.7241` at source; AfSIS total carbon is a different determination | Yes — the number's meaning |
| G4 | The chemistry is filled down, not per-field | 79 distinct vectors over 258 rows; 214 rows sit in a repeated block | Yes — any score or distribution from it |
| G5 | The AfSIS root on disk no longer matches its bundle | first header cell rewritten to `u`; `load_raw` raises | No, but it blocks every re-run |

G1 and G2 are the ones that people reach for a model fix to solve. Section 8.3 gives the measured
reason that fix does not exist on its own.

---

## 2. G1 — the input that is missing

`data/uganda_2025/Wet_Chemistry/FARMERS2025/Wet_Chemistry_FARMERS2025.csv`: 258 rows, 10 columns,
`EC` present as a column and empty in every row. The manifest records this as a source property, not
an accident:

> `absent_at_source.EC`: "the workbook has no electrical conductivity column; EC is written empty so
> the table keeps the project's five inputs"

The shipped bundle `export_afsis_real` was fitted on
`['pH_H2O', 'EC', 'Clay percent', 'Sand percent', 'Silt percent']` (926 rows, model
`sha256:57ae8583074e476a`, dataset `afsis-2f-ddd215cc66b5`). Its input validation requires every
feature, so a Ugandan row is rejected before any model call:

```
POST /api/predict {"pH_H2O":5.05,"Clay percent":26.0,"Sand percent":60.0,"Silt percent":14.0}
-> 422 {"error":"missing_features","features":["EC"],"message":"Missing required input(s): ['EC'].
        The model cannot predict from a partial feature vector."}
```

Supplying a value to get past that check is not an option the project can take quietly:
`measured EC ablation and imputation-infeasibility evidence` records that imputing EC from
pH + texture gave a blocked R² of −0.060 and compressed measured 0.007–4.830 dS/m into 0.028–1.028,
with the most saline sample filled as 0.11. Filling the column would make every downstream number
about the fill, not about the soil.

---

## 3. G2 — the soils are unlike the training soils

The gate in `reliability.py` refuses a sample when any input lies outside the 5th–95th percentile of
the training values. Applied in bulk to the 258 Ugandan rows (`_smoke/_gate_diag.py`):

| Input | Ugandan observed | Training p5–p95 | Outside (%) | below / above |
| --- | --- | --- | --- | --- |
| pH_H2O | 4.11 – 6.90 (median 5.80) | 4.76 – 8.26 | 11 (4.3%) | 11 / 0 |
| Clay percent | 4.0 – 45.0 (median 23.50) | 0.15 – 22.80 | **132 (51.2%)** | 0 / 132 |
| Sand percent | 46 – 94 (median 62.00) | 45.03 – 97.60 | 0 (0.0%) | 0 / 0 |
| Silt percent | 2 – 23 (median 8.00) | 1.05 – 21.54 | 3 (1.2%) | 0 / 3 |

**121 of 258 rows (46.9%) sit inside all four ranges; 137 are refused.** Clay alone accounts for 132.

Three things about this matter more than the count:

1. **It is a policy band, not an extrapolation.** Every Ugandan texture value is inside the training
   *min–max* (clay 0–86.25, sand 2–89.4, silt 8.0–25.9). The refusal comes from where the mass of
   AfSIS soils lies, not from a value the model never saw. Whether the middle-90% band is the right
   refusal rule for placement is an open design question (section 10, Q1) — it must not be answered
   by quietly switching to min–max.
2. **The populations differ in central tendency, not just in the tail.** Training median clay 4.135%
   with sand median 88.9% — a sandy archive. These farmer fields: clay median 23.5%, sand 62%. This
   is a different soil population, and the model's texture signal was learned on the other one.
3. **Inside AfSIS, the clayey minority carries no skill.** Fixed-parameter random forest, log target,
   5-fold GroupKFold on the experiment's own spatial blocks (10 blocks, seed 20261104),
   `_smoke/_subset_diag.py`:

| Subset | n | R² | RMSE | bias |
| --- | --- | --- | --- | --- |
| all rows | 926 | +0.077 | 1.345 | −0.093 |
| clay ≤ 22.8 (inside p95) | 879 | +0.077 | 1.368 | −0.088 |
| clay > 22.8 (above p95) | 47 | **+0.004** | 0.808 | −0.175 |
| clay 4–45 (the Ugandan range) | 462 | +0.037 | 1.102 | −0.080 |
| country == Uganda | 32 | **−1.062** | 1.765 | **−0.907** |

(The bundle's tuned pipeline reports R² 0.086 / RMSE 1.339 overall; the diagnostic's 0.077 / 1.345 on
the same folds is the same result without the nested grid search. Use the bundle's numbers when
quoting the project's headline, and this table only for the subset contrast.)

The last row is the one to read twice. AfSIS already contains **32 Ugandan rows with measured EC,
texture and total carbon**, and under this validation design they are predicted *worse than their own
mean*, with a bias of −0.9 percentage points. So a Ugandan sample is not merely outside a percentile
band: at the population level the model under-predicts Ugandan soils, and EC is present when it does.
Dropping EC makes it worse: R² −2.865, bias −2.040.

Those 32 rows are also sandier than the farmer fields (clay mean 6.4%, sand mean 82.8%), so they are
not a stand-in population for these samples either.

---

## 4. G3 — the target's meaning is assumed

The workbook measures organic matter. The pipeline needs carbon, so the manifest derives it:

> `Total carbon = OM percent / 1.7241`, `measured: false`, limitation: "the two scales are assumed
> equal here, not proved equal"

Consequences an examining agent must keep in view:

- The derived column is an **estimate of organic carbon**; AfSIS total carbon includes any inorganic
  fraction. The manifest's only support is that carbonate is unlikely below about pH 6.5 — and 10 of
  the 258 rows are above that line (`quality.ph`), so the assumption is not even cleanly satisfied.
- The two determinations are not known to be on the same scale. AfSIS's 32 Ugandan rows average
  3.03% total carbon; these samples average 1.11% derived carbon (median 1.03%). Some of that gap is
  soil, some is method, and nothing on disk separates the two.
- Any report that prints a Ugandan carbon figure inherits this conversion. The project's own rule is
  to target `OM percent` for Ugandan work and to report carbon afterwards in prose, never as measured.

---

## 5. G4 — the chemistry is filled down

From the manifest's `quality.repeated_records`, confirmed by `_smoke/_gate_diag.py`:

- 258 rows, **79 distinct chemistry vectors**. 214 rows sit in a block of two or more identical rows;
  the largest block is 23; 44 patterns appear once.
- 70 of the 79 patterns also have a constant pH across the block, so the repetition is not "same
  texture, different reaction" — it is a filled-down table.
- Effect: the *effective* number of independent chemistry measurements is at most 79. Any tercile,
  percentile or CV score computed row-wise is a statement about 79 values repeated 258 times.

The guard already exists in the data (`record_pattern`), and the manifest names the run flag
(`--site-col record_pattern`) that keeps identical rows in one fold. It is not a fatal defect — but
it is why "position within the 258 samples" (section 8.2) must be computed on distinct patterns, not
rows, or it will report a distribution that is mostly one table.

---

## 6. G5 — the AfSIS root no longer matches its bundle (prerequisite repair)

`data/afsis_real/Wet_Chemistry/COALESCED/Wet_Chemistry_COALESCED.csv` now begins:

```
u,pH_H2O,EC,Clay percent,Sand percent,Silt percent,Total carbon,lab_sources
```

The first header cell is `u` instead of `SSN`. Consequence: `afsis_data.load_raw("data/afsis_real")`
raises `ValueError: Merged tables have no SSN column to join on.`, so any re-run of
`afsis_experiment.py --root data/afsis_real` fails at load. `export_afsis_real` still serves, because
it carries its own model and results — but the dataset it names cannot be rebuilt from the root.

Facts, all checked:

- The damage is committed, in `16cf650 "Feature engineering"` (2026-11-13); the working tree is clean.
- The bundled `results.json` records the input hash `4706aaa09e59…`; the file on disk is
  `05315cdadad1…`. **No prepared copy on disk matches the recorded hash**: `_smoke/afsis_real_fixed`
  is `8a3f48ff5e60…`. Whether re-running `prepare_afsis_real.py` from `afsis/` reproduces
  `4706aaa09e59` has not been tested.
- `_smoke/afsis_real_fixed` is otherwise identical: renaming its first column to `SSN` makes the two
  frames compare equal (`DataFrame.equals` → True, 1907 rows). So the values are intact; only the
  header is damaged, and the recorded hash is a third variant of the file.

This does not invalidate the published bundle; it does mean the bundle's provenance claim
(`afsis-2f-ddd215cc66b5`) is currently unverifiable from the repository. Repair is a prerequisite for
any workaround that retrains, and it is a two-line fix plus a decision about re-recording hashes.

The test suite does not catch it: `python -m pytest -q` reports **554 passed in 562 s** on this tree,
because no test reads `data/afsis_real` — the suite exercises the synthetic root, the Ugandan root and
the exported bundles. A green suite is therefore not evidence that the pipeline can be re-run.

---

## 7. What the tool does today, exactly

Probe against `MODEL_DIR=export_afsis_real`, one real first row of the Ugandan table
(pH 5.05, clay 26.0, sand 60, silt 14), EC supplied as the training median only to reach the gate:

```
prediction 1.277  interval [-0.830, 3.384]  (nominal 0.90, calibrated width 4.21)
band.confidence "Low", band null, rules ["R2_outside_training_range"],
message "Clay percent is outside the range this model was trained on…",
advice_withheld true
```

Two of the tool's own rules would withhold placement even if EC were measured: R2 while clay is
outside the band, and R4 afterwards, because a 4.21-wide interval is about 5.3 band-widths across an
inner band of 0.789 (cuts 0.6508 / 1.4393 in `bands.json`). **The interval is wider than the whole
question**: with a median total carbon of 0.93%, an interval from −0.83 to 3.38 does not distinguish
a poor soil from a rich one. Any workaround has to beat this, not just get past the 422.

---

## 8. Candidate workarounds

Ranked by cost. For each: what it produces, what it needs, what it cannot claim, and the test that
settles it. None of these has been implemented; none is endorsed here.

### 8.1 Report the laboratory number, drop the model for Uganda

- **Produces:** per-sample OM percent (measured) and its derived carbon, printed as a measurement
  with the conversion named. No model, no band, no interval.
- **Needs:** nothing. The number already exists per sample.
- **Cannot claim:** that the tool added anything. It is a data-reporting route, not a prediction.
- **Settles:** nothing to test statistically; the question is whether a report with no prediction is
  acceptable for this phase. If yes, this is the only route available this week.

### 8.2 Campaign reference: place the sample in the 258-sample distribution

- **Produces:** "this soil sits in the lower/middle/upper third of the 258 soils sampled on this
  campaign" — the same *kind* of statement `reliability.py` already makes, with the reference
  population changed from AfSIS to the campaign, and no model inputs required (so G1 and G2 vanish).
- **Needs:** a reference artefact computed on **distinct `record_pattern`s** (79, not 258) from
  `OM percent`, with its own name and provenance — for example `campaign_bands.json`, carrying the
  pattern count, the target name, and the fact that the cuts are of this campaign only.
- **Cannot claim:** anything about soil carbon in absolute terms, anything cross-campaign, anything
  about a sample not in this set's method, and nothing about G3 (still OM, not carbon).
- **Invariant risk:** `metrics_view._stale()` compares only `derived_from.model_version`. A campaign
  artefact pushed through `bands.json` with the current model version would pass that check while
  describing a different population — the one way this route becomes dishonest. It must not enter
  `bands.json`; if it is a new key, `farmer_view`'s banned-term guard also needs a wording that does
  not say "percentile" or "tercile".
- **Settles:** split-half stability of the terciles over the 79 patterns (do the cuts move by more
  than the band width?); and whether the same farmer sample measured twice lands in one band.

### 8.3 Measure EC and keep the model

- **Produces:** the fifth input. `SENSORS.md` already carries the requirement: conductivity cell,
  temperature-compensated to 25 °C, ceiling 0.134 dS/m.
- **Evidence it is not sufficient on its own:** section 3, last two rows. AfSIS's Ugandan rows have
  measured EC and still score R² −1.062 with a −0.907 bias; the clayey AfSIS rows score +0.004. EC
  fixes G1 and nothing else. **Do not sell this as the workaround.**
- **Cannot claim:** anything about clay-rich soils until G2 is addressed.
- **Settles:** after measuring EC on a subset, the gate still refuses 132/258 on clay — so the
  measurement does not change the refusal count. That is the test, and it is cheap to run.

### 8.4 Recalibrate on the 32 AfSIS Ugandan rows

- **Produces:** a bias or slope–intercept correction fitted on the only Ugandan rows with all five
  inputs and a measured target — cheap, no new data.
- **Needs:** 32 rows × a correction; the 32 rows are the whole population, spread over 16 clusters.
- **Cannot claim:** domain coverage. Those rows are sandy (clay mean 6.4%) where the farmer fields are
  not (clay median 23.5%), and their target mean is 3.03% against 1.11% here — a correction fitted
  across that joint shift is being asked to fix population *and* method at once.
- **Settles:** leave-one-cluster-out within the 32. If the corrected error is not better than the
  field mean on held-out clusters, the route is dead — and that is a 30-line experiment.

### 8.5 Add Ugandan laboratory pairs (the only route to a per-sample number)

- **Produces:** a training set that contains these soils. Two sub-questions must be separated:
  a *method bridge* (paired OM-by-this-laboratory and total-carbon-by-combustion on the same samples,
  to replace the 1.7241 assumption with a measured relation) and a *soil bridge* (enough clay-rich
  Ugandan samples with EC and texture to give the learner the population it is missing).
- **Needs:** laboratory work; the count is a design question, not a guess — the number of clusters,
  not the number of rows, is what the spatial design charges for.
- **Cannot claim:** anything before the pairs exist. It is the only route that produces a defensible
  per-sample carbon figure with an interval, and it is the project's Phase 4 by another name.
- **Settles:** the same blocked-CV design as AfSIS, with `record_pattern` and cluster grouping, and
  the field-mean baseline as the bar. If it does not beat the mean, report that.

### 8.6 Rejected: widen the gate from p5–p95 to min–max

It would admit all 258 rows on texture (0 outside min–max) and would look like a one-line fix. It is
rejected as a *substitute* for G2 because the clayey AfSIS rows — the very rows that would enter —
carry R² +0.004. Turning a refusal into a number whose reference population has no skill is worse
than the refusal. If the band rule changes at all, it should change on its own argument (section 10,
Q1), not to admit this dataset.

### 8.7 Rejected: impute EC

Already measured and already infeasible: blocked R² −0.060 for the auxiliary model, order inversion
in the filled column, and a widened optimism gap. See `Measured EC ablation and imputation-infeasibility
evidence` and `_smoke/_impute_ec.py`. No new analysis needed.

---

## 9. Invariants any workaround must keep

1. **No fabricated input.** A missing EC is reported as missing; a filled EC is a modelled quantity
   and cannot be presented as a reading.
2. **Bands are never tuned to make a result reachable.** Cuts are percentiles of a stated population
   and are labelled as position, not grade.
3. **The interval travels with the number**, together with its achieved coverage under spatial CV. A
   workaround that prints a point estimate without its width is a regression.
4. **A refusal stays a refusal.** `advice_withheld` is not a flag to be cleared by a friendlier
   message; the farmer-view wording for R1–R6 is guarded and tested.
5. **No agronomic advice.** `recommendation.py` ranks measurement steps and reads the gate's rules,
   never the band, and that is tested.
6. **Provenance is hash-checked.** `soil_api` refuses to start when `results.json` and `model_meta.json`
   disagree; any new artefact added to a bundle must not weaken that, and an artefact describing a
   different population must not borrow the bundle's `model_version` to pass `_stale()`.
7. **A bundle from a root without attribution support must not be cited** — the Ugandan manifest says
   so explicitly, because the experiment labels any unmarked root `afsis_real`.
8. **Tests are not weakened to make a workaround pass.** If a change requires editing a test that
   encodes one of the rules above, the change is the thing that is wrong.

---

## 10. Open questions put to the examining agents

| # | Question | How to answer it |
| --- | --- | --- |
| Q1 | Is the p5–p95 gate the right *refusal* rule, or should refusal be min–max and the percentile band only govern placement confidence? | Run the gate both ways on the 258 rows (counts in section 3) and on AfSIS's own clayey rows; the second rule needs a reason why R² +0.004 rows deserve a number. |
| Q2 | Which route is admissible for this phase: 8.1 (measurement only), 8.2 (campaign reference) or 8.5 (lab pairs)? | A phase decision; 8.2 is the only one that produces a placement statement this month, 8.5 the only one that produces a per-sample carbon figure. |
| Q3 | For 8.2, is `OM percent` or derived carbon the reference unit, and are the cuts over 79 patterns or 258 rows? | The answer changes the cuts (1.50/2.04 over rows against 1.51/2.10 over patterns) — small now, but the principle must be stated before the number is published. |
| Q4 | For 8.4, does a bias correction fitted on 32 sandy Ugandan rows transfer to clay-rich fields? | Leave-one-cluster-out within the 32; report against the field-mean baseline. |
| Q5 | Should the canonical AfSIS root be repaired in place (rename the header, re-record hashes) or regenerated from `afsis/` with `prepare_afsis_real.py`? | Regenerating is cleaner only if it reproduces the recorded hash `4706aaa09e59`; test it into a scratch directory first. |
| Q6 | Does the repeated-block defect allow any row-wise statistic to be published from this table? | No statistic computed on 258 rows where 214 repeat should be published without saying, in the same sentence, that it rests on 79 distinct measurements. |

---

## 11. Reproduction

```powershell
python _smoke/_gate_diag.py       # section 3 table, section 5 counts, EC null count
python _smoke/_subset_diag.py     # section 3 subset table (uses _smoke/afsis_real_fixed)
$env:MODEL_DIR="export_afsis_real"
python -c "import soil_api; ..."  # the two probes in sections 2 and 7
```

`_smoke/_gate_diag.py` and `_smoke/_subset_diag.py` were written for this brief. They read only
files on disk, fit nothing that is exported, and write nothing; treat them as scratch, not as
artefacts of record. `_smoke/_ec_diag.py` and `_smoke/_impute_ec.py` are the earlier EC diagnostics.

Files that carry the claims:

| Claim | Source of truth |
| --- | --- |
| Five inputs, 926 rows, model/target/dataset | `export_afsis_real/model_meta.json`, `results.json` |
| Training percentiles, medians, ranges | `export_afsis_real/results.json` → `feature_ranges` |
| Band cuts and their meaning | `export_afsis_real/bands.json` |
| Instrument ceilings and the EC requirement | `SENSORS.md` (generated by `sensor_plan.py`) |
| Ugandan counts, defects, attribution warning, run flags | `data/uganda_2025/COALESCE_MANIFEST.json` |
| Refusal rules, message text | `reliability.py` |
| Withholding, banned terms, farmer wording | `farmer_view.py`, `tests/test_farmer_view.py` |
| Measurement-advice-only ordering | `recommendation.py` |
| EC ablation and imputation result | `_smoke/afsis_noec/`, `_smoke/afsis_ec_imputed/`, `_smoke/_impute_ec.py` |
| Recorded input hashes vs disk | `export_afsis_real/results.json` → `data.files` |

---

## 12. What this brief does not establish

- It does not claim the published bundle is wrong. It says its provenance cannot be re-verified
  from the repository as it stands (G5).
- It does not claim these 258 fields are unmeasurable, or that the project should abandon them.
- It does not propose a replacement model, and no candidate in section 8 has been fitted.
- It does not claim the p5–p95 rule is wrong. It records that the rule is a policy choice, that the
  Ugandan values sit inside the observed training range, and that the population shift is real.
- The subset numbers in section 3 come from a fixed-parameter diagnostic, not from the tuned
  pipeline in `export_afsis_real`; they are consistent with it (0.077 against 0.086 overall) and are
  offered only for the subset contrast, never as the project's headline.
