# Phase 0: dataset feasibility

Read before any code was changed. The question was narrow: which public dataset
lets a model be trained on the six values a soil node will actually send —
`{node_id, ts, ph, ec_dsm, moisture_pct, temp_c}` — with a split that does not
leak, and with enough independent groups for a grouped cross-validation to mean
anything.

Three candidates were considered in the order given. Only candidate 1 was
downloaded and read row by row in this checkout; the other two were assessed from
their published dataset records, and that difference is marked below.

Every count, span, equality and correlation reported for candidate 1 was read
with `python _smoke/phase0_inspect.py <workbook> <sheet>`, a describer that changes
nothing and writes nothing. Re-running it reproduces this section.

## Summary

| | candidate 1 — LSACROFT / Halisense | candidate 2 — UJ Arduino logger | candidate 3 — TOMST |
| --- | --- | --- | --- |
| DOI | 10.17632/3wzp9nz3fh.1 | 10.17632/m6j79zjyd7.1 | IHP-WINS TOMST record (no DOI read for a single file) |
| licence | CC BY 4.0 | CC BY 4.0 | not stated on the record read |
| evidence | file in `datasets/lsacroft/data/`, 2,713 rows read | published record only | published record only |
| canonical fields present | all four (pH, EC, moisture, temperature) | moisture and temperature only | moisture and temperature only |
| independent groups | 23 plot-crop series (12 plot slots x 2 crops) | one deployment | not stated as plots |
| time span | 2026-04-01 to 2026-06-05, 8 campaign weeks | hourly, 2017-2018 | long-term series |
| outcome | **chosen** | rejected | rejected |

## Candidate 1: LSACROFT / Halisense, Sumbrungu, Bolgatanga, Ghana

Read from the publisher workbook's soil sheet, converted to
`datasets/lsacroft/data/2_Soil_Data.csv` (298,223 bytes, sha256
`29efee9d283d5b7e9d79c6ea4950bc2c767d37306616df4776e5f953c595138f`).

- **Licence.** CC BY 4.0, published 2026-09-22. Attribution is carried in
  `datasets/lsacroft/adapter.py` and printed in `export_hw/results.json`.
- **Files.** A workbook of soil readings plus crop and farm-profile sheets. Only
  the soil sheet is used; the crop sheets are read for the crop calendar, not for
  a target.
- **Columns and units.** `Moisture_%` (percent), `EC_cal_dS_m` (dS/m),
  `pH_raw` (pH units), `Temperature_C` (degrees Celsius), `Data_TimeStamp`
  (local timestamp), `Plot_ID`, plus week, crop-treatment label, row counter and
  seven secondary columns.
- **Groups.** 12 plot slots, each holding one cowpea plot and one maize plot, so
  23 plot-crop series. Grouping is on `(Plot_ID, crop)`: `Plot_ID` alone puts two
  independent series in one group.
- **Time span.** Eight recorded weeks (3, 4, 5, 6, 8, 9, 11, 12) between
  2026-04-01 and 2026-06-05. Weeks are irregular: there is no week 7 or 10.
  Ten of the 23 series cover all eight weeks; the rest cover one to eight, median
  one.
- **Target.** No yield column is reachable: the soil sheet's `Plot_ID` cannot be
  joined to the crop sheets' `Plot_ID` because the farm profile uses a different
  naming scheme. What is available is the next recorded week's moisture, which
  makes the honest task a forecast, not a yield model.
- **Missingness.** No cell in the soil sheet is empty. Zero values had to be
  dropped as impossible.
- **Duplicates.** Zero identical rows. 2,347 rows share a plot slot and a week by
  design (8 to 67 readings per plot-week, median 29); the weekly collapse is what
  removes them.
- **Leakage.** The target is next week's mean of `moisture_pct`, which is also a
  feature. That is the forecast task itself, not leakage, provided the pairing is
  week-to-week and the split holds out whole series in time order — which it does
  (0 leaked rows in every fold). Cross-field correlations are small
  (moisture vs temperature -0.365, vs pH -0.02, vs EC 0.035), so no feature is a
  disguised copy of the target.
- **Defects, kept visible.** `pH_conv` exceeds the 0-14 scale (maximum 54.0) and
  `pH_cal` is near-constant (slope 0.0675, correlation 0.13), so `pH_raw` is the
  only usable pH column. `EC_raw_mS_cm` runs 0-761 and is mislabelled: it is
  sensor counts, so `EC_cal_dS_m` is used. `TDS` is exactly 500 x EC and
  `Salinity` about 54.7 x EC, so both are derived and dropped. N, P and K are
  laboratory values the node never sends. Two crop labels were malformed and are
  repaired by name, not guessed at.

## Candidate 2: Arduino soil moisture logger, University of Johannesburg

Record read: title "soil moisture dataset"; creator Kayode Adetunji, School of
Electrical Engineering, University of Johannesburg; Mendeley Data, 2025, CC BY
4.0. Abstract: a one-hour resolution dataset from 2017 to 2018 collected by an
Arduino-based DAQ, with date/time, atmospheric temperature, soil temperature,
humidity, soil moisture, dew point, and rainfall extracted from CHIRPS and
harmonised to the observations.

Rejected on three counts, none of them about quality: it carries two of the six
canonical fields (no pH, no EC); it is one deployment, so there is no group to
hold out and a grouped split would have to be invented; and its rainfall column
is an external product joined onto the readings, which is exactly the kind of
derived column this task excludes. With fewer than ten independent groups the
brief says stop, and this candidate does not reach ten.

## Candidate 3: TOMST near-surface soil moisture and temperature

Record read: the IHP-WINS (UNESCO) near-surface soil moisture and temperature
collection from TOMST TMS loggers. It is a strong long-term series with many
sites, but it carries moisture and temperature only, the record read does not
state a licence for redistribution, and it offers nothing on pH or EC, which are
the two values the gate interprets by rule. Rejected for schema coverage first,
licence second.

## Recommendation, and the decision taken

**Task B, moisture forecasting for irrigation timing**, on candidate 1.

The brief says to stop and ask if fewer than ten independent groups exist for the
chosen task. Candidate 1 has 23 series, so it was put to the reader rather than
stopped on, together with the observation that only ten of those series
contribute a consecutive-week pair (70 pairs in total, over 93 plot-week cells).
Three options were offered and all three recommended ones were taken:

1. proceed with candidate 1, task B, grouping on `(Plot_ID, crop)`, with the
   dataset defects documented rather than hidden;
2. if no model beats its baseline, ship the rule-based interpretation path and say
   so on the researcher page;
3. use the Ugandan laboratory sheet (`data/uganda_2025`, 122 distinct records) for
   plausibility ranges and out-of-range flags only, never for training.

Option 2 is what happened: no model cleared the stronger baseline
(`baseline_train_mean`, RMSE 3.047) — ridge reached RMSE 3.064 with R² -0.040 and
won 3 of 5 folds — so the farmer card reports the reading and its position, states
that no forecast is shown, and the researcher page carries the comparison and the
sentence that says the model did not beat its baseline.

## What this dataset cannot support, stated plainly

- No yield or growth outcome: the harvest columns are not joinable to these rows.
- No carbon: there is no laboratory carbon value in this file, and none is
  inferred. The earlier laboratory study remains the only carbon evidence in the
  repository and is labelled as earlier.
- No dose, no rate, no timing instruction: 70 pairs across 10 series cannot
  license one, and the model did not earn the forecast it would rest on.
