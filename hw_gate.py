"""The gate: what the node's reading is allowed to become.

Three outcomes, and nothing else:

    out_of_range   a value is possible but outside the band where this project
                   is willing to interpret it (a disconnected probe, a dry pot,
                   a stale calibration).  The reading is stored; no band is named.
    refused        the reading cannot be interpreted at all: it is physically
                   impossible (rejected earlier, so never stored), the probe has
                   frozen or jumped, the calibration is stale, or the timestamp
                   is old.  Stored, flagged, no advice.
    band_named     the reading sits inside the plausible band.  A band is named
                   and, only if the model beat its baseline, a forecast is
                   offered beside it.

Precedence is refused > out_of_range > band_named.  A frozen probe that also
happens to sit inside the band is still a frozen probe.

The pH and EC bands are sourced rules, not learned cuts: they are the published
class boundaries for soil reaction and for soil salinity.  The exact citation for
each is not recorded yet, so every band carries ``source: "pending"`` and the
same three entries appear in SOURCES_NEEDED.md.  The moisture bands are learned:
they are terciles of the readings the model was trained beside, and they say
where a reading sits in that spread, not whether it is enough water for a crop.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import hw_schema

# ---------------------------------------------------------------------------
# Sourced rules
# ---------------------------------------------------------------------------

PH_BANDS = (
    (5.0, "very_strongly_acid"),
    (5.5, "strongly_acid"),
    (6.0, "moderately_acid"),
    (6.5, "slightly_acid"),
    (7.5, "neutral"),
    (8.5, "slightly_alkaline"),
    (float("inf"), "strongly_alkaline"),
)

EC_BANDS = (
    (2.0, "normal"),
    (4.0, "slightly_saline"),
    (8.0, "moderately_saline"),
    (16.0, "strongly_saline"),
    (float("inf"), "very_strongly_saline"),
)

RULE_SOURCE = {
    "ph": ("Soil-reaction classes by pH in water. The boundary values are the "
           "usual class limits; the citation is not recorded yet."),
    "ec_dsm": ("Soil-salinity classes by electrical conductivity of a saturated "
               "paste extract. The boundary values are the usual class limits; "
               "the citation is not recorded yet."),
    "source": "pending",
}

# ---------------------------------------------------------------------------
# Reading-quality thresholds
# ---------------------------------------------------------------------------

FLAT_WINDOW = {"moisture_pct": 3, "ph": 3, "ec_dsm": 4, "temp_c": 4}
FLAT_EPS = {"moisture_pct": 0.05, "ph": 0.02, "ec_dsm": 0.005, "temp_c": 0.05}
JUMP_TOL = {"moisture_pct": 25.0, "ph": 2.0, "ec_dsm": 5.0, "temp_c": 15.0}
JUMP_HOURS = 48          # a jump only counts between readings this close
STALE_CALIBRATION_DAYS = 365
STALE_READING_DAYS = 14

OUTCOMES = ("refused", "band_named", "out_of_range")


# ---------------------------------------------------------------------------
# Bands
# ---------------------------------------------------------------------------


def _rule_band(value: float, table) -> str:
    for cut, key in table:
        if value < cut:
            return key
    return table[-1][1]


def moisture_band(value: float, reading_bands: dict | None) -> dict | None:
    cuts = (reading_bands or {}).get("moisture_pct", {}).get("cuts")
    if not cuts or len(cuts) != 2:
        return None
    low, high = float(cuts[0]), float(cuts[1])
    key = "drier" if value < low else ("wetter" if value > high else "middle")
    return {"key": key, "cuts": [low, high],
            "basis": (reading_bands["moisture_pct"].get("derived_from")),
            "source": "learned"}


# ---------------------------------------------------------------------------
# Quality
# ---------------------------------------------------------------------------


def _parse(ts) -> datetime | None:
    try:
        out = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if out.tzinfo is None:
        out = out.replace(tzinfo=timezone.utc)
    return out


def quality_flags(record: dict, history: list[dict],
                  calibration: dict | None, now: datetime | None = None) -> list[str]:
    """Every reason this reading should not be read as a measurement.

    ``history`` is the node's earlier readings, oldest first.  Only fields the
    node actually sends are checked, and a check that cannot run (not enough
    history) raises nothing - it simply does not fire.
    """
    now = now or datetime.now(timezone.utc)
    flags: list[str] = []

    ts = _parse(record.get("ts"))
    if ts is not None and (now - ts) > timedelta(days=STALE_READING_DAYS):
        flags.append("stale_reading")

    same_ts = [h for h in history if str(h.get("ts")) == str(record.get("ts"))]
    if same_ts:
        flags.append("duplicate_timestamp")

    if calibration is None:
        flags.append("no_calibration_record")
    else:
        when = _parse(calibration.get("recorded_on"))
        if when is not None and (now - when) > timedelta(
                days=STALE_CALIBRATION_DAYS):
            flags.append("stale_calibration")

    recent = history[-max(FLAT_WINDOW.values()):] if history else []
    for field in hw_schema.NUMERIC_FIELDS:
        value = record.get(field)
        if value is None:
            continue
        window = FLAT_WINDOW[field]
        series = [h[field] for h in recent[-window + 1:]
                  if h.get(field) is not None] + [float(value)]
        if len(series) >= window:
            spread = max(series) - min(series)
            if spread <= FLAT_EPS[field]:
                flags.append(f"frozen:{field}")
        prev = recent[-1].get(field) if recent else None
        prev_ts = _parse(recent[-1].get("ts")) if recent else None
        if prev is not None and ts is not None and prev_ts is not None:
            if abs((ts - prev_ts).total_seconds()) <= JUMP_HOURS * 3600:
                if abs(float(value) - float(prev)) > JUMP_TOL[field]:
                    flags.append(f"jump:{field}")
    return flags


def _edge(values: dict, reading_bands: dict | None) -> dict | None:
    """Which field sits closest to a boundary that would change the answer.

    Distances are divided by the field's plausible span so that a 0.2 pH step
    and a 0.2 point of soil water can be compared.  This is the number the
    farmer card turns into "close to the line" or "well inside".
    """
    best = None
    for field, table in (("ph", PH_BANDS), ("ec_dsm", EC_BANDS)):
        value = values.get(field)
        if value is None:
            continue
        low, high = hw_schema.FIELDS[field].plausible
        span = high - low
        if span <= 0:
            continue
        bounds = [cut for cut, _ in table if cut != float("inf")] + [low, high]
        gap = min(abs(float(value) - b) for b in bounds)
        score = gap / span
        if best is None or score < best["score"]:
            best = {"field": field, "unit": hw_schema.FIELDS[field].unit,
                    "distance": round(gap, 4), "score": score}
    mb = (reading_bands or {}).get("moisture_pct", {}).get("cuts")
    value = values.get("moisture_pct")
    if mb and value is not None and len(mb) == 2:
        low, high = hw_schema.FIELDS["moisture_pct"].plausible
        gap = min(abs(float(value) - float(c)) for c in mb)
        score = gap / (high - low)
        if best is None or score < best["score"]:
            best = {"field": "moisture_pct", "unit": "%",
                    "distance": round(gap, 4), "score": score}
    if best is None:
        return None
    return {k: v for k, v in best.items() if k != "score"}


# ---------------------------------------------------------------------------
# The gate itself
# ---------------------------------------------------------------------------


def gate(record: dict, history: list[dict] | None = None,
         calibration: dict | None = None,
         reading_bands: dict | None = None,
         now: datetime | None = None) -> dict:
    """Decide what this reading is allowed to become."""
    flags = quality_flags(record, history or [], calibration, now=now)
    outside = hw_schema.outside_plausible(record)

    bands: dict[str, dict] = {}
    if record.get("ph") is not None:
        bands["ph"] = {"key": _rule_band(float(record["ph"]), PH_BANDS),
                       "source": "pending", "basis": RULE_SOURCE["ph"]}
    if record.get("ec_dsm") is not None:
        bands["ec_dsm"] = {"key": _rule_band(float(record["ec_dsm"]), EC_BANDS),
                           "source": "pending", "basis": RULE_SOURCE["ec_dsm"]}
    mb = moisture_band(float(record.get("moisture_pct") or 0.0), reading_bands)
    if mb is not None:
        bands["moisture_pct"] = mb

    if flags:
        outcome = "refused"
    elif outside:
        outcome = "out_of_range"
    elif bands:
        outcome = "band_named"
    else:
        outcome = "refused"
        flags = ["no_bands_available"]

    return {
        "outcome": outcome,
        "flags": flags,
        "out_of_range_fields": outside,
        "bands": bands if outcome != "refused" else {},
        "edge": _edge(record, reading_bands) if outcome != "refused" else None,
        "advice_withheld": outcome != "band_named",
        "precedence": ["refused", "out_of_range", "band_named"],
    }


def _band_table(table) -> list[dict]:
    """A rule table as JSON: the open-ended last band has no upper limit."""
    return [{"below": None if cut == float("inf") else cut, "key": key}
            for cut, key in table]


def describe() -> dict:
    """The gate's vocabulary, for the researcher page."""
    return {
        "outcomes": list(OUTCOMES),
        "precedence": ["refused", "out_of_range", "band_named"],
        "quality_checks": {
            "frozen": {"window": FLAT_WINDOW, "tolerance": FLAT_EPS},
            "jump": {"tolerance": JUMP_TOL, "hours": JUMP_HOURS},
            "stale_calibration_days": STALE_CALIBRATION_DAYS,
            "stale_reading_days": STALE_READING_DAYS,
        },
        "rules": {"ph": _band_table(PH_BANDS),
                  "ec_dsm": _band_table(EC_BANDS),
                  "source": RULE_SOURCE},
        "plausible": {f.name: list(f.plausible) for f in hw_schema.FIELDS.values()},
        "physical": {f.name: list(f.physical) for f in hw_schema.FIELDS.values()},
    }
