"""Record, do not alter: the hash ledger for the laboratory work.

The carbon pipeline has been moved out of the product path into ``legacy/``.  Its
code and its result files are kept exactly as they were found, and this script
writes down what "exactly" means: one sha256 per file, its size, and the date the
ledger was taken.  Re-running it must reproduce the same hashes for every file
that has not been touched, which is how a reader can tell that a result on disk
is the result the report described.

    python legacy/ledger.py            # write legacy/LEDGER.json
    python legacy/ledger.py --check    # verify, exit 1 on any difference
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER = Path(__file__).resolve().parent / "LEDGER.json"

# Everything the laboratory study consists of.  Result directories are listed as
# roots so that a new file appearing in one is reported as a difference rather
# than silently passing.
ROOTS = (
    "legacy",
    "afsis",
    "data/afsis_real",
    "data/afsis_stand_in",
    "data/uganda_2025",
    "export",
    "export_afsis_gain",
    "export_afsis_notexture",
    "export_afsis_real",
)

# The hardware path is listed separately: it is NOT legacy, and a change to it is
# not a change to the record.
HARDWARE = ("hw_schema.py", "hw_train.py", "hw_model.py", "hw_gate.py",
            "hw_farmer_view.py", "hw_researcher_view.py", "readings_store.py",
            "roles.py", "datasets", "export_hw")

SKIP_DIRS = {"__pycache__", ".pytest_cache", ".ipynb_checkpoints"}
SKIP_SUFFIX = {".pyc", ".pyo"}
SKIP_NAMES = {"LEDGER.json", "ledger.py"}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _walk(root: Path):
    if root.is_file():
        yield root
        return
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix in SKIP_SUFFIX or path.name in SKIP_NAMES:
            continue
        yield path


def collect(names) -> list[dict]:
    out = []
    for name in names:
        base = ROOT / name
        if not base.exists():
            continue
        for path in _walk(base):
            rel = path.relative_to(ROOT).as_posix()
            out.append({"path": rel, "bytes": path.stat().st_size,
                        "sha256": _sha256(path)})
    return sorted(out, key=lambda r: r["path"])


def build() -> dict:
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "algorithm": "sha256",
        "purpose": ("The earlier laboratory study, moved to legacy/ and kept "
                    "untouched. Hashes are of the files as they stand on disk."),
        "legacy_and_laboratory_results": collect(ROOTS),
        "hardware_path": collect(HARDWARE),
        "note": ("No AfSIS result file was rewritten when the hardware path was "
                 "added. A file whose hash differs from this ledger has been "
                 "changed since it was recorded."),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true",
                    help="compare against the ledger on disk instead of writing it")
    args = ap.parse_args(argv)

    current = build()
    if not args.check:
        LEDGER.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
        n = len(current["legacy_and_laboratory_results"])
        print(f"[written] {LEDGER.relative_to(ROOT).as_posix()} ({n} files recorded)")
        return 0

    if not LEDGER.is_file():
        print("[missing] LEDGER.json - run without --check first", file=sys.stderr)
        return 1
    recorded = json.loads(LEDGER.read_text(encoding="utf-8"))
    was = {r["path"]: r["sha256"]
           for r in recorded["legacy_and_laboratory_results"]}
    now = {r["path"]: r["sha256"] for r in current["legacy_and_laboratory_results"]}
    changed = sorted(p for p in was if p in now and was[p] != now[p])
    gone = sorted(p for p in was if p not in now)
    added = sorted(p for p in now if p not in was)
    for label, items in (("changed", changed), ("missing", gone),
                         ("untracked", added)):
        for path in items:
            print(f"[{label}] {path}")
    ok = not (changed or gone or added)
    print("[ok] every recorded file is unchanged" if ok
          else f"[differs] {len(changed)} changed, {len(gone)} missing, "
               f"{len(added)} untracked")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
