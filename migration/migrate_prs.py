"""Azure DevOps Pull Request to GitHub PR migration."""

import json
import os
import azure_client
import github_client
import config


def _load_state():
    if os.path.exists(config.get_state_file()):
        with open(config.get_state_file(), "r") as f:
            state = json.load(f)
        state.setdefault("pull_requests", {})
        return state
    return {"work_items": {}, "milestones": {}, "pull_requests": {}}


def _save_state(state):
    with open(config.get_state_file(), "w") as f:
        json.dump(state, f, indent=2)


def _build_pr_body(azure_pr_id, description):
    header = (
        f"> **Migrated from Azure DevOps**\n"
        f"> Original Pull Request ID: {azure_pr_id}\n\n---\n\n"
    )
    return header + (description or "_No description provided._")


def _format_thread_comment(thread, comment):
    """Format a PR thread comment with author attribution and inline context."""
    author = comment.get("author", {}).get("displayName", "Unknown")
    content = comment.get("content", "")

    parts = []
    parts.append(f"**{author}** commented:\n")

    thread_context = thread.get("threadContext")
    if thread_context:
        file_path = thread_context.get("filePath", "")
        right_file_start = thread_context.get("rightFileStart")
        if file_path:
            line_info = ""
            if right_file_start:
                line_info = f", line {right_file_start.get('line', '')}"
            parts.append(f"> **File:** `{file_path}`{line_info}\n\n")

    parts.append(content)
    return "".join(parts)


def migrate():
    """Migrate active Azure DevOps pull requests to GitHub. Returns (created, skipped, errors)."""
    state = _load_state()
    created = 0
    skipped = 0
    errors = 0

    print("Fetching active pull requests from Azure DevOps...")
    pull_requests = azure_client.fetch_pull_requests()
    print(f"Found {len(pull_requests)} active PR(s).")

    for pr in pull_requests:
        pr_id = pr["pullRequestId"]
        str_id = str(pr_id)

        if str_id in state["pull_requests"]:
            print(f"  PR #{pr_id}: already migrated, skipping.")
            skipped += 1
            continue

        try:
            title = pr.get("title", f"Pull Request {pr_id}")
            description = pr.get("description", "")
            source_ref = pr.get("sourceRefName", "").replace("refs/heads/", "")
            target_ref = pr.get("targetRefName", "").replace("refs/heads/", "")

            body = _build_pr_body(pr_id, description)
            gh_pr_number = github_client.create_pull_request(title, body, source_ref, target_ref)
            print(f"  PR #{pr_id} → GitHub PR #{gh_pr_number}")

            # Migrate comment threads
            threads = azure_client.fetch_pr_threads(pr_id)
            comment_count = 0
            for thread in threads:
                for comment in thread.get("comments", []):
                    # Skip system-generated and deleted comments
                    if comment.get("commentType") == "system":
                        continue
                    if comment.get("isDeleted"):
                        continue
                    content = comment.get("content", "")
                    if not content:
                        continue

                    formatted = _format_thread_comment(thread, comment)
                    github_client.add_comment(gh_pr_number, formatted)
                    comment_count += 1

            if comment_count:
                print(f"    Added {comment_count} comment(s)")

            state["pull_requests"][str_id] = gh_pr_number
            _save_state(state)
            created += 1

        except Exception as e:
            print(f"  PR #{pr_id}: ERROR - {e}")
            errors += 1

    return created, skipped, errors
