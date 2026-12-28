"""API auth dependency — resolves server-derived AccessContext."""
from __future__ import annotations

from typing import Optional

from fastapi import Depends, Header, HTTPException, status

from app.core.security import decode_access_token, hash_mcp_token
from app.db.database import connect_db
from libs.contracts.models import AccessContext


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

    # Check standard session token first
    claims = decode_access_token(raw_token)
    if claims:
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
