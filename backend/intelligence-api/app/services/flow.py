"""Bounded, directed reachability, independent of the graph canvas page."""
import json
from app.db.database import connect_db


def trace_flow(scope, root, depth, incoming):
    paths = {root: [root]}
    frontier = [root]
    steps = []
    truncated = False
    # IMPLEMENTS points from handler to endpoint, opposite invocation order.
    start, end = ("dst", "src") if incoming else ("src", "dst")
    with connect_db() as db:
        for hop in range(depth):
            if not frontier:
                break
            marks = ",".join("?" for _ in frontier)
            rows = db.execute(f"""
                WITH links AS (
                    SELECT CASE WHEN relationship_type='IMPLEMENTS' THEN target_entity_id
                                ELSE source_entity_id END src,
                           CASE WHEN relationship_type='IMPLEMENTS' THEN source_entity_id
                                ELSE target_entity_id END dst,
                           verification_status, relationship_type, evidence_ids_json
                    FROM graph_relationships
                    WHERE tenant_id=? AND project_id=? AND graph_version_id=?
                      AND relationship_type IN ('CALLS','IMPLEMENTS')
                )
                SELECT * FROM links WHERE {start} IN ({marks})
                ORDER BY src,dst LIMIT ?
            """, (*scope, *frontier, 101 - len(steps)))
            frontier = []
            for row in rows:
                if len(steps) == 100:
                    truncated = True
                    break
                node = row[end]
                path = paths[row[start]] + [node]
                if node not in paths:
                    paths[node] = path
                    frontier.append(node)
                steps.append(dict(path=path[::-1] if incoming else path, depth=hop+1,
                                  status=row["verification_status"], relation=row["relationship_type"],
                                  evidence_ids=json.loads(row["evidence_ids_json"])))
            if truncated:
                break
        marks = ",".join("?" for _ in paths)
        names = {r[0]: r[1] for r in db.execute(f"""
            SELECT entity_id,display_name FROM graph_entities
            WHERE tenant_id=? AND project_id=? AND graph_version_id=? AND entity_id IN ({marks})
        """, (*scope, *paths))}
    for step in steps:
        step["names"] = [names.get(key, key) for key in step["path"]]
    return dict(steps=steps, truncated=truncated, max_depth=depth, graph_version_id=scope[2])
