# Demo: node to card in five minutes

A soil node posts six values; the service decides whether they can be interpreted,
names a position for each, and hands a farmer a card with no numbers in it. The
same service hands a researcher the folds, the controls and the quality log. Two
keys, two views, one store.

Everything below runs from the repository root.

## 1. Setup

```bash
pip install -r requirements.txt
```

## 2. Train the hardware bundle (about 30 seconds)

```bash
python hw_train.py
```

This reads `datasets/lsacroft/data/2_Soil_Data.csv`, runs the grouped protocol, and
writes `export_hw/`:

| file | what it holds |
| --- | --- |
| `results.json` | dataset card, protocol, verdict, per-fold table, controls, bands |
| `results_summary.csv` | the per-model table, one row per split and model |
| `results_runs.csv` | every fold of every model, for a reader who wants the raw runs |
| `model.joblib`, `model_meta.json` | the fitted model and its hashes |
| `bands.json`, `reading_bands.json` | learned cut points, from training readings only |
| `learning_curve.csv`, `label_shuffle.csv` | the two controls |

Re-running with `--out export_hw --force` overwrites `export_hw/`. The earlier
laboratory bundles (`export/`, `export_afsis_real/`, ...) are never touched; their
hashes are in `legacy/LEDGER.json`.

## 3. Start the service

```bash
uvicorn soil_api:app --reload
```

Then open <http://127.0.0.1:8000/hw/login> and paste a key:

| key | role | lands on |
| --- | --- | --- |
| `demo-farmer` | farmer | the soil card at `/hw` |
| `demo-researcher` | researcher | the evidence at `/hw/researcher` |

The three demo keys are `demo-farmer`, `demo-researcher` and `demo-node`. They are
defaults, not secrets: a deployment sets `PIMA_FARMER_TOKEN`,
`PIMA_RESEARCHER_TOKEN` and `PIMA_NODE_TOKEN` and leaves nothing to guess. A key
can also be passed as `?token=` or as an `X-Pima-Token` header.

## 4. Send readings

The node below is **SIMULATED**: `hw_simulate.py` invents the numbers, labels them
as invented in the payload, and the store records them with `simulated = 1`.

```bash
python hw_simulate.py                       # 6 healthy readings, in range
python hw_simulate.py --scenario dry        # a dry-down that stays interpretable
python hw_simulate.py --scenario frozen     # a probe that stopped moving
python hw_simulate.py --scenario jump --count 3   # readings that leap
python hw_simulate.py --scenario impossible --count 1  # 422, never stored
```

Each scenario writes to its own node (`demo-node-<scenario>`) unless `--node` is
given, because the gate reads that node's own history: two scenarios written to
one node interleave and hide each other. The URL to open is printed at the end of
each run.

Each line prints the HTTP status and the gate's outcome. Reload `/hw` after each
run and the headline changes with it.

The four things worth seeing:

1. **`band_named`** — the reading sits inside the plausible band; the card names a
   position ("The soil here holds less water than usual.").
2. **`out_of_range`** — possible but outside the band the service will interpret;
   stored, no position named.
3. **`refused`** — frozen probe, a jump, stale calibration or no calibration
   record; the card says what is not being said and why.
4. **422** — impossible (pH 15.4). Rejected before storage, so the store keeps no
   row for it.

## 5. Show the two roles are enforced by the server

```bash
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/api/hw/farmer
# 401 - no key

curl -s -o /dev/null -w "%{http_code}\n" -H "X-Pima-Token: demo-farmer" \
  http://127.0.0.1:8000/api/hw/researcher
# 403 - the farmer key cannot reach the evidence

curl -s -o /dev/null -w "%{http_code}\n" -H "X-Pima-Token: demo-farmer" \
  http://127.0.0.1:8000/hw
# 200 - the card

curl -s -X POST http://127.0.0.1:8000/api/ingest \
  -H "X-Pima-Token: demo-farmer" -H "Content-Type: application/json" \
  -d '{"node_id":"x","ts":"2026-11-16T07:00:00Z","ph":6.4,"ec_dsm":0.4,"moisture_pct":18,"temp_c":26}'
# 403 - a farmer key cannot post a reading; the node key can
```

The card the farmer receives is built on the server after that check. The evidence
is never sent to the browser and hidden with styling: a farmer key never receives
the bytes.

## 6. Where the evidence is

- `/hw/researcher` — dataset card, task and baseline comparison, per-fold table,
  label-shuffle result, reading-quality log, calibration log, gate vocabulary,
  bundle hashes, and the earlier laboratory study under its own heading.
- `/api/hw/researcher` — the same content as JSON.
- `GET /api/hw/health` — whether a bundle is loaded, which dataset, and whether
  authentication is on.
- `python legacy/ledger.py --check` — every AfSIS file unchanged since the record
  was taken.

## 7. Reset between demonstrations

```bash
rm field_readings.sqlite3        # PowerShell: Remove-Item field_readings.sqlite3
```

The store is append-only by design; the file is the only thing you can remove.

## What this demo does not show, and why

- **No forecast.** The training run found that no model beat the stronger
  baseline (`baseline_train_mean`, RMSE 3.047; ridge 3.064, R² -0.040, 3 of 5
  folds), so the card says a forecast is not shown and shows the interpretation
  instead. The researcher page states the same thing beside the numbers.
- **No dose, rate, product or volume**, for any role, on any page. There is no
  agronomic trial behind one.
- **No carbon.** The node does not measure it. The earlier laboratory study is
  kept, labelled as earlier, and read by nobody on the hardware path.
- **No sourced pH or EC class citation yet.** Both tables say `source: pending` in
  the payload and on the researcher page; `SOURCES_NEEDED.md` lists what is
  missing. The wording that reaches a farmer is deliberately coarse ("on the acid
  side") so that a pending citation cannot be mistaken for a measured class.
- **No reading-quality threshold citation.** The flat, jump and staleness limits
  are engineering defaults, listed in `SOURCES_NEEDED.md`.
