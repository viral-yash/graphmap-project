"""Unit tests for P0/P1 MCP safety guards, pagination, token counting, and scoped cache."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "backend" / "intelligence-api"))

from app.services.mcp_guards import (  # noqa: E402
    QueryComplexityError,
    RetrievalCache,
    compact_json,
    count_tokens,
    decode_cursor,
    encode_cursor,
    enforce_response_budget,
    estimate_payload_metrics,
    paginate_list,
    resolve_offset,
    validate_query_complexity,
)


def test_enforce_response_budget_preserves_small_payload() -> None:
    small = {"status": "OK", "chunks": [{"file": "a.py", "score": 1.0}]}
    out = enforce_response_budget(small, max_bytes=4096, max_tokens=2000)
    assert out == small
    assert "response_capped" not in out


def test_enforce_response_budget_caps_oversized_compact_false_payload() -> None:
    # Simulate an analyze_change_impact(compact=False) 783 KB style response
    huge = {
        "status": "OK",
        "summary": "Large impact set",
        "impacts": [{"entity_id": f"e_{i}", "reason": "x" * 300} for i in range(600)],
        "evidence": {f"ev_{i}": {"excerpt": "y" * 500} for i in range(600)},
    }
    raw_before = len(compact_json(huge).encode("utf-8"))
    assert raw_before > 400_000

    capped = enforce_response_budget(huge, max_bytes=32_768, max_tokens=16_000)
    raw_after = len(compact_json(capped).encode("utf-8"))
    assert raw_after <= 32_768
    assert capped["truncated"] is True
    assert capped["response_capped"] is True
    assert capped["original_bytes"] == raw_before


def test_enforce_response_budget_caps_giant_string_field() -> None:
    giant = {"status": "OK", "summary": "A" * 100_000}
    capped = enforce_response_budget(giant, max_bytes=2048, max_tokens=1000)
    assert len(compact_json(capped).encode("utf-8")) <= 2048
    assert capped["truncated"] is True
    assert capped["response_capped"] is True


def test_query_complexity_validation_and_clamping() -> None:
    ok = validate_query_complexity("sdp_client create_request", max_depth=99, limit=500, offset=-3)
    assert ok["max_depth"] == 5
    assert ok["limit"] == 100
    assert ok["offset"] == 0

    with pytest.raises(QueryComplexityError):
        validate_query_complexity("a" * 501)

    with pytest.raises(QueryComplexityError):
        validate_query_complexity(" ".join(f"term{i}" for i in range(25)))

    with pytest.raises(QueryComplexityError):
        validate_query_complexity("foo " + "z" * 40)


def test_pagination_cursor_roundtrip() -> None:
    items = list(range(10))
    page1, meta1 = paginate_list(items, offset=0, limit=4)
    assert page1 == [0, 1, 2, 3]
    assert meta1["has_more"] is True
    assert meta1["next_offset"] == 4
    assert decode_cursor(meta1["next_cursor"]) == 4

    page2, meta2 = paginate_list(items, offset=resolve_offset(None, meta1["next_cursor"]), limit=4)
    assert page2 == [4, 5, 6, 7]
    assert meta2["has_more"] is True

    page3, meta3 = paginate_list(items, offset=resolve_offset(None, meta2["next_cursor"]), limit=4)
    assert page3 == [8, 9]
    assert meta3["has_more"] is False
    assert "next_cursor" not in meta3
    assert decode_cursor("not-valid-cursor!!!") == 0
    assert encode_cursor(12)


def test_count_tokens_reports_method_honestly() -> None:
    toks, method = count_tokens({"file": "sdp_client.py", "line": 42})
    assert toks > 0
    assert method.startswith("tiktoken:") or method == "approx:bytes_per_4"
    metrics = estimate_payload_metrics("hello world")
    assert metrics["bytes"] == 11
    assert metrics["tokens"] >= 1
    assert metrics["token_method"] == method


def test_retrieval_cache_tenant_and_snapshot_isolation() -> None:
    cache = RetrievalCache(max_entries=2, ttl_seconds=10.0)
    args = {"query": "sdp_client"}
    cache.set("tenant_a", "proj_1", "snap_1", "search_enterprise_context", args, {"v": "a1"})

    hit, val = cache.get("tenant_a", "proj_1", "snap_1", "search_enterprise_context", args)
    assert hit is True and val == {"v": "a1"}

    # Different tenant, project, or snapshot MUST miss
    assert cache.get("tenant_b", "proj_1", "snap_1", "search_enterprise_context", args) == (False, None)
    assert cache.get("tenant_a", "proj_2", "snap_1", "search_enterprise_context", args) == (False, None)
    assert cache.get("tenant_a", "proj_1", "snap_2", "search_enterprise_context", args) == (False, None)

    # LRU eviction with max_entries=2
    cache.set("tenant_a", "proj_1", "snap_1", "tool_2", args, {"v": "2"})
    cache.set("tenant_a", "proj_1", "snap_1", "tool_3", args, {"v": "3"})
    assert cache.get("tenant_a", "proj_1", "snap_1", "search_enterprise_context", args) == (False, None)
    assert cache.stats()["size"] == 2


def test_retrieval_cache_ttl_expiry() -> None:
    cache = RetrievalCache(max_entries=8, ttl_seconds=0.05)
    cache.set("t", "p", "s", "tool", {"q": "x"}, {"ok": True})
    assert cache.get("t", "p", "s", "tool", {"q": "x"})[0] is True
    time.sleep(0.08)
    assert cache.get("t", "p", "s", "tool", {"q": "x"}) == (False, None)


def test_count_tokens_uses_tiktoken_when_installed() -> None:
    toks, method = count_tokens("def create_manage_engine_ticket(payload: dict) -> str: return 'ok'")
    assert method == "tiktoken:cl100k_base"
    assert toks > 0


def test_traverse_dependencies_honors_expired_deadline(tmp_path: Path) -> None:
    from libs.adapters.graph.repository import LocalGraphRepository

    repo = LocalGraphRepository(tmp_path / "g.db")
    for eid in ("n1", "n2"):
        repo.upsert_entity({
            "versioned_entity_key": f"t:p:s:{eid}",
            "tenant_id": "t",
            "project_id": "p",
            "graph_version_id": "s",
            "entity_id": eid,
            "canonical_key": eid,
            "entity_type": "Function",
            "display_name": eid,
            "source_system": "git",
            "created_at": "2026-01-01T00:00:00Z",
        })
    repo.upsert_relationship({
        "relationship_id": "r1",
        "tenant_id": "t",
        "project_id": "p",
        "graph_version_id": "s",
        "source_entity_id": "n1",
        "target_entity_id": "n2",
        "relationship_type": "CALLS",
        "verification_status": "INFERRED",
    })
    res = repo.traverse_dependencies("t", "p", "s", "n1", max_depth=3, deadline=time.monotonic() - 1.0)
    assert res["timed_out"] is True
    assert res["truncated"] is True
    assert res["paths"] == []
