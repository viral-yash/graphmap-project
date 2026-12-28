"""Automated retrieval evaluation benchmark runner (P2).

Evaluates recall, precision, token footprint (bytes // 4), and latency for
ECIP's retrieval layer against disk regex ground truth across multiple tasks.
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

from app.services.retrieval_service import search_enterprise_context  # noqa: E402

SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "dist", "build", "target", ".pytest_cache"}
EXTS = {".py", ".ts", ".tsx", ".js", ".jsx", ".java", ".yml", ".yaml", ".json", ".md", ".sql", ".txt"}

TASKS = [
    {
        "name": "SDP / ManageEngine -> Jira",
        "query": "sdp_client manageengine servicedesk",
        "gt_regex": r"sdp_client|manage.?engine|servicedesk|webhook_sdp|webhook_remediation_sdp|remediation_ticket",
    },
    {
        "name": "Tag Recommendation",
        "query": "tag recommendation",
        "gt_regex": r"tag.?recommend",
    },
    {
        "name": "Cost Forecast",
        "query": "cost forecast",
        "gt_regex": r"cost.?forecast",
    },
]


def _scan_gt(repo_root: Path, pattern: str) -> tuple[set[str], int]:
    rx = re.compile(pattern, re.IGNORECASE)
    files: set[str] = set()
    total_bytes = 0
    for dp, dns, fns in os.walk(repo_root):
        dns[:] = [d for d in dns if d not in SKIP_DIRS]
        for fn in fns:
            p = Path(dp) / fn
            if p.suffix.lower() not in EXTS:
                continue
            rel = "/".join(p.relative_to(repo_root).parts[1:])
            try:
                txt = p.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            if rx.search(rel) or rx.search(txt):
                files.add(rel)
                total_bytes += len(txt.encode("utf-8"))
    return files, total_bytes


def main() -> None:
    corpus = ROOT / "Eagle-lens"
    tenant_id = os.getenv("ECIP_EVAL_TENANT", "org_acme_demo")
    project_id = os.getenv("ECIP_EVAL_PROJECT", "proj_3c1fa5e98ef3")
    if not corpus.exists():
        print("Eagle-lens directory not found; skipping eval.")
        return

    print(f"{'Task':32s} {'Recall':>9s} {'Prec':>8s} {'Tok':>8s} {'SaveVsGT':>9s} {'Time':>7s}")
    print("-" * 80)
    for task in TASKS:
        gt_files, gt_bytes = _scan_gt(corpus, task["gt_regex"])
        t0 = time.perf_counter()
        res = search_enterprise_context(
            tenant_id=tenant_id,
            project_id=project_id,
            query=task["query"],
            limit=120,
            dedupe_by_file=True,
            compact=True,
            expand_query=True,
            prefer_impl=True,
        )
        dt = time.perf_counter() - t0
        raw = json.dumps(res, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        mcp_files = {c["file"] for c in res.get("chunks", []) if c.get("file")}
        tp = mcp_files & gt_files
        recall = (len(tp) / len(gt_files) * 100) if gt_files else 0.0
        prec = (len(tp) / len(mcp_files) * 100) if mcp_files else 0.0
        savings = (1 - len(raw) / gt_bytes) * 100 if gt_bytes else 0.0
        print(f"{task['name']:32s} {recall:8.1f}% {prec:7.1f}% {len(raw)//4:8d} {savings:8.2f}% {dt:6.2f}s")


if __name__ == "__main__":
    main()
