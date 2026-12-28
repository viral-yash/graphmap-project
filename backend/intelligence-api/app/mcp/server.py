"""Read-only MCP Server endpoint (Streamable HTTP JSON-RPC 2.0).

Exposes the exact same authorization-aware services as the REST API (TADD Section 16).
Optimized for low-token AI-assistant workflows using compact projections,
per-file deduplication, scoping filters, single-call change context, and
optional token budgets.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_current_access_context, require_project_access
from app.services.retrieval_service import (
    analyze_change_impact,
    compact_dependencies,
    fetch_evidence_map,
    get_change_context,
    get_file_outline,
    search_enterprise_context,
)
from app.services.summary_service import generate_project_dictionary
from app.services.stores import get_active_snapshot_id, graph_repo
from libs.contracts.models import AccessContext

mcp_router = APIRouter()


def _compact_json(data: Any) -> str:
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False)


MCP_TOOLS = [
    {
        "name": "search_enterprise_context",
        "description": "Search authorized enterprise entities and evidence-backed code/doc chunks (compact and deduplicated per file by default).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "query": {"type": "string"},
                "entity_type": {"type": "string"},
                "source_types": {"type": "array", "items": {"type": "string"}},
                "path_prefix": {"type": "string"},
                "limit": {"type": "integer", "default": 25},
                "dedupe_by_file": {"type": "boolean", "default": True},
                "compact": {"type": "boolean", "default": True},
                "max_tokens": {"type": "integer"},
            },
            "required": ["project_id", "query"],
        },
    },
    {
        "name": "get_dependencies",
        "description": "Retrieve bounded direct and transitive dependencies for an entity (compact edge list by default).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "entity_id": {"type": "string"},
                "direction": {"type": "string", "enum": ["outbound", "inbound", "both"], "default": "both"},
                "max_depth": {"type": "integer", "default": 3},
                "compact": {"type": "boolean", "default": True},
                "max_tokens": {"type": "integer"},
            },
            "required": ["project_id", "entity_id"],
        },
    },
    {
        "name": "analyze_change_impact",
        "description": "Perform read-only change-impact analysis with evidence paths and coverage gaps (compact by default).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "change_description": {"type": "string"},
                "target_entity_id": {"type": "string"},
                "max_depth": {"type": "integer", "default": 4},
                "compact": {"type": "boolean", "default": True},
                "max_impacts": {"type": "integer", "default": 40},
                "max_tokens": {"type": "integer"},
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
                "max_chars": {"type": "integer", "default": 500},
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
    {
        "name": "get_change_context",
        "description": "Single-call, token-budgeted edit planner returning ranked unique files with line ranges, matched symbols, compact impacted items, related tests, and optional short snippets.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "query": {"type": "string"},
                "path_prefix": {"type": "string"},
                "max_files": {"type": "integer", "default": 15},
                "include_impacts": {"type": "boolean", "default": True},
                "include_snippets": {"type": "boolean", "default": False},
                "max_tokens": {"type": "integer", "default": 2500},
            },
            "required": ["project_id", "query"],
        },
    },
    {
        "name": "get_file_outline",
        "description": "Return a compact symbol outline (classes, functions, endpoints, tests with line ranges) and direct links for a single indexed file so agents read only the needed lines.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "file_path": {"type": "string"},
                "max_symbols": {"type": "integer", "default": 80},
                "max_tokens": {"type": "integer", "default": 1500},
            },
            "required": ["project_id", "file_path"],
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
                "serverInfo": {"name": "ecip-mcp-local", "version": "1.1.0"},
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
                entity_type=args.get("entity_type"),
                source_types=args.get("source_types"),
                path_prefix=args.get("path_prefix"),
                limit=int(args.get("limit", 25)),
                dedupe_by_file=bool(args.get("dedupe_by_file", True)),
                compact=bool(args.get("compact", True)),
                max_tokens=int(args["max_tokens"]) if args.get("max_tokens") is not None else None,
            )
        elif name == "get_dependencies":
            snap_id = get_active_snapshot_id(ctx.tenant_id, project_id)
            raw = graph_repo.traverse_dependencies(
                tenant_id=ctx.tenant_id,
                project_id=project_id,
                graph_version_id=snap_id or "",
                entity_id=str(args.get("entity_id", "")),
                direction=str(args.get("direction", "both")),
                max_depth=int(args.get("max_depth", 3)),
            )
            if bool(args.get("compact", True)):
                data = compact_dependencies(
                    raw,
                    max_tokens=int(args["max_tokens"]) if args.get("max_tokens") is not None else None,
                )
            else:
                data = raw
        elif name == "analyze_change_impact":
            data = analyze_change_impact(
                tenant_id=ctx.tenant_id,
                project_id=project_id,
                change_description=str(args.get("change_description", "")),
                target_entity_id=args.get("target_entity_id"),
                max_depth=int(args.get("max_depth", 4)),
                created_by=ctx.principal_id,
                compact=bool(args.get("compact", True)),
                max_impacts=int(args.get("max_impacts", 40)),
                max_tokens=int(args["max_tokens"]) if args.get("max_tokens") is not None else None,
            )
        elif name == "get_evidence":
            ev_id = str(args.get("evidence_id", ""))
            max_chars = max(int(args.get("max_chars", 500)), 50)
            ev = fetch_evidence_map(ctx.tenant_id, project_id, [ev_id])
            record = ev.get(ev_id)
            if record and record.get("excerpt") and len(record["excerpt"]) > max_chars:
                record = {**record, "excerpt": record["excerpt"][:max_chars]}
            data = record or {"error": "Evidence not found"}
        elif name == "get_project_dictionary":
            data = generate_project_dictionary(
                tenant_id=ctx.tenant_id,
                project_id=project_id,
                max_terms=int(args.get("max_terms", 35)),
            )
        elif name == "get_change_context":
            data = get_change_context(
                tenant_id=ctx.tenant_id,
                project_id=project_id,
                query=str(args.get("query", "")),
                path_prefix=args.get("path_prefix"),
                max_files=int(args.get("max_files", 15)),
                include_impacts=bool(args.get("include_impacts", True)),
                include_snippets=bool(args.get("include_snippets", False)),
                max_tokens=int(args.get("max_tokens", 2500)),
            )
        elif name == "get_file_outline":
            data = get_file_outline(
                tenant_id=ctx.tenant_id,
                project_id=project_id,
                file_path=str(args.get("file_path", "")),
                max_symbols=int(args.get("max_symbols", 80)),
                max_tokens=int(args.get("max_tokens", 1500)),
            )
        else:
            raise HTTPException(status_code=400, detail={"code": "UNKNOWN_TOOL", "message": f"Unknown MCP tool: {name}"})

        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "result": {"content": [{"type": "text", "text": _compact_json(data)}], "isError": False},
        }

    return {
        "jsonrpc": "2.0",
        "id": rpc_id,
        "error": {"code": -32601, "message": f"Unsupported MCP method: {method}"},
    }
