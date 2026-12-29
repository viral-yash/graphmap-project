"""Offline maintenance for ECIP local SQLite. Preview unless --apply is given."""
import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from libs.retention import prune  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--keep", type=int, default=2, help="Extra unpinned historical versions")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--vacuum", action="store_true", help="Compact the entire database after commit")
    args = parser.parse_args()
    if args.vacuum and not args.apply:
        parser.error("--vacuum requires --apply")
    uri = args.db.resolve(strict=True).as_uri() + ("?mode=rw" if args.apply else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        before = args.db.stat().st_size
        report = prune(db, args.tenant, args.project, args.keep, args.apply)
        print(json.dumps(report, indent=2), flush=True)
        if args.vacuum:
            db.execute("VACUUM")
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            print(json.dumps({"database_bytes_before": before, "database_bytes_after": args.db.stat().st_size}))


if __name__ == "__main__":
    main()
