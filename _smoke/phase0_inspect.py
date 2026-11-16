"""Phase 0, read-only: describe a candidate dataset workbook.

Locates the real header row inside a sheet that carries merged banner rows, then
reports the things the feasibility check asks for: columns, rows, independent
groups, time span, missingness, duplicate rows and suspicious equalities that
would mean a column is derived from another.

It changes nothing and writes nothing.

    python _smoke/phase0_inspect.py <workbook> [sheet ...]
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")

# A header row is the row that names the identifiers the data dictionary lists.
HEADER_HINTS = ("Plot_ID", "Week_No", "SSN", "date", "Date", "timestamp")
GROUP_HINTS = ("Plot_ID", "node_id", "site_id")
TIME_HINTS = ("Week_No", "Data_TimeStamp", "Obs_Date", "date", "time")


def find_header(raw: pd.DataFrame) -> int:
    for i in range(min(12, len(raw))):
        cells = [str(v) for v in raw.iloc[i].tolist()]
        if sum(any(h == c for h in HEADER_HINTS) for c in cells) >= 1:
            return i
    return 0


def describe_sheet(xl: pd.ExcelFile, sheet: str) -> None:
    raw = pd.read_excel(xl, sheet_name=sheet, header=None)
    h = find_header(raw)
    d = raw.iloc[h + 1:].copy()
    d.columns = [str(c).strip() for c in raw.iloc[h].tolist()]
    d = d.dropna(how="all")
    # Excel repeats a merged section label in one cell; drop the unnamed columns
    # only when they are entirely empty.
    d = d.loc[:, ~(d.columns.str.startswith("Unnamed") & d.isna().all())]
    print(f"\n=== {sheet}  header row {h}  rows {len(d)}  cols {len(d.columns)}")
    print("  columns:", list(d.columns))
    for hint in GROUP_HINTS:
        if hint in d.columns:
            n = d[hint].nunique(dropna=True)
            print(f"  groups by {hint}: {n}")
            if n <= 40:
                print("   ", sorted(d[hint].dropna().astype(str).unique().tolist()))
            break
    for hint in TIME_HINTS:
        if hint in d.columns:
            v = d[hint]
            print(f"  {hint}: n_unique {v.nunique()}  first {v.iloc[0]!r}  last {v.iloc[-1]!r}")
            break
    miss = d.isna().sum()
    miss = miss[miss > 0]
    print("  missing cells:", "none" if miss.empty else "")
    if not miss.empty:
        for c, n in miss.items():
            print(f"    {c}: {int(n)} / {len(d)} ({n / len(d):.1%})")
    print(f"  duplicate full rows: {int(d.duplicated().sum())}")
    gcols = [c for c in GROUP_HINTS if c in d.columns]
    tcols = [c for c in TIME_HINTS if c in d.columns]
    if gcols and tcols:
        k = [gcols[0], tcols[0]]
        print(f"  duplicate on {k}: {int(d.duplicated(subset=k).sum())}")
        per = d.groupby(k).size()
        print(f"  readings per {k}: min {per.min()} median {per.median():.0f} max {per.max()}")
    # Cells are text in this workbook, so numeric coercion is reported, not assumed.
    num = d.apply(pd.to_numeric, errors="coerce")
    failed = {c: int(d[c].notna().sum() - num[c].notna().sum())
              for c in d.columns if int(d[c].notna().sum() - num[c].notna().sum()) > 0}
    print(f"  columns stored as text that needed coercion: {failed or 'none'}")
    num = num.loc[:, num.notna().any()]
    cols = list(num.columns)
    for i, a in enumerate(cols):
        for b in cols[i + 1:]:
            x, y = num[a], num[b]
            ok = x.notna() & y.notna() & (x != 0)
            if ok.sum() < 20:
                continue
            ratio = (y[ok] / x[ok])
            if ratio.std() < 1e-6:
                print(f"  derived pair: {b} = {ratio.mean():.6g} x {a}  (n={int(ok.sum())})")
    print("  numeric summary:")
    print(num.describe().T[["count", "mean", "min", "50%", "max"]].to_string())


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    path = Path(argv[0])
    xl = pd.ExcelFile(path)
    sheets = argv[1:] or xl.sheet_names
    print(f"FILE {path.name}  sheets={xl.sheet_names}")
    for s in sheets:
        describe_sheet(xl, s)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
