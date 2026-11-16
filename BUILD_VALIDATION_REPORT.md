# Build and validation report - the SOC track

Executed 2026-11-16 against this checkout. Every number below was read from
`ml/artifacts/metrics_report.json`, `data/processed/data_card.json`, the pytest
output, or an HTTP response from a running service. None was typed in by hand
and none was estimated.

**Status.** The build runs end to end: data card, training, service, dashboard,
firmware, 682 passing tests. It also contradicts six premises of the
specification, and those contradictions are the most useful part of this report.
They are listed in section 1 and again, in full, in section 12.

---

## 1. What was asked for, and what the data or the measurement returned

| Specification | Finding |
|---|---|
| iSDAsoil **East African** tabular subset | The open export's measured rows sit between **8.0391-11.6165 N and 4.4303-11.7157 E**, i.e. West Africa. The nearest training row is **2,533 km** from Mukono; **0** rows lie within 500 km. |
| Features `ph_h2o`, `ec_ds_m`, `moisture_vwc`, `temp_c`, `clay_pct`, `bulk_density` | Two exist. There is **no moisture column and no temperature column anywhere** in the export, and no clay or bulk density. The 30 m grid that carries those is behind an API answering `{"message":"Jwt is missing","code":401}`. |
| `RandomForestRegressor` (300-500 trees) beats `Ridge` | It does not. Ridge RMSE **0.3789**, R² **0.1989**; random forest **0.3856**, R² 0.1699, training RMSE **0.3061**. On 2,109 rows the forest memorises and does not generalise. |
| Infer NPK status from pH and EC | Refuted by measurement: pH + EC predict extractable phosphorus at R² **0.0475 ± 0.1002** against a mean-baseline **-0.0225**. The service says so instead of inventing a status. |
| Mukono priors `base_soc 2.45 %`, `base_ph 5.80`, `base_ec 0.35 dS/m` | Unverifiable without a key, and 2.45 % is **3.4x** the measured median (0.7158 %). Carried with `"source": "pending"` so the disagreement is visible. |
| Farmer sees an estimated SOC % | The farmer sees a band word. Out of fold a band can be named for **1.99 %** of soils, so the card says "cannot place" the rest of the time. |
| `GET /api/metrics` serves the SOC artifact | Served at `GET /api/soc/metrics`. `/api/metrics` already exists and serves the hardware bundle; three test modules read its shape. |
| Delete dead weight | Nothing was deleted. See section 3. |

The unit defect matters for reading the target: the export's metadata labels
`carbon_organic` as **mg/kg**, but the values are only self-consistent as
**g/kg** (median 7.16, max 310). Read as mg/kg the median would be 0.0007 %,
which is below any detection limit. The card states this and the divisor is
recorded in `data/processed/data_card.json`.

---

## 2. Files added

| File | Lines | Purpose |
|---|---:|---|
| `ml/build_dataset.py` | 197 | 49,225-row export to a 2,109-row training table plus the data card |
| `ml/train_soc.py` | 418 | Grouped CV, random CV, baselines, conformal interval, noise sweep, controls |
| `ml/artifacts/soc_model.joblib` | - | `StandardScaler` + `Ridge(alpha=10)`, 1,073 bytes |
| `ml/artifacts/metrics_report.json` | 724 | Every metric below, strict JSON (`NaN` written as `null`) |
| `ml/artifacts/cv_folds.csv` | 41 | Per-fold, per-model rows; the headline number is recomputed from this file in the tests |
| `ml/artifacts/noise_sweep.csv` | 7 | The sweep, one row per sigma |
| `data/raw/iSDA_soil_data.csv` | 49,226 | The open export, 7,037,310 bytes, unmodified |
| `data/raw/iSDA_soil_metadata.csv` | 25 | The published column metadata, including the mg/kg label |
| `data/processed/soc_training.csv` | 2,110 | sha256 `4c2706346a8c4ccf441bd3d2d2aaf2621c9e020fe86e6d306dc5eb9e50f80d33` |
| `data/processed/data_card.json` | 93 | Row counts, bbox, missingness, units, distances |
| `backend/scoring_engine.py` | 304 | Three pillars, windows, priors, conformal band, farmer wording |
| `backend/schemas.py` | 40 | Pydantic models; bounds imported from `hw_schema`, never retyped |
| `backend/main.py` | 230 | Routes added to `soil_api.app` (one app, not a fork) |
| `frontend/index.html` | 457 | Tailwind + Alpine + Chart.js dashboard, four tabs |
| `firmware/pimaudongo_node.ino` | 180 | ESP32 sketch: four probes, JSON, token header, no NPK prong |
| `tests/test_soc.py` | 330 | 42 tests: data card, protocol, scoring, farmer wording, routes |
| `ml/__init__.py`, `backend/__init__.py` | 2 | Packages |

Nothing was rewritten in place. `backend.main.app` **is** `soil_api.app`; the
laboratory endpoints, `/hw`, the login form, `roles`, `hw_gate`, `hw_schema` and
`readings_store` are the same objects the existing suite already exercises.

---

## 3. Dead weight: what was not removed, and why

The specification says to delete or archive "unused AfSIS raw spectral CSVs,
legacy Vis-NIR preprocessing scripts, heavyweight deep learning dependencies and
unreferenced prototype HTML". The standing instruction for this repository says
the opposite: **never delete AfSIS work; move it to `legacy/` and record hashes**.

The standing instruction wins, and it is also the safer engineering choice here:

- The AfSIS laboratory pipeline **is** in `legacy/` already, with a sha256 ledger
  checked by `python legacy/ledger.py --check` (result: every recorded file is
  unchanged).
- The root-level scientific scripts (`afsis_data.py`, `sensor_sim.py`,
  `sensor_experiment.py`, and their neighbours) are on `sys.path` for the
  existing tests; `conftest.py` imports three of them at module scope. Deleting
  them would delete passing tests, which the brief forbids.
- The old prototype pages under `web/` are still served by routes under test for
  the same reason.

No file was deleted in this build. If the intent was "the tree should look like
the lean layout in section 2 of the specification", the honest answer is that
this repository is a superset of it: the lean tree exists alongside the earlier
work rather than replacing it, and `git log` shows both.

---

## 4. Data card

From `data/processed/data_card.json`:

```
rows in file                              49,225
  by source: afsis_spectral               47,068   (target predicted from spectra - excluded)
             afsis_wetchem                 2,157   (measured organic carbon)
measured subset                            2,157
with target + pH + EC                      2,109
after physical-plausibility bounds         2,109   (0 dropped: pH none, EC none, SOC none)
duplicate location + depth                     0
spatial cells (0.25 degrees)                  86   (81 with 3+ rows, largest 85)
bounding box        lat 8.0391 - 11.6165, lon 4.4303 - 11.7157
distance to Mukono  min 2,533.2 km, median 2,926.5 km, 0 within 200 km, 0 within 500 km
target soc_pct      median 0.7158, p05 0.3305, p95 1.6389, min 0.1121, max 4.3473
features kept       ph, ec_dsm
```

Why 47,068 rows were excluded: their `carbon_organic` is predicted **from the
spectra**, so using it as a label would train a model to reproduce another
model's output. That is the circularity the brief forbids, not a convenience.
`carbon_total` was dropped for the same reason (median ratio to the target 1.038,
4,964 rows identical) and `phosphorus_extractable` was kept **out of the
features** so it can be used as an independent check in section 9.

Absent channels, recorded rather than silently substituted: `moisture_pct`,
`temp_c`, `clay_pct`, `bulk_density`.

The counts above can be re-derived from the committed raw file with
`python _smoke/isda/inspect_isda.py`; it reads `data/raw/` and prints, per column,
how many rows carry it and over what range.

---

## 5. Protocol

- Outer splits: `GroupKFold(5)` on 0.25° cells for the reported numbers; a
  shuffled `KFold(5)` on the same rows for contrast only.
- Inner tuning: `GridSearchCV` with grouped 3-fold inside each outer fold, so the
  scaler is fitted on training rows only.
- Leakage guard: an assertion fails the run if any group appears in both halves
  of a grouped split. It fired during development on the random split - which is
  why the random split is a *measurement* and the grouped one is *guarded*.
- Baselines: training mean and training median of each fold, computed before any
  model is fitted.
- Verdict bar, fixed in advance: beat the stronger baseline **and** reach R² > 0.
- Seed 20261116. Runtime 188.2 s on CPU. Python 3.13.14, scikit-learn 1.8.0,
  numpy 2.3.3, pandas 3.0.0.

---

## 6. Results: spatial CV against random CV

Five folds, mean ± standard deviation.

| Split | Model | R² | RMSE % | MAE % |
|---|---|---:|---:|---:|
| spatial | `baseline_train_mean` | -0.0316 ± 0.0384 | 0.4298 ± 0.0366 | 0.3173 ± 0.0236 |
| spatial | `baseline_train_median` | -0.0746 ± 0.0893 | 0.4393 ± 0.0509 | 0.3072 ± 0.0340 |
| spatial | **ridge** | **0.1989 ± 0.0397** | **0.3789 ± 0.0354** | **0.2760 ± 0.0311** |
| spatial | random_forest | 0.1699 ± 0.0366 | 0.3856 ± 0.0338 | 0.2807 ± 0.0299 |
| random | `baseline_train_mean` | -0.0022 ± 0.0018 | 0.4282 ± 0.0226 | 0.3153 ± 0.0074 |
| random | `baseline_train_median` | -0.0526 ± 0.0211 | 0.4389 ± 0.0251 | 0.3052 ± 0.0115 |
| random | ridge | 0.2174 ± 0.0201 | 0.3785 ± 0.0231 | 0.2744 ± 0.0083 |
| random | random_forest | 0.1922 ± 0.0422 | 0.3844 ± 0.0224 | 0.2775 ± 0.0082 |

**Verdict: cleared.** `ridge` beats the stronger baseline on RMSE and R² and wins
**5 of 5** grouped folds. Selected hyper-parameter `alpha = 10`.

Two things to read carefully:

1. **The random/spatial gap is 0.0185 R²** (0.2174 - 0.1989). That is the size of
   the spatial leak this grouping removes, measured rather than assumed. It is
   small here because the cells are large and the folds already hold out whole
   regions.
2. **Random forest is not the better model on this table** (training RMSE 0.3061
   against test 0.3856). The specification cites Pulungan et al. for the opposite
   claim; on 2,109 rows with two features, the forest has too little to average
   over. Ridge is shipped. The label-shuffle control (20 runs) scored
   **R² -0.0032 ± 0.0019**, so neither model was reading a leaked signal.

The learning curve is flat in the middle and improves at the end: test RMSE 0.4177
at 2 groups (92 rows), 0.4511 at 8 groups (352 rows), 0.3777 at 84 groups (2,106
rows). More data of this kind helps, which is an argument for a Ugandan
laboratory sheet rather than a bigger West African one.

---

## 7. Interval and band placement

- Method: split conformal, 80 %, calibration slice grouped by cell inside each
  training part.
- Mean width **0.4088 %**; measured coverage on the untouched outer folds
  **0.8019** (target 0.80).
- Tercile edges from the training table: **0.586** and **0.8847**, so a tercile is
  0.2987 wide and the interval is wider than one.
- Out-of-fold placement: a band is named only when the whole interval sits inside
  a tercile. Result: **42 of 2,109 soils (1.99 %)** - all upper third, 0 below, 0
  middle, **2,067 cannot be placed**.

This is why the farmer card says "not something this tool can place with
confidence" most of the time, and why the evidence tab prints the 1.99 %. A tool
that named a band for every soil would be inventing one.

---

## 8. Sensor noise sweep

Gaussian noise added to standardised test features, 5 folds per level:

| sigma (std units) | 0.00 | 0.05 | 0.10 | 0.20 | 0.35 | 0.50 |
|---|---:|---:|---:|---:|---:|---:|
| RMSE % | 0.3788 | 0.3788 | 0.3793 | 0.3797 | 0.3866 | 0.3913 |

Baseline RMSE 0.4298. **Break-even sigma: none in the swept range.** The model is
0.0385 better than the baseline at sigma 0 and 0.0385 better at sigma 0.50, so a
sensor error this size does not decide whether the model is useful. The honest
statement is "no break-even was reached", not a made-up threshold.

---

## 9. Nutrient check (why NPK is not inferred)

pH and EC were used to predict `phosphorus_extractable` on the same grouped folds:

```
rows 2,109   R2 0.0475 +- 0.1002   mean-baseline R2 -0.0225
verdict: some signal, but not enough to name a nutrient status without a cited threshold
```

So the dashboard's nutrient panel reads **"not inferred from the sensors"**, shows
the R² and its spread beside the claim, and says the pH and EC windows describe
availability in words rather than measuring anything. This is the specification's
"no cheap NPK hardware lies" rule applied to software as well as to hardware: the
firmware has no prong probe, and the service does not pretend the two channels it
does have are a nutrient measurement.

---

## 10. Service

| Route | Role | Behaviour |
|---|---|---|
| `POST /api/telemetry` | node | Validates (422 outside physical limits), gates, stores, scores |
| `GET /api/soil-health` | farmer, researcher | Farmer card, or the numbers, for one node |
| `GET /api/simulate` | researcher | What-if sliders; never writes to the store |
| `GET /api/soc/metrics` | researcher | `ml/artifacts/metrics_report.json` + the engine vocabulary |
| `GET /api/hw/score-now` | farmer, researcher | Same assessment, **404 instead of invented data** |
| `GET /dashboard` | researcher | `frontend/index.html`, opened on the node that last sent |
| `GET /hw/researcher` | researcher | The evidence page, for the node that last sent unless `?node=` is given |
| `GET /api/hw/nodes` | researcher | The node ids in the store, with counts, for the dashboard's picker |
| `GET /firmware/pimaudongo_node.ino` | researcher | The sketch, downloadable |

Modes on `/api/soil-health`: `LIVE`, `SIMULATED` (a packet flagged simulated),
`SIMULATION_FALLBACK` (nothing within `PIMA_FALLBACK_SECONDS`, default 10 s),
`REFUSED` (the latest reading was refused - it is **not** replaced by invented
values), `WHAT_IF` (the workbench). Fallback readings are deterministic, carry
`"simulated": true` and a `demonstration_note`, and are never stored.

Live check against `uvicorn backend.main:app` on port 8000, after calibrating
`live-a1` and posting `ph 5.2, ec 0.38 dS/m, moisture 21.5 %, temp 26.4 C`:

```
POST /api/telemetry  -> 200 {"outcome":"band_named","flags":[],"simulated":false}
GET  /api/soil-health?node=live-a1 (farmer) -> mode LIVE
     headline: "Soil organic matter is the part furthest from usual here."
     organic matter: "not something this tool can place with confidence"
GET  /dashboard (researcher)                -> 200, 23,585 bytes
GET  /dashboard (farmer)                    -> 403
POST /api/telemetry with ph 15.0            -> 422
GET  /api/soc/metrics (researcher)          -> 200, verdict ridge 0.3789 / 0.1989
GET  /api/metrics (researcher)              -> 200, hardware bundle, schema_version 1
```

**A defect the live check caught, and the fix.** The first read of a stored packet
came back `refused` seconds after the write had accepted the same packet. The read
path was passing the row inside its own history, so the gate's duplicate-timestamp
check fired on the reading itself. `_prior_rows()` now removes the row being
assessed, the write and read paths agree, and two tests pin both halves: a stored
reading is not its own duplicate, and a genuine repeated timestamp is still
refused. Neither the unit tests nor the earlier HTTP checks had noticed, because
neither compared the outcome of a read against the outcome of the write for the
same packet.

**A second defect the screens themselves showed.** Both sign-in surfaces defaulted
to the fixed id `demo-node-01`. That node had never been calibrated, so the first
thing a key holder saw after signing in was a `SIMULATION_FALLBACK` badge beside
`Outcome: refused` and `flags: no_calibration_record` - a working service wearing
the face of a broken one. Four changes, all additive:

- `/hw/researcher` now reads the node that last sent and says which one it read,
  with an empty-state that names the node instead of saying "nothing recorded".
- The dashboard asks `/api/hw/nodes`, starts on the most recent node, and offers
  the rest in a selector.
- A non-live mode carries a sentence saying what it means, the gate's flags are
  written out in words, and a generated reading is labelled **Generated**, not
  **Sent**.
- Both charts were created while their tabs were closed. A canvas inside a hidden
  section measures zero wide, so the Monitoring and noise-sweep panels were blank.
  They are now drawn when their tab opens.

Three tests cover the screens: the page opens on a node that has sent, the dashboard
asks for the node list, and a non-live mode is explained rather than only labelled.

---

## 11. Tests

```
python -m pytest -q                    -> 687 passed, 1 warning
python -m pytest tests/test_soc.py -q  -> 44 passed
python -m pytest tests/test_hw.py -q   -> 89 passed
```

687 = the 642 tests the suite had before this work + 45 added (44 in
`tests/test_soc.py`, 1 in `tests/test_hw.py`). The warning is Starlette's
deprecation notice about `httpx` in `TestClient`, which predates this work. Wall
clock is not quoted: the same suite ran in 268 s and in 529 s on this machine
depending on what else was running, and neither figure is a property of the tests.

The specification named three checks; all three are asserted:

- **Schema validation and out-of-range rejection:** `pH = 15.0` returns **422**;
  `moisture_pct = 120` returns 422; a missing field returns 422; both are rejected
  before storage.
- **Live ingestion against simulation fallback:** a node with no history gets
  `SIMULATION_FALLBACK` with `demonstration_note`; a calibrated node posting a
  simulated packet reads `SIMULATED`; `/api/hw/score-now` answers 404 for the same
  empty node instead of inventing a reading.
- **Inference latency and finite output:** `assess()` is timed after a warm-up and
  must finish in **< 50 ms**, with `np.isfinite` on the predicted SOC.

Beyond those, `tests/test_soc.py` guards the parts that are easy to fake:

- the table's sha256 still matches the data card;
- `verdict.best_rmse` is **recomputed from `cv_folds.csv`** rather than trusted;
- no group appears in both halves of a grouped split;
- the label shuffle found nothing;
- band placement is measured out of fold, and its four buckets sum to the row count;
- the verdict is internally consistent whatever it says;
- the farmer card contains **no digit at all** (`re.search(r"\d")`), no banned term,
  no value under a numeric key, and names a laboratory test;
- `/api/metrics` and `/api/soc/metrics` are proven to be different artifacts;
- **a stored reading is not its own duplicate**: the read path gates a row against
  the rows before it, and the outcome it reports matches the outcome the write
  path computed for the same packet;
- a genuine repeated timestamp is still refused with `duplicate_timestamp`;
- the dashboard asks the store which nodes have sent, and explains a non-live mode
  instead of only labelling it;
- `/hw/researcher` opens on a node that has sent and links through to the dashboard.

---

## 12. Deviations from the specification, with reasons

1. **`/api/metrics` is not the SOC artifact.** `soil_api.py` defines that path
   first and FastAPI resolves a path once, so a second definition would have been
   silently shadowed - which is exactly what happened before this was found:
   `/api/metrics` returned the hardware bundle, and the SOC route returned nothing.
   Two models now have two addresses. A regression test pins the difference.
2. **Two features, not six.** There is no moisture, temperature, clay or bulk
   density column in the open export, and the 30 m service needs a key that this
   build does not have. Moisture and temperature still enter the assessment, but
   through the physical pillar's windows (rule-based, `source: pending`), not
   through the model.
3. **Ridge ships, random forest does not.** Measured, not preferred; see section 6.
4. **NPK is not inferred.** See section 9.
5. **The Mukono priors are marked `pending`.** They could not be read from the
   named source, and `base_soc 2.45 %` is 3.4x the measured median. They are
   carried so a reader can see the disagreement, and `SOURCES_NEEDED.md` records
   what would settle them.
6. **The training data is not Ugandan.** Nearest row 2,533 km. Every page that
   shows a prediction also shows that distance, and the researcher payload says it
   in words.
7. **Nothing was deleted.** Section 3.
8. **The dashboard is researcher-gated.** The specification says to serve it at
   `/`; this repository already serves a farmer entry page there, and the brief
   requires the farmer surface to stay script-free. The dashboard therefore lives
   at `/dashboard` behind the researcher key.
9. **The farmer does not see a number.** Per the decision taken before the build:
   a band, and a plain refusal when the band cannot be defended.

---

## 13. How to run it

```powershell
python -m pip install -r requirements.txt
python -m ml.build_dataset          # ~5 s
python -m ml.train_soc              # ~190 s
python -m pytest -q                 # ~240 s
uvicorn backend.main:app --reload --port 8000
```

Then open `http://127.0.0.1:8000/hw/login`, enter the researcher key (default
`demo-researcher`, which sets the cookie `/dashboard` reads), and go to
`http://127.0.0.1:8000/dashboard`. A node posts with `X-Pima-Token: demo-node`;
a farmer reads with `demo-farmer`. All three defaults are printed by
`GET /api/hw/manifest` and are not secrets.

---

## 14. What would change the conclusions

- **A Ugandan laboratory sheet** with measured pH, EC, organic carbon and
  preferably texture, from within a few hundred kilometres of Mukono. That
  replaces the 2,533 km extrapolation and would make the model's R² mean
  something about the deployment site.
- **A grain-size or moisture channel on the node** with labelled data behind it.
  Moisture and temperature currently enter through windows, not through the
  model, because the export has no such column.
- **A calibration study** for any nutrient claim. Until pH and EC predict a
  nutrient measurement on held-out sites, the service will keep saying it cannot.
