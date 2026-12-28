"""Vector/Hybrid Search Repository interface + local SQLite/BM25-style implementation.

Mirrors the Qdrant payload design and mandatory tenant/project/snapshot filter
rules in TADD Section 9.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
from abc import ABC, abstractmethod
from collections import Counter
from pathlib import Path
from typing import Any, Optional


_TOKEN_RE = re.compile(r"[a-zA-Z0-9_./:-]+")
_TEST_QUERY_TERMS = frozenset({
    "test", "tests", "testing", "pytest", "unittest", "junit", "jest", "vitest",
    "spec", "specs", "mock", "mocks", "mocking", "fixture", "fixtures", "assert",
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
        return conn

    def _init_schema(self) -> None:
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

        # Fast SQL candidate pre-filter avoids tokenizing 25K+ unrelated chunks in Python
        filter_terms = list(dict.fromkeys([t for t in q_tokens if len(t) >= 3]))[:12]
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

            # Exact identifier / substring boost
            exact_boost = 0.0
            if q_lower:
                if r["symbol_fqn"] and q_lower in r["symbol_fqn"].lower():
                    exact_boost += 0.55
                if r["file_path"] and q_lower in r["file_path"].lower():
                    exact_boost += 0.35
                if q_lower in r["text"].lower():
                    exact_boost += 0.25

            raw_score = min(cosine + exact_boost, 1.0)
            if raw_score <= 0.0 and q_lower:
                continue

            is_test = is_test_path(r["file_path"])
            if prefer_impl and is_test and not wants_tests:
                # Keep test files retrievable, but consistently rank implementation files first
                raw_score *= 0.72
            elif prefer_impl and not is_test and not wants_tests:
                raw_score = min(raw_score * 1.05, 1.0)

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

    def delete_by_source(
        self, tenant_id: str, project_id: str, source_resource_id: str
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM vector_chunks WHERE tenant_id=? AND project_id=? AND source_resource_id=?",
                (tenant_id, project_id, source_resource_id),
            )
