"""Retrieval, GraphRAG Context Assembly, and Change Impact Analysis services.

Follows SRS Section 9 & TADD Sections 14-15:
- Authorization checked BEFORE retrieval
- Deterministic exact lookup + hybrid lexical/TF-IDF + bounded graph traversal
- No vector-only dependency claims
- Explicit verification status & coverage gaps
"""
from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any, Optional

from app.core.config import (
    DEFAULT_MAX_DEPTH,
    IMPACT_MAX_DEPTH,
    MAX_GRAPH_EDGES,
    MAX_GRAPH_NODES,
    MCP_DEEP_TIMEOUT_SECONDS,
    MCP_IMPACT_TIMEOUT_SECONDS,
    MCP_MAX_PAGE_SIZE,
)
from app.db.database import connect_db
from app.services.flow import trace_flow
from app.services.mcp_guards import (
    count_tokens,
    encode_cursor,
    paginate_list,
    resolve_offset,
    validate_query_complexity,
)
from app.services.stores import get_active_snapshot_id, graph_repo, vector_repo
from libs.adapters.vector.embeddings import reciprocal_rank_fusion
from libs.adapters.vector.repository import is_test_path, query_asks_for_tests
from libs.contracts.models import utc_now_iso
from libs.ontology.schema import EntityType, ImpactCategory, VerificationStatus

_RETRIEVAL_MODES: dict[str, dict[str, Any]] = {
    "discovery": {
        "max_files": 60,
        "max_tokens": 1500,
        "include_impacts": False,
        "include_callers": False,
        "include_flow": False,
        "include_snippets": False,
        "expand_deps": False,
    },
    "balanced": {
        "max_files": 20,
        "max_tokens": 2500,
        "include_impacts": True,
        "include_callers": False,
        "include_flow": False,
        "include_snippets": False,
        "expand_deps": False,
    },
    "deep": {
        "max_files": 30,
        "max_tokens": 5000,
        "include_impacts": True,
        "include_callers": True,
        "include_flow": True,
        "include_snippets": True,
        "expand_deps": True,
    },
}

_DOMAIN_EXPANSIONS: dict[str, list[str]] = {
    "manageengine": ["manage_engine", "servicedesk", "sdp_client"],
    "manage_engine": ["manageengine", "servicedesk", "sdp_client"],
    "servicedesk": ["service_desk", "sdp_client", "manageengine"],
    "sdp": ["sdp_client", "servicedesk", "webhook_sdp"],
    "sdp_client": ["sdpclient", "servicedesk", "manageengine"],
    "webhook_sdp": ["webhook_remediation_sdp", "sdp_client"],
    "remediation_ticket": ["remediation_tickets", "webhook_remediation_sdp"],
}


def expand_query_terms(query: str, *, max_extra_queries: int = 1) -> list[str]:
    """Generate focused deterministic identifier variants (avoids generic noise)."""
    q_clean = (query or "").strip()
    if not q_clean:
        return []
    tokens = _extract_nl_tokens(q_clean)
    extra_terms: list[str] = []
    for tok in tokens:
        if "_" in tok:
            joined = tok.replace("_", "")
            if len(joined) >= 4 and joined not in tokens:
                extra_terms.append(joined)
        for syn in _DOMAIN_EXPANSIONS.get(tok, []):
            if syn not in tokens and syn not in extra_terms:
                extra_terms.append(syn)
    unique_extra = list(dict.fromkeys(extra_terms))
    if not unique_extra:
        return []
    # Return one compact high-signal variant query (keeps latency & precision tight)
    return [" ".join(unique_extra[:4])][:max_extra_queries]


def _detect_coverage_gaps(
    *,
    tenant_id: str,
    project_id: str,
    snapshot_id: str,
    truncated: bool,
    include_tests: bool,
    expanded_variants: list[str],
    base_gaps: Optional[list[str]] = None,
) -> list[str]:
    gaps = list(base_gaps or [])
    if truncated:
        gaps.append("Results truncated by limit or max_tokens budget; narrow with path_prefix or raise max_tokens.")
    if not include_tests:
        gaps.append("Test files excluded (include_tests=False).")
    with connect_db() as conn:
        calls_cnt = int(conn.execute(
            """SELECT COUNT(*) FROM graph_relationships
               WHERE tenant_id=? AND project_id=? AND graph_version_id=?
                 AND relationship_type IN ('CALLS','HTTP_CALLS','INSTANTIATES')""",
            (tenant_id, project_id, snapshot_id),
        ).fetchone()[0])
    if calls_cnt == 0:
        gaps.append("Snapshot has no CALLS/HTTP_CALLS/INSTANTIATES edges; rescan repository for call-graph coverage.")
    gaps.append("Retrieval uses lexical/TF-IDF + graph fusion (dense semantic embeddings not enabled in local mode).")
    if expanded_variants:
        gaps.append(f"Query expanded with: {', '.join(expanded_variants)}.")
    return gaps

_NL_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "into", "about", "what",
    "where", "when", "which", "who", "how", "does", "did", "can", "could", "would",
    "should", "will", "have", "has", "had", "been", "being", "are", "was", "were",
    "change", "update", "modify", "edit", "fix", "add", "remove", "delete", "refactor",
    "show", "find", "list", "give", "tell", "explain", "trace", "check", "need",
    "want", "make", "code", "file", "files", "function", "method", "class", "module",
    "repo", "repository", "project", "service", "all", "our", "your", "their", "some",
})

_FLOW_REL_PRIORITY = {
    "CALLS": 0,
    "HTTP_CALLS": 0,
    "INSTANTIATES": 1,
    "IMPLEMENTS": 1,
    "PUBLISHES": 2,
    "CONSUMES": 2,
    "READS_FROM": 3,
    "WRITES_TO": 3,
    "DEPENDS_ON": 4,
    "REFERENCES": 5,
    "TESTS": 6,
}

_CALLER_REL_TYPES = frozenset({
    "CALLS", "HTTP_CALLS", "INSTANTIATES", "DEPENDS_ON", "REFERENCES", "IMPLEMENTS", "TESTS",
})


_NOISE_PACKAGES = frozenset({
    "__future__", "os", "sys", "re", "json", "typing", "time", "datetime", "uuid",
    "math", "hashlib", "logging", "pathlib", "collections", "functools", "itertools",
    "abc", "io", "copy", "dataclasses", "enum", "base64", "hmac", "secrets", "urllib",
    "http", "asyncio", "threading", "subprocess", "tempfile", "shutil", "unittest",
    "pytest", "boto3", "botocore", "botocore.exceptions", "typing_extensions",
    "pydantic", "fastapi", "starlette", "requests", "httpx", "traceback", "warnings",
})


def _extract_nl_tokens(text: str) -> list[str]:
    raw_parts = re.findall(r"[A-Za-z0-9_./:-]+", text or "")
    tokens: list[str] = []
    for part in raw_parts:
        low = part.lower().strip(".,:;!?()[]{}")
        if not low:
            continue
        if len(low) >= 3 and low not in _NL_STOPWORDS:
            tokens.append(low)
        # Split snake_case / kebab-case / path fragments
        for sub in re.split(r"[_./:-]+", part):
            # Split CamelCase words
            camel = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z]|$)|[0-9]+", sub)
            for piece in (camel or [sub]):
                p_low = piece.lower()
                if len(p_low) >= 3 and p_low not in _NL_STOPWORDS:
                    tokens.append(p_low)
    return list(dict.fromkeys(tokens))


def _is_test_entity(e: dict[str, Any]) -> bool:
    if e.get("entity_type") == EntityType.TEST.value:
        return True
    path = (e.get("attributes") or {}).get("path") or e.get("display_name") or ""
    return is_test_path(str(path))


def resolve_entities(
    tenant_id: str,
    project_id: str,
    snapshot_id: str,
    query: str,
    *,
    max_results: int = 5,
    prefer_impl: bool = True,
) -> list[dict[str, Any]]:
    """Resolve natural-language text or identifiers to ranked graph entities.

    Scoring order: exact full match > exact file basename/stem > whole-word
    symbol match > multi-token overlap. Prefers implementation entities over
    test entities unless the query explicitly asks for tests.
    """
    q_clean = (query or "").strip()
    if not q_clean:
        return []
    q_lower = q_clean.lower()
    has_file_ext = bool(re.search(r"\b[\w-]+\.(py|ts|tsx|js|jsx|java|yml|yaml|json|md|sql)\b", q_lower))
    wants_tests = query_asks_for_tests(q_clean)
    nl_tokens = _extract_nl_tokens(q_clean)
    nl_token_set = set(nl_tokens)

    type_priority = {
        "File": 0 if has_file_ext else 3,
        "Endpoint": 1, "Service": 1, "Event": 2, "Class": 2,
        "Function": 2, "Method": 2, "Table": 3, "Package": 4,
        "Test": 6 if not wants_tests else 1, "Document": 5, "JiraIssue": 5,
    }

    def _basename_stem(name: str) -> str:
        base = name.rsplit("/", 1)[-1].lower()
        return base.rsplit(".", 1)[0] if "." in base else base

    def _whole_word_in(needle: str, haystack: str) -> bool:
        if not needle or len(needle) < 3:
            return False
        return bool(re.search(r"(?<![a-z0-9_])" + re.escape(needle) + r"(?![a-z0-9_])", haystack))

    # Fast SQL candidate pre-filter avoids loading 22K+ entities into Python per call
    sql_terms = list(dict.fromkeys([t for t in nl_tokens if len(t) >= 3]))[:10]
    if q_lower and len(q_lower) <= 80 and "." in q_lower:
        sql_terms.insert(0, q_lower.rsplit(".", 1)[-1])
        sql_terms.insert(0, q_lower.rsplit("/", 1)[-1])
    sql_terms = list(dict.fromkeys(sql_terms))[:12]

    if sql_terms:
        where_parts = []
        params: list[Any] = [tenant_id, project_id, snapshot_id]
        for term in sql_terms:
            like = f"%{term}%"
            where_parts.append("LOWER(display_name) LIKE ?")
            params.append(like)
        sql = f"""
            SELECT * FROM graph_entities
            WHERE tenant_id=? AND project_id=? AND graph_version_id=?
              AND ({' OR '.join(where_parts)})
            LIMIT 1500
        """
        with connect_db() as conn:
            rows = conn.execute(sql, params).fetchall()
        all_ents = [graph_repo._row_to_entity(r) for r in rows]
        if not all_ents:
            all_ents = graph_repo.list_entities(tenant_id, project_id, snapshot_id, limit=5000)
    else:
        all_ents = graph_repo.list_entities(tenant_id, project_id, snapshot_id, limit=5000)
    scored: list[tuple[float, int, int, dict[str, Any], str]] = []

    for e in all_ents:
        name = e["display_name"]
        name_l = name.lower()
        base_l = name_l.rsplit("/", 1)[-1]
        stem = _basename_stem(name_l)
        etype = e["entity_type"]
        is_test = _is_test_entity(e)

        score = 0.0
        reason = ""

        if name_l == q_lower or (etype == "File" and base_l == q_lower):
            score = 1.0
            reason = "exact_match"
        elif etype == "File" and len(base_l) >= 4 and base_l in q_lower:
            score = 0.94
            reason = "exact_filename"
        elif etype == "File" and not has_file_ext and len(stem) >= 4 and _whole_word_in(stem, q_lower):
            score = 0.88
            reason = "filename_stem"
        elif etype != "File" and name_l not in _NL_STOPWORDS and _whole_word_in(name_l, q_lower):
            # Penalize very generic single-word names so multi-token domain matches win
            is_generic = name_l in {"client", "service", "handler", "config", "helper", "utils", "data", "item", "user", "error", "status", "result", "response", "request", "model", "schema", "index", "main"}
            if is_generic and len(nl_token_set) >= 2:
                score = 0.42
            else:
                score = 0.92 if etype in ("Endpoint", "Service", "Class", "Function", "Method", "Event") else 0.78
            reason = "whole_word_symbol"
        elif nl_token_set:
            ent_tokens = set(_extract_nl_tokens(name))
            if ent_tokens:
                overlap = nl_token_set & ent_tokens
                if overlap:
                    recall_ratio = len(overlap) / len(nl_token_set)
                    prec_ratio = len(overlap) / len(ent_tokens)
                    if len(overlap) >= 2 or (len(nl_token_set) == 1 and prec_ratio >= 0.5):
                        score = 0.50 * recall_ratio + 0.35 * prec_ratio
                        if len(overlap) >= 2:
                            score += 0.15
                        if any(tok in name_l for tok in overlap if len(tok) >= 5):
                            score += 0.08
                        score = min(score, 0.96)
                        reason = f"token_overlap:{','.join(sorted(overlap)[:3])}"

        if score <= 0.0:
            continue

        if prefer_impl and not wants_tests:
            if is_test:
                score *= 0.72
            else:
                score = min(score * 1.05, 1.0)

        t_prio = type_priority.get(etype, 7)
        scored.append((round(score, 4), -t_prio, len(name), e, reason))

    scored.sort(key=lambda item: (item[0], item[1], -item[2]), reverse=True)
    results: list[dict[str, Any]] = []
    for s, _tp, _ln, ent, reason in scored[:max_results]:
        results.append({**ent, "_confidence": s, "_match_reason": reason})
    return results

_IMPACT_CAT_SHORT = {
    "DIRECT_VERIFIED": "DIRECT",
    "TRANSITIVE_VERIFIED": "TRANSITIVE",
    "POSSIBLE": "INFERRED",
    "STALE": "STALE",
    "UNKNOWN": "UNKNOWN",
}


def _approx_tokens(obj: Any) -> int:
    toks, _ = count_tokens(obj)
    return toks


def _compact_entity(e: dict[str, Any]) -> dict[str, Any]:
    attrs = e.get("attributes") or {}
    item: dict[str, Any] = {
        "id": e["entity_id"],
        "type": e["entity_type"],
        "name": e["display_name"],
    }
    path = attrs.get("path")
    if path and path != e["display_name"]:
        item["path"] = path
    line_start = attrs.get("line_start")
    if line_start is not None:
        line_end = attrs.get("line_end")
        item["lines"] = [line_start, line_end] if line_end is not None else [line_start]
    return item


def _compact_chunk(c: dict[str, Any]) -> dict[str, Any]:
    item: dict[str, Any] = {
        "score": c["score"],
        "file": c["file_path"],
    }
    repo = (c.get("metadata") or {}).get("repository")
    if repo:
        item["repo"] = repo
    if c.get("line_start") is not None or c.get("line_end") is not None:
        item["lines"] = [c.get("line_start"), c.get("line_end")]
    if c.get("evidence_id"):
        item["ev"] = c["evidence_id"]
    return item


def _compact_impact(i: dict[str, Any]) -> dict[str, Any]:
    item: dict[str, Any] = {
        "name": i["entity_name"],
        "type": i["entity_type"],
        "cat": _IMPACT_CAT_SHORT.get(i["impact_category"], i["impact_category"]),
        "hop": i["hop_count"],
        "rel": i["relationship_type"],
    }
    path_names = i.get("path_names") or []
    if path_names:
        item["via"] = " -> ".join(path_names)
    return item


def _trim_to_token_budget(payload: dict[str, Any], list_keys: list[str], max_tokens: Optional[int]) -> dict[str, Any]:
    if not max_tokens or max_tokens <= 0:
        return payload
    trimmed = False
    while _approx_tokens(payload) > max_tokens:
        # Pop from the longest trimmable list first to preserve balance
        candidates = [k for k in list_keys if isinstance(payload.get(k), list) and len(payload[k]) > 0]
        if not candidates:
            break
        longest = max(candidates, key=lambda k: len(payload[k]))
        items = payload[longest]
        cut = max(1, len(items) // 5) if len(items) > 10 else 1
        del items[-cut:]
        trimmed = True
    if trimmed:
        payload["truncated"] = True
    return payload


def _matches_path_prefix(path_val: Optional[str], path_prefix: Optional[str]) -> bool:
    if not path_prefix:
        return True
    if not path_val:
        return False
    norm_val = path_val.replace("\\", "/").lstrip("./").lower()
    norm_pref = path_prefix.replace("\\", "/").lstrip("./").lower()
    return norm_val.startswith(norm_pref) or f"/{norm_pref}" in norm_val


def compact_dependencies(
    trav: dict[str, Any],
    *,
    max_items: int = 80,
    max_tokens: Optional[int] = None,
) -> dict[str, Any]:
    root = trav.get("root")
    if not root:
        return {"root": None, "deps": [], "truncated": False}

    name_by_id = {n["entity_id"]: n["display_name"] for n in trav.get("nodes", [])}
    type_by_id = {n["entity_id"]: n["entity_type"] for n in trav.get("nodes", [])}

    deps: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for e in trav.get("edges", []):
        src = name_by_id.get(e["source_entity_id"], e["source_entity_id"])
        tgt = name_by_id.get(e["target_entity_id"], e["target_entity_id"])
        rel = e["relationship_type"]
        sig = (src, rel, tgt)
        if sig in seen:
            continue
        seen.add(sig)
        item: dict[str, Any] = {
            "from": src,
            "rel": rel,
            "to": tgt,
            "to_type": type_by_id.get(e["target_entity_id"], "Unknown"),
        }
        v_status = e.get("verification_status")
        if v_status and v_status != VerificationStatus.VERIFIED.value:
            item["status"] = v_status
        deps.append(item)

    total = len(deps)
    truncated = bool(trav.get("truncated")) or total > max_items
    result: dict[str, Any] = {
        "root": _compact_entity(root),
        "total_deps": total,
        "deps": deps[:max_items],
        "truncated": truncated,
    }
    return _trim_to_token_budget(result, ["deps"], max_tokens)


def fetch_evidence_map(tenant_id: str, project_id: str, evidence_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not evidence_ids:
        return {}
    unique_ids = list(dict.fromkeys(evidence_ids))
    placeholders = ",".join("?" for _ in unique_ids)
    with connect_db() as conn:
        rows = conn.execute(
            f"""
            SELECT * FROM source_evidence
            WHERE tenant_id=? AND project_id=? AND evidence_id IN ({placeholders})
            """,
            [tenant_id, project_id, *unique_ids],
        ).fetchall()
    result: dict[str, dict[str, Any]] = {}
    for r in rows:
        result[r["evidence_id"]] = {
            "evidence_id": r["evidence_id"],
            "source_type": r["source_type"],
            "source_resource_id": r["source_resource_id"],
            "external_source_id": r["external_source_id"],
            "source_version": r["source_version"],
            "locator": json.loads(r["locator_json"] or "{}"),
            "excerpt": r["excerpt"],
            "content_hash": r["content_hash"],
            "extractor": r["extractor"],
            "extractor_version": r["extractor_version"],
            "observed_at": r["observed_at"],
            "status": r["status"],
        }
    return result


def search_enterprise_context(
    *,
    tenant_id: str,
    project_id: str,
    query: str,
    source_types: Optional[list[str]] = None,
    entity_type: Optional[str] = None,
    path_prefix: Optional[str] = None,
    limit: int = 20,
    offset: int = 0,
    cursor: Optional[str] = None,
    dedupe_by_file: bool = True,
    compact: bool = False,
    prefer_impl: bool = True,
    include_tests: bool = True,
    separate_tests: bool = False,
    expand_query: bool = True,
    expand_deps: bool = False,
    mode: Optional[str] = None,
    max_tokens: Optional[int] = None,
) -> dict[str, Any]:
    request_id = str(uuid.uuid4())
    eff_offset = resolve_offset(offset, cursor)
    if query.strip():
        checked = validate_query_complexity(query, limit=limit, offset=eff_offset)
        limit = checked["limit"] or limit
        eff_offset = checked["offset"]
    else:
        limit = min(max(int(limit), 1), MCP_MAX_PAGE_SIZE)
    if mode and mode in _RETRIEVAL_MODES:
        cfg = _RETRIEVAL_MODES[mode]
        if max_tokens is None:
            max_tokens = cfg["max_tokens"]
        if mode == "deep":
            expand_deps = True
    snapshot_id = get_active_snapshot_id(tenant_id, project_id)
    if not snapshot_id:
        base_empty: dict[str, Any] = {
            "status": "INSUFFICIENT_EVIDENCE",
            "query": query,
            "entities": [],
            "chunks": [],
            "coverage_gaps": ["No published graph snapshot available"],
        }
        if not compact:
            base_empty = {
                "request_id": request_id,
                "graph_version_id": None,
                **base_empty,
                "evidence": {},
                "summary": "No published graph snapshot exists yet for this project. Connect a source and run a scan.",
            }
        return base_empty

    needed = eff_offset + limit
    fetch_limit = min(max(needed * 2, limit * 3), 200) if (path_prefix or prefer_impl or not include_tests or expand_query or eff_offset > 0) else limit
    wants_tests = query_asks_for_tests(query)

    # 1. Exact / NL-resolved entity search (prefer implementation over test entities)
    entities = resolve_entities(
        tenant_id, project_id, snapshot_id, query,
        max_results=fetch_limit, prefer_impl=prefer_impl,
    ) if (query.strip() and not entity_type) else graph_repo.list_entities(
        tenant_id=tenant_id,
        project_id=project_id,
        graph_version_id=snapshot_id,
        entity_type=entity_type,
        search=query if query.strip() else None,
        limit=fetch_limit,
    )
    if path_prefix:
        entities = [
            e for e in entities
            if _matches_path_prefix((e.get("attributes") or {}).get("path") or e.get("display_name"), path_prefix)
        ]
    if not include_tests:
        entities = [e for e in entities if not _is_test_entity(e)]
    elif prefer_impl and not wants_tests:
        entities.sort(key=lambda e: (1 if _is_test_entity(e) else 0, e["entity_type"], e["display_name"]))
    entities = entities[:limit]

    # 2. Hybrid lexical + multi-term expansion + entity-file RRF fusion
    primary_chunks = vector_repo.hybrid_search(
        tenant_id=tenant_id,
        project_id=project_id,
        graph_version_id=snapshot_id,
        query=query,
        source_types=source_types,
        limit=fetch_limit,
        dedupe_by_file=dedupe_by_file,
        prefer_impl=prefer_impl,
        include_tests=include_tests,
    )
    expanded_variants = expand_query_terms(query, max_extra_queries=1) if expand_query else []
    ranked_lists: list[list[dict[str, Any]]] = [primary_chunks]
    for variant in expanded_variants:
        v_chunks = vector_repo.hybrid_search(
            tenant_id=tenant_id,
            project_id=project_id,
            graph_version_id=snapshot_id,
            query=variant,
            source_types=source_types,
            limit=max(40, fetch_limit),
            dedupe_by_file=dedupe_by_file,
            prefer_impl=prefer_impl,
            include_tests=include_tests,
        )
        if v_chunks:
            ranked_lists.append(v_chunks)

    if len(ranked_lists) > 1:
        chunks = reciprocal_rank_fusion(ranked_lists, id_key="file_path" if dedupe_by_file else "chunk_id", limit=fetch_limit)
    else:
        chunks = primary_chunks

    if path_prefix:
        chunks = [c for c in chunks if _matches_path_prefix(c.get("file_path"), path_prefix)]

    # Optional 1-hop dependency-aware expansion on top seed entity
    dep_files: list[str] = []
    if expand_deps and entities:
        trav = graph_repo.traverse_dependencies(
            tenant_id=tenant_id,
            project_id=project_id,
            graph_version_id=snapshot_id,
            entity_id=entities[0]["entity_id"],
            direction="both",
            relationship_types=list(_FLOW_REL_PRIORITY.keys()),
            max_depth=1,
            max_nodes=40,
            max_edges=60,
        )
        seen_fp = {c.get("file_path") for c in chunks}
        for n in trav.get("nodes", []):
            fp = (n.get("attributes") or {}).get("path") or (n["display_name"] if n["entity_type"] == "File" else "")
            if fp and fp not in seen_fp and _matches_path_prefix(fp, path_prefix):
                seen_fp.add(fp)
                dep_files.append(fp)

    raw_chunk_count = len(chunks)
    chunks, chunk_page = paginate_list(chunks, offset=eff_offset, limit=limit)

    # 3. Gather traceable evidence records (omit bulky raw excerpts & DB metadata in compact mode)
    ev_ids = [c["evidence_id"] for c in chunks if c.get("evidence_id")]
    evidence_map = {} if compact else fetch_evidence_map(tenant_id, project_id, ev_ids)

    base_gaps: list[str] = []
    if not entities and not chunks:
        base_gaps.append(
            f"No indexed entities or chunks matched '{query}' in snapshot {snapshot_id[:8]}."
        )
        status = "INSUFFICIENT_EVIDENCE"
        summary = (
            f"Insufficient evidence found for '{query}'. "
            "ECIP will not speculate about dependencies without source evidence."
        )
    else:
        status = "OK"
        summary = (
            f"Found {len(entities)} matching graph entit{'y' if len(entities) == 1 else 'ies'} "
            f"and {len(chunks)} evidence-backed chunk{'s' if len(chunks) == 1 else ''} "
            f"in active snapshot."
        )

    if compact:
        compact_chunks = [_compact_chunk(c) for c in chunks]
        # Keep compact entity list tight so high-recall chunk discovery stays well under token budgets
        compact_entities = [_compact_entity(e) for e in entities[:min(limit, 12)]]
        compact_result: dict[str, Any] = {
            "status": status,
            "query": query,
            "entities": compact_entities,
        }
        if separate_tests:
            compact_result["impl_chunks"] = [cc for cc, raw in zip(compact_chunks, chunks) if not raw.get("is_test")]
            compact_result["test_chunks"] = [cc for cc, raw in zip(compact_chunks, chunks) if raw.get("is_test")]
        else:
            compact_result["chunks"] = compact_chunks
        if dep_files:
            compact_result["related_files"] = dep_files[:15]
        # Only include actionable gaps in compact mode (omit boilerplate & skip full edge count scan)
        actionable_gaps = [g for g in base_gaps]
        if chunk_page["has_more"]:
            actionable_gaps.append(f"truncated:{raw_chunk_count}>{eff_offset + len(chunks)}")
        if not include_tests:
            actionable_gaps.append("tests_excluded")
        if actionable_gaps:
            compact_result["coverage_gaps"] = actionable_gaps
        if eff_offset > 0 or chunk_page["has_more"]:
            compact_result["page"] = chunk_page
        trim_keys = ["impl_chunks", "test_chunks", "entities"] if separate_tests else ["chunks", "entities"]
        return _trim_to_token_budget(compact_result, trim_keys, max_tokens)

    coverage_gaps = _detect_coverage_gaps(
        tenant_id=tenant_id,
        project_id=project_id,
        snapshot_id=snapshot_id,
        truncated=chunk_page["has_more"],
        include_tests=include_tests,
        expanded_variants=expanded_variants,
        base_gaps=base_gaps,
    )

    res_full: dict[str, Any] = {
        "request_id": request_id,
        "graph_version_id": snapshot_id,
        "status": status,
        "query": query,
        "entities": entities,
        "chunks": chunks,
        "evidence": evidence_map,
        "summary": summary,
        "coverage_gaps": coverage_gaps,
    }
    if eff_offset > 0 or chunk_page["has_more"]:
        res_full["page"] = chunk_page
    if dep_files:
        res_full["related_files"] = dep_files[:20]
    return res_full


def analyze_change_impact(
    *,
    tenant_id: str,
    project_id: str,
    change_description: str,
    target_entity_id: Optional[str] = None,
    max_depth: int = IMPACT_MAX_DEPTH,
    created_by: Optional[str] = None,
    compact: bool = False,
    max_impacts: Optional[int] = None,
    offset: int = 0,
    cursor: Optional[str] = None,
    max_tokens: Optional[int] = None,
    timeout_seconds: Optional[float] = None,
) -> dict[str, Any]:
    analysis_id = str(uuid.uuid4())
    eff_offset = resolve_offset(offset, cursor)
    if change_description.strip():
        checked = validate_query_complexity(change_description, max_depth=max_depth, offset=eff_offset)
        max_depth = checked["max_depth"] or max_depth
        eff_offset = checked["offset"]
    eff_timeout = timeout_seconds if timeout_seconds is not None else MCP_IMPACT_TIMEOUT_SECONDS
    deadline = (time.monotonic() + eff_timeout) if (eff_timeout and eff_timeout > 0) else None
    timed_out = False
    snapshot_id = get_active_snapshot_id(tenant_id, project_id)
    now = utc_now_iso()

    if not snapshot_id:
        if compact:
            return {
                "status": "INSUFFICIENT_EVIDENCE",
                "seeds": [],
                "total_impacts": 0,
                "impacts": [],
                "tests": [],
                "coverage_gaps": ["Project has no published graph snapshot yet."],
            }
        return {
            "analysis_id": analysis_id,
            "tenant_id": tenant_id,
            "project_id": project_id,
            "base_graph_version_id": None,
            "change_description": change_description,
            "status": "INSUFFICIENT_EVIDENCE",
            "summary": "Cannot perform impact analysis: no published graph snapshot exists.",
            "impacts": [],
            "tests_to_review": [],
            "coverage_gaps": ["Project has no published graph snapshot yet."],
            "warnings": ["Lack of discovered edges is not proof that no dependency exists."],
            "evidence": {},
            "created_at": now,
        }

    # Resolve target entity (explicit ID or natural-language resolver)
    seed_entities: list[dict[str, Any]] = []
    if target_entity_id:
        ent = graph_repo.get_entity(tenant_id, project_id, snapshot_id, target_entity_id)
        if ent:
            seed_entities.append(ent)
    else:
        seed_entities = resolve_entities(
            tenant_id, project_id, snapshot_id, change_description, max_results=5, prefer_impl=True
        )

    impacts_by_entity: dict[str, dict[str, Any]] = {}
    all_ev_ids: list[str] = []
    tests_to_review: list[dict[str, Any]] = []
    warnings: list[str] = []
    coverage_gaps: list[str] = []
    entity_index: dict[str, dict[str, Any]] = {}

    if not seed_entities:
        coverage_gaps.append(
            "Could not deterministically resolve a target entity from the change description. "
            "Select a specific entity or provide a service/API/file name."
        )
    else:
        for seed in seed_entities[:3]:
            if deadline is not None and time.monotonic() >= deadline:
                timed_out = True
                warnings.append(f"Impact analysis hit timeout budget ({eff_timeout:.1f}s); returning partial results.")
                break
            trav = graph_repo.traverse_dependencies(
                tenant_id=tenant_id,
                project_id=project_id,
                graph_version_id=snapshot_id,
                entity_id=seed["entity_id"],
                direction="both",
                max_depth=min(max(max_depth, 1), IMPACT_MAX_DEPTH),
                max_nodes=MAX_GRAPH_NODES,
                max_edges=MAX_GRAPH_EDGES,
                deadline=deadline,
            )
            if trav.get("timed_out"):
                timed_out = True
                warnings.append(f"Graph traversal hit timeout budget ({eff_timeout:.1f}s); results are partial.")
            elif trav["truncated"]:
                warnings.append("Graph traversal hit server-side node/edge cap; results may be partial.")

            for n in trav["nodes"]:
                entity_index[n["entity_id"]] = n

            for p in trav["paths"]:
                tgt_id = p["target_entity_id"]
                if tgt_id == seed["entity_id"]:
                    continue
                tgt_entity = entity_index.get(tgt_id)
                if not tgt_entity:
                    continue

                v_status = p["verification_status"]
                if v_status == VerificationStatus.STALE.value or v_status == VerificationStatus.CONFLICTED.value:
                    cat = ImpactCategory.STALE.value
                elif v_status == VerificationStatus.INFERRED.value:
                    cat = ImpactCategory.POSSIBLE.value
                elif p["depth"] == 1:
                    cat = ImpactCategory.DIRECT_VERIFIED.value
                else:
                    cat = ImpactCategory.TRANSITIVE_VERIFIED.value

                ev_ids = p.get("evidence_ids", [])
                all_ev_ids.extend(ev_ids)

                existing = impacts_by_entity.get(tgt_id)
                if existing and existing["hop_count"] <= p["depth"]:
                    continue

                path_names = [
                    entity_index[eid]["display_name"] if eid in entity_index else eid
                    for eid in p["path_entity_ids"]
                ]
                impacts_by_entity[tgt_id] = {
                    "entity_id": tgt_id,
                    "entity_name": tgt_entity["display_name"],
                    "entity_type": tgt_entity["entity_type"],
                    "impact_category": cat,
                    "verification_status": v_status,
                    "hop_count": p["depth"],
                    "relationship_type": p["relationship_type"],
                    "path_entity_ids": p["path_entity_ids"],
                    "path_names": path_names,
                    "evidence_ids": ev_ids,
                    "reason": f"{' → '.join(path_names)} ({p['relationship_type']}, {v_status})",
                }

                if tgt_entity["entity_type"] == EntityType.TEST.value:
                    tests_to_review.append(
                        {
                            "entity_id": tgt_id,
                            "name": tgt_entity["display_name"],
                            "path": tgt_entity.get("attributes", {}).get("path"),
                        }
                    )

    impacts = sorted(
        impacts_by_entity.values(),
        key=lambda x: (
            {
                "DIRECT_VERIFIED": 0,
                "TRANSITIVE_VERIFIED": 1,
                "POSSIBLE": 2,
                "STALE": 3,
                "UNKNOWN": 4,
            }.get(x["impact_category"], 9),
            x["hop_count"],
        ),
    )

    evidence_map = fetch_evidence_map(tenant_id, project_id, all_ev_ids)
    coverage_gaps.append(
        "Static analysis cannot discover undocumented runtime/dynamic calls. "
        "Review non-indexed systems separately."
    )

    direct_count = sum(1 for i in impacts if i["impact_category"] == "DIRECT_VERIFIED")
    trans_count = sum(1 for i in impacts if i["impact_category"] == "TRANSITIVE_VERIFIED")
    possible_count = sum(1 for i in impacts if i["impact_category"] == "POSSIBLE")

    summary = (
        f"Resolved {len(seed_entities)} target entit{'y' if len(seed_entities) == 1 else 'ies'}. "
        f"Identified {direct_count} direct verified, {trans_count} transitive verified, "
        f"and {possible_count} possible/inferred impacts across the active snapshot."
    )

    result = {
        "analysis_id": analysis_id,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "base_graph_version_id": snapshot_id,
        "change_description": change_description,
        "status": "OK" if seed_entities else "INSUFFICIENT_EVIDENCE",
        "seed_entities": [
            {"entity_id": s["entity_id"], "display_name": s["display_name"], "entity_type": s["entity_type"]}
            for s in seed_entities
        ],
        "summary": summary,
        "impacts": impacts,
        "tests_to_review": tests_to_review,
        "coverage_gaps": coverage_gaps,
        "warnings": warnings,
        "evidence": evidence_map,
        "created_at": now,
    }
    if timed_out:
        result["timed_out"] = True
        result["partial"] = True

    with connect_db() as conn:
        conn.execute(
            """
            INSERT INTO impact_analyses (
                id, tenant_id, project_id, base_graph_version_id,
                change_description, target_entity_id, result_json, created_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                analysis_id,
                tenant_id,
                project_id,
                snapshot_id,
                change_description,
                target_entity_id,
                json.dumps(result),
                created_by,
                now,
            ),
        )

    if not compact:
        return result

    cap = max(max_impacts, 1) if max_impacts is not None else len(impacts)
    paged_impacts, imp_page = paginate_list(impacts, offset=eff_offset, limit=cap)
    compact_impacts = [_compact_impact(i) for i in paged_impacts]
    compact_res: dict[str, Any] = {
        "status": result["status"],
        "seeds": [
            {"id": s["entity_id"], "type": s["entity_type"], "name": s["display_name"]}
            for s in seed_entities
        ],
        "summary": summary,
        "total_impacts": len(impacts),
        "impacts": compact_impacts,
        "tests": [
            {"name": t["name"], **({"path": t["path"]} if t.get("path") else {})}
            for t in tests_to_review[:20]
        ],
    }
    if imp_page["has_more"] or eff_offset > 0:
        compact_res["page"] = imp_page
    if imp_page["has_more"] or timed_out:
        compact_res["truncated"] = True
    if timed_out:
        compact_res["timed_out"] = True
        compact_res["partial"] = True
    if warnings:
        compact_res["warnings"] = warnings
    return _trim_to_token_budget(compact_res, ["impacts", "tests"], max_tokens)


def get_change_context(
    *,
    tenant_id: str,
    project_id: str,
    query: str,
    path_prefix: Optional[str] = None,
    mode: str = "balanced",
    max_files: Optional[int] = None,
    offset: int = 0,
    cursor: Optional[str] = None,
    include_impacts: Optional[bool] = None,
    include_callers: Optional[bool] = None,
    include_flow: Optional[bool] = None,
    include_snippets: Optional[bool] = None,
    expand_deps: Optional[bool] = None,
    expand_query: bool = True,
    separate_tests: bool = True,
    prefer_impl: bool = True,
    include_tests: bool = True,
    max_tokens: Optional[int] = None,
    timeout_seconds: Optional[float] = None,
) -> dict[str, Any]:
    """Single-call, mode-aware, token-budgeted edit planner for AI assistants.

    Modes: ``discovery`` (wide recall, tight tokens), ``balanced`` (default),
    ``deep`` (impacts + callers + flows + snippets + 1-hop dep expansion, with
    server-side deadline protection to prevent long blocking calls).
    """
    eff_offset = resolve_offset(offset, cursor)
    if query.strip():
        checked = validate_query_complexity(query, limit=max_files, offset=eff_offset)
        eff_offset = checked["offset"]
        if max_files is not None:
            max_files = checked["limit"]

    cfg = _RETRIEVAL_MODES.get(mode, _RETRIEVAL_MODES["balanced"])
    eff_max_files = max_files if max_files is not None else cfg["max_files"]
    eff_max_tokens = max_tokens if max_tokens is not None else cfg["max_tokens"]
    eff_impacts = include_impacts if include_impacts is not None else cfg["include_impacts"]
    eff_callers = include_callers if include_callers is not None else cfg["include_callers"]
    eff_flow = include_flow if include_flow is not None else cfg["include_flow"]
    eff_snippets = include_snippets if include_snippets is not None else cfg["include_snippets"]
    eff_expand_deps = expand_deps if expand_deps is not None else cfg["expand_deps"]

    eff_timeout = timeout_seconds if timeout_seconds is not None else (
        MCP_DEEP_TIMEOUT_SECONDS if mode == "deep" else None
    )
    deadline = (time.monotonic() + eff_timeout) if (eff_timeout and eff_timeout > 0) else None
    timed_out = False

    def _expired() -> bool:
        return deadline is not None and time.monotonic() >= deadline

    snapshot_id = get_active_snapshot_id(tenant_id, project_id)
    if not snapshot_id:
        return {
            "status": "INSUFFICIENT_EVIDENCE",
            "mode": mode,
            "query": query,
            "files": [],
            "impacts": [],
            "tests": [],
        }

    file_cap = min(max(eff_max_files, 1), 80)
    needed_files = eff_offset + file_cap
    search_limit = min(max(needed_files * 2, file_cap * 3), 150)

    primary_chunks = vector_repo.hybrid_search(
        tenant_id=tenant_id,
        project_id=project_id,
        graph_version_id=snapshot_id,
        query=query,
        limit=search_limit,
        dedupe_by_file=True,
        prefer_impl=prefer_impl,
        include_tests=include_tests,
    )
    expanded_variants: list[str] = []
    if expand_query and not _expired():
        # Keep deep mode bounded to 1 expansion variant to avoid multi-pass stalls
        max_exp = 1 if mode == "deep" else 2
        expanded_variants = expand_query_terms(query, max_extra_queries=max_exp)
    elif expand_query and _expired():
        timed_out = True
    ranked_lists: list[list[dict[str, Any]]] = [primary_chunks]
    for variant in expanded_variants:
        if _expired():
            timed_out = True
            break
        vc = vector_repo.hybrid_search(
            tenant_id=tenant_id,
            project_id=project_id,
            graph_version_id=snapshot_id,
            query=variant,
            limit=max(20, search_limit // 2),
            dedupe_by_file=True,
            prefer_impl=prefer_impl,
            include_tests=include_tests,
        )
        if vc:
            ranked_lists.append(vc)
    raw_chunks = (
        reciprocal_rank_fusion(ranked_lists, id_key="file_path", limit=search_limit)
        if len(ranked_lists) > 1
        else primary_chunks
    )
    if path_prefix:
        raw_chunks = [c for c in raw_chunks if _matches_path_prefix(c.get("file_path"), path_prefix)]

    matched_entities: list[dict[str, Any]] = []
    if not _expired():
        matched_entities = resolve_entities(
            tenant_id, project_id, snapshot_id, query, max_results=min(file_cap * 3, 40), prefer_impl=prefer_impl
        )
    else:
        timed_out = True

    symbols_by_file: dict[str, list[str]] = {}
    for e in matched_entities:
        if e["entity_type"] == EntityType.FILE.value:
            continue
        fp = (e.get("attributes") or {}).get("path") or ""
        if not fp or not _matches_path_prefix(fp, path_prefix):
            continue
        bucket = symbols_by_file.setdefault(fp, [])
        label = e["display_name"]
        if label not in bucket and len(bucket) < 6:
            bucket.append(label)

    impl_files: list[dict[str, Any]] = []
    test_files: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    test_refs: list[str] = []

    def _add_file_entry(entry: dict[str, Any], is_t: bool) -> None:
        if is_t:
            if separate_tests:
                test_files.append(entry)
            else:
                entry["test"] = True
                impl_files.append(entry)
            if entry["file"] not in test_refs:
                test_refs.append(entry["file"])
        else:
            impl_files.append(entry)

    for c in raw_chunks:
        if len(impl_files) + len(test_files) >= needed_files:
            break
        fp = c.get("file_path") or ""
        if not fp or fp in seen_paths:
            continue
        seen_paths.add(fp)
        entry: dict[str, Any] = {"file": fp, "score": c.get("rrf_score", c["score"])}
        repo = (c.get("metadata") or {}).get("repository")
        if repo:
            entry["repo"] = repo
        if c.get("line_start") is not None or c.get("line_end") is not None:
            entry["lines"] = [c.get("line_start"), c.get("line_end")]
        syms = symbols_by_file.get(fp)
        if syms:
            entry["symbols"] = syms
        if eff_snippets and c.get("excerpt"):
            entry["snippet"] = c["excerpt"][:240]
        _add_file_entry(entry, bool(c.get("is_test") or is_test_path(fp)))

    # Include files matched by NL-resolved symbols
    for fp, syms in symbols_by_file.items():
        if len(impl_files) + len(test_files) >= needed_files:
            break
        if fp in seen_paths:
            continue
        seen_paths.add(fp)
        _add_file_entry({"file": fp, "symbols": syms}, is_test_path(fp))

    # Optional 1-hop dependency-aware file expansion
    dep_added = 0
    if eff_expand_deps and matched_entities and not _expired():
        trav = graph_repo.traverse_dependencies(
            tenant_id=tenant_id,
            project_id=project_id,
            graph_version_id=snapshot_id,
            entity_id=matched_entities[0]["entity_id"],
            direction="both",
            relationship_types=list(_FLOW_REL_PRIORITY.keys()),
            max_depth=1,
            max_nodes=30,
            max_edges=50,
            deadline=deadline,
        )
        for n in trav.get("nodes", []):
            if len(impl_files) + len(test_files) >= needed_files:
                break
            fp = (n.get("attributes") or {}).get("path") or (n["display_name"] if n["entity_type"] == "File" else "")
            if fp and fp not in seen_paths and _matches_path_prefix(fp, path_prefix):
                seen_paths.add(fp)
                _add_file_entry({"file": fp, "via_dep": True}, is_test_path(fp))
                dep_added += 1
    elif eff_expand_deps and _expired():
        timed_out = True

    paged_impl, files_page = paginate_list(impl_files, offset=eff_offset, limit=file_cap)

    impacts: list[dict[str, Any]] = []
    if eff_impacts and not _expired():
        imp_res = analyze_change_impact(
            tenant_id=tenant_id,
            project_id=project_id,
            change_description=query,
            max_depth=3,
            compact=True,
            max_impacts=20,
        )
        impacts = imp_res.get("impacts", [])
        for t in imp_res.get("tests", []):
            ref = t.get("path") or t.get("name")
            if ref and ref not in test_refs:
                test_refs.append(ref)
    elif eff_impacts and _expired():
        timed_out = True

    status = "OK" if (paged_impl or test_files or impacts) else "INSUFFICIENT_EVIDENCE"
    payload: dict[str, Any] = {
        "status": status,
        "mode": mode,
        "query": query,
        "files": paged_impl,
        "tests": test_files if separate_tests else test_refs[:15],
        "impacts": impacts,
    }
    if eff_offset > 0 or files_page["has_more"]:
        payload["page"] = files_page
    trim_keys = ["impacts", "tests", "files"]

    if eff_callers and not _expired():
        callers_res = find_callers(
            tenant_id=tenant_id,
            project_id=project_id,
            target=query,
            include_indirect=False,
            max_results=10,
        )
        if callers_res.get("direct_callers"):
            payload["callers"] = callers_res["direct_callers"]
            trim_keys.insert(0, "callers")
    elif eff_callers and _expired():
        timed_out = True

    if eff_flow and not _expired():
        flow_res = trace_execution_flow(
            tenant_id=tenant_id,
            project_id=project_id,
            start=query,
            max_depth=3,
            max_paths=5,
        )
        if flow_res.get("flows"):
            payload["flows"] = flow_res["flows"]
            trim_keys.insert(0, "flows")
    elif eff_flow and _expired():
        timed_out = True

    if timed_out:
        payload["partial"] = True
        payload["timed_out"] = True

    payload = _trim_to_token_budget(payload, trim_keys, eff_max_tokens)
    base_gaps = []
    if timed_out:
        base_gaps.append(
            f"Deep mode hit timeout budget ({eff_timeout:.1f}s); returning partial results. "
            "Narrow with path_prefix or use mode='balanced'."
        )
    payload["coverage_gaps"] = _detect_coverage_gaps(
        tenant_id=tenant_id,
        project_id=project_id,
        snapshot_id=snapshot_id,
        truncated=bool(payload.get("truncated") or files_page["has_more"]),
        include_tests=include_tests,
        expanded_variants=expanded_variants,
        base_gaps=base_gaps,
    )
    return payload


def find_callers(
    *,
    tenant_id: str,
    project_id: str,
    target: str,
    target_entity_id: Optional[str] = None,
    include_indirect: bool = False,
    max_depth: int = 2,
    max_results: int = 30,
    offset: int = 0,
    cursor: Optional[str] = None,
    max_tokens: int = 1500,
) -> dict[str, Any]:
    """Find direct (and optionally indirect) inbound callers/dependents of a symbol or file."""
    eff_offset = resolve_offset(offset, cursor)
    snapshot_id = get_active_snapshot_id(tenant_id, project_id)
    if not snapshot_id:
        return {"status": "INSUFFICIENT_EVIDENCE", "target": target, "direct_callers": [], "indirect_callers": []}

    root = None
    if target_entity_id:
        root = graph_repo.get_entity(tenant_id, project_id, snapshot_id, target_entity_id)
    if not root:
        candidates = resolve_entities(tenant_id, project_id, snapshot_id, target, max_results=3, prefer_impl=True)
        root = candidates[0] if candidates else None
    if not root:
        return {"status": "INSUFFICIENT_EVIDENCE", "target": target, "direct_callers": [], "indirect_callers": []}

    depth_cap = min(max(max_depth, 1), 4) if include_indirect else 1
    if root["entity_type"] == "Class":
        flow = trace_flow((tenant_id, project_id, snapshot_id), root["entity_id"], depth_cap, True)
        callers = {}
        for step in flow["steps"]:
            caller = step["path"][0]
            item = callers.setdefault(caller, {
                "from": step["names"][0], "id": caller, "hop": step["depth"],
                "rel": step["relation"], "status": step["status"], "via": [],
            })
            item["via"].append(" -> ".join(step["names"]))
        direct = [c for c in callers.values() if c["hop"] == 1]
        indirect = [c for c in callers.values() if c["hop"] > 1]
        limit = max(1, max_results)
        payload = {"status": "OK", "target": _compact_entity(root),
                   "total_callers": len(callers), "direct_callers": direct[:limit],
                   "indirect_callers": indirect[:max(0, limit-len(direct))],
                   "truncated": flow["truncated"] or len(callers) > limit}
        if not callers:
            payload["coverage_note"] = "No indexed constructor or member callers. Dynamic uses may be missing."
        return _trim_to_token_budget(payload, ["direct_callers", "indirect_callers"], max_tokens)

    trav = graph_repo.traverse_dependencies(
        tenant_id=tenant_id,
        project_id=project_id,
        graph_version_id=snapshot_id,
        entity_id=root["entity_id"],
        direction="inbound",
        relationship_types=list(_CALLER_REL_TYPES),
        max_depth=depth_cap,
        max_nodes=200,
        max_edges=400,
    )
    node_by_id = {n["entity_id"]: n for n in trav.get("nodes", [])}

    direct: list[dict[str, Any]] = []
    indirect: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for p in trav.get("paths", []):
        caller_id = p["target_entity_id"]
        if caller_id == root["entity_id"] or caller_id in seen_ids:
            continue
        caller = node_by_id.get(caller_id)
        if not caller:
            continue
        seen_ids.add(caller_id)
        attrs = caller.get("attributes") or {}
        item: dict[str, Any] = {
            "from": caller["display_name"],
            "type": caller["entity_type"],
            "rel": p["relationship_type"],
        }
        if attrs.get("path") and attrs.get("path") != caller["display_name"]:
            item["file"] = attrs["path"]
        if attrs.get("line_start") is not None:
            item["lines"] = [attrs["line_start"], attrs["line_end"]] if attrs.get("line_end") is not None else [attrs["line_start"]]
        if p.get("verification_status") and p["verification_status"] != VerificationStatus.VERIFIED.value:
            item["status"] = p["verification_status"]
        if p["depth"] == 1:
            direct.append(item)
        elif include_indirect:
            path_names = [node_by_id[eid]["display_name"] for eid in p.get("path_entity_ids", []) if eid in node_by_id]
            item["hop"] = p["depth"]
            item["via"] = " <- ".join(path_names)
            indirect.append(item)

    # Prefer actual CALLS over generic DEPENDS_ON/REFERENCES
    direct.sort(key=lambda x: (_FLOW_REL_PRIORITY.get(x["rel"], 9), x["from"]))
    indirect.sort(key=lambda x: (x.get("hop", 9), _FLOW_REL_PRIORITY.get(x["rel"], 9), x["from"]))

    paged_direct, direct_page = paginate_list(direct, offset=eff_offset, limit=max_results)
    payload: dict[str, Any] = {
        "status": "OK",
        "target": _compact_entity(root),
        "total_callers": len(direct) + len(indirect),
        "direct_callers": paged_direct,
    }
    if eff_offset > 0 or direct_page["has_more"]:
        payload["page"] = direct_page
    trim_keys = ["direct_callers"]
    if include_indirect:
        payload["indirect_callers"] = indirect[:max_results]
        trim_keys.append("indirect_callers")
    if not direct and not indirect:
        payload["coverage_note"] = (
            "No inbound CALLS/DEPENDS_ON/REFERENCES edges recorded for this target in the active snapshot."
        )
    if trav.get("truncated") or direct_page["has_more"]:
        payload["truncated"] = True
    return _trim_to_token_budget(payload, trim_keys, max_tokens)


def trace_execution_flow(
    *,
    tenant_id: str,
    project_id: str,
    start: str,
    start_entity_id: Optional[str] = None,
    direction: str = "outbound",
    max_depth: int = 4,
    max_paths: int = 8,
    max_tokens: int = 1800,
) -> dict[str, Any]:
    """Trace directed execution / dependency chains from a starting symbol, endpoint, or file."""
    snapshot_id = get_active_snapshot_id(tenant_id, project_id)
    if not snapshot_id:
        return {"status": "INSUFFICIENT_EVIDENCE", "start": start, "flows": []}

    root = None
    if start_entity_id:
        root = graph_repo.get_entity(tenant_id, project_id, snapshot_id, start_entity_id)
    if not root:
        candidates = resolve_entities(tenant_id, project_id, snapshot_id, start, max_results=3, prefer_impl=True)
        root = candidates[0] if candidates else None
    if not root:
        return {"status": "INSUFFICIENT_EVIDENCE", "start": start, "flows": []}

    dir_norm = direction if direction in ("outbound", "inbound", "both") else "outbound"
    if root["entity_type"] == "Class":
        paths = []
        truncated = False
        for incoming in ([True, False] if dir_norm == "both" else [dir_norm == "inbound"]):
            trace = trace_flow((tenant_id, project_id, snapshot_id), root["entity_id"],
                               min(max(max_depth, 1), 5), incoming)
            truncated |= trace["truncated"]
            paths.extend({"depth": step["depth"], "chain": " -> ".join(step["names"]),
                          "relation": step["relation"], "status": step["status"]}
                         for step in trace["steps"])
        limit = max(1, max_paths)
        payload = {"status": "OK", "start": _compact_entity(root), "direction": dir_norm,
                   "flows": paths[:limit], "truncated": truncated or len(paths) > limit}
        if not paths:
            payload["coverage_note"] = "No indexed class paths. Dynamic uses may be missing."
        return _trim_to_token_budget(payload, ["flows"], max_tokens)

    trav = graph_repo.traverse_dependencies(
        tenant_id=tenant_id,
        project_id=project_id,
        graph_version_id=snapshot_id,
        entity_id=root["entity_id"],
        direction=dir_norm,
        relationship_types=list(_FLOW_REL_PRIORITY.keys()),
        max_depth=min(max(max_depth, 1), 5),
        max_nodes=200,
        max_edges=400,
    )
    node_by_id = {n["entity_id"]: n for n in trav.get("nodes", [])}
    edge_by_id = {e["relationship_id"]: e for e in trav.get("edges", [])}

    # Build readable chain strings, skipping stdlib/noise Package hubs
    ranked_paths: list[tuple[int, int, dict[str, Any]]] = []
    for p in trav.get("paths", []):
        node_ids = p.get("path_entity_ids", [])
        rel_ids = p.get("path_relationship_ids", [])
        if len(node_ids) < 2:
            continue
        # Filter out paths passing through stdlib/utility Package hubs like __future__, os, json
        if any(
            (node_by_id.get(nid, {}).get("entity_type") == EntityType.PACKAGE.value
             and node_by_id.get(nid, {}).get("display_name", "").lower() in _NOISE_PACKAGES)
            for nid in node_ids[1:]
        ):
            continue
        segments: list[str] = [node_by_id[node_ids[0]]["display_name"]] if node_ids[0] in node_by_id else [node_ids[0]]
        has_inferred = False
        best_rel_prio = 9
        for r_id, next_nid in zip(rel_ids, node_ids[1:]):
            edge = edge_by_id.get(r_id)
            rel_name = edge["relationship_type"] if edge else p["relationship_type"]
            best_rel_prio = min(best_rel_prio, _FLOW_REL_PRIORITY.get(rel_name, 9))
            if edge and edge.get("verification_status") != VerificationStatus.VERIFIED.value:
                has_inferred = True
            next_label = node_by_id[next_nid]["display_name"] if next_nid in node_by_id else next_nid
            segments.append(f"-[{rel_name}]-> {next_label}")
        chain = " ".join(segments)
        flow_obj: dict[str, Any] = {
            "depth": p["depth"],
            "chain": chain,
        }
        if has_inferred:
            flow_obj["status"] = VerificationStatus.INFERRED.value
        ranked_paths.append((best_rel_prio, -p["depth"], flow_obj))

    ranked_paths.sort(key=lambda item: (item[0], item[1]))
    # Keep distinct chains
    flows: list[dict[str, Any]] = []
    seen_chains: set[str] = set()
    for _prio, _neg_d, fobj in ranked_paths:
        if fobj["chain"] in seen_chains:
            continue
        seen_chains.add(fobj["chain"])
        flows.append(fobj)
        if len(flows) >= max(max_paths, 1):
            break

    payload: dict[str, Any] = {
        "status": "OK",
        "start": _compact_entity(root),
        "direction": dir_norm,
        "flows": flows,
    }
    if not flows:
        payload["coverage_note"] = (
            "No execution/flow edges recorded from this start node in the active snapshot."
        )
    if trav.get("truncated"):
        payload["truncated"] = True
    return _trim_to_token_budget(payload, ["flows"], max_tokens)


def get_file_outline(
    *,
    tenant_id: str,
    project_id: str,
    file_path: str,
    max_symbols: int = 80,
    max_tokens: int = 1500,
) -> dict[str, Any]:
    """Return a compact symbol + line-range outline and direct links for one file."""
    snapshot_id = get_active_snapshot_id(tenant_id, project_id)
    if not snapshot_id:
        return {"status": "INSUFFICIENT_EVIDENCE", "file": file_path, "symbols": [], "links": []}

    norm_target = file_path.replace("\\", "/").lstrip("./").lower()
    with connect_db() as conn:
        rows = conn.execute(
            """
            SELECT entity_id, entity_type, display_name, attributes_json
            FROM graph_entities
            WHERE tenant_id=? AND project_id=? AND graph_version_id=?
              AND (LOWER(display_name) LIKE ? OR LOWER(attributes_json) LIKE ?)
            LIMIT 500
            """,
            (tenant_id, project_id, snapshot_id, f"%{norm_target}%", f"%{norm_target}%"),
        ).fetchall()

    # Pick the single best-matching file path: exact match > basename match > substring match
    file_candidates: list[tuple[int, str, str]] = []
    for r in rows:
        if r["entity_type"] != EntityType.FILE.value:
            continue
        attrs = json.loads(r["attributes_json"] or "{}")
        row_path = str(attrs.get("path") or r["display_name"]).replace("\\", "/").lstrip("./")
        row_path_l = row_path.lower()
        if row_path_l == norm_target:
            file_candidates.append((0, r["entity_id"], row_path))
        elif row_path_l.endswith("/" + norm_target):
            file_candidates.append((1, r["entity_id"], row_path))
        elif norm_target in row_path_l:
            file_candidates.append((2, r["entity_id"], row_path))

    file_ent_id: Optional[str] = None
    matched_path: Optional[str] = None
    if file_candidates:
        file_candidates.sort(key=lambda x: (x[0], len(x[2]), x[2]))
        _, file_ent_id, matched_path = file_candidates[0]

    matched_path_l = (matched_path or "").lower()
    symbols: list[dict[str, Any]] = []
    entity_ids: set[str] = {file_ent_id} if file_ent_id else set()

    for r in rows:
        if r["entity_type"] == EntityType.FILE.value:
            continue
        attrs = json.loads(r["attributes_json"] or "{}")
        row_path = str(attrs.get("path") or r["display_name"]).replace("\\", "/").lstrip("./")
        row_path_l = row_path.lower()
        if matched_path_l:
            if row_path_l != matched_path_l:
                continue
        elif not (row_path_l == norm_target or row_path_l.endswith("/" + norm_target) or norm_target in row_path_l):
            continue
        entity_ids.add(r["entity_id"])
        sym_item: dict[str, Any] = {"type": r["entity_type"], "name": r["display_name"]}
        if attrs.get("line_start") is not None:
            sym_item["lines"] = (
                [attrs["line_start"], attrs["line_end"]]
                if attrs.get("line_end") is not None
                else [attrs["line_start"]]
            )
        symbols.append(sym_item)

    if not file_ent_id and not symbols:
        return {"status": "INSUFFICIENT_EVIDENCE", "file": file_path, "symbols": [], "links": []}

    symbols.sort(key=lambda s: (s.get("lines", [999999])[0], s["name"]))
    cap = min(max(max_symbols, 1), 200)

    links: list[dict[str, str]] = []
    if entity_ids:
        placeholders = ",".join("?" for _ in entity_ids)
        id_list = list(entity_ids)
        with connect_db() as conn:
            rel_rows = conn.execute(
                f"""
                SELECT DISTINCT gr.relationship_type, gr.source_entity_id, gr.target_entity_id,
                       se.display_name AS src_name, te.display_name AS tgt_name
                FROM graph_relationships gr
                JOIN graph_entities se
                  ON se.tenant_id=gr.tenant_id AND se.project_id=gr.project_id
                 AND se.graph_version_id=gr.graph_version_id AND se.entity_id=gr.source_entity_id
                JOIN graph_entities te
                  ON te.tenant_id=gr.tenant_id AND te.project_id=gr.project_id
                 AND te.graph_version_id=gr.graph_version_id AND te.entity_id=gr.target_entity_id
                WHERE gr.tenant_id=? AND gr.project_id=? AND gr.graph_version_id=?
                  AND gr.relationship_type != 'CONTAINS'
                  AND (gr.source_entity_id IN ({placeholders}) OR gr.target_entity_id IN ({placeholders}))
                LIMIT 60
                """,
                [tenant_id, project_id, snapshot_id, *id_list, *id_list],
            ).fetchall()
        for rr in rel_rows:
            links.append({
                "from": rr["src_name"],
                "rel": rr["relationship_type"],
                "to": rr["tgt_name"],
            })

    payload: dict[str, Any] = {
        "status": "OK",
        "file": matched_path or file_path,
        "id": file_ent_id,
        "symbols": symbols[:cap],
        "links": links,
    }
    if len(symbols) > cap:
        payload["truncated"] = True
    return _trim_to_token_budget(payload, ["links", "symbols"], max_tokens)
