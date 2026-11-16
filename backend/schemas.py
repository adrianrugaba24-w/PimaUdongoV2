"""Request models for the hardware endpoints.

The bounds are taken from `hw_schema.FIELDS`, not written again here, so a limit
lives in exactly one place.  A payload outside a *physical* limit is rejected by
Pydantic with 422 before any code runs; the plausible bands stay in `hw_gate`,
because a value can be physically possible and still not worth interpreting.
"""
from __future__ import annotations

from pydantic import BaseModel, Field

from hw_schema import FIELDS, NUMERIC_FIELDS

PHYSICAL = {name: FIELDS[name].physical for name in NUMERIC_FIELDS}
PLAUSIBLE = {name: FIELDS[name].plausible for name in NUMERIC_FIELDS}


class Telemetry(BaseModel):
    """One packet from the node, in the shape the firmware sends."""

    node_id: str = Field(min_length=1, max_length=64)
    ts: str | None = Field(default=None, max_length=40,
                           description="ISO 8601; the server stamps arrival anyway")
    ph: float = Field(ge=PHYSICAL["ph"][0], le=PHYSICAL["ph"][1])
    ec_dsm: float = Field(ge=PHYSICAL["ec_dsm"][0], le=PHYSICAL["ec_dsm"][1])
    moisture_pct: float = Field(ge=PHYSICAL["moisture_pct"][0],
                                le=PHYSICAL["moisture_pct"][1])
    temp_c: float = Field(ge=PHYSICAL["temp_c"][0], le=PHYSICAL["temp_c"][1])
    simulated: bool = Field(default=False,
                            description="true when the sender is a simulation")

    model_config = {
        "json_schema_extra": {
            "example": {"node_id": "mukono-a1", "ts": "2026-11-16T09:00:00Z",
                        "ph": 5.9, "ec_dsm": 0.42, "moisture_pct": 22.4,
                        "temp_c": 24.6, "simulated": False}
        }
    }


class Simulation(BaseModel):
    """The what-if workbench.  Researcher only: a farmer is never shown a slider
    that invites a product or a volume."""

    moisture_pct: float = Field(default=22.0, ge=PHYSICAL["moisture_pct"][0],
                                le=PHYSICAL["moisture_pct"][1])
    temp_c: float = Field(default=24.0, ge=PHYSICAL["temp_c"][0],
                          le=PHYSICAL["temp_c"][1])
    ph: float = Field(default=5.9, ge=PHYSICAL["ph"][0], le=PHYSICAL["ph"][1])
    ec_dsm: float = Field(default=0.42, ge=PHYSICAL["ec_dsm"][0],
                          le=PHYSICAL["ec_dsm"][1])
