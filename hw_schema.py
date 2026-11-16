"""The canonical sensor schema: exactly the six fields the node sends.

    {node_id, ts, ph, ec_dsm, moisture_pct, temp_c}

Everything downstream - the ingest endpoint, the readings store, the training
set, the farmer card - speaks this shape and nothing else.  A dataset that does
not carry one of these six fields cannot be used for training; a dataset column
that is not one of these six is not a feature of the node and is not used.

Two kinds of bound live here, and they are deliberately different:

  physical   a value outside this range cannot have come from a working probe.
             It is rejected at the door and never stored.
  plausible  a value outside this range is possible but the probe or the site
             is suspect (a disconnected lead, a dry pot, a stale calibration).
             It is stored, flagged, and the gate answers "out of range" rather
             than naming a band.

The plausible bands are engineering judgements, not measurements of this
project's fields.  Each entry carries the basis it rests on; where that basis
is a published figure the entry names it, and where the basis is a convention
that still needs a citation it says so and the gap is listed in
SOURCES_NEEDED.md.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Fields
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Field:
    name: str
    unit: str
    label: str                       # plain words for the farmer card
    physical: tuple[float, float]    # impossible outside this
    plausible: tuple[float, float]   # suspect outside this
    basis: str                       # where the numbers come from


FIELDS: dict[str, Field] = {
    "ph": Field(
        name="ph", unit="pH units", label="Soil acidity",
        physical=(0.0, 14.0), plausible=(3.0, 10.0),
        basis=("pH is defined on the 0-14 scale. The plausible band is the "
               "range agricultural soils occupy; the correct citation for it "
               "is not yet recorded (SOURCES_NEEDED.md)."),
    ),
    "ec_dsm": Field(
        name="ec_dsm", unit="dS/m", label="Soil salt level",
        physical=(0.0, 60.0), plausible=(0.0, 20.0),
        basis=("Sea water is about 50 dS/m, so a soil reading above 60 cannot "
               "be a soil reading. The plausible ceiling of 20 dS/m is the "
               "high end of saturated-paste extract values; the citation is "
               "not yet recorded (SOURCES_NEEDED.md)."),
    ),
    "moisture_pct": Field(
        name="moisture_pct", unit="%", label="Soil water",
        physical=(0.0, 100.0), plausible=(2.0, 75.0),
        basis=("Volumetric water content cannot leave 0-100%. A reading of 0% "
               "is an open circuit rather than dry soil, and above about 75% "
               "the probe is in water rather than soil."),
    ),
    "temp_c": Field(
        name="temp_c", unit="degC", label="Soil warmth",
        physical=(-40.0, 90.0), plausible=(-5.0, 55.0),
        basis=("The probe's own operating limits are -40 to 90 degC; soil at a "
               "0-20 cm depth in the study region stays inside -5 to 55 degC."),
    ),
}

# The node's payload, in the order it is documented to the field team.
CANONICAL_FIELDS: tuple[str, ...] = ("node_id", "ts", "ph", "ec_dsm",
                                     "moisture_pct", "temp_c")
NUMERIC_FIELDS: tuple[str, ...] = ("ph", "ec_dsm", "moisture_pct", "temp_c")

# Columns the adapter adds so that a dataset can be grouped and ordered.  They
# are not node readings and are never model features.
CONTEXT_FIELDS: tuple[str, ...] = ("plot_id", "site_id", "time")


def is_canonical(columns: Iterable[str]) -> bool:
    """True when a frame carries every field the node sends."""
    have = set(columns)
    return all(f in have for f in CANONICAL_FIELDS)


# ---------------------------------------------------------------------------
# Reading a payload
# ---------------------------------------------------------------------------


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            value = float(text)
        except ValueError:
            return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out


def parse_ts(value: Any) -> str | None:
    """ISO-8601 timestamp, UTC, or None when it cannot be read."""
    if value is None or isinstance(value, bool):
        return None
    try:
        ts = pd.Timestamp(value)
    except (ValueError, TypeError, OverflowError):
        return None
    if ts is pd.NaT:
        return None
    if ts.tzinfo is None:
        return ts.isoformat()
    return ts.tz_convert("UTC").isoformat()


def check_payload(payload: dict) -> tuple[dict, list[str]]:
    """Split a posted payload into a clean record and a list of problems.

    Problems are short codes, never prose: ``missing:ph``, ``bad:temp_c``,
    ``impossible:moisture_pct``.  An empty list means the reading may be
    stored.  The caller turns problems into a 422; nothing here raises, so the
    endpoint can report every problem in one reply instead of one at a time.
    """
    record: dict[str, Any] = {}
    problems: list[str] = []

    node_id = payload.get("node_id")
    node_id = str(node_id).strip() if node_id is not None else ""
    if not node_id:
        problems.append("missing:node_id")
    else:
        record["node_id"] = node_id

    ts = parse_ts(payload.get("ts"))
    if ts is None:
        problems.append("missing:ts" if payload.get("ts") in (None, "") else "bad:ts")
    else:
        record["ts"] = ts

    for name in NUMERIC_FIELDS:
        raw = payload.get(name)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            problems.append(f"missing:{name}")
            continue
        value = _to_float(raw)
        if value is None:
            problems.append(f"bad:{name}")
            continue
        if not np.isfinite(value):
            problems.append(f"bad:{name}")
            continue
        low, high = FIELDS[name].physical
        if not (low <= value <= high):
            problems.append(f"impossible:{name}")
            continue
        record[name] = value

    # Provenance, not a reading: a simulated run must stay separable from field
    # data once it is in the store, because a retrain reads the store as it is.
    if payload.get("simulated") in (True, 1, "1", "true", "True", "yes"):
        record["simulated"] = True

    return record, problems


def outside_plausible(record: dict) -> list[str]:
    """Which numeric fields sit outside their plausible band, if any."""
    out = []
    for name in NUMERIC_FIELDS:
        value = record.get(name)
        if value is None:
            continue
        low, high = FIELDS[name].plausible
        if not (low <= value <= high):
            out.append(name)
    return out


def canonical_frame(records: Iterable[dict]) -> pd.DataFrame:
    """Records -> a frame in canonical order, numerics coerced to float."""
    rows = list(records)
    if not rows:
        return pd.DataFrame(columns=list(CANONICAL_FIELDS) + list(CONTEXT_FIELDS))
    df = pd.DataFrame(rows)
    for name in NUMERIC_FIELDS:
        if name in df.columns:
            df[name] = pd.to_numeric(df[name], errors="coerce").astype(float)
        else:
            df[name] = np.nan
    if "ts" in df.columns:
        df["ts"] = pd.to_datetime(df["ts"], errors="coerce", utc=True).dt.tz_convert(None)
    lead = [c for c in CANONICAL_FIELDS if c in df.columns]
    tail = [c for c in df.columns if c not in lead]
    return df[lead + tail]


# ---------------------------------------------------------------------------
# Description, for the dataset card and the researcher page
# ---------------------------------------------------------------------------


def describe() -> dict:
    """The schema as JSON, so a page can print it without importing pandas."""
    return {
        "fields": [
            {
                "name": f.name, "unit": f.unit, "label": f.label,
                "physical": list(f.physical), "plausible": list(f.plausible),
                "basis": f.basis,
            }
            for f in FIELDS.values()
        ],
        "canonical": list(CANONICAL_FIELDS),
        "context_only": list(CONTEXT_FIELDS),
        "note": ("A dataset column outside these six is not sent by the node "
                 "and is not used for training."),
    }
