---
trigger: always_on
description: Always-on ECIP (viral-yash/graphmap-project) branch-isolated development and dev-integration workflow for Antigravity.
---

# ECIP Workspace Workflow Rule (Antigravity)

These rules apply **exclusively** to `viral-yash/graphmap-project` (ECIP — Enterprise Context Intelligence Platform). Do not apply them globally or to any other project.

> **Precedence:** This rule replaces the previous direct-to-`dev` workflow in `.agents/rules/ecip-workflow.md` and supersedes the conflicting direct-to-`dev` branch instructions in repository root `AGENTS.md` (which should remain aligned only when updated for both agents). Verification, tenant isolation, evidence quality, API compatibility, and living-document standards remain in effect.

## Branch Responsibilities

- `main`: Stable releases requiring **explicit user approval**. Never modify.
- `dev`: Shared integration branch. Never develop directly on `dev`.
- `codex`: Codex development branch. Never modify.
- `antigravity`: Antigravity dedicated development branch.

## Mandatory 13-Step Procedure for Every Development Task

1. **Fetch** the latest remote branches: `git fetch origin --prune`.
2. **Switch to `antigravity` and synchronize** it with the latest `origin/dev`:
   - `git status` (preserve any uncommitted user work)
   - `git switch antigravity`
   - Merge `origin/dev` into `antigravity` (fast-forward when possible).
3. **Implement** the assigned task **exclusively on `antigravity`**.
   - Review recent commits, `docs/changes-vs-main.md`, `docs/integration-handoff.md`, and Codex's latest work to avoid duplicates.
4. **Run, build, and test** the application and changes (`python -m pytest -q tests`, `npm.cmd run build` in `frontend`, plus health/login/affected-workflow checks and real-scan comparisons for indexing changes).
5. **Commit and push** implementation changes to `antigravity` (`origin/antigravity`).
6. **Fetch and merge** the latest `origin/dev` into `antigravity` again.
7. **Resolve conflicts** while preserving both agents' work (never discard another agent's changes).
8. **Retest** the combined changes after merging/conflict resolution.
9. **Update both shared living documents in place** (commit docs separately):
   - `docs/changes-vs-main.md`
   - `docs/integration-handoff.md`
   - Record UTC review time, baseline/implementation revisions, test results, conflicts, limitations, and recommendations for Codex.
10. **Push** the updated `antigravity` branch (`origin/antigravity`).
11. **Merge** the tested `antigravity` branch into `dev` and push `dev` (`origin/dev`).
12. **If `dev` changed concurrently**, fetch, merge `origin/dev` into `antigravity`, resolve conflicts, retest, update docs if needed, and retry pushing `dev`.
13. **Verify remote branches** (`git ls-remote --heads origin`) and report commits, test results, conflicts, docs, preview (if started), and confirmation that `main` and `codex` were untouched.

## Hard Safety Rules

- Never develop directly on `dev`.
- Never modify `codex` or `main` without explicit user approval.
- Never force push, reset shared history, or discard another agent's work.
- Do not integrate failing or unfinished changes into `dev`.
- Never commit secrets, local databases, or generated artifacts.
