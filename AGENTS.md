# GraphMap development workflow for Codex

Apply these instructions only to development work in viral-yash/graphmap-project (ECIP). Keep read-only requests read-only.

## Before editing

- Check the remote, branch and working tree. Preserve user changes. Fetch origin and safely switch to codex if needed. Update from origin/codex by fast-forward only.
- Work and push exclusively on codex. Leave main and antigravity untouched. Never force-push or discard work. Obtain explicit user approval before merging or cherry-picking between branches.
- Compare HEAD with both origin/main and origin/antigravity using git diff and git log --left-right. Review the README, relevant SRS and TADD sections, both local comparisons and Antigravity's latest code. Read its notes with `git show origin/antigravity:docs/changes-vs-main.md` and `git show origin/antigravity:docs/changes-vs-codex.md` when present. If missing, use the branch diff and note the gap.
- Check overlapping work, compatibility and conflict risks independently. Avoid duplicating completed features. When asked to continue development, prioritize a demonstrable gap and explain the choice.

## Implement and verify

Preserve tenant isolation, authorization, evidence quality and API compatibility. Add regression coverage for fixes. For application changes, run `python -m pytest -q tests` at the root and `npm run build` in frontend. Start the API and dashboard, verify health and login, and test affected workflows. For indexing changes, scan real code and compare results on identical inputs. Distinguish inferred links from verified behavior. Record observed results, limitations and skipped checks. For documentation alone, verify paths, branch references and the diff.

## Publish and hand off

1. Review the diff and staged files. Exclude secrets, databases, generated output and unrelated edits. Verify the branch and commit the implementation.
2. Fetch origin again and review changes on both comparison branches. Maintain exactly two comparison documents in this repository, updating each in place after every implementation. Preserve useful history. Include UTC review time, baseline and implementation SHAs, comparison links and validation results.
   - [Changes versus main](docs/changes-vs-main.md) covers cumulative features, fixes, affected files, architecture, API, schema, dependencies, migration, risks and remaining work as applicable.
   - [Antigravity handoff](docs/changes-vs-antigravity.md) covers branch-specific and shared features, file conflicts, compatibility, test differences, recommended integration order and next steps for each agent. Use feature and file tables when comparing alternatives.
3. Commit the two updated documents separately. Run `git diff --check` on the complete change range. Confirm the current branch is codex and push with `git push origin HEAD:refs/heads/codex`. Verify remote revisions and report concurrent changes.
4. Summarize what changed, tests and measured results, unresolved risks, branch status and next steps. Link the commits, both documents and any verified preview.
