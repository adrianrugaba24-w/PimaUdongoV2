"""Dataset registry: switching datasets is a config change, not a code edit.

Set ``PIMA_DATASET`` in the environment, or write ``datasets/config.json`` with
``{"dataset": "<name>"}``.  The environment wins, so a demo can point at a
different dataset without touching the checkout.

An adapter is a module exposing:

    NAME                 short id, matches the directory name
    FEATURES             the node fields the model is allowed to see
    TARGET               what is predicted
    load_canonical()     one row per reading, canonical schema + context columns
    weekly()             one row per group per time step, the serving shape
    supervised()         (X, y, meta, features) for the task
    card()               JSON description of the dataset and its defects

Nothing here imports an adapter until it is asked for one, so a broken or
absent dataset cannot stop the API from starting.
"""
from __future__ import annotations

import importlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "datasets" / "config.json"

KNOWN = {
    "lsacroft": "datasets.lsacroft.adapter",
}

DEFAULT = "lsacroft"


def configured_name() -> str:
    name = os.environ.get("PIMA_DATASET")
    if name:
        return name.strip().lower()
    if CONFIG.is_file():
        try:
            return str(json.loads(CONFIG.read_text())["dataset"]).strip().lower()
        except (json.JSONDecodeError, KeyError, TypeError):
            pass
    return DEFAULT


def get(name: str | None = None):
    """Import and return the adapter module for ``name``."""
    key = (name or configured_name()).strip().lower()
    if key not in KNOWN:
        raise KeyError(f"unknown dataset {key!r}; known: {sorted(KNOWN)}")
    return importlib.import_module(KNOWN[key])


def describe() -> dict:
    """The registry entry for the researcher page."""
    return {"configured": configured_name(), "known": sorted(KNOWN),
            "config_file": str(CONFIG.relative_to(ROOT)).replace("\\", "/"),
            "switch_by": "env PIMA_DATASET, or datasets/config.json"}
