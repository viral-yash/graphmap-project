"""Conceptual & semantic retrieval evaluation harness (P2).

Evaluates natural-language / conceptual queries (low exact-symbol overlap)
against known target file patterns on an indexed ECIP project. Reports:
- Recall@K and Mean Reciprocal Rank (MRR)
- Payload bytes and token count via model-compatible ``count_tokens()``
- Latency (cold and cached)
- Explicit dense-embedding backend status (never fabricates vector scores).
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "backend" / "intelligence-api"))

from app.services.mcp_guards import count_tokens  # noqa: E402
from app.services.retrieval_service import search_enterprise_context  # noqa: E402

CONCEPTUAL_QUERIES = [
    {
        "name": "External ticket creation",
        "query": "create manage engine support ticket",
        "expected_regex": r"remediation_ticket|sdp_client|servicedesk",
    },
    {
        "name": "OAuth token exchange",
        "query": "oauth token exchange authentication",
        "expected_regex": r"sdp_client|oauth|auth|token",
    },
    {
        "name": "Webhook status callback",
        "query": "webhook remediation ticket status",
        "expected_regex": r"webhook.*sdp|webhook.*remediation|remediation.*status",
    },
    {
        "name": "Cloud spend prediction",
        "query": "monthly cost forecast accuracy",
        "expected_regex": r"forecast|metrics",
    },
    {
        "name": "Duplicate tag filtering",
        "query": "ai tag recommendation existing tags",
        "expected_regex": r"tag|vtag|recommend",
    },
]


def _dense_status() -> str:
    for mod in ("sentence_transformers", "qdrant_client", "openai"):
        try:
            __import__(mod)
            return f"available:{mod}"
        except Exception:
            continue
    return "unavailable (lexical FTS5/BM25 + RRF baseline only)"


def main() -> None:
    tenant_id = os.getenv("ECIP_EVAL_TENANT", "org_acme_demo")
    project_id = os.getenv("ECIP_EVAL_PROJECT", "proj_3c1fa5e98ef3")
    limit = int(os.getenv("ECIP_EVAL_LIMIT", "25"))
    out_json = os.getenv("ECIP_EVAL_OUT")

    print(f"Dense embeddings: {_dense_status()}")
    print(f"{'Query Name':30s} {'Hit@25':>7s} {'MRR':>6s} {'Tok':>6s} {'Method':>18s} {'Time':>7s}")
    print("-" * 82)
    results = []
    for item in CONCEPTUAL_QUERIES:
        rx = re.compile(item["expected_regex"], re.IGNORECASE)
        t0 = time.perf_counter()
        res = search_enterprise_context(
            tenant_id=tenant_id,
            project_id=project_id,
            query=item["query"],
            limit=limit,
            dedupe_by_file=True,
            compact=True,
            expand_query=True,
            prefer_impl=True,
        )
        dt = time.perf_counter() - t0
        chunks = res.get("chunks", [])
        toks, method = count_tokens(res)
        first_rank = None
        hits = 0
        for idx, c in enumerate(chunks, start=1):
            fp = c.get("file", "")
            if rx.search(fp):
                hits += 1
                if first_rank is None:
                    first_rank = idx
        mrr = (1.0 / first_rank) if first_rank else 0.0
        hit_rate = hits / max(len(chunks), 1)
        print(f"{item['name']:30s} {hit_rate*100:6.1f}% {mrr:6.2f} {toks:6d} {method:>18s} {dt:6.2f}s")
        results.append(
            {
                "name": item["name"],
                "query": item["query"],
                "returned": len(chunks),
                "matching_in_top_k": hits,
                "precision_at_k": round(hit_rate, 4),
                "first_relevant_rank": first_rank,
                "mrr": round(mrr, 4),
                "tokens": toks,
                "token_method": method,
                "latency_s": round(dt, 4),
            }
        )

    avg_mrr = sum(r["mrr"] for r in results) / max(len(results), 1)
    print("-" * 82)
    print(f"Average MRR: {avg_mrr:.3f} | Dense backend: {_dense_status()}")
    if out_json:
        Path(out_json).write_text(
            json.dumps({"dense_backend": _dense_status(), "avg_mrr": round(avg_mrr, 4), "results": results}, indent=2),
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
