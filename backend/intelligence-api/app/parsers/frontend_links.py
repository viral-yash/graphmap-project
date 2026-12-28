"""Resolve only unambiguous local imports within one repository scan."""
import json
import posixpath
import subprocess
from pathlib import Path

from libs.adapters.vector.repository import is_test_path
from libs.ontology.schema import RelationshipType, VerificationStatus
from app.parsers.code_parser import _stable_id

_HELPER = Path(__file__).resolve().parents[4] / "frontend/scripts/imports.cjs"


def frontend_links(sources, files, warnings):
    if not sources:
        return
    try:
        result = subprocess.run(
            ["node", str(_HELPER)], input=json.dumps(sources), text=True,
            encoding="utf-8", capture_output=True, timeout=60, check=True,
        )
        refs = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        warnings.append("Frontend import analysis unavailable. Check Node and frontend TypeScript installation.")
        return

    seen = set()
    for path, spec in refs:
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
        yield {
            **{k: source[k] for k in ("tenant_id", "project_id", "graph_version_id",
                                      "source_resource_id", "source_version")},
            "relationship_id": _stable_id("rel", f"{source['entity_id']}:{kind}:{dest['entity_id']}"),
            "source_entity_id": source["entity_id"],
            "target_entity_id": dest["entity_id"],
            "relationship_type": kind,
            "verification_status": VerificationStatus.INFERRED.value,
            "evidence_ids": [evidence],
            "extractor_name": "typescript-import",
            "extractor_version": source["parser_version"],
            "observed_at": source["created_at"],
            "confidence": 0.75 if kind == RelationshipType.TESTS.value else 0.9,
        }
