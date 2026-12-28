# Codex changes since main

Compared origin/main at `709877efdc6c9193cc720ed5de3c486e56626fa6` with codex implementation `c6a015e`. [Review the current diff](https://github.com/viral-yash/graphmap-project/compare/main...codex).

## What changes for users

- `7efc7cc` indexes plain and aliased Python imports once per module per file. Qualified names distinguish methods such as Card.pay and Cash.pay. Saved references to the old method IDs may need updating.
- `c6a015e` adds directed CALLS links from functions and methods to top-level Python functions within a repository scan. Repeated calls produce one link per pair. The scanner records caller evidence and labels links INFERRED. Graph traversal can now reach additional candidates for impact review.

Restart the backend and rescan existing repositories. Historical snapshots retain the previous parser output. Use the Python package parent as the scan root for absolute imports.

## Verification

Run `python -m pytest -q tests` from the repository root with backend requirements installed. All 15 tests passed. Scanning backend/intelligence-api/app with both parsers on the same 23 files yielded 263 relationships before and 284 after. The 21 additional links are static predictions. Dynamic dispatch, cross-repository calls and runtime behavior remain unverified.

Refresh this file in place after fetching origin/main and reviewing the changes against codex. Record the new baseline and implementation revisions.

## Workflow review · 2026-12-28 08:53 UTC

Commit `b0cbdcd` adds the [project workflow](../AGENTS.md). The main baseline remains `709877e`. Verified the comparison paths and branch references. No application code changed.
