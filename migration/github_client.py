"""GitHub REST API client."""

import base64
import time
import requests
import config

API_BASE = "https://api.github.com"
GRAPHQL_URL = "https://api.github.com/graphql"


def _headers():
    return {
        "Authorization": f"token {config.GITHUB_TOKEN}",
        "Accept": "application/vnd.github.v3+json",
    }


def _request(method, url, retries=config.MAX_RETRIES, **kwargs):
    """Make an HTTP request with retry logic for 429 and 5xx errors."""
    for attempt in range(retries):
        resp = requests.request(method, url, headers=_headers(), **kwargs)
        if resp.status_code == 429 or resp.status_code >= 500:
            if attempt < retries - 1:
                wait = config.RETRY_DELAY * (attempt + 1)
                print(f"  Retrying in {wait}s (HTTP {resp.status_code})...")
                time.sleep(wait)
                continue
        resp.raise_for_status()
        return resp
    return resp


def _repo_url():
    return f"{API_BASE}/repos/{config.GITHUB_OWNER}/{config.GITHUB_REPO}"


def get_push_url():
    """Return the GitHub repo URL with embedded token for pushing."""
    return f"https://{config.GITHUB_TOKEN}@github.com/{config.GITHUB_OWNER}/{config.GITHUB_REPO}.git"


def ensure_label(name):
    """Create a label if it doesn't already exist."""
    url = f"{_repo_url()}/labels"
    resp = requests.post(url, headers=_headers(), json={"name": name})
    # 422 means the label already exists — that's fine
    if resp.status_code not in (201, 422):
        resp.raise_for_status()


def list_milestones():
    """Fetch all open milestones. Returns a list of milestone dicts."""
    url = f"{_repo_url()}/milestones?state=open&per_page=100"
    resp = _request("GET", url)
    return resp.json()


def create_milestone(title, due_date=None):
    """Create a GitHub milestone. Returns the milestone number.

    If the milestone already exists (422), looks it up and returns its number.
    """
    url = f"{_repo_url()}/milestones"
    payload = {"title": title}
    if due_date:
        payload["due_on"] = due_date
    resp = requests.post(url, headers=_headers(), json=payload)
    if resp.status_code == 422:
        # Already exists — find it
        for ms in list_milestones():
            if ms["title"] == title:
                return ms["number"]
        resp.raise_for_status()
    elif resp.status_code not in (200, 201):
        resp.raise_for_status()
    return resp.json()["number"]


def _permanent_image_url(path):
    """Build a permanent raw URL for an image in the repo."""
    return (
        f"https://github.com/{config.GITHUB_OWNER}/{config.GITHUB_REPO}"
        f"/raw/HEAD/{path}"
    )


def upload_image(path, content_bytes):
    """Upload a file to the GitHub repo via the Contents API.

    Returns a permanent raw URL for the uploaded file. Skips if the file already exists.
    """
    url = f"{_repo_url()}/contents/{path}"
    # Check if file already exists
    resp = requests.get(url, headers=_headers())
    if resp.status_code == 200:
        return _permanent_image_url(path)
    payload = {
        "message": f"Add migrated image: {path}",
        "content": base64.b64encode(content_bytes).decode("ascii"),
    }
    _request("PUT", url, json=payload)
    return _permanent_image_url(path)


def create_issue(title, body, labels=None, milestone=None):
    """Create a GitHub issue. Returns the issue number."""
    url = f"{_repo_url()}/issues"
    payload = {"title": title, "body": body}
    if labels:
        payload["labels"] = labels
    if milestone:
        payload["milestone"] = milestone
    resp = _request("POST", url, json=payload)
    return resp.json()["number"]


def update_issue(issue_number, body):
    """Update the body of an existing GitHub issue."""
    url = f"{_repo_url()}/issues/{issue_number}"
    _request("PATCH", url, json={"body": body})


def close_issue(issue_number):
    """Close an existing GitHub issue."""
    url = f"{_repo_url()}/issues/{issue_number}"
    _request("PATCH", url, json={"state": "closed"})


def add_comment(issue_number, body):
    """Add a comment to a GitHub issue."""
    url = f"{_repo_url()}/issues/{issue_number}/comments"
    _request("POST", url, json={"body": body})


def _graphql(query, variables=None):
    """Execute a GitHub GraphQL query/mutation."""
    payload = {"query": query}
    if variables:
        payload["variables"] = variables
    resp = _request("POST", GRAPHQL_URL, json=payload)
    return resp.json()


def fetch_issue_types():
    """Fetch available issue types for the repo. Returns {name: node_id} mapping."""
    query = """
    query($owner: String!, $repo: String!) {
      repository(owner: $owner, name: $repo) {
        issueTypes(first: 50) {
          nodes { id name }
        }
      }
    }
    """
    variables = {"owner": config.GITHUB_OWNER, "repo": config.GITHUB_REPO}
    data = _graphql(query, variables)
    nodes = data.get("data", {}).get("repository", {}).get("issueTypes", {}).get("nodes", [])
    return {n["name"]: n["id"] for n in nodes}


def get_issue_node_id(issue_number):
    """Get the GraphQL node ID for a GitHub issue."""
    query = """
    query($owner: String!, $repo: String!, $number: Int!) {
      repository(owner: $owner, name: $repo) {
        issue(number: $number) { id }
      }
    }
    """
    variables = {"owner": config.GITHUB_OWNER, "repo": config.GITHUB_REPO, "number": issue_number}
    data = _graphql(query, variables)
    return data["data"]["repository"]["issue"]["id"]


def set_issue_type(issue_node_id, issue_type_id):
    """Set the issue type on a GitHub issue via GraphQL."""
    mutation = """
    mutation($issueId: ID!, $issueTypeId: ID!) {
      updateIssue(input: {id: $issueId, issueTypeId: $issueTypeId}) {
        issue { issueType { name } }
      }
    }
    """
    variables = {"issueId": issue_node_id, "issueTypeId": issue_type_id}
    return _graphql(mutation, variables)


def add_sub_issue(parent_node_id, child_node_id):
    """Add a child issue as a sub-issue of a parent issue via GraphQL."""
    mutation = """
    mutation($parentId: ID!, $childId: ID!) {
      addSubIssue(input: {issueId: $parentId, subIssueId: $childId}) {
        issue { id }
        subIssue { id }
      }
    }
    """
    variables = {"parentId": parent_node_id, "childId": child_node_id}
    result = _graphql(mutation, variables)
    if "errors" in result:
        raise Exception(result["errors"][0]["message"])
    return result


def create_pull_request(title, body, head, base):
    """Create a GitHub pull request. Returns the PR number."""
    url = f"{_repo_url()}/pulls"
    payload = {"title": title, "body": body, "head": head, "base": base}
    resp = _request("POST", url, json=payload)
    return resp.json()["number"]


def get_issue(issue_number):
    """Fetch a single GitHub issue by number. Returns the full issue dict."""
    url = f"{_repo_url()}/issues/{issue_number}"
    resp = _request("GET", url)
    return resp.json()


def get_pull_request(pr_number):
    """Fetch a single GitHub pull request by number. Returns the full PR dict."""
    url = f"{_repo_url()}/pulls/{pr_number}"
    resp = _request("GET", url)
    return resp.json()


def list_issue_comments(issue_number):
    """Fetch all comments on a GitHub issue. Returns a list of comment dicts."""
    comments = []
    page = 1
    while True:
        url = f"{_repo_url()}/issues/{issue_number}/comments?per_page=100&page={page}"
        resp = _request("GET", url)
        batch = resp.json()
        if not batch:
            break
        comments.extend(batch)
        page += 1
    return comments


def check_url_accessible(url):
    """Check if a URL is accessible. Uses the Contents API for github.com raw URLs."""
    try:
        # For GitHub raw URLs, check via the Contents API (works for private repos)
        prefix = f"https://github.com/{config.GITHUB_OWNER}/{config.GITHUB_REPO}/raw/HEAD/"
        if url.startswith(prefix):
            path = url[len(prefix):]
            api_url = f"{_repo_url()}/contents/{path}"
            resp = requests.head(api_url, headers=_headers(), timeout=10)
            return resp.status_code == 200
        resp = requests.head(url, timeout=10, allow_redirects=True)
        return resp.status_code == 200
    except Exception:
        return False


def get_sub_issues(issue_number):
    """Fetch sub-issues of a GitHub issue via GraphQL. Returns list of issue numbers."""
    query = """
    query($owner: String!, $repo: String!, $number: Int!) {
      repository(owner: $owner, name: $repo) {
        issue(number: $number) {
          subIssues(first: 50) {
            nodes { number }
          }
        }
      }
    }
    """
    variables = {"owner": config.GITHUB_OWNER, "repo": config.GITHUB_REPO, "number": issue_number}
    data = _graphql(query, variables)
    nodes = data.get("data", {}).get("repository", {}).get("issue", {}).get("subIssues", {}).get("nodes", [])
    return [n["number"] for n in nodes]
