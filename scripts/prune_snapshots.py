"""Offline maintenance for ECIP local SQLite. Preview unless --apply is given."""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path


def prune(db, tenant, project, keep=2, apply=False):
    if keep < 0:
        raise ValueError("keep must be nonnegative")
    scope = tenant, project
    with db:
        db.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        active = db.execute("""
            SELECT s.id FROM project_active_graph a JOIN graph_snapshots s
            ON s.id=a.active_graph_snapshot_id AND s.tenant_id=a.tenant_id AND s.project_id=a.project_id
            WHERE a.tenant_id=? AND a.project_id=? AND s.status='PUBLISHED'
        """, scope).fetchone()
        if not active:
            raise ValueError("No published active snapshot for this tenant and project")
        if db.execute("""SELECT 1 FROM ingestion_jobs WHERE tenant_id=? AND project_id=?
                         AND status='RUNNING'""", scope).fetchone():
            raise ValueError("Finish running ingestion jobs first")
        ids = [row[0] for row in db.execute("""
            SELECT id FROM graph_snapshots WHERE tenant_id=? AND project_id=? AND status='RETAINED'
              AND id NOT IN (SELECT active_graph_snapshot_id FROM project_active_graph)
              AND id NOT IN (SELECT base_graph_version_id FROM impact_analyses)
            ORDER BY version_no DESC, id DESC LIMIT -1 OFFSET ?
        """, (*scope, keep))]
        counts = {}
        # FTS5 scope columns are unindexed. Scan once for all candidate versions.
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='vector_chunks_fts'").fetchone():
            where = """FROM vector_chunks_fts WHERE tenant_id=? AND project_id=?
                       AND graph_version_id IN (SELECT value FROM json_each(?))"""
            params = (*scope, json.dumps(ids))
            counts["vector_chunks_fts"] = (db.execute("SELECT COUNT(*) " + where, params).fetchone()[0]
                                           if ids else 0)
            if apply and counts["vector_chunks_fts"]:
                db.execute("DELETE " + where, params)
        for table in ("vector_chunks", "graph_relationships", "graph_entities", "graph_snapshots"):
            key = "id" if table == "graph_snapshots" else "graph_version_id"
            where = f"FROM {table} WHERE tenant_id=? AND project_id=? AND {key}=?"
            counts[table] = sum(db.execute("SELECT COUNT(*) " + where, (*scope, sid)).fetchone()[0]
                                for sid in ids)
            if apply:
                db.executemany("DELETE " + where, [(*scope, sid) for sid in ids])
        return {"active": active[0], "apply": apply, "candidates": ids, "rows": counts}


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
