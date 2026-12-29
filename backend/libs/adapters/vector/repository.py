"""Vector/Hybrid Search Repository interface + local SQLite/BM25-style implementation.

Mirrors the Qdrant payload design and mandatory tenant/project/snapshot filter
rules in TADD Section 9.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
from abc import ABC, abstractmethod
from collections import Counter
from pathlib import Path
from typing import Any, Optional


_TOKEN_RE = re.compile(r"[a-zA-Z0-9_./:-]+")
_TEST_QUERY_TERMS = frozenset({
    "test", "tests", "testing", "pytest", "unittest", "junit", "jest", "vitest",
    "spec", "specs", "mock", "mocks", "mocking", "fixture", "fixtures", "assert",
})
_GENERIC_QUERY_TERMS = frozenset({
    "client", "clients", "service", "services", "handler", "handlers",
    "error", "errors", "status", "request", "requests", "response", "responses",
    "config", "configs", "utils", "util", "helper", "helpers", "data", "item",
    "items", "user", "users", "model", "models", "schema", "schemas", "base",
    "core", "app", "api", "index", "main", "type", "types", "get", "post",
    "put", "delete", "list", "create", "update", "send", "handle", "manager",
})
_TEST_PATH_RE = re.compile(
    r"(^|/)(tests?|__tests__|specs?|test[-_][^/]*)(/|$)|"
    r"(^|/)test_[^/]+\.py$|"
    r"[^/]+_test\.py$|"
    r"[^/]+\.(test|spec)\.[jt]sx?$|"
    r"[^/]+Test\.java$",
    re.IGNORECASE,
)


def is_test_path(file_path: Optional[str]) -> bool:
    if not file_path:
        return False
    return bool(_TEST_PATH_RE.search(file_path.replace("\\", "/")))


def query_asks_for_tests(query: str) -> bool:
    tokens = set(re.findall(r"[a-zA-Z0-9_]+", (query or "").lower()))
    return bool(tokens & _TEST_QUERY_TERMS)


def _tokenize(text: str) -> list[str]:
    tokens = []
    for raw in _TOKEN_RE.findall(text.lower()):
        tokens.append(raw)
        # Split camelCase/snake_case/path fragments for better lexical recall
        for part in re.split(r"[_./:-]+", raw):
            if part and part != raw and len(part) >= 2:
                tokens.append(part)
    return tokens


class VectorRepository(ABC):
    @abstractmethod
    def upsert_chunk(self, chunk: dict[str, Any]) -> None: ...

    @abstractmethod
    def hybrid_search(
        self,
        tenant_id: str,
        project_id: str,
        graph_version_id: str,
        query: str,
        source_types: Optional[list[str]] = None,
        limit: int = 20,
        dedupe_by_file: bool = False,
        prefer_impl: bool = True,
        include_tests: bool = True,
    ) -> list[dict[str, Any]]: ...

    @abstractmethod
    def copy_snapshot_chunks(
        self,
        tenant_id: str,
        project_id: str,
        from_snapshot_id: str,
        to_snapshot_id: str,
    ) -> None: ...

    @abstractmethod
    def delete_snapshot(
        self, tenant_id: str, project_id: str, graph_version_id: str
    ) -> None: ...

    @abstractmethod
    def delete_by_source(
        self, tenant_id: str, project_id: str, source_resource_id: str
    ) -> None: ...


class LocalVectorRepository(VectorRepository):
    """Pure-Python hybrid lexical + TF-IDF cosine store simulating Qdrant locally."""

    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA cache_size=-32000")
        conn.execute("PRAGMA temp_store=MEMORY")
        return conn

    def _init_schema(self) -> None:
        self._fts_enabled = True
        self._fts_ready_scopes: set[tuple[str, str, str]] = set()
        self._fts_lock = threading.Lock()
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS vector_chunks (
                    chunk_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    graph_version_id TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    source_resource_id TEXT,
                    file_path TEXT,
                    symbol_fqn TEXT,
                    language TEXT,
                    chunk_type TEXT,
                    line_start INTEGER,
                    line_end INTEGER,
                    source_version TEXT,
                    evidence_id TEXT,
                    text TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS idx_vc_scope
                    ON vector_chunks (tenant_id, project_id, graph_version_id);
                """
            )
            try:
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS vector_chunks_fts USING fts5(
                        chunk_id UNINDEXED,
                        tenant_id UNINDEXED,
                        project_id UNINDEXED,
                        graph_version_id UNINDEXED,
                        file_path,
                        symbol_fqn,
                        text,
                        tokenize='unicode61'
                    )
                    """
                )
            except sqlite3.OperationalError:
                self._fts_enabled = False

    def ensure_fts_indexed(self, tenant_id: str, project_id: str, graph_version_id: str) -> int:
        """Lazily populate FTS5 rows for a snapshot if missing. Returns row count inserted."""
        if not self._fts_enabled:
            return 0
        scope = (tenant_id, project_id, graph_version_id)
        if scope in self._fts_ready_scopes:
            return 0
        with self._fts_lock:
            if scope in self._fts_ready_scopes:
                return 0
            with self._connect() as conn:
                vc_cnt = int(conn.execute(
                    "SELECT COUNT(*) FROM vector_chunks WHERE tenant_id=? AND project_id=? AND graph_version_id=?",
                    scope,
                ).fetchone()[0])
                if vc_cnt == 0:
                    return 0
                fts_cnt = int(conn.execute(
                    "SELECT COUNT(*) FROM vector_chunks_fts WHERE tenant_id=? AND project_id=? AND graph_version_id=?",
                    scope,
                ).fetchone()[0])
                if fts_cnt >= vc_cnt:
                    self._fts_ready_scopes.add(scope)
                    return 0
                conn.execute(
                    "DELETE FROM vector_chunks_fts WHERE tenant_id=? AND project_id=? AND graph_version_id=?",
                    scope,
                )
                conn.execute(
                    """
                    INSERT INTO vector_chunks_fts (
                        chunk_id, tenant_id, project_id, graph_version_id,
                        file_path, symbol_fqn, text
                    )
                    SELECT chunk_id, tenant_id, project_id, graph_version_id,
                           COALESCE(file_path, ''), COALESCE(symbol_fqn, ''), text
                    FROM vector_chunks
                    WHERE tenant_id=? AND project_id=? AND graph_version_id=?
                    """,
                    scope,
                )
                self._fts_ready_scopes.add(scope)
                return vc_cnt

    def _build_fts_match(self, terms: list[str]) -> str:
        safe: list[str] = []
        for t in terms:
            cleaned = re.sub(r'[^a-zA-Z0-9_]', ' ', t).strip()
            for piece in cleaned.split():
                if len(piece) >= 3:
                    safe.append(f'"{piece}"*')
        return " OR ".join(dict.fromkeys(safe))[:400]

    def upsert_chunk(self, chunk: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO vector_chunks (
                    chunk_id, tenant_id, project_id, graph_version_id,
                    source_type, source_resource_id, file_path, symbol_fqn,
                    language, chunk_type, line_start, line_end,
                    source_version, evidence_id, text, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chunk_id) DO UPDATE SET
                    text=excluded.text,
                    source_version=excluded.source_version,
                    evidence_id=excluded.evidence_id,
                    metadata_json=excluded.metadata_json
                """,
                (
                    chunk["chunk_id"],
                    chunk["tenant_id"],
                    chunk["project_id"],
                    chunk["graph_version_id"],
                    chunk["source_type"],
                    chunk.get("source_resource_id"),
                    chunk.get("file_path"),
                    chunk.get("symbol_fqn"),
                    chunk.get("language"),
                    chunk.get("chunk_type", "code"),
                    chunk.get("line_start"),
                    chunk.get("line_end"),
                    chunk.get("source_version"),
                    chunk.get("evidence_id"),
                    chunk["text"],
                    json.dumps(chunk.get("metadata", {})),
                ),
            )
            if self._fts_enabled:
                conn.execute("DELETE FROM vector_chunks_fts WHERE chunk_id=?", (chunk["chunk_id"],))
                conn.execute(
                    """
                    INSERT INTO vector_chunks_fts (
                        chunk_id, tenant_id, project_id, graph_version_id,
                        file_path, symbol_fqn, text
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        chunk["chunk_id"],
                        chunk["tenant_id"],
                        chunk["project_id"],
                        chunk["graph_version_id"],
                        chunk.get("file_path") or "",
                        chunk.get("symbol_fqn") or "",
                        chunk["text"],
                    ),
                )

    def hybrid_search(
        self,
        tenant_id: str,
        project_id: str,
        graph_version_id: str,
        query: str,
        source_types: Optional[list[str]] = None,
        limit: int = 20,
        dedupe_by_file: bool = False,
        prefer_impl: bool = True,
        include_tests: bool = True,
    ) -> list[dict[str, Any]]:
        sql = """
            SELECT * FROM vector_chunks
            WHERE tenant_id=? AND project_id=? AND graph_version_id=?
        """
        params: list[Any] = [tenant_id, project_id, graph_version_id]
        if source_types:
            placeholders = ",".join("?" for _ in source_types)
            sql += f" AND source_type IN ({placeholders})"
            params.extend(source_types)

        q_lower = query.strip().lower()
        q_tokens = _tokenize(query)
        q_counts = Counter(q_tokens)
        wants_tests = query_asks_for_tests(query)

        raw_words = list(dict.fromkeys([t for t in q_tokens if len(t) >= 3]))
        specific_terms = [t for t in raw_words if t not in _GENERIC_QUERY_TERMS]
        filter_terms = (specific_terms if specific_terms else raw_words)[:12]

        rows = []
        used_fts = False
        if self._fts_enabled and filter_terms:
            self.ensure_fts_indexed(tenant_id, project_id, graph_version_id)
            fts_match = self._build_fts_match(filter_terms)
            if fts_match:
                fts_sql = """
                    SELECT vc.*, bm25(vector_chunks_fts, 0.0, 0.0, 0.0, 0.0, 5.0, 4.0, 1.0) AS fts_rank
                    FROM vector_chunks_fts f
                    JOIN vector_chunks vc ON vc.chunk_id = f.chunk_id
                    WHERE f.tenant_id=? AND f.project_id=? AND f.graph_version_id=?
                      AND vector_chunks_fts MATCH ?
                """
                fts_params: list[Any] = [tenant_id, project_id, graph_version_id, fts_match]
                if source_types:
                    placeholders = ",".join("?" for _ in source_types)
                    fts_sql += f" AND vc.source_type IN ({placeholders})"
                    fts_params.extend(source_types)
                fts_sql += " ORDER BY fts_rank ASC LIMIT 3500"
                try:
                    with self._connect() as conn:
                        rows = conn.execute(fts_sql, fts_params).fetchall()
                    used_fts = True
                except sqlite3.OperationalError:
                    rows = []
                    used_fts = False

        if not used_fts:
            # Fallback LIKE pre-filter when FTS5 is unavailable or query has no indexable terms
            if filter_terms:
                or_clauses = []
                for term in filter_terms:
                    like = f"%{term}%"
                    or_clauses.append("(LOWER(file_path) LIKE ? OR LOWER(symbol_fqn) LIKE ? OR LOWER(text) LIKE ?)")
                    params.extend([like, like, like])
                sql += " AND (" + " OR ".join(or_clauses) + ")"
            with self._connect() as conn:
                rows = conn.execute(sql, params).fetchall()

        if not rows:
            return []

        if not include_tests:
            rows = [r for r in rows if not is_test_path(r["file_path"])]
            if not rows:
                return []

        docs_tokens = []
        df: Counter[str] = Counter()
        for r in rows:
            hay = " ".join(
                filter(
                    None,
                    [
                        r["file_path"],
                        r["symbol_fqn"],
                        r["text"],
                    ],
                )
            )
            t = _tokenize(hay)
            docs_tokens.append(t)
            for unique_tok in set(t):
                df[unique_tok] += 1

        n_docs = len(rows)
        scored: list[dict[str, Any]] = []
        specific_set = set(specific_terms)

        for r, d_tokens in zip(rows, docs_tokens):
            d_counts = Counter(d_tokens)
            # TF-IDF weighted overlap score
            dot = 0.0
            d_norm_sq = 0.0
            q_norm_sq = 0.0
            for tok, qf in q_counts.items():
                idf = math.log((n_docs + 1) / (df.get(tok, 0) + 1)) + 1.0
                qw = qf * idf
                q_norm_sq += qw * qw
                if tok in d_counts:
                    dw = d_counts[tok] * idf
                    dot += qw * dw
            for tok, df_val in d_counts.items():
                idf = math.log((n_docs + 1) / (df.get(tok, 0) + 1)) + 1.0
                dw = df_val * idf
                d_norm_sq += dw * dw

            cosine = dot / (math.sqrt(q_norm_sq) * math.sqrt(d_norm_sq)) if (q_norm_sq and d_norm_sq) else 0.0

            fp_l = (r["file_path"] or "").lower()
            sym_l = (r["symbol_fqn"] or "").lower()
            txt_l = r["text"].lower()

            # Domain-specific boost: reward exact phrase, file/symbol hits, and multi-term coverage
            domain_boost = 0.0
            matched_specific = 0
            for st in specific_set:
                in_fp = st in fp_l
                in_sym = st in sym_l
                in_txt = st in txt_l
                if in_fp or in_sym or in_txt:
                    matched_specific += 1
                    if in_sym:
                        domain_boost += 0.35
                    if in_fp:
                        domain_boost += 0.30
                    if in_txt:
                        domain_boost += 0.12

            if q_lower:
                if sym_l and q_lower in sym_l:
                    domain_boost += 0.55
                if fp_l and q_lower in fp_l:
                    domain_boost += 0.40
                if q_lower in txt_l:
                    domain_boost += 0.25

            # Coverage bonus for hitting multiple distinct specific domain terms
            if matched_specific >= 2:
                domain_boost += 0.20 * (matched_specific - 1)

            raw_score = cosine + domain_boost
            if specific_set and matched_specific == 0:
                # Only matched generic words (e.g. 'client'/'ticket') — sharply demote
                raw_score *= 0.25

            if raw_score <= 0.0 and q_lower:
                continue

            is_test = is_test_path(r["file_path"])
            if prefer_impl and is_test and not wants_tests:
                # Keep test files retrievable, but consistently rank implementation files first
                raw_score *= 0.82
            elif prefer_impl and not is_test and not wants_tests:
                raw_score *= 1.04

            # Preserve ordering granularity above 1.0 instead of clipping everything to 1.0
            score = round(raw_score, 4)

            scored.append(
                {
                    "chunk_id": r["chunk_id"],
                    "score": score,
                    "source_type": r["source_type"],
                    "source_resource_id": r["source_resource_id"],
                    "file_path": r["file_path"],
                    "symbol_fqn": r["symbol_fqn"],
                    "language": r["language"],
                    "chunk_type": r["chunk_type"],
                    "line_start": r["line_start"],
                    "line_end": r["line_end"],
                    "source_version": r["source_version"],
                    "evidence_id": r["evidence_id"],
                    "excerpt": r["text"][:600],
                    "is_test": is_test,
                    "metadata": json.loads(r["metadata_json"] or "{}"),
                }
            )

        scored.sort(key=lambda x: x["score"], reverse=True)
        capped = min(max(limit, 1), 200)
        if not dedupe_by_file:
            return scored[:capped]
        seen_files: set[tuple[str, str]] = set()
        unique_results: list[dict[str, Any]] = []
        for item in scored:
            fkey = (str(item.get("source_resource_id") or ""), str(item.get("file_path") or ""))
            if fkey in seen_files:
                continue
            seen_files.add(fkey)
            unique_results.append(item)
            if len(unique_results) >= capped:
                break
        return unique_results

    def copy_snapshot_chunks(
        self,
        tenant_id: str,
        project_id: str,
        from_snapshot_id: str,
        to_snapshot_id: str,
    ) -> None:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM vector_chunks WHERE tenant_id=? AND project_id=? AND graph_version_id=?",
                (tenant_id, project_id, from_snapshot_id),
            ).fetchall()
        for r in rows:
            self.upsert_chunk(
                {
                    "chunk_id": f"{r['chunk_id']}__{to_snapshot_id[:8]}",
                    "tenant_id": r["tenant_id"],
                    "project_id": r["project_id"],
                    "graph_version_id": to_snapshot_id,
                    "source_type": r["source_type"],
                    "source_resource_id": r["source_resource_id"],
                    "file_path": r["file_path"],
                    "symbol_fqn": r["symbol_fqn"],
                    "language": r["language"],
                    "chunk_type": r["chunk_type"],
                    "line_start": r["line_start"],
                    "line_end": r["line_end"],
                    "source_version": r["source_version"],
                    "evidence_id": r["evidence_id"],
                    "text": r["text"],
                    "metadata": json.loads(r["metadata_json"] or "{}"),
                }
            )

    def delete_snapshot(
        self, tenant_id: str, project_id: str, graph_version_id: str
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM vector_chunks WHERE tenant_id=? AND project_id=? AND graph_version_id=?",
                (tenant_id, project_id, graph_version_id),
            )
            if self._fts_enabled:
                conn.execute(
                    "DELETE FROM vector_chunks_fts WHERE tenant_id=? AND project_id=? AND graph_version_id=?",
                    (tenant_id, project_id, graph_version_id),
                )
                self._fts_ready_scopes.discard((tenant_id, project_id, graph_version_id))

    def delete_by_source(
        self, tenant_id: str, project_id: str, source_resource_id: str
    ) -> None:
        with self._connect() as conn:
            if self._fts_enabled:
                conn.execute(
                    """
                    DELETE FROM vector_chunks_fts
                    WHERE chunk_id IN (
                        SELECT chunk_id FROM vector_chunks
                        WHERE tenant_id=? AND project_id=? AND source_resource_id=?
                    )
                    """,
                    (tenant_id, project_id, source_resource_id),
                )
            conn.execute(
                "DELETE FROM vector_chunks WHERE tenant_id=? AND project_id=? AND source_resource_id=?",
                (tenant_id, project_id, source_resource_id),
            )
