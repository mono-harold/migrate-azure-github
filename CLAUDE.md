# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Important: Never run scripts automatically. Always wait for the user to explicitly ask.

## Running the Tool

All commands run from the `migration/` directory using `python3` (not `python`):

```bash
python3 main.py --all                # Run all migrations (repo → issues → PRs)
python3 main.py --migrate-repo       # Mirror git repository only
python3 main.py --migrate-issues     # Migrate work items to GitHub issues
python3 main.py --migrate-prs        # Migrate active pull requests
python3 main.py --verify             # Post-migration verification
python3 main.py --fix-images         # Re-upload images and patch issue bodies
```

CLI overrides: `--azure-org`, `--azure-project`, `--azure-repo`, `--github-owner`, `--github-repo`

## Dependencies

Install with: `pip install -r requirements.txt`

Direct dependencies: `python-dotenv`, `requests`, `markdownify`

## Architecture

```
main.py (CLI entry point, arg parsing, orchestration, timestamps)
  ├── config.py          — Loads .env, exposes config vars
  ├── azure_client.py    — Azure DevOps REST API (work items, PRs, attachments, iterations)
  ├── github_client.py   — GitHub REST + GraphQL API (issues, PRs, images, issue types, sub-issues)
  ├── migrate_repo.py    — git clone --mirror → strips PR refs → git push --mirror
  ├── migrate_issues.py  — Work items → issues (HTML→MD, images, types, milestones, labels, comments, relations)
  ├── migrate_prs.py     — Active PRs → GitHub PRs (branch mapping, comment threads)
  └── verify.py          — Post-migration verification (issues, images, relations, PRs)
```

**Execution order matters:** repo must run before PRs (branches must exist on GitHub). `--all` handles this automatically.

**State management:** State files are stored in `migration/state/`, one per Azure/GitHub repo pair (e.g., `state/myorg_myproject_myrepo__ghowner_ghrepo.json`). The path is resolved lazily via `config.get_state_file()` so CLI overrides are respected. Each file tracks `work_items`, `milestones`, `pull_requests`, `uploaded_images`, and `relations` for idempotency. Safe to re-run — already-migrated items are skipped. To force re-migration, delete the relevant key from the state file.

**Work item filtering:** Only work items with Git artifact links pointing to the target repository are migrated. Unassigned items are written to a separate JSON file for reference.

**Image migration:** Azure DevOps attachment URLs (authenticated, not publicly accessible) are downloaded and re-uploaded to `.github/images/{work_item_id}/` in the GitHub repo via the Contents API. URLs in issue bodies/comments are rewritten to point to GitHub.

**Issue type mapping** (Azure DevOps → GitHub, via GraphQL `updateIssue` mutation):
- Bug → Bug, Task → Task, Feature → Feature (exact)
- Epic → Feature, User Story → Feature, Issue → Task (closest fit)

**Relation migration** (second pass of issue migration):
- Parent→Child → GitHub sub-issues via GraphQL `addSubIssue`
- Related links → comments referencing the related GitHub issue
- Artifact links (commits, PRs, branches) → comments on the corresponding GitHub issue
- PR artifact links are deferred if the PR hasn't been migrated yet — re-running picks them up
- State key format: `"{work_item_id}~artifact~{type}~{value}"`

**Mirror directories:** Stored under `migration/mirrors/{project}_{repo}.git`, one per Azure project/repo pair.

**Timestamps:** Start and end times with elapsed duration are logged to help estimate rate limit reset windows.

**Both API clients** use retry logic with exponential backoff for 429/5xx errors.

## Configuration

Credentials in `migration/.env` (never committed — in `.gitignore`):
```
AZURE_ORG, AZURE_PROJECT, AZURE_REPO, AZURE_PAT
GITHUB_OWNER, GITHUB_REPO, GITHUB_TOKEN
```

## No Tests

There is no test suite. Validation is done by running migrations against real APIs and checking GitHub output. Use `--verify` for automated post-migration checks.
