"""Deterministic, evidence-backed Project & Repository Summary generator.

Produces a plain-English overview of what a project and its indexed repositories
do by inspecting:
- Indexed README / documentation chunks
- Active graph entities (services, endpoints, events, classes, tables, tests)
- Language / source distribution
- Parser coverage & unsupported-file warnings

Never fabricates capabilities when evidence is missing; works locally without
requiring an external LLM key.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any

from app.db.database import connect_db
from app.services.stores import get_active_snapshot_id, graph_repo


def _clean_markdown(text: str, max_len: int = 320) -> str:
    lines = []
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith("![") or s.startswith("[!["):
            continue
        s = re.sub(r"^#+\s*", "", s)
        s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
        s = re.sub(r"[`*_>]", "", s).strip()
        if len(s) >= 12:
            lines.append(s)
        if sum(len(x) for x in lines) >= max_len:
            break
    joined = " ".join(lines)
    if len(joined) > max_len:
        joined = joined[: max_len - 1].rsplit(" ", 1)[0] + "…"
    return joined


def generate_project_summary(tenant_id: str, project_id: str) -> dict[str, Any]:
    with connect_db() as conn:
        proj_row = conn.execute(
            "SELECT id, name, description FROM projects WHERE id=? AND tenant_id=?",
            (project_id, tenant_id),
        ).fetchone()
        repo_rows = conn.execute(
            "SELECT id, full_name, default_branch, last_commit_sha FROM repositories WHERE tenant_id=? AND project_id=? ORDER BY created_at ASC",
            (tenant_id, project_id),
        ).fetchall()
        doc_rows = conn.execute(
            "SELECT id, filename, format, chunk_count FROM documents WHERE tenant_id=? AND project_id=? ORDER BY created_at ASC",
            (tenant_id, project_id),
        ).fetchall()
        job_rows = conn.execute(
            "SELECT source_resource_id, summary_json FROM ingestion_jobs WHERE tenant_id=? AND project_id=? ORDER BY created_at DESC",
            (tenant_id, project_id),
        ).fetchall()
        ev_rows = conn.execute(
            """SELECT evidence_id, source_type, source_resource_id, external_source_id, locator_json, excerpt
               FROM source_evidence
               WHERE tenant_id=? AND project_id=?""",
            (tenant_id, project_id),
        ).fetchall()

    proj = dict(proj_row) if proj_row else {"id": project_id, "name": project_id, "description": ""}
    snapshot_id = get_active_snapshot_id(tenant_id, project_id)

    if not snapshot_id:
        return {
            "project_id": project_id,
            "project_name": proj["name"],
            "graph_version_id": None,
            "status": "INSUFFICIENT_EVIDENCE",
            "overview": (
                f"{proj['name']} has no published graph snapshot yet. "
                "Connect a repository or upload documents to generate an evidence-backed summary."
            ),
            "languages": [],
            "repositories": [],
            "highlights": {"services": [], "endpoints": [], "events": [], "tables": [], "classes": [], "tests": []},
            "coverage": {"files_scanned": 0, "unsupported_files": 0, "gaps": ["No published graph snapshot available."]},
            "evidence_ids": [],
        }

    # Exact counts via SQL aggregation (no 500-entity / 1,000-edge cap!)
    with connect_db() as conn:
        total_entities = int(conn.execute(
            "SELECT COUNT(*) FROM graph_entities WHERE tenant_id=? AND project_id=? AND graph_version_id=?",
            (tenant_id, project_id, snapshot_id),
        ).fetchone()[0])
        total_edges = int(conn.execute(
            "SELECT COUNT(*) FROM graph_relationships WHERE tenant_id=? AND project_id=? AND graph_version_id=?",
            (tenant_id, project_id, snapshot_id),
        ).fetchone()[0])
        rel_type_rows = conn.execute(
            """SELECT relationship_type, COUNT(*) AS cnt
               FROM graph_relationships
               WHERE tenant_id=? AND project_id=? AND graph_version_id=?
               GROUP BY relationship_type ORDER BY cnt DESC""",
            (tenant_id, project_id, snapshot_id),
        ).fetchall()
        repo_entity_rows = conn.execute(
            """SELECT source_resource_id, entity_type, COUNT(*) AS cnt
               FROM graph_entities
               WHERE tenant_id=? AND project_id=? AND graph_version_id=?
               GROUP BY source_resource_id, entity_type""",
            (tenant_id, project_id, snapshot_id),
        ).fetchall()
        repo_edge_rows = conn.execute(
            """SELECT source_resource_id, COUNT(*) AS cnt
               FROM graph_relationships
               WHERE tenant_id=? AND project_id=? AND graph_version_id=? AND relationship_type != 'CONTAINS'
               GROUP BY source_resource_id""",
            (tenant_id, project_id, snapshot_id),
        ).fetchall()
        file_lang_rows = conn.execute(
            """SELECT source_resource_id, json_extract(attributes_json, '$.language') AS lang, COUNT(*) AS cnt
               FROM graph_entities
               WHERE tenant_id=? AND project_id=? AND graph_version_id=? AND entity_type='File'
               GROUP BY source_resource_id, lang""",
            (tenant_id, project_id, snapshot_id),
        ).fetchall()

    entities = graph_repo.list_entities(tenant_id, project_id, snapshot_id, limit=2000)

    lang_counts: Counter[str] = Counter()
    repo_lang_map: dict[str, Counter[str]] = {}
    for flr in file_lang_rows:
        lang = flr["lang"]
        if not lang:
            continue
        cnt = int(flr["cnt"])
        lang_counts[str(lang)] += cnt
        repo_lang_map.setdefault(flr["source_resource_id"], Counter())[str(lang)] += cnt

    repo_type_counts: dict[str, dict[str, int]] = {}
    repo_total_counts: Counter[str] = Counter()
    for rer in repo_entity_rows:
        rid = rer["source_resource_id"]
        cnt = int(rer["cnt"])
        repo_type_counts.setdefault(rid, {})[rer["entity_type"]] = cnt
        repo_total_counts[rid] += cnt

    repo_dep_edges = {r["source_resource_id"]: int(r["cnt"]) for r in repo_edge_rows}

    by_type: dict[str, list[dict[str, Any]]] = {}
    for ent in entities:
        by_type.setdefault(ent["entity_type"], []).append(ent)

    def _classify_repo_role(full_name: str, langs: Counter[str], tcounts: dict[str, int]) -> str:
        low = full_name.lower()
        if any(k in low for k in ("frontend", "web", "ui", "portal", "dashboard")):
            return "frontend"
        if any(k in low for k in ("infra", "iac", "cdk", "terraform", "k8s", "helm")):
            return "infrastructure"
        if any(k in low for k in ("chat", "bot", "forecast", "ai-", "ml", "recommend", "llm")):
            return "ai_ml_service"
        if any(k in low for k in ("worker", "ingest", "pipeline", "etl", "batch")):
            return "worker"
        if any(k in low for k in ("lib", "common", "shared", "sdk", "util")):
            return "shared_library"
        if tcounts.get("Endpoint", 0) > 0 or any(k in low for k in ("backend", "api", "service", "server")):
            return "backend_api"
        if langs.get("typescript", 0) + langs.get("javascript", 0) > langs.get("python", 0) + langs.get("java", 0):
            return "frontend_or_node"
        if tcounts.get("Test", 0) > tcounts.get("Function", 0) and tcounts.get("Test", 0) > 0:
            return "tests"
        return "service"

    # Gather README / doc excerpts per repository/source
    readme_by_repo: dict[str, tuple[str, str]] = {}  # resource_id -> (excerpt, evidence_id)
    doc_excerpts: list[tuple[str, str, str]] = []
    used_evidence_ids: list[str] = []

    for r in ev_rows:
        loc = json.loads(r["locator_json"] or "{}")
        path_lower = str(loc.get("path", "")).lower()
        if "readme" in path_lower and r["excerpt"]:
            cleaned = _clean_markdown(r["excerpt"], 280)
            if cleaned:
                readme_by_repo[r["source_resource_id"]] = (cleaned, r["evidence_id"])
        elif r["source_type"] == "document" and r["excerpt"]:
            cleaned = _clean_markdown(r["excerpt"], 240)
            if cleaned:
                doc_excerpts.append((r["external_source_id"], cleaned, r["evidence_id"]))

    # Aggregate scan coverage from jobs
    files_scanned = 0
    unsupported_files = 0
    for j in job_rows:
        s = json.loads(j["summary_json"] or "{}")
        files_scanned += int(s.get("files_scanned", 0))
        unsupported_files += int(s.get("unsupported_files", 0))

    # Build per-repository summaries with exact counts & architectural roles
    repo_summaries: list[dict[str, Any]] = []
    for repo in repo_rows:
        rid = repo["id"]
        repo_ents = [e for e in entities if e.get("source_resource_id") == rid]
        repo_langs = repo_lang_map.get(rid, Counter())
        tcounts = repo_type_counts.get(rid, {})
        role = _classify_repo_role(repo["full_name"], repo_langs, tcounts)
        entrypoints = [
            e["display_name"]
            for e in repo_ents
            if e["entity_type"] in ("Endpoint", "Event", "Service")
        ][:6]
        key_symbols = [
            e["display_name"]
            for e in repo_ents
            if e["entity_type"] in ("Service", "Class", "Endpoint", "Event")
        ][:6]
        if not key_symbols:
            key_symbols = [e["display_name"] for e in repo_ents if e["entity_type"] == "Function"][:6]

        readme_info = readme_by_repo.get(rid)
        exact_ent_count = repo_total_counts.get(rid, len(repo_ents))
        if readme_info:
            desc, ev_id = readme_info
            used_evidence_ids.append(ev_id)
            source = "readme"
        elif key_symbols:
            desc = f"Role: {role.replace('_', ' ')}. Contains {exact_ent_count} indexed entities including: {', '.join(key_symbols[:4])}."
            source = "static_analysis"
        else:
            desc = f"Repository registered ({exact_ent_count} indexed entities) with limited parsed symbol metadata."
            source = "metadata"

        repo_summaries.append(
            {
                "id": rid,
                "full_name": repo["full_name"],
                "role": role,
                "default_branch": repo["default_branch"],
                "last_commit_sha": repo["last_commit_sha"],
                "languages": [l for l, _ in repo_langs.most_common(4)],
                "entity_count": exact_ent_count,
                "file_count": tcounts.get("File", 0),
                "dependency_edges": repo_dep_edges.get(rid, 0),
                "entrypoints": entrypoints,
                "summary": desc,
                "summary_source": source,
                "key_symbols": key_symbols,
            }
        )

    # Compose top-level plain-English overview
    top_langs = [l for l, _ in lang_counts.most_common(4)]
    overview_parts: list[str] = []
    if proj.get("description"):
        overview_parts.append(proj["description"].rstrip(".") + ".")
    if repo_summaries:
        lang_phrase = f" written primarily in {', '.join(top_langs)}" if top_langs else ""
        overview_parts.append(
            f"It indexes {len(repo_summaries)} repositor{'y' if len(repo_summaries) == 1 else 'ies'}{lang_phrase}, "
            f"mapping {total_entities} canonical entities and {total_edges} relationships."
        )
    if doc_excerpts:
        doc_name, doc_text, doc_ev = doc_excerpts[0]
        overview_parts.append(f"Document context ({doc_name}): {doc_text}")
        used_evidence_ids.append(doc_ev)

    def _top_names(entity_type: str, limit: int = 8) -> list[str]:
        return [e["display_name"] for e in by_type.get(entity_type, [])[:limit]]

    gaps: list[str] = []
    if unsupported_files > 0:
        gaps.append(f"{unsupported_files} file(s) had unsupported extensions and were not parsed.")
    if not readme_by_repo and not doc_excerpts:
        gaps.append("No README.md or architecture document excerpts were found; summary relies on static code analysis.")
    gaps.append("Summary is generated deterministically from indexed evidence without external LLM synthesis.")

    return {
        "project_id": project_id,
        "project_name": proj["name"],
        "graph_version_id": snapshot_id,
        "status": "OK",
        "overview": " ".join(overview_parts) or f"{proj['name']} contains {total_entities} indexed entities.",
        "totals": {
            "entities": total_entities,
            "relationships": total_edges,
            "relationship_breakdown": {r["relationship_type"]: int(r["cnt"]) for r in rel_type_rows},
        },
        "languages": [{"language": l, "files": c} for l, c in lang_counts.most_common(8)],
        "repositories": repo_summaries,
        "documents": [dict(d) for d in doc_rows],
        "highlights": {
            "services": _top_names("Service"),
            "endpoints": _top_names("Endpoint"),
            "events": _top_names("Event"),
            "tables": _top_names("Table"),
            "classes": _top_names("Class"),
            "tests": _top_names("Test"),
        },
        "coverage": {
            "files_scanned": files_scanned,
            "unsupported_files": unsupported_files,
            "gaps": gaps,
        },
        "evidence_ids": list(dict.fromkeys(used_evidence_ids)),
    }


def generate_compact_architecture_summary(
    tenant_id: str,
    project_id: str,
    max_repos: int = 20,
) -> dict[str, Any]:
    """Token-efficient repository-level architecture summary for MCP agents."""
    full = generate_project_summary(tenant_id, project_id)
    if full.get("status") != "OK":
        return {"status": full.get("status", "INSUFFICIENT_EVIDENCE"), "project": full.get("project_name"), "repos": []}
    compact_repos = []
    for r in full.get("repositories", [])[:max_repos]:
        entry: dict[str, Any] = {
            "repo": r["full_name"],
            "role": r.get("role", "service"),
            "files": r.get("file_count", 0),
            "entities": r.get("entity_count", 0),
            "deps": r.get("dependency_edges", 0),
        }
        if r.get("languages"):
            entry["langs"] = r["languages"][:3]
        if r.get("entrypoints"):
            entry["entrypoints"] = r["entrypoints"][:4]
        elif r.get("key_symbols"):
            entry["symbols"] = r["key_symbols"][:4]
        compact_repos.append(entry)
    return {
        "status": "OK",
        "project": full["project_name"],
        "totals": full.get("totals", {}),
        "langs": [f"{l['language']}:{l['files']}" for l in full.get("languages", [])[:6]],
        "repos": compact_repos,
    }


_STOP_TOKENS = frozenset({
    "test", "tests", "spec", "init", "index", "main", "utils", "util", "common",
    "helper", "helpers", "config", "configs", "types", "type", "models", "model",
    "service", "services", "handler", "handlers", "client", "clients", "store",
    "base", "core", "app", "src", "lib", "api", "data", "mock", "mocks", "python",
    "layers", "lambdas", "hawkeye", "features", "components", "hooks", "queries",
    "scripts", "tools", "stacks", "stack", "get", "post", "put", "delete", "list",
    "create", "update", "build", "error", "errors", "exception", "exceptions",
})


def generate_project_dictionary(
    tenant_id: str,
    project_id: str,
    max_terms: int = 35,
    max_symbols_per_repo: int = 8,
) -> dict[str, Any]:
    """Build an ultra-compact domain dictionary + repo map for low-token MCP agents.

    Maps recurring domain concepts to exact indexed files/symbols and summarizes
    every repository in ~1,000 tokens so AI agents know exact terms on turn 1
    instead of running multiple blind keyword searches.
    """
    with connect_db() as conn:
        proj_row = conn.execute(
            "SELECT id, name FROM projects WHERE id=? AND tenant_id=?",
            (project_id, tenant_id),
        ).fetchone()
        repo_rows = conn.execute(
            "SELECT id, full_name FROM repositories WHERE tenant_id=? AND project_id=? ORDER BY created_at ASC",
            (tenant_id, project_id),
        ).fetchall()

    proj_name = proj_row["name"] if proj_row else project_id
    snapshot_id = get_active_snapshot_id(tenant_id, project_id)
    if not snapshot_id:
        return {
            "project_id": project_id,
            "project_name": proj_name,
            "graph_version_id": None,
            "status": "INSUFFICIENT_EVIDENCE",
            "repos": [],
            "domain_dictionary": {},
        }

    with connect_db() as conn:
        ent_rows = conn.execute(
            """SELECT entity_type, display_name, source_resource_id
               FROM graph_entities
               WHERE tenant_id=? AND project_id=? AND graph_version_id=?""",
            (tenant_id, project_id, snapshot_id),
        ).fetchall()

    repo_name_map = {r["id"]: r["full_name"] for r in repo_rows}
    symbols_by_repo: dict[str, Counter[str]] = {r["id"]: Counter() for r in repo_rows}
    term_to_targets: dict[str, list[str]] = {}
    term_counts: Counter[str] = Counter()

    def _add_term(term: str, target: str) -> None:
        if len(term) < 4 or term in _STOP_TOKENS or term.isdigit():
            return
        term_counts[term] += 1
        bucket = term_to_targets.setdefault(term, [])
        if target not in bucket and len(bucket) < 6:
            bucket.append(target)

    for row in ent_rows:
        etype = row["entity_type"]
        name = row["display_name"]
        rid = row["source_resource_id"]

        if etype in ("Service", "Endpoint", "Event", "Table", "Class") and rid in symbols_by_repo:
            symbols_by_repo[rid][name] += 1

        # Extract domain terms from filenames & class/service/endpoint names
        if etype in ("File", "Class", "Service", "Endpoint", "Event", "Table"):
            target_label = name.rsplit("/", 1)[-1] if etype == "File" else name
            if etype == "File" and target_label.startswith(("test_", "__")):
                continue
            # Split snake_case, kebab-case, and CamelCase
            raw_parts = re.split(r"[^a-zA-Z0-9]+", target_label.rsplit(".", 1)[0])
            for part in raw_parts:
                # Split CamelCase subwords
                camel_parts = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z]|$)", part)
                for sub in camel_parts:
                    _add_term(sub.lower(), target_label)

    # Keep top recurring domain concepts that map to >= 2 concrete symbols/files
    top_terms = {}
    for term, _cnt in term_counts.most_common(max_terms * 3):
        targets = term_to_targets.get(term, [])
        if len(targets) >= 2:
            top_terms[term] = targets
        if len(top_terms) >= max_terms:
            break

    repo_map = []
    for r in repo_rows:
        rid = r["id"]
        top_syms = [s for s, _ in symbols_by_repo.get(rid, Counter()).most_common(max_symbols_per_repo)]
        repo_map.append({
            "repo": repo_name_map[rid],
            "key_symbols": top_syms,
        })

    return {
        "project_id": project_id,
        "project_name": proj_name,
        "graph_version_id": snapshot_id,
        "status": "OK",
        "repos": repo_map,
        "domain_dictionary": top_terms,
    }
