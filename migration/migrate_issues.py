"""Work Item to GitHub Issue migration."""

import json
import os
import re
from datetime import datetime, timezone
from urllib.parse import urlparse, parse_qs, unquote
from markdownify import markdownify as md
import azure_client
import github_client
import config

CLOSED_STATES = {"Closed", "Resolved", "Done", "Removed"}

# Map Azure DevOps work item types → GitHub issue type names
WORK_ITEM_TYPE_MAP = {
    "Bug": "Bug",
    "Task": "Task",
    "Feature": "Feature",
    "Epic": "Feature",
    "User Story": "Feature",
    "Issue": "Task",
}

# Matches Azure DevOps attachment URLs in Markdown image syntax
_AZURE_ATTACHMENT_RE = re.compile(
    r"https://dev\.azure\.com/[^)\s\"']+"
    r"/_apis/wit/attachments/[^)\s\"']+"
)


def _load_state():
    if os.path.exists(config.get_state_file()):
        with open(config.get_state_file(), "r") as f:
            state = json.load(f)
        state.setdefault("milestones", {})
        state.setdefault("uploaded_images", {})
        return state
    return {"work_items": {}, "milestones": {}, "uploaded_images": {}}


def _save_state(state):
    with open(config.get_state_file(), "w") as f:
        json.dump(state, f, indent=2)


def _html_to_md(html):
    """Convert Azure DevOps HTML content to Markdown, preserving images."""
    if not html:
        return ""
    return md(html).strip()


def _extract_attachment_guid(url):
    """Extract the attachment GUID from an Azure DevOps attachment URL."""
    parsed = urlparse(url)
    parts = parsed.path.rstrip("/").split("/")
    # Path ends with .../_apis/wit/attachments/{guid}
    return parts[-1] if parts else "unknown"


def _extract_filename(url):
    """Extract filename from an Azure DevOps attachment URL."""
    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    if "fileName" in params:
        return params["fileName"][0]
    return _extract_attachment_guid(url)


def _migrate_images_in_text(text, item_id, state):
    """Find Azure DevOps attachment URLs in text, upload to GitHub, replace URLs."""
    uploaded = state.setdefault("uploaded_images", {})

    def _replace_url(match):
        azure_url = match.group(0)
        # Already uploaded?
        if azure_url in uploaded:
            return uploaded[azure_url]
        try:
            filename = _extract_filename(azure_url)
            guid = _extract_attachment_guid(azure_url)
            image_bytes = azure_client.download_attachment(azure_url)
            gh_path = f".github/images/{item_id}/{guid}_{filename}"
            gh_url = github_client.upload_image(gh_path, image_bytes)
            uploaded[azure_url] = gh_url
            return gh_url
        except Exception as e:
            print(f"      Failed to migrate image {azure_url}: {e}")
            return azure_url  # Keep original URL as fallback

    return _AZURE_ATTACHMENT_RE.sub(_replace_url, text)


def _build_body(item_id, fields, state):
    """Build issue body from work item fields, converting HTML to Markdown."""
    header = (
        f"> **Migrated from Azure DevOps**\n"
        f"> Original Work Item ID: {item_id}\n\n---\n\n"
    )

    sections = []

    description = _html_to_md(fields.get("System.Description", ""))
    if description:
        sections.append(description)

    repro_steps = _html_to_md(fields.get("Microsoft.VSTS.TCM.ReproSteps", ""))
    if repro_steps:
        sections.append(f"### Repro Steps\n\n{repro_steps}")

    acceptance = _html_to_md(fields.get("Microsoft.VSTS.Common.AcceptanceCriteria", ""))
    if acceptance:
        sections.append(f"### Acceptance Criteria\n\n{acceptance}")

    if not sections:
        sections.append("_No description provided._")

    body = header + "\n\n".join(sections)

    # Migrate any Azure DevOps image URLs to GitHub
    body = _migrate_images_in_text(body, item_id, state)

    return body


def _migrate_attachments(item, item_id, state):
    """Upload explicit file attachments and return Markdown links."""
    relations = item.get("relations") or []
    uploaded = state.setdefault("uploaded_images", {})
    links = []

    for rel in relations:
        if rel.get("rel") != "AttachedFile":
            continue
        azure_url = rel.get("url", "")
        attrs = rel.get("attributes", {})
        filename = attrs.get("name", _extract_filename(azure_url))

        if azure_url in uploaded:
            gh_url = uploaded[azure_url]
        else:
            try:
                guid = _extract_attachment_guid(azure_url)
                image_bytes = azure_client.download_attachment(azure_url)
                gh_path = f".github/images/{item_id}/{guid}_{filename}"
                gh_url = github_client.upload_image(gh_path, image_bytes)
                uploaded[azure_url] = gh_url
            except Exception as e:
                print(f"      Failed to upload attachment {filename}: {e}")
                continue

        links.append(f"![{filename}]({gh_url})")

    return links


_WORK_ITEM_ID_RE = re.compile(r"/workItems/(\d+)")


def _parse_artifact_uri(uri):
    """Parse a vstfs:///Git/* artifact URI into {"type": ..., "value": ...}.

    Handles Commit, PullRequestId, and Ref subcategories.
    Returns None for non-Git artifacts (builds, test results, etc.).
    """
    prefix = "vstfs:///Git/"
    if not uri.startswith(prefix):
        return None
    remainder = uri[len(prefix):]
    # remainder looks like: Commit/{projectId}%2F{repoId}%2F{sha}
    slash_pos = remainder.find("/")
    if slash_pos == -1:
        return None
    subcategory = remainder[:slash_pos]
    encoded_path = remainder[slash_pos + 1:]
    decoded = unquote(encoded_path)
    # decoded: {projectId}/{repoId}/{value} — split into at most 3 parts
    parts = decoded.split("/", 2)
    if len(parts) < 3:
        return None
    value = parts[2]

    repo_id = parts[1]

    if subcategory == "Commit":
        return {"type": "commit", "value": value, "repo_id": repo_id}
    elif subcategory == "PullRequestId":
        return {"type": "pull_request", "value": value, "repo_id": repo_id}
    elif subcategory == "Ref":
        # Branch refs are prefixed with "GB" (e.g. "GBmain", "GBfeature/foo")
        if value.startswith("GB"):
            value = value[2:]
        return {"type": "branch", "value": value, "repo_id": repo_id}
    return None


def _classify_work_items(item_ids, target_repo_id):
    """Classify work items as assigned (has Git links to target repo) or unassigned.

    Returns (assigned_ids, unassigned_items) where unassigned_items is a list of
    dicts with id, title, type, state, and url for the output file.
    """
    assigned_ids = []
    unassigned_items = []

    print(f"Fetching work items in batches for repo filtering...")
    items = azure_client.fetch_work_items_batch(item_ids)

    # Build lookup by ID for items that may not come back in order
    items_by_id = {item["id"]: item for item in items}

    for item_id in item_ids:
        item = items_by_id.get(item_id)
        if item is None:
            print(f"  #{item_id}: not found in batch response, skipping.")
            continue

        relations = item.get("relations") or []
        has_matching_link = False

        for rel in relations:
            if rel.get("rel") != "ArtifactLink":
                continue
            parsed = _parse_artifact_uri(rel.get("url", ""))
            if parsed and parsed.get("repo_id") == target_repo_id:
                has_matching_link = True
                break

        if has_matching_link:
            assigned_ids.append(item_id)
        else:
            fields = item.get("fields", {})
            unassigned_items.append({
                "id": item_id,
                "title": fields.get("System.Title", ""),
                "type": fields.get("System.WorkItemType", ""),
                "state": fields.get("System.State", ""),
                "url": f"https://dev.azure.com/{config.AZURE_ORG}/{config.AZURE_PROJECT}/_workitems/edit/{item_id}",
            })

    return assigned_ids, unassigned_items


def _migrate_relations(state):
    """Second pass: migrate work item relations to GitHub issue relationships.

    Returns (created, skipped, errors).
    """
    state.setdefault("relations", {})
    created = 0
    skipped = 0
    errors = 0

    print("\nMigrating work item relations...")

    for str_id, github_number in state["work_items"].items():
        item_id = int(str_id)
        try:
            item = azure_client.fetch_work_item(item_id)
        except Exception as e:
            print(f"  #{item_id}: failed to fetch work item for relations: {e}")
            errors += 1
            continue

        relations = item.get("relations") or []
        for rel in relations:
            rel_type = rel.get("rel", "")

            if rel_type == "System.LinkTypes.Hierarchy-Forward":
                # Parent→Child: create sub-issue
                match = _WORK_ITEM_ID_RE.search(rel.get("url", ""))
                if not match:
                    continue
                child_id = match.group(1)
                relation_key = f"{str_id}->{child_id}"

                if relation_key in state["relations"]:
                    skipped += 1
                    continue

                child_github = state["work_items"].get(child_id)
                if child_github is None:
                    print(f"  #{item_id}→#{child_id}: child not migrated, skipping.")
                    skipped += 1
                    continue

                try:
                    parent_node_id = github_client.get_issue_node_id(github_number)
                    child_node_id = github_client.get_issue_node_id(child_github)
                    github_client.add_sub_issue(parent_node_id, child_node_id)
                    state["relations"][relation_key] = "sub-issue"
                    _save_state(state)
                    created += 1
                    print(f"  #{item_id}→#{child_id}: sub-issue (GH #{github_number}→#{child_github})")
                except Exception as e:
                    print(f"  #{item_id}→#{child_id}: ERROR - {e}")
                    errors += 1

            elif rel_type == "System.LinkTypes.Related":
                match = _WORK_ITEM_ID_RE.search(rel.get("url", ""))
                if not match:
                    continue
                target_id = match.group(1)
                relation_key = f"{str_id}<>{target_id}"

                if relation_key in state["relations"]:
                    skipped += 1
                    continue

                target_github = state["work_items"].get(target_id)
                if target_github is None:
                    print(f"  #{item_id}<>#{target_id}: target not migrated, skipping.")
                    skipped += 1
                    continue

                try:
                    comment = rel.get("attributes", {}).get("comment", "")
                    body = f"Related to #{target_github}"
                    if comment:
                        body += f" — {comment}"
                    github_client.add_comment(github_number, body)
                    state["relations"][relation_key] = "related"
                    _save_state(state)
                    created += 1
                    print(f"  #{item_id}<>#{target_id}: related comment (GH #{github_number}→#{target_github})")
                except Exception as e:
                    print(f"  #{item_id}<>#{target_id}: ERROR - {e}")
                    errors += 1

            elif rel_type == "ArtifactLink":
                uri = rel.get("url", "")
                parsed = _parse_artifact_uri(uri)
                if parsed is None:
                    continue

                art_type = parsed["type"]
                art_value = parsed["value"]
                relation_key = f"{str_id}~artifact~{art_type}~{art_value}"

                if relation_key in state["relations"]:
                    skipped += 1
                    continue

                label = rel.get("attributes", {}).get("name", art_type)

                if art_type == "commit":
                    body = (
                        f"Linked commit (migrated from Azure DevOps):\n\n"
                        f"- **{label}:** {art_value}"
                    )
                elif art_type == "pull_request":
                    # Look up the GitHub PR number from state
                    gh_pr = state.get("pull_requests", {}).get(art_value)
                    if gh_pr is None:
                        # PR not yet migrated — skip without tracking so re-run picks it up
                        continue
                    body = (
                        f"Linked pull request (migrated from Azure DevOps):\n\n"
                        f"- **{label}:** #{gh_pr}"
                    )
                elif art_type == "branch":
                    body = (
                        f"Linked branch (migrated from Azure DevOps):\n\n"
                        f"- **{label}:** `{art_value}`"
                    )
                else:
                    continue

                try:
                    github_client.add_comment(github_number, body)
                    state["relations"][relation_key] = "artifact"
                    _save_state(state)
                    created += 1
                    print(f"  #{item_id}~{art_type}~{art_value}: artifact comment (GH #{github_number})")
                except Exception as e:
                    print(f"  #{item_id}~{art_type}~{art_value}: ERROR - {e}")
                    errors += 1

            # Skip Hierarchy-Reverse, AttachedFile

    return created, skipped, errors


def fix_images():
    """Re-upload images and patch issue bodies to fix stale image URLs.

    Clears the uploaded_images cache, then for each migrated work item:
    re-builds the body (which re-downloads from Azure and re-uploads to GitHub),
    and patches the GitHub issue.

    Returns (fixed, errors).
    """
    state = _load_state()
    # Clear stale image cache so _migrate_images_in_text re-uploads everything
    state["uploaded_images"] = {}
    _save_state(state)

    fixed = 0
    errors = 0

    work_items = state.get("work_items", {})
    total = len(work_items)
    print(f"Fixing images for {total} migrated work item(s)...")

    for i, (str_id, github_number) in enumerate(work_items.items(), 1):
        item_id = int(str_id)
        try:
            item = azure_client.fetch_work_item(item_id)
            fields = item.get("fields", {})

            body = _build_body(item_id, fields, state)

            # Migrate explicit file attachments
            attachment_links = _migrate_attachments(item, item_id, state)
            if attachment_links:
                body += "\n\n### Attachments\n\n" + "\n\n".join(attachment_links)

            github_client.update_issue(github_number, body)
            _save_state(state)
            fixed += 1
            print(f"  [{i}/{total}] #{item_id} → GitHub #{github_number}: patched")

        except Exception as e:
            print(f"  [{i}/{total}] #{item_id}: ERROR - {e}")
            errors += 1

    print(f"\nDone. Fixed: {fixed}, Errors: {errors}")
    return fixed, errors


def migrate():
    """Migrate Azure DevOps work items to GitHub issues.

    Returns (created, skipped, errors, relations_created, relations_skipped, relation_errors).
    """
    state = _load_state()
    created = 0
    skipped = 0
    errors = 0

    # Fetch iterations and create/resolve GitHub milestones
    print("Fetching iterations from Azure DevOps...")
    iterations = azure_client.fetch_iterations()
    print(f"Found {len(iterations)} iteration(s).")

    milestone_map = dict(state["milestones"])  # iteration_path → milestone_number
    for iteration in iterations:
        path = iteration.get("path", "")
        if path in milestone_map:
            print(f"  Milestone for '{path}' already tracked, skipping.")
            continue
        name = iteration.get("name", path)
        attrs = iteration.get("attributes", {})
        due_date = attrs.get("finishDate")
        try:
            ms_number = github_client.create_milestone(name, due_date)
            milestone_map[path] = ms_number
            print(f"  Created/found milestone '{name}' → #{ms_number}")
        except Exception as e:
            print(f"  Failed to create milestone '{name}': {e}")
    state["milestones"] = milestone_map
    _save_state(state)

    # Fetch GitHub issue types for type mapping
    print("Fetching GitHub issue types...")
    issue_type_map = github_client.fetch_issue_types()  # {name: node_id}
    print(f"  Available types: {', '.join(issue_type_map.keys())}")

    print("Fetching repository ID for filtering...")
    target_repo_id = azure_client.fetch_repo_id()
    print(f"  Repository '{config.AZURE_REPO}' ID: {target_repo_id}")

    print("Fetching work item IDs from Azure DevOps...")
    item_ids = azure_client.fetch_work_item_ids()
    print(f"Found {len(item_ids)} work item(s) in project.")

    # Filter to only work items with Git links to the target repo
    assigned_ids, unassigned_items = _classify_work_items(item_ids, target_repo_id)
    print(
        f"  {len(assigned_ids)} assigned to '{config.AZURE_REPO}', "
        f"{len(unassigned_items)} unassigned"
    )

    # Write unassigned work items to a file for reference
    if unassigned_items:
        unassigned_file = os.path.join(
            config._STATE_DIR,
            f"unassigned_work_items_{config.AZURE_ORG}_{config.AZURE_PROJECT}_{config.AZURE_REPO}.json",
        )
        os.makedirs(config._STATE_DIR, exist_ok=True)
        with open(unassigned_file, "w") as f:
            json.dump(
                {
                    "azure_project": config.AZURE_PROJECT,
                    "azure_repo": config.AZURE_REPO,
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "count": len(unassigned_items),
                    "work_items": unassigned_items,
                },
                f,
                indent=2,
            )
        print(f"  Wrote unassigned items to {unassigned_file}")

    for item_id in assigned_ids:
        str_id = str(item_id)

        if str_id in state["work_items"]:
            print(f"  #{item_id}: already migrated, skipping.")
            skipped += 1
            continue

        try:
            item = azure_client.fetch_work_item(item_id)
            fields = item.get("fields", {})
            title = fields.get("System.Title", f"Work Item {item_id}")
            azure_state = fields.get("System.State", "")
            tags_raw = fields.get("System.Tags", "")

            # Parse labels from tags
            labels = [t.strip() for t in tags_raw.split(";") if t.strip()] if tags_raw else []
            for label in labels:
                github_client.ensure_label(label)

            # Resolve milestone from iteration path
            iteration_path = fields.get("System.IterationPath", "")
            milestone_number = milestone_map.get(iteration_path)

            body = _build_body(item_id, fields, state)

            # Migrate explicit file attachments
            attachment_links = _migrate_attachments(item, item_id, state)
            if attachment_links:
                body += "\n\n### Attachments\n\n" + "\n\n".join(attachment_links)

            issue_number = github_client.create_issue(title, body, labels, milestone_number)
            print(f"  #{item_id} → GitHub issue #{issue_number}")

            # Set issue type based on Azure DevOps work item type
            work_item_type = fields.get("System.WorkItemType", "")
            gh_type_name = WORK_ITEM_TYPE_MAP.get(work_item_type)
            if gh_type_name and gh_type_name in issue_type_map:
                try:
                    node_id = github_client.get_issue_node_id(issue_number)
                    github_client.set_issue_type(node_id, issue_type_map[gh_type_name])
                    print(f"    Set type: {work_item_type} → {gh_type_name}")
                except Exception as e:
                    print(f"    Failed to set issue type: {e}")

            # Close if the Azure state indicates done
            if azure_state in CLOSED_STATES:
                github_client.close_issue(issue_number)
                print(f"    Closed issue #{issue_number} (Azure state: {azure_state})")

            # Migrate comments
            comments = azure_client.fetch_work_item_comments(item_id)
            for comment in comments:
                text = comment.get("text", "")
                if text:
                    comment_md = _html_to_md(text)
                    comment_md = _migrate_images_in_text(comment_md, item_id, state)
                    github_client.add_comment(issue_number, comment_md)
            if comments:
                print(f"    Added {len(comments)} comment(s)")

            state["work_items"][str_id] = issue_number
            _save_state(state)
            created += 1

        except Exception as e:
            print(f"  #{item_id}: ERROR - {e}")
            errors += 1

    # Second pass: migrate relations
    relations_created, relations_skipped, relation_errors = _migrate_relations(state)

    return created, skipped, errors, relations_created, relations_skipped, relation_errors
