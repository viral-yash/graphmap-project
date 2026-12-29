"""Graph Repository Adapter interface + local SQLite/in-memory implementation.

Enforces mandatory tenant_id, project_id, and graph_version_id predicates on
every query, matching the Neo4j Cypher security rules in TADD Section 8.7.
"""
from __future__ import annotations

import json
import sqlite3
import time
from abc import ABC, abstractmethod
from collections import deque
from pathlib import Path
from typing import Any, Optional

from libs.ontology.schema import DEPENDENCY_TRAVERSAL_ALLOWLIST


class GraphRepository(ABC):
    @abstractmethod
    def upsert_entity(self, node: dict[str, Any]) -> None: ...

    @abstractmethod
    def upsert_relationship(self, edge: dict[str, Any]) -> None: ...

    @abstractmethod
    def get_entity(
        self, tenant_id: str, project_id: str, graph_version_id: str, entity_id: str
    ) -> Optional[dict[str, Any]]: ...

    @abstractmethod
    def list_entities(
        self,
        tenant_id: str,
        project_id: str,
        graph_version_id: str,
        entity_type: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]: ...

    @abstractmethod
    def list_relationships(
        self,
        tenant_id: str,
        project_id: str,
        graph_version_id: str,
        limit: int = 400,
    ) -> list[dict[str, Any]]: ...

    @abstractmethod
    def traverse_dependencies(
        self,
        tenant_id: str,
        project_id: str,
        graph_version_id: str,
        entity_id: str,
        direction: str = "both",  # outbound | inbound | both
        relationship_types: Optional[list[str]] = None,
        max_depth: int = 3,
        max_nodes: int = 200,
        max_edges: int = 400,
        deadline: Optional[float] = None,
    ) -> dict[str, Any]: ...

    @abstractmethod
    def delete_snapshot(
        self, tenant_id: str, project_id: str, graph_version_id: str
    ) -> None: ...

    @abstractmethod
    def delete_by_source(
        self, tenant_id: str, project_id: str, source_resource_id: str
    ) -> None: ...


class LocalGraphRepository(GraphRepository):
    """SQLite-backed local graph store preserving Neo4j CanonicalEntity + EntityVersion semantics."""

    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA cache_size=-32000")
        conn.execute("PRAGMA temp_store=MEMORY")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS graph_entities (
                    versioned_entity_key TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    graph_version_id TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    canonical_key TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    source_system TEXT NOT NULL,
                    source_resource_id TEXT,
                    source_external_id TEXT,
                    source_version TEXT,
                    freshness_state TEXT NOT NULL DEFAULT 'current',
                    parser_version TEXT,
                    attributes_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_ge_scope
                    ON graph_entities (tenant_id, project_id, graph_version_id);
                CREATE INDEX IF NOT EXISTS idx_ge_entity
                    ON graph_entities (tenant_id, project_id, graph_version_id, entity_id);

                CREATE TABLE IF NOT EXISTS graph_relationships (
                    relationship_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    graph_version_id TEXT NOT NULL,
                    source_entity_id TEXT NOT NULL,
                    target_entity_id TEXT NOT NULL,
                    relationship_type TEXT NOT NULL,
                    verification_status TEXT NOT NULL,
                    evidence_ids_json TEXT NOT NULL DEFAULT '[]',
                    source_resource_id TEXT,
                    extractor_name TEXT,
                    extractor_version TEXT,
                    source_version TEXT,
                    observed_at TEXT,
                    last_verified_at TEXT,
                    confidence REAL,
                    PRIMARY KEY (tenant_id, project_id, graph_version_id, relationship_id)
                );
                CREATE INDEX IF NOT EXISTS idx_gr_scope
                    ON graph_relationships (tenant_id, project_id, graph_version_id);
                CREATE INDEX IF NOT EXISTS idx_gr_src
                    ON graph_relationships (tenant_id, project_id, graph_version_id, source_entity_id);
                CREATE INDEX IF NOT EXISTS idx_gr_tgt
                    ON graph_relationships (tenant_id, project_id, graph_version_id, target_entity_id);
                """
            )

    def _row_to_entity(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "entity_id": row["entity_id"],
            "tenant_id": row["tenant_id"],
            "project_id": row["project_id"],
            "graph_version_id": row["graph_version_id"],
            "canonical_key": row["canonical_key"],
            "entity_type": row["entity_type"],
            "display_name": row["display_name"],
            "source_system": row["source_system"],
            "source_resource_id": row["source_resource_id"],
            "source_external_id": row["source_external_id"],
            "source_version": row["source_version"],
            "freshness_state": row["freshness_state"],
            "parser_version": row["parser_version"],
            "attributes": json.loads(row["attributes_json"] or "{}"),
            "created_at": row["created_at"],
        }

    def _row_to_edge(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "relationship_id": row["relationship_id"],
            "tenant_id": row["tenant_id"],
            "project_id": row["project_id"],
            "graph_version_id": row["graph_version_id"],
            "source_entity_id": row["source_entity_id"],
            "target_entity_id": row["target_entity_id"],
            "relationship_type": row["relationship_type"],
            "verification_status": row["verification_status"],
            "evidence_ids": json.loads(row["evidence_ids_json"] or "[]"),
            "source_resource_id": row["source_resource_id"],
            "extractor_name": row["extractor_name"],
            "extractor_version": row["extractor_version"],
            "source_version": row["source_version"],
            "observed_at": row["observed_at"],
            "last_verified_at": row["last_verified_at"],
            "confidence": row["confidence"],
        }

    def upsert_entity(self, node: dict[str, Any]) -> None:
        key = f"{node['tenant_id']}::{node['project_id']}::{node['graph_version_id']}::{node['entity_id']}"
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO graph_entities (
                    versioned_entity_key, tenant_id, project_id, graph_version_id,
                    entity_id, canonical_key, entity_type, display_name,
                    source_system, source_resource_id, source_external_id,
                    source_version, freshness_state, parser_version,
                    attributes_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(versioned_entity_key) DO UPDATE SET
                    display_name=excluded.display_name,
                    source_version=excluded.source_version,
                    freshness_state=excluded.freshness_state,
                    parser_version=excluded.parser_version,
                    attributes_json=excluded.attributes_json
                """,
                (
                    key,
                    node["tenant_id"],
                    node["project_id"],
                    node["graph_version_id"],
                    node["entity_id"],
                    node["canonical_key"],
                    node["entity_type"],
                    node["display_name"],
                    node["source_system"],
                    node.get("source_resource_id"),
                    node.get("source_external_id"),
                    node.get("source_version"),
                    node.get("freshness_state", "current"),
                    node.get("parser_version"),
                    json.dumps(node.get("attributes", {})),
                    node["created_at"],
                ),
            )

    def upsert_relationship(self, edge: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO graph_relationships (
                    relationship_id, tenant_id, project_id, graph_version_id,
                    source_entity_id, target_entity_id, relationship_type,
                    verification_status, evidence_ids_json, source_resource_id,
                    extractor_name, extractor_version, source_version,
                    observed_at, last_verified_at, confidence
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tenant_id, project_id, graph_version_id, relationship_id)
                DO UPDATE SET
                    verification_status=excluded.verification_status,
                    evidence_ids_json=excluded.evidence_ids_json,
                    last_verified_at=excluded.last_verified_at,
                    confidence=excluded.confidence
                """,
                (
                    edge["relationship_id"],
                    edge["tenant_id"],
                    edge["project_id"],
                    edge["graph_version_id"],
                    edge["source_entity_id"],
                    edge["target_entity_id"],
                    edge["relationship_type"],
                    edge["verification_status"],
                    json.dumps(edge.get("evidence_ids", [])),
                    edge.get("source_resource_id"),
                    edge.get("extractor_name"),
                    edge.get("extractor_version"),
                    edge.get("source_version"),
                    edge.get("observed_at"),
                    edge.get("last_verified_at"),
                    edge.get("confidence"),
                ),
            )

    def get_entity(
        self, tenant_id: str, project_id: str, graph_version_id: str, entity_id: str
    ) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM graph_entities
                WHERE tenant_id=? AND project_id=? AND graph_version_id=? AND entity_id=?
                """,
                (tenant_id, project_id, graph_version_id, entity_id),
            ).fetchone()
            return self._row_to_entity(row) if row else None

    def list_entities(
        self,
        tenant_id: str,
        project_id: str,
        graph_version_id: str,
        entity_type: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM graph_entities WHERE tenant_id=? AND project_id=? AND graph_version_id=?"
        params: list[Any] = [tenant_id, project_id, graph_version_id]
        if entity_type:
            sql += " AND entity_type=?"
            params.append(entity_type)
        if search:
            sql += " AND (LOWER(display_name) LIKE ? OR LOWER(canonical_key) LIKE ? OR LOWER(attributes_json) LIKE ?)"
            like = f"%{search.lower()}%"
            params.extend([like, like, like])
        sql += " ORDER BY entity_type, display_name LIMIT ?"
        params.append(min(max(limit, 1), 50000))
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_entity(r) for r in rows]

    def list_relationships(
        self,
        tenant_id: str,
        project_id: str,
        graph_version_id: str,
        limit: int = 400,
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM graph_relationships
                WHERE tenant_id=? AND project_id=? AND graph_version_id=?
                LIMIT ?
                """,
                (tenant_id, project_id, graph_version_id, min(max(limit, 1), 25000)),
            ).fetchall()
            return [self._row_to_edge(r) for r in rows]

    def visible_edges(self, tenant_id, project_id, graph_version_id, ids):
        if not ids:
            return []
        marks = ",".join("?" for _ in ids)
        with self._connect() as conn:
            rows = conn.execute(f"""
                SELECT * FROM graph_relationships
                WHERE tenant_id=? AND project_id=? AND graph_version_id=?
                  AND source_entity_id IN ({marks}) AND target_entity_id IN ({marks})
                ORDER BY relationship_id LIMIT 501
            """, (tenant_id, project_id, graph_version_id, *ids, *ids))
            return [self._row_to_edge(row) for row in rows]

    def traverse_dependencies(
        self,
        tenant_id: str,
        project_id: str,
        graph_version_id: str,
        entity_id: str,
        direction: str = "both",
        relationship_types: Optional[list[str]] = None,
        max_depth: int = 3,
        max_nodes: int = 200,
        max_edges: int = 400,
        deadline: Optional[float] = None,
    ) -> dict[str, Any]:
        # Clamp depth and limits server-side (SRS Section 9.4)
        max_depth = min(max(max_depth, 1), 5)
        max_nodes = min(max(max_nodes, 1), 200)
        max_edges = min(max(max_edges, 1), 400)

        allowed_types = sorted(
            {rt for rt in relationship_types if rt in DEPENDENCY_TRAVERSAL_ALLOWLIST}
            if relationship_types
            else set(DEPENDENCY_TRAVERSAL_ALLOWLIST)
        )
        if not allowed_types:
            root = self.get_entity(tenant_id, project_id, graph_version_id, entity_id)
            return {"root": root, "nodes": [root] if root else [], "edges": [], "paths": [], "truncated": False, "timed_out": False}

        rel_placeholders = ",".join("?" for _ in allowed_types)
        visited_nodes: dict[str, dict[str, Any]] = {}
        visited_edges: dict[str, dict[str, Any]] = {}
        paths: list[dict[str, Any]] = []
        truncated = False
        timed_out = False

        with self._connect() as conn:
            root_row = conn.execute(
                """
                SELECT * FROM graph_entities
                WHERE tenant_id=? AND project_id=? AND graph_version_id=? AND entity_id=?
                """,
                (tenant_id, project_id, graph_version_id, entity_id),
            ).fetchone()
            if not root_row:
                return {"root": None, "nodes": [], "edges": [], "paths": [], "truncated": False}

            root = self._row_to_entity(root_row)
            visited_nodes[entity_id] = root
            entity_cache: dict[str, Optional[dict[str, Any]]] = {entity_id: root}

            def _fetch_neighbors(curr_id: str) -> list[tuple[str, dict[str, Any]]]:
                found: list[tuple[str, dict[str, Any]]] = []
                if direction in ("outbound", "both"):
                    rows = conn.execute(
                        f"""
                        SELECT * FROM graph_relationships
                        WHERE tenant_id=? AND project_id=? AND graph_version_id=?
                          AND source_entity_id=? AND relationship_type IN ({rel_placeholders})
                        ORDER BY relationship_id
                        LIMIT ?
                        """,
                        [tenant_id, project_id, graph_version_id, curr_id, *allowed_types, max_edges + 1],
                    ).fetchall()
                    for r in rows:
                        edge = self._row_to_edge(r)
                        found.append((edge["target_entity_id"], edge))
                if direction in ("inbound", "both"):
                    rows = conn.execute(
                        f"""
                        SELECT * FROM graph_relationships
                        WHERE tenant_id=? AND project_id=? AND graph_version_id=?
                          AND target_entity_id=? AND relationship_type IN ({rel_placeholders})
                        ORDER BY relationship_id
                        LIMIT ?
                        """,
                        [tenant_id, project_id, graph_version_id, curr_id, *allowed_types, max_edges + 1],
                    ).fetchall()
                    for r in rows:
                        edge = self._row_to_edge(r)
                        found.append((edge["source_entity_id"], edge))
                return found

            def _get_cached_entity(eid: str) -> Optional[dict[str, Any]]:
                if eid in entity_cache:
                    return entity_cache[eid]
                erow = conn.execute(
                    """
                    SELECT * FROM graph_entities
                    WHERE tenant_id=? AND project_id=? AND graph_version_id=? AND entity_id=?
                    """,
                    (tenant_id, project_id, graph_version_id, eid),
                ).fetchone()
                ent = self._row_to_entity(erow) if erow else None
                entity_cache[eid] = ent
                return ent

            queue: deque[tuple[str, int, list[str], list[str]]] = deque(
                [(entity_id, 0, [entity_id], [])]
            )

            while queue:
                if deadline is not None and time.monotonic() >= deadline:
                    truncated = True
                    timed_out = True
                    break
                curr_id, depth, node_path, edge_path = queue.popleft()
                if depth >= max_depth:
                    continue

                for neighbor_id, edge in _fetch_neighbors(curr_id):
                    if deadline is not None and time.monotonic() >= deadline:
                        truncated = True
                        timed_out = True
                        break
                    if len(visited_edges) >= max_edges or len(visited_nodes) >= max_nodes:
                        truncated = True
                        break

                    if neighbor_id not in visited_nodes:
                        neighbor = _get_cached_entity(neighbor_id)
                        if not neighbor:
                            continue
                        visited_nodes[neighbor_id] = neighbor

                    visited_edges[edge["relationship_id"]] = edge
                    if neighbor_id not in node_path:
                        new_node_path = node_path + [neighbor_id]
                        new_edge_path = edge_path + [edge["relationship_id"]]
                        paths.append(
                            {
                                "depth": depth + 1,
                                "target_entity_id": neighbor_id,
                                "path_entity_ids": new_node_path,
                                "path_relationship_ids": new_edge_path,
                                "relationship_type": edge["relationship_type"],
                                "verification_status": edge["verification_status"],
                                "evidence_ids": edge["evidence_ids"],
                            }
                        )
                        queue.append((neighbor_id, depth + 1, new_node_path, new_edge_path))
                if timed_out:
                    break

        return {
            "root": root,
            "nodes": list(visited_nodes.values()),
            "edges": list(visited_edges.values()),
            "paths": paths,
            "truncated": truncated,
            "timed_out": timed_out,
        }

    def delete_snapshot(
        self, tenant_id: str, project_id: str, graph_version_id: str
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM graph_entities WHERE tenant_id=? AND project_id=? AND graph_version_id=?",
                (tenant_id, project_id, graph_version_id),
            )
            conn.execute(
                "DELETE FROM graph_relationships WHERE tenant_id=? AND project_id=? AND graph_version_id=?",
                (tenant_id, project_id, graph_version_id),
            )

    def delete_by_source(
        self, tenant_id: str, project_id: str, source_resource_id: str
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM graph_entities WHERE tenant_id=? AND project_id=? AND source_resource_id=?",
                (tenant_id, project_id, source_resource_id),
            )
            conn.execute(
                "DELETE FROM graph_relationships WHERE tenant_id=? AND project_id=? AND source_resource_id=?",
                (tenant_id, project_id, source_resource_id),
            )
