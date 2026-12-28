"""Resolve only unambiguous local imports within one repository scan."""
import json
from collections import defaultdict
import posixpath
import re
import subprocess
from pathlib import Path

from libs.adapters.vector.repository import is_test_path
from libs.ontology.schema import RelationshipType, VerificationStatus, make_canonical_key
from app.parsers.code_parser import _stable_id

_HELPER = Path(__file__).resolve().parents[4] / "frontend/scripts/imports.cjs"


def frontend_links(sources, files, symbols, warnings):
    if not sources:
        return
    try:
        result = subprocess.run(
            ["node", str(_HELPER)], input=json.dumps(sources), text=True,
            encoding="utf-8", capture_output=True, timeout=60, check=True,
        )
        result = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        for path in sources:
            files[path][0]["attributes"].pop("scan_hash", None)
        warnings.append("Frontend import analysis unavailable. Check Node and frontend TypeScript installation.")
        return

    for path, name, line in result["definitions"]:
        if (path, name) in symbols:
            continue
        file, evidence = files[path]
        key = make_canonical_key(file["tenant_id"], "github", "function",
                                 f"{file['source_resource_id']}:{path}:{name}")
        symbol = {**file, "canonical_key": key, "entity_id": _stable_id("ent", key),
                  "entity_type": "Function", "display_name": name,
                  "source_external_id": f"{file['source_external_id']}::{name}",
                  "attributes": {**file["attributes"], "line_start": line}}
        symbol["attributes"].pop("scan_hash", None)
        symbols[path, name] = symbol
        yield _link(file, symbol["entity_id"], evidence, "CONTAINS")

    seen = set()
    for path, owner, target, name in result["calls"]:
        source = symbols.get((path, owner))
        dest = symbols.get((target, name))
        if source and dest and (path, owner, target, name) not in seen:
            seen.add((path, owner, target, name))
            yield _link(source, dest["entity_id"], files[path][1], "CALLS")
    for path, owner, route in result["http"]:
        source = symbols.get((path, owner))
        if source:
            attrs = source["attributes"]
            attrs["http_evidence"] = files[path][1]
            attrs.setdefault("http_routes", []).append(route)
    for path, spec in result["refs"]:
        base = posixpath.normpath(posixpath.join(posixpath.dirname(path), spec))
        candidates = {base}
        if not posixpath.splitext(base)[1]:
            candidates.update(base + suffix + ext for suffix in ("", "/index")
                              for ext in (".js", ".jsx", ".ts", ".tsx", ".json"))
        matches = {name for name in candidates if name in files}
        if len(matches) != 1:
            continue
        target = matches.pop()
        if path == target or (path, target) in seen:
            continue
        seen.add((path, target))
        source, evidence = files[path]
        dest = files[target][0]
        kind = (RelationshipType.TESTS if is_test_path(path) and not is_test_path(target)
                else RelationshipType.DEPENDS_ON).value
        yield _link(source, dest["entity_id"], evidence, kind)


def _link(source, dest_id, evidence, kind):
    return {
        "tenant_id": source["tenant_id"], "project_id": source["project_id"],
        "graph_version_id": source["graph_version_id"], "source_resource_id": source["source_resource_id"],
        "source_version": source["source_version"],
        "relationship_id": _stable_id("rel", f"{source['entity_id']}:{kind}:{dest_id}"),
        "source_entity_id": source["entity_id"], "target_entity_id": dest_id,
        "relationship_type": kind, "verification_status": VerificationStatus.INFERRED.value,
        "evidence_ids": [evidence],
        "extractor_name": "frontend-http" if kind == "HTTP_CALLS" else "typescript-compiler",
        "extractor_version": source["parser_version"], "observed_at": source["created_at"],
        "confidence": 0.75 if kind in ("TESTS", "HTTP_CALLS") else 0.9,
    }


def frontend_http(db, scope):
    # Re-resolve after every repository change, including backend deletions.
    handlers = defaultdict(set)
    for name, handler in db.execute("""
        SELECT e.display_name,r.source_entity_id FROM graph_relationships r
        JOIN graph_entities e USING (tenant_id,project_id,graph_version_id)
        WHERE r.tenant_id=? AND r.project_id=? AND r.graph_version_id=?
          AND r.relationship_type='IMPLEMENTS' AND e.entity_id=r.target_entity_id
          AND e.entity_type='Endpoint'""", scope):
        # Match template parameters by segment, independent of the local variable name.
        normalized = re.sub(r"(?<=/)\{[A-Za-z_]\w*\}(?=/|$)", "{}", name)
        handlers[normalized].add(handler)
    for source in db.execute("""
        SELECT * FROM graph_entities WHERE tenant_id=? AND project_id=? AND graph_version_id=?
        AND entity_type='Function' AND json_type(attributes_json,'$.http_routes')='array'
    """, scope):
        attrs = json.loads(source["attributes_json"])
        for route in set(attrs["http_routes"]):
            targets = handlers[route]
            if len(targets) == 1:
                yield _link(source, next(iter(targets)), attrs["http_evidence"], "HTTP_CALLS")
