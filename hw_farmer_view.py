"""The two server-built views: what a farmer sees, and what a researcher sees.

Farmer card
    One headline, the four readings as plain labels with a position, a trust
    meter, one next step, crop guidance, and the laboratory referral line.

    It carries no number with a unit, no technical word, no product, no dose and
    no field operation.  A value is turned into words before it leaves this
    module: the card says "less water than usual", never "9.2 %".  That is not
    decoration - a bare number invites the reader to treat it as an instruction,
    and this project has not run the trial that would license an instruction.

    A forecast appears only when the training run found that the model beats its
    baseline.  On this dataset it does not, so the card states that the trial did
    not support a forecast and shows the interpretation instead.

Researcher view
    The dataset card, the task and its baseline comparison, the grouped folds,
    the label-shuffle result, the reading-quality log, the node calibration log,
    the gate vocabulary and the bundle hashes.  Technical words belong here and
    only here.
"""
from __future__ import annotations

from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Words
# ---------------------------------------------------------------------------

HEADLINES = {
    "drier": "The soil here holds less water than usual.",
    "wetter": "The soil here holds more water than usual.",
    "middle": "The soil water here sits in the middle of what this tool knows.",
    "acid": "The soil here is on the acid side.",
    "alkaline": "The soil here is on the alkaline side.",
    "neutral": "The soil here is neither acid nor alkaline.",
    "salty": "The soil here holds more salt than most soils do.",
}

TRUST = {
    "firm": {"icon": "\u2714", "words": "Firm: several numbers from this node agree with each other."},
    "fair": {"icon": "\u2022", "words": "Fair: there is little history for this node yet."},
    "thin": {"icon": "!", "words": "Thin: one part of what this node sent is outside the soil range this tool works in."},
    "none": {"icon": "?", "words": "Nothing to stand on: the latest numbers cannot be used as they stand."},
}

REFUSED_HEADLINE = "The latest numbers from this node cannot be used yet."

REFUSED_REASONS = {
    "frozen": ("The probe has been sending the same value over and over, so it "
               "may not be touching soil."),
    "jump": ("One value moved further between two numbers than soil can move, "
             "so the probe may have been lifted or knocked."),
    "stale_calibration": ("The probe has not been checked against a standard "
                          "for a long time."),
    "no_calibration_record": ("This node has never been checked against a "
                              "standard, so its numbers cannot be trusted yet."),
    "no_readings": "This node has not sent anything yet.",
    "stale_reading": "This node has not sent anything recent.",
    "duplicate_timestamp": ("The node sent the same moment twice, so only the "
                            "first of the two can be used."),
    "no_bands_available": "This tool has no bands for this soil yet.",
}

OUT_OF_RANGE_HEADLINE = "One of the numbers is outside what this tool can read."

NEXT_STEPS = {
    "firm": ("A laboratory soil test is what would settle whether the soil is as "
             "this tool places it."),
    "fair": ("A second set of numbers from the same spot in a few days is what "
             "would make this one worth more."),
    "thin": ("A laboratory soil test is what would settle this, because what the "
             "probe sent sits at the edge of what it can tell apart."),
    "none": ("A check of the probe and a laboratory soil test are what would make "
             "this node's words usable."),
}

LABORATORY = ("A laboratory soil test is the only way to know what the soil "
              "holds. Ask your extension officer which laboratory serves your "
              "area.")

NO_FORECAST = ("The field trial did not show that this tool can say what next "
               "week holds, so no forecast is shown.")

# Crop cycle, per crop.  A crop this table does not list gets no guidance and a
# line saying so, rather than a guess.
CROPS = {
    "cowpea": {
        "cycle": "annual",
        "text": ("Cowpea is an annual crop: it is sown, harvested and sown again "
                 "within one season, so what the soil held before sowing matters "
                 "for it."),
        "source": "LSACROFT crop record, cowpea sheet (Mendeley Data, DOI 10.17632/3wzp9nz3fh.1)",
        "source_status": "recorded",
    },
    "maize": {
        "cycle": "annual",
        "text": ("Maize is an annual crop: it is sown, harvested and sown again "
                 "within one season, so what the soil held before sowing matters "
                 "for it."),
        "source": "LSACROFT crop record, maize sheet (Mendeley Data, DOI 10.17632/3wzp9nz3fh.1)",
        "source_status": "recorded",
    },
}
CROP_ABSENT = ("This tool has no crop guidance recorded for this crop yet, so "
               "it says nothing about the crop.")

PERENNIAL_NOTE = ("A crop that stays in the ground across seasons is read "
                  "differently from an annual one; that guidance is not recorded "
                  "here yet.")

ACID_BANDS = ("very_strongly_acid", "strongly_acid", "moderately_acid",
              "slightly_acid")
ALKALINE_BANDS = ("slightly_alkaline", "strongly_alkaline")
SALTY_BANDS = ("slightly_saline", "moderately_saline", "strongly_saline",
               "very_strongly_saline")

FIELD_LABELS = {
    "moisture_pct": "Soil water",
    "ph": "Soil acidity",
    "ec_dsm": "Soil salt level",
    "temp_c": "Soil warmth",
}

MOISTURE_WORDS = {"drier": "less than usual", "middle": "about usual",
                  "wetter": "more than usual"}


def _band_words(field: str, band: dict) -> str:
    key = band.get("key")
    if field == "moisture_pct":
        return MOISTURE_WORDS.get(key, "not placed")
    if field == "ph":
        if key in ACID_BANDS:
            return "on the acid side"
        if key in ALKALINE_BANDS:
            return "on the alkaline side"
        return "about neutral"
    if field == "ec_dsm":
        return "higher than most soils" if key in SALTY_BANDS else "about usual"
    if field == "temp_c":
        return "not interpreted here"
    return "not placed"


# ---------------------------------------------------------------------------
# The farmer card
# ---------------------------------------------------------------------------


def _headline(gate_result: dict) -> str:
    if gate_result["outcome"] == "refused":
        return REFUSED_HEADLINE
    if gate_result["outcome"] == "out_of_range":
        return OUT_OF_RANGE_HEADLINE
    bands = gate_result.get("bands", {})
    key = bands.get("moisture_pct", {}).get("key")
    if key in HEADLINES:
        return HEADLINES[key]
    ph = bands.get("ph", {}).get("key")
    if ph in ACID_BANDS:
        return HEADLINES["acid"]
    if ph in ALKALINE_BANDS:
        return HEADLINES["alkaline"]
    if ph == "neutral":
        return HEADLINES["neutral"]
    if bands.get("ec_dsm", {}).get("key") in SALTY_BANDS:
        return HEADLINES["salty"]
    return "The soil here sits inside the range this tool knows."


def _trust(gate_result: dict, history: list[dict]) -> str:
    if gate_result["outcome"] == "refused":
        return "none"
    if gate_result["outcome"] == "out_of_range":
        return "thin"
    usable = [h for h in history if h.get("outcome") == "band_named"]
    return "firm" if len(usable) >= 3 else "fair"


def _reasons(gate_result: dict) -> list[str]:
    seen, out = set(), []
    for flag in gate_result.get("flags", []):
        kind = flag.split(":")[0]
        words = REFUSED_REASONS.get(kind)
        if words and words not in seen:
            seen.add(words)
            out.append(words)
    return out


def build(gate_result: dict, reading: dict, history: list[dict],
          bundle: dict, crop: str | None = None) -> dict:
    """The farmer payload.  Every string here is scanned by the test suite."""
    level = _trust(gate_result, history)
    bands = gate_result.get("bands", {})

    shown = []
    for field in ("moisture_pct", "ph", "ec_dsm", "temp_c"):
        if reading.get(field) is None:
            continue
        band = bands.get(field)
        shown.append({
            "label": FIELD_LABELS[field],
            # A field the gate does not band is said to be uninterpreted rather
            # than "not placed", which would read as a missing answer.
            "plain": _band_words(field, band) if band else "not interpreted here",
            "note": ("A position among the soils this tool was built beside, "
                     "not a test of this plot."),
        })

    crop_key = (crop or "").strip().lower()
    guide = CROPS.get(crop_key)
    crop_block = {
        "name": crop_key or "not recorded",
        "cycle": guide["cycle"] if guide else "not recorded",
        "text": guide["text"] if guide else CROP_ABSENT,
        "source": guide["source"] if guide else "not recorded",
        "source_status": guide["source_status"] if guide else "pending",
        "perennial_note": PERENNIAL_NOTE,
    }

    forecast = None
    if bundle.get("beats_baseline"):
        forecast = {
            "text": ("The trial found that this tool can say something about the "
                     "water next week, and that is shown on the researcher page."),
            "interval": bundle.get("meta", {}).get("interval", {}).get(
                "halfwidth_80_mean"),
        }

    return {
        "schema_version": 1,
        "view": "hw_farmer",
        "role": "farmer",
        "headline": _headline(gate_result),
        "withheld": _reasons(gate_result),
        "readings": shown,
        "trust": {"level": level, "icon": TRUST[level]["icon"],
                  "words": TRUST[level]["words"]},
        "next_step": NEXT_STEPS[level],
        "crop": crop_block,
        "laboratory": LABORATORY,
        "forecast": forecast,
        "forecast_note": NO_FORECAST if forecast is None else None,
        "outcome_note": ("This card describes one moment at this node. It is not "
                         "a soil test and it gives no amounts."),
    }


# ---------------------------------------------------------------------------
# Rendering: plain HTML, no script, no external file
# ---------------------------------------------------------------------------

_CSS = """
:root{--ink:#18271D;--muted:#566259;--line:#DDE6DB;--g:#26734D;--or:#F0A34B;
--card:#F7FBF5;box-sizing:border-box}
*,*::before,*::after{box-sizing:inherit}
body{margin:0;font:17px/1.55 system-ui,"Segoe UI",sans-serif;color:var(--ink);
background:#EDF3EA;padding:18px}
main{max-width:660px;margin:0 auto;background:#fff;border:1.5px solid var(--line);
border-radius:22px;padding:22px}
h1{font-size:26px;line-height:1.25;margin:6px 0 14px;letter-spacing:-.3px}
.tag{display:inline-block;font-size:12px;font-weight:700;letter-spacing:.06em;
text-transform:uppercase;background:#E4F0E3;color:var(--g);border-radius:999px;
padding:4px 12px}
.trust{display:flex;gap:10px;align-items:flex-start;margin:16px 0;padding:12px;
border:1.5px solid var(--line);border-radius:14px;background:var(--card)}
.trust .ic{font-size:20px;line-height:1;color:var(--g)}
ul{list-style:none;padding:0;margin:0}
li{padding:10px 0;border-top:1px solid var(--line)}
li:first-child{border-top:0}
.lbl{font-weight:700}
.pos{color:var(--muted)}
.note{font-size:14px;color:var(--muted)}
.next{margin-top:14px;padding:14px;border-left:4px solid var(--or);
background:#FFF8EE;border-radius:0 12px 12px 0}
h2{font-size:14px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);
margin:22px 0 6px}
a{color:var(--g)}
"""


def _esc(text: object) -> str:
    s = "" if text is None else str(text)
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
             .replace('"', "&quot;"))


def render(payload: dict) -> str:
    rows = "".join(
        f"<li><span class='lbl'>{_esc(r['label'])}</span>: "
        f"<span class='pos'>{_esc(r['plain'])}</span>"
        f"<div class='note'>{_esc(r['note'])}</div></li>"
        for r in payload["readings"])
    withheld = "".join(f"<li>{_esc(w)}</li>" for w in payload["withheld"])
    trust = payload["trust"]
    crop = payload["crop"]
    forecast = (f"<h2>Next week</h2><p>{_esc(payload['forecast']['text'])}</p>"
                if payload.get("forecast")
                else f"<h2>Next week</h2><p class='note'>"
                     f"{_esc(payload['forecast_note'])}</p>")
    withheld_block = (f"<h2>What is not being said</h2><ul>{withheld}</ul>"
                      if withheld else "")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="pima-view" content="hw_farmer">
<title>Pima: soil card</title><style>{_CSS}</style></head>
<body><main>
<span class="tag">Soil card</span>
<h1>{_esc(payload['headline'])}</h1>
<div class="trust"><span class="ic" aria-hidden="true">{_esc(trust['icon'])}</span>
<span>{_esc(trust['words'])}</span></div>
<h2>The soil now</h2><ul>{rows}</ul>
{withheld_block}
<div class="next">{_esc(payload['next_step'])}</div>
<h2>Your crop</h2>
<p>{_esc(crop['text'])}</p>
<p class="note">{_esc(crop['perennial_note'])}</p>
{forecast}
<h2>A laboratory test</h2><p>{_esc(payload['laboratory'])}</p>
<p class="note">{_esc(payload['outcome_note'])}</p>
<p class="note"><a href="/hw/researcher">Evidence for the department</a></p>
</main></body></html>"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
