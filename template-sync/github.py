"""The sync PR on GitHub, through the gh CLI."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from urllib.parse import quote

from commands import SyncError, gh, run, warn
from report import parse_meta

LABELS = (
    ("template-sync", "5319e7", "Template sync PR"),
    ("sync:auto", "0e8a16", "Template sync: safe, may auto-merge"),
    ("sync:needs-review", "d93f0b", "Template sync: needs a human"),
    ("sync:superseded", "cfd3d7", "Template sync: closed by the sync itself"),
)
SUPERSEDED = "sync:superseded"

CREATE_COMMIT = """
mutation($input: CreateCommitOnBranchInput!) {
  createCommitOnBranch(input: $input) { commit { oid } }
}
"""


class GitHub:
    def __init__(self, base_branch: str, pr_branch: str):
        self.base = base_branch
        self.head = pr_branch
        self._repo = ""

    def repo(self) -> str:
        """owner/name of this repository."""
        if not self._repo:
            self._repo = (
                os.environ.get("GITHUB_REPOSITORY")
                or gh("repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner").strip()
            )
        return self._repo

    def _ref_path(self, branch: str) -> str:
        return f"repos/{self.repo()}/git/refs/heads/{quote(branch, safe='/')}"

    def create_branch(self, branch: str, sha: str) -> None:
        """Fails if the branch exists already."""
        gh(
            "api", "--method", "POST", f"repos/{self.repo()}/git/refs",
            "-f", f"ref=refs/heads/{branch}", "-f", f"sha={sha}", "--silent",
        )  # fmt: skip

    def delete_branch(self, branch: str) -> None:
        if run(["gh", "api", "--method", "DELETE", self._ref_path(branch)], check=False).returncode:
            warn(f"Could not delete branch {branch}; delete it by hand.")

    def commit_on_branch(
        self,
        branch: str,
        expected_head: str,
        message: str,
        additions: list[tuple[str, bytes]],
        deletions: list[str],
    ) -> str:
        """A commit on top of `branch`, which must still be at `expected_head`. GitHub
        creates it, so it is signed by GitHub ("Verified"). Returns its SHA."""
        headline, _, body = message.partition("\n")
        variables = {
            "input": {
                "branch": {"repositoryNameWithOwner": self.repo(), "branchName": branch},
                "expectedHeadOid": expected_head,
                "message": {"headline": headline, "body": body.strip()},
                "fileChanges": {
                    "additions": [
                        {"path": path, "contents": base64.b64encode(data).decode("ascii")}
                        for path, data in additions
                    ],
                    "deletions": [{"path": path} for path in deletions],
                },
            }
        }
        request = json.dumps({"query": CREATE_COMMIT, "variables": variables}).encode()
        out = gh("api", "graphql", "--input", "-", stdin=request)
        try:
            return json.loads(out)["data"]["createCommitOnBranch"]["commit"]["oid"]
        except (ValueError, KeyError, TypeError):
            raise SyncError(f"GitHub did not create the sync commit: {out.strip()[:500]}") from None

    def _prs(self, state: str, fields: str, limit: str = "30") -> list[dict]:
        # --head matches the branch name of any fork too: only PRs from this repository count,
        # so nobody can get their fork's "template-sync" PR edited, labelled and auto-merged.
        out = gh(
            "pr", "list", "--head", self.head, "--base", self.base, "--state", state,
            "--limit", limit, "--json", f"isCrossRepository,{fields}",
        )  # fmt: skip
        return [pr for pr in json.loads(out or "[]") if not pr.get("isCrossRepository")]

    def open_pr_number(self) -> str:
        prs = self._prs("open", "number")
        return str(prs[0]["number"]) if prs else ""

    def ensure_labels(self) -> None:
        for name, color, desc in LABELS:
            gh("label", "create", name, "--color", color, "--description", desc, check=False)

    def close_stale_pr(self, new_ref: str) -> None:
        number = self.open_pr_number()
        if not number:
            return
        # Marked, so the "closed without merging skips this version" rule ignores it.
        self.ensure_labels()
        if run(["gh", "pr", "edit", number, "--add-label", SUPERSEDED], check=False).returncode:
            warn(
                f"Could not label #{number} {SUPERSEDED}; leaving it open so it can't skip a version."
            )
            return
        gh(
            "pr", "close", number, "--delete-branch", "--comment",
            f"Closing: this repository already matches template {new_ref}.", check=False,
        )  # fmt: skip

    def closed_pr_skips_version(self, new_ref: str) -> bool:
        """Renovate convention: closing a sync PR without merging means "skip this version"."""
        for pr in self._prs("closed", "mergedAt,body,labels", limit="20"):
            labels = {label.get("name") for label in pr.get("labels") or []}
            if pr.get("mergedAt") or SUPERSEDED in labels:
                continue
            if parse_meta(pr.get("body") or "").get("to") == new_ref:
                return True
        return False

    def upsert_pr(self, title: str, body_file: Path, auto: bool, assignees: str) -> tuple[str, str]:
        """("opened" | "updated", PR number)."""
        self.ensure_labels()
        add, remove = (
            ("sync:auto", "sync:needs-review") if auto else ("sync:needs-review", "sync:auto")
        )
        number = self.open_pr_number()
        if number:
            gh(
                "pr", "edit", number, "--title", title, "--body-file", str(body_file),
                "--add-label", f"template-sync,{add}", "--remove-label", remove,
            )  # fmt: skip
            return "updated", number
        args = [
            "--base", self.base, "--head", self.head, "--title", title,
            "--body-file", str(body_file), "--label", "template-sync", "--label", add,
        ]  # fmt: skip
        if assignees:
            args += ["--assignee", assignees]
        url = gh("pr", "create", *args).strip().splitlines()[-1]
        return "opened", url.rsplit("/", 1)[-1]

    def set_automerge(self, number: str, enable: bool) -> None:
        if not enable:
            gh("pr", "merge", number, "--disable-auto", check=False)
        elif run(["gh", "pr", "merge", number, "--auto", "--squash"], check=False).returncode:
            warn(
                f"Could not enable auto-merge on #{number}. Turn on 'Allow auto-merge' "
                "and require a CI check in this repository."
            )
