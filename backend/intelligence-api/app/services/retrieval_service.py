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
    limit: int = 20,
    dedupe_by_file: bool = True,
    compact: bool = False,
) -> dict[str, Any]:
    request_id = str(uuid.uuid4())
    snapshot_id = get_active_snapshot_id(tenant_id, project_id)
    if not snapshot_id:
        return {
            "request_id": request_id,
            "graph_version_id": None,
            "status": "INSUFFICIENT_EVIDENCE",
            "query": query,
            "entities": [],
            "chunks": [],
            "evidence": {},
            "summary": "No published graph snapshot exists yet for this project. Connect a source and run a scan.",
            "coverage_gaps": ["No published graph snapshot available"],
        }

    # 1. Exact / deterministic entity search
    entities = graph_repo.list_entities(
        tenant_id=tenant_id,
        project_id=project_id,
        graph_version_id=snapshot_id,
        entity_type=entity_type,
        search=query if query.strip() else None,
        limit=limit,
    )

    # 2. Hybrid vector/lexical search over indexed chunks (deduplicated per file for high recall)
    chunks = vector_repo.hybrid_search(
        tenant_id=tenant_id,
        project_id=project_id,
        graph_version_id=snapshot_id,
        query=query,
        source_types=source_types,
        limit=limit,
        dedupe_by_file=dedupe_by_file,
    )

    # 3. Gather traceable evidence records (omit bulky raw excerpts in compact mode)
    ev_ids = [c["evidence_id"] for c in chunks if c.get("evidence_id")]
    evidence_map = {} if compact else fetch_evidence_map(tenant_id, project_id, ev_ids)
    if compact:
        chunks = [
            {
                "score": c["score"],
                "file_path": c["file_path"],
                "repository": c.get("metadata", {}).get("repository"),
                "line_start": c["line_start"],
                "line_end": c["line_end"],
                "source_type": c["source_type"],
                "evidence_id": c["evidence_id"],
            }
            for c in chunks
        ]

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
) -> dict[str, Any]:
    analysis_id = str(uuid.uuid4())
    snapshot_id = get_active_snapshot_id(tenant_id, project_id)
    now = utc_now_iso()

    if not snapshot_id:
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

    return result
