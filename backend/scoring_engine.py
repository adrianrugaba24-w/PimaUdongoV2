"""The server-side model contract: one reading in, one assessed reading out.

Two shapes of answer come out of `assess`:

* the researcher view, which carries numbers, the interval, the model's validation
  result and the distance between the training rows and the deployment site;
* the farmer view, which carries band words and no numbers at all.

The split is made here, on the server, before anything is serialised, so the farmer
response never contains a value that a page could reveal by accident.

Three things this module refuses to invent:

* the Mukono priors named in the specification are carried as `source: pending`,
  beside the median of the measured data, so a reader can see the disagreement;
* nutrient status is not inferred from the sensors, because the check in
  `ml/artifacts/metrics_report.json` found pH and EC carry essentially no
  information about extractable phosphorus (R2 0.05 +- 0.10 against 10x10 km
  grouped folds);
* the pillar weights (35/35/30) and every window limit are working values with
  `source: pending`, listed in SOURCES_NEEDED.md.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
ARTIFACTS = ROOT / "ml" / "artifacts"
MODEL = ARTIFACTS / "soc_model.joblib"
REPORT = ARTIFACTS / "metrics_report.json"
TABLE = ROOT / "data" / "processed" / "soc_training.csv"

FEATURES = ("ph", "ec_dsm")
SOC = "soc_pct"

# The specification's own weighting.  Recorded as pending rather than presented as
# an agronomic fact: no study behind it has been read yet.
PILLAR_WEIGHTS = {"physical": 0.35, "chemical": 0.35, "biological": 0.30}

# Working windows.  Optimum is scored 100; the score falls linearly to 0 at the
# outer limit.  Each carries where it came from, which today is "the specification"
# and not a paper.
WINDOWS = {
    "moisture_pct": {"low": 8.0, "opt_low": 18.0, "opt_high": 35.0, "high": 50.0,
                     "unit": "percent by volume", "source": "pending",
                     "basis": "root-zone moisture for a loam; working limits from the "
                              "build specification, not from a cited trial"},
    "temp_c": {"low": 5.0, "opt_low": 20.0, "opt_high": 30.0, "high": 45.0,
               "unit": "degrees Celsius", "source": "pending",
               "basis": "root-zone temperature band for microbial activity; working "
                        "limits from the build specification"},
    "ph": {"low": 4.0, "opt_low": 6.0, "opt_high": 7.0, "high": 9.0,
           "unit": "pH units", "source": "pending",
           "basis": "the window in which most nutrients are described as available; "
                    "working limits from the build specification"},
    "ec_dsm": {"low": 0.0, "opt_low": 0.2, "opt_high": 1.2, "high": 4.0,
               "unit": "dS/m", "source": "pending",
               "basis": "an ionic-balance band, above and below which availability is "
                        "described as poorer; working limits from the specification"},
}

# The specification's Mukono figures, kept but labelled.  They cannot be checked
# here: the 30 m service answers {"message":"Jwt is missing","code":401}.
MUKONO_PRIORS = {
    "base_soc_pct": {"value": 2.45, "source": "pending",
                     "basis": "the value given in the build specification for Mukono "
                              "ferralsols; the authenticated 30 m service was not "
                              "queried, so it is unverified"},
    "base_ph": {"value": 5.80, "source": "pending", "basis": "as above"},
    "base_ec_dsm": {"value": 0.35, "source": "pending", "basis": "as above"},
}


class ModelUnavailable(RuntimeError):
    """Raised when the artifacts are missing; the caller turns it into a 503."""


@lru_cache(maxsize=1)
def load() -> tuple[object, dict]:
    missing = [p.name for p in (MODEL, REPORT) if not p.is_file()]
    if missing:
        raise ModelUnavailable(
            f"cannot score: {', '.join(missing)} missing from {ARTIFACTS}. "
            f"Run `python ml/build_dataset.py` then `python ml/train_soc.py`.")
    model = joblib.load(MODEL)
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    return model, report


@lru_cache(maxsize=1)
def _soc_sample() -> np.ndarray:
    """The measured organic-carbon values, read once."""
    return pd.read_csv(TABLE, usecols=[SOC])[SOC].to_numpy(float)


@lru_cache(maxsize=1)
def soc_bands() -> dict:
    """Band edges as terciles of the measured training distribution.

    Using the training distribution means the words on the card are a position
    among the soils this model was fitted on, which is a statement the data can
    support, rather than an agronomic class that would need a citation.
    """
    q1, q2 = (float(v) for v in np.quantile(_soc_sample(), [1 / 3, 2 / 3]))
    return {
        "edges": [round(q1, 4), round(q2, 4)],
        "labels": ["below_third", "middle_third", "upper_third"],
        "basis": "terciles of the measured organic-carbon distribution the model was "
                 "fitted on",
        "source": "defined by this dataset",
        "needs": "an agronomic class boundary would need a citation; none is used",
    }


def _window_score(value: float, w: dict) -> float:
    if value is None:
        return float("nan")
    if w["opt_low"] <= value <= w["opt_high"]:
        return 100.0
    if value < w["opt_low"]:
        span = w["opt_low"] - w["low"]
        return float(np.clip(100.0 * (value - w["low"]) / span, 0.0, 100.0))
    span = w["high"] - w["opt_high"]
    return float(np.clip(100.0 * (w["high"] - value) / span, 0.0, 100.0))


def _mean(values: list[float]) -> float:
    usable = [v for v in values if not np.isnan(v)]
    return float(np.mean(usable)) if usable else float("nan")


def _soc_band(pred: float, width: float, bands: dict) -> dict:
    """Name a band only when the whole interval sits inside it.

    An interval that straddles an edge is reported as unplaced.  Naming the nearer
    band would turn an honest interval into a guess.
    """
    lo, hi = pred - width, pred + width
    e1, e2 = bands["edges"]
    if hi < e1:
        key = "below_third"
    elif lo >= e1 and hi < e2:
        key = "middle_third"
    elif lo >= e2:
        key = "upper_third"
    else:
        key = "cannot_place"
    return {"band": key, "interval_percent": [round(lo, 3), round(hi, 3)],
            "interval_width_percent": round(width, 3),
            "why": ("the interval stays inside one band" if key != "cannot_place"
                    else "the interval crosses a band edge, so no band is named")}


def assess(reading: dict, gate_result: dict | None = None) -> dict:
    """Score one reading.  Never raises on a sensor value; the gate handles those."""
    model, report = load()
    bands = soc_bands()
    width = float(report.get("interval", {}).get("width_mean") or 0.0)

    values = {f: reading.get(f) for f in FEATURES}
    usable = {k: float(v) for k, v in values.items() if v is not None}

    soc = None
    if len(usable) == len(FEATURES):
        x = np.array([[usable["ph"], usable["ec_dsm"]]], dtype=float)
        pred = float(model.predict(x)[0])
        soc = {"predicted_percent": round(pred, 3),
               "interval_width_percent": round(width, 3),
               "beats_baseline": bool(report["verdict"]["beats_baseline"]),
               "validation": {"r2_mean": report["verdict"]["best_r2"],
                              "rmse_mean": report["verdict"]["best_rmse"],
                              "floor_baseline": report["verdict"]["floor_baseline"],
                              "floor_rmse": report["verdict"]["floor_rmse"],
                              "folds": report["verdict"]["folds"],
                              "fold_wins": report["verdict"]["fold_wins"]},
               **_soc_band(pred, width, bands),
               "extrapolation": report["dataset"]["extrapolation_km"],
               "channels_used": list(FEATURES),
               "channels_absent": report["dataset"]["absent_channels"]}

    physical = _mean([_window_score(reading.get("moisture_pct"),
                                    WINDOWS["moisture_pct"]),
                      _window_score(reading.get("temp_c"), WINDOWS["temp_c"])])
    chemical = _mean([_window_score(reading.get("ph"), WINDOWS["ph"]),
                      _window_score(reading.get("ec_dsm"), WINDOWS["ec_dsm"])])

    # Biological pillar: position in the measured distribution, from the model
    # output.  When the model cannot run, the pillar is not scored rather than
    # guessed from the priors.
    if soc is None:
        biological = float("nan")
    else:
        sample = _soc_sample()
        biological = float(np.clip(
            100.0 * float((sample <= soc["predicted_percent"]).mean()), 0.0, 100.0))

    parts = {"physical": physical, "chemical": chemical, "biological": biological}
    weights = {k: PILLAR_WEIGHTS[k] for k in parts if not np.isnan(parts[k])}
    total_weight = sum(weights.values())
    composite = (float(sum(parts[k] * w for k, w in weights.items()) / total_weight)
                 if total_weight else float("nan"))

    return {
        "view": "scored_reading",
        "reading": {k: reading.get(k) for k in
                    ("node_id", "ts", "ph", "ec_dsm", "moisture_pct", "temp_c")},
        "gate": gate_result,
        "pillars": {k: None if np.isnan(v) else round(v, 1) for k, v in parts.items()},
        "pillar_weights": PILLAR_WEIGHTS,
        "composite": None if composite != composite else round(composite, 1),
        "composite_basis": ("weighted position across the three pillars; a position "
                            "among measured soils, not an agronomic rating"),
        "soc": soc,
        "nutrient": {
            "status": "not inferred from the sensors",
            "why": ("pH and EC were tested against measured extractable phosphorus; "
                    + report["nutrient_check"]["verdict"]),
            "evidence": {k: report["nutrient_check"][k]
                         for k in ("rows", "r2_mean", "r2_sd", "baseline_r2_mean")
                         if k in report["nutrient_check"]},
            "rule_only": "the pH and EC windows above describe availability in words; "
                         "they are not a measurement of any nutrient",
        },
        "priors": MUKONO_PRIORS,
        "windows": WINDOWS,
        "bands": bands,
        "model": {
            "beats_baseline": report["verdict"]["beats_baseline"],
            "statement": report["verdict"]["statement"],
            "built_at": report["built_at"],
            "sklearn": report["environment"]["sklearn"],
            "coverage80": report["interval"]["coverage_mean"],
        },
    }


# Plain words for the band keys.  Nothing here carries a number or a unit.
SOC_WORDS = {"below_third": "lower than most of the soils this tool was built beside",
             "middle_third": "middling among the soils this tool was built beside",
             "upper_third": "higher than most of the soils this tool was built beside",
             "cannot_place": "not something this tool can place with confidence"}

PILLAR_WORDS = {"physical": "Soil water and warmth",
                "chemical": "Soil acidity and salt level",
                "biological": "Soil organic matter"}


def for_farmer(assessed: dict) -> dict:
    """The card.  Band words, no numbers, no dosing, no product."""
    pillars = assessed["pillars"]
    scored = {k: v for k, v in pillars.items() if v is not None}

    if not scored:
        headline = "This tool has nothing it can place for this node yet."
    else:
        weakest = min(scored, key=scored.get)
        headline = {
            "physical": "Soil water or warmth is the part furthest from usual here.",
            "chemical": "Soil acidity or salt level is the part furthest from usual here.",
            "biological": "Soil organic matter is the part furthest from usual here.",
        }[weakest]
        if scored[weakest] >= 70:
            headline = "Nothing in this reading sits far from usual."

    soc = assessed.get("soc")
    organic = {
        "label": PILLAR_WORDS["biological"],
        "plain": SOC_WORDS[soc["band"]] if soc else "not placed for this node",
        "note": "A position among the soils this tool was built beside, not a test of "
                "this plot.",
    }

    steps = []
    if assessed["gate"] and assessed["gate"].get("outcome") == "refused":
        steps.append("The probe's numbers cannot be read right now, so the card says "
                     "less than it otherwise would.")
    steps.append("A laboratory soil test is what would settle whether the soil is as "
                 "this tool places it.")
    steps.append("Ask your extension officer which laboratory serves your area.")

    return {
        "view": "hw_farmer",
        "role": "farmer",
        "headline": headline,
        "organic_matter": organic,
        "pillars_in_words": [
            {"label": PILLAR_WORDS["physical"],
             "plain": "scored here" if pillars["physical"] is not None else "not placed"},
            {"label": PILLAR_WORDS["chemical"],
             "plain": "scored here" if pillars["chemical"] is not None else "not placed"},
            {"label": organic["label"], "plain": organic["plain"]},
        ],
        "next_steps": steps,
        "laboratory": ("A laboratory soil test is the only way to know what the soil "
                       "holds."),
        "withheld": [{"what": "a nutrient status",
                      "why": "the field data did not support reading nutrients from "
                             "these probes, so none is given"},
                     {"what": "an amount of anything",
                      "why": "no trial behind this tool tested one, so none is given"}],
        "outcome_note": "This card describes one moment at this node. It is not a soil "
                        "test and it gives no amounts.",
    }


def for_researcher(assessed: dict) -> dict:
    """The same reading with the numbers, the interval and the caveats."""
    out = dict(assessed)
    out["view"] = "hw_researcher"
    out["role"] = "researcher"
    out["farmer_view"] = for_farmer(assessed)
    return out


def metrics_payload() -> dict:
    """What the dashboard's integrity panel reads.  Straight from the artifact."""
    _, report = load()
    card_path = ROOT / "data" / "processed" / "data_card.json"
    card = json.loads(card_path.read_text(encoding="utf-8")) if card_path.is_file() else {}
    return {
        "dataset": report["dataset"],
        "protocol": report["protocol"],
        "verdict": report["verdict"],
        "summary": report["results"]["summary"],
        "controls": report["controls"],
        "interval": report["interval"],
        "noise": report["noise"],
        "nutrient_check": report["nutrient_check"],
        "data_card": card,
        "environment": report["environment"],
        "built_at": report["built_at"],
    }


def describe() -> dict:
    """The engine's vocabulary and provenance, for the researcher page."""
    _, report = load()
    return {
        "pillar_weights": PILLAR_WEIGHTS,
        "pillar_weight_source": "build specification; no citation recorded",
        "windows": WINDOWS,
        "priors": MUKONO_PRIORS,
        "bands": soc_bands(),
        "features": list(FEATURES),
        "channels_absent": report["dataset"]["absent_channels"],
        "verdict": report["verdict"],
        "nutrient_check": report["nutrient_check"],
        "extrapolation": report["dataset"]["extrapolation_km"],
    }
