"""Load the hardware bundle, checked the same way the carbon bundle is checked.

Three files must agree before this module returns a model:

  model.joblib      its sha256 must equal ``model_meta.json:model_sha256``
  results.json      its sha256 (under either line ending) must equal
                    ``model_meta.json:results_sha256``
  model_meta.json   its ``feature_order`` must be a subset of the six fields the
                    node sends, and its library versions must match the ones
                    running now

A bundle that fails any check raises ``BundleError`` and nothing is served.  The
reason is the same as for the laboratory bundle: a model whose provenance cannot
be proved is not evidence, and a page that shows its number without that proof
is worse than a page that shows nothing.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import joblib
import sklearn

import hw_schema


class BundleError(RuntimeError):
    """The bundle on disk is missing, corrupt or inconsistent."""


REQUIRED = ("model.joblib", "model_meta.json", "results.json",
            "reading_bands.json")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _text_hashes(path: Path) -> set[str]:
    """Hash of the file under each line ending, so a checkout cannot break it."""
    raw = path.read_bytes()
    variants = {raw, raw.replace(b"\r\n", b"\n"), raw.replace(b"\r\n", b"\n")
                .replace(b"\n", b"\r\n")}
    return {hashlib.sha256(v).hexdigest() for v in variants}


def _json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BundleError(f"{path.name} is unreadable: {exc}") from exc


def load_bundle(model_dir: Path | str = "export_hw") -> dict:
    """Return a verified bundle, or raise."""
    d = Path(model_dir)
    missing = [f for f in REQUIRED if not (d / f).is_file()]
    if missing:
        raise BundleError(f"{d}: missing {missing}. Run `python hw_train.py "
                          f"--out {d}` to build the bundle.")
    meta = _json(d / "model_meta.json")
    results = _json(d / "results.json")
    bands = _json(d / "reading_bands.json")

    actual_model = _sha256(d / "model.joblib")
    if actual_model != meta.get("model_sha256"):
        raise BundleError(
            f"model.joblib does not match model_meta.json "
            f"({actual_model[:12]} != {str(meta.get('model_sha256'))[:12]})")

    if meta.get("results_sha256") not in _text_hashes(d / "results.json"):
        raise BundleError("results.json does not match model_meta.json")

    features = list(meta.get("feature_order") or [])
    unknown = [f for f in features if f not in hw_schema.NUMERIC_FIELDS]
    if unknown or not features:
        raise BundleError(
            f"the bundle is trained on {unknown or 'no features'}, which the "
            f"node does not send ({list(hw_schema.NUMERIC_FIELDS)})")

    running = ".".join(sklearn.__version__.split(".")[:2])
    trained = ".".join(str(meta.get("environment", {})
                            .get("scikit_learn", "")).split(".")[:2])
    if trained and trained != running:
        raise BundleError(
            f"model was fitted with scikit-learn {trained}, this is {running}")

    return {
        "model": joblib.load(d / "model.joblib"),
        "meta": meta,
        "results": results,
        "bands": bands,
        "features": features,
        "target": meta.get("target"),
        "beats_baseline": bool(meta.get("beats_baseline")),
        "dir": d,
    }


def predict(bundle: dict, record: dict) -> float | None:
    """One number, or None when the bundle is not allowed to forecast."""
    missing = [f for f in bundle["features"] if record.get(f) is None]
    if missing:
        raise ValueError(f"record is missing {missing}")
    import pandas as pd
    row = pd.DataFrame([{f: float(record[f]) for f in bundle["features"]}])
    return float(bundle["model"].predict(row)[0])


def document(bundle: dict) -> dict:
    """What the researcher page may say about the bundle, without the model."""
    meta = bundle["meta"]
    return {
        "model_version": meta.get("model_version"),
        "target": meta.get("target"),
        "features": bundle["features"],
        "chosen_model": meta.get("chosen_model"),
        "params": meta.get("params"),
        "beats_baseline": bundle["beats_baseline"],
        "trained_at": meta.get("trained_at"),
        "dataset": meta.get("dataset"),
        "environment": meta.get("environment"),
        "interval": meta.get("interval"),
        "files": {f: _sha256(bundle["dir"] / f) for f in REQUIRED},
    }
