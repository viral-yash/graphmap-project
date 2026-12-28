"""Aggregate the active snapshot independently of graph visualization limits."""
from collections import Counter, defaultdict
from pathlib import Path

from app.core.config import PARSER_BUNDLE_VERSION
from app.db.database import connect_db
from app.parsers.code_parser import SUPPORTED_EXTENSIONS


def snapshot_stats(tenant, project, snapshot):
    scope = (tenant, project, snapshot)
    languages = defaultdict(Counter)
    stale = set()
    with connect_db() as db:
        types = dict(db.execute("""
            SELECT entity_type, count(*) FROM graph_entities
            WHERE tenant_id=? AND project_id=? AND graph_version_id=? GROUP BY entity_type
        """, scope).fetchall())
        statuses = dict(db.execute("""
            SELECT verification_status, count(*) FROM graph_relationships
            WHERE tenant_id=? AND project_id=? AND graph_version_id=? GROUP BY verification_status
        """, scope).fetchall())
        for repo, version, name, lang, repository in db.execute("""
            SELECT e.source_resource_id, e.parser_version, e.display_name,
                   json_extract(e.attributes_json,'$.language'), json_extract(e.attributes_json,'$.repository')
            FROM graph_entities e WHERE tenant_id=? AND project_id=? AND graph_version_id=?
              AND entity_type='File'
        """, scope):
            if version != PARSER_BUNDLE_VERSION:
                stale.add(repository or repo)
            language = lang or SUPPORTED_EXTENSIONS.get(Path(name).suffix.lower(), "unknown")
            languages[repo][language] += 1
        names = {row[0]: row[1] for row in db.execute(
            "SELECT id,full_name FROM repositories WHERE tenant_id=? AND project_id=?", scope[:2])}
    return types, statuses, languages, sorted({names.get(r, r or "unknown") for r in stale})
