"""Shared singleton store instances and helper utilities."""
from __future__ import annotations

import json
import uuid
from typing import Optional

from app.core.config import OBJECT_STORE_DIR, SQLITE_DB_PATH
from app.db.database import connect_db
from libs.adapters.graph.repository import LocalGraphRepository
from libs.adapters.storage.object_store import LocalObjectStorageAdapter
from libs.adapters.vector.repository import LocalVectorRepository
from libs.contracts.models import utc_now_iso

SQLITE_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
OBJECT_STORE_DIR.mkdir(parents=True, exist_ok=True)
graph_repo = LocalGraphRepository(SQLITE_DB_PATH)
vector_repo = LocalVectorRepository(SQLITE_DB_PATH)
object_store = LocalObjectStorageAdapter(OBJECT_STORE_DIR)


def record_audit(
    tenant_id: str,
    actor_id: Optional[str],
    action: str,
    resource_type: str,
    resource_id: Optional[str] = None,
    metadata: Optional[dict] = None,
) -> None:
    with connect_db() as conn:
        conn.execute(
            """
            INSERT INTO audit_events (id, tenant_id, actor_id, action, resource_type, resource_id, metadata_json, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                tenant_id,
                actor_id,
                action,
                resource_type,
                resource_id,
                json.dumps(metadata or {}),
                utc_now_iso(),
            ),
        )


def get_active_snapshot_id(tenant_id: str, project_id: str) -> Optional[str]:
    with connect_db() as conn:
        row = conn.execute(
            """
            SELECT active_graph_snapshot_id FROM project_active_graph
            WHERE tenant_id=? AND project_id=?
            """,
            (tenant_id, project_id),
        ).fetchone()
        return row["active_graph_snapshot_id"] if row else None
