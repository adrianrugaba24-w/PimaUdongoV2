"""Build the SOC training table from the iSDA open soil data export.

The specification asked for an iSDAsoil table of East African soil properties with
`ph_h2o`, `ec_ds_m`, `moisture_vwc`, `temp_c`, `clay_pct`, `bulk_density` and an
`soc_pct` target.  What the open table actually contains decides what this script
can honestly produce:

    source              rows    measured OC   measured EC   moisture   temperature
    afsis_wetchem       2157       2157          2109           0            0
    afsis_spectral     47068      47068*            0           0            0

    * predicted from spectra, not measured.

So the usable training rows are the 2,157 wet-chemistry rows, and the node
features that exist in them are `ph` and `electrical_conductivity`.  Moisture and
temperature have no measured values anywhere in the file, and clay and bulk
density are not columns at all.  Everything dropped is listed in the data card
with its reason.

Two data defects are recorded rather than silently repaired:

1. The published metadata labels `carbon_organic` in mg/kg.  Its values are only
   self-consistent as g/kg: the median is 7.16 and the maximum is 310, which is
   0.72 % and 31 % of dry mass.  Read as mg/kg those would be 0.0007 % and
   0.03 %, below the detection limit of any combustion method.  Percent is
   computed as value / 10, and the conversion is stated in the card.
2. The repository declares no licence.  The upstream page describes the data as
   open; redistribution is recorded in SOURCES_NEEDED.md as needing confirmation.

    python ml/build_dataset.py
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw" / "iSDA_soil_data.csv"
OUT_DIR = ROOT / "data" / "processed"
TABLE = OUT_DIR / "soc_training.csv"
CARD = OUT_DIR / "data_card.json"

# The measured subset.  `afsis_spectral` rows carry an OC value produced by a
# spectra model, so they are not labels; using them would mean fitting the
# relationship between two predictions.
MEASURED_SOURCE = "afsis_wetchem"

# Physical plausibility, as the specification sets it.  Rows outside are dropped
# and counted, never clipped, so the drop is visible in the card.
BOUNDS = {"ph": (3.0, 9.0), "ec_dsm": (0.0, 10.0), "soc_pct": (0.01, 40.0)}

# 0.25 degrees is about 28 km on a side at this latitude.  A cell is the grouping
# unit for cross-validation: samples this close share climate, parent material and
# land use, so a random split would leak between train and test.
CELL_DEG = 0.25

# g/kg to percent.  See the module docstring for why g/kg is the reading taken.
KG_PER_G = 10.0

COLUMNS_KEPT = {
    "longitude": "decimal degrees, from the export",
    "latitude": "decimal degrees, from the export",
    "horizon_upper": "cm, top of sampled layer",
    "horizon_lower": "cm, bottom of sampled layer",
    "ph": "pH in 1:1 soil-water suspension, node channel",
    "electrical_conductivity": "dS/m saturation extract, node channel",
    "carbon_organic": "g/kg as published values, converted to percent",
}

COLUMNS_DROPPED = {
    "carbon_total": "near-copy of the target (median ratio 1.038, 4964 identical "
                    "rows), so it would hand the model its own answer",
    "start_date/end_date": "survey window, not a measurement; a date is not a feature "
                           "the node sends",
    "source": "provenance, constant after filtering",
    "nitrogen_total": "not measured by the node, and present in only 1 row here",
    "phosphorus_extractable": "Mehlich-3 extraction, not measurable by the node; kept "
                              "in the auxiliary file for the nutrient-availability check",
    "potassium_extractable": "Mehlich-3 extraction, not measurable by the node",
    "aluminium/boron/calcium/copper/iron/magnesium/manganese/sodium/sulphur/zinc": "not "
        "measurable by the node and not used by any rule in this build",
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build() -> dict:
    df = pd.read_csv(RAW, low_memory=False)
    total_rows = len(df)
    source_counts = df["source"].value_counts().to_dict()

    measured = df[df["source"] == MEASURED_SOURCE].copy()
    n_measured = len(measured)

    for col in ("ph", "electrical_conductivity", "carbon_organic"):
        measured[col] = pd.to_numeric(measured[col], errors="coerce")

    # Percent.  Divided, not multiplied: see the docstring.
    measured["soc_pct"] = measured["carbon_organic"] / KG_PER_G
    measured = measured.rename(columns={"electrical_conductivity": "ec_dsm"})

    missing = measured[["ph", "ec_dsm", "soc_pct"]].isna().sum().to_dict()
    complete = measured.dropna(subset=["ph", "ec_dsm", "soc_pct"]).copy()
    n_complete = len(complete)

    # Bounds.  Counted per rule so the card can say which rule cost what.
    drops: dict[str, int] = {}
    keep = pd.Series(True, index=complete.index)
    for name, (low, high) in BOUNDS.items():
        bad = ~complete[name].between(low, high)
        drops[name] = int(bad.sum())
        keep &= ~bad
    filtered = complete[keep].copy()

    # Spatial cell and depth band.
    lat = pd.to_numeric(filtered["latitude"], errors="coerce")
    lon = pd.to_numeric(filtered["longitude"], errors="coerce")
    filtered["cell_id"] = (np.floor(lat / CELL_DEG).astype(int).astype(str) + "_"
                           + np.floor(lon / CELL_DEG).astype(int).astype(str))
    filtered["depth_band"] = np.where(
        pd.to_numeric(filtered["horizon_upper"], errors="coerce") >= 10,
        "20-50", "0-20")

    duplicates = int(filtered.duplicated(
        subset=["longitude", "latitude", "horizon_upper", "horizon_lower"]).sum())

    out = filtered[["longitude", "latitude", "cell_id", "depth_band",
                    "horizon_upper", "horizon_lower",
                    "ph", "ec_dsm", "soc_pct", "phosphorus_extractable"]].copy()
    out = out.reset_index(drop=True)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out.to_csv(TABLE, index=False)

    soc = out["soc_pct"]
    cells = out["cell_id"].value_counts()
    d = np.hypot((lat - 0.3547) * 111.32,
                 (lon - 32.7475) * 111.32 * np.cos(np.radians(0.3547)))
    card = {
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": {
            "file": "data/raw/iSDA_soil_data.csv",
            "origin": "https://github.com/iSDA-Africa/open-soil-data",
            "page": "https://isda-africa.com/isdasoil/open-soil-data/",
            "sha256": _sha256(RAW),
            "bytes": RAW.stat().st_size,
            "licence": "none declared in the repository; the upstream page calls the "
                       "data open. Confirmation of the terms is outstanding.",
        },
        "rows": {
            "in_file": total_rows,
            "by_source": source_counts,
            "measured_subset": n_measured,
            "with_target_and_both_features": n_complete,
            "after_bounds": len(out),
            "dropped_by_rule": drops,
            "duplicate_location_and_depth": duplicates,
        },
        "target": {
            "name": "soc_pct",
            "definition": "carbon_organic / 10, i.e. g/kg to percent",
            "unit_note": "the published metadata says mg/kg; the values are only "
                         "self-consistent as g/kg (median 7.16, max 310). Read as mg/kg "
                         "the median would be 0.0007 %, below detection.",
            "median": round(float(soc.median()), 4),
            "p05": round(float(soc.quantile(0.05)), 4),
            "p95": round(float(soc.quantile(0.95)), 4),
            "min": round(float(soc.min()), 4),
            "max": round(float(soc.max()), 4),
        },
        "features_kept": {
            "ph": COLUMNS_KEPT["ph"],
            "ec_dsm": COLUMNS_KEPT["electrical_conductivity"],
        },
        "features_absent": {
            "moisture_pct": "no moisture column exists anywhere in the export, so the "
                            "node's moisture channel has no labelled training data",
            "temp_c": "no temperature column exists anywhere in the export",
            "clay_pct": "not a column in the export; the 30 m grid that carries it is "
                        "behind an authenticated API this build has no key for",
            "bulk_density": "not a column in the export either; it is carried by the "
                            "same authenticated 30 m grid, so no measured value can be "
                            "joined to a training row",
        },
        "columns_dropped": COLUMNS_DROPPED,
        "grouping": {
            "cell_deg": CELL_DEG,
            "cells": int(cells.size),
            "cells_with_3_or_more": int((cells >= 3).sum()),
            "largest_cell": int(cells.max()),
            "why": "spatial blocking; samples inside one cell share climate, parent "
                   "material and land use, so a random row split leaks",
        },
        "distance_from_mukono_km": {
            "note": "distance from the training rows to the deployment site at "
                    "0.3547 N, 32.7475 E, so the extrapolation is quantified",
            "median": round(float(d.median()), 1),
            "min": round(float(d.min()), 1),
            "within_200_km": int((d <= 200).sum()),
            "within_500_km": int((d <= 500).sum()),
        },
        "bbox": {
            "lat_min": round(float(lat.min()), 4), "lat_max": round(float(lat.max()), 4),
            "lon_min": round(float(lon.min()), 4), "lon_max": round(float(lon.max()), 4),
        },
        "table": {"file": "data/processed/soc_training.csv",
                  "sha256": _sha256(TABLE), "rows": len(out),
                  "columns": list(out.columns)},
    }

    CARD.write_text(json.dumps(card, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    return card


def main() -> int:
    card = build()
    print(json.dumps({k: card[k] for k in ("rows", "target", "grouping",
                                           "distance_from_mukono_km")}, indent=2))
    print(f"wrote {TABLE.relative_to(ROOT)} and {CARD.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
