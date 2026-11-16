"""Two roles, enforced here and not in the page.

    farmer       may read the farmer card for a node.  The card carries no
                 technical word, no value with a unit, and no product or dose.
    researcher   may read everything a farmer may read, plus the evidence: the
                 dataset card, the fold table, the controls, the quality log.
    node         the device credential.  It may post readings to /api/ingest and
                 nothing else.  It is a machine key, not a third person.

Tokens come from the environment:

    PIMA_FARMER_TOKEN       PIMA_RESEARCHER_TOKEN       PIMA_NODE_TOKEN

The defaults exist so that a fresh checkout runs a demo without setup.  They are
printed in DEMO.md and are not secrets; a real deployment sets all three and
leaves nothing to guess.

A missing token is 401.  A token for the wrong role is 403.  Neither is a
redirect, and neither is decided by the browser: the page a farmer receives is
built by the server after the role check, so the evidence is never sent and then
hidden.
"""
from __future__ import annotations

import os

from fastapi import HTTPException, Request

FARMER = "farmer"
RESEARCHER = "researcher"
NODE = "node"
ROLES = (FARMER, RESEARCHER, NODE)

ENV_KEYS = {
    FARMER: "PIMA_FARMER_TOKEN",
    RESEARCHER: "PIMA_RESEARCHER_TOKEN",
    NODE: "PIMA_NODE_TOKEN",
}

DEFAULT_TOKENS = {
    FARMER: "demo-farmer",
    RESEARCHER: "demo-researcher",
    NODE: "demo-node",
}

COOKIE = "pima_token"
HEADER = "X-Pima-Token"


def tokens() -> dict[str, str]:
    """token -> role."""
    out: dict[str, str] = {}
    for role, key in ENV_KEYS.items():
        value = os.environ.get(key) or DEFAULT_TOKENS[role]
        out[value] = role
    return out


def role_for(token: str | None) -> str | None:
    if not token:
        return None
    return tokens().get(token.strip())


def auth_required() -> bool:
    """On by default.  PIMA_REQUIRE_AUTH=0 is a local escape hatch only."""
    return os.environ.get("PIMA_REQUIRE_AUTH", "1") != "0"


def presented_token(request: Request) -> str | None:
    token = request.headers.get(HEADER)
    if token:
        return token
    token = request.cookies.get(COOKIE)
    if token:
        return token
    return request.query_params.get("token")


def role_of(request: Request) -> str | None:
    """The role this request carries, or None when it carries no valid token."""
    token = presented_token(request)
    role = role_for(token)
    if role is None and not auth_required():
        return RESEARCHER
    return role


def require(*allowed: str):
    """A FastAPI dependency that admits only the listed roles."""
    allowed_set = set(allowed)

    def dependency(request: Request) -> str:
        role = role_of(request)
        if role is None:
            raise HTTPException(
                status_code=401,
                detail={"error": "missing_token",
                        "hint": f"send {HEADER} or the {COOKIE} cookie"},
                headers={"WWW-Authenticate": "Pima token"})
        if role not in allowed_set:
            raise HTTPException(
                status_code=403,
                detail={"error": "wrong_role", "role": role,
                        "allowed": sorted(allowed_set)})
        return role

    return dependency


farmer_or_above = require(FARMER, RESEARCHER)
researcher_only = require(RESEARCHER)
node_only = require(NODE, RESEARCHER)
ingest_allowed = require(NODE, RESEARCHER)


def describe() -> dict:
    """What the login page and the researcher page may say about the gate."""
    return {
        "roles": list(ROLES),
        "header": HEADER,
        "cookie": COOKIE,
        "auth_required": auth_required(),
        "defaults_in_use": [r for r, k in ENV_KEYS.items()
                            if not os.environ.get(k)],
        "farmer_may_read": ["/hw", "/api/hw/farmer", "/api/farmer",
                            "/api/farmer/predict", "/api/farmer/advice"],
        "researcher_only": ["/hw/researcher", "/api/hw/researcher",
                            "/api/metrics", "/predict", "/model-info"],
        "node_may_write": ["/api/ingest"],
    }
