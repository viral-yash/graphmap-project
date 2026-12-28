# GraphMap shared development workflow

These rules apply only to viral-yash/graphmap-project (ECIP). Keep read-only requests read-only.

## Before editing

Both Codex and Antigravity develop and push on dev. Leave main, codex and antigravity unchanged unless the user explicitly requests otherwise. Preserve uncommitted work. Never force push, reset shared history or discard another contributor's changes.

Check the remote, status and current branch. Fetch origin, switch safely to dev and fast-forward from origin/dev when possible. Review recent commits, the diff against origin/main, both shared documents, relevant requirements and architecture. Check for any new work on the former agent branches. Avoid duplicating changes. Obtain explicit approval for cross-branch merges or cherry-picks.

## Verification

Preserve tenant isolation, authorization, evidence quality and API compatibility. Add regression tests. For application changes run `python -m pytest -q tests` from the root and `npm run build` in frontend. Start the app, verify health, login and affected workflows. For indexing changes compare real scans on identical inputs. Record measured results, limitations and skipped checks. For documentation alone check paths, references and diffs.

## Shared handoff

Review staged changes for unintended files, secrets and generated output. Commit implementation first. Fetch again and reconcile concurrent origin/dev changes without overwriting them. Resolve conflicts preserving both agents' work and retest the combined result. Never force a rejected push.

Maintain exactly two living documents in place. Record UTC review time, baseline and implementation revisions, tests and limitations. Preserve useful history.
- [Changes since main](docs/changes-vs-main.md) tracks cumulative features, fixes, compatibility, migrations and risks.
- [Integration handoff](docs/integration-handoff.md) tracks contributions, overlaps, conflict resolutions, open issues and recommendations for each agent.

Commit documentation separately. Check the full diff, verify the branch is dev and push only with `git push origin HEAD:refs/heads/dev`. Verify remote revisions. Report commits, results, remaining risks, both documents and any verified preview.
