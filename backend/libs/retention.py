"""Transactional project retention shared by local ingestion and the offline CLI."""
import json


def prune(db, tenant, project, keep=2, apply=False, *, batch=None):
    if keep < 0:
        raise ValueError("keep must be nonnegative")
    if batch is not None and batch < 1:
        raise ValueError("batch must be positive")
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
        eligible = len(ids)
        if batch:
            ids = ids[-batch:]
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
        return {"remaining": eligible - len(ids), "active": active[0], "apply": apply, "candidates": ids, "rows": counts}
