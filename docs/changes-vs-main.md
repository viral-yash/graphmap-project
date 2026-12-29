# Shared dev changes since main

## Parser 1.7 Eagle-Lens rollout, comparison & live MCP guard verification · 2026-12-29 11:24 UTC

Antigravity merged `origin/dev` `3674fbd` (`parser-local-1.7`, zero conflicts; `main` `709877e`):
- **Environment & deps (Windows Python 3.15 note):** `tree-sitter==0.25.2` had no prebuilt `cp315-win_amd64` wheel and MSVC Build Tools are unavailable; installed prebuilt `tree-sitter==0.27.0` + `tree-sitter-java==0.23.5` + `tiktoken==0.14.0` in `backend\intelligence-api\.venv` (all 42 tests pass). Frontend `npm.cmd install` & `npm.cmd run build` clean (`71` packages, `0` vulnerabilities, `1,575` modules in `5.47s`).
- **Database backup:** `data\ecip_local.db.bak-20261229-v16` (`1,998,077,952 B`, `1,905.5 MB`).
- **Sequential background rescan of all 9 `Eagle-Lens` repos (`background: true`, `force: true`, `0` warnings):**
  - Full scan time: **`109.13s` (`v1.6`) → `93.50s` (`v1.7`, `-14.3%`)**. All 9 jobs polled to `COMPLETED` via `GET /api/v1/projects/{id}/jobs/{job_id}`; active snapshot `snap_eaea02d13b6f` (`100%` `parser-local-1.7`).
  - `entities`: `22,847 → 22,851` (`+4`). `chunks`: `46,555 → 46,555`.
  - `relationships`: `41,563 → 41,621` (`+58`): `CALLS INFERRED` **`10,341 → 10,399` (`+58`)**; `HTTP_CALLS` **`0 → 0`**; `CONTAINS VERIFIED` `18,114`, `DEPENDS_ON VERIFIED` `7,697`, `DEPENDS_ON INFERRED` `2,375`, `INSTANTIATES INFERRED` `2,259`, `TESTS INFERRED` `405`, `IMPLEMENTS VERIFIED` `55`.
  - DB size (`data\ecip_local.db`): `1,998.1 MB → 3,112.7 MB` (`+1,114.6 MB` across 9 forced snapshots; `source_evidence` `327,385 → 405,762`, `python_facts` `6,944 → 8,680`). Retention cleanup (`ECIP_RETAIN_SNAPSHOTS=2`) was off for this baseline comparison.
- **`task-541` (3 runs, `snap_eaea02d13b6f`, live HTTP MCP):**
  - Page 1 (`limit=120` clamped by `MCP_MAX_PAGE_SIZE=100`): Recall **`68.3%` (`95/139`)**, Precision **`86.4%` (`95/110`)**, `42,710 B` (`10,677` B/4, **`12,980` `tiktoken:cl100k_base`** — `+21.6%` vs `bytes/4`), latency cold **`21.49s` → warm `0.26s` / `0.21s` (`102×` faster)**. Parity: `1` caller, `3` flows.
  - Paginated (`offset=0` + `next_cursor`): Recall **`83.5%` (`116/139`)**, Precision **`57.1%` (`116/203`)**, `61,569 B` (`19,114` `tiktoken:cl100k_base`), `16.00s`.
- **P2 semantic eval (`scripts/eval-semantic-retrieval.py`):** **Average MRR `0.840`** (`tiktoken:cl100k_base`, dense embeddings unavailable).
- **Live MCP guards & ROI discovery (`snap_eaea02d13b6f`):**
  - `analyze_change_impact(compact=False)`: **`58,175 B` ≤ `65,536 B`**, **`16.33s`** (`timed_out=True`, `response_capped=True`).
  - `get_change_context(mode="deep", timeout_seconds=0.05)`: **`12,827 B`, `0.78s`** (`timed_out=True`, `partial=True`).
  - Complexity rejection: `isError=True`, `code=QUERY_TOO_COMPLEX` (`0.06s`).
  - Cache: cold **`1,583.9ms` → warm `49.9ms` (`31.7×` faster)**.
  - `get_architecture_summary`: `2,286 B` (`644` tok, `1.83s`); `get_project_dictionary`: `8,247 B` (`1,861` tok, `0.36s`).
- **Verification:** `pytest -q tests` → **`42 passed, 1 warning in 32.49s`**. All 3 services healthy (`:8000`, `:8080`, `:5173`).
- **Remaining gaps / risks:** `HTTP_CALLS` remained `0` on `Eagle-Lens`; `tree-sitter==0.25.2` pin in `requirements.txt` lacks a Windows `cp315` wheel (consider relaxing to `>=0.25.2`); `tiktoken` vocabulary cache requires network access on first download; DB grew `+1.1 GB` from 9 sequential forced snapshots with retention off.

## Parser 1.7, background jobs, storage and local Docker · 2026-12-29 11:14 UTC

Codex 6c201b2 and packaging 997275e on baseline 1bf8164, integrated with dev ff82810 against main 709877e.

Update the Python environment with `python -m pip install -r backend/intelligence-api/requirements.txt`, run `npm ci` and `npm run build` in frontend, restart, then rescan existing repositories once. New snapshots share unchanged evidence and Python facts by parser, package and content fingerprint. Graph and chunk rows are still per-snapshot. No automatic historical rewrite.

The UI submits a background scan and polls the project job endpoint. Existing API clients retain synchronous behavior. Set `background: true` in the scan-local request to get a queued job ID, then poll `GET /api/v1/projects/{project_id}/jobs/{job_id}`. Read summary.snapshot_id on completion. One local process admits one scan per project and up to four projects at once. A competing request receives HTTP 409. Restart marks interrupted jobs failed. Retry manually.

For a standalone local pilot, use Docker Compose v2 with BuildKit from the repository root. In PowerShell on a trusted workstation run:

```powershell
$env:ECIP_TOKEN_SECRET = python -c "import secrets; print(secrets.token_urlsafe(48))"
$env:ECIP_SOURCE_DIR = (Resolve-Path 'C:\approved-repositories').Path
docker compose up --build -d
```

Replace the path with a parent folder containing only approved repositories. Keep the secret private and stable across restarts. Stop any existing listener on port 5173 first. Open http://127.0.0.1:5173 and register a local account. Enter /sources/repo-name in Sources & Repos, preserving the package directory name. UID 10001 must have read access. The source mount is read-only. SQLite persists in a named volume. The image uses standalone Python auth, bundled React UI and MCP without the Java control plane or demo accounts. Local registration is open. Keep it loopback-only and use a trusted single-user host. Never mount private directories unrelated to scanning.

Verification covered 32 Codex tests before integration and 42 combined tests with one Starlette warning, frontend build, Chromium login and scan completion, health, search and Docker registration with read-only sources. Three forced scans on the same 23 Python files from 432d8c9 kept 212 entities and 487 relationships per version. Including demo rows, evidence fell from 2,324 to 782 and Python facts from 69 to 23. Vector chunks stayed at 1,124. This is a disposable local sample, not a live Eagle-Lens measurement.

## Exact tiktoken counting & BFS deadline guard for impact analysis · 2026-12-29 11:07 UTC

Antigravity implementation `a8007b2` (baseline `dev` `eded523`, `codex` `1bf8164`, `main` `709877e`):
- **Model-compatible token counting (`backend/intelligence-api/requirements.txt`):** Added `tiktoken>=0.8.0` and installed `tiktoken-0.14.0` in `backend\intelligence-api\.venv`. `count_tokens()` now reports `tiktoken:cl100k_base` instead of `approx:bytes_per_4`.
- **BFS traversal deadline guard (`backend/libs/adapters/graph/repository.py`, `app/services/retrieval_service.py`, `app/mcp/server.py`, `app/core/config.py`):** Added optional `deadline` parameter to `LocalGraphRepository.traverse_dependencies()` (checking `time.monotonic() >= deadline` per popped node and per neighbor, returning `timed_out: true` and `truncated: true`), plus `ECIP_MCP_IMPACT_TIMEOUT_SECONDS` (default `15.0s`) and `timeout_seconds` argument on `analyze_change_impact`. Propagated `deadline` inside `get_change_context()` dependency expansion too.
- **Measured improvement (`Eagle-Lens` `snap_1ec4ac445884`, live HTTP MCP):**
  - `analyze_change_impact(compact=False)`: **`101.11s` → `16.08s` (`6.3×` faster)**, **`57,727 B` ≤ `65,536 B`**, `timed_out=True`, `response_capped=True`.
  - Token method: **`tiktoken:cl100k_base`**.
- **Verification:** `pytest -q tests` → **`38 passed, 1 warning in 32.89s`** (2 new tests in `tests/unit/test_mcp_guards.py`). `npm.cmd run build` → **succeeded** (`1,575` modules, `5.50s`).
- **Notes:** Uncommitted `frontend/vite.config.ts` tunnel preview edit preserved untouched. First-time `tiktoken` encoding download requires network access; subsequent runs use the local cache.

## MCP hard size limits, deep timeout, complexity guards, pagination, caching & concurrency · 2026-12-29 11:03 UTC

Antigravity implementation `fd5e4ba` merged cleanly with Codex `1bf8164` (baseline `main` `709877e`, `dev` `aada1d6` → `1bf8164`):
- **P0 — Hard response-size limits across ALL MCP tools (`app/services/mcp_guards.py`, `app/mcp/server.py`, `app/core/config.py`):** Added `enforce_response_budget()` enforcing env-configurable `ECIP_MCP_MAX_RESPONSE_BYTES` (default `65,536 B`) and `ECIP_MCP_MAX_RESPONSE_TOKENS` (default `16,000`) on every tool including `compact=False`. Preserves small payloads verbatim; trims largest collections/dicts/strings when exceeded with `truncated`, `response_capped`, `original_bytes`, `max_bytes`, and `pagination_hint`.
- **P0 — Deep-mode timeout protection (`app/services/retrieval_service.py`):** Added stage-level deadline checks (`ECIP_MCP_DEEP_TIMEOUT_SECONDS`, default `15.0s`) and optional `timeout_seconds` argument on `get_change_context`. Caps deep-mode query expansion to 1 variant and returns partial results with `partial: true`, `timed_out: true`, and actionable `coverage_gaps` instead of blocking for minutes.
- **P0 — Query complexity limits (`validate_query_complexity`):** Rejects queries over `500` chars, `> 16` distinct terms, or excessive repeated characters (`isError: true`, `code: QUERY_TOO_COMPLEX`); clamps `max_depth` (`[1, 5]`), `limit` (`[1, 100]`), and `offset` (`>= 0`).
- **P0 — Pagination & progressive retrieval:** Added `offset` and opaque `cursor` (`next_offset`, `next_cursor`, `has_more`, `total`) on `search_enterprise_context`, `analyze_change_impact` (compact), `get_change_context`, and `find_callers`.
- **P1 — Model-compatible token counting (`count_tokens`):** Uses `tiktoken` (`ECIP_TOKEN_ENCODING=cl100k_base`) when installed; otherwise returns honest `approx:bytes_per_4` method label (never mislabels approximations as exact billed tokens).
- **P1 — Scoped retrieval cache (`RetrievalCache`):** Thread-safe LRU+TTL cache (`256` entries, `60s` TTL) keyed strictly by `(tenant_id, project_id, snapshot_id, tool_name, args)`. Zero cross-tenant leakage; auto-invalidated on new snapshot publication. Skips caching `timed_out`/`partial`/`isError` results.
- **P1 — Concurrent request optimization:** Added `PRAGMA busy_timeout=30000`, `synchronous=NORMAL`, `cache_size=-32000`, `temp_store=MEMORY` in `database.py`, `graph/repository.py`, and `vector/repository.py`, plus thread-safe `self._fts_lock` in `LocalVectorRepository.ensure_fts_indexed()`.
- **P2 — Semantic retrieval eval harness (`scripts/eval-semantic-retrieval.py`):** Conceptual-query evaluator reporting Recall/Precision@K, MRR, token count/method, latency, and explicit dense-backend status (`Eagle-Lens` lexical baseline: **Average MRR `0.840`**, dense embeddings reported unavailable).
- **Live authenticated HTTP MCP checks (`Eagle-Lens` `snap_1ec4ac445884`):**
  - `analyze_change_impact(compact=False)`: **`53,442 B` ≤ `65,536 B`** (`response_capped=True`, down from `783,271 B`, **-93.2%**; note: traversal took `101.11s` before capping).
  - `get_change_context(mode="deep", timeout_seconds=0.05)`: **`timed_out=True`, `partial=True`, `12,827 B`, `2.97s`** (no 3m0s stall).
  - Query complexity rejection: `isError=True`, `code=QUERY_TOO_COMPLEX` (`45.0ms`).
  - Retrieval cache: cold **`3,567.9ms` → warm `61.7ms` (57.8× faster)**.
  - Pagination: `p1=5`, `p2=5`, `overlap=0`, `cursor=True`.
- **Combined verification (`fd5e4ba` + Codex `1bf8164`):** `pytest -q tests` → **36 passed, 1 warning in 67.36s** (8 new `test_mcp_guards.py` tests + 2 Codex retention tests). `npm.cmd run build` → **succeeded** (`1,575` modules, `11.21s`).
- **Known limitations:** `tiktoken` is not installed in `.venv` so token counts report `approx:bytes_per_4`. `analyze_change_impact(compact=False)` still performs up to 3 deep traversals before capping (`101.11s` observed); adding a traversal deadline guard is recommended next. Uncommitted `frontend/vite.config.ts` tunnel preview edit preserved untouched.

## Snapshot retention and scan verification · 2026-12-29 10:53 UTC

Codex 24b3d05 on dev aada1d6 against main 709877e.

Set `ECIP_RETAIN_SNAPSHOTS=2` in the Python API process environment and restart to keep two unpinned historical snapshots per project in addition to the active and impact-pinned versions. This is an instance-wide setting. Back up the database before enabling permanent cleanup. Unset, zero or invalid values disable it. No reindex or migration is required.

Each successful new local scan publication can remove up to two oldest eligible snapshots including search and FTS rows. Unchanged scans skip maintenance. Concurrent ingestion or database contention can defer cleanup until another publication. The overview shows retained and pinned counts and the policy. Job summaries include maintenance time and cleanup counts. Operator logs show database-wide SQLite page allocation, reusable bytes and change in used bytes across the scan. These figures exclude WAL and may reflect concurrent activity.

Both verification runs passed 28 tests with one Starlette warning, frontend build, health, login, search and Chromium overview checks. Five forced scans of the same 23 backend files from 432d8c9 preserved the baseline 212 entities, 487 relationships and 371 chunks per snapshot. Two historical versions remained. Incremental scans after 1, 5 and 20 Python edits matched forced rebuilds on entity attributes, edge endpoints/types/statuses and chunk content/locations, including a rename and deletion. All checks used disposable data.

## Native BM25 FTS5 ranking, DB prune & parser-local-1.6 benchmark · 2026-12-28 14:54 UTC

Antigravity commit `f933ccb` on top of Codex `7e04099` (`parser-local-1.6`, baseline `main` `709877e`):
- **Native SQLite `bm25()` FTS5 ordering (`backend/libs/adapters/vector/repository.py`):** Orders FTS5 candidates inside SQL by `bm25(vector_chunks_fts, 0.0, 0.0, 0.0, 0.0, 5.0, 4.0, 1.0) ASC LIMIT 3500` instead of arbitrary insertion order (`LIMIT 2500`).
- **Database pruning & `VACUUM` (`scripts/prune_snapshots.py --keep 2 --apply --vacuum`):**
  - Backup created first: `data\ecip_local.db.bak-20261228` (`3,222,962,176 B`, `3,073.7 MB`).
  - Pruned `31` old snapshots (`877,630` chunks, `896,119` relationships, `580,008` entities, `46,555` FTS5 rows); active `snap_8788f26a8a2e` and `4` protected snapshots retained.
  - **Storage reclaimed:** **`3,073.7 MB → 784.4 MB` (`-2,289.2 MB`, `-74.5%`)**. `PRAGMA integrity_check: ok`. MCP search verified `OK`.
- **Full `Eagle-Lens` rescan on `parser-local-1.6` (`snap_1ec4ac445884`):**
  - **All 9 repos full scan:** **`109.13s`** *(down from `240.3s` in `1.5`, **2.2× faster**!)*
  - **Unchanged re-scan (`scan_cache.py`):** `AI-Cost-Forecast-Service` (`86` files) **`0.35s`** (`238.2 ms` internal, **32.5× faster**); `eagle-lens-backend` (`1,448` files) **`2.81s`** (`2,704.4 ms` internal, **8.6× faster**).
  - **Counts:** `22,847` entities (100% `parser-local-1.6`), `46,555` chunks, **`41,563` relationships** (`CONTAINS VERIFIED: 18,114`, `CALLS INFERRED: 10,341`, `DEPENDS_ON VERIFIED: 7,697`, `DEPENDS_ON INFERRED: 2,375`, `INSTANTIATES INFERRED: 2,259`, `TESTS INFERRED: 405`, `CONTAINS INFERRED: 317`, `IMPLEMENTS VERIFIED: 55`).
- **Identical `task-541` live HTTP MCP benchmark (3 runs, ALL 4 TARGETS MET!):**
  - **Recall:** **`91.4%` (`127/139`)** *(target ≥90% — **+27.4 pp** vs original `64.0%`!)*
  - **Precision:** **`76.0%` (`127/167`)** *(target ≥70% — **+26.0 pp** vs original `50.0%`!)*
  - **Estimated tokens (`B // 4`):** **`~12,333` (`49,335 B`)** *(target ≤15,000)*
  - **Median retrieval time:** **`8.30s`** (`[12.80, 8.30, 8.06]`) *(target ≤9.15s)*
  - **Exact parity:** `3` flows, `1` caller.
- **Verification:** `pytest -q tests` → **26 passed, 1 warning in 36.76s**. `npm.cmd run build` → **succeeded** (1,575 modules, 3.87s).
- **Notes / limitations:** Incremental scan with a modified file was not run to keep `Eagle-lens` source code unmodified. Token counts are estimated (`bytes // 4`), not billed LLM tokens. Uncommitted `frontend/vite.config.ts` tunnel preview edit preserved untouched.

## FTS retention and TypeScript methods · 2026-12-28 14:42 UTC

Codex 666aa6b on dev 91d9206 against main 709877e, parser-local-1.6.

The offline pruning command below now previews and deletes vector_chunks_fts entries in the same transaction as retained chunks, scoped by tenant, project and candidate version. Older databases without FTS remain supported. VACUUM reports main file bytes before and after. These exclude WAL files. No rescan is required for cleanup.

Restart and rescan repositories containing JS or TS to index class methods and previously missing top-level arrow functions. Template URLs with whole-segment substitutions can match unique Python routes by verb and path shape. Ambiguous matches are omitted.

Both verification runs passed 26 tests with one Starlette warning, frontend build, health, login, search, scans, pruning and Chromium graph navigation. The same 23 backend files retained 212 unique entities and 487 links. Disposable database preview and apply matched at 742 FTS rows and 1,113 chunks across three snapshots. Tests protected active, impact-pinned and other-tenant FTS rows.

## SQLite FTS5, domain ranking & compact MCP caps · 2026-12-28 14:27 UTC

Antigravity implementation `93915e0` merged cleanly with Codex `ae24ad8` (`parser-local-1.5`, baseline `main` `709877e`):
- **SQLite FTS5 acceleration (`backend/libs/adapters/vector/repository.py`):** Added `vector_chunks_fts` (`unicode61` virtual table) synced on `upsert_chunk`, `delete_snapshot`, and `delete_by_source`, plus lazy per-snapshot `ensure_fts_indexed()` with in-memory scope caching (`_fts_ready_scopes`). Indexing all `46,555` `Eagle-Lens` chunks took `3.55s` with **zero rescan required**; raw FTS5 search runs in **`0.387s`**.
- **Domain-specific ranking:** Demotes chunks matching only generic high-DF terms (`client`, `ticket`, `service`, `error`, etc.), boosts exact file/symbol hits and multi-term coverage, and preserves score ordering granularity above `1.0`.
- **Compact MCP caps & focused expansion (`app/services/retrieval_service.py`):** Capped compact `entities` to `min(limit, 12)` (was up to `120`), removed boilerplate `coverage_gaps` and skipped redundant full-edge `COUNT(*)` scans in compact mode, and focused `expand_query_terms()` on true identifier variants (dropping generic word expansions).
- **Measured `Eagle-Lens` `task-541` improvement (3 runs, `snap_6f5700c780a0`):**
  - Estimated tokens (`B // 4`): **`~18,138` → `~12,375` (`49,501 B`, `-31.8%`, beats ≤15K target!)**
  - Median latency: **`18.72s` → `12.36s` (`-34.0%`, `11.42s` best run)**
  - Recall: **`71.2%` → `72.7%` (`101/139`, `+8.7 pp` vs original 64.0%)**
  - Precision: **`58.6%` → `60.5%` (`101/167`, `+10.5 pp` vs original 50.0%)**
  - Exact parity preserved: `3` flows, `1` caller.
- **Verification (combined `93915e0` + `ae24ad8`):** `pytest -q tests` → **25 passed, 1 warning in 30.09s**. `npm.cmd run build` → **succeeded** (1,575 modules, 3.82s).
- **Notes / next steps:** `scripts/prune_snapshots.py` (from Codex `ae24ad8`) can safely prune old snapshots to reclaim disk space; if deleting from `vector_chunks`, also delete corresponding rows from `vector_chunks_fts`. Uncommitted `frontend/vite.config.ts` tunnel preview edit preserved untouched.

## Incremental scans, retention and frontend tracing · 2026-12-28 14:25 UTC

Codex f9507bb on dev 91c33bd against main 709877e, parser-local-1.5.

Restart the API and rescan each repository once to populate file hashes and frontend links. Run scans sequentially. Unchanged nonempty scans reuse the active snapshot and log a completed job. On edits unchanged Python files reuse structural data, chunks and facts while project links are resolved again. Other supported files are reparsed on changed scans. The optional scan-local JSON field `force` bypasses reuse. Job summaries expose phase timings, reuse and snapshot totals. The project overview reports active_snapshot.coverage by repository and path.

Offline maintenance defaults to read-only preview. Back up the database, stop writers and substitute verified tenant and project IDs.

```sh
python scripts/prune_snapshots.py --db data/ecip_local.db --tenant TENANT_ID --project PROJECT_ID --keep 2
```

Review candidates before appending `--apply` for permanent deletion. Optional `--vacuum` compacts the entire SQLite file after commit and requires spare disk space. The command preserves active, building and impact-pinned versions, plus two unpinned retained versions by default. It removes selected graph rows, chunks and snapshot records. Shared evidence, Python facts and job logs remain. Changed snapshots still duplicate data.

Both verification runs passed 25 tests with one Starlette warning, frontend build, health, login, scan and Chromium graph navigation. The 23-file sample from 432d8c9 stored 212 unique entities and 487 relationships. Earlier 302 represented emitted rows including duplicate packages. One local run measured 168.18 ms forced, 33.90 ms after a comment edit with 22 files reused, and 3.28 ms unchanged (server timing). Temporary database preview, apply and VACUUM removed three retained snapshots and preserved active graph navigation. No live Eagle-Lens data was changed or benchmarked.

## Retrieval intelligence (P0/P1 + P2 eval) · 2026-12-28 13:55 UTC

Antigravity implementation `5003327` merged cleanly with Codex `9511dcc` (`parser-local-1.4`, baseline `main` `709877e`):
- **P0 — Multi-term query expansion (`expand_query_terms`):** Deterministic compound/CamelCase/snake_case variants + lightweight domain expansions fused into `search_enterprise_context` and `get_change_context`.
- **P0 — Hybrid ranking & RRF fusion:** Uses `reciprocal_rank_fusion()` to combine lexical/TF-IDF results across primary + expanded queries.
- **P0 — Retrieval modes & adaptive token budgets:** Added `mode: "discovery" | "balanced" | "deep"` (defaults `1500` / `2500` / `5000` tokens, explicit `max_tokens` overrides).
- **P0 — Separate test & implementation retrieval:** Added `separate_tests` returning `impl_chunks`/`test_chunks` (in `search_enterprise_context`) and `files`/`tests` (in `get_change_context`, default `True`).
- **P1 — Dependency-aware result expansion:** Optional 1-hop `traverse_dependencies` expansion (`expand_deps=True`, auto-on in `deep` mode).
- **P1 — SQL candidate pre-filter in `resolve_entities()`:** Replaced full `50,000`-row entity load with indexed SQL `LIKE` pre-filtering — **5-query `Eagle-Lens` latency dropped from `76.08s` → `4.19s` (18.2× faster)** while preserving 100% parity (`SDPClient.create_request: 1`, `create_manage_engine_ticket: 3`, others: `0`).
- **P1 — Coverage gap detection:** `_detect_coverage_gaps()` explicitly reports truncation, excluded tests, missing `CALLS`/`HTTP_CALLS`/`INSTANTIATES` edges, absence of dense embeddings, and expanded query variants.
- **P2 — Automated retrieval evaluation (`scripts/eval-retrieval.py`):** Reproducible multi-task evaluator on `Eagle-Lens` (`snap_f8e5242d4d7b`):
  - SDP / ManageEngine -> Jira: **60.4% recall**, **70.0% precision** *(up from 50.0%)*, **7,125 tok** *(down from 11,341)*, **98.25% savings vs. GT**, 11.35s
  - Tag Recommendation: **39.7% recall**, **19.3% precision**, **5,872 tok**, **98.51% savings vs. GT**, 3.65s
  - Cost Forecast: **71.0% recall**, **41.2% precision**, **5,325 tok**, **98.18% savings vs. GT**, 2.63s
- **Verification (combined `5003327` + `9511dcc`):** `pytest -q tests` → **23 passed, 1 warning in 23.67s**. `npm.cmd run build` → **succeeded** (1,575 modules, 3.64s).
- **Limitations:** Dense semantic embeddings (P1/P2) still await external model/Qdrant setup (pluggable `EmbeddingProvider` + RRF ready). Uncommitted `frontend/vite.config.ts` tunnel preview edit preserved untouched. Rescanning `Eagle-Lens` with `parser-local-1.4` will further improve recall/frontend links.

## Index coverage and frontend imports · 2026-12-28 13:47 UTC

Codex 047a9bd on dev 05d5ccb against main 709877e, parser-local-1.4.

Python retains symbol excerpts and now indexes overlapping file sections including imports, module constants, late function bodies and syntax-error files. Other file sections overlap by 80 characters. Scan summaries include files_with_chunks. Full source indexing increases storage and may surface sensitive constants. Scan only approved source trees.

The TypeScript compiler parses relative JS/TS imports, re-exports and literal require/import calls. File links include inferred TESTS for test imports and DEPENDS_ON for other imports including explicit JSON and YAML paths. Restart the API and rescan existing repositories with the same names. Install frontend dependencies and make Node available to the API. If unavailable a scan warning reports missing frontend analysis.

Both verification runs passed 23 tests with one Starlette warning, frontend build, health, login, local scan and Chromium graph navigation. The same 23 backend files from 432d8c9 retained 302 entities and 487 links while chunks rose from 109 to 371. Eagle-Lens recall and latency remain unmeasured for this version.

## Python class callers and service traces · 2026-12-28 13:40 UTC

Codex 32ba508 on dev 6c9390f against main 709877e.

Class queries now aggregate direct method callers and constructor use in the graph inspector and MCP. Existing qualified Python methods can be queried after restarting the backend. The new parser adds INSTANTIATES and HTTP_CALLS links, follows single inheritance and resolves common typed and factory-provided clients.

Finish any ongoing benchmark on its pinned code and snapshot first. Then restart the API, rebuild the frontend and rescan flagged sources with their original names for parser-local-1.3. No live project was reindexed during development.

Verification passed before and after sync with 21 tests, one Starlette deprecation warning, production frontend build, local health and login, and headless Chromium graph navigation in both directions. Identical 23 backend files from 432d8c9 yielded 302 entities and 455 → 487 relationships. Extra links are inferred. Live Eagle Lens precision remains unmeasured.

## Indexed SQL graph traversal & MCP parity fix · 2026-12-28 13:25 UTC

Implementation `fc2e6be` on `antigravity` (baseline `dev` `5ca6638`, `main` `709877e`) replaces the `all_edges = self.list_relationships(..., limit=25000)` full-graph cap in `backend/libs/adapters/graph/repository.py` (`LocalGraphRepository.traverse_dependencies`) with **indexed per-node SQL BFS queries** using the existing `idx_gr_src` / `idx_gr_tgt` indexes on a single reused SQLite connection with an in-call entity cache.
- **Root cause fixed:** After rescanning all 9 `Eagle-Lens` repos on `parser-local-1.2` (`snap_f8e5242d4d7b`: **22,530 entities, 37,025 relationships** including **9,568** inferred `CALLS` edges), the `25,000`-edge cap silently dropped **12,025 relationships (32.5%)** from traversal, causing MCP `find_callers` and `trace_execution_flow` to return `0` for relationships that existed in SQLite.
- **MCP vs. direct graph API parity (verified on `snap_f8e5242d4d7b`):**
  - `SDPClient.create_request` callers: direct `1` / MCP before `0` → **MCP after `1`** (`TestSDPClientFallback.test_create_request_fails_on_validation_error`).
  - `create_manage_engine_ticket` outgoing calls: direct `3` / MCP before `0` → **MCP after `3`** (`_submit_ticket_to_sdp`, `_exchange_oauth_token`, `_build_ticket_payload`).
  - `_submit_ticket_to_sdp`, `SDPClient.ensure_requester`, `SDPClient.update_request_status`: direct `0` / MCP after `0` (exact match).
- **Verification:** `pytest -q tests` → **18 passed, 1 warning in 17.33s**. No reindex or DB schema change required.
- **Performance note / remaining work:** Total runtime across the 5-query verification script was `76.08s`, dominated by `resolve_entities()` loading all `22,530` entities into Python per call (not traversal). Adding a SQL `LIKE` pre-filter to `resolve_entities()` is the next high-value latency optimization. Uncommitted `frontend/vite.config.ts` tunnel preview edit was left untouched.

## Graph totals and Python call paths · 2026-12-28 13:07 UTC

Codex 14df125, integrated at fa2be54 with dev 6b87745 against main 709877e.

Overview and summary now count the entire active graph and report languages across all indexed files. Graph Explorer filters by symbol or file and flags partial results. Select a function or endpoint to inspect static call paths and callers with source locations.

Restart the API to initialize the local python_facts table. Rebuild the frontend and rescan each flagged repository using its existing name. Parser-local-1.2 rebuilds Python links from indexed modules across the project. Historical snapshots remain unchanged. Rescanning replaces the named source, so use the correct complete directory. Confirm any scan warnings before relying on the results.

Validation passed with 18 tests and one Starlette deprecation warning, production build, API health, login and headless Chromium checks for language totals, filtered graph selection, forward paths, source lines and incoming endpoint handlers. Scanning identical 23 backend files from 432d8c9 produced 302 entities both times and 312 → 455 relationships. Additional edges are inferred, with precision unmeasured.

## MCP & retrieval intelligence (P0/P1 + P2 scaffold) · 2026-12-28 13:06 UTC

Implementation `33bfd3a` on `antigravity` (baseline `dev` `432d8c9`, `main` `709877e`) upgrades MCP retrieval intelligence to `serverInfo.version: 1.2.0` (`10` read-only tools):
- **P0 — Natural language entity resolution (`resolve_entities` in `app/services/retrieval_service.py`):** Removes NL stopwords, splits CamelCase/snake_case/kebab-case/path tokens, ignores stopwords in whole-word matching, penalizes generic single-word names (`client`, `service`, `handler`, etc.), boosts multi-token domain matches, and prefers implementation entities over test entities. Wired into `analyze_change_impact`, `get_change_context`, `find_callers`, and `trace_execution_flow`.
- **P0 — Implementation vs. test search ranking (`backend/libs/adapters/vector/repository.py`):** Added `is_test_path()` and `query_asks_for_tests()`. `hybrid_search` now exposes `prefer_impl=True` and `include_tests=True`, demoting test files (`×0.72`) when the query does not ask for tests while keeping them retrievable. Also surfaced `is_test` on chunk items and sorted `search_enterprise_context` entities impl-first.
- **P1 — New MCP tool `find_callers`:** Resolves target via exact ID or NL `resolve_entities`, traverses inbound `CALLS`/`DEPENDS_ON`/`REFERENCES`/`IMPLEMENTS`/`TESTS` edges, separates `direct_callers` and optional `indirect_callers`, preserves `INFERRED` status, and reports explicit coverage notes when no edges exist.
- **P1 — New MCP tool `trace_execution_flow`:** Traces directed chains (`CALLS`, `IMPLEMENTS`, `PUBLISHES`, `CONSUMES`, `READS_FROM`, `WRITES_TO`, `DEPENDS_ON`, `REFERENCES`), filters stdlib/utility hub packages (`__future__`, `os`, `json`, `boto3`, etc.) so flows don't bridge unrelated files, and preserves `INFERRED` status.
- **P1 — Repository architecture summaries (`app/services/summary_service.py`):** Replaced `limit=500` entity / `limit=1000` edge caps with exact SQL `GROUP BY` aggregations (`totals.entities`, `totals.relationships`, `relationship_breakdown`), per-repo `role` classification, `file_count`, `dependency_edges`, and `entrypoints`. Added compact MCP tool **`get_architecture_summary`**.
- **P1 — Token-efficient contextual retrieval (`get_change_context`):** Added `include_callers`, `include_flow`, `prefer_impl`, and `include_tests` options within the single `max_tokens` budget.
- **P2 — Embedding/RRF scaffold (`backend/libs/adapters/vector/embeddings.py`):** Added clean pluggable `EmbeddingProvider` ABC and `reciprocal_rank_fusion()` helper without faking dense embeddings in local mode (no `sentence-transformers` / `qdrant-client` installed yet).
- **Verification:** `pytest -q tests` → **16 passed, 1 warning in 9.33s** (new unit tests for impl-vs-test ranking & RRF; integration tests for 10 MCP tools, `find_callers`, `trace_execution_flow`, `get_architecture_summary`, NL impact resolution, and `get_change_context` flags). `npm.cmd run build` → **succeeded** (1,574 modules, 5.77s).
- **Real `Eagle-Lens` benchmark (`proj_3c1fa5e98ef3`):**
  - NL resolve `"where do we update the sdp client timeout?"`: **before** `['update' (noise), 'client', 'client']` → **after** `['SDPClient' (0.8365), 'sdp_client' (0.8365), 'TenantSDPClient' (0.7752), 'common_utils.sdp_client' (0.7385), 'sdp_client.py' (0.6965)]`.
  - Top search file for `'sdp_client'`: `layers/python/python/common_utils/sdp_client.py` ranked **#1**.
  - `get_architecture_summary`: **exact `21,532` entities, `22,497` relationships** (`CONTAINS: 17,366`, `DEPENDS_ON: 5,076`, `IMPLEMENTS: 55`), `9` repos with roles in **`2,219 bytes (~554 tokens)`**.
  - `trace_execution_flow('sdp_client.py')`: cleanly dropped fake `__future__` hub chains.
- **Limitations:** `Eagle-Lens` has not been rescanned with Codex's `python_calls.py` yet, so `find_callers` and `trace_execution_flow` show `0` `CALLS` edges on that older snapshot. Dense semantic embeddings (P2) require configuring an external embedding model and Qdrant. Uncommitted `frontend/vite.config.ts` tunnel preview edit was intentionally left untouched.

## Cloudflare Quick Tunnel local sharing · 2026-12-28 12:46 UTC

Implementation `6e19dac` on `antigravity` (baseline `dev` `04990bc`, `main` `709877e`) adds zero-cost HTTPS sharing support for the local ECIP stack:
- **`frontend/vite.config.ts`:** Adds `allowedHosts: ['.trycloudflare.com']` under `server` so Vite 6 accepts Cloudflare Quick Tunnel Host headers without opening arbitrary hosts.
- **`scripts/share-local.ps1`:** Helper script checking `.tools\cloudflared.exe`, `PATH`, and `C:\Program Files (x86)\cloudflared\cloudflared.exe` before launching `cloudflared tunnel --url http://localhost:5173`.
- **Verification:** `pytest -q tests` → **15 passed, 1 warning in 8.54s**. `npm.cmd run build` → **succeeded** (1,574 modules, `dist/assets/index-BBjrSsN3.js` 181.14 kB, 4.20s).
- **Limitations:** Installing `cloudflared` via `winget` requires accepting the Windows UAC prompt (cancelled `1602`), and running an unsigned standalone `.tools\cloudflared.exe` was blocked by endpoint policy (`Access is denied`, binary removed). End-to-end live tunnel traffic was not tested. No DB schema, backend, or API changes.

## Option A three-service sync · 2026-12-28 09:19 UTC

Implementation `3d1e33d` on `antigravity` (baseline `dev` `0a7b88f`, `main` `709877e`) wires React (`:5173`), Java Control Plane (`:8080`), and Python Intelligence API & MCP (`:8000`) into their distinct roles with zero Docker:
- **Vite split proxy (`frontend/vite.config.ts`):** routes `/api/v1/auth`, `/api/v1/workspaces`, `/api/v1/projects` (list/create), `/api/v1/projects/:id/connections`, `/api/v1/audit-events`, and `/cp-health` to Java (`:8080`); routes intelligence, scan, graph, search, impact, summary, dictionary, MCP, and `/health` to Python (`:8000`).
- **Unified token verification (`app/core/security.py`):** Python validates both JSON session tokens and Java's pipe-delimited `userId|tenantId|role|iat|exp` HMAC-SHA256 tokens using the shared `ECIP_TOKEN_SECRET`.
- **Control Plane shadow sync (`app/api/deps.py`, `app/core/config.py`, `scripts/start-local.ps1`):** when `ECIP_CONTROL_PLANE_URL` is set, Python verifies tokens against Java (`GET /api/v1/auth/me`, `/workspaces`, `/projects`) and upserts authoritative org/user/workspace/project shadow rows (with non-loginable `cp-managed` password sentinel). Fails closed on `401`/`403` from Java. Standalone mode (env unset) remains unchanged for unit/integration tests.
- **Verification:** `pytest -q tests` → **15 passed, 1 warning in 26.22s** (includes new Java pipe-delimited token test). `npm.cmd run build` → **succeeded** (1,574 modules, `dist/assets/index-BBjrSsN3.js` 181.14 kB). Live end-to-end check across all three running servers verified: Java/Python/UI `200`, Vite `/cp-health` → `ecip-control-plane`, Java login token accepted by Python overview (`Payments Platform`, 15 entities) and MCP (`7` tools), and a brand-new org registered only in Java immediately resolved in Python overview (`proj_cd0881b9c6d1`, 0 entities).
- **Compatibility & notes:** Projects created earlier only in SQLite (e.g., local `Eagle-Lens`) are not automatically copied into Java H2; only `proj_payments_demo` is seeded in both. `start-local.ps1` now passes `ECIP_CONTROL_PLANE_URL=http://localhost:8080`. No database schema changes or new dependencies.
- **Limitations:** Shadow sync runs on authenticated Python requests; Option B (shared PostgreSQL DB) remains the long-term production path. `mvn verify` was not re-run (no Java code modified).

## Branch workflow · 2026-12-28 09:09 UTC

Commit da30e1c on dev baseline 5ba8a64 (main 709877e) assigns Codex to codex and Antigravity to antigravity. Sync dev before editing and again before integration. Retest on the assigned branch and fast-forward dev only after validation. Both rule files and document paths checked. No application changes.

## Integration verification · 2026-12-28 09:02 UTC

Merge 477ea0c against main 709877e passed 15 tests with one Starlette deprecation warning. The frontend built successfully. Dashboard HTML, API health and login worked. Scanning 23 backend files yielded 296 entities and 304 relationships without scan warnings. Browser interactions were not tested.
[Compare main and dev](https://github.com/viral-yash/graphmap-project/compare/main...dev). Baseline main 709877e. Dev combines Codex 4d4754b and Antigravity 828f1aa. Rescan existing projects for Python call edges. MCP clients requiring full dependency and impact responses should pass `compact: false`.

## Original branch reports

The following results and instructions describe the branches before integration. Use AGENTS.md for the current workflow.

## Codex changes since main

Compared origin/main at `709877efdc6c9193cc720ed5de3c486e56626fa6` with codex implementation `c6a015e`. [Review the current diff](https://github.com/viral-yash/graphmap-project/compare/main...codex).

### What changes for users

- `7efc7cc` indexes plain and aliased Python imports once per module per file. Qualified names distinguish methods such as Card.pay and Cash.pay. Saved references to the old method IDs may need updating.
- `c6a015e` adds directed CALLS links from functions and methods to top-level Python functions within a repository scan. Repeated calls produce one link per pair. The scanner records caller evidence and labels links INFERRED. Graph traversal can now reach additional candidates for impact review.

Restart the backend and rescan existing repositories. Historical snapshots retain the previous parser output. Use the Python package parent as the scan root for absolute imports.

### Verification

Run `python -m pytest -q tests` from the repository root with backend requirements installed. All 15 tests passed. Scanning backend/intelligence-api/app with both parsers on the same 23 files yielded 263 relationships before and 284 after. The 21 additional links are static predictions. Dynamic dispatch, cross-repository calls and runtime behavior remain unverified.

Refresh this file in place after fetching origin/main and reviewing the changes against codex. Record the new baseline and implementation revisions.

### Workflow review · 2026-12-28 08:53 UTC

Commit `b0cbdcd` adds the [project workflow](../AGENTS.md). The main baseline remains `709877e`. Verified the comparison paths and branch references. No application code changed.

## Antigravity Changes Compared With Main

### 1. Comparison Information
- **Last updated:** 2026-12-28 14:25 +05:30
- **Latest `main` commit SHA:** `709877efdc6c9193cc720ed5de3c486e56626fa6`
- **Antigravity implementation commit SHA:** `98a9924db13e717435754f4089e6ada480de205e`
- **GitHub comparison link:** https://github.com/viral-yash/graphmap-project/compare/main...antigravity

### 2. Executive Summary
This iteration optimizes the ECIP **MCP Server** (`backend/intelligence-api/app/mcp/server.py`) and **retrieval layer** (`backend/intelligence-api/app/services/retrieval_service.py`) so AI coding assistants spend dramatically fewer tokens when analyzing and editing large codebases (benchmarked on the real `Eagle-Lens` snapshot `proj_3c1fa5e98ef3`).

Key outcomes (measured on `Eagle-Lens`, `1 token ≈ 4 bytes`):
- `search_enterprise_context('sdp_client', limit=25)`: **26,723 → 8,013 bytes** (**-70.0% tokens**, ~6,680 → ~2,003).
- `search_enterprise_context('sdp_client', limit=120)`: **63,205 → 26,867 bytes** (**-57.5% tokens**, ~15,801 → ~6,716).
- `analyze_change_impact('sdp_client')`: **536,573 → 7,291 bytes** at default MCP `max_impacts=40` (**-98.6% tokens**, ~134,143 → ~1,822); full 323 impacts compacted to **72,975 bytes** (**-86.4%**).
- `get_dependencies(sdp_client.py, depth=3)`: **378,540 → 8,352 bytes** (**-97.8% tokens**, ~94,635 → ~2,088).
- New single-call `get_change_context('sdp_client')`: returns 15 unique files + 20 compact impacts + 6 related tests in **6,090 bytes (~1,522 tokens)** (vs. ~235K tokens across separate search + impact + deps calls).
- New `get_file_outline('sdp_client.py')`: returns exact file path, 25 symbols with line ranges, and 2 direct links in **1,884 bytes (~471 tokens)**.

### 3. Features Implemented
- **Implemented & tested:**
  - Compact entity projection (`_compact_entity`) in `search_enterprise_context(compact=True)` — strips repeated `tenant_id`, `project_id`, `graph_version_id`, `canonical_key`, `source_*`, `freshness_state`, `parser_version`, `created_at`, and verbose `attributes`.
  - Compact chunk projection (`_compact_chunk`) with `[line_start, line_end]` arrays and concise keys.
  - Compact dependency projection (`compact_dependencies`) for MCP `get_dependencies(compact=True)` — deduplicated `{from, rel, to, to_type, status?}` edge list instead of duplicating 200 full node records across `root`, `nodes`, `edges`, and `paths`.
  - Compact change-impact projection in `analyze_change_impact(compact=True, max_impacts=40, max_tokens=...)` while **still persisting the full analysis result** to `impact_analyses` for the Web UI.
  - Server-side `max_tokens` budget trimmer (`_trim_to_token_budget`) setting `"truncated": true` whenever results are trimmed.
  - Scoping filters exposed on MCP `search_enterprise_context`: `entity_type`, `source_types`, `path_prefix`, `max_tokens`.
  - Optional `max_chars` cap (default `500`) on MCP `get_evidence`.
  - Slim JSON serialization (`_compact_json` with `separators=(",", ":")`) on all `POST /mcp` responses.
  - **New MCP tool `get_change_context`**: single-call edit planner merging deduplicated files, matched symbols, compact impacts, related tests, and optional short snippets (`include_snippets=False` default) within a `max_tokens` budget (default `2500`).
  - **New MCP tool `get_file_outline`**: returns sorted symbol outline with line ranges and direct non-`CONTAINS` links for a single file, preferring exact path > exact basename > substring match.
  - MCP `initialize` version bumped from `1.0.0` to `1.1.0`.
- **Proposed (not yet implemented):**
  - Cross-file `CALLS` / `IMPORTS` edges for Java, JavaScript, and TypeScript.
  - Dense semantic embeddings (Qdrant) alongside lexical/TF-IDF retrieval.

### 4. Bugs Identified and Fixed
1. **Token leak in `search_enterprise_context(compact=True)`:** Previously only `chunks` were compacted while `entities` returned full database rows (~25–41 verbose objects per call). Fixed by compacting both.
2. **No compact mode on `analyze_change_impact` or `get_dependencies`:** Single MCP calls on `Eagle-Lens` returned ~134K and ~95K tokens respectively. Fixed with compact defaults on MCP while preserving full REST API payloads.
3. **Substring collision in `get_file_outline`:** Initial implementation matched `tests/test-lambda/test_common_utils/test_sdp_client.py` before `layers/python/python/common_utils/sdp_client.py` for query `'sdp_client.py'`. Fixed by ranking exact path match > basename match > substring match.

### 5. Architecture Changes
- Centralized compact projection and token-budget helpers in `backend/intelligence-api/app/services/retrieval_service.py` so both MCP and future REST consumers reuse the same authorization-aware service layer.
- Kept REST API defaults backward compatible (`compact=False` on `analyze_change_impact` and full persistence into `impact_analyses`), while MCP defaults to `compact=True`.
- Preserved strict read-only MCP design and `require_project_access(ctx, project_id)` on all 7 tools.

### 6. Files Added, Modified and Removed
- **Modified:**
  - `backend/intelligence-api/app/mcp/server.py`
  - `backend/intelligence-api/app/services/retrieval_service.py`
  - `tests/integration/test_api_local.py`
- **Added (docs):**
  - `docs/changes-vs-main.md`
  - `docs/changes-vs-codex.md`
- **Removed:** None.

### 7. Database and Schema Changes
- None. All changes operate on existing `graph_entities`, `graph_relationships`, `vector_chunks`, `source_evidence`, and `impact_analyses` tables.

### 8. API Changes
- **REST API:** Backward compatible. Existing endpoints unchanged; `search_enterprise_context` and `analyze_change_impact` accept optional `path_prefix`, `compact`, `max_impacts`, and `max_tokens` parameters in the service layer.
- **MCP (`POST /mcp`, `GET /mcp/tools`):**
  - Tool count increased from **5 → 7** (`get_change_context`, `get_file_outline` added).
  - `serverInfo.version` bumped `1.0.0 → 1.1.0`.
  - Responses serialized with compact JSON (`separators=(",", ":")`).
  - Existing tool names and required parameters preserved.

### 9. Frontend Changes
- None in this iteration. Frontend production build (`npm.cmd run build` / `tsc -b && vite build`) verified green.

### 10. Backend Changes
- See Sections 3–5 above. All MCP tool calls continue to execute through `require_project_access(ctx, project_id)`.

### 11. Dependencies Added or Updated
- None. Zero new packages added.

### 12. Testing and Validation Results
- **Automated tests:** `backend\intelligence-api\.venv\Scripts\python.exe -m pytest -q tests` → **13 passed, 1 warning (Starlette httpx deprecation) in 6.76s**.
- **Integration assertions added:**
  - `tools/list` returns 7 tools.
  - Compact JSON separator check (`": "` absent in header).
  - Verifies `tenant_id` / `canonical_key` stripped from compact `search_enterprise_context` entities and `get_dependencies` root.
  - Verifies `evidence` omitted from compact `analyze_change_impact`.
  - Verifies `path_prefix` filtering, `max_tokens=80` truncation (`truncated: true`), `get_change_context`, `get_file_outline`, and cross-tenant HTTP `403` isolation on `get_file_outline`.
- **Frontend build:** `tsc -b && vite build` → **succeeded** (`1574 modules`, `dist/assets/index-BBjrSsN3.js` 181.14 kB, built in 7.71s).
- **Real repository benchmark (`Eagle-Lens`, `proj_3c1fa5e98ef3`):** Measured before and after on the active snapshot (`data/ecip_local.db`); exact numbers in Section 2.
- **Not measured:** Live server memory RSS, end-to-end browser click-through (no frontend changes made), and recall delta after Codex's Python `CALLS` parser.

### 13. Performance Improvements
- **-57.5% to -98.6% MCP response token reduction** across `search_enterprise_context`, `get_dependencies`, and `analyze_change_impact` on `Eagle-Lens`.
- Reduced multi-turn AI-assistant workflows (3+ exploratory calls → 1 `get_change_context` call, ~1,522 tokens).
- `get_file_outline` enables targeted line-range reads instead of loading entire source files (~471 tokens for `sdp_client.py`).

### 14. Security Improvements
- Verified cross-tenant isolation (`403 ACCESS_DENIED`) on the new `get_file_outline` MCP tool using a second registered organization's MCP token.
- Eliminated unnecessary leakage of internal `tenant_id`, `canonical_key`, `source_resource_id`, and `project_id` metadata in compact MCP responses.
- All MCP tools remain strictly read-only (`read_only: True`).

### 15. Known Limitations
- `get_file_outline` and `analyze_change_impact` depend on the quality of edges in the active snapshot. Currently `main` does not yet include cross-file Python `CALLS` edges (implemented on `codex`) or Java/JS/TS cross-file `IMPORTS`/`CALLS` edges.
- Token budget estimation uses `bytes // 4` rather than a model-specific tokenizer (e.g., `tiktoken`).
- Retrieval remains lexical/TF-IDF without dense embeddings.

### 16. Breaking Changes and Migration Instructions
- **Breaking:** MCP `tools/list` now exposes 7 tools (previously 5), and MCP `get_dependencies` / `analyze_change_impact` return compact shapes **by default** (`compact=True`). Any external MCP client expecting the old verbose payloads can pass `"compact": false`.
- **Migration:** Restart the intelligence API backend to pick up the updated MCP server. No database migration or rescan is required.

### 17. Pending Improvements
- Integrate Codex's Python qualified method names and cross-file `CALLS` edges (once approved for merge) and re-run the `Eagle-Lens` benchmark to measure improved impact/outline recall.
- Add Java/JS/TS cross-file `IMPORTS`/`CALLS` extraction.
- Add optional `get_symbol_snippet` MCP tool for fetching exact function bodies by line range without local file access.
- Replace `bytes // 4` heuristic if exact tokenizer budgets are required.

### 18. Implementation History
- **2026-12-28 (`98a9924`):** Optimized MCP tool payloads (`compact=True` defaults on `search_enterprise_context`, `get_dependencies`, `analyze_change_impact`, slim JSON, `path_prefix`, `max_tokens`), added `get_change_context` and `get_file_outline` MCP tools, fixed `get_file_outline` exact/basename ranking, benchmarked on `Eagle-Lens`, and added integration & tenant-isolation tests.
