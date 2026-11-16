"""Append-only store for node readings and calibration records.

SQLite, one file, no service to run.  Two tables:

    readings      every accepted payload, with the gate's outcome and flags
    calibration   one row per calibration event for a node

Nothing is ever updated or deleted.  The database enforces that with triggers
rather than trusting the code that calls it: a retrain needs the readings exactly
as they arrived, including the ones the gate refused, because a refusal is
evidence about the sensor as much as a reading is.

    python readings_store.py --summary
    python readings_store.py --seed-demo      # calibration for the demo node
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_PATH = Path(os.environ.get("PIMA_STORE", "field_readings.sqlite3"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id      TEXT    NOT NULL,
    ts           TEXT    NOT NULL,
    ph           REAL,
    ec_dsm       REAL,
    moisture_pct REAL,
    temp_c       REAL,
    received_at  TEXT    NOT NULL,
    outcome      TEXT    NOT NULL,
    flags        TEXT    NOT NULL,
    edge         TEXT,
    simulated    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS readings_node_ts ON readings (node_id, ts);

CREATE TABLE IF NOT EXISTS calibration (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id     TEXT    NOT NULL,
    recorded_on TEXT    NOT NULL,
    method      TEXT    NOT NULL,
    offsets     TEXT    NOT NULL,
    note        TEXT
);
CREATE INDEX IF NOT EXISTS calibration_node ON calibration (node_id, recorded_on);

CREATE TRIGGER IF NOT EXISTS readings_no_update BEFORE UPDATE ON readings
BEGIN SELECT RAISE(ABORT, 'readings is append-only'); END;
CREATE TRIGGER IF NOT EXISTS readings_no_delete BEFORE DELETE ON readings
BEGIN SELECT RAISE(ABORT, 'readings is append-only'); END;
CREATE TRIGGER IF NOT EXISTS calibration_no_update BEFORE UPDATE ON calibration
BEGIN SELECT RAISE(ABORT, 'calibration is append-only'); END;
CREATE TRIGGER IF NOT EXISTS calibration_no_delete BEFORE DELETE ON calibration
BEGIN SELECT RAISE(ABORT, 'calibration is append-only'); END;
"""


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    """A connection with the schema in place.  Cheap; call it per request."""
    p = Path(path or DEFAULT_PATH)
    if p.parent and not p.parent.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    _ensure_columns(conn)
    return conn


def _ensure_columns(conn: sqlite3.Connection) -> None:
    """Add columns that a store created before them does not have yet.

    `CREATE TABLE IF NOT EXISTS` leaves an existing table alone, so a store written
    by an earlier build would silently lack the provenance column.  Adding a column
    is not an update to a row, so the append-only triggers do not fire.
    """
    have = {r["name"] for r in conn.execute("PRAGMA table_info(readings)")}
    if "simulated" not in have:
        conn.execute("ALTER TABLE readings ADD COLUMN simulated INTEGER "
                     "NOT NULL DEFAULT 0")
        conn.commit()


@contextlib.contextmanager
def _db(path: Path | str | None = None):
    """Short-lived connection: one per call, closed even when the caller raises."""
    conn = connect(path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def append(record: dict, outcome: str, flags: list[str], edge: dict | None,
           path: Path | str | None = None, received_at: str | None = None) -> int:
    """Store one reading.  Returns its row id."""
    stamp = received_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    with _db(path) as conn:
        cur = conn.execute(
            "INSERT INTO readings (node_id, ts, ph, ec_dsm, moisture_pct, temp_c,"
            " received_at, outcome, flags, edge, simulated)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (record["node_id"], record["ts"], record.get("ph"),
             record.get("ec_dsm"), record.get("moisture_pct"),
             record.get("temp_c"), stamp, outcome,
             json.dumps(flags), json.dumps(edge) if edge else None,
             1 if record.get("simulated") else 0))
        return int(cur.lastrowid)


def history(node_id: str, limit: int = 24,
            path: Path | str | None = None) -> list[dict]:
    """The node's recent readings, oldest first, so a trend reads left to right."""
    with _db(path) as conn:
        rows = conn.execute(
            "SELECT * FROM readings WHERE node_id = ? ORDER BY ts DESC, id DESC"
            " LIMIT ?", (node_id, int(limit))).fetchall()
    out = []
    for r in reversed(rows):
        d = dict(r)
        d["flags"] = json.loads(d["flags"]) if d["flags"] else []
        d["edge"] = json.loads(d["edge"]) if d["edge"] else None
        out.append(d)
    return out


def latest(node_id: str, path: Path | str | None = None) -> dict | None:
    rows = history(node_id, limit=1, path=path)
    return rows[-1] if rows else None


def add_calibration(node_id: str, recorded_on: str, offsets: dict,
                    method: str = "reference solution",
                    note: str | None = None,
                    path: Path | str | None = None) -> int:
    with _db(path) as conn:
        cur = conn.execute(
            "INSERT INTO calibration (node_id, recorded_on, method, offsets, note)"
            " VALUES (?,?,?,?,?)",
            (node_id, recorded_on, method, json.dumps(offsets), note))
        return int(cur.lastrowid)


def latest_calibration(node_id: str, path: Path | str | None = None) -> dict | None:
    with _db(path) as conn:
        row = conn.execute(
            "SELECT * FROM calibration WHERE node_id = ?"
            " ORDER BY recorded_on DESC, id DESC LIMIT 1", (node_id,)).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["offsets"] = json.loads(d["offsets"]) if d["offsets"] else {}
    return d


def calibrations(node_id: str, path: Path | str | None = None) -> list[dict]:
    with _db(path) as conn:
        rows = conn.execute(
            "SELECT * FROM calibration WHERE node_id = ?"
            " ORDER BY recorded_on ASC, id ASC", (node_id,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["offsets"] = json.loads(d["offsets"]) if d["offsets"] else {}
        out.append(d)
    return out


def nodes(path: Path | str | None = None) -> list[dict]:
    with _db(path) as conn:
        rows = conn.execute(
            "SELECT node_id, COUNT(*) AS n, MIN(ts) AS first_ts, MAX(ts) AS last_ts,"
            " SUM(CASE WHEN outcome = 'refused' THEN 1 ELSE 0 END) AS refused"
            " FROM readings GROUP BY node_id ORDER BY node_id").fetchall()
    return [dict(r) for r in rows]


def summary(path: Path | str | None = None) -> dict:
    p = Path(path or DEFAULT_PATH)
    return {
        "path": str(p),
        "exists": p.is_file(),
        "nodes": nodes(path),
        "readings": sum(n["n"] for n in nodes(path)),
    }


def seed_demo(node_id: str, path: Path | str | None = None) -> dict:
    """A calibration record for the demo node.

    SIMULATED.  The offsets are the identity (zero) because there is no
    reference solution to compare against; the record exists so the gate's
    stale-calibration branch has something to age, and so the demo does not
    refuse every reading for want of a record.  A real node's offsets come from
    the standard solutions it was dipped in, and go in the same table.
    """
    today = datetime.now(timezone.utc).date().isoformat()
    rid = add_calibration(
        node_id, today,
        offsets={"ph": 0.0, "ec_dsm": 0.0, "moisture_pct": 0.0, "temp_c": 0.0},
        method="SIMULATED: identity offsets, no reference solution used",
        note="Seeded by readings_store.py --seed-demo", path=path)
    return {"id": rid, "node_id": node_id, "recorded_on": today}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--path", default=None)
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--seed-demo", action="store_true")
    ap.add_argument("--node", default="demo-node-01")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if args.seed_demo:
        print(json.dumps(seed_demo(args.node, args.path), indent=2))
    print(json.dumps(summary(args.path), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
