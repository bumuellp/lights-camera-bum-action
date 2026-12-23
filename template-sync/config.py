"""Settings of the sync, from the environment action.yml sets."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from commands import SyncError

STATE_FILE = ".templatesync-version"
IGNORE_FILE = ".templatesyncignore"
BOOTSTRAP_MAX_DIFF = 10  # a guessed first version this close counts as matching
BOT_NAME = "github-actions[bot]"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
# In every sync commit's message. Commits made through the GitHub API are authored by the
# token's account, not the bot, so the sync recognizes its own commits by this trailer.
TRAILER = "Template-sync"


@dataclass(frozen=True)
class Config:
    source_repo: str
    source_ref: str = ""
    template_url: str = ""  # tests and local previews point this at a local repository
    base_branch: str = "main"
    pr_branch: str = "template-sync"
    automerge: bool = True
    automerge_on_merged: bool = False
    max_deleted_lines: int = 50
    dry_run: bool = False
    signed_commits: bool = True
    git_user_name: str = BOT_NAME
    git_user_email: str = BOT_EMAIL
    assignees: str = ""
    result_file: str = ""  # optional summary file, for tests and local previews

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Config:
        def get(name: str, default: str = "") -> str:
            return env.get(name) or default  # empty means default, as in the action inputs

        def flag(name: str, default: bool) -> bool:
            value = get(name, str(default)).strip().lower()
            if value not in ("true", "false"):
                raise SyncError(f"{name} must be true or false, not '{env.get(name)}'.")
            return value == "true"

        def number(name: str, default: int) -> int:
            value = get(name, str(default)).strip()
            if not value.isdigit():
                raise SyncError(f"{name} must be a whole number, not '{value}'.")
            return int(value)

        source = get("SOURCE_REPO")
        if not source:
            raise SyncError("SOURCE_REPO is required (owner/name)")
        return cls(
            source_repo=source,
            source_ref=get("SOURCE_REF"),
            template_url=get("TEMPLATE_URL", f"https://github.com/{source}.git"),
            base_branch=get("BASE_BRANCH", "main"),
            pr_branch=get("PR_BRANCH", "template-sync"),
            automerge=flag("AUTOMERGE", True),
            automerge_on_merged=flag("AUTOMERGE_ON_MERGED", False),
            max_deleted_lines=number("MAX_DELETED_LINES", 50),
            dry_run=flag("DRY_RUN", False),
            signed_commits=flag("SIGNED_COMMITS", True),
            git_user_name=get("GIT_USER_NAME", BOT_NAME),
            git_user_email=get("GIT_USER_EMAIL", BOT_EMAIL),
            assignees=get("PR_ASSIGNEES"),
            result_file=os.path.abspath(get("RESULT_FILE")) if get("RESULT_FILE") else "",
        )
