"""Code intelligence parser & static relationship extractor.

Supports Python (AST) plus deterministic structural parsing for Java,
JavaScript, and TypeScript/TSX, plus OpenAPI/JSON schemas.
Returns canonical entities, relationships, searchable chunks, and evidence.
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from app.parsers.python_calls import PythonCalls
from app.core.config import PARSER_BUNDLE_VERSION
from libs.contracts.models import utc_now_iso
from libs.ontology.schema import EntityType, RelationshipType, VerificationStatus, make_canonical_key

SUPPORTED_EXTENSIONS = {
    ".py": "python",
    ".java": "java",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".json": "json",
    ".md": "markdown",
    ".txt": "text",
    ".sql": "sql",
    ".yml": "yaml",
    ".yaml": "yaml",
}


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


def _stable_id(prefix: str, key: str) -> str:
    return f"{prefix}_{_sha256(key)[:16]}"


def _file_sections(file, evidence_id, content):
    """Keep identifiers spanning window boundaries searchable in linear time."""
    line = 1
    path = file["display_name"]
    for offset in range(0, max(len(content), 1), 720):
        part = content[offset:offset + 800]
        yield {
            "chunk_id": _stable_id("chk", f"{file['graph_version_id']}:{file['canonical_key']}:{offset}"),
            **{key: file[key] for key in ("tenant_id", "project_id", "graph_version_id",
                                         "source_resource_id", "source_version")},
            "source_type": "github",
            "file_path": path,
            "symbol_fqn": path,
            "language": file["attributes"]["language"],
            "chunk_type": "file_section",
            "line_start": line,
            "line_end": line + part.removesuffix("\n").count("\n"),
            "evidence_id": evidence_id,
            "text": part or path,
            "metadata": {"repository": file["attributes"]["repository"]},
        }
        if offset + 800 >= len(content):
            break
        line += part[:720].count("\n")


def parse_python_file(
    *,
    tenant_id: str,
    project_id: str,
    graph_version_id: str,
    repo_id: str,
    repo_name: str,
    rel_path: str,
    content: str,
    commit_sha: str,
    calls: PythonCalls | None = None,
) -> dict[str, Any]:
    entities: list[dict[str, Any]] = []
    relationships: list[dict[str, Any]] = []
    chunks: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []
    now = utc_now_iso()

    file_key = make_canonical_key(tenant_id, "github", "file", f"{repo_id}:{rel_path}")
    file_entity_id = _stable_id("ent", file_key)
    file_ev_id = _stable_id("ev", f"{file_key}:{commit_sha}")

    entities.append({
        "entity_id": file_entity_id,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "graph_version_id": graph_version_id,
        "canonical_key": file_key,
        "entity_type": EntityType.FILE.value,
        "display_name": rel_path,
        "source_system": "github",
        "source_resource_id": repo_id,
        "source_external_id": f"{repo_name}/{rel_path}",
        "source_version": commit_sha,
        "parser_version": PARSER_BUNDLE_VERSION,
        "attributes": {"language": "python", "path": rel_path, "repository": repo_name},
        "created_at": now,
    })
    evidence.append({
        "evidence_id": file_ev_id,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "source_type": "github",
        "source_resource_id": repo_id,
        "external_source_id": f"{repo_name}:{rel_path}",
        "source_version": commit_sha,
        "locator": {"repository": repo_name, "path": rel_path, "line_start": 1, "line_end": len(content.splitlines())},
        "excerpt": content[:400],
        "content_hash": _sha256(content),
        "extractor": "python-ast",
        "extractor_version": PARSER_BUNDLE_VERSION,
        "observed_at": now,
    })

    chunks.extend(_file_sections(entities[0], file_ev_id, content))
    lines = content.splitlines()
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return {"entities": entities, "relationships": relationships, "chunks": chunks, "evidence": evidence, "warning": f"SyntaxError parsing {rel_path}"}

    prefixes = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Call):
            factory = stmt.value.func
            if getattr(factory, "id", getattr(factory, "attr", "")) == "APIRouter":
                for kw in stmt.value.keywords:
                    if kw.arg == "prefix" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                        for target in stmt.targets:
                            if isinstance(target, ast.Name):
                                prefixes[target.id] = kw.value.value.rstrip("/")
    is_test_file = "test" in Path(rel_path).name.lower()

    # ast.walk visits parents before children, including through control-flow blocks.
    symbols = {}
    scopes = {tree: ""}
    modules: dict[str, None] = {}
    for node in ast.walk(tree):
        scope = scopes.pop(node, "")
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules[alias.name] = None
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules["." * node.level + node.module] = None
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = f"{scope}.{node.name}" if scope else node.name
        for child in ast.iter_child_nodes(node):
            scopes[child] = scope

        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            kind = EntityType.CLASS.value if isinstance(node, ast.ClassDef) else (
                EntityType.TEST.value if is_test_file and node.name.startswith("test_") else EntityType.FUNCTION.value
            )
            sym_key = make_canonical_key(tenant_id, "github", kind, f"{repo_id}:{rel_path}:{scope}")
            sym_id = _stable_id("ent", sym_key)
            symbols[node] = sym_id
            line_start = getattr(node, "lineno", 1)
            line_end = getattr(node, "end_lineno", line_start)
            excerpt = "\n".join(lines[max(line_start - 1, 0):min(line_end, line_start + 25)])
            ev_id = _stable_id("ev", f"{sym_key}:{commit_sha}")

            entities.append({
                "entity_id": sym_id,
                "tenant_id": tenant_id,
                "project_id": project_id,
                "graph_version_id": graph_version_id,
                "canonical_key": sym_key,
                "entity_type": kind,
                "display_name": scope,
                "source_system": "github",
                "source_resource_id": repo_id,
                "source_external_id": f"{repo_name}:{rel_path}::{scope}",
                "source_version": commit_sha,
                "parser_version": PARSER_BUNDLE_VERSION,
                "attributes": {"language": "python", "path": rel_path, "line_start": line_start, "line_end": line_end},
                "created_at": now,
            })
            evidence.append({
                "evidence_id": ev_id,
                "tenant_id": tenant_id,
                "project_id": project_id,
                "source_type": "github",
                "source_resource_id": repo_id,
                "external_source_id": f"{repo_name}:{rel_path}::{scope}",
                "source_version": commit_sha,
                "locator": {"repository": repo_name, "path": rel_path, "symbol": node.name, "line_start": line_start, "line_end": line_end},
                "excerpt": excerpt[:500],
                "content_hash": _sha256(excerpt),
                "extractor": "python-ast",
                "extractor_version": PARSER_BUNDLE_VERSION,
                "observed_at": now,
            })
            relationships.append({
                "relationship_id": _stable_id("rel", f"{file_entity_id}:CONTAINS:{sym_id}"),
                "tenant_id": tenant_id,
                "project_id": project_id,
                "graph_version_id": graph_version_id,
                "source_entity_id": file_entity_id,
                "target_entity_id": sym_id,
                "relationship_type": RelationshipType.CONTAINS.value,
                "verification_status": VerificationStatus.VERIFIED.value,
                "evidence_ids": [ev_id],
                "source_resource_id": repo_id,
                "extractor_name": "python-ast",
                "extractor_version": PARSER_BUNDLE_VERSION,
                "source_version": commit_sha,
                "observed_at": now,
                "last_verified_at": now,
                "confidence": 1.0,
            })
            chunks.append({
                "chunk_id": _stable_id("chk", f"{graph_version_id}:{sym_key}"),
                "tenant_id": tenant_id,
                "project_id": project_id,
                "graph_version_id": graph_version_id,
                "source_type": "github",
                "source_resource_id": repo_id,
                "file_path": rel_path,
                "symbol_fqn": f"{rel_path}::{scope}",
                "language": "python",
                "chunk_type": "symbol",
                "line_start": line_start,
                "line_end": line_end,
                "source_version": commit_sha,
                "evidence_id": ev_id,
                "text": excerpt,
                "metadata": {"repository": repo_name, "symbol_kind": kind},
            })

            # Detect FastAPI/Flask route decorators
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute):
                        method = dec.func.attr.upper()
                        if method in ("GET", "POST", "PUT", "DELETE", "PATCH") and dec.args:
                            route_path = getattr(dec.args[0], "value", None)
                            if isinstance(route_path, str):
                                route_path = prefixes.get(getattr(dec.func.value, "id", None), "") + route_path
                                ep_key = make_canonical_key(tenant_id, "github", "endpoint", f"{repo_id}:{method}:{route_path}")
                                ep_id = _stable_id("ent", ep_key)
                                entities.append({
                                    "entity_id": ep_id,
                                    "tenant_id": tenant_id,
                                    "project_id": project_id,
                                    "graph_version_id": graph_version_id,
                                    "canonical_key": ep_key,
                                    "entity_type": EntityType.ENDPOINT.value,
                                    "display_name": f"{method} {route_path}",
                                    "source_system": "github",
                                    "source_resource_id": repo_id,
                                    "source_external_id": f"{method} {route_path}",
                                    "source_version": commit_sha,
                                    "parser_version": PARSER_BUNDLE_VERSION,
                                    "attributes": {"method": method, "path": route_path, "repository": repo_name},
                                    "created_at": now,
                                })
                                relationships.append({
                                    "relationship_id": _stable_id("rel", f"{sym_id}:IMPLEMENTS:{ep_id}"),
                                    "tenant_id": tenant_id,
                                    "project_id": project_id,
                                    "graph_version_id": graph_version_id,
                                    "source_entity_id": sym_id,
                                    "target_entity_id": ep_id,
                                    "relationship_type": RelationshipType.IMPLEMENTS.value,
                                    "verification_status": VerificationStatus.VERIFIED.value,
                                    "evidence_ids": [ev_id],
                                    "source_resource_id": repo_id,
                                    "extractor_name": "python-ast",
                                    "extractor_version": PARSER_BUNDLE_VERSION,
                                    "source_version": commit_sha,
                                    "observed_at": now,
                                    "last_verified_at": now,
                                    "confidence": 1.0,
                                })


    if calls is not None:
        calls.collect(rel_path, tree, symbols, file_entity_id, evidence, lines)

    for module in modules:
        mod_key = make_canonical_key(tenant_id, "github", "package", f"{repo_id}:{module}")
        mod_id = _stable_id("ent", mod_key)
        entities.append({
            "entity_id": mod_id,
            "tenant_id": tenant_id,
            "project_id": project_id,
            "graph_version_id": graph_version_id,
            "canonical_key": mod_key,
            "entity_type": EntityType.PACKAGE.value,
            "display_name": module,
            "source_system": "github",
            "source_resource_id": repo_id,
            "source_external_id": module,
            "source_version": commit_sha,
            "parser_version": PARSER_BUNDLE_VERSION,
            "attributes": {"ecosystem": "python"},
            "created_at": now,
        })
        relationships.append({
            "relationship_id": _stable_id("rel", f"{file_entity_id}:DEPENDS_ON:{mod_id}"),
            "tenant_id": tenant_id,
            "project_id": project_id,
            "graph_version_id": graph_version_id,
            "source_entity_id": file_entity_id,
            "target_entity_id": mod_id,
            "relationship_type": RelationshipType.DEPENDS_ON.value,
            "verification_status": VerificationStatus.VERIFIED.value,
            "evidence_ids": [file_ev_id],
            "source_resource_id": repo_id,
            "extractor_name": "python-ast",
            "extractor_version": PARSER_BUNDLE_VERSION,
            "source_version": commit_sha,
            "observed_at": now,
            "last_verified_at": now,
            "confidence": 1.0,
        })

    return {"entities": entities, "relationships": relationships, "chunks": chunks, "evidence": evidence}


def parse_generic_code_or_text(
    *,
    tenant_id: str,
    project_id: str,
    graph_version_id: str,
    repo_id: str,
    repo_name: str,
    rel_path: str,
    content: str,
    language: str,
    commit_sha: str,
) -> dict[str, Any]:
    """Structural extractor for Java, JS/TS, JSON, Markdown, SQL, YAML."""
    now = utc_now_iso()
    entities: list[dict[str, Any]] = []
    relationships: list[dict[str, Any]] = []
    chunks: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []

    file_key = make_canonical_key(tenant_id, "github", "file", f"{repo_id}:{rel_path}")
    file_entity_id = _stable_id("ent", file_key)
    ev_id = _stable_id("ev", f"{file_key}:{commit_sha}")

    entities.append({
        "entity_id": file_entity_id,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "graph_version_id": graph_version_id,
        "canonical_key": file_key,
        "entity_type": EntityType.FILE.value,
        "display_name": rel_path,
        "source_system": "github",
        "source_resource_id": repo_id,
        "source_external_id": f"{repo_name}/{rel_path}",
        "source_version": commit_sha,
        "parser_version": PARSER_BUNDLE_VERSION,
        "attributes": {"language": language, "path": rel_path, "repository": repo_name},
        "created_at": now,
    })
    evidence.append({
        "evidence_id": ev_id,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "source_type": "github",
        "source_resource_id": repo_id,
        "external_source_id": f"{repo_name}:{rel_path}",
        "source_version": commit_sha,
        "locator": {"repository": repo_name, "path": rel_path, "line_start": 1, "line_end": len(content.splitlines())},
        "excerpt": content[:500],
        "content_hash": _sha256(content),
        "extractor": f"structural-{language}",
        "extractor_version": PARSER_BUNDLE_VERSION,
        "observed_at": now,
    })

    # Lightweight symbol extraction for Java / JS / TS
    if language in ("java", "javascript", "typescript"):
        pattern = re.compile(r"\b(?:class|interface|function|export\s+(?:default\s+)?(?:function|class|const))\s+([A-Za-z_][A-Za-z0-9_]*)")
        for match in pattern.finditer(content):
            name = match.group(1)
            line_no = content.count("\n", 0, match.start()) + 1
            sym_key = make_canonical_key(tenant_id, "github", "class", f"{repo_id}:{rel_path}:{name}")
            sym_id = _stable_id("ent", sym_key)
            entities.append({
                "entity_id": sym_id,
                "tenant_id": tenant_id,
                "project_id": project_id,
                "graph_version_id": graph_version_id,
                "canonical_key": sym_key,
                "entity_type": EntityType.CLASS.value if "class" in match.group(0) else EntityType.FUNCTION.value,
                "display_name": name,
                "source_system": "github",
                "source_resource_id": repo_id,
                "source_external_id": f"{repo_name}:{rel_path}::{name}",
                "source_version": commit_sha,
                "parser_version": PARSER_BUNDLE_VERSION,
                "attributes": {"language": language, "path": rel_path, "line_start": line_no},
                "created_at": now,
            })
            relationships.append({
                "relationship_id": _stable_id("rel", f"{file_entity_id}:CONTAINS:{sym_id}"),
                "tenant_id": tenant_id,
                "project_id": project_id,
                "graph_version_id": graph_version_id,
                "source_entity_id": file_entity_id,
                "target_entity_id": sym_id,
                "relationship_type": RelationshipType.CONTAINS.value,
                "verification_status": VerificationStatus.VERIFIED.value,
                "evidence_ids": [ev_id],
                "source_resource_id": repo_id,
                "extractor_name": f"structural-{language}",
                "extractor_version": PARSER_BUNDLE_VERSION,
                "source_version": commit_sha,
                "observed_at": now,
                "last_verified_at": now,
                "confidence": 0.92,
            })

    chunks.extend(_file_sections(entities[0], ev_id, content))

    return {"entities": entities, "relationships": relationships, "chunks": chunks, "evidence": evidence}


def parse_document_content(
    *,
    tenant_id: str,
    project_id: str,
    graph_version_id: str,
    document_id: str,
    filename: str,
    fmt: str,
    raw_bytes: bytes,
    checksum: str,
) -> dict[str, Any]:
    """Parse uploaded MD, TXT, JSON, or text-extractable PDF documents."""
    now = utc_now_iso()
    if fmt == "pdf":
        # Lightweight pure-Python check: extract printable text segments if available
        decoded = raw_bytes.decode("latin-1", errors="ignore")
        text = " ".join(re.findall(r"\(([^()]{4,})\)", decoded)) or decoded[:4000]
        warning = "PDF text extracted with basic local parser; install pypdf for full layout extraction." if not text else None
    elif fmt == "json":
        try:
            obj = json.loads(raw_bytes.decode("utf-8", errors="ignore"))
            text = json.dumps(obj, indent=2)
            warning = None
        except json.JSONDecodeError:
            text = raw_bytes.decode("utf-8", errors="ignore")
            warning = "Invalid JSON; indexed as plain text."
    else:
        text = raw_bytes.decode("utf-8", errors="ignore")
        warning = None

    doc_key = make_canonical_key(tenant_id, "document", "document", document_id)
    doc_entity_id = _stable_id("ent", doc_key)
    ev_id = _stable_id("ev", f"{doc_key}:{checksum}")

    entities = [{
        "entity_id": doc_entity_id,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "graph_version_id": graph_version_id,
        "canonical_key": doc_key,
        "entity_type": EntityType.DOCUMENT.value,
        "display_name": filename,
        "source_system": "document",
        "source_resource_id": document_id,
        "source_external_id": document_id,
        "source_version": checksum[:12],
        "parser_version": PARSER_BUNDLE_VERSION,
        "attributes": {"format": fmt, "filename": filename, "checksum": checksum},
        "created_at": now,
    }]
    evidence = [{
        "evidence_id": ev_id,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "source_type": "document",
        "source_resource_id": document_id,
        "external_source_id": filename,
        "source_version": checksum[:12],
        "locator": {"document": filename, "format": fmt},
        "excerpt": text[:500],
        "content_hash": checksum,
        "extractor": f"doc-{fmt}",
        "extractor_version": PARSER_BUNDLE_VERSION,
        "observed_at": now,
    }]

    chunks: list[dict[str, Any]] = []
    step = 800
    for idx in range(0, max(len(text), 1), step):
        part = text[idx:idx + step]
        if not part.strip():
            continue
        chunks.append({
            "chunk_id": _stable_id("chk", f"{graph_version_id}:{doc_key}:{idx}"),
            "tenant_id": tenant_id,
            "project_id": project_id,
            "graph_version_id": graph_version_id,
            "source_type": "document",
            "source_resource_id": document_id,
            "file_path": filename,
            "symbol_fqn": f"doc:{filename}",
            "language": fmt,
            "chunk_type": "doc_section",
            "line_start": text.count("\n", 0, idx) + 1,
            "line_end": text.count("\n", 0, idx + len(part)) + 1,
            "source_version": checksum[:12],
            "evidence_id": ev_id,
            "text": part,
            "metadata": {"filename": filename, "format": fmt},
        })

    return {
        "entities": entities,
        "relationships": [],
        "chunks": chunks,
        "evidence": evidence,
        "warning": warning,
    }
