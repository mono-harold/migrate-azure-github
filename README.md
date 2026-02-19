# Azure DevOps to GitHub Migration Tool

Migrates an Azure DevOps repository to GitHub, including git history, branches, tags, work items (as GitHub issues), and active pull requests.

## Prerequisites

- Python 3
- Python packages: `pip install -r migration/requirements.txt`
- Git installed and available on PATH
- An Azure DevOps Personal Access Token (PAT) with read access to code and work items
- A GitHub Personal Access Token with `repo` scope
- The target GitHub repository must already exist (can be empty)

## Configuration

Create a `.env` file inside the `migration/` directory (see `.env.example`):

```env
AZURE_ORG=your-azure-organization
AZURE_PROJECT=your-azure-project
AZURE_REPO=your-azure-repository
AZURE_PAT=your-azure-personal-access-token

GITHUB_OWNER=your-github-owner-or-org
GITHUB_REPO=your-github-repository
GITHUB_TOKEN=your-github-personal-access-token
```

These can also be set as environment variables or passed as CLI arguments (see below).

## Usage

All commands are run from the `migration/` directory:

```bash
cd migration
```

### Migrate everything

```bash
python3 main.py --all
```

This runs all three migrations in order: repository, issues, then pull requests.

### Migrate individually

```bash
python3 main.py --migrate-repo       # Mirror the git repository
python3 main.py --migrate-issues     # Migrate work items to GitHub issues
python3 main.py --migrate-prs        # Migrate active pull requests
```

**Note:** `--migrate-repo` should be run before `--migrate-prs` so that the source and target branches exist on GitHub.

### Post-migration tools

```bash
python3 main.py --verify             # Verify migration against GitHub
python3 main.py --fix-images         # Re-upload images and patch issue bodies
```

### CLI overrides

Configuration values can be overridden from the command line:

```bash
python3 main.py --all \
  --azure-org my-org \
  --azure-project my-project \
  --azure-repo my-repo \
  --github-owner my-github-org \
  --github-repo my-github-repo
```

## What gets migrated

### Repository (`--migrate-repo`)
- Full git mirror including all branches, tags, and commit history
- Azure DevOps internal pull request refs are stripped before pushing
- Mirror is stored per-project under `migration/mirrors/{project}_{repo}.git`

### Work Items (`--migrate-issues`)
- Work items with Git artifact links to the target repository are migrated as GitHub issues
- Work items without links to the target repo are written to an unassigned items file for reference
- HTML descriptions are converted to Markdown (including Repro Steps and Acceptance Criteria fields)
- Embedded images are downloaded from Azure DevOps and re-uploaded to the GitHub repo (`.github/images/`)
- Explicit file attachments are migrated and linked in the issue body
- GitHub issue types are set based on work item type:
  - Bug → Bug, Task → Task, Feature → Feature (exact match)
  - Epic → Feature, User Story → Feature, Issue → Task (closest fit)
- Tags are mapped to GitHub labels
- Iterations (sprints) are mapped to GitHub milestones
- Comments are migrated (with HTML→Markdown conversion and image migration)
- Closed/Resolved/Done/Removed work items are closed on GitHub
- Each issue includes a header linking back to the original Azure DevOps work item ID

### Relations (second pass of `--migrate-issues`)
- **Parent→Child:** Created as GitHub sub-issues
- **Related links:** Posted as comments referencing the related GitHub issue
- **Artifact links (commits, branches, PRs):** Posted as comments on the corresponding GitHub issue
  - Commit SHAs and PR `#N` references auto-link on GitHub
  - Branch names are shown in backticks
  - PR artifact links are deferred if the PR hasn't been migrated yet — re-running picks them up

### Pull Requests (`--migrate-prs`)
- Only **active** (open) pull requests are migrated
- Source and target branches are mapped to the corresponding GitHub branches
- PR description is preserved in the body
- Comment threads are migrated, including author attribution
- Inline comments include file path and line number context
- System-generated and deleted comments are skipped

### Verification (`--verify`)
- Checks issue existence, title match, state match, labels, and milestones
- Verifies uploaded image URLs are accessible
- Validates relation comments exist on the correct issues
- Confirms migrated pull requests exist on GitHub

### Fix Images (`--fix-images`)
- Clears the image cache and re-uploads all images from Azure DevOps
- Patches each GitHub issue body with fresh image URLs

## Idempotency and Rate Limiting

The tool tracks migration progress in state files stored under `migration/state/`. Each Azure/GitHub repository pair gets its own state file, so the tool can be used across multiple repositories without conflicts.

Re-running any migration step will skip items that have already been migrated, making it safe to re-run after interruptions or rate limit errors (GitHub 403 secondary rate limit). Start and end timestamps are logged to help estimate rate limit reset windows.

To force a re-migration of a specific category, remove its key from the state file (e.g., `"work_items"`, `"pull_requests"`, `"relations"`, or `"milestones"`).
