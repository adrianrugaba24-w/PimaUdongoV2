"""SIMULATED node: post readings to a running service so the gate can be seen.

Every number this script sends is invented here and is labelled as invented in the
payload, in the console line it prints, and in this docstring.  It is a stand-in
for the Arduino node, not a recording of one, and it must never be used as field
data: the service stores what it receives, so a simulated run leaves simulated rows
behind.  Delete the store (`field_readings.sqlite3`) before a real deployment.

    python hw_simulate.py                                  # 6 readings, healthy node
    python hw_simulate.py --scenario frozen                # a probe that stopped moving
    python hw_simulate.py --scenario jump --count 3        # readings that leap
    python hw_simulate.py --scenario dry --count 4         # dry-down, in range
    python hw_simulate.py --scenario impossible            # one physically impossible value

The three outcomes the service can return are printed beside each reading:
``band_named``, ``out_of_range`` and ``refused``.  A 422 means the reading was
rejected before storage, which is the fourth thing worth seeing.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

SIMULATED = "SIMULATED: synthetic node readings, not field data"

# Each scenario is a starting point and a step, per field.  The steps are wide
# enough that a working probe does not trip the gate's own flat-reading check: a
# "healthy" node whose pH never moves is a frozen node, and the gate says so.
# Only the `frozen` scenario stands still on purpose.
SCENARIOS = {
    "healthy": {"ph": (6.60, 0.05), "ec_dsm": (0.42, 0.02),
                "moisture_pct": (18.0, -0.6), "temp_c": (26.0, 0.4)},
    "dry": {"ph": (6.90, 0.15), "ec_dsm": (0.55, 0.02),
            "moisture_pct": (6.0, -0.4), "temp_c": (31.0, 0.3)},
    "wet": {"ph": (6.20, 0.05), "ec_dsm": (0.30, 0.01),
            "moisture_pct": (34.0, 0.6), "temp_c": (24.0, 0.2)},
    "acid": {"ph": (4.80, 0.05), "ec_dsm": (0.35, 0.01),
             "moisture_pct": (20.0, 0.2), "temp_c": (25.0, 0.2)},
    "salty": {"ph": (7.80, 0.05), "ec_dsm": (9.40, 0.02),
              "moisture_pct": (22.0, 0.2), "temp_c": (27.0, 0.2)},
    # Deliberate: the same value, reading after reading.
    "frozen": {"ph": (6.7, 0.0), "ec_dsm": (0.44, 0.0),
               "moisture_pct": (17.5, 0.0), "temp_c": (25.5, 0.0)},
    # Deliberate: steps larger than the gate's jump tolerance for every field.
    "jump": {"ph": (6.5, 2.5), "ec_dsm": (0.40, 6.0),
             "moisture_pct": (16.0, 30.0), "temp_c": (20.0, 16.0)},
    # Deliberate: pH above 14, which is a 422 and never reaches the store.
    "impossible": {"ph": (15.4, 0.0), "ec_dsm": (0.40, 0.01),
                   "moisture_pct": (19.0, 0.2), "temp_c": (26.0, 0.2)},
}


def reading(scenario: str, node: str, step: int, start: datetime) -> dict:
    shape = SCENARIOS[scenario]
    body = {"node_id": node,
            "ts": (start + timedelta(hours=6 * step)).isoformat(timespec="seconds"),
            "simulated": True,
            "simulation_note": SIMULATED}
    for field, (base, delta) in shape.items():
        body[field] = round(base + delta * step, 3)
    return body


def post(url: str, body: dict, token: str | None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Pima-Simulated", "1")
    if token:
        req.add_header("X-Pima-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"body": raw}
    except urllib.error.URLError as exc:
        return 0, {"error": "cannot reach the service", "detail": str(exc.reason)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--node", default=None,
                    help="node id (default: demo-node-<scenario>)")
    ap.add_argument("--token", default="demo-node",
                    help="the node key (PIMA_NODE_TOKEN); default is the demo key")
    ap.add_argument("--count", type=int, default=6)
    ap.add_argument("--scenario", default="healthy", choices=sorted(SCENARIOS))
    ap.add_argument("--no-calibration", action="store_true",
                    help="do not write the demo calibration record first")
    ap.add_argument("--calibration-token", default="demo-researcher",
                    help="key used for the calibration record; the node key cannot")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    # One node per scenario by default.  The gate reads a node's own recent
    # history, so two scenarios written to the same node interleave and each
    # hides the other: a frozen probe looks normal if a moving one reports
    # between its readings.
    node = args.node or f"demo-node-{args.scenario}"
    print(f"[{SIMULATED}] node={node}")

    if not args.no_calibration:
        cal = {"node_id": node,
               "recorded_on": datetime.now(timezone.utc).date().isoformat(),
               "offsets": {"ph": 0.0, "ec_dsm": 0.0, "moisture_pct": 0.0,
                           "temp_c": 0.0},
               "method": SIMULATED,
               "note": "identity offsets, written by hw_simulate.py"}
        status, body = post(f"{args.base_url}/api/hw/calibration", cal,
                            args.calibration_token)
        print(f"[calibration] {status} {body.get('recorded_on', body)}")

    start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(
        hours=6 * max(args.count - 1, 0))
    for step in range(args.count):
        body = reading(args.scenario, node, step, start)
        status, answer = post(f"{args.base_url}/api/ingest", body, args.token)
        outcome = answer.get("outcome") or answer.get("detail") or answer
        print(f"[{step + 1}/{args.count}] {status} {outcome} "
              f"moisture={body['moisture_pct']} ph={body['ph']} "
              f"ec={body['ec_dsm']} temp={body['temp_c']}")
    print(f"\nOpen {args.base_url}/hw?node={node} (farmer key) or "
          f"{args.base_url}/hw/researcher?node={node} (researcher key).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
