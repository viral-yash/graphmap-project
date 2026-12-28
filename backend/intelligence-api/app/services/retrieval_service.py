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
import uuid
from typing import Any, Optional

from app.core.config import DEFAULT_MAX_DEPTH, IMPACT_MAX_DEPTH, MAX_GRAPH_EDGES, MAX_GRAPH_NODES
from app.db.database import connect_db
from app.services.stores import get_active_snapshot_id, graph_repo, vector_repo
from libs.contracts.models import utc_now_iso
from libs.ontology.schema import EntityType, ImpactCategory, VerificationStatus

_IMPACT_CAT_SHORT = {
    "DIRECT_VERIFIED": "DIRECT",
    "TRANSITIVE_VERIFIED": "TRANSITIVE",
    "POSSIBLE": "INFERRED",
    "STALE": "STALE",
    "UNKNOWN": "UNKNOWN",
}


def _approx_tokens(obj: Any) -> int:
    return len(json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) // 4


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
    dedupe_by_file: bool = True,
    compact: bool = False,
    max_tokens: Optional[int] = None,
) -> dict[str, Any]:
    request_id = str(uuid.uuid4())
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

    fetch_limit = min(limit * 3, 200) if path_prefix else limit

    # 1. Exact / deterministic entity search
    entities = graph_repo.list_entities(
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
    entities = entities[:limit]

    # 2. Hybrid vector/lexical search over indexed chunks (deduplicated per file for high recall)
    chunks = vector_repo.hybrid_search(
        tenant_id=tenant_id,
        project_id=project_id,
        graph_version_id=snapshot_id,
        query=query,
        source_types=source_types,
        limit=fetch_limit,
        dedupe_by_file=dedupe_by_file,
    )
    if path_prefix:
        chunks = [c for c in chunks if _matches_path_prefix(c.get("file_path"), path_prefix)]
    chunks = chunks[:limit]

    # 3. Gather traceable evidence records (omit bulky raw excerpts & DB metadata in compact mode)
    ev_ids = [c["evidence_id"] for c in chunks if c.get("evidence_id")]
    evidence_map = {} if compact else fetch_evidence_map(tenant_id, project_id, ev_ids)

    coverage_gaps: list[str] = []
    if not entities and not chunks:
        coverage_gaps.append(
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
        compact_result: dict[str, Any] = {
            "status": status,
            "query": query,
            "entities": [_compact_entity(e) for e in entities],
            "chunks": [_compact_chunk(c) for c in chunks],
        }
        if coverage_gaps:
            compact_result["coverage_gaps"] = coverage_gaps
        return _trim_to_token_budget(compact_result, ["chunks", "entities"], max_tokens)

    return {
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
    max_tokens: Optional[int] = None,
) -> dict[str, Any]:
    analysis_id = str(uuid.uuid4())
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

    # Resolve target entity (explicit ID or deterministic search from description keywords)
    seed_entities: list[dict[str, Any]] = []
    if target_entity_id:
        ent = graph_repo.get_entity(tenant_id, project_id, snapshot_id, target_entity_id)
        if ent:
            seed_entities.append(ent)
    else:
        desc_lower = change_description.lower()
        has_file_ext = bool(re.search(r"\b\w+\.(py|ts|tsx|js|jsx|java|yml|yaml|json|md)\b", desc_lower))
        symbol_priority = {
            "File": 0 if has_file_ext else 9,
            "Service": 1, "Endpoint": 2, "Event": 3, "Class": 4,
            "Function": 5, "Table": 6, "Test": 7, "JiraIssue": 8, "Document": 8,
        }
        # Query ALL entities in the active snapshot (no 500-row cap)
        all_ents = graph_repo.list_entities(tenant_id, project_id, snapshot_id, limit=50000)

        def _basename_stem(name: str) -> str:
            base = name.rsplit("/", 1)[-1].lower()
            return base.rsplit(".", 1)[0] if "." in base else base

        def _whole_word_in(needle: str, haystack: str) -> bool:
            if not needle or len(needle) < 3:
                return False
            return bool(re.search(r"(?<![a-z0-9_])" + re.escape(needle) + r"(?![a-z0-9_])", haystack))

        # Pass 1: exact full display_name, exact file basename/stem, or whole-word match
        exact_matches = []
        for e in all_ents:
            name_lower = e["display_name"].lower()
            base_lower = name_lower.rsplit("/", 1)[-1]
            stem = _basename_stem(name_lower)
            if e["entity_type"] == "File":
                if (len(base_lower) >= 4 and base_lower in desc_lower) or (
                    not has_file_ext and _whole_word_in(stem, desc_lower) and len(stem) >= 5
                ):
                    exact_matches.append(e)
            elif _whole_word_in(name_lower, desc_lower):
                exact_matches.append(e)

        exact_matches.sort(
            key=lambda e: (symbol_priority.get(e["entity_type"], 9), -len(e["display_name"]))
        )
        seed_entities = exact_matches[:5]
        if not seed_entities:
            # Pass 2: fallback token match, preferring specific symbols over filenames
            tokens = [t.strip(".,:;!?()[]{}") for t in desc_lower.split() if len(t) >= 4]
            candidates = [
                e for e in all_ents
                if any(t in e["display_name"].lower() for t in tokens)
            ]
            candidates.sort(key=lambda e: symbol_priority.get(e["entity_type"], 9))
            seed_entities = candidates[:3]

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
            trav = graph_repo.traverse_dependencies(
                tenant_id=tenant_id,
                project_id=project_id,
                graph_version_id=snapshot_id,
                entity_id=seed["entity_id"],
                direction="both",
                max_depth=min(max(max_depth, 1), IMPACT_MAX_DEPTH),
                max_nodes=MAX_GRAPH_NODES,
                max_edges=MAX_GRAPH_EDGES,
            )
            if trav["truncated"]:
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
    compact_impacts = [_compact_impact(i) for i in impacts[:cap]]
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
    if len(impacts) > cap:
        compact_res["truncated"] = True
    if warnings:
        compact_res["warnings"] = warnings
    return _trim_to_token_budget(compact_res, ["impacts", "tests"], max_tokens)


def get_change_context(
    *,
    tenant_id: str,
    project_id: str,
    query: str,
    path_prefix: Optional[str] = None,
    max_files: int = 15,
    include_impacts: bool = True,
    include_snippets: bool = False,
    max_tokens: int = 2500,
) -> dict[str, Any]:
    """Single-call, token-budgeted edit planner for AI coding assistants.

    Merges deduplicated hybrid search hits, matched symbols per file, compact
    change-impact results, and related tests into one tight payload.
    """
    snapshot_id = get_active_snapshot_id(tenant_id, project_id)
    if not snapshot_id:
        return {
            "status": "INSUFFICIENT_EVIDENCE",
            "query": query,
            "files": [],
            "impacts": [],
            "tests": [],
        }

    file_cap = min(max(max_files, 1), 60)
    search_limit = min(file_cap * 3, 120) if path_prefix else file_cap

    raw_chunks = vector_repo.hybrid_search(
        tenant_id=tenant_id,
        project_id=project_id,
        graph_version_id=snapshot_id,
        query=query,
        limit=search_limit,
        dedupe_by_file=True,
    )
    if path_prefix:
        raw_chunks = [c for c in raw_chunks if _matches_path_prefix(c.get("file_path"), path_prefix)]

    matched_entities = graph_repo.list_entities(
        tenant_id=tenant_id,
        project_id=project_id,
        graph_version_id=snapshot_id,
        search=query if query.strip() else None,
        limit=min(file_cap * 4, 120),
    )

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

    files: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    test_refs: list[str] = []

    for c in raw_chunks[:file_cap]:
        fp = c.get("file_path") or ""
        if not fp or fp in seen_paths:
            continue
        seen_paths.add(fp)
        entry: dict[str, Any] = {
            "file": fp,
            "score": c["score"],
        }
        repo = (c.get("metadata") or {}).get("repository")
        if repo:
            entry["repo"] = repo
        if c.get("line_start") is not None or c.get("line_end") is not None:
            entry["lines"] = [c.get("line_start"), c.get("line_end")]
        syms = symbols_by_file.get(fp)
        if syms:
            entry["symbols"] = syms
        if include_snippets and c.get("excerpt"):
            entry["snippet"] = c["excerpt"][:240]
        files.append(entry)
        if "test" in fp.lower() and fp not in test_refs:
            test_refs.append(fp)

    # Also include files that had symbol matches but didn't appear in top chunks
    for fp, syms in symbols_by_file.items():
        if len(files) >= file_cap:
            break
        if fp in seen_paths:
            continue
        seen_paths.add(fp)
        files.append({"file": fp, "symbols": syms})
        if "test" in fp.lower() and fp not in test_refs:
            test_refs.append(fp)

    impacts: list[dict[str, Any]] = []
    if include_impacts:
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

    status = "OK" if (files or impacts) else "INSUFFICIENT_EVIDENCE"
    payload: dict[str, Any] = {
        "status": status,
        "query": query,
        "files": files,
        "impacts": impacts,
        "tests": test_refs[:15],
    }
    return _trim_to_token_budget(payload, ["impacts", "files", "tests"], max_tokens)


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
