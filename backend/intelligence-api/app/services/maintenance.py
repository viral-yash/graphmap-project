"""Opt-in housekeeping after successful local snapshot publication."""
import json
import logging
import os
import sqlite3
from contextlib import closing
from time import perf_counter

from app.db.database import connect_db
from libs.retention import prune

log = logging.getLogger(__name__)


def keep_count():
    value = os.getenv("ECIP_RETAIN_SNAPSHOTS", "").strip()
    if not value:
        return None
    if not value.isascii() or not value.isdecimal() or len(value) > 6 or int(value) < 1:
        log.warning("Invalid ECIP_RETAIN_SNAPSHOTS, automatic pruning disabled")
        return None
    return int(value)


def history(db, tenant, project):
    retained, pinned = db.execute("""
        SELECT COUNT(*), COUNT(CASE WHEN EXISTS (
          SELECT 1 FROM impact_analyses i WHERE i.tenant_id=s.tenant_id
            AND i.project_id=s.project_id AND i.base_graph_version_id=s.id
        ) THEN 1 END)
        FROM graph_snapshots s WHERE tenant_id=? AND project_id=? AND status='RETAINED'
    """, (tenant, project)).fetchone()
    return {"retained": retained, "pinned": pinned, "keep": keep_count()}


def usage(db):
    size = db.execute("PRAGMA page_size").fetchone()[0]
    allocated = db.execute("PRAGMA page_count").fetchone()[0] * size
    free = db.execute("PRAGMA freelist_count").fetchone()[0] * size
    return allocated, free


def after_publish(tenant, project, job, summary, before):
    started = perf_counter()
    keep = keep_count()
    result = {"keep": keep, "status": "disabled", "removed": 0}
    try:
        with closing(connect_db()) as db:
            db.execute("PRAGMA busy_timeout=500")
            if keep is not None:
                try:
                    report = prune(db, tenant, project, keep, True, batch=2)
                    result.update(status="completed", removed=len(report["candidates"]),
                                  remaining=report["remaining"], rows=report["rows"])
                except (ValueError, sqlite3.Error) as exc:
                    result["status"] = "deferred"
                    log.warning("Retention deferred for project %s (%s)", project, type(exc).__name__)
            # SQLite pages are shared across tenants. Keep sizes in operator logs only.
            allocated, free = usage(db)
            log.info("SQLite project=%s allocated_bytes=%d reusable_bytes=%d used_delta_bytes=%+d",
                     project, allocated, free, allocated - free - (before[0] - before[1]))
            summary["retention"] = result
            elapsed = round((perf_counter() - started) * 1000, 2)
            summary["timing_ms"]["maintenance"] = elapsed
            summary["timing_ms"]["total"] = round(summary["timing_ms"]["total"] + elapsed, 2)
            with db:
                db.execute("""UPDATE ingestion_jobs SET summary_json=?
                              WHERE tenant_id=? AND project_id=? AND id=?""",
                           (json.dumps(summary), tenant, project, job))
    except sqlite3.Error:
        log.warning("Unable to persist maintenance metrics for project %s", project)
