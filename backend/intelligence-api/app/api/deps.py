"""API auth dependency — resolves server-derived AccessContext.

Supports both standalone local SQLite mode and synchronized Java Control Plane
mode (when ``ECIP_CONTROL_PLANE_URL`` is set).
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Optional

from fastapi import Header, HTTPException, status

from app.core.config import CONTROL_PLANE_URL
from app.core.security import decode_access_token, hash_mcp_token
from app.db.database import connect_db
from libs.contracts.models import AccessContext, utc_now_iso


def _cp_get_json(base_url: str, path: str, raw_token: str) -> Optional[dict[str, Any]]:
    req = urllib.request.Request(
        f"{base_url}{path}",
        headers={"Authorization": f"Bearer {raw_token}", "Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "INVALID_TOKEN", "message": "Control Plane rejected token."},
            )
        return None
    except Exception:
        return None


def _sync_access_context_from_control_plane(raw_token: str) -> Optional[AccessContext]:
    if not CONTROL_PLANE_URL:
        return None
    me = _cp_get_json(CONTROL_PLANE_URL, "/api/v1/auth/me", raw_token)
    if not me:
        return None

    user_id = me.get("id")
    tenant_id = me.get("tenant_id")
    email = (me.get("email") or "").strip().lower()
    display_name = me.get("display_name") or email
    org_name = me.get("organization_name") or tenant_id
    role = me.get("role") or "Viewer"
    if not user_id or not tenant_id:
        return None

    workspaces_resp = _cp_get_json(CONTROL_PLANE_URL, "/api/v1/workspaces", raw_token) or {}
    projects_resp = _cp_get_json(CONTROL_PLANE_URL, "/api/v1/projects", raw_token) or {}
    workspaces = workspaces_resp.get("items") or []
    projects = projects_resp.get("items") or []

    now = utc_now_iso()
    slug = f"{tenant_id}"
    with connect_db() as conn:
        conn.execute(
            """
            INSERT INTO organizations (id, name, slug, status, created_at)
            VALUES (?, ?, ?, 'active', ?)
            ON CONFLICT(id) DO UPDATE SET name=excluded.name, status='active'
            """,
            (tenant_id, org_name, slug, now),
        )
        conn.execute(
            """
            INSERT INTO users (id, email_normalized, display_name, password_hash, status, created_at)
            VALUES (?, ?, ?, 'cp-managed', 'active', ?)
            ON CONFLICT(id) DO UPDATE SET
                email_normalized=excluded.email_normalized,
                display_name=excluded.display_name,
                status='active'
            """,
            (user_id, email, display_name, now),
        )
        conn.execute(
            """
            INSERT INTO organization_memberships (organization_id, user_id, role, status, created_at)
            VALUES (?, ?, ?, 'active', ?)
            ON CONFLICT(organization_id, user_id) DO UPDATE SET role=excluded.role, status='active'
            """,
            (tenant_id, user_id, role, now),
        )
        for ws in workspaces:
            ws_id = ws.get("id")
            if not ws_id:
                continue
            conn.execute(
                """
                INSERT INTO workspaces (id, tenant_id, name, description, status, created_at)
                VALUES (?, ?, ?, ?, 'active', ?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name,
                    description=excluded.description,
                    status='active'
                """,
                (ws_id, tenant_id, ws.get("name") or ws_id, ws.get("description") or "", now),
            )
        for proj in projects:
            proj_id = proj.get("id")
            ws_id = proj.get("workspaceId") or proj.get("workspace_id")
            if not proj_id or not ws_id:
                continue
            conn.execute(
                """
                INSERT INTO projects (id, tenant_id, workspace_id, name, description, context_settings_json, created_at)
                VALUES (?, ?, ?, ?, ?, '{}', ?)
                ON CONFLICT(id) DO UPDATE SET
                    workspace_id=excluded.workspace_id,
                    name=excluded.name,
                    description=excluded.description
                """,
                (proj_id, tenant_id, ws_id, proj.get("name") or proj_id, proj.get("description") or "", now),
            )

    project_grants = [p["id"] for p in projects if p.get("id")]
    return AccessContext(
        principal_id=user_id,
        email=email,
        tenant_id=tenant_id,
        organization_role=role,
        project_grants=project_grants,
        allowed_actions=["read"] if role == "Viewer" else ["read", "write", "analyze"],
        authz_version=1,
    )


def _build_access_context(user_id: str, tenant_id: str) -> Optional[AccessContext]:
    with connect_db() as conn:
        user = conn.execute(
            "SELECT id, email_normalized, status FROM users WHERE id=?", (user_id,)
        ).fetchone()
        if not user or user["status"] != "active":
            return None

        mem = conn.execute(
            """
            SELECT role, status FROM organization_memberships
            WHERE organization_id=? AND user_id=?
            """,
            (tenant_id, user_id),
        ).fetchone()
        if not mem or mem["status"] != "active":
            return None

        role = mem["role"]
        if role in ("Owner", "Admin"):
            proj_rows = conn.execute(
                "SELECT id FROM projects WHERE tenant_id=?", (tenant_id,)
            ).fetchall()
        else:
            proj_rows = conn.execute(
                """
                SELECT project_id AS id FROM project_memberships
                WHERE tenant_id=? AND user_id=? AND status='active'
                """,
                (tenant_id, user_id),
            ).fetchall()

        project_grants = [r["id"] for r in proj_rows]
        return AccessContext(
            principal_id=user["id"],
            email=user["email_normalized"],
            tenant_id=tenant_id,
            organization_role=role,
            project_grants=project_grants,
            allowed_actions=["read"] if role == "Viewer" else ["read", "write", "analyze"],
            authz_version=1,
        )


def get_current_access_context(
    authorization: Optional[str] = Header(default=None),
) -> AccessContext:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "UNAUTHENTICATED", "message": "Missing or invalid Bearer token."},
        )
    raw_token = authorization.split(" ", 1)[1].strip()

    # Check standard session token first (supports both Python JSON & Java pipe tokens)
    claims = decode_access_token(raw_token)
    if claims:
        if CONTROL_PLANE_URL:
            synced = _sync_access_context_from_control_plane(raw_token)
            if synced:
                return synced
        ctx = _build_access_context(claims["sub"], claims["tenant_id"])
        if ctx:
            return ctx

    # Check revocable MCP token
    if raw_token.startswith("ecip_mcp_"):
        t_hash = hash_mcp_token(raw_token)
        with connect_db() as conn:
            row = conn.execute(
                """
                SELECT tenant_id, user_id FROM mcp_access_tokens
                WHERE token_hash=? AND revoked_at IS NULL
                """,
                (t_hash,),
            ).fetchone()
        if row:
            ctx = _build_access_context(row["user_id"], row["tenant_id"])
            if ctx:
                return ctx

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": "INVALID_TOKEN", "message": "Token expired, invalid, or revoked."},
    )


def require_project_access(ctx: AccessContext, project_id: str) -> None:
    if project_id not in ctx.project_grants:
        # Never disclose existence of unauthorized resources across tenants/projects
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "ACCESS_DENIED", "message": "Not authorized to access this project."},
        )
