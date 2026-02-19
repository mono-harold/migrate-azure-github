"""Post-migration verification: cross-checks Azure DevOps source data against GitHub."""

import json
import os
import azure_client
import github_client
import config
from migrate_issues import CLOSED_STATES


def _load_state():
    if os.path.exists(config.get_state_file()):
        with open(config.get_state_file(), "r") as f:
            state = json.load(f)
        state.setdefault("milestones", {})
        state.setdefault("uploaded_images", {})
        state.setdefault("relations", {})
        state.setdefault("pull_requests", {})
        return state
    return {}


def verify():
    """Run all verification checks. Returns True if everything passes."""
    state = _load_state()
    if not state:
        print("No state file found. Nothing to verify.")
        return True

    passed = 0
    failed = 0

    # ── 1-5: Issue checks ──────────────────────────────────────────────
    work_items = state.get("work_items", {})
    if work_items:
        print("\n=== Issue Verification ===")
        total = len(work_items)
        for i, (str_id, gh_number) in enumerate(work_items.items(), 1):
            if i % 25 == 0:
                print(f"  Progress: {i}/{total}")
            item_id = int(str_id)

            # Check 1: Issue existence
            try:
                gh_issue = github_client.get_issue(gh_number)
            except Exception as e:
                print(f"  FAIL #{item_id} → GH #{gh_number}: issue not found ({e})")
                failed += 1
                continue

            # Fetch Azure work item for comparison
            try:
                azure_item = azure_client.fetch_work_item(item_id)
            except Exception as e:
                print(f"  FAIL #{item_id}: could not fetch Azure work item ({e})")
                failed += 1
                continue

            fields = azure_item.get("fields", {})
            item_ok = True

            # Check 2: Title match
            azure_title = fields.get("System.Title", "")
            gh_title = gh_issue.get("title", "")
            if azure_title != gh_title:
                print(f"  FAIL #{item_id} → GH #{gh_number}: title mismatch")
                print(f"        Azure: {azure_title!r}")
                print(f"        GitHub: {gh_title!r}")
                failed += 1
                item_ok = False

            # Check 3: State match
            azure_state = fields.get("System.State", "")
            expected_gh_state = "closed" if azure_state in CLOSED_STATES else "open"
            actual_gh_state = gh_issue.get("state", "")
            if actual_gh_state != expected_gh_state:
                print(f"  FAIL #{item_id} → GH #{gh_number}: state mismatch (Azure '{azure_state}' → expected '{expected_gh_state}', got '{actual_gh_state}')")
                failed += 1
                item_ok = False

            # Check 4: Labels
            tags_raw = fields.get("System.Tags", "")
            azure_tags = {t.strip() for t in tags_raw.split(";") if t.strip()} if tags_raw else set()
            gh_labels = {l["name"] for l in gh_issue.get("labels", [])}
            missing_labels = azure_tags - gh_labels
            if missing_labels:
                print(f"  FAIL #{item_id} → GH #{gh_number}: missing labels: {missing_labels}")
                failed += 1
                item_ok = False

            # Check 5: Milestone
            iteration_path = fields.get("System.IterationPath", "")
            expected_ms = state.get("milestones", {}).get(iteration_path)
            if expected_ms is not None:
                actual_ms = gh_issue.get("milestone")
                actual_ms_number = actual_ms["number"] if actual_ms else None
                if actual_ms_number != expected_ms:
                    print(f"  FAIL #{item_id} → GH #{gh_number}: milestone mismatch (expected #{expected_ms}, got #{actual_ms_number})")
                    failed += 1
                    item_ok = False

            if item_ok:
                passed += 1

    # ── 6: Image URL checks ───────────────────────────────────────────
    uploaded_images = state.get("uploaded_images", {})
    if uploaded_images:
        print("\n=== Image URL Verification ===")
        total = len(uploaded_images)
        img_ok = 0
        for i, (azure_url, gh_url) in enumerate(uploaded_images.items(), 1):
            if i % 25 == 0:
                print(f"  Progress: {i}/{total}")
            if github_client.check_url_accessible(gh_url):
                img_ok += 1
            else:
                print(f"  FAIL image not accessible: {gh_url}")
                print(f"        (original: {azure_url})")
                failed += 1
        passed += img_ok

    # ── 7: Relation checks ────────────────────────────────────────────
    relations = state.get("relations", {})
    if relations:
        print("\n=== Relation Verification ===")
        # Cache comments per issue to avoid re-fetching
        _comment_cache = {}
        total = len(relations)
        rel_ok = 0
        for i, (key, rel_type) in enumerate(relations.items(), 1):
            if i % 25 == 0:
                print(f"  Progress: {i}/{total}")

            if rel_type == "sub-issue":
                # key format: "{parent_id}->{child_id}"
                parts = key.split("->")
                if len(parts) != 2:
                    continue
                parent_id, child_id = parts
                parent_gh = work_items.get(parent_id)
                child_gh = work_items.get(child_id)
                if parent_gh is None or child_gh is None:
                    continue
                try:
                    sub_issues = github_client.get_sub_issues(parent_gh)
                    if child_gh in sub_issues:
                        rel_ok += 1
                    else:
                        print(f"  FAIL sub-issue #{parent_id}→#{child_id}: GH #{child_gh} not in sub-issues of GH #{parent_gh}")
                        failed += 1
                except Exception as e:
                    print(f"  FAIL sub-issue #{parent_id}→#{child_id}: could not verify ({e})")
                    failed += 1

            elif rel_type in ("related", "artifact"):
                # For related/artifact, check that a comment exists on the issue
                # key formats: "{id}<>{target_id}" or "{id}~artifact~{type}~{value}"
                if "<>" in key:
                    source_id = key.split("<>")[0]
                elif "~artifact~" in key:
                    source_id = key.split("~artifact~")[0]
                else:
                    continue

                gh_number = work_items.get(source_id)
                if gh_number is None:
                    continue

                # Fetch comments (cached)
                if gh_number not in _comment_cache:
                    try:
                        _comment_cache[gh_number] = github_client.list_issue_comments(gh_number)
                    except Exception as e:
                        print(f"  FAIL relation {key}: could not fetch comments for GH #{gh_number} ({e})")
                        failed += 1
                        continue

                comments = _comment_cache[gh_number]

                # Determine expected snippet
                if rel_type == "related":
                    target_id = key.split("<>")[1]
                    target_gh = work_items.get(target_id)
                    snippet = f"#{target_gh}" if target_gh else None
                else:
                    # artifact: key = "{id}~artifact~{type}~{value}"
                    parts = key.split("~artifact~", 1)
                    if len(parts) < 2:
                        continue
                    artifact_info = parts[1]  # e.g. "commit~abc123"
                    art_parts = artifact_info.split("~", 1)
                    if len(art_parts) < 2:
                        continue
                    art_type, art_value = art_parts
                    if art_type == "pull_request":
                        gh_pr = state.get("pull_requests", {}).get(art_value)
                        snippet = f"#{gh_pr}" if gh_pr else None
                    elif art_type == "commit":
                        snippet = art_value
                    elif art_type == "branch":
                        snippet = art_value
                    else:
                        snippet = art_value

                if snippet is None:
                    continue

                found = any(snippet in c.get("body", "") for c in comments)
                if found:
                    rel_ok += 1
                else:
                    print(f"  FAIL relation {key}: no comment containing '{snippet}' on GH #{gh_number}")
                    failed += 1

        passed += rel_ok

    # ── 8: Pull request checks ────────────────────────────────────────
    pull_requests = state.get("pull_requests", {})
    if pull_requests:
        print("\n=== Pull Request Verification ===")
        total = len(pull_requests)
        pr_ok = 0
        for i, (azure_pr_id, gh_pr_number) in enumerate(pull_requests.items(), 1):
            if i % 25 == 0:
                print(f"  Progress: {i}/{total}")
            try:
                github_client.get_pull_request(gh_pr_number)
                pr_ok += 1
            except Exception as e:
                print(f"  FAIL Azure PR #{azure_pr_id} → GH PR #{gh_pr_number}: not found ({e})")
                failed += 1
        passed += pr_ok

    # ── Summary ───────────────────────────────────────────────────────
    print(f"\n{'=' * 40}")
    print(f"Verification Summary: Passed: {passed}, Failed: {failed}")
    print(f"{'=' * 40}")

    return failed == 0
