"""LSACROFT / Halisense weekly soil-sensor dataset -> canonical sensor schema.

Source
    "Weekly Multi-Modal Dataset of Soil Sensor Readings, Soil Properties and Crop
    Growth for Cowpea and Maize under Compost and Integrated Soil Fertility
    Management in Sumbrungu, Bolgatanga, Ghana", Mendeley Data,
    DOI 10.17632/3wzp9nz3fh.1, version 1, CC BY 4.0, 16 contributors.

    Only one workbook is used: ``2_Soil_Data.xlsx``, converted once to
    ``data/2_Soil_Data.csv`` so the pipeline never reads a binary format.  The
    conversion kept every row and every column of that sheet; nothing was
    filtered at conversion time, and the conversion is a config change away from
    being re-run.

What this module does
    1. Reads the sheet and renames its columns onto the six fields the node
       sends (``ph``, ``ec_dsm``, ``moisture_pct``, ``temp_c``) plus the three
       context fields (``plot_id``, ``site_id``, ``time``).
    2. Collapses the many readings a plot takes in a week into one row per
       plot-week, because the node will report weekly.
    3. Builds the forecast task the hardware is for: from this week's readings,
       predict next week's soil water.

What it refuses to do
    - It does not impute.  A reading that is impossible is dropped, and the
      count is reported in the card.
    - It does not use a column the node will not send (nitrogen, phosphorus,
      potassium, salinity, TDS, and the crop sheets' harvest weights).  Every
      one of those is listed in ``DROP_REASONS`` with the reason.
    - It does not invent a device identity: the file records a plot slot, not a
      logger serial, so ``node_id`` is constructed and the card says so.

Dataset defects this module records rather than hides
    - ``Plot_ID`` alone is not a group.  Each plot slot carries one cowpea plot
      and one maize plot, so the group key is (Plot_ID, crop).
    - Two crop labels are malformed (a missing space, a leading backslash) and
      are repaired to their obvious spelling.
    - pH is stored three ways and two of them are unusable: ``pH_conv`` exceeds
      the 0-14 scale (max 54.0) and ``pH_cal`` is a near-constant function of
      the raw signal (slope 0.0675, correlation with the raw signal 0.13), so
      ``pH_raw`` is the only pH column carried.
    - ``EC_raw_mS_cm`` is not in mS/cm (median 134, max 761): it is sensor
      counts.  ``EC_cal_dS_m`` is used; ``EC_conv_dS_m`` is its unit-converted
      parent and is dropped to avoid storing the same signal twice.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

import hw_schema

NAME = "lsacroft"
HERE = Path(__file__).resolve().parent
DATA = HERE / "data" / "2_Soil_Data.csv"

DOI = "10.17632/3wzp9nz3fh.1"
CITATION = ("Weekly Multi-Modal Dataset of Soil Sensor Readings, Soil Properties "
            "and Crop Growth for Cowpea and Maize under Compost and Integrated "
            "Soil Fertility Management in Sumbrungu, Bolgatanga, Ghana")
LICENCE = "CC BY 4.0"
PUBLISHED = "2026-09-22"
SITE_ID = "BGA"          # Bolgatanga, Upper East Region, Ghana
SITE_NAME = "Sumbrungu, Bolgatanga"

# ---------------------------------------------------------------------------
# Column mapping.  Every column of the source sheet appears in exactly one of
# these two tables, so a reader can check that nothing vanished silently.
# ---------------------------------------------------------------------------

TO_CANONICAL = {
    "Moisture_%": "moisture_pct",
    "EC_cal_dS_m": "ec_dsm",
    "pH_raw": "ph",
    "Temperature_C": "temp_c",
    "Data_TimeStamp": "ts",
    "Plot_ID": "plot_id",
}

DROP_REASONS = {
    "Week_No": ("Used to group, not as a feature: the node sends a timestamp, "
                "not a campaign week number. Kept in the weekly frame as "
                "`week` for ordering the forecast."),
    "CropType_Variety_Treatment": ("Used to separate the two crops that share a "
                                   "plot slot. Not a node reading."),
    "Reading_ID": ("Row counter inside a plot-week. Dropped after the weekly "
                   "collapse."),
    "EC_raw_mS_cm": ("Mislabelled: values run 0-761, so this is sensor counts, "
                     "not mS/cm. Superseded by the calibrated column."),
    "EC_conv_dS_m": ("Intermediate unit conversion of EC_raw. Carries the same "
                     "signal as EC_cal_dS_m, so keeping both would store one "
                     "measurement twice."),
    "pH_conv": ("Unusable: 13 rows convert to more than 14, up to 54.0. A pH "
                "above 14 cannot exist, so the conversion is broken."),
    "pH_cal": ("Unusable: the calibration is near-constant (slope 0.0675 against "
               "the raw signal, correlation 0.13), so it discards the reading "
               "it is meant to correct."),
    "N_raw_mg_kg": "Not sent by the node (laboratory value, not a probe reading).",
    "P_raw_mg_kg": "Not sent by the node (laboratory value, not a probe reading).",
    "K_raw_mg_kg": "Not sent by the node (laboratory value, not a probe reading).",
    "Salinity_g_L": ("Derived from EC by the logger (about 54.7 x EC), so it "
                     "adds no information the node would send."),
    "TDS_g_L": ("Derived from EC by the logger (exactly 500 x EC), so it adds "
                "no information the node would send."),
}

CROP_ALIASES = {
    "Maize - Sanzal -T3": "Maize - Sanzal - T3",   # missing space
    "\\Maize - Bahi - T3": "Maize - Bahi - T3",    # stray backslash
}

FEATURES = ("moisture_pct", "ph", "ec_dsm", "temp_c")
TARGET = "moisture_pct"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _crop_key(label: str) -> str:
    """'Maize - Bahi - T0' -> 'maize'.  The crop, not the variety."""
    return str(label).split("-")[0].strip().lower()


# ---------------------------------------------------------------------------
# Read
# ---------------------------------------------------------------------------


def read_raw() -> pd.DataFrame:
    """The source sheet, typed, with the two malformed crop labels repaired."""
    df = pd.read_csv(DATA)
    expected = set(TO_CANONICAL) | set(DROP_REASONS)
    missing = expected - set(df.columns)
    if missing:
        raise ValueError(f"{DATA.name} is missing columns {sorted(missing)}; "
                         f"re-run the conversion from the published workbook.")
    df["CropType_Variety_Treatment"] = (
        df["CropType_Variety_Treatment"].astype(str).str.strip()
        .replace(CROP_ALIASES)
    )
    for col in ("Moisture_%", "EC_cal_dS_m", "pH_raw", "Temperature_C"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["Data_TimeStamp"] = pd.to_datetime(df["Data_TimeStamp"], errors="coerce",
                                          utc=True).dt.tz_convert(None)
    df["Week_No"] = pd.to_numeric(df["Week_No"], errors="coerce").astype("Int64")
    return df


def load_canonical() -> pd.DataFrame:
    """One row per reading, in canonical order.

    Impossible values become NaN here rather than being repaired: the sheet has
    a few of them and the honest summary is a count of how many were lost.
    """
    df = read_raw()
    out = pd.DataFrame({
        "node_id": (df["Plot_ID"].astype(str) + "-"
                    + df["CropType_Variety_Treatment"].map(_crop_key)),
        "ts": df["Data_TimeStamp"],
        "ph": df["pH_raw"],
        "ec_dsm": df["EC_cal_dS_m"],
        "moisture_pct": df["Moisture_%"],
        "temp_c": df["Temperature_C"],
        "plot_id": df["Plot_ID"].astype(str) + "-"
                   + df["CropType_Variety_Treatment"].map(_crop_key),
        "site_id": SITE_ID,
        "time": df["Data_TimeStamp"],
        "week": df["Week_No"].astype(float),
        "crop": df["CropType_Variety_Treatment"].map(_crop_key),
        "treatment": df["CropType_Variety_Treatment"].str.extract(r"T(\d)$")[0],
    })
    for name in hw_schema.NUMERIC_FIELDS:
        low, high = hw_schema.FIELDS[name].physical
        bad = out[name].notna() & ~out[name].between(low, high)
        out.loc[bad, name] = np.nan
    return out


def weekly(canonical: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per (plot, crop, week): the mean of that week's readings.

    The node will report once a week, so this is the aggregation the model sees
    at serving time.  ``n_readings`` is kept so the card can show how uneven the
    sampling is between plots.
    """
    d = load_canonical() if canonical is None else canonical
    key = ["plot_id", "week"]
    agg = (d.groupby(key, as_index=False)
             .agg(**{f: (f, "mean") for f in FEATURES},
                  n_readings=("moisture_pct", "size"),
                  crop=("crop", "first"),
                  site_id=("site_id", "first"),
                  node_id=("node_id", "first"),
                  time=("time", "min")))
    return agg.sort_values(key).reset_index(drop=True)


def supervised(horizon: int = 1, weekly_frame: pd.DataFrame | None = None):
    """(X, y, meta, features) for next-week soil water.

    Only consecutive-week pairs are used: a gap of two weeks is not the task the
    node does.  ``meta`` carries the series id and the two weeks, so a split can
    hold out whole series and the fold report can say which weeks were scored.
    """
    w = weekly() if weekly_frame is None else weekly_frame
    order = {wk: i for i, wk in enumerate(sorted(w["week"].dropna().unique()))}
    # Weeks are numbered 3..12 with gaps at 7 and 10.  Step 1 means "next
    # recorded week", which for the gap pairs is a two-calendar-week step; the
    # card states this.
    rows, targets, meta = [], [], []
    for pid, g in w.groupby("plot_id"):
        g = g.sort_values("week")
        weeks = g["week"].to_numpy()
        pos = g.reset_index(drop=True)
        for i in range(len(pos) - 1):
            step = order[weeks[i + 1]] - order[weeks[i]]
            if step != horizon:
                continue
            here, nxt = pos.iloc[i], pos.iloc[i + 1]
            if pd.isna(nxt[TARGET]):
                continue
            rows.append(here)
            targets.append(float(nxt[TARGET]))
            meta.append({"plot_id": pid, "site_id": here["site_id"],
                         "from_week": int(here["week"]), "to_week": int(nxt["week"])})
    if not rows:
        raise ValueError("no consecutive-week pairs; the sheet changed shape")
    X = pd.DataFrame(rows).reset_index(drop=True)[list(FEATURES)]
    y = pd.Series(targets, name=TARGET)
    return X, y, pd.DataFrame(meta), list(FEATURES)


# ---------------------------------------------------------------------------
# Card
# ---------------------------------------------------------------------------


def _duplicate_report(raw: pd.DataFrame) -> dict:
    return {
        "identical_rows": int(raw.duplicated().sum()),
        "same_slot_same_week_rows": int(raw.duplicated(
            subset=["Plot_ID", "CropType_Variety_Treatment", "Week_No"]).sum()),
        "note": ("Several readings per plot-week is the design, not a defect; "
                 "the row-level duplicate count above is exact repeats only."),
    }


def _leakage_audit(canonical: pd.DataFrame, w: pd.DataFrame) -> dict:
    """Is the target derived from anything the model is shown?"""
    m = canonical["moisture_pct"]
    corr = {
        "moisture_vs_temp": float(np.corrcoef(m, canonical["temp_c"])[0, 1]),
        "moisture_vs_ph": float(np.corrcoef(m, canonical["ph"])[0, 1]),
        "moisture_vs_ec": float(np.corrcoef(m, canonical["ec_dsm"])[0, 1]),
    }
    return {
        "target": TARGET,
        "target_is_same_column_as_a_feature": TARGET in FEATURES,
        "note": ("The target is the next week's mean of the same quantity the "
                 "model is shown this week. That is the intended forecast task, "
                 "not leakage: the pairing is by week and the split holds out "
                 "whole plots in time order, so no scored pair shares a week "
                 "with a fitted one."),
        "correlation_with_other_fields": {k: round(v, 3) for k, v in corr.items()},
        "sampling_per_plot_week": {
            "min": int(w["n_readings"].min()),
            "median": int(w["n_readings"].median()),
            "max": int(w["n_readings"].max()),
        },
    }


def card() -> dict:
    """Everything the researcher page needs to describe this dataset."""
    raw = read_raw()
    can = load_canonical()
    w = weekly(can)
    X, y, meta, features = supervised(weekly_frame=w)
    weeks = sorted(w["week"].dropna().astype(int).unique().tolist())
    per_series = w.groupby("plot_id")["week"].nunique()
    return {
        "name": NAME,
        "title": CITATION,
        "doi": DOI,
        "licence": LICENCE,
        "published": PUBLISHED,
        "site": SITE_NAME,
        "files": [
            {"file": str(DATA.relative_to(HERE.parent.parent)).replace("\\", "/"),
             "bytes": DATA.stat().st_size, "sha256": _sha256(DATA),
             "derived_from": "2_Soil_Data.xlsx (publisher workbook, sheet 1)"},
        ],
        "rows_read": int(len(raw)),
        "columns_kept_as_canonical": dict(TO_CANONICAL),
        "columns_dropped": DROP_REASONS,
        "groups": {
            "plot_slots": int(raw["Plot_ID"].nunique()),
            "series": int(w["plot_id"].nunique()),
            "group_key": "(Plot_ID, crop)",
            "why": ("Each plot slot holds one cowpea plot and one maize plot, "
                    "so Plot_ID on its own puts two independent series in one "
                    "group and would leak between train and test."),
            "crops": sorted(w["crop"].unique().tolist()),
        },
        "time": {
            "weeks": weeks,
            "first_reading": str(can["ts"].min()),
            "last_reading": str(can["ts"].max()),
            "weeks_per_series_min": int(per_series.min()),
            "weeks_per_series_median": float(per_series.median()),
            "weeks_per_series_max": int(per_series.max()),
            "complete_series": int((per_series == len(weeks)).sum()),
        },
        "missingness": {
            "cells_missing_in_source": int(raw.isna().sum().sum()),
            "impossible_values_dropped": {
                f: int(pd.to_numeric(raw[c], errors="coerce").notna().sum()
                       - can[f].notna().sum())
                for f, c in (("ph", "pH_raw"), ("ec_dsm", "EC_cal_dS_m"),
                             ("moisture_pct", "Moisture_%"), ("temp_c", "Temperature_C"))
            },
            "note": "No cell in the soil sheet is empty; the drops are impossible values.",
        },
        "duplicates": _duplicate_report(raw),
        "task": {
            "kind": "forecast",
            "horizon": "next recorded week",
            "features": features,
            "target": TARGET,
            "pairs": int(len(y)),
            "pairs_note": ("One pair per consecutive recorded week inside a "
                           "series. Weeks are irregular (3-12 with gaps at 7 and "
                           "10), so a pair across a gap spans two calendar weeks."),
        },
        "leakage": _leakage_audit(can, w),
        "defects": [
            "Plot_ID is a treatment-times-replicate slot shared by both crops.",
            "Two crop labels are malformed and were repaired: "
            + ", ".join(f"{a!r} -> {b!r}" for a, b in CROP_ALIASES.items()) + ".",
            "pH_conv exceeds the 0-14 scale (max 54.0) and pH_cal is near-constant.",
            "EC_raw_mS_cm is sensor counts, not mS/cm.",
            "TDS is exactly 500 x EC and salinity about 54.7 x EC: both derived.",
            "The soil sheet's Plot_ID cannot be joined to the crop sheets' "
            "Plot_ID (the farm profile uses a different naming scheme), so the "
            "harvest columns are not reachable from these rows. That is why the "
            "task is a forecast and not a yield model.",
            "No device serial is recorded; node_id is constructed from plot and crop.",
        ],
        "citation": (f"{CITATION}. Mendeley Data, V1. "
                     f"https://doi.org/{DOI}. Licence {LICENCE}."),
    }


def main() -> int:
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(card(), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
