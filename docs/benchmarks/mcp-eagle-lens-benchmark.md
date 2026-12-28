# ECIP MCP Benchmark — `Eagle-Lens` (ManageEngine / SDP → Jira)

**Date:** 2026-12-22  
**Project:** `Eagle-Lens` (`proj_3c1fa5e98ef3`)  
**Snapshot:** `snap_b6209713ee9e` (`3,236` supported files, `21,532` entities, `22,497` relationships, `25,487` chunks)  
**Ground-Truth Query Regex:** `sdp_client|manage.?engine|servicedesk|webhook_sdp|webhook_remediation_sdp|remediation_ticket`  
**Token Estimate:** `1 token ≈ 4 bytes`

---

## Corpus Baseline

| Scope | Files | Size (bytes) | Approx. Tokens |
| :--- | :---: | :---: | :---: |
| Full `Eagle-lens` repository | 3,236 | 20,874,141 | ~5,218,535 |
| Ground-truth matching SDP / ticket files | 122 | 1,625,980 | ~406,495 |

---

## Before vs. After Optimization

| Metric | Before (3 calls, `limit=15`, no dedupe, full excerpts) | After (1 call, `limit=120`, `dedupe_by_file=True`, `compact=True`) | Change |
| :--- | :---: | :---: | :---: |
| **`analyze_change_impact('sdp_client')`** | `INSUFFICIENT_EVIDENCE` (0 impacts) | `OK` (473 impacts) | Fixed |
| **Grounding (files verified on disk)** | `28 / 28` (`100.0%`) | `120 / 120` (`100.0%`) | Zero hallucinations |
| **Precision (strict regex match)** | `19 / 28` (`67.9%`) | `73 / 120` (`60.8%`) | Adjacent UI/ticket files included |
| **Recall (vs. 122 ground-truth files)** | `19 / 122` (`15.6%`) | `73 / 122` (`59.8%`) | **+44.2 pp (3.8× higher)** |
| **MCP response size** | `86,830` bytes (~21,707 tokens) | `33,051` bytes (~8,262 tokens) | **-62% tokens** |
| **Token savings vs. full repo** | `99.58%` (~5.20M saved) | `99.84%` (~5.21M saved) | Improved |
| **Token savings vs. matching files** | `94.66%` (~384.8K saved) | `97.97%` (~398.2K saved) | Improved |
| `eagle-lens-backend/stacks/ops_stack.py` | Missed | Found | Fixed |
| `eagle-lens-backend/eaglelens-api-v1.0.yml` | Missed | Found | Fixed |
| `remediation_tickets_post_services.py` | Missed | Found | Fixed |

---

## Upgrades Applied
1. **`dedupe_by_file=True`** in [repository.py](file:///c:/Users/viral.maru/Desktop/project/backend/libs/adapters/vector/repository.py) (returns highest-scoring chunk per unique file, cap raised to `200`).
2. **`compact=True`** mode in [retrieval_service.py](file:///c:/Users/viral.maru/Desktop/project/backend/intelligence-api/app/services/retrieval_service.py) & [server.py](file:///c:/Users/viral.maru/Desktop/project/backend/intelligence-api/app/mcp/server.py) (omits redundant raw excerpts for high-recall discovery calls).
3. **Full-graph + filename-stem resolution** in `analyze_change_impact` (entity lookup cap raised from `500` → `50,000`).

---

## Next Improvements to Track
- Tighten `analyze_change_impact` symbol matching to whole-word boundaries (prevents `sdp_client` from also matching `_client` / `client` functions).
- Add cross-file `IMPORTS` / `CALLS` edges for Java, JavaScript, and TypeScript.
- Add dense vector embeddings (Qdrant) for semantic recall alongside lexical/TF-IDF matching.
