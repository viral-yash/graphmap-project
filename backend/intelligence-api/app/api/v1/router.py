"""ECIP REST API v1 routes — covers auth, orgs/workspaces/projects, connectors,
local repository scanning, document upload, graph exploration, hybrid search,
change-impact analysis, evidence, ingestion jobs, audit, and MCP token management.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from itertools import chain
from pathlib import Path
from time import perf_counter
from typing import Any, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field

from app.api.deps import get_current_access_context, require_project_access
from app.core.config import PARSER_BUNDLE_VERSION
from app.core.security import (
    create_access_token,
    generate_mcp_token,
    hash_password,
    verify_password,
)
from app.db.database import connect_db
from app.parsers.frontend_links import frontend_links, frontend_http, gateway_routes
from app.services import maintenance, scan_cache
from app.parsers.python_calls import PythonCalls
from app.parsers.java_calls import java_links
from app.parsers.code_parser import (
    parse_document_content,
    parse_generic_code_or_text,
    parse_python_file,
)
from app.services.retrieval_service import (
    analyze_change_impact,
    fetch_evidence_map,
    search_enterprise_context,
)
from app.services.flow import trace_flow
from app.services.snapshot_stats import snapshot_stats
from app.services.summary_service import generate_project_dictionary, generate_project_summary
from app.services.stores import (
    get_active_snapshot_id,
    graph_repo,
    object_store,
    record_audit,
    vector_repo,
)
from libs.contracts.models import AccessContext, utc_now_iso
from libs.ontology.schema import ONTOLOGY_VERSION, Role, SnapshotStatus

router = APIRouter(prefix="/api/v1")


# ---------- Request Models ----------

class LoginRequest(BaseModel):
    email: str
    password: str


class RegisterRequest(BaseModel):
    email: str
    password: str = Field(min_length=6)
    display_name: str
    organization_name: str


class CreateProjectRequest(BaseModel):
    workspace_id: str
    name: str
    description: str = ""


class CreateWorkspaceRequest(BaseModel):
    name: str
    description: str = ""


class CreateConnectorRequest(BaseModel):
    provider: str  # github | jira
    name: str
    auth_type: str = "fine_grained_pat"
    config: dict[str, Any] = Field(default_factory=dict)


class ScanLocalRepoRequest(BaseModel):
    full_name: str
    local_path: str
    force: bool = False
    background: bool = False
    default_branch: str = "main"


class SearchRequest(BaseModel):
    query: str
    source_types: Optional[list[str]] = None
    entity_type: Optional[str] = None
    limit: int = Field(default=20, ge=1, le=50)


class ImpactAnalysisRequest(BaseModel):
    change_description: str
    target_entity_id: Optional[str] = None
    max_depth: int = Field(default=4, ge=1, le=5)


class CreateMcpTokenRequest(BaseModel):
    label: str = "local-antigravity"


# ---------- Auth ----------

@router.post("/auth/login")
def login(req: LoginRequest):
    email = req.email.strip().lower()
    with connect_db() as conn:
        user = conn.execute(
            "SELECT * FROM users WHERE email_normalized=?", (email,)
        ).fetchone()
        if not user or not verify_password(req.password, user["password_hash"]):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "INVALID_CREDENTIALS", "message": "Invalid email or password."},
            )
        mem = conn.execute(
            """SELECT m.organization_id, m.role, o.name AS org_name
               FROM organization_memberships m
               JOIN organizations o ON o.id = m.organization_id
               WHERE m.user_id=? AND m.status='active' LIMIT 1""",
            (user["id"],),
        ).fetchone()
        if not mem:
            raise HTTPException(status_code=403, detail={"code": "NO_ORG", "message": "User has no active organization."})

    token = create_access_token({"sub": user["id"], "tenant_id": mem["organization_id"]})
    record_audit(mem["organization_id"], user["id"], "auth.login", "user", user["id"])
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": user["id"],
            "email": user["email_normalized"],
            "display_name": user["display_name"],
            "tenant_id": mem["organization_id"],
            "organization_name": mem["org_name"],
            "role": mem["role"],
        },
    }


@router.post("/auth/register", status_code=201)
def register(req: RegisterRequest):
    email = req.email.strip().lower()
    now = utc_now_iso()
    user_id = f"usr_{uuid.uuid4().hex[:12]}"
    tenant_id = f"org_{uuid.uuid4().hex[:12]}"
    ws_id = f"ws_{uuid.uuid4().hex[:12]}"
    proj_id = f"proj_{uuid.uuid4().hex[:12]}"
    slug = req.organization_name.strip().lower().replace(" ", "-") + "-" + uuid.uuid4().hex[:4]

    with connect_db() as conn:
        exists = conn.execute("SELECT id FROM users WHERE email_normalized=?", (email,)).fetchone()
        if exists:
            raise HTTPException(status_code=409, detail={"code": "EMAIL_EXISTS", "message": "Email already registered."})

        conn.execute(
            "INSERT INTO organizations (id, name, slug, status, created_at) VALUES (?, ?, ?, 'active', ?)",
            (tenant_id, req.organization_name.strip(), slug, now),
        )
        conn.execute(
            "INSERT INTO users (id, email_normalized, display_name, password_hash, status, created_at) VALUES (?, ?, ?, ?, 'active', ?)",
            (user_id, email, req.display_name.strip(), hash_password(req.password), now),
        )
        conn.execute(
            "INSERT INTO organization_memberships (organization_id, user_id, role, status, created_at) VALUES (?, ?, ?, 'active', ?)",
            (tenant_id, user_id, Role.OWNER.value, now),
        )
        conn.execute(
            "INSERT INTO workspaces (id, tenant_id, name, description, status, created_at) VALUES (?, ?, 'Default Workspace', 'Initial workspace', 'active', ?)",
            (ws_id, tenant_id, now),
        )
        conn.execute(
            "INSERT INTO projects (id, tenant_id, workspace_id, name, description, context_settings_json, created_at) VALUES (?, ?, ?, 'Default Project', 'First ECIP project', '{}', ?)",
            (proj_id, tenant_id, ws_id, now),
        )
        conn.execute(
            "INSERT INTO project_memberships (project_id, user_id, tenant_id, role_override, status) VALUES (?, ?, ?, ?, 'active')",
            (proj_id, user_id, tenant_id, Role.OWNER.value),
        )

    token = create_access_token({"sub": user_id, "tenant_id": tenant_id})
    record_audit(tenant_id, user_id, "auth.register", "organization", tenant_id)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": user_id,
            "email": email,
            "display_name": req.display_name.strip(),
            "tenant_id": tenant_id,
            "organization_name": req.organization_name.strip(),
            "role": Role.OWNER.value,
        },
        "default_project_id": proj_id,
    }


@router.get("/auth/me")
def me(ctx: AccessContext = Depends(get_current_access_context)):
    with connect_db() as conn:
        user = conn.execute("SELECT id, email_normalized, display_name FROM users WHERE id=?", (ctx.principal_id,)).fetchone()
        org = conn.execute("SELECT id, name, slug FROM organizations WHERE id=?", (ctx.tenant_id,)).fetchone()
    return {
        "id": user["id"],
        "email": user["email_normalized"],
        "display_name": user["display_name"],
        "tenant_id": org["id"],
        "organization_name": org["name"],
        "role": ctx.organization_role,
        "project_grants": ctx.project_grants,
    }


# ---------- Workspaces & Projects ----------

@router.get("/workspaces")
def list_workspaces(ctx: AccessContext = Depends(get_current_access_context)):
    with connect_db() as conn:
        rows = conn.execute(
            "SELECT * FROM workspaces WHERE tenant_id=? ORDER BY created_at DESC",
            (ctx.tenant_id,),
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/workspaces", status_code=201)
def create_workspace(req: CreateWorkspaceRequest, ctx: AccessContext = Depends(get_current_access_context)):
    ws_id = f"ws_{uuid.uuid4().hex[:12]}"
    now = utc_now_iso()
    with connect_db() as conn:
        conn.execute(
            "INSERT INTO workspaces (id, tenant_id, name, description, status, created_at) VALUES (?, ?, ?, ?, 'active', ?)",
            (ws_id, ctx.tenant_id, req.name.strip(), req.description.strip(), now),
        )
    record_audit(ctx.tenant_id, ctx.principal_id, "workspace.created", "workspace", ws_id)
    return {"id": ws_id, "tenant_id": ctx.tenant_id, "name": req.name.strip(), "description": req.description.strip(), "created_at": now}


@router.get("/projects")
def list_projects(ctx: AccessContext = Depends(get_current_access_context)):
    with connect_db() as conn:
        rows = conn.execute(
            """SELECT p.*, w.name AS workspace_name,
                      pag.active_graph_snapshot_id
               FROM projects p
               JOIN workspaces w ON w.id = p.workspace_id
               LEFT JOIN project_active_graph pag ON pag.project_id = p.id
               WHERE p.tenant_id=?
               ORDER BY p.created_at DESC""",
            (ctx.tenant_id,),
        ).fetchall()
    items = [dict(r) for r in rows if r["id"] in ctx.project_grants]
    return {"items": items}


@router.post("/projects", status_code=201)
def create_project(req: CreateProjectRequest, ctx: AccessContext = Depends(get_current_access_context)):
    proj_id = f"proj_{uuid.uuid4().hex[:12]}"
    now = utc_now_iso()
    with connect_db() as conn:
        ws = conn.execute("SELECT id FROM workspaces WHERE id=? AND tenant_id=?", (req.workspace_id, ctx.tenant_id)).fetchone()
        if not ws:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Workspace not found."})
        conn.execute(
            "INSERT INTO projects (id, tenant_id, workspace_id, name, description, context_settings_json, created_at) VALUES (?, ?, ?, ?, ?, '{}', ?)",
            (proj_id, ctx.tenant_id, req.workspace_id, req.name.strip(), req.description.strip(), now),
        )
        conn.execute(
            "INSERT INTO project_memberships (project_id, user_id, tenant_id, role_override, status) VALUES (?, ?, ?, ?, 'active')",
            (proj_id, ctx.principal_id, ctx.tenant_id, ctx.organization_role),
        )
    record_audit(ctx.tenant_id, ctx.principal_id, "project.created", "project", proj_id)
    return {"id": proj_id, "tenant_id": ctx.tenant_id, "workspace_id": req.workspace_id, "name": req.name.strip(), "description": req.description.strip(), "created_at": now}


@router.get("/projects/{project_id}/overview")
def project_overview(project_id: str, ctx: AccessContext = Depends(get_current_access_context)):
    require_project_access(ctx, project_id)
    snapshot_id = get_active_snapshot_id(ctx.tenant_id, project_id)
    with connect_db() as conn:
        proj = conn.execute("SELECT * FROM projects WHERE id=? AND tenant_id=?", (project_id, ctx.tenant_id)).fetchone()
        repo_count = conn.execute("SELECT COUNT(*) AS c FROM repositories WHERE tenant_id=? AND project_id=?", (ctx.tenant_id, project_id)).fetchone()["c"]
        conn_count = conn.execute("SELECT COUNT(*) AS c FROM source_connections WHERE tenant_id=? AND project_id=?", (ctx.tenant_id, project_id)).fetchone()["c"]
        doc_count = conn.execute("SELECT COUNT(*) AS c FROM documents WHERE tenant_id=? AND project_id=?", (ctx.tenant_id, project_id)).fetchone()["c"]
        job_count = conn.execute("SELECT COUNT(*) AS c FROM ingestion_jobs WHERE tenant_id=? AND project_id=?", (ctx.tenant_id, project_id)).fetchone()["c"]
        impact_count = conn.execute("SELECT COUNT(*) AS c FROM impact_analyses WHERE tenant_id=? AND project_id=?", (ctx.tenant_id, project_id)).fetchone()["c"]
        retention = maintenance.history(conn, ctx.tenant_id, project_id)
        snap = None
        if snapshot_id:
            snap_row = conn.execute("SELECT * FROM graph_snapshots WHERE id=? AND tenant_id=?", (snapshot_id, ctx.tenant_id)).fetchone()
            snap = dict(snap_row) if snap_row else None
            if snap:
                snap["coverage"] = scan_cache.coverage(conn, (ctx.tenant_id, project_id, snapshot_id))

    by_type, statuses, _, stale = snapshot_stats(ctx.tenant_id, project_id, snapshot_id)
    verified = statuses.get("VERIFIED", 0) + statuses.get("HUMAN_CONFIRMED", 0)
    inferred = statuses.get("INFERRED", 0)
    return {
        "project": dict(proj) if proj else None,
        "active_snapshot": snap,
        "retention": retention,
        "current_parser_version": PARSER_BUNDLE_VERSION,
        "stale_repositories": stale,
        "counts": {
            "entities": sum(by_type.values()),
            "relationships": sum(statuses.values()),
            "verified_edges": verified,
            "inferred_edges": inferred,
            "repositories": repo_count,
            "connections": conn_count,
            "documents": doc_count,
            "jobs": job_count,
            "impact_analyses": impact_count,
        },
        "entities_by_type": by_type,
    }


@router.get("/projects/{project_id}/summary")
def project_summary(project_id: str, ctx: AccessContext = Depends(get_current_access_context)):
    require_project_access(ctx, project_id)
    return generate_project_summary(ctx.tenant_id, project_id)


@router.get("/projects/{project_id}/dictionary")
def project_dictionary(
    project_id: str,
    max_terms: int = Query(default=35, ge=5, le=100),
    ctx: AccessContext = Depends(get_current_access_context),
):
    require_project_access(ctx, project_id)
    return generate_project_dictionary(ctx.tenant_id, project_id, max_terms=max_terms)


# ---------- Connectors & Repositories ----------

@router.get("/projects/{project_id}/connections")
def list_connections(project_id: str, ctx: AccessContext = Depends(get_current_access_context)):
    require_project_access(ctx, project_id)
    with connect_db() as conn:
        rows = conn.execute(
            "SELECT id, tenant_id, project_id, provider, name, auth_type, secret_ref, config_json, status, last_sync_at, created_at FROM source_connections WHERE tenant_id=? AND project_id=?",
            (ctx.tenant_id, project_id),
        ).fetchall()
    return {"items": [{**dict(r), "config": json.loads(r["config_json"] or "{}")} for r in rows]}


@router.post("/projects/{project_id}/connections", status_code=201)
def create_connection(project_id: str, req: CreateConnectorRequest, ctx: AccessContext = Depends(get_current_access_context)):
    require_project_access(ctx, project_id)
    cid = f"conn_{uuid.uuid4().hex[:12]}"
    now = utc_now_iso()
    secret_ref = f"local-vault://{req.provider}/{cid}"
    with connect_db() as conn:
        conn.execute(
            """INSERT INTO source_connections
               (id, tenant_id, project_id, provider, name, auth_type, secret_ref, config_json, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'connected', ?)""",
            (cid, ctx.tenant_id, project_id, req.provider, req.name.strip(), req.auth_type, secret_ref, json.dumps(req.config), now),
        )
    record_audit(ctx.tenant_id, ctx.principal_id, "connection.created", "source_connection", cid, {"provider": req.provider})
    return {"id": cid, "provider": req.provider, "name": req.name.strip(), "secret_ref": secret_ref, "status": "connected", "created_at": now}


@router.get("/projects/{project_id}/repositories")
def list_repositories(project_id: str, ctx: AccessContext = Depends(get_current_access_context)):
    require_project_access(ctx, project_id)
    with connect_db() as conn:
        rows = conn.execute(
            "SELECT * FROM repositories WHERE tenant_id=? AND project_id=? ORDER BY created_at DESC",
            (ctx.tenant_id, project_id),
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


# One writer per project in the single-process local SQLite server.
_scan_lock = threading.Lock()
_scanning = set()


@router.post("/projects/{project_id}/repositories/scan-local", status_code=202)
def scan_local_repository(
    project_id: str,
    req: ScanLocalRepoRequest,
    tasks: BackgroundTasks,
    ctx: AccessContext = Depends(get_current_access_context),
):
    """Local-only ingestion: scan a local repository folder and publish a new graph snapshot!"""
    require_project_access(ctx, project_id)
    target = Path(req.local_path).resolve()
    if not target.exists() or not target.is_dir():
        raise HTTPException(status_code=400, detail={"code": "INVALID_PATH", "message": f"Directory not found: {req.local_path}"})

    root = os.getenv("ECIP_SCAN_ROOT")
    if root and not target.is_relative_to(Path(root).resolve()):
        raise HTTPException(403, "Directory outside configured scan root")
    scope = (ctx.tenant_id, project_id)
    job_id = f"job_{uuid.uuid4().hex[:12]}"
    with _scan_lock:
        if scope in _scanning or len(_scanning) >= 4:
            raise HTTPException(409, detail={"message": "Scan in progress. Retry after it completes."})
        _scanning.add(scope)
    try:
        now = utc_now_iso()
        with connect_db() as db:
            db.execute("""INSERT INTO ingestion_jobs
                (id,tenant_id,project_id,job_type,idempotency_key,status,progress,started_at,created_at)
                VALUES (?,?,?,'local_repo_scan',?,'QUEUED',0,?,?)""", (job_id, *scope, job_id, now, now))
    except Exception:
        with _scan_lock:
            _scanning.discard(scope)
        raise

    def run():
        snap_id = f"snap_{uuid.uuid4().hex[:12]}"
        try:
            with connect_db() as db:
                db.execute("UPDATE ingestion_jobs SET status='RUNNING', progress=5 WHERE id=?", (job_id,))
            return _index_local(project_id, req, ctx, target, job_id, snap_id)
        except Exception:
            with connect_db() as db:
                db.execute("""UPDATE ingestion_jobs SET status='FAILED',error_code='SCAN_FAILED',
                              completed_at=? WHERE id=? AND status!='COMPLETED'""", (utc_now_iso(), job_id))
                db.execute("UPDATE graph_snapshots SET status='FAILED' WHERE id=? AND status='BUILDING'",
                           (snap_id,))
            raise
        finally:
            with _scan_lock:
                _scanning.discard(scope)

    if req.background:
        tasks.add_task(run)
        return {"job_id": job_id, "status": "QUEUED"}
    return run()


def _index_local(project_id, req, ctx, target, job_id, snap_id):
    started = perf_counter()
    warnings = []
    sources, unsupported_files = scan_cache.inventory(target, warnings)
    package = target.name if "__init__.py" in sources and target.name.isidentifier() else None
    loaded = perf_counter()
    now = utc_now_iso()
    repo_id = f"repo_{uuid.uuid4().hex[:10]}"
    commit_sha = uuid.uuid4().hex[:16]
    prev_snap_id = get_active_snapshot_id(ctx.tenant_id, project_id)

    with connect_db() as conn:
        prior = conn.execute(
            "SELECT id,local_path,default_branch FROM repositories WHERE tenant_id=? AND project_id=? AND full_name=?",
            (ctx.tenant_id, project_id, req.full_name),
        ).fetchone()
        if prior:
            repo_id = prior["id"]
        storage_before = maintenance.usage(conn)
        previous_scope = (ctx.tenant_id, project_id, prev_snap_id)
        previous = scan_cache.previous_files(conn, previous_scope, repo_id)
        hits = scan_cache.reusable(previous, sources, package) if not req.force else set()
        if (prior and prior["local_path"] == str(target) and prior["default_branch"] == req.default_branch
                and hits and hits == previous.keys() == sources.keys() and not warnings):
            summary = {"files_scanned": len(hits), "files_with_chunks": len(hits),
                       "unsupported_files": unsupported_files, "files_reused": len(hits),
                       "new_entities": 0, "new_relationships": 0, "new_chunks": 0,
                       "unchanged": True, "warnings": [],
                       "timing_ms": {"total": round((perf_counter() - started) * 1000, 2)}}
            summary["snapshot_id"] = prev_snap_id
            conn.execute("""UPDATE ingestion_jobs SET source_resource_id=?,status='COMPLETED',
                            progress=100,completed_at=?,summary_json=? WHERE id=?""",
                         (repo_id, now, json.dumps(summary), job_id))
            conn.commit()
            record_audit(ctx.tenant_id, ctx.principal_id, "repo.scanned_local", "repository", repo_id, summary)
            return {"job_id": job_id, "snapshot_id": prev_snap_id, "status": "COMPLETED", "summary": summary}
        reuse = {p for p in hits if sources[p][0] == "python"}
        max_ver = conn.execute(
            "SELECT COALESCE(MAX(version_no), 0) AS v FROM graph_snapshots WHERE tenant_id=? AND project_id=?",
            (ctx.tenant_id, project_id),
        ).fetchone()["v"]
        next_ver = max_ver + 1

        # Create BUILDING snapshot
        conn.execute(
            """INSERT INTO graph_snapshots
               (id, tenant_id, project_id, version_no, status, source_manifest_json, ontology_version, parser_version, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (snap_id, ctx.tenant_id, project_id, next_ver, SnapshotStatus.BUILDING.value, json.dumps({"local_repo": req.full_name}), ONTOLOGY_VERSION, PARSER_BUNDLE_VERSION, now),
        )
        conn.execute("UPDATE ingestion_jobs SET source_resource_id=?, progress=15 WHERE id=?",
                     (repo_id, job_id))

    # Replace this source and rebuild project-wide links in the new snapshot only.
    if prev_snap_id:
        with connect_db() as conn:
            scan_cache.stage_reuse(conn, previous_scope, repo_id, reuse)
            # Older rescans generated new source IDs despite upserting the same repository.
            conn.execute("CREATE TEMP TABLE replaced_sources (id TEXT PRIMARY KEY)")
            conn.execute("INSERT INTO replaced_sources VALUES (?)", (repo_id,))
            conn.execute("""
                INSERT OR IGNORE INTO replaced_sources
                SELECT source_resource_id FROM graph_entities
                WHERE tenant_id=? AND project_id=? AND graph_version_id=? AND entity_type='File'
                  AND json_extract(attributes_json,'$.repository')=?
            """, (ctx.tenant_id, project_id, prev_snap_id, req.full_name))
            conn.execute(
                """INSERT OR IGNORE INTO graph_entities (
                       versioned_entity_key, tenant_id, project_id, graph_version_id,
                       entity_id, canonical_key, entity_type, display_name,
                       source_system, source_resource_id, source_external_id,
                       source_version, freshness_state, parser_version,
                       attributes_json, created_at
                   )
                   SELECT tenant_id || '::' || project_id || '::' || ? || '::' || entity_id,
                          tenant_id, project_id, ?,
                          entity_id, canonical_key, entity_type, display_name,
                          source_system, source_resource_id, source_external_id,
                          source_version, freshness_state, parser_version,
                          attributes_json, created_at
                   FROM graph_entities
                   WHERE tenant_id=? AND project_id=? AND graph_version_id=? AND (source_resource_id IS NULL OR source_resource_id NOT IN replaced_sources OR (source_resource_id=? AND entity_id IN keep_ids))""",
                (snap_id, snap_id, ctx.tenant_id, project_id, prev_snap_id, repo_id),
            )
            conn.execute(
                """INSERT OR IGNORE INTO graph_relationships (
                       relationship_id, tenant_id, project_id, graph_version_id,
                       source_entity_id, target_entity_id, relationship_type,
                       verification_status, evidence_ids_json, source_resource_id,
                       extractor_name, extractor_version, source_version,
                       observed_at, last_verified_at, confidence
                   )
                   SELECT relationship_id, tenant_id, project_id, ?,
                          source_entity_id, target_entity_id, relationship_type,
                          verification_status, evidence_ids_json, source_resource_id,
                          extractor_name, extractor_version, source_version,
                          observed_at, last_verified_at, confidence
                   FROM graph_relationships
                   WHERE extractor_name IS NOT 'python-linker' AND extractor_name IS NOT 'frontend-http' AND tenant_id=? AND project_id=? AND graph_version_id=? AND (source_resource_id IS NULL OR source_resource_id NOT IN replaced_sources OR (source_resource_id=? AND (extractor_name='python-ast' AND source_entity_id IN keep_ids)))""",
                (snap_id, ctx.tenant_id, project_id, prev_snap_id, repo_id),
            )
            conn.execute(
                """INSERT OR REPLACE INTO vector_chunks (
                       chunk_id, tenant_id, project_id, graph_version_id,
                       source_type, source_resource_id, file_path, symbol_fqn,
                       language, chunk_type, line_start, line_end,
                       source_version, evidence_id, text, metadata_json
                   )
                   SELECT (CASE WHEN instr(chunk_id, '__') > 0 THEN substr(chunk_id, 1, instr(chunk_id, '__') - 1) ELSE chunk_id END) || '__' || substr(?, 1, 12),
                          tenant_id, project_id, ?,
                          source_type, source_resource_id, file_path, symbol_fqn,
                          language, chunk_type, line_start, line_end,
                          source_version, evidence_id, text, metadata_json
                   FROM vector_chunks
                   WHERE tenant_id=? AND project_id=? AND graph_version_id=? AND (source_resource_id IS NULL OR source_resource_id NOT IN replaced_sources OR (source_resource_id=? AND file_path IN keep_paths))""",
                (snap_id, snap_id, ctx.tenant_id, project_id, prev_snap_id, repo_id),
            )

    copied = perf_counter()
    files_scanned = len(sources)
    batch_entities: list[tuple] = []
    batch_edges: list[tuple] = []
    batch_chunks: list[tuple] = []
    batch_evidence: list[tuple] = []

    def add_edge(edge):
        batch_edges.append((
            edge["relationship_id"], edge["tenant_id"], edge["project_id"], edge["graph_version_id"],
            edge["source_entity_id"], edge["target_entity_id"], edge["relationship_type"],
            edge["verification_status"], json.dumps(edge.get("evidence_ids", [])),
            edge.get("source_resource_id"), edge.get("extractor_name"), edge.get("extractor_version"),
            edge.get("source_version"), edge.get("observed_at"), edge.get("last_verified_at"),
            edge.get("confidence"),
        ))

    calls = PythonCalls(package)
    files = {}
    frontend_sources = {}
    java_sources = {}
    symbols = {}
    entities = {}
    searchable_files = len(reuse)
    for index, (rel, (lang, content, digest)) in enumerate(sources.items()):
        if req.background and index and index % 250 == 0:
            with connect_db() as progress_db:
                progress_db.execute("UPDATE ingestion_jobs SET progress=? WHERE id=?",
                                    (15 + index * 55 // len(sources), job_id))
        if rel in reuse:
            continue
        # Repeated snapshots share immutable evidence and facts within the same repository.
        fingerprint = json.dumps([PARSER_BUNDLE_VERSION, package, digest])
        version = hashlib.sha256(fingerprint.encode()).hexdigest()[:32]
        if lang == "python":
            res = parse_python_file(
                calls=calls,
                tenant_id=ctx.tenant_id, project_id=project_id, graph_version_id=snap_id,
                repo_id=repo_id, repo_name=req.full_name, rel_path=rel, content=content, commit_sha=version,
            )
        else:
            res = parse_generic_code_or_text(
                tenant_id=ctx.tenant_id, project_id=project_id, graph_version_id=snap_id,
                repo_id=repo_id, repo_name=req.full_name, rel_path=rel, content=content, language=lang, commit_sha=version,
            )

        if not res.get("warning"):
            res["entities"][0]["attributes"].update(scan_hash=digest, package_root=package)
        files[rel] = (res["entities"][0], res["evidence"][0]["evidence_id"])
        if lang == "json" and '"AWS::Serverless::Function"' in content:
            res["entities"][0]["attributes"]["gateway_routes"] = list(gateway_routes(rel, content))
        if lang == "java":
            java_sources[rel] = content
        if lang in ("typescript", "javascript"):
            frontend_sources[rel] = content
            for symbol in res["entities"][1:]:
                symbols[rel, symbol["display_name"]] = symbol
        searchable_files += bool(res["chunks"])
        if res.get("warning"):
            warnings.append(res["warning"])
        entities.update((item["entity_id"], item) for item in res["entities"])
        for edge in res["relationships"]:
            add_edge(edge)
        for chk in res["chunks"]:
            batch_chunks.append((
                chk["chunk_id"], chk["tenant_id"], chk["project_id"], chk["graph_version_id"],
                chk["source_type"], chk.get("source_resource_id"), chk.get("file_path"),
                chk.get("symbol_fqn"), chk.get("language"), chk.get("chunk_type", "code"),
                chk.get("line_start"), chk.get("line_end"), chk.get("source_version"),
                chk.get("evidence_id"), chk["text"], json.dumps(chk.get("metadata", {})),
            ))
        for ev in res["evidence"]:
            batch_evidence.append((
                ev["evidence_id"], ev["tenant_id"], ev["project_id"], ev["source_type"],
                ev["source_resource_id"], ev["external_source_id"], ev["source_version"],
                json.dumps(ev["locator"]), ev["excerpt"], ev["content_hash"],
                ev["extractor"], ev["extractor_version"], ev["observed_at"],
            ))


    for edge in java_links(java_sources, files, entities, warnings):
        add_edge(edge)
    for edge in frontend_links(frontend_sources, files, symbols, warnings):
        add_edge(edge)
    entities.update((symbol["entity_id"], symbol) for symbol in symbols.values())
    for ent in entities.values():
        key = f"{ent['tenant_id']}::{ent['project_id']}::{ent['graph_version_id']}::{ent['entity_id']}"
        batch_entities.append((
            key, ent["tenant_id"], ent["project_id"], ent["graph_version_id"],
            ent["entity_id"], ent["canonical_key"], ent["entity_type"], ent["display_name"],
            ent["source_system"], ent.get("source_resource_id"), ent.get("source_external_id"),
            ent.get("source_version"), ent.get("freshness_state", "current"), ent.get("parser_version"),
            json.dumps(ent.get("attributes", {})), ent["created_at"],
        ))
    if req.background:
        with connect_db() as progress_db:
            progress_db.execute("UPDATE ingestion_jobs SET progress=75 WHERE id=?", (job_id,))
    parsed = perf_counter()
    new_entities = len(batch_entities)
    new_chunks = len(batch_chunks)

    # Single-transaction bulk insert (100x faster than per-row commits)
    with connect_db() as conn:
        if batch_entities:
            conn.executemany(
                """INSERT OR REPLACE INTO graph_entities (
                       versioned_entity_key, tenant_id, project_id, graph_version_id,
                       entity_id, canonical_key, entity_type, display_name,
                       source_system, source_resource_id, source_external_id,
                       source_version, freshness_state, parser_version,
                       attributes_json, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                batch_entities,
            )
        scope = (ctx.tenant_id, project_id, snap_id)
        new_edges = len(batch_edges)
        insert_edges = """INSERT OR REPLACE INTO graph_relationships (
                       relationship_id, tenant_id, project_id, graph_version_id,
                       source_entity_id, target_entity_id, relationship_type,
                       verification_status, evidence_ids_json, source_resource_id,
                       extractor_name, extractor_version, source_version,
                       observed_at, last_verified_at, confidence
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"""
        conn.executemany(insert_edges, batch_edges)
        batch_edges.clear()
        linking = perf_counter()
        for edge in chain(calls.resolve(conn, scope, now), frontend_http(conn, scope)):
            add_edge(edge)
            if edge["source_resource_id"] == repo_id:
                new_edges += 1
        conn.executemany(insert_edges, batch_edges)
        linked = perf_counter()
        if batch_chunks:
            conn.executemany(
                """INSERT OR REPLACE INTO vector_chunks (
                       chunk_id, tenant_id, project_id, graph_version_id,
                       source_type, source_resource_id, file_path, symbol_fqn,
                       language, chunk_type, line_start, line_end,
                       source_version, evidence_id, text, metadata_json
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                batch_chunks,
            )
        if batch_evidence:
            conn.executemany(
                """INSERT OR IGNORE INTO source_evidence (
                       evidence_id, tenant_id, project_id, source_type, source_resource_id, external_source_id,
                       source_version, locator_json, excerpt, content_hash, extractor, extractor_version, observed_at, status
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'current')""",
                batch_evidence,
            )
        total_entities = conn.execute(
            "SELECT COUNT(*) AS c FROM graph_entities WHERE tenant_id=? AND project_id=? AND graph_version_id=?",
            (ctx.tenant_id, project_id, snap_id),
        ).fetchone()["c"]
        total_edges = conn.execute(
            "SELECT COUNT(*) AS c FROM graph_relationships WHERE tenant_id=? AND project_id=? AND graph_version_id=?",
            (ctx.tenant_id, project_id, snap_id),
        ).fetchone()["c"]
    done_at = utc_now_iso()

    # Publish snapshot atomically in SQLite transaction (last-known-good pattern)
    with connect_db() as conn:
        conn.execute(
            """INSERT INTO repositories
               (id, tenant_id, project_id, provider_repo_id, full_name, default_branch, last_commit_sha, selected, status, local_path, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 1, 'indexed', ?, ?)
               ON CONFLICT(tenant_id, project_id, full_name) DO UPDATE SET
               default_branch=excluded.default_branch, last_commit_sha=excluded.last_commit_sha, local_path=excluded.local_path, status='indexed'""",
            (repo_id, ctx.tenant_id, project_id, repo_id, req.full_name, req.default_branch, commit_sha, str(target), now),
        )
        if prev_snap_id:
            conn.execute("UPDATE graph_snapshots SET status=? WHERE id=?", (SnapshotStatus.RETAINED.value, prev_snap_id))
        conn.execute(
            """UPDATE graph_snapshots
               SET status=?, entity_count=?, relationship_count=?, published_at=?
               WHERE id=?""",
            (SnapshotStatus.PUBLISHED.value, total_entities, total_edges, done_at, snap_id),
        )
        conn.execute(
            """INSERT INTO project_active_graph (project_id, tenant_id, active_graph_snapshot_id, authz_version, updated_at)
               VALUES (?, ?, ?, 1, ?)
               ON CONFLICT(project_id) DO UPDATE SET active_graph_snapshot_id=excluded.active_graph_snapshot_id, updated_at=excluded.updated_at""",
            (project_id, ctx.tenant_id, snap_id, done_at),
        )
        finished = perf_counter()
        summary = {
            "snapshot_id": snap_id,
            "snapshot_entities": total_entities,
            "snapshot_relationships": total_edges,
            "files_reused": len(reuse),
            "unchanged": False,
            "timing_ms": {key: round((end - start) * 1000, 2) for key, start, end in (
                ("inventory", started, loaded), ("copy", loaded, copied), ("parse", copied, parsed),
                ("link", linking, linked), ("write", parsed, linking), ("finalize", linked, finished),
                ("total", started, finished))},
            "files_scanned": files_scanned,
            "files_with_chunks": searchable_files,
            "unsupported_files": unsupported_files,
            "new_entities": new_entities,
            "new_relationships": new_edges,
            "new_chunks": new_chunks,
            "warnings": warnings[:10],
        }
        conn.execute(
            "UPDATE ingestion_jobs SET status='COMPLETED', progress=100, summary_json=?, completed_at=? WHERE id=?",
            (json.dumps(summary), done_at, job_id),
        )

    maintenance.after_publish(ctx.tenant_id, project_id, job_id, summary, storage_before)
    record_audit(ctx.tenant_id, ctx.principal_id, "repo.scanned_local", "repository", repo_id, summary)
    return {"job_id": job_id, "snapshot_id": snap_id, "status": "COMPLETED", "summary": summary}


# ---------- Documents ----------

@router.get("/projects/{project_id}/documents")
def list_documents(project_id: str, ctx: AccessContext = Depends(get_current_access_context)):
    require_project_access(ctx, project_id)
    with connect_db() as conn:
        rows = conn.execute(
            "SELECT * FROM documents WHERE tenant_id=? AND project_id=? ORDER BY created_at DESC",
            (ctx.tenant_id, project_id),
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/projects/{project_id}/documents", status_code=201)
async def upload_document(
    project_id: str,
    file: UploadFile = File(...),
    ctx: AccessContext = Depends(get_current_access_context),
):
    require_project_access(ctx, project_id)
    filename = Path(file.filename or "upload.txt").name
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext not in ("md", "txt", "json", "pdf"):
        raise HTTPException(status_code=400, detail={"code": "UNSUPPORTED_FORMAT", "message": "Only PDF, MD, JSON, and TXT documents are supported."})

    raw = await file.read()
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail={"code": "FILE_TOO_LARGE", "message": "Max upload size is 10 MB."})

    doc_id = f"doc_{uuid.uuid4().hex[:12]}"
    key = f"tenants/{ctx.tenant_id}/projects/{project_id}/documents/{doc_id}/{filename}"
    storage_key, checksum = object_store.put_object(key, raw)
    now = utc_now_iso()

    snap_id = get_active_snapshot_id(ctx.tenant_id, project_id)
    chunk_count = 0
    if snap_id:
        parsed = parse_document_content(
            tenant_id=ctx.tenant_id, project_id=project_id, graph_version_id=snap_id,
            document_id=doc_id, filename=filename, fmt=ext, raw_bytes=raw, checksum=checksum,
        )
        for ent in parsed["entities"]:
            graph_repo.upsert_entity(ent)
        for chk in parsed["chunks"]:
            vector_repo.upsert_chunk(chk)
        chunk_count = len(parsed["chunks"])
        with connect_db() as conn:
            for ev in parsed["evidence"]:
                conn.execute(
                    """INSERT OR REPLACE INTO source_evidence
                       (evidence_id, tenant_id, project_id, source_type, source_resource_id, external_source_id,
                        source_version, locator_json, excerpt, content_hash, extractor, extractor_version, observed_at, status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'current')""",
                    (
                        ev["evidence_id"], ev["tenant_id"], ev["project_id"], ev["source_type"],
                        ev["source_resource_id"], ev["external_source_id"], ev["source_version"],
                        json.dumps(ev["locator"]), ev["excerpt"], ev["content_hash"],
                        ev["extractor"], ev["extractor_version"], ev["observed_at"],
                    ),
                )

    with connect_db() as conn:
        conn.execute(
            """INSERT INTO documents
               (id, tenant_id, project_id, filename, storage_key, checksum, format, size_bytes, parse_state, chunk_count, uploaded_by, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'indexed', ?, ?, ?)""",
            (doc_id, ctx.tenant_id, project_id, filename, storage_key, checksum, ext, len(raw), chunk_count, ctx.principal_id, now),
        )
    record_audit(ctx.tenant_id, ctx.principal_id, "document.uploaded", "document", doc_id, {"filename": filename})
    return {"id": doc_id, "filename": filename, "format": ext, "checksum": checksum, "chunk_count": chunk_count, "size_bytes": len(raw)}


@router.delete("/documents/{document_id}")
def delete_document(document_id: str, ctx: AccessContext = Depends(get_current_access_context)):
    with connect_db() as conn:
        doc = conn.execute("SELECT * FROM documents WHERE id=? AND tenant_id=?", (document_id, ctx.tenant_id)).fetchone()
        if not doc:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Document not found."})
        require_project_access(ctx, doc["project_id"])
        conn.execute("DELETE FROM documents WHERE id=? AND tenant_id=?", (document_id, ctx.tenant_id))
        conn.execute("DELETE FROM source_evidence WHERE tenant_id=? AND project_id=? AND source_resource_id=?", (ctx.tenant_id, doc["project_id"], document_id))
    object_store.delete_object(doc["storage_key"])
    graph_repo.delete_by_source(ctx.tenant_id, doc["project_id"], document_id)
    vector_repo.delete_by_source(ctx.tenant_id, doc["project_id"], document_id)
    record_audit(ctx.tenant_id, ctx.principal_id, "document.deleted", "document", document_id)
    return {"deleted": True, "document_id": document_id}


# ---------- Knowledge Graph & Entities ----------

@router.get("/projects/{project_id}/graph")
def get_project_graph(
    project_id: str,
    q: Optional[str] = Query(default=None),
    entity_type: Optional[str] = Query(default=None),
    ctx: AccessContext = Depends(get_current_access_context),
):
    require_project_access(ctx, project_id)
    snap_id = get_active_snapshot_id(ctx.tenant_id, project_id)
    if not snap_id:
        return {"graph_version_id": None, "nodes": [], "edges": []}
    nodes = graph_repo.list_entities(ctx.tenant_id, project_id, snap_id, entity_type=entity_type,
                                     search=q, limit=201)
    ids = [node["entity_id"] for node in nodes[:200]]
    edges = graph_repo.visible_edges(ctx.tenant_id, project_id, snap_id, ids)
    return {"graph_version_id": snap_id, "nodes": nodes[:200], "edges": edges[:500],
            "truncated": len(nodes) > 200 or len(edges) > 500}


@router.get("/projects/{project_id}/entities/{entity_id}/flow")
def execution_flow(project_id: str, entity_id: str, incoming: bool = False,
                   depth: int = Query(default=4, ge=1, le=6),
                   ctx: AccessContext = Depends(get_current_access_context)):
    require_project_access(ctx, project_id)
    snap = get_active_snapshot_id(ctx.tenant_id, project_id)
    if not snap or not graph_repo.get_entity(ctx.tenant_id, project_id, snap, entity_id):
        raise HTTPException(status_code=404, detail="Entity unavailable in active snapshot")
    flow = trace_flow((ctx.tenant_id, project_id, snap), entity_id, depth, incoming)
    ids = [eid for step in flow["steps"] for eid in step["evidence_ids"][:3]]
    flow["evidence"] = fetch_evidence_map(ctx.tenant_id, project_id, ids)
    return flow


@router.get("/projects/{project_id}/entities")
def list_entities(
    project_id: str,
    entity_type: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    ctx: AccessContext = Depends(get_current_access_context),
):
    require_project_access(ctx, project_id)
    snap_id = get_active_snapshot_id(ctx.tenant_id, project_id)
    if not snap_id:
        return {"graph_version_id": None, "items": []}
    items = graph_repo.list_entities(ctx.tenant_id, project_id, snap_id, entity_type=entity_type, search=q, limit=200)
    return {"graph_version_id": snap_id, "items": items}


@router.get("/projects/{project_id}/entities/{entity_id}/dependencies")
def get_entity_dependencies(
    project_id: str,
    entity_id: str,
    direction: str = Query(default="both"),
    max_depth: int = Query(default=3, ge=1, le=5),
    ctx: AccessContext = Depends(get_current_access_context),
):
    require_project_access(ctx, project_id)
    snap_id = get_active_snapshot_id(ctx.tenant_id, project_id)
    if not snap_id:
        return {"root": None, "nodes": [], "edges": [], "paths": [], "truncated": False}
    result = graph_repo.traverse_dependencies(
        tenant_id=ctx.tenant_id,
        project_id=project_id,
        graph_version_id=snap_id,
        entity_id=entity_id,
        direction=direction,
        max_depth=max_depth,
    )
    ev_ids = [eid for p in result["paths"] for eid in p.get("evidence_ids", [])]
    result["evidence"] = fetch_evidence_map(ctx.tenant_id, project_id, ev_ids)
    result["graph_version_id"] = snap_id
    return result


# ---------- Search & Impact Analysis ----------

@router.post("/projects/{project_id}/search")
def search_context(
    project_id: str,
    req: SearchRequest,
    ctx: AccessContext = Depends(get_current_access_context),
):
    require_project_access(ctx, project_id)
    return search_enterprise_context(
        tenant_id=ctx.tenant_id,
        project_id=project_id,
        query=req.query,
        source_types=req.source_types,
        entity_type=req.entity_type,
        limit=req.limit,
    )


@router.post("/projects/{project_id}/impact-analyses")
def create_impact_analysis(
    project_id: str,
    req: ImpactAnalysisRequest,
    ctx: AccessContext = Depends(get_current_access_context),
):
    require_project_access(ctx, project_id)
    result = analyze_change_impact(
        tenant_id=ctx.tenant_id,
        project_id=project_id,
        change_description=req.change_description,
        target_entity_id=req.target_entity_id,
        max_depth=req.max_depth,
        created_by=ctx.principal_id,
    )
    record_audit(ctx.tenant_id, ctx.principal_id, "impact_analysis.created", "impact_analysis", result["analysis_id"])
    return result


@router.get("/projects/{project_id}/impact-analyses")
def list_impact_analyses(project_id: str, ctx: AccessContext = Depends(get_current_access_context)):
    require_project_access(ctx, project_id)
    with connect_db() as conn:
        rows = conn.execute(
            "SELECT id, change_description, base_graph_version_id, result_json, created_at FROM impact_analyses WHERE tenant_id=? AND project_id=? ORDER BY created_at DESC LIMIT 30",
            (ctx.tenant_id, project_id),
        ).fetchall()
    return {"items": [json.loads(r["result_json"]) for r in rows]}


@router.get("/projects/{project_id}/evidence/{evidence_id}")
def get_evidence(project_id: str, evidence_id: str, ctx: AccessContext = Depends(get_current_access_context)):
    require_project_access(ctx, project_id)
    ev_map = fetch_evidence_map(ctx.tenant_id, project_id, [evidence_id])
    if evidence_id not in ev_map:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Evidence not found."})
    return ev_map[evidence_id]


# ---------- Jobs, Snapshots, Audit & MCP Tokens ----------

@router.get("/projects/{project_id}/jobs/{job_id}")
def get_job(project_id: str, job_id: str, ctx: AccessContext = Depends(get_current_access_context)):
    require_project_access(ctx, project_id)
    with connect_db() as db:
        row = db.execute("""SELECT status,progress,error_code,summary_json FROM ingestion_jobs
                            WHERE tenant_id=? AND project_id=? AND id=?""",
                         (ctx.tenant_id, project_id, job_id)).fetchone()
    if not row:
        raise HTTPException(404, "Job not found")
    return {"job_id": job_id, "status": row["status"], "progress": row["progress"],
            "error_code": row["error_code"], "summary": json.loads(row["summary_json"])}


@router.get("/projects/{project_id}/jobs")
def list_jobs(project_id: str, ctx: AccessContext = Depends(get_current_access_context)):
    require_project_access(ctx, project_id)
    with connect_db() as conn:
        rows = conn.execute(
            "SELECT * FROM ingestion_jobs WHERE tenant_id=? AND project_id=? ORDER BY created_at DESC LIMIT 50",
            (ctx.tenant_id, project_id),
        ).fetchall()
    return {"items": [{**dict(r), "summary": json.loads(r["summary_json"] or "{}")} for r in rows]}


@router.get("/projects/{project_id}/graph-versions")
def list_graph_versions(project_id: str, ctx: AccessContext = Depends(get_current_access_context)):
    require_project_access(ctx, project_id)
    with connect_db() as conn:
        rows = conn.execute(
            "SELECT * FROM graph_snapshots WHERE tenant_id=? AND project_id=? ORDER BY version_no DESC",
            (ctx.tenant_id, project_id),
        ).fetchall()
    return {"items": [{**dict(r), "source_manifest": json.loads(r["source_manifest_json"] or "{}")} for r in rows]}


@router.get("/audit-events")
def list_audit_events(ctx: AccessContext = Depends(get_current_access_context)):
    with connect_db() as conn:
        rows = conn.execute(
            "SELECT * FROM audit_events WHERE tenant_id=? ORDER BY timestamp DESC LIMIT 100",
            (ctx.tenant_id,),
        ).fetchall()
    return {"items": [{**dict(r), "metadata": json.loads(r["metadata_json"] or "{}")} for r in rows]}


@router.get("/mcp-tokens")
def list_mcp_tokens(ctx: AccessContext = Depends(get_current_access_context)):
    with connect_db() as conn:
        rows = conn.execute(
            "SELECT id, label, scopes_json, revoked_at, created_at FROM mcp_access_tokens WHERE tenant_id=? AND user_id=? ORDER BY created_at DESC",
            (ctx.tenant_id, ctx.principal_id),
        ).fetchall()
    return {"items": [{**dict(r), "scopes": json.loads(r["scopes_json"] or '["read"]')} for r in rows]}


@router.post("/mcp-tokens", status_code=201)
def create_mcp_token(req: CreateMcpTokenRequest, ctx: AccessContext = Depends(get_current_access_context)):
    raw, hashed = generate_mcp_token()
    tid = f"mcpt_{uuid.uuid4().hex[:12]}"
    now = utc_now_iso()
    with connect_db() as conn:
        conn.execute(
            "INSERT INTO mcp_access_tokens (id, tenant_id, user_id, label, token_hash, scopes_json, created_at) VALUES (?, ?, ?, ?, ?, '[\"read\"]', ?)",
            (tid, ctx.tenant_id, ctx.principal_id, req.label.strip(), hashed, now),
        )
    record_audit(ctx.tenant_id, ctx.principal_id, "mcp_token.created", "mcp_access_token", tid)
    return {"id": tid, "label": req.label.strip(), "token": raw, "created_at": now}


@router.delete("/mcp-tokens/{token_id}")
def revoke_mcp_token(token_id: str, ctx: AccessContext = Depends(get_current_access_context)):
    now = utc_now_iso()
    with connect_db() as conn:
        conn.execute(
            "UPDATE mcp_access_tokens SET revoked_at=? WHERE id=? AND tenant_id=? AND user_id=?",
            (now, token_id, ctx.tenant_id, ctx.principal_id),
        )
    record_audit(ctx.tenant_id, ctx.principal_id, "mcp_token.revoked", "mcp_access_token", token_id)
    return {"revoked": True, "id": token_id}
