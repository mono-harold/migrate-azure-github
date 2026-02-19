"""Azure DevOps REST API client."""

import time
import requests
from requests.auth import HTTPBasicAuth
import config


def _auth():
    return HTTPBasicAuth("", config.AZURE_PAT)


def _base_url():
    return f"https://dev.azure.com/{config.AZURE_ORG}/{config.AZURE_PROJECT}/_apis"


def _request(method, url, retries=config.MAX_RETRIES, **kwargs):
    """Make an HTTP request with retry logic for 429 and 5xx errors."""
    for attempt in range(retries):
        resp = requests.request(method, url, auth=_auth(), **kwargs)
        if resp.status_code == 429 or resp.status_code >= 500:
            if attempt < retries - 1:
                wait = config.RETRY_DELAY * (attempt + 1)
                print(f"  Retrying in {wait}s (HTTP {resp.status_code})...")
                time.sleep(wait)
                continue
        resp.raise_for_status()
        return resp
    return resp


def get_repo_clone_url():
    """Return the Azure DevOps repo clone URL with embedded PAT."""
    base = f"https://dev.azure.com/{config.AZURE_ORG}/{config.AZURE_PROJECT}/_git/{config.AZURE_REPO}"
    return base.replace("https://", f"https://:{config.AZURE_PAT}@")


def fetch_work_item_ids():
    """Fetch all work item IDs using a WIQL query."""
    url = f"{_base_url()}/wit/wiql?api-version=7.0"
    query = {
        "query": (
            f"SELECT [System.Id] FROM WorkItems "
            f"WHERE [System.TeamProject] = '{config.AZURE_PROJECT}' "
            f"ORDER BY [System.Id]"
        )
    }
    resp = _request("POST", url, json=query)
    return [item["id"] for item in resp.json().get("workItems", [])]


def fetch_work_item(item_id):
    """Fetch a single work item by ID."""
    url = f"{_base_url()}/wit/workitems/{item_id}?$expand=all&api-version=7.0"
    resp = _request("GET", url)
    return resp.json()


def fetch_work_item_comments(item_id):
    """Fetch comments for a work item."""
    url = f"{_base_url()}/wit/workitems/{item_id}/comments?api-version=7.0-preview.3"
    resp = _request("GET", url)
    return resp.json().get("comments", [])


def fetch_iterations():
    """Fetch team iterations (sprints) with their date ranges."""
    url = f"{_base_url()}/work/teamsettings/iterations?api-version=7.0"
    resp = _request("GET", url)
    return resp.json().get("value", [])


def fetch_pull_requests():
    """Fetch active pull requests from the Azure DevOps repository."""
    url = (
        f"{_base_url()}/git/repositories/{config.AZURE_REPO}"
        f"/pullrequests?searchCriteria.status=active&api-version=7.0"
    )
    resp = _request("GET", url)
    return resp.json().get("value", [])


def fetch_repo_id():
    """Fetch the repository GUID for AZURE_REPO. Returns the ID string."""
    url = f"{_base_url()}/git/repositories/{config.AZURE_REPO}?api-version=7.0"
    resp = _request("GET", url)
    return resp.json()["id"]


def fetch_work_items_batch(item_ids, batch_size=200):
    """Fetch multiple work items by ID in batches. Returns list of work item dicts."""
    url = f"{_base_url()}/wit/workitemsbatch?api-version=7.0"
    results = []
    for i in range(0, len(item_ids), batch_size):
        batch = item_ids[i:i + batch_size]
        payload = {"ids": batch, "$expand": "all"}
        resp = _request("POST", url, json=payload)
        results.extend(resp.json().get("value", []))
    return results


def download_attachment(url):
    """Download an attachment from Azure DevOps. Returns raw bytes."""
    resp = _request("GET", url)
    return resp.content


def fetch_pr_threads(pr_id):
    """Fetch comment threads for a pull request."""
    url = (
        f"{_base_url()}/git/repositories/{config.AZURE_REPO}"
        f"/pullrequests/{pr_id}/threads?api-version=7.0"
    )
    resp = _request("GET", url)
    return resp.json().get("value", [])
