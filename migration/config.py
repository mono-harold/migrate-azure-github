"""Configuration for Azure DevOps to GitHub migration."""

import os
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

# Azure DevOps settings
AZURE_ORG = os.environ.get("AZURE_ORG", "")
AZURE_PROJECT = os.environ.get("AZURE_PROJECT", "")
AZURE_REPO = os.environ.get("AZURE_REPO", "")
AZURE_PAT = os.environ.get("AZURE_PAT", "")

# GitHub settings
GITHUB_OWNER = os.environ.get("GITHUB_OWNER", "")
GITHUB_REPO = os.environ.get("GITHUB_REPO", "")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")

# Retry settings
MAX_RETRIES = 3
RETRY_DELAY = 5  # seconds

# State file directory
_STATE_DIR = os.path.join(os.path.dirname(__file__), "state")


def get_state_file():
    """Return a state file path unique to the current Azure/GitHub repo pair."""
    os.makedirs(_STATE_DIR, exist_ok=True)
    name = f"{AZURE_ORG}_{AZURE_PROJECT}_{AZURE_REPO}__{GITHUB_OWNER}_{GITHUB_REPO}.json"
    return os.path.join(_STATE_DIR, name)
