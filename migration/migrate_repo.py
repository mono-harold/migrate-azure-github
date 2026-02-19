"""Git repository mirror migration from Azure DevOps to GitHub."""

import os
import subprocess
import azure_client
import github_client


def migrate():
    """Clone Azure repo as mirror and push to GitHub. Returns True on success."""
    import config
    mirror_name = f"{config.AZURE_PROJECT}_{config.AZURE_REPO}.git"
    mirror_dir = os.path.join(os.path.dirname(__file__), "mirrors", mirror_name)
    clone_url = azure_client.get_repo_clone_url()
    push_url = github_client.get_push_url()

    # Clone mirror if it doesn't already exist
    os.makedirs(os.path.dirname(mirror_dir), exist_ok=True)
    if os.path.isdir(mirror_dir):
        print(f"Mirror already exists at {mirror_dir}, skipping clone.")
    else:
        print("Cloning Azure DevOps repo as mirror...")
        subprocess.run(
            ["git", "clone", "--mirror", clone_url, mirror_dir],
            check=True,
        )
        print("Clone complete.")

    # Remove Azure DevOps internal PR refs that GitHub will reject
    result = subprocess.run(
        ["git", "for-each-ref", "--format=%(refname)", "refs/pull/"],
        cwd=mirror_dir, capture_output=True, text=True,
    )
    for ref in result.stdout.strip().splitlines():
        if ref:
            subprocess.run(["git", "update-ref", "-d", ref], cwd=mirror_dir)
            print(f"  Removed internal ref: {ref}")

    # Push mirror to GitHub
    print("Pushing mirror to GitHub...")
    subprocess.run(
        ["git", "push", "--mirror", push_url],
        cwd=mirror_dir,
        check=True,
    )
    print("Push complete.")
    return True
