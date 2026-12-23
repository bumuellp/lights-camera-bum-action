"""Tests for the reusable template-sync.yml and template-release.yml workflows:
token handling (PAT or GitHub App), least privilege and pinning."""

import re
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"
APP_TOKEN_ACTION = "actions/create-github-app-token@"
PREFERRED_TOKEN = "${{ steps.app.outputs.token || secrets.token }}"


def load(name: str) -> dict:
    with open(WORKFLOWS / name, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def steps(workflow: dict, job: str) -> dict[str, dict]:
    return {s["name"]: s for s in workflow["jobs"][job]["steps"]}


@pytest.fixture(scope="module")
def sync():
    return load("template-sync.yml")


@pytest.fixture(scope="module")
def release():
    return load("template-release.yml")


@pytest.mark.parametrize("name", ["template-sync.yml", "template-release.yml"])
def test_a_github_app_can_replace_the_token(name):
    call = load(name)["on"]["workflow_call"]
    assert call["inputs"]["app-client-id"]["default"] == ""
    assert call["secrets"]["app-private-key"]["required"] is False
    assert call["secrets"]["token"]["required"] is False


@pytest.mark.parametrize("name", ["template-sync.yml", "template-release.yml"])
def test_every_action_is_pinned_by_sha(name):
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    refs = re.findall(r"uses:\s*(\S+)", text)
    assert refs
    for ref in refs:
        assert re.search(r"@[0-9a-f]{40}$", ref), f"{name}: {ref} is not pinned by SHA"


def test_sync_app_token_is_only_minted_with_an_app_and_least_privilege(sync):
    app = steps(sync, "sync")["Create GitHub App Token"]
    assert app["uses"].startswith(APP_TOKEN_ACTION)
    assert app["if"] == "inputs.app-client-id != ''"
    perms = {k: v for k, v in app["with"].items() if k.startswith("permission-")}
    assert perms == {
        "permission-contents": "write",
        "permission-pull-requests": "write",
        "permission-workflows": "write",
    }
    # No owner/repositories: the token only reaches the repository being synced.
    assert "owner" not in app["with"]
    assert "repositories" not in app["with"]


def test_sync_prefers_the_app_token_and_falls_back_to_the_pat(sync):
    s = steps(sync, "sync")
    names = list(s)
    assert names.index("Create GitHub App Token") < names.index("Sync from Upstream Template")
    assert s["Sync from Upstream Template"]["with"]["token"] == PREFERRED_TOKEN


def test_release_app_token_only_reads_and_starts_workflows(release):
    app = steps(release, "release")["Create GitHub App Token"]
    assert app["uses"].startswith(APP_TOKEN_ACTION)
    # Only after a release, and only with an app
    assert "steps.release.outputs.version != ''" in app["if"]
    assert "inputs.app-client-id != ''" in app["if"]
    assert app["with"]["owner"] == "${{ github.repository_owner }}"
    perms = {k: v for k, v in app["with"].items() if k.startswith("permission-")}
    assert perms == {"permission-actions": "write", "permission-contents": "read"}


def test_release_fans_out_with_the_app_token_or_the_pat(release):
    s = steps(release, "release")
    names = list(s)
    assert names.index("Create GitHub App Token") < names.index("Check for Fan-out Token")
    assert s["Check for Fan-out Token"]["env"]["TOKEN"] == PREFERRED_TOKEN
    assert s["Start Sync in All Child Repositories"]["with"]["token"] == PREFERRED_TOKEN


def test_the_release_itself_never_uses_the_pat_or_the_app(release):
    created = steps(release, "release")["Create Release"]
    assert created["env"]["GH_TOKEN"] == "${{ github.token }}"
