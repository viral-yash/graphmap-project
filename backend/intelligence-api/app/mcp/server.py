"""Read-only MCP Server endpoint (Streamable HTTP JSON-RPC 2.0).

Exposes the exact same authorization-aware services as the REST API (TADD Section 16).
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_current_access_context, require_project_access
from app.services.retrieval_service import (
    analyze_change_impact,
    fetch_evidence_map,
    search_enterprise_context,
)
from app.services.summary_service import generate_project_dictionary
from app.services.stores import get_active_snapshot_id, graph_repo
from libs.contracts.models import AccessContext

mcp_router = APIRouter()

MCP_TOOLS = [
    {
        "name": "search_enterprise_context",
        "description": "Search authorized enterprise entities and evidence-backed code/doc chunks (deduplicated per file by default).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 25},
                "dedupe_by_file": {"type": "boolean", "default": True},
                "compact": {"type": "boolean", "default": True},
            },
            "required": ["project_id", "query"],
        },
    },
    {
        "name": "get_dependencies",
        "description": "Retrieve bounded direct and transitive dependencies for an entity.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "entity_id": {"type": "string"},
                "direction": {"type": "string", "enum": ["outbound", "inbound", "both"], "default": "both"},
                "max_depth": {"type": "integer", "default": 3},
            },
            "required": ["project_id", "entity_id"],
        },
    },
    {
        "name": "analyze_change_impact",
        "description": "Perform read-only change-impact analysis with evidence paths and coverage gaps.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "change_description": {"type": "string"},
                "target_entity_id": {"type": "string"},
                "max_depth": {"type": "integer", "default": 4},
            },
            "required": ["project_id", "change_description"],
        },
    },
    {
        "name": "get_evidence",
        "description": "Retrieve traceable source evidence metadata and excerpt.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "evidence_id": {"type": "string"},
            },
            "required": ["project_id", "evidence_id"],
        },
    },
    {
        "name": "get_project_dictionary",
        "description": "Return a tiny (~1K token) repo map and domain concept -> symbol/file dictionary so agents know exact terms on turn 1 with minimal token usage.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "max_terms": {"type": "integer", "default": 35},
            },
            "required": ["project_id"],
        },
    },
]


@mcp_router.get("/mcp/tools")
def list_mcp_tools(ctx: AccessContext = Depends(get_current_access_context)):
    return {"tools": MCP_TOOLS, "tenant_id": ctx.tenant_id, "read_only": True}


@mcp_router.post("/mcp")
def handle_mcp_rpc(
    body: dict[str, Any],
    ctx: AccessContext = Depends(get_current_access_context),
):
    rpc_id = body.get("id")
    method = body.get("method")
    params = body.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "result": {
                "protocolVersion": "2025-03-26",
                "serverInfo": {"name": "ecip-mcp-local", "version": "1.0.0"},
                "capabilities": {"tools": {}},
            },
        }

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rpc_id, "result": {"tools": MCP_TOOLS}}

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        project_id = args.get("project_id", "")
        require_project_access(ctx, project_id)

        if name == "search_enterprise_context":
            data = search_enterprise_context(
                tenant_id=ctx.tenant_id,
                project_id=project_id,
                query=str(args.get("query", "")),
                limit=int(args.get("limit", 25)),
                dedupe_by_file=bool(args.get("dedupe_by_file", True)),
                compact=bool(args.get("compact", True)),
            )
        elif name == "get_dependencies":
            snap_id = get_active_snapshot_id(ctx.tenant_id, project_id)
            data = graph_repo.traverse_dependencies(
                tenant_id=ctx.tenant_id,
                project_id=project_id,
                graph_version_id=snap_id or "",
                entity_id=str(args.get("entity_id", "")),
                direction=str(args.get("direction", "both")),
                max_depth=int(args.get("max_depth", 3)),
            )
        elif name == "analyze_change_impact":
            data = analyze_change_impact(
                tenant_id=ctx.tenant_id,
                project_id=project_id,
                change_description=str(args.get("change_description", "")),
                target_entity_id=args.get("target_entity_id"),
                max_depth=int(args.get("max_depth", 4)),
                created_by=ctx.principal_id,
            )
        elif name == "get_evidence":
            ev_id = str(args.get("evidence_id", ""))
            ev = fetch_evidence_map(ctx.tenant_id, project_id, [ev_id])
            data = ev.get(ev_id) or {"error": "Evidence not found"}
        elif name == "get_project_dictionary":
            data = generate_project_dictionary(
                tenant_id=ctx.tenant_id,
                project_id=project_id,
                max_terms=int(args.get("max_terms", 35)),
            )
        else:
            raise HTTPException(status_code=400, detail={"code": "UNKNOWN_TOOL", "message": f"Unknown MCP tool: {name}"})

        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "result": {"content": [{"type": "text", "text": json.dumps(data)}], "isError": False},
        }

    return {
        "jsonrpc": "2.0",
        "id": rpc_id,
        "error": {"code": -32601, "message": f"Unsupported MCP method: {method}"},
    }
