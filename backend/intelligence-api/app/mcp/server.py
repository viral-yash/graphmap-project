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
from app.core.config import (
    MCP_DEEP_TIMEOUT_SECONDS,
    MCP_MAX_RESPONSE_BYTES,
    MCP_MAX_RESPONSE_TOKENS,
)
from app.services.mcp_guards import (
    QueryComplexityError,
    compact_json,
    enforce_response_budget,
    mcp_retrieval_cache,
)
from app.services.retrieval_service import (
    analyze_change_impact,
    compact_dependencies,
    fetch_evidence_map,
    find_callers,
    get_change_context,
    get_file_outline,
    search_enterprise_context,
    trace_execution_flow,
)
from app.services.summary_service import (
    generate_compact_architecture_summary,
    generate_project_dictionary,
)
from app.services.stores import get_active_snapshot_id, graph_repo
from libs.contracts.models import AccessContext

mcp_router = APIRouter()


def _compact_json(data: Any) -> str:
    return compact_json(data)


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
                "offset": {"type": "integer", "default": 0},
                "cursor": {"type": "string"},
                "dedupe_by_file": {"type": "boolean", "default": True},
                "compact": {"type": "boolean", "default": True},
                "prefer_impl": {"type": "boolean", "default": True},
                "include_tests": {"type": "boolean", "default": True},
                "separate_tests": {"type": "boolean", "default": False},
                "expand_query": {"type": "boolean", "default": True},
                "expand_deps": {"type": "boolean", "default": False},
                "mode": {"type": "string", "enum": ["discovery", "balanced", "deep"]},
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
                "offset": {"type": "integer", "default": 0},
                "cursor": {"type": "string"},
                "max_tokens": {"type": "integer"},
                "timeout_seconds": {"type": "number"},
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
                "mode": {"type": "string", "enum": ["discovery", "balanced", "deep"], "default": "balanced"},
                "max_files": {"type": "integer"},
                "offset": {"type": "integer", "default": 0},
                "cursor": {"type": "string"},
                "timeout_seconds": {"type": "number"},
                "include_impacts": {"type": "boolean"},
                "include_callers": {"type": "boolean"},
                "include_flow": {"type": "boolean"},
                "include_snippets": {"type": "boolean"},
                "expand_deps": {"type": "boolean"},
                "expand_query": {"type": "boolean", "default": True},
                "separate_tests": {"type": "boolean", "default": True},
                "prefer_impl": {"type": "boolean", "default": True},
                "include_tests": {"type": "boolean", "default": True},
                "max_tokens": {"type": "integer"},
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
    {
        "name": "find_callers",
        "description": "Find direct (and optionally indirect) inbound callers and dependents of a symbol or file, preserving INFERRED vs VERIFIED status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "target": {"type": "string"},
                "target_entity_id": {"type": "string"},
                "include_indirect": {"type": "boolean", "default": False},
                "max_depth": {"type": "integer", "default": 2},
                "max_results": {"type": "integer", "default": 30},
                "offset": {"type": "integer", "default": 0},
                "cursor": {"type": "string"},
                "max_tokens": {"type": "integer", "default": 1500},
            },
            "required": ["project_id", "target"],
        },
    },
    {
        "name": "trace_execution_flow",
        "description": "Trace directed execution/dependency chains from a starting symbol, endpoint, or file (prioritizing CALLS and IMPLEMENTS edges).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "start": {"type": "string"},
                "start_entity_id": {"type": "string"},
                "direction": {"type": "string", "enum": ["outbound", "inbound", "both"], "default": "outbound"},
                "max_depth": {"type": "integer", "default": 4},
                "max_paths": {"type": "integer", "default": 8},
                "max_tokens": {"type": "integer", "default": 1800},
            },
            "required": ["project_id", "start"],
        },
    },
    {
        "name": "get_architecture_summary",
        "description": "Return a compact repository-level architecture summary with exact entity/edge totals, repo roles, languages, dependency counts, and key entrypoints.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "max_repos": {"type": "integer", "default": 20},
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
                "serverInfo": {"name": "ecip-mcp-local", "version": "1.3.0"},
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

        snap_id = get_active_snapshot_id(ctx.tenant_id, project_id) or ""
        cacheable = name in {
            "search_enterprise_context",
            "get_dependencies",
            "get_evidence",
            "get_project_dictionary",
            "get_change_context",
            "get_file_outline",
            "find_callers",
            "trace_execution_flow",
            "get_architecture_summary",
        }
        if cacheable and snap_id:
            hit, cached_data = mcp_retrieval_cache.get(ctx.tenant_id, project_id, snap_id, str(name), args)
            if hit:
                return {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {"content": [{"type": "text", "text": _compact_json(cached_data)}], "isError": False},
                }

        try:
            if name == "search_enterprise_context":
                data = search_enterprise_context(
                    tenant_id=ctx.tenant_id,
                    project_id=project_id,
                    query=str(args.get("query", "")),
                    entity_type=args.get("entity_type"),
                    source_types=args.get("source_types"),
                    path_prefix=args.get("path_prefix"),
                    limit=int(args.get("limit", 25)),
                    offset=int(args.get("offset", 0)),
                    cursor=args.get("cursor"),
                    dedupe_by_file=bool(args.get("dedupe_by_file", True)),
                    compact=bool(args.get("compact", True)),
                    prefer_impl=bool(args.get("prefer_impl", True)),
                    include_tests=bool(args.get("include_tests", True)),
                    separate_tests=bool(args.get("separate_tests", False)),
                    expand_query=bool(args.get("expand_query", True)),
                    expand_deps=bool(args.get("expand_deps", False)),
                    mode=args.get("mode"),
                    max_tokens=int(args["max_tokens"]) if args.get("max_tokens") is not None else None,
                )
            elif name == "get_dependencies":
                raw = graph_repo.traverse_dependencies(
                    tenant_id=ctx.tenant_id,
                    project_id=project_id,
                    graph_version_id=snap_id,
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
                    offset=int(args.get("offset", 0)),
                    cursor=args.get("cursor"),
                    max_tokens=int(args["max_tokens"]) if args.get("max_tokens") is not None else None,
                    timeout_seconds=float(args["timeout_seconds"]) if args.get("timeout_seconds") is not None else None,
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
                req_mode = str(args.get("mode", "balanced"))
                req_timeout = (
                    float(args["timeout_seconds"])
                    if args.get("timeout_seconds") is not None
                    else (MCP_DEEP_TIMEOUT_SECONDS if req_mode == "deep" else None)
                )
                data = get_change_context(
                    tenant_id=ctx.tenant_id,
                    project_id=project_id,
                    query=str(args.get("query", "")),
                    path_prefix=args.get("path_prefix"),
                    mode=req_mode,
                    max_files=int(args["max_files"]) if args.get("max_files") is not None else None,
                    offset=int(args.get("offset", 0)),
                    cursor=args.get("cursor"),
                    include_impacts=bool(args["include_impacts"]) if args.get("include_impacts") is not None else None,
                    include_callers=bool(args["include_callers"]) if args.get("include_callers") is not None else None,
                    include_flow=bool(args["include_flow"]) if args.get("include_flow") is not None else None,
                    include_snippets=bool(args["include_snippets"]) if args.get("include_snippets") is not None else None,
                    expand_deps=bool(args["expand_deps"]) if args.get("expand_deps") is not None else None,
                    expand_query=bool(args.get("expand_query", True)),
                    separate_tests=bool(args.get("separate_tests", True)),
                    prefer_impl=bool(args.get("prefer_impl", True)),
                    include_tests=bool(args.get("include_tests", True)),
                    max_tokens=int(args["max_tokens"]) if args.get("max_tokens") is not None else None,
                    timeout_seconds=req_timeout,
                )
            elif name == "get_file_outline":
                data = get_file_outline(
                    tenant_id=ctx.tenant_id,
                    project_id=project_id,
                    file_path=str(args.get("file_path", "")),
                    max_symbols=int(args.get("max_symbols", 80)),
                    max_tokens=int(args.get("max_tokens", 1500)),
                )
            elif name == "find_callers":
                data = find_callers(
                    tenant_id=ctx.tenant_id,
                    project_id=project_id,
                    target=str(args.get("target", "")),
                    target_entity_id=args.get("target_entity_id"),
                    include_indirect=bool(args.get("include_indirect", False)),
                    max_depth=int(args.get("max_depth", 2)),
                    max_results=int(args.get("max_results", 30)),
                    offset=int(args.get("offset", 0)),
                    cursor=args.get("cursor"),
                    max_tokens=int(args.get("max_tokens", 1500)),
                )
            elif name == "trace_execution_flow":
                data = trace_execution_flow(
                    tenant_id=ctx.tenant_id,
                    project_id=project_id,
                    start=str(args.get("start", "")),
                    start_entity_id=args.get("start_entity_id"),
                    direction=str(args.get("direction", "outbound")),
                    max_depth=int(args.get("max_depth", 4)),
                    max_paths=int(args.get("max_paths", 8)),
                    max_tokens=int(args.get("max_tokens", 1800)),
                )
            elif name == "get_architecture_summary":
                data = generate_compact_architecture_summary(
                    tenant_id=ctx.tenant_id,
                    project_id=project_id,
                    max_repos=int(args.get("max_repos", 20)),
                )
            else:
                raise HTTPException(status_code=400, detail={"code": "UNKNOWN_TOOL", "message": f"Unknown MCP tool: {name}"})
        except QueryComplexityError as exc:
            err_payload = {"error": exc.message, "code": exc.code}
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {"content": [{"type": "text", "text": _compact_json(err_payload)}], "isError": True},
            }

        # Enforce hard byte & token ceiling across EVERY MCP tool (including compact=False)
        req_max_tokens = (
            min(int(args["max_tokens"]), MCP_MAX_RESPONSE_TOKENS)
            if args.get("max_tokens") is not None
            else MCP_MAX_RESPONSE_TOKENS
        )
        data = enforce_response_budget(
            data,
            max_bytes=MCP_MAX_RESPONSE_BYTES,
            max_tokens=req_max_tokens,
        )

        if cacheable and snap_id and isinstance(data, dict) and not data.get("timed_out") and not data.get("partial"):
            mcp_retrieval_cache.set(ctx.tenant_id, project_id, snap_id, str(name), args, data)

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
