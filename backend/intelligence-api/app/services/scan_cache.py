"""Local scan inventory and snapshot-scoped reuse."""
import hashlib
import json

from app.core.config import MAX_SCAN_FILES, PARSER_BUNDLE_VERSION
from app.parsers.code_parser import SUPPORTED_EXTENSIONS

IGNORED = {".git", "node_modules", ".venv", "venv", "dist", "__pycache__", "target", ".pytest_cache", "cdk.out"}


def inventory(root, warnings):
    sources = {}
    unsupported = 0
    for path in root.rglob("*"):
        if path.is_symlink() or path.is_dir() or any(part in IGNORED for part in path.parts):
            continue
        if len(sources) >= MAX_SCAN_FILES:
            warnings.append(f"Reached local scan cap of {MAX_SCAN_FILES} files.")
            break
        language = SUPPORTED_EXTENSIONS.get(path.suffix.lower())
        if not language:
            unsupported += 1
            continue
        rel = path.relative_to(root).as_posix()
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            warnings.append(f"Could not read {rel}")
            continue
        sources[rel] = language, content, hashlib.sha256(content.encode()).hexdigest()
    return sources, unsupported


def previous_files(db, scope, repo):
    return {path: (version, json.loads(attrs)) for path, version, attrs in db.execute("""
        SELECT display_name,parser_version,attributes_json FROM graph_entities
        WHERE tenant_id=? AND project_id=? AND graph_version_id=? AND source_resource_id=?
          AND entity_type='File'""", (*scope, repo))}


def reusable(previous, sources, package):
    return {path for path, (version, attrs) in previous.items()
            if path in sources and version == PARSER_BUNDLE_VERSION
            and attrs.get("scan_hash") == sources[path][2]
            and attrs.get("package_root") == package}


def stage_reuse(db, scope, repo, paths):
    # Only Python structural edges are copied. Rebuild cross-file links from facts.
    db.execute("CREATE TEMP TABLE keep_paths(path TEXT PRIMARY KEY)")
    db.executemany("INSERT INTO keep_paths VALUES (?)", [(p,) for p in paths])
    db.execute("CREATE TEMP TABLE keep_ids(id TEXT PRIMARY KEY)")
    if not paths:
        return
    db.execute("""INSERT OR IGNORE INTO keep_ids
        SELECT entity_id FROM graph_entities WHERE tenant_id=? AND project_id=?
        AND graph_version_id=? AND source_resource_id=?
        AND json_extract(attributes_json,'$.path') IN keep_paths
        AND entity_type NOT IN ('Endpoint','Package')""", (*scope, repo))
    db.execute("""INSERT OR IGNORE INTO keep_ids
        SELECT target_entity_id FROM graph_relationships WHERE tenant_id=? AND project_id=?
        AND graph_version_id=? AND source_resource_id=? AND extractor_name='python-ast'
        AND source_entity_id IN keep_ids""", (*scope, repo))


def coverage(db, scope):
    # Paths alone collapse files such as README.md in different repositories.
    rows = db.execute("""
        WITH chunks AS (SELECT DISTINCT source_resource_id,file_path FROM vector_chunks
          WHERE tenant_id=? AND project_id=? AND graph_version_id=? AND source_type='github')
        SELECT e.source_resource_id,e.display_name,c.file_path FROM graph_entities e
        LEFT JOIN chunks c ON e.source_resource_id=c.source_resource_id AND e.display_name=c.file_path
        WHERE e.tenant_id=? AND e.project_id=? AND e.graph_version_id=? AND e.entity_type='File'
    """, (*scope, *scope)).fetchall()
    missing = [{"repository_id": repo, "path": path} for repo, path, hit in rows if hit is None]
    return {"files": len(rows), "distinct_paths": len({r[1] for r in rows}),
            "without_chunks": len(missing), "missing_sample": missing[:20]}
