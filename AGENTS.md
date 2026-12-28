# GraphMap shared development workflow

These rules apply only to viral-yash/graphmap-project (ECIP). Keep read-only requests read-only.

## Before editing

Codex works exclusively on `codex`. Antigravity works exclusively on `antigravity`. Use `dev` only for integrating tested work. Never develop directly on dev or modify the other agent's branch. Changes to main require explicit user approval. Preserve uncommitted work. Never force push, reset shared history or discard another contributor's changes.

Check remote, status and branch. Fetch origin, switch safely to your assigned branch, fast-forward from its remote when possible and merge origin/dev into it before editing. Review outstanding commits, the diff against origin/main, both shared documents and relevant requirements. Keep unrelated or unfinished work out of integration. Review the other agent's changes for overlap.

## Verification

Preserve tenant isolation, authorization, evidence quality and API compatibility. Add regression tests. For application changes run `python -m pytest -q tests` from the root and `npm run build` in frontend. Start the app, verify health, login and affected workflows. For indexing changes compare real scans on identical inputs. Record measured results, limitations and skipped checks. For documentation alone check paths, references and diffs.

## Shared handoff

Test on your assigned branch. Review staged changes for unintended files, secrets and generated output. Commit and push the implementation to your own remote branch first.

Fetch origin again and merge the latest origin/dev into your assigned branch. Resolve conflicts there, preserving both agents' work. Retest the combined changes using the checks above. Keep failing or unfinished changes out of dev.

Maintain exactly two living documents in place. Record UTC review time, baseline and implementation revisions, tests and limitations. Preserve useful history.
- [Changes since main](docs/changes-vs-main.md) tracks cumulative features, fixes, compatibility, migrations and risks.
- [Integration handoff](docs/integration-handoff.md) tracks contributions, overlaps, conflict resolutions, open issues and recommendations for each agent.

Commit documentation separately. Check the full diff and push your updated branch. Fetch again and confirm origin/dev is an ancestor of the tested commit. Fast-forward dev to that exact commit with a normal push from the verified agent branch using `git push origin HEAD:refs/heads/dev`. If dev advances or the push is rejected due to concurrent work, fetch, reconcile on your branch, retest, refresh both documents and push your branch before retrying. Never overwrite concurrent changes.

Verify remote revisions and report commits, results, remaining risks, both documents and any verified preview.
