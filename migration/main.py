#!/usr/bin/env python3
"""Azure DevOps to GitHub migration CLI tool."""

import argparse
import sys
from datetime import datetime
import config
import migrate_repo
import migrate_issues
import migrate_prs
import verify


def validate_config(need_repo=False, need_issues=False):
    """Check that required environment variables are set."""
    missing = []
    if need_repo or need_issues:
        if not config.AZURE_PAT:
            missing.append("AZURE_PAT")
        if not config.GITHUB_TOKEN:
            missing.append("GITHUB_TOKEN")
    if need_repo:
        for var in ("AZURE_ORG", "AZURE_PROJECT", "AZURE_REPO", "GITHUB_OWNER", "GITHUB_REPO"):
            if not getattr(config, var):
                missing.append(var)
    if need_issues:
        for var in ("AZURE_ORG", "AZURE_PROJECT", "AZURE_REPO", "GITHUB_OWNER", "GITHUB_REPO"):
            if not getattr(config, var):
                missing.append(var)
    if missing:
        print(f"Error: missing environment variables: {', '.join(set(missing))}")
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(description="Migrate Azure DevOps repo and work items to GitHub.")
    parser.add_argument("--migrate-repo", action="store_true", help="Mirror git repository")
    parser.add_argument("--migrate-issues", action="store_true", help="Migrate work items to issues")
    parser.add_argument("--migrate-prs", action="store_true", help="Migrate active pull requests")
    parser.add_argument("--all", action="store_true", help="Run all migrations")
    parser.add_argument("--fix-images", action="store_true", help="Re-upload images and patch issue bodies")
    parser.add_argument("--verify", action="store_true", help="Verify migration against GitHub")

    # Allow CLI overrides for config values
    parser.add_argument("--azure-org", help="Azure DevOps organization")
    parser.add_argument("--azure-project", help="Azure DevOps project")
    parser.add_argument("--azure-repo", help="Azure DevOps repository name")
    parser.add_argument("--github-owner", help="GitHub owner/org")
    parser.add_argument("--github-repo", help="GitHub repository name")

    args = parser.parse_args()

    if not (args.migrate_repo or args.migrate_issues or args.migrate_prs or args.all or args.fix_images or args.verify):
        parser.print_help()
        sys.exit(1)

    # Apply CLI overrides
    if args.azure_org:
        config.AZURE_ORG = args.azure_org
    if args.azure_project:
        config.AZURE_PROJECT = args.azure_project
    if args.azure_repo:
        config.AZURE_REPO = args.azure_repo
    if args.github_owner:
        config.GITHUB_OWNER = args.github_owner
    if args.github_repo:
        config.GITHUB_REPO = args.github_repo

    # Handle --verify separately (not part of --all)
    if args.verify:
        validate_config(need_issues=True)
        print("\n=== Post-Migration Verification ===")
        success = verify.verify()
        if not (args.migrate_repo or args.migrate_issues or args.migrate_prs or args.all or args.fix_images):
            sys.exit(0 if success else 1)

    # Handle --fix-images separately (not part of --all)
    if args.fix_images:
        validate_config(need_issues=True)
        print("\n=== Fix Stale Image URLs ===")
        try:
            fixed, fix_errors = migrate_issues.fix_images()
        except Exception as e:
            print(f"Image fix failed: {e}")
        if not (args.migrate_repo or args.migrate_issues or args.migrate_prs or args.all):
            return

    start_time = datetime.now()
    print(f"\nStarted at: {start_time.strftime('%Y-%m-%d %H:%M:%S')}")

    do_repo = args.migrate_repo or args.all
    do_issues = args.migrate_issues or args.all
    do_prs = args.migrate_prs or args.all

    validate_config(need_repo=(do_repo or do_prs), need_issues=do_issues)

    repo_migrated = False
    issues_created = 0
    issues_skipped = 0
    issue_errors = 0
    relations_created = 0
    relations_skipped = 0
    relation_errors = 0
    prs_created = 0
    prs_skipped = 0
    pr_errors = 0

    if do_repo:
        print("\n=== Repository Migration ===")
        try:
            repo_migrated = migrate_repo.migrate()
        except Exception as e:
            print(f"Repository migration failed: {e}")

    if do_issues:
        print("\n=== Issue Migration ===")
        try:
            issues_created, issues_skipped, issue_errors, relations_created, relations_skipped, relation_errors = migrate_issues.migrate()
        except Exception as e:
            print(f"Issue migration failed: {e}")

    if do_prs:
        print("\n=== Pull Request Migration ===")
        try:
            prs_created, prs_skipped, pr_errors = migrate_prs.migrate()
        except Exception as e:
            print(f"Pull request migration failed: {e}")

    # Summary
    end_time = datetime.now()
    elapsed = end_time - start_time
    minutes, seconds = divmod(int(elapsed.total_seconds()), 60)
    print("\n" + "=" * 40)
    print(f"Started at:  {start_time.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"Finished at: {end_time.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"Elapsed:     {minutes}m {seconds}s")
    print("=" * 40)
    print("Migration Summary:")
    if do_repo:
        print(f"  Repo migrated: {'Yes' if repo_migrated else 'No'}")
    if do_issues:
        print(f"  Issues created: {issues_created}")
        print(f"  Issues skipped: {issues_skipped}")
        print(f"  Issue errors: {issue_errors}")
        print(f"  Relations created: {relations_created}")
        print(f"  Relations skipped: {relations_skipped}")
        print(f"  Relation errors: {relation_errors}")
    if do_prs:
        print(f"  PRs created: {prs_created}")
        print(f"  PRs skipped: {prs_skipped}")
        print(f"  PR errors: {pr_errors}")
    print("=" * 40)


if __name__ == "__main__":
    main()
