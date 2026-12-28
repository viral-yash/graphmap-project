# Antigravity integration notes

Compared origin/antigravity at `709877efdc6c9193cc720ed5de3c486e56626fa6` with codex implementation `c6a015e`. Antigravity and main shared the same baseline at review. [Inspect the current changes](https://github.com/viral-yash/graphmap-project/compare/antigravity...codex).

## Integration order

1. Review `7efc7cc` in app/parsers/code_parser.py under backend/intelligence-api. Preserve qualified names in entity keys, evidence and indexed chunks. Plain imports and aliases now create package dependencies.
2. Review `c6a015e`. The scan route in app/api/v1/router.py creates one PythonCalls instance per scan. The parser collects definitions and call candidates while reading each AST. Resolve after all files have been parsed and before batch insertion so discovery order does not matter. Keep the parser version bump in app/core/config.py.
3. Restart and rescan. Run `python -m pytest -q tests` from the repository root. All 15 tests passed. The billing fixture in tests/integration/test_api_local.py expects checkout → submit, checkout → charge and submit → charge. Check that callback arguments and unknown receivers add no links. The backend scan gained 21 CALLS links across 23 files.

## Follow-up work

- Resolve package roots for src layouts and distinguish re-exports from local definitions. Current matching assumes imports are relative to the scan root.
- Extend app/parsers/python_calls.py with tests for conditional rebinding, nested scopes and instance methods. Avoid guessing targets from a method name alone.
- Add call-site line evidence. Current edges reuse the caller definition and carry a heuristic confidence of 0.8. Keep INFERRED visible when presenting impact results.

For each handoff, fetch origin, compare origin/antigravity and codex in both directions, then update this file in place with any overlapping work and the latest revisions.

## Workflow review · 2026-12-28 08:53 UTC

Commit `b0cbdcd` adds the [project workflow](../AGENTS.md). The antigravity baseline remains `709877e`. Verified the comparison paths and branch references. No application code changed.
Antigravity has no comparison files at this revision. Review its branch diff until its first handoff.
