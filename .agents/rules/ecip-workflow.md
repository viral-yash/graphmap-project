---
trigger: always_on
description: Always-on ECIP (viral-yash/graphmap-project) development workflow for Antigravity on branch antigravity.
---

# ECIP Workspace Workflow Rule (Antigravity)

- **Repository:** `viral-yash/graphmap-project` (`https://github.com/viral-yash/graphmap-project.git`)
- **Project / Local Workspace:** ECIP — Enterprise Context Intelligence Platform
- **Dedicated Development Branch:** `antigravity`

## Mandatory Rules for Every Development Task

1. **Fetch & Compare Branches First**
   - Always fetch the latest remote branches before making changes:
     - `git fetch origin --prune`
     - `git status`
     - `git branch -a`
     - `git switch antigravity`
     - `git pull --ff-only origin antigravity`
   - Compare all three branches (`main`, `codex`, `antigravity`):
     - `git diff origin/main origin/antigravity`
     - `git diff origin/codex origin/antigravity`
     - `git log --left-right --oneline origin/codex...origin/antigravity`

2. **Branch Isolation (Develop & Push Exclusively to `antigravity`)**
   - Perform all development, commits, and pushes exclusively on `antigravity` (`origin/antigravity`).
   - Never commit or push directly to `main` or `codex`.
   - Never merge, cherry-pick, force push, reset shared history, or discard existing work without explicit user approval.
   - Verify the current branch before editing and preserve all uncommitted user changes.

3. **Review Codex's Latest Changes & Documentation**
   - Inspect Codex's latest commits and documentation directly from `origin/codex`:
     - `git show origin/codex:docs/changes-vs-main.md`
     - `git show origin/codex:docs/changes-vs-antigravity.md`
   - Independently review Codex's code, architecture, tests, and results — do not assume correctness without verification.

4. **Collaborate Without Duplicate Work**
   - Check whether Codex already implemented a feature before building it.
   - Avoid unnecessary duplicate implementations; identify improvements and compatibility issues instead.
   - Preserve working functionality, tenant isolation, authorization, API contracts, and schemas.

5. **Run and Test the Application**
   - After every implementation, run relevant automated tests (`pytest -q tests`), frontend production build (`npm.cmd run build` when applicable), and real repository/API/MCP checks.
   - Never fabricate metrics; mark unmeasured values as `"Not measured"`.

6. **Maintain Exactly Two Living Comparison Documents**
   - Update these two permanent files in place after **every** implementation (do not create new per-task/per-date comparison files):
     - `docs/changes-vs-main.md`
     - `docs/changes-vs-codex.md`
   - Include implementation commit SHA, changes implemented, bugs fixed, test results, conflicts/compatibility, and concrete recommendations for Codex.

7. **Post-Development GitHub Procedure**
   - Review `git diff` and `git status` (no secrets, local DBs, or generated artifacts).
   - Commit implementation first, re-fetch remotes, update both comparison docs referencing the implementation SHA, commit docs separately, and push only to `origin/antigravity`.
   - Verify remote refs confirm `origin/main` and `origin/codex` remain untouched.
