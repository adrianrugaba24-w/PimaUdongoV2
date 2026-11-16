"""Read-only description of the iSDA open soil data export.

Answers the questions the build spec depends on: how many rows carry the target,
which node-sendable features co-occur with it, how much of it is near Mukono, and
how many independent spatial groups a grouped split could use.

    python _smoke/isda/inspect_isda.py
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).parent
RAW = HERE.parent.parent / "data" / "raw"
MUKONO = (0.3547, 32.7475)


def main() -> None:
    df = pd.read_csv(RAW / "iSDA_soil_data.csv", low_memory=False)
    print(f"rows {len(df)}  columns {len(df.columns)}")

    for col in ("carbon_organic", "ph", "electrical_conductivity", "carbon_total",
                "phosphorus_extractable", "potassium_extractable"):
        s = pd.to_numeric(df[col], errors="coerce")
        print(f"  {col:<26} present {s.notna().sum():>6}  "
              f"min {s.min():>9.3f}  median {s.median():>9.3f}  max {s.max():>10.3f}")

    print("\nsources")
    for name, n in df["source"].value_counts().head(12).items():
        print(f"  {name:<28} {n}")

    target = pd.to_numeric(df["carbon_organic"], errors="coerce")
    ph = pd.to_numeric(df["ph"], errors="coerce")
    ec = pd.to_numeric(df["electrical_conductivity"], errors="coerce")
    core = target.notna() & ph.notna()
    print(f"\nrows with target+ph {int(core.sum())}")
    print(f"rows with target+ph+ec {int((core & ec.notna()).sum())}")

    depth = pd.to_numeric(df["horizon_upper"], errors="coerce")
    print("\nhorizon_upper value counts (top 8)")
    for name, n in df["horizon_upper"].value_counts().head(8).items():
        print(f"  {name} -> {n}")

    dup_all = int(df.duplicated().sum())
    dup_xy = int(df.duplicated(subset=["longitude", "latitude"]).sum())
    print(f"\nduplicate rows (all columns) {dup_all}")
    print(f"duplicate coordinate pairs    {dup_xy}")

    lat = pd.to_numeric(df["latitude"], errors="coerce")
    lon = pd.to_numeric(df["longitude"], errors="coerce")
    dist = np.hypot((lat - MUKONO[0]) * 111.32,
                    (lon - MUKONO[1]) * 111.32 * np.cos(np.radians(MUKONO[0])))
    for radius in (25, 50, 100, 200, 400):
        near = dist <= radius
        print(f"within {radius:>4} km of Mukono: {int(near.sum()):>6} rows, "
              f"{int((near & core).sum()):>6} with target+ph, "
              f"{int((near & core & ec.notna()).sum())} with target+ph+ec")

    ug = (lat.between(-1.6, 4.3)) & (lon.between(29.4, 35.1))
    print(f"\nUganda box: {int(ug.sum())} rows, {int((ug & core).sum())} with target+ph, "
          f"{int((ug & core & ec.notna()).sum())} with target+ph+ec")

    # Independent groups: a 0.1 degree cell is about 11 km on a side.
    for step, label in ((0.1, "0.1 deg (~11 km)"), (0.25, "0.25 deg (~28 km)"),
                        (0.5, "0.5 deg (~55 km)")):
        cell = (np.floor(lat / step).astype("Int64").astype(str) + "_"
                + np.floor(lon / step).astype("Int64").astype(str))
        ok = core & lat.notna() & lon.notna()
        sizes = cell[ok].value_counts()
        print(f"\ncells at {label}: {len(sizes)} cells with data, "
              f"{int((sizes >= 3).sum())} with >=3 rows, median {sizes.median():.0f}, "
              f"max {sizes.max()}")

    # Target scale.
    soc_pct = target / 10_000.0
    print(f"\ncarbon_organic as percent: median {soc_pct.median():.3f}  "
          f"p05 {soc_pct.quantile(.05):.3f}  p95 {soc_pct.quantile(.95):.3f}  "
          f"zero rows {int((target == 0).sum())}")

    # Is the target plausibly derived from any feature? Check the two suspects.
    both = target.notna() & pd.to_numeric(df["carbon_total"], errors="coerce").notna()
    if both.any():
        ratio = (pd.to_numeric(df["carbon_total"], errors="coerce")[both]
                 / target[both])
        print(f"carbon_total / carbon_organic: median {ratio.median():.3f}, "
              f"identical rows {int((ratio == 1).sum())}")


if __name__ == "__main__":
    main()
