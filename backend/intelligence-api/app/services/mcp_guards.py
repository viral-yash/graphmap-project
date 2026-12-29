"""MCP safety guards, pagination, model-compatible token counting, and scoped caching.

Provides:
- Model-compatible token counting via ``tiktoken`` when installed, with explicit
  ``approx:bytes_per_4`` fallback (never mislabels approximations as exact counts).
- Hard response-size & token ceilings across every MCP tool (including compact=False).
- Query complexity validation (length, unique terms, depth, page size clamping).
- Opaque cursor / offset pagination helpers for progressive retrieval.
- Tenant-, project-, and snapshot-scoped LRU+TTL retrieval cache.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
from collections import OrderedDict
from typing import Any, Optional

from app.core.config import (
    MCP_CACHE_MAX_ENTRIES,
    MCP_CACHE_TTL_SECONDS,
    MCP_MAX_DEPTH,
    MCP_MAX_PAGE_SIZE,
    MCP_MAX_QUERY_CHARS,
    MCP_MAX_QUERY_TERMS,
    MCP_MAX_RESPONSE_BYTES,
    MCP_MAX_RESPONSE_TOKENS,
    MCP_TOKEN_ENCODING,
)

# Ordered list of trimmable collection keys when enforcing hard response ceilings.
_DEFAULT_TRIM_KEYS: tuple[str, ...] = (
    "evidence",
    "paths",
    "indirect_callers",
    "edges",
    "nodes",
    "links",
    "flows",
    "callers",
    "direct_callers",
    "impacts",
    "tests_to_review",
    "test_chunks",
    "tests",
    "related_files",
    "impl_chunks",
    "chunks",
    "symbols",
    "deps",
    "files",
    "entities",
    "repos",
    "terms",
)

_TOKENIZER_CACHE: dict[str, Any] = {}
_TOKENIZER_LOCK = threading.Lock()
_REPEATED_CHAR_RE = re.compile(r"(.)\1{24,}")


def compact_json(data: Any) -> str:
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False)


def _get_tiktoken_encoding(encoding_name: str) -> Any:
    with _TOKENIZER_LOCK:
        if encoding_name in _TOKENIZER_CACHE:
            return _TOKENIZER_CACHE[encoding_name]
        try:
            import tiktoken  # type: ignore

            enc = tiktoken.get_encoding(encoding_name)
        except Exception:
            enc = None
        _TOKENIZER_CACHE[encoding_name] = enc
        return enc


def count_tokens(data: Any, encoding_name: str = MCP_TOKEN_ENCODING) -> tuple[int, str]:
    """Count tokens using tiktoken if available, else return UTF-8 bytes // 4 fallback.

    Returns ``(token_count, method_label)``.
    """
    text = data if isinstance(data, str) else compact_json(data)
    enc = _get_tiktoken_encoding(encoding_name)
    if enc is not None:
        return len(enc.encode(text, disallowed_special=())), f"tiktoken:{encoding_name}"
    return len(text.encode("utf-8")) // 4, "approx:bytes_per_4"


def estimate_payload_metrics(data: Any, encoding_name: str = MCP_TOKEN_ENCODING) -> dict[str, Any]:
    """Return exact UTF-8 byte count plus token count and method label."""
    text = data if isinstance(data, str) else compact_json(data)
    raw_bytes = len(text.encode("utf-8"))
    toks, method = count_tokens(text, encoding_name)
    return {"bytes": raw_bytes, "tokens": toks, "token_method": method}


class QueryComplexityError(ValueError):
    """Raised when a retrieval query exceeds configured safety limits."""

    def __init__(self, message: str, *, code: str = "QUERY_TOO_COMPLEX"):
        super().__init__(message)
        self.code = code
        self.message = message


def validate_query_complexity(
    query: str,
    *,
    max_chars: int = MCP_MAX_QUERY_CHARS,
    max_terms: int = MCP_MAX_QUERY_TERMS,
    max_depth: Optional[int] = None,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
) -> dict[str, Any]:
    """Validate query bounds and clamp numeric knobs to safe ceilings."""
    q = (query or "").strip()
    if len(q) > max_chars:
        raise QueryComplexityError(
            f"Query length {len(q)} exceeds maximum {max_chars} characters. "
            "Shorten the query to key symbols or identifiers."
        )
    if _REPEATED_CHAR_RE.search(q):
        raise QueryComplexityError(
            "Query contains excessive repeated characters and was rejected."
        )
    unique_terms = list(dict.fromkeys(t.lower() for t in re.findall(r"[A-Za-z0-9_]+", q) if len(t) >= 2))
    if len(unique_terms) > max_terms:
        raise QueryComplexityError(
            f"Query contains {len(unique_terms)} distinct terms (max {max_terms}). "
            "Use focused symbol/domain terms or paginate with offset/cursor."
        )
    clamped_depth = min(max(int(max_depth), 1), MCP_MAX_DEPTH) if max_depth is not None else None
    clamped_limit = min(max(int(limit), 1), MCP_MAX_PAGE_SIZE) if limit is not None else None
    clamped_offset = max(int(offset), 0) if offset is not None else 0
    return {
        "query": q,
        "term_count": len(unique_terms),
        "max_depth": clamped_depth,
        "limit": clamped_limit,
        "offset": clamped_offset,
    }


def encode_cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(f"o:{max(0, int(offset))}".encode("ascii")).decode("ascii").rstrip("=")


def decode_cursor(cursor: Optional[str]) -> int:
    if not cursor:
        return 0
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("ascii")
        if decoded.startswith("o:"):
            return max(0, int(decoded[2:]))
    except Exception:
        return 0
    return 0


def resolve_offset(offset: Optional[int] = None, cursor: Optional[str] = None) -> int:
    if offset is not None and int(offset) > 0:
        return max(0, int(offset))
    return decode_cursor(cursor)


def paginate_list(
    items: list[Any],
    *,
    offset: int = 0,
    limit: int = 25,
) -> tuple[list[Any], dict[str, Any]]:
    """Slice ``items`` and return standardized pagination metadata."""
    total = len(items)
    safe_offset = max(0, int(offset))
    safe_limit = min(max(1, int(limit)), MCP_MAX_PAGE_SIZE)
    page_items = items[safe_offset : safe_offset + safe_limit]
    has_more = (safe_offset + len(page_items)) < total
    meta: dict[str, Any] = {
        "offset": safe_offset,
        "limit": safe_limit,
        "returned": len(page_items),
        "total": total,
        "has_more": has_more,
    }
    if has_more:
        next_off = safe_offset + len(page_items)
        meta["next_offset"] = next_off
        meta["next_cursor"] = encode_cursor(next_off)
    return page_items, meta


def enforce_response_budget(
    data: Any,
    *,
    max_bytes: int = MCP_MAX_RESPONSE_BYTES,
    max_tokens: int = MCP_MAX_RESPONSE_TOKENS,
    trim_keys: tuple[str, ...] = _DEFAULT_TRIM_KEYS,
) -> Any:
    """Enforce a hard byte & token ceiling on any MCP tool payload.

    Preserves small payloads verbatim (no unnecessary metadata overhead).
    Trims largest collections first, then oversized dicts/strings if needed.
    """
    if not isinstance(data, dict):
        return data

    eff_bytes = max(int(max_bytes), 512)
    eff_tokens = max(int(max_tokens), 128)

    def _size(obj: Any) -> tuple[int, int]:
        raw = compact_json(obj)
        rb = len(raw.encode("utf-8"))
        # Fast lower bound avoids tokenizer call on tiny payloads
        if rb <= eff_bytes and (rb // 3) <= eff_tokens:
            return rb, rb // 4
        toks, _ = count_tokens(raw)
        return rb, toks

    orig_bytes, orig_tokens = _size(data)
    if orig_bytes <= eff_bytes and orig_tokens <= eff_tokens:
        return data

    payload = json.loads(compact_json(data))
    trimmed = False

    # Pass 1: iteratively trim largest list/dict collection
    while True:
        cur_bytes, cur_tokens = _size(payload)
        if cur_bytes <= eff_bytes and cur_tokens <= eff_tokens:
            break
        candidates = [
            k
            for k in trim_keys
            if (isinstance(payload.get(k), list) and len(payload[k]) > 0)
            or (isinstance(payload.get(k), dict) and len(payload[k]) > 0)
        ]
        if not candidates:
            break
        # Pick the candidate contributing the most serialized bytes
        longest = max(candidates, key=lambda k: len(compact_json(payload[k]).encode("utf-8")))
        val = payload[longest]
        if isinstance(val, list):
            cut = max(1, len(val) // 3) if len(val) > 6 else 1
            del val[-cut:]
        else:
            keys_list = list(val.keys())
            cut = max(1, len(keys_list) // 3) if len(keys_list) > 6 else 1
            for dk in keys_list[-cut:]:
                del val[dk]
        trimmed = True

    # Pass 2: trim any remaining large string fields (e.g., raw excerpt / summary)
    cur_bytes, cur_tokens = _size(payload)
    if cur_bytes > eff_bytes or cur_tokens > eff_tokens:
        for k in list(payload.keys()):
            if isinstance(payload[k], str) and len(payload[k]) > 400:
                payload[k] = payload[k][:400] + "...[truncated]"
                trimmed = True
        cur_bytes, cur_tokens = _size(payload)
        if cur_bytes > eff_bytes or cur_tokens > eff_tokens:
            # Final safety guarantee: never exceed hard ceiling
            payload = {
                "status": payload.get("status", "OK"),
                "truncated": True,
                "response_capped": True,
                "original_bytes": orig_bytes,
                "max_bytes": eff_bytes,
                "cap_reason": "Response exceeded hard MCP size limit even after trimming collections.",
                "pagination_hint": "Use compact=true, narrower path_prefix, smaller limit, or offset/cursor pagination.",
            }
            return payload

    if trimmed:
        payload["truncated"] = True
        payload["response_capped"] = True
        payload["original_bytes"] = orig_bytes
        payload["max_bytes"] = eff_bytes
        payload["cap_reason"] = (
            f"Response trimmed from {orig_bytes} bytes to stay within MCP hard limit ({eff_bytes} bytes / {eff_tokens} tokens)."
        )
        payload["pagination_hint"] = "Use compact=true, path_prefix, smaller limit, or offset/cursor pagination."
    return payload


class RetrievalCache:
    """Thread-safe LRU + TTL cache strictly scoped by (tenant_id, project_id, snapshot_id)."""

    def __init__(
        self,
        max_entries: int = MCP_CACHE_MAX_ENTRIES,
        ttl_seconds: float = MCP_CACHE_TTL_SECONDS,
    ):
        self.max_entries = max(1, int(max_entries))
        self.ttl_seconds = max(0.0, float(ttl_seconds))
        self._lock = threading.Lock()
        self._store: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._hits = 0
        self._misses = 0

    def _make_key(
        self,
        tenant_id: str,
        project_id: str,
        snapshot_id: str,
        tool_name: str,
        args: dict[str, Any],
    ) -> str:
        raw = compact_json(
            {
                "t": tenant_id,
                "p": project_id,
                "s": snapshot_id,
                "tool": tool_name,
                "args": args,
            }
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get(
        self,
        tenant_id: str,
        project_id: str,
        snapshot_id: str,
        tool_name: str,
        args: dict[str, Any],
    ) -> tuple[bool, Any]:
        if self.ttl_seconds <= 0 or not snapshot_id:
            return False, None
        key = self._make_key(tenant_id, project_id, snapshot_id, tool_name, args)
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                self._misses += 1
                return False, None
            expires_at, val = entry
            if now >= expires_at:
                del self._store[key]
                self._misses += 1
                return False, None
            self._store.move_to_end(key)
            self._hits += 1
            return True, val

    def set(
        self,
        tenant_id: str,
        project_id: str,
        snapshot_id: str,
        tool_name: str,
        args: dict[str, Any],
        value: Any,
    ) -> None:
        if self.ttl_seconds <= 0 or not snapshot_id:
            return
        key = self._make_key(tenant_id, project_id, snapshot_id, tool_name, args)
        expires_at = time.monotonic() + self.ttl_seconds
        with self._lock:
            self._store[key] = (expires_at, value)
            self._store.move_to_end(key)
            while len(self._store) > self.max_entries:
                self._store.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()
            self._hits = 0
            self._misses = 0

    def stats(self) -> dict[str, Any]:
        with self._lock:
            total = self._hits + self._misses
            return {
                "size": len(self._store),
                "max_entries": self.max_entries,
                "ttl_seconds": self.ttl_seconds,
                "hits": self._hits,
                "misses": self._misses,
                "hit_rate": round(self._hits / total, 4) if total else 0.0,
            }


mcp_retrieval_cache = RetrievalCache()
