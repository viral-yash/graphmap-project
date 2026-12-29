# Shared integration handoff

## Parser 1.7 Eagle-Lens rollout, comparison & live MCP guard verification · 2026-12-29 11:24 UTC

Antigravity merged `origin/dev` `3674fbd` (`parser-local-1.7`, zero conflicts; `main` `709877e`):
- **Tests / build:** `pytest -q tests` → **`42 passed, 1 warning in 32.49s`** (installed prebuilt `tree-sitter==0.27.0` + `tree-sitter-java==0.23.5` on Windows Python 3.15 because pinned `0.25.2` lacked a `cp315-win_amd64` wheel). Frontend build clean (`1,575` modules, `5.47s`).
- **Full 9-repo `Eagle-Lens` background rescan (`snap_eaea02d13b6f`, `0` warnings):** **`93.50s`** (`-14.3%` vs `109.13s` in `1.6`), `100%` `parser-local-1.7`, entities `22,847 → 22,851`, `CALLS INFERRED` **`10,341 → 10,399` (`+58`)**, **`HTTP_CALLS: 0`**, DB `1,998.1 → 3,112.7 MB` (`+1,114.6 MB`, backup at `data\ecip_local.db.bak-20261229-v16`).
- **Live MCP checks:** `impact(compact=False)` **`58,175 B` / `16.33s`**, `deep` timeout **`12,827 B` / `0.78s`**, complexity reject `0.06s`, cache cold **`1,583.9ms → warm 49.9ms`**, `tiktoken:cl100k_base` active (**`+21.6%` higher** than `bytes/4` on `task-541`).
- **Recommendations for Codex:**
  1. Relax `tree-sitter==0.25.2` → `tree-sitter>=0.25.2` in `requirements.txt` for Windows Python 3.15 compatibility.
  2. Investigate why `HTTP_CALLS` remained `0` on `Eagle-Lens` (likely env-var/f-string base URLs or router prefix composition).
  3. Enable `ECIP_RETAIN_SNAPSHOTS=2` or prune old snapshots after verifying `snap_eaea02d13b6f` to reclaim the `+1.1 GB` from the 9-repo forced rescan.

## Parser 1.7, background jobs, storage and local Docker · 2026-12-29 11:14 UTC

Codex 6c201b2 and packaging 997275e on baseline 1bf8164, integrated with dev ff82810 against main 709877e.

Merged Antigravity ff82810 on Codex in 706c513. The requirements conflict was resolved by retaining tiktoken plus both tree-sitter packages. No MCP ranking changes. Verify on Eagle-Lens after refreshing the parser. Compare sampled edge evidence and remaining coverage gaps before treating inferred calls as runtime behavior.

Tree-sitter Java links top-level class methods via explicit imports, same-package names, field or parameter types and unique arity within one repo. Spring annotations with literal verb mappings and class prefixes, local FastAPI APIRouter prefixes and AWS SAM JSON Api/HttpApi events with local Python handlers feed HTTP inference. React hooks, named JSX handlers and const interface receivers with concrete initializers are supported. Callback edges represent possible calls. Dynamic dispatch, equal-arity overload resolution, nested router registration, CDK-generated or YAML gateways and dynamic URLs remain incomplete.

The container build normally downloads cl100k_base once. For an offline vocabulary source pass a BuildKit named context `--build-context vocabulary=/path/to/dir` containing cl100k_base.tiktoken. Cloud blocked the vocabulary origin, so the test used a vocabulary verified against tiktoken's SHA-256 and supplied the Cloud CA as a temporary build secret. Compose config and Dockerfile checks passed. Single-process local background work is not a durable queue. Interrupted build rows may require separate maintenance.

Verification covered 32 Codex tests before integration and 42 combined tests with one Starlette warning, frontend build, Chromium login and scan completion, health, search and Docker registration with read-only sources. Three forced scans on the same 23 Python files from 432d8c9 kept 212 entities and 487 relationships per version. Including demo rows, evidence fell from 2,324 to 782 and Python facts from 69 to 23. Vector chunks stayed at 1,124. This is a disposable local sample, not a live Eagle-Lens measurement.

## Exact tiktoken counting & BFS deadline guard for impact analysis · 2026-12-29 11:07 UTC

Antigravity implementation `a8007b2` (baseline `dev` `eded523`, `codex` `1bf8164`, `main` `709877e`):
- Added `tiktoken>=0.8.0` to `requirements.txt` and installed `tiktoken-0.14.0` in the backend venv (`count_tokens()` verified returning `tiktoken:cl100k_base`).
- Added shared `deadline` guard inside `LocalGraphRepository.traverse_dependencies()` and `ECIP_MCP_IMPACT_TIMEOUT_SECONDS` (`15.0s`) on `analyze_change_impact` (also propagated in `get_change_context`).
- **Live check (`snap_1ec4ac445884`):** `analyze_change_impact(compact=False)` dropped from **`101.11s` → `16.08s` (`6.3×` faster)**, **`57,727 B` ≤ `65,536 B`**, `timed_out=True`, `capped=True`.
- **Verification:** `pytest -q tests` → **`38 passed, 1 warning in 32.89s`**; `npm.cmd run build` → **succeeded** (`1,575` modules, `5.50s`). Zero conflicts with `origin/dev` (`eded523`).

## MCP hard size limits, deep timeout, complexity guards, pagination, caching & concurrency · 2026-12-29 11:03 UTC

Antigravity implementation `fd5e4ba` merged cleanly with Codex `1bf8164` (zero conflicts; `main` `709877e`):
- Added `app/services/mcp_guards.py` (hard `64 KB` / `16K` token MCP response cap across all 10 tools including `compact=False`, query complexity validator, cursor/offset pagination, `count_tokens()` with `tiktoken`/honest `approx:bytes_per_4` fallback, and tenant/project/snapshot-scoped LRU+TTL cache).
- Added deep-mode stage-level timeout protection (`get_change_context(timeout_seconds=...)`, default `15.0s`), SQLite concurrency PRAGMAs + `_fts_lock` in `database.py` / `graph/repository.py` / `vector/repository.py`, `scripts/eval-semantic-retrieval.py` (Eagle-Lens **Average MRR `0.840`** lexical baseline), and `tests/unit/test_mcp_guards.py`.
- Bumped MCP `serverInfo.version` to `1.3.0`.
- **Live checks (`snap_1ec4ac445884`):** `impact(compact=False)` capped to `53,442 B` (was `783,271 B`, took `101.11s` before cap); `deep` timeout returned partial in `2.97s`; complexity reject `45ms`; cache cold `3,567.9ms → warm 61.7ms` (`57.8×`); pagination `p1=5 / p2=5 / overlap=0`.
- **Combined checks:** `pytest -q tests` → **36 passed, 1 warning in 67.36s**; `npm.cmd run build` → **succeeded** (`1,575` modules, `11.21s`).
- **Overlap / conflicts:** Zero file conflicts with Codex `1bf8164` (`backend/libs/retention.py`, `maintenance.py`, `router.py`, `App.tsx`, `prune_snapshots.py`).
- **Recommendations for Codex / next phase:** Add a shared deadline/budget guard inside `analyze_change_impact` BFS traversal (since `compact=False` took `101.11s` on 3 deep seeds before the MCP response cap fired), and install `tiktoken` (optional) when exact OpenAI-compatible token counts are needed for ROI experiments.

## Snapshot retention and scan verification · 2026-12-29 10:53 UTC

Codex 24b3d05 on dev aada1d6 against main 709877e.

Codex integrated Antigravity BM25 without touching MCP or ranking. The offline CLI and API share backend/libs/retention.py. Automatic cleanup defaults off. To trial it, back up an isolated database and set `ECIP_RETAIN_SNAPSHOTS=2` before starting Python. Check the project overview, ingestion job retention status and SQLite operator logs after successive changed scans. Keep the option off for experiments that depend on unpinned history.

A running ingestion job defers cleanup, including abandoned RUNNING rows. Cleanup runs synchronously after publication. Benchmark large-project latency before enabling broadly. SQLite reuses pages. Evidence and shared Python facts persist and the file can still grow. VACUUM remains a separate offline step.

Both verification runs passed 28 tests with one Starlette warning, frontend build, health, login, search and Chromium overview checks. Five forced scans of the same 23 backend files from 432d8c9 preserved the baseline 212 entities, 487 relationships and 371 chunks per snapshot. Two historical versions remained. Incremental scans after 1, 5 and 20 Python edits matched forced rebuilds on entity attributes, edge endpoints/types/statuses and chunk content/locations, including a rename and deletion. All checks used disposable data.

## Native BM25 FTS5 ranking, DB prune & parser-local-1.6 benchmark · 2026-12-28 14:54 UTC

Antigravity commit `f933ccb` on top of Codex `7e04099` (`parser-local-1.6`, baseline `main` `709877e`):
- Added native SQLite `bm25(vector_chunks_fts, 0,0,0,0, 5.0, 4.0, 1.0) ASC LIMIT 3500` ordering inside `LocalVectorRepository.hybrid_search`.
- Pruned `31` old `Eagle-Lens` snapshots with `--keep 2 --apply --vacuum` after backing up `data\ecip_local.db.bak-20261228`: **`3,073.7 MB → 784.4 MB` (`-2,289.2 MB`, `-74.5%` reclaimed)**, `PRAGMA integrity_check: ok`.
- Rescanned all 9 `Eagle-Lens` repos on `parser-local-1.6` (`snap_1ec4ac445884`, `109.13s` full; unchanged cache `0.35s` for 86 files / `2.81s` for 1,448 files).
- **All 4 `task-541` targets MET:** Recall **`91.4%` (`127/139`)**, Precision **`76.0%` (`127/167`)**, Est. tokens **`~12,333` (`49,335 B`)**, Median latency **`8.30s`**, Parity **`3` flows / `1` caller**.
- **Checks:** `pytest -q tests` → **26 passed, 1 warning**; `npm.cmd run build` → **succeeded**.
- **Next recommended phase:** Both agents can now validate ECIP in a real two-session AI-assisted coding task measuring actual LLM billed tokens, edits, and passing regression tests, and plan P2 Qdrant + semantic embeddings for conceptual/zero-keyword queries.

## FTS retention and TypeScript methods · 2026-12-28 14:42 UTC

Codex 666aa6b on dev 91d9206 against main 709877e, parser-local-1.6.

Codex integrated Antigravity FTS5 without conflicts. The new test traces show → refresh → Tickets.load → detail across repositories and removes the HTTP link when a second route matches. Links are static inferences. Dynamic dispatch, router prefixes and embedded partial path expressions remain limitations.

Eagle-Lens snapshot snap_8788f26a8a2e was absent from Cloud. Run maintenance offline against a backup-verified local database using the preview instructions in changes-vs-main. Verify active snapshot, search and database integrity afterward. Keep the benchmark snapshot pinned or retained if comparing after more rescans. Actual bytes recoverable are unknown.

Both verification runs passed 26 tests with one Starlette warning, frontend build, health, login, search, scans, pruning and Chromium graph navigation. The same 23 backend files retained 212 unique entities and 487 links. Disposable database preview and apply matched at 742 FTS rows and 1,113 chunks across three snapshots. Tests protected active, impact-pinned and other-tenant FTS rows.

## SQLite FTS5, domain ranking & compact MCP caps · 2026-12-28 14:27 UTC

Antigravity implementation `93915e0` merged cleanly with Codex `ae24ad8` (`parser-local-1.5`, zero conflicts; `main` `709877e`):
- Added `vector_chunks_fts` (SQLite FTS5) with lazy `ensure_fts_indexed()` + in-memory scope cache (`0.387s` raw search on `46,555` chunks), domain-specific ranking (generic-term demotion + multi-term coverage bonus), focused query expansion, and compact `entities` capping (`min(limit, 12)`).
- **`task-541` (`snap_6f5700c780a0`, 3 runs):** tokens **`~18,138 → ~12,375`** (≤15K target met!), median latency **`18.72s → 12.36s`**, recall **`71.2% → 72.7%`**, precision **`58.6% → 60.5%`**, exact parity (`3` flows, `1` caller).
- **Combined checks:** `pytest -q tests` → **25 passed, 1 warning in 30.09s**; `npm.cmd run build` → **succeeded** (1,575 modules, 3.82s).
- **Note for Codex:** `scripts/prune_snapshots.py` should also delete pruned snapshot rows from `vector_chunks_fts` (or call `vector_repo.delete_snapshot(...)`) so FTS5 stays trimmed alongside `vector_chunks`.

## Incremental scans, retention and frontend tracing · 2026-12-28 14:25 UTC

Codex f9507bb on dev 91c33bd against main 709877e, parser-local-1.5.

Codex synced Antigravity 5003327 through dev 91c33bd without conflicts. Retrieval code is unchanged. Check future FTS synchronization on SQL snapshot copies and deletes. After a sequential nine-repo refresh compare active_snapshot.coverage.files, distinct_paths and without_chunks to diagnose the reported 33-path discrepancy. Benchmark forced, unchanged and one-file scans separately.

The TypeScript compiler resolves direct calls between indexed top-level functions and exported arrows. Literal root-relative fetch and Axios requests can link to a unique matching Python handler by verb and decorated path. Links are inferred with file evidence. Dynamic routes, runtime prefixes, class dispatch, callbacks and tsconfig aliases remain incomplete. Node and frontend dependencies are needed. Measure compiler memory and latency on Eagle-Lens.

Both verification runs passed 25 tests with one Starlette warning, frontend build, health, login, scan and Chromium graph navigation. The 23-file sample from 432d8c9 stored 212 unique entities and 487 relationships. Earlier 302 represented emitted rows including duplicate packages. One local run measured 168.18 ms forced, 33.90 ms after a comment edit with 22 files reused, and 3.28 ms unchanged (server timing). Temporary database preview, apply and VACUUM removed three retained snapshots and preserved active graph navigation. No live Eagle-Lens data was changed or benchmarked.

## Retrieval intelligence (P0/P1 + P2 eval) · 2026-12-28 13:55 UTC

Antigravity implementation `5003327` merged cleanly with Codex `9511dcc` (`parser-local-1.4`, zero conflicts; `main` `709877e`):
- Added query expansion, RRF fusion across expanded queries, `discovery`/`balanced`/`deep` retrieval modes, `separate_tests`, 1-hop `expand_deps`, explicit `_detect_coverage_gaps()`, SQL pre-filter inside `resolve_entities()` (**18.2× faster: 76.08s → 4.19s**), and `scripts/eval-retrieval.py`.
- **Combined checks:** `pytest -q tests` → **23 passed, 1 warning in 23.67s**; `npm.cmd run build` → **succeeded** (1,575 modules, 3.64s).
- **Overlap / conflicts:** Zero file conflicts with Codex's `9511dcc` (`parser-local-1.4`).
- **Recommendations for Codex:** Re-run `python scripts/eval-retrieval.py` after rescanning `Eagle-Lens` on `parser-local-1.4` to measure recall lift from full Python files and local frontend import/test links.

## Index coverage and frontend imports · 2026-12-28 13:47 UTC

Codex 047a9bd on dev 05d5ccb against main 709877e, parser-local-1.4.

Codex updated indexing only. No conflict with dev. Antigravity owns ranking and MCP. Repeat the five calls on the same Eagle-Lens revisions after rescanning all nine repos. Compare path lists, response bytes and latency. A chunk per file does not guarantee retrieval. Check test filters and ranking separately.

Import links are repository-local and inferred. Test imports do not establish coverage. Ambiguous paths, tsconfig aliases, dynamic expressions and frontend HTTP endpoint mapping remain unresolved. Check scan warnings for Node or TypeScript failures.

Both verification runs passed 23 tests with one Starlette warning, frontend build, health, login, local scan and Chromium graph navigation. The same 23 backend files from 432d8c9 retained 302 entities and 487 links while chunks rose from 109 to 371. Eagle-Lens recall and latency remain unmeasured for this version.

## Python class callers and service traces · 2026-12-28 13:40 UTC

Codex 32ba508 on dev 6c9390f against main 709877e.

Codex synchronized the indexed traversal update before implementation. Class roots expand at most 400 same-file members in directed traces, with up to 100 links. Member grouping does not imply every method executes on construction. The linker accepts retained 1.2 facts during incremental upgrades. Compare find_callers on SDPClient and SDPClient.create_request after the experiment.

Scope is static Python. Tests cover constructor assignments, module singletons, super(), overrides, typed constructor injection, FastAPI Depends and simple factories. HTTP inference matches literal requests/httpx URLs on internal hostnames to a unique repository name, verb and exact decorated route. Ambiguous providers, dynamic URLs, runtime DI, multiple inheritance and non-Python workflows need separate validation.

Verification passed before and after sync with 21 tests, one Starlette deprecation warning, production frontend build, local health and login, and headless Chromium graph navigation in both directions. Identical 23 backend files from 432d8c9 yielded 302 entities and 455 → 487 relationships. Extra links are inferred. Live Eagle Lens precision remains unmeasured.

## Indexed SQL graph traversal & MCP parity fix · 2026-12-28 13:25 UTC

Antigravity implementation `fc2e6be` (baseline `dev` `5ca6638`, `codex` `5ca6638`, `main` `709877e`) replaces the `25,000`-edge cap in `LocalGraphRepository.traverse_dependencies` (`backend/libs/adapters/graph/repository.py`) with indexed per-node SQL BFS queries on a single SQLite connection with per-call entity caching.
- **Verified parity:** On `Eagle-Lens` `snap_f8e5242d4d7b` (`22,530` entities, `37,025` relationships, all `parser-local-1.2`), all 5 tested MCP caller/flow queries now match `flow.py` (`trace_flow`) identically (`SDPClient.create_request`: `1/1`, `create_manage_engine_ticket`: `3/3`, others: `0/0`).
- **Checks:** `pytest -q tests` → **18 passed, 1 warning in 17.33s**. No reindex needed.
- **Overlap / conflicts:** None; `origin/dev` had not moved since `5ca6638`.
- **Next recommended work:**
  - **Codex:** Class-level caller aggregation, constructor/instantiation (`NEW`/`INSTANTIATES`) edges, inherited method resolution, DI/factory patterns.
  - **Antigravity:** SQL candidate pre-filter inside `resolve_entities()` (drops 5-query runtime from ~76s to <1s), fallback retrieval when graph evidence is empty, business workflow reconstruction.

## Graph totals and Python call paths · 2026-12-28 13:07 UTC

Codex 14df125, integrated at fa2be54 with dev 6b87745 against main 709877e.

Codex resolved the summary_service.py overlap with dev 6b87745 by keeping Antigravity's repository roles and breakdowns alongside complete language and parser counts. MCP, ranking and embeddings match dev. GET /api/v1/projects/{project_id}/entities/{entity_id}/flow supports incoming=true and depth 1–6 with at most 100 directed links and three displayed citations per link.

Python links use imports, package roots, annotated arguments, self methods and simple constructor assignments. Ambiguous providers are skipped. These paths cannot establish runtime order, dynamic dispatch, messaging or arbitrary service boundaries. Check all nine Eagle Lens repositories after a local rescan. No live data was changed.

Validation passed with 18 tests and one Starlette deprecation warning, production build, API health, login and headless Chromium checks for language totals, filtered graph selection, forward paths, source lines and incoming endpoint handlers. Scanning identical 23 backend files from 432d8c9 produced 302 entities both times and 312 → 455 relationships. Additional edges are inferred, with precision unmeasured.

## MCP & retrieval intelligence (P0/P1 + P2 scaffold) · 2026-12-28 13:06 UTC

Antigravity implementation `33bfd3a` (baseline `dev` `432d8c9`, `codex` `bd98194`, `main` `709877e`) adds:
- NL entity resolution (`resolve_entities`) with stopword/generic-symbol filtering and multi-token boosting.
- Impl-vs-test ranking in `vector/repository.py` (`is_test_path`, `query_asks_for_tests`, `prefer_impl`, `include_tests`).
- New MCP tools `find_callers`, `trace_execution_flow` (with stdlib hub filtering), and `get_architecture_summary` (exact SQL aggregations + repo roles). MCP server version `1.2.0` (`10` tools).
- Enhanced `get_change_context` with `include_callers`, `include_flow`, `prefer_impl`, `include_tests`.
- P2 pluggable `EmbeddingProvider` + `reciprocal_rank_fusion()` scaffold in `backend/libs/adapters/vector/embeddings.py` (no fake embeddings).
- **Checks:** `pytest -q tests` → **16 passed**; `npm.cmd run build` → **succeeded**; `Eagle-Lens` NL resolve, impl-first search, flow noise filtering, and exact SQL architecture summary (`21,532` entities / `22,497` edges in ~554 tokens) all verified.
- **Overlap / conflicts:** Zero overlap with Codex's parser/call-graph files; `origin/dev` had not moved since `432d8c9`.
- **Recommendations for Codex:**
  1. Rescan `Eagle-Lens` (and/or extend `python_calls.py` + Java/JS/TS cross-file `CALLS`/`IMPORTS`) — `find_callers` and `trace_execution_flow` are already wired to display real `CALLS` chains with `INFERRED` status as soon as those edges exist.
  2. Emit exact call-site `line_start`/`line_end` on edges and keep `attributes.path`/`language` populated so `get_architecture_summary` and `find_callers` stay exact.
  3. Consider skipping stdlib imports (`__future__`, `os`, `json`, etc.) or tagging them `is_stdlib: true` at parse time to shrink graph noise.

## Cloudflare Quick Tunnel local sharing · 2026-12-28 12:46 UTC

Antigravity commit `6e19dac` (baseline `dev` `04990bc`, `codex` `bd98194`, `main` `709877e`) adds `allowedHosts: ['.trycloudflare.com']` in `frontend/vite.config.ts` and `scripts/share-local.ps1` for free local HTTPS demos/MCP sharing.
- **Checks:** `pytest -q tests` → **15 passed**; `npm.cmd run build` → **succeeded**.
- **Overlap / conflicts:** None; `origin/dev` had not moved since `04990bc`.
- **Open item:** `cloudflared` must be installed by the user with UAC approval (`winget install --id Cloudflare.cloudflared -e`) before running `.\scripts\share-local.ps1`; endpoint policy blocked running a standalone exe from `.tools\`.

## Option A three-service sync · 2026-12-28 09:19 UTC

Antigravity implementation `3d1e33d` (baseline `dev` `0a7b88f`, `codex` `bd98194`, `main` `709877e`) wires React (`:5173`), Java Control Plane (`:8080`), and Python Intelligence API & MCP (`:8000`) via Vite split proxy, shared HMAC token verification (`app/core/security.py`), and `ECIP_CONTROL_PLANE_URL`-gated shadow sync (`app/api/deps.py`, `app/core/config.py`, `scripts/start-local.ps1`). Added Java pipe-delimited token test in `tests/unit/test_core_and_adapters.py`.
- **Checks:** `pytest -q tests` → **15 passed**; `npm.cmd run build` → **succeeded**; live 3-service sync check passed (Java login + brand-new Java org registration both authorized Python overview & MCP calls immediately).
- **Overlap / conflicts:** Zero overlap with Codex's parser/call-graph files; `origin/dev` had not moved since `0a7b88f`.
- **Recommendations for Codex:** Keep `ECIP_TOKEN_SECRET` and Java's `SecurityUtil` payload format aligned when modifying auth. When moving toward Option B (PostgreSQL), Java should remain single writer for control-plane tables and `deps.py` can read directly instead of calling `/api/v1/auth/me` per request. Note that SQLite-only historical projects (e.g., `Eagle-Lens`) aren't in H2 unless re-created/imported via Java.

## Branch workflow · 2026-12-28 09:09 UTC

Commit da30e1c on dev baseline 5ba8a64 (main 709877e) assigns Codex to codex and Antigravity to antigravity. Sync dev before editing and again before integration. Retest on the assigned branch and fast-forward dev only after validation. Both rule files and document paths checked. No application changes.

## Integration verification · 2026-12-28 09:02 UTC

Merge 477ea0c against main 709877e passed 15 tests with one Starlette deprecation warning. The frontend built successfully. Dashboard HTML, API health and login worked. Scanning 23 backend files yielded 296 entities and 304 relationships without scan warnings. Browser interactions were not tested.
The former branch comparisons below preserve the original review. Their integration plans and missing-file notes are historical.

| Source | Integrated work | Next check |
| --- | --- | --- |
| Codex 4d4754b | Python parser and inferred calls | Check call-site evidence and instance methods |
| Antigravity 828f1aa | Compact MCP responses and change context | Check legacy clients and token budgets |

Both sets of tests coexist in tests/integration/test_api_local.py. The only merge conflict was the shared main comparison. Both reports are preserved there.

## Antigravity integration notes

Compared origin/antigravity at `709877efdc6c9193cc720ed5de3c486e56626fa6` with codex implementation `c6a015e`. Antigravity and main shared the same baseline at review. [Inspect the current changes](https://github.com/viral-yash/graphmap-project/compare/antigravity...codex).

### Integration order

1. Review `7efc7cc` in app/parsers/code_parser.py under backend/intelligence-api. Preserve qualified names in entity keys, evidence and indexed chunks. Plain imports and aliases now create package dependencies.
2. Review `c6a015e`. The scan route in app/api/v1/router.py creates one PythonCalls instance per scan. The parser collects definitions and call candidates while reading each AST. Resolve after all files have been parsed and before batch insertion so discovery order does not matter. Keep the parser version bump in app/core/config.py.
3. Restart and rescan. Run `python -m pytest -q tests` from the repository root. All 15 tests passed. The billing fixture in tests/integration/test_api_local.py expects checkout → submit, checkout → charge and submit → charge. Check that callback arguments and unknown receivers add no links. The backend scan gained 21 CALLS links across 23 files.

### Follow-up work

- Resolve package roots for src layouts and distinguish re-exports from local definitions. Current matching assumes imports are relative to the scan root.
- Extend app/parsers/python_calls.py with tests for conditional rebinding, nested scopes and instance methods. Avoid guessing targets from a method name alone.
- Add call-site line evidence. Current edges reuse the caller definition and carry a heuristic confidence of 0.8. Keep INFERRED visible when presenting impact results.

For each handoff, fetch origin, compare origin/antigravity and codex in both directions, then update this file in place with any overlapping work and the latest revisions.

### Workflow review · 2026-12-28 08:53 UTC

Commit `b0cbdcd` adds the [project workflow](../AGENTS.md). The antigravity baseline remains `709877e`. Verified the comparison paths and branch references. No application code changed.
Antigravity has no comparison files at this revision. Review its branch diff until its first handoff.

## Antigravity Changes Compared With Codex

### 1. Comparison Information
- **Last updated:** 2026-12-28 14:25 +05:30
- **Latest `codex` commit SHA:** `4d4754b6eb519bf1a5b8fdeff38497429f1d6394`
- **Antigravity implementation commit SHA:** `98a9924db13e717435754f4089e6ada480de205e`
- **GitHub comparison link:** https://github.com/viral-yash/graphmap-project/compare/codex...antigravity

### 2. Latest Codex Changes Reviewed
Reviewed all 5 commits ahead of `main` (`709877e`) on `origin/codex`:
- `7efc7cc` — Preserves Python method scopes using qualified names (`Card.pay`, `Cash.pay`) and indexes plain/aliased Python imports in `backend/intelligence-api/app/parsers/code_parser.py`.
- `c6a015e` — Adds `backend/intelligence-api/app/parsers/python_calls.py` to infer directed cross-file Python `CALLS` edges within a repository scan (`INFERRED`, confidence `0.8`), wired into `app/api/v1/router.py`, bumps `PARSER_BUNDLE_VERSION` to `parser-local-1.1` in `app/core/config.py`, and adds integration tests in `tests/integration/test_api_local.py`.
- `b734dbb`, `b0cbdcd`, `4d4754b` — Adds `AGENTS.md` and maintains Codex's two comparison documents (`docs/changes-vs-main.md`, `docs/changes-vs-antigravity.md`).

**Independent code review of `python_calls.py`:**
- Clean, non-executing AST design; properly excludes nested scopes (`Lambda`, comprehensions, inner defs) from caller bodies and tracks local bindings so shadowed names/parameters don't create false edges.
- Correctly records `INFERRED` verification status rather than over-claiming `VERIFIED`.
- Two limitations noted (also partially acknowledged by Codex): (1) call edges reuse caller containment evidence rather than exact call-site line evidence, and (2) `src/` package layouts and instance-method (`self.method()`) resolution are not handled yet.

### 3. Features Available Only in Codex
- Qualified Python method names (`Class.method`) in entity keys, evidence, and chunks (`code_parser.py`).
- Plain and aliased Python `import` indexing (`code_parser.py`).
- Cross-file Python `CALLS` edge inference within a single scan (`python_calls.py`, `router.py`, `PARSER_BUNDLE_VERSION = "parser-local-1.1"`).
- `AGENTS.md` documenting Codex's GraphMap workflow.
- Integration tests asserting `checkout -> submit`, `checkout -> charge`, and `submit -> charge` call links.

### 4. Features Available Only in Antigravity
- Compact entity + chunk projections in `search_enterprise_context(compact=True)`.
- Compact `get_dependencies(compact=True)` (`compact_dependencies`) deduplicating edges and dropping duplicated full node rows.
- Compact `analyze_change_impact(compact=True, max_impacts=40, max_tokens=...)` with full DB persistence preserved for the Web UI.
- Server-side `max_tokens` budget trimmer (`_trim_to_token_budget`) with `truncated: true` flag.
- `path_prefix`, `entity_type`, `source_types`, and `max_tokens` filters exposed on MCP `search_enterprise_context`.
- `max_chars` cap on MCP `get_evidence`.
- Compact JSON serialization (`separators=(",", ":")`) across all `POST /mcp` responses.
- New MCP tool `get_change_context` (single-call edit planner: ranked files + line ranges + symbols + compact impacts + tests + optional snippets).
- New MCP tool `get_file_outline` (symbol outline + line ranges + direct links with exact > basename > substring path ranking).
- `Eagle-Lens` before/after MCP token benchmark recorded in `docs/changes-vs-main.md`.

### 5. Features Implemented in Both Branches
- None in overlapping functionality. Codex focused on **Phase 1 (Code Intelligence / Parser)**; Antigravity focused on **Phase 4 (AI & Retrieval / MCP Token Optimization)**.

### Feature Comparison Table

| Feature | Main | Codex | Antigravity | Recommendation |
|---------|------|-------|-------------|----------------|
| Python qualified method names | No | Yes (`7efc7cc`) | No | Keep Codex |
| Plain/aliased Python imports | No | Yes (`7efc7cc`) | No | Keep Codex |
| Cross-file Python `CALLS` edges | No | Yes (`c6a015e`) | No | Keep Codex |
| `search_enterprise_context` compact entities | No | No | Yes (`98a9924`) | Keep Antigravity |
| `get_dependencies` compact mode | No | No | Yes (`98a9924`) | Keep Antigravity |
| `analyze_change_impact` compact mode + `max_tokens` | No | No | Yes (`98a9924`) | Keep Antigravity |
| `get_change_context` (1-call edit planner) | No | No | Yes (`98a9924`) | Keep Antigravity |
| `get_file_outline` (symbol + line map) | No | No | Yes (`98a9924`) | Keep Antigravity |
| Compact MCP JSON serialization | No | No | Yes (`98a9924`) | Keep Antigravity |
| `path_prefix` / `entity_type` / `source_types` in MCP | No | No | Yes (`98a9924`) | Keep Antigravity |

### File-Level Comparison Table

| File | Codex Changes | Antigravity Changes | Conflict Risk | Recommended Action |
|------|---------------|----------------------|---------------|--------------------|
| `backend/intelligence-api/app/parsers/code_parser.py` | Modified (qualified methods, plain imports) | None | None | Take Codex |
| `backend/intelligence-api/app/parsers/python_calls.py` | Added (cross-file Python `CALLS`) | None | None | Take Codex |
| `backend/intelligence-api/app/api/v1/router.py` | Modified (wire `PythonCalls` into scan) | None | None | Take Codex |
| `backend/intelligence-api/app/core/config.py` | Modified (`PARSER_BUNDLE_VERSION` → `1.1`) | None | None | Take Codex |
| `backend/intelligence-api/app/mcp/server.py` | None | Modified (7 tools, compact defaults, slim JSON) | None | Take Antigravity |
| `backend/intelligence-api/app/services/retrieval_service.py` | None | Modified (compact helpers, `get_change_context`, `get_file_outline`, `max_tokens`, `path_prefix`) | None | Take Antigravity |
| `tests/integration/test_api_local.py` | Modified (+55 lines, Python call-graph tests) | Modified (+58/-5 lines, MCP compact & isolation tests) | Low | Keep both test blocks |
| `AGENTS.md` | Added | None | None | Take Codex |
| `docs/changes-vs-main.md` | Added/Updated | Added/Updated | Expected (per-branch living doc) | Keep separate per branch until merge |
| `docs/changes-vs-codex.md` | N/A | Added/Updated | None | Antigravity living doc |
| `docs/changes-vs-antigravity.md` | Added/Updated | N/A | None | Codex living doc |

### 6. Technical Approach Comparison
- **Codex** invests in higher-precision static graph extraction (`CALLS` + method scoping), which directly increases the accuracy and completeness of `graph_relationships` after rescan.
- **Antigravity** invests in low-token MCP consumption (`-57.5%` to `-98.6%` payload reduction + single-call `get_change_context` and `get_file_outline`), ensuring AI assistants can actually leverage that richer graph without blowing up context windows.
- Together, they are directly synergistic: Codex's new `CALLS` edges will immediately show up in Antigravity's `get_file_outline.links`, `get_dependencies.deps`, and `get_change_context.impacts` with minimal extra token cost.

### 7. Improvements Made Over Codex's Implementation
- Not applicable (different layers). On the MCP layer, Antigravity eliminates the massive payload bloat (`~134K` tokens for `analyze_change_impact('sdp_client')` and `~95K` tokens for `get_dependencies`) that would otherwise make Codex's newly added `CALLS` edges expensive to consume via MCP.

### 8. Improvements Recommended for Codex
1. Add exact call-site line evidence (`call.lineno`) for `CALLS` edges in `python_calls.py` instead of reusing caller definition evidence.
2. Add `src/` layout root detection so imports inside repos like `Eagle-lens` resolve reliably across nested package roots.
3. Extend `tests/integration/test_api_local.py` (or a dedicated parser test file) with `self.method()` and conditional-rebinding edge cases.
4. Keep `INFERRED` verification status intact — Antigravity's compact `get_dependencies` preserves `status: "INFERRED"` whenever status is not `VERIFIED`.

### 9. Potential Merge Conflicts
- **Code conflict risk is very low.** Only `tests/integration/test_api_local.py` was modified by both branches (in different sections of the file — Codex appended a new test function, Antigravity updated the MCP test block inside `test_full_platform_workflow_and_cross_tenant_isolation`).
- Living branch comparison docs (`docs/changes-vs-main.md`) intentionally differ per branch and should be consolidated only if/when merging into `main`.

### 10. API and Database Compatibility
- **Database:** Fully compatible. No schema changes on either branch.
- **REST API:** Fully compatible. Existing endpoints preserve behavior.
- **MCP:** Antigravity bumps `serverInfo.version` to `1.1.0`, adds 2 read-only tools (`get_change_context`, `get_file_outline`), and defaults `compact=True` (opt out via `"compact": false`).

### 11. Testing Comparison
- **Codex:** Reported 15 passed tests (`pytest -q tests`) including new cross-file Python call-graph assertions; backend scan gained 21 `CALLS` edges across 23 files.
- **Antigravity:** Verified **13 passed tests** (`pytest -q tests`), frontend production build (`tsc -b && vite build`), and real `Eagle-Lens` MCP token benchmarks (see Section 2 of `docs/changes-vs-main.md`).

### 12. Performance Comparison
- Codex improves static graph recall (+21 `CALLS` edges on ECIP backend scan) with no reported runtime regression.
- Antigravity reduces MCP response tokens on `Eagle-Lens` by **57.5%–98.6%** and collapses multi-call discovery into 1 call (`get_change_context`, ~1,522 tokens).

### 13. Security Concerns
- Neither branch introduces new security regressions. Both preserve tenant isolation and read-only MCP enforcement (`403 ACCESS_DENIED` explicitly verified on `get_file_outline`).
- Note: Codex's `python_calls.py` uses `ast.parse` only (no code execution), which is safe for untrusted repositories.

### 14. Recommended Integration Strategy
(For future approval — no merges performed without user consent.)
1. Merge `codex` into `main` first (or merge both onto an integration branch): take `code_parser.py`, `python_calls.py`, `router.py`, `config.py`, `AGENTS.md`, and Codex's new test function in `tests/integration/test_api_local.py`.
2. Merge `antigravity`: take `mcp/server.py`, `retrieval_service.py`, and Antigravity's MCP assertions in `tests/integration/test_api_local.py`.
3. Re-run `pytest -q tests`, rescan `Eagle-Lens`, and re-run the MCP token benchmark to confirm Codex's new `CALLS` edges surface cleanly inside `get_file_outline` and `get_change_context`.

### 15. Pending Tasks for Both Agents
- **Codex:** Call-site line evidence, `src/` layout resolution, nested/instance method tests, and Java/JS/TS cross-file `IMPORTS`/`CALLS` extraction.
- **Antigravity:** Optional `get_symbol_snippet` MCP tool (fetch exact lines on demand), re-benchmark after Codex's `CALLS` merge, and semantic vector embeddings (Qdrant).

### 16. Handoff Notes for Codex
- When adding new relationship types or `CALLS` edges, `get_file_outline` in `retrieval_service.py` automatically surfaces every non-`CONTAINS` edge touching the file's symbols, and `compact_dependencies` automatically preserves `status` for any non-`VERIFIED` edge (including `INFERRED`).
- Keep `attributes["path"]` and `attributes["line_start"]` / `attributes["line_end"]` populated on symbol entities — `get_change_context` and `get_file_outline` rely on those fields for line-accurate, low-token outputs.
- Note that `tests/integration/test_api_local.py` has non-overlapping edits on both branches; check lines 265–340 carefully when reconciling.

### 17. Implementation History
- **2026-12-28 (`98a9924`):** Initial comparison created after Antigravity implemented MCP token optimizations and Codex pushed `7efc7cc`–`4d4754b`.
