# legacy: the earlier laboratory study

This directory holds the AfSIS laboratory work that this repository began with.
It is kept, not deleted, and it is kept out of the product path.

## What is here

| file | what it does |
| --- | --- |
| `afsis_data.py` | reads the AfSIS Phase I wet-chemistry and georeference files, detects the schema, cleans, and versions the dataset by file hash |
| `afsis_validation.py` | the models and the two cross-validation designs (random and spatially blocked) used for the carbon study |
| `afsis_experiment.py` | runs the study end to end and writes `model.joblib`, `model_meta.json` and `results.json` |
| `cv_supplement.py` | adds train-fold scores and per-fold standard deviations to an existing export |
| `synthetic_afsis.py` | writes the clearly marked SYNTHETIC stand-in dataset the test suite runs on |
| `prepare_afsis_real.py` | builds the canonical two-folder layout from a raw AfSIS download |
| `prepare_uganda_2025.py` | builds the same layout from the Ugandan laboratory sheet |
| `list_afsis.py` | lists the objects in the public AfSIS bucket |
| `ledger.py` | records and verifies the sha256 of every file in this record |
| `LEDGER.json` | the hashes themselves, with sizes and the date taken |

## What did not move

The result bundles stay exactly where they were and were not rewritten:
`export/` (the bundle the laboratory service loads), `export_afsis_real/`,
`export_afsis_gain/` and `export_afsis_notexture/`, with `data/afsis_real/`,
`data/afsis_stand_in/`, `data/uganda_2025/` and the raw `afsis/` folder beside
them. Their hashes are in `LEDGER.json` under
`legacy_and_laboratory_results`.

The laboratory endpoints (`/predict`, `/api/metrics`, `/api/farmer*`) still run
from `export/`, unchanged, because they are the earlier study and their tests
still guard them. The researcher page labels that surface "Earlier laboratory
study". Nothing in the hardware path imports anything in this directory.

## Running it

```bash
# the stand-in dataset and a quick run (this is what the tests do)
python legacy/afsis_experiment.py --root data/afsis_stand_in --quick

# the real laboratory data
python legacy/afsis_experiment.py --root data/afsis_real --export export_afsis_real
python legacy/cv_supplement.py --root data/afsis_real --export export_afsis_real
```

`conftest.py` puts this directory on `sys.path` for the test suite, and
`sensor_experiment.py` does the same for itself, so `import afsis_data` keeps
working without anyone adding a path by hand.

## Checking the record

```bash
python legacy/ledger.py --check     # exit 0 means every recorded file is unchanged
```

A file whose hash differs from `LEDGER.json` has been changed since the ledger
was taken. That is the one claim this directory makes: the results on disk are
the results that were reported.
