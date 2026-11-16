# What changed

The repository now has two surfaces. The **hardware surface** is the product: a
node posts six values, a gate decides whether they can be interpreted, and the two
roles receive different answers. The **laboratory surface** is the earlier study:
kept, hash-recorded, labelled as earlier, and imported by nothing on the hardware
path.

Nothing was deleted. No existing result file was rewritten. No test was removed.

## Summary of the change

| area | before | after |
| --- | --- | --- |
| what the service predicts from | five laboratory fields per sample | four probe readings per node payload |
| where the model comes from | AfSIS wet chemistry, carbon as the target | LSACROFT weekly sensor readings, next-week moisture as the target |
| who may call what | no roles | farmer, researcher and node keys, checked on the server |
| what a farmer receives | numbers with units, a carbon figure, advice | no units, no technical terms, no carbon, no products, no doses |
| what a refusal looks like | a 422 for impossible input | three gate outcomes: `refused`, `out_of_range`, `band_named` |
| where new readings go | nowhere (a sample was submitted, not stored) | append-only SQLite store, marked simulated or field |
| where the AfSIS code lives | repository root | `legacy/`, with a hash ledger |

## New files

**Canonical schema and datasets**

- `hw_schema.py` — the node payload `{node_id, ts, ph, ec_dsm, moisture_pct,
  temp_c}`; physical vs plausible bounds per field with a written basis for each;
  `check_payload` returning a clean record plus problem codes
  (`missing:`, `bad:`, `impossible:`).
- `datasets/registry.py`, `datasets/config.json`, `datasets/__init__.py` — which
  dataset is in use is a config change, not a code change (`PIMA_DATASET`).
- `datasets/lsacroft/adapter.py` — maps the published workbook onto the canonical
  schema plus `{plot_id, site_id, time}`; records every dropped column and why;
  repairs two malformed crop labels by name; builds consecutive-week pairs.
- `datasets/lsacroft/data/2_Soil_Data.csv` — the soil sheet, 2,713 rows, with its
  sha256 recorded in `export_hw/results.json`.

**Training**

- `hw_train.py` — grouped folds on `(Plot_ID, crop)`, a forward-in-time ordered
  split, nested tuning, two baselines, split-conformal intervals on held-out
  calibration groups, a label-shuffle control, a learning curve, a duplicate and
  leakage audit, and a verdict rule that requires beating the stronger baseline
  **and** a positive R². Writes `export_hw/`.

**Serving**

- `roles.py` — farmer, researcher and node; token from header, cookie or query;
  401 for no key, 403 for the wrong role; demo defaults printable and replaceable
  from the environment.
- `hw_gate.py` — the three outcomes and nothing else, with precedence
  `refused > out_of_range > band_named`; sourced pH and EC class tables marked
  `source: pending`; quality flags for frozen readings, jumps, duplicate
  timestamps, stale readings and stale calibration.
- `readings_store.py` — append-only SQLite with triggers that abort `UPDATE` and
  `DELETE`, a calibration table, and a `simulated` column so a demonstration can
  never be mistaken for field data.
- `hw_model.py` — bundle loading with the same discipline as the laboratory
  bundle: sha256 of the model and of `results.json` (three line endings), feature
  order restricted to node fields, and a scikit-learn major.minor check.

**Views**

- `hw_farmer_view.py` — one headline, four plain labels, a trust meter, one next
  step, crop guidance with its source, the laboratory referral, and no number
  with a unit anywhere.
- `hw_researcher_view.py` — dataset card, task and baseline comparison, fold
  table, controls, quality log, calibration log, gate vocabulary, bundle hashes,
  and the earlier laboratory study under its own heading.
- `web/hw_login.html` — a plain form, no script, that trades a key for a cookie.

**Tools and documents**

- `hw_simulate.py` — SIMULATED node with eight scenarios, labelled as simulated in
  the payload and in the store.
- `legacy/ledger.py`, `legacy/LEDGER.json`, `legacy/README.md` — the hash record of
  the earlier study.
- `FEASIBILITY.md`, `SOURCES_NEEDED.md`, `DEMO.md`, `CHANGES.md` (this file).

**Tests**

- `tests/test_hw.py` — adapter schema, physical vs plausible bounds, group-split
  leakage, time order, baseline comparison, bundle hash, gate branches, store
  immutability, role 401/403, ingest validation, farmer payload wording and banned
  terms, researcher content.

## Changed files

- `soil_api.py` — the hardware surface added (`POST /api/ingest`,
  `/api/hw/farmer`, `/api/hw/researcher`, `/api/hw/nodes`,
  `/api/hw/calibration`, `/api/hw/login`, `/api/hw/health`, `/hw`,
  `/hw/researcher`, `/hw/login`), every pre-existing route now carries a role
  dependency, and the researcher page reads `export_afsis_real/results.json` as
  the "earlier laboratory study". The laboratory bundle keeps its import-time hash
  check; the hardware bundle is loaded lazily so a reader who has not trained it
  still gets a running service with a 503 and the command to fix it.
- `conftest.py` — trains a hardware bundle into a temporary directory for the
  session, points the service at it, gives the shared `client` a researcher key,
  and adds `farmer_client` and `anonymous_client`. The laboratory pipeline is now
  imported from `legacy/` by a path entry.
- `tests/test_ph_target.py` — the end-to-end run points at
  `legacy/afsis_experiment.py`.
- `sensor_experiment.py` — adds `legacy/` to the path so it still runs from the
  root.
- `README.md` — retitled, with the hardware path first and the earlier study
  labelled below it.
- `requirements.txt` — the regeneration command points at `legacy/`.
- `.gitignore` — the local reading store and the training logs.

## Moved to `legacy/`

`afsis_data.py`, `afsis_validation.py`, `afsis_experiment.py`,
`synthetic_afsis.py`, `cv_supplement.py`, `list_afsis.py`,
`prepare_afsis_real.py`, `prepare_uganda_2025.py`.

Their bytes are unchanged: `legacy/LEDGER.json` records the same sha256 that was
taken before the move, and `python legacy/ledger.py --check` re-verifies it. The
result bundles (`export/`, `export_afsis_real/`, `export_afsis_gain/`,
`export_afsis_notexture/`) and the data directories did not move, and their hashes
are in the same ledger.

## Results the new files carry

- No model beat the stronger baseline: ridge reached RMSE 3.064 against
  `baseline_train_mean` 3.047, with R² -0.040, winning 3 of 5 grouped folds.
  Persistence scored 3.961. The ordered split was worse for every model (ridge
  5.094).
- The label-shuffle control scored R² -0.239 ± 0.229 over 20 runs, so the models
  were not reading a leaked signal.
- The learning curve is flat from 2 to 8 training groups (test RMSE 3.00 → 3.02),
  which says more data of this kind would not rescue the forecast on its own.
- 0 leaked rows in every fold, and 0 identical rows in the dataset.

## Second track: soil organic carbon (`ml/`, `backend/`, `frontend/`, `firmware/`)

Appended beside the hardware track rather than in place of it: `backend.main.app`
is `soil_api.app` with routes added, so every existing route and test is the same
object. `BUILD_VALIDATION_REPORT.md` carries the full figures and the file list.
The results:

- Training table: 2,109 rows with measured organic carbon, pH and EC from the open
iSDA export, grouped into 86 cells of 0.25 degrees. The measured rows sit in West
Africa; the nearest is 2,533 km from Mukono and none is within 500 km.
- Spatial CV: ridge RMSE 0.3789 (R2 0.1989) against the stronger baseline 0.4298,
winning 5 of 5 folds. Random forest lost (0.3856) and overfitted (training RMSE
0.3061).
- Random CV reaches R2 0.2174 against spatial CV 0.1989: 0.0185 is the size of the
spatial leak the grouping removes, measured rather than assumed.
- The 80 % conformal interval is 0.4088 wide against a tercile of 0.2987, so out of
fold a band can be named for 42 of 2,109 soils (1.99 %). The card says "cannot
place" the rest of the time.
- Sensor noise: RMSE 0.3788 at sigma 0 rises to 0.3913 at sigma 0.50 and never
reaches the 0.4298 baseline, so no break-even sigma exists in the swept range.
- NPK is not inferred: pH and EC predict extractable phosphorus at R2 0.0475 +-
0.1002 against a -0.0225 baseline.
- Label shuffle over 20 runs: R2 -0.0032 +- 0.0019, so nothing leaked.

## Verification

Run against the final tree, after every edit described here:

- `python -m pytest -q` → **687 passed, 1 warning**. That is the 642 tests the
  suite had before this work plus 45 added (44 now in `tests/test_soc.py`, 1 in
  `tests/test_hw.py`): data card, protocol, scoring, farmer wording, routes, and
  the sign-in screens. Wall clock depends on what else is running (529 s on this
  run, 268 s on the run before the screen work).
- **A read now agrees with the write.** The live check found that
  `GET /api/soil-health` refused a packet the POST had just accepted, because the
  gate was handed the row inside its own history and flagged
  `duplicate_timestamp` on the reading itself. `_prior_rows()` removes the row
  being assessed; two tests cover both halves - no self-duplicate, and a genuine
  repeat still refused.
- **The sign-in screens no longer open on an empty node.** Both pages defaulted to
  the fixed id `demo-node-01`. That node had never been calibrated, so the first
  screen after signing in read `refused / no_calibration_record` beside a
  `SIMULATION_FALLBACK` badge - a working service that looked broken. The
  researcher page now reads the node that last sent and names it; the dashboard
  lists the nodes in the store and starts on the most recent. A non-live mode also
  carries a sentence saying what it means, the gate's flags are spelled out in
  words, a generated reading is labelled *Generated* rather than *Sent*, and the
  charts are drawn when their tab opens instead of while it is hidden (a canvas in
  a hidden section is measured as zero wide, so both charts were blank).
- `python -m ml.build_dataset` → the table rebuilds to the same sha256
  `4c270634…`, so the committed model still matches the committed table.
- `python -m ml.train_soc` → identical numbers on a re-run (ridge 0.3789 /
  0.1989, 5 of 5 folds), which is what the fixed seed is for.
- `python legacy/ledger.py --check` → every recorded file is unchanged.
- The eight simulated scenarios were posted to a live service and their cards read
  back over HTTP: five banded, one refused for a frozen probe, one refused for a
  jump, one rejected as impossible.

## Incomplete, and why

1. **No forecast, no yield model, no growth statement.** By design and by the
   measurement: no model cleared the baseline. The card says so instead of showing
   one.
2. **The pH and EC class citations are pending.** Both tables carry
   `source: "pending"` in code, payload and page; `SOURCES_NEEDED.md` lists what is
   needed. Shipping a citation invented to fill the gap would be worse than the
   gap.
3. **The reading-quality thresholds are engineering defaults,** not standards.
   Also listed in `SOURCES_NEEDED.md`.
4. **The plausibility bounds are not yet sourced.** They were checked for internal
   consistency against the Ugandan laboratory sheet (122 distinct records), which
   is never used for training and is not itself a source for the bounds.
5. **No real node exists.** The payload is a contract; calibration records are
   identity offsets marked SIMULATED. A real probe needs its own buffer and
   standard-solution readings before the gate will stop refusing it.
6. **Retraining from the store is not built.** Readings are stored, append-only and
   marked simulated, so it can be built; the trainer still reads the dataset file.
   Records written by the demo must be excluded before any retrain reads them.
7. **The earlier laboratory farmer page is still served at `/farmer`** and still
   shows a carbon figure, because its tests are part of the existing suite the
   brief requires to keep passing. The hardware card at `/hw` is not linked from
   it, and the entry page has not been rewritten. This is the largest remaining
   contradiction in the repository, and it is stated rather than hidden.
8. **`/hw` answers 401 in a browser with no key** instead of redirecting to
   `/hw/login`. A key can be passed as `?token=` or through the form; the redirect
   was not added because it would change the error shape every route returns.
9. **`scripts/sensor_sim.py` does not exist.** The brief names that path; this
   repository keeps `sensor_sim.py` at the root, unchanged and already labelled
   SIMULATED, and `hw_simulate.py` is the node simulator for the hardware surface.
   Moving `sensor_sim.py` would break `sensor_experiment.py`, which imports it.
10. **The crop table covers cowpea and maize only.** A crop it does not list gets a
    line saying so. No perennial entry is recorded, and the guidance says that too.
11. **The SOC model is trained 2,533 km from Mukono.** The open export's measured
    rows are in West Africa. Every page that shows a prediction shows the distance,
    and the researcher payload says it in words, but the number is an
    extrapolation and nothing here can make it a local one.
12. **A band can be named for 1.99 % of soils.** The 80 % interval (0.4088) is
    wider than a tercile (0.2987), so the card refuses for 2,067 of 2,109. This is
    the measured limit of two features on this table, not a defect to be tuned
    away; a tool that always named a band would be inventing one.
13. **The Mukono priors are working values.** `base_soc 2.45 %`, `base_ph 5.80`,
    `base_ec 0.35 dS/m` carry `source: pending`: the 30 m service answers 401
    without a key, and 2.45 % is 3.4x the median of the measured rows. The
    pillar weights (35/35/30) and every window limit are pending for the same
    reason; `SOURCES_NEEDED.md` section 9 lists what would settle them.
14. **The SOC evidence is at `/api/soc/metrics`, not `/api/metrics`.** The latter
    was already defined by `soil_api` and is read by three test modules. A second
    definition at the same path is silently shadowed by the first, which is how
    the collision was found; a test now pins the two artifacts apart.
15. **The model uses two of the node's four channels.** Moisture and temperature
    have no labelled column anywhere in the export, so they reach the assessment
    through the physical pillar's rule-based windows rather than through the
    trained model. The dashboard says so beside the pillar.
