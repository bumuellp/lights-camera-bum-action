"""Throwaway git repositories and a fake gh CLI for the template sync tests.

Not a test module: imported by test_template_sync.py and test_template_sync_github.py.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ACTION_ROOT = Path(__file__).resolve().parent.parent
SYNC = [sys.executable, str(ACTION_ROOT / "template-sync" / "sync.py")]

FAKE_GH = r'''
"""Fake GitHub CLI: logs every call to $FAKE_GH/calls and answers `pr list` from
open.json / closed.json there (lists of PRs as gh's --json prints them).
`pr create` adds PR 7 to open.json.

The git refs API and GraphQL createCommitOnBranch work on the bare repository
$FAKE_ORIGIN like GitHub's: commits are authored by the token's account, files that
exist keep their mode and new files are 100644. FAKE_GH_GRAPHQL_FAIL=1 makes the
mutation fail; FAKE_GH_DROP_MODES=1 writes every file as 100644."""
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

state = Path(os.environ["FAKE_GH"])
args = sys.argv[1:]
with open(state / "calls", "a", encoding="utf-8") as fh:
    fh.write(" ".join(args) + "\n")


def git(*cmd, data=None, env=None):
    proc = subprocess.run(
        ["git", "-C", os.environ["FAKE_ORIGIN"], *cmd],
        input=data, capture_output=True, env={**os.environ, **(env or {})},
    )
    if proc.returncode:
        sys.exit(f"gh: {proc.stderr.decode().strip()}")
    return proc.stdout.decode().strip()


def create_commit(inp):
    if os.environ.get("FAKE_GH_GRAPHQL_FAIL"):
        sys.exit("GraphQL: Resource not accessible by integration (createCommitOnBranch)")
    ref = "refs/heads/" + inp["branch"]["branchName"]
    head = git("rev-parse", "--verify", ref)
    if head != inp["expectedHeadOid"]:
        sys.exit(f"GraphQL: Expected branch to point to {inp['expectedHeadOid']} but it did not")
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GIT_INDEX_FILE": os.path.join(tmp, "index")}
        git("read-tree", head, env=env)
        for add in inp["fileChanges"]["additions"]:
            blob = git("hash-object", "-w", "--stdin", data=base64.b64decode(add["contents"]))
            entry = git("ls-tree", head, "--", add["path"])
            keep = entry and not os.environ.get("FAKE_GH_DROP_MODES")
            mode = entry.split(" ")[0] if keep else "100644"
            git("update-index", "--add", "--cacheinfo", f"{mode},{blob},{add['path']}", env=env)
        for gone in inp["fileChanges"]["deletions"]:
            git("update-index", "--force-remove", "--", gone["path"], env=env)
        tree = git("write-tree", env=env)
    message = inp["message"]["headline"] + "\n\n" + inp["message"]["body"]
    who = {
        "GIT_AUTHOR_NAME": "token-user", "GIT_AUTHOR_EMAIL": "token-user@example.com",
        "GIT_COMMITTER_NAME": "GitHub", "GIT_COMMITTER_EMAIL": "noreply@github.com",
    }
    commit = git("commit-tree", tree, "-p", head, "-m", message, env=who)
    git("update-ref", ref, commit, head)
    return {"data": {"createCommitOnBranch": {"commit": {"oid": commit}}}}


if args[:2] == ["pr", "list"]:
    closed = "--state" in args and args[args.index("--state") + 1] == "closed"
    sys.stdout.write((state / ("closed.json" if closed else "open.json")).read_text())
elif args[:2] == ["pr", "create"]:
    prs = json.loads((state / "open.json").read_text())
    (state / "open.json").write_text(json.dumps(prs + [{"number": 7, "isCrossRepository": False}]))
    print("https://github.com/owner/child/pull/7")
elif args[:2] == ["repo", "view"]:
    print("owner/child")
elif args[:2] == ["api", "graphql"]:
    print(json.dumps(create_commit(json.load(sys.stdin)["variables"]["input"])))
elif args[:3] == ["api", "--method", "POST"]:
    fields = dict(a.split("=", 1) for a in args if a.startswith(("ref=", "sha=")))
    git("update-ref", fields["ref"], fields["sha"], "0" * 40)  # fails if it exists
elif args[:3] == ["api", "--method", "DELETE"]:
    git("update-ref", "-d", "refs/heads/" + args[3].split("/git/refs/heads/", 1)[1])
'''

CI_YML = """\
name: CI
jobs:
  ci:
    uses: owner/ci/.github/workflows/ci.yml@aaaaaaa # v1.0.0
"""


@dataclass
class Run:
    code: int
    output: str  # stdout and stderr
    result: dict[str, str]

    def __getitem__(self, key: str) -> str:
        return self.result.get(key, "")


class Repos:
    """A template repository (tag v1.0.0) in .tpl; .child is created by make_child()."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.tpl = tmp / "template"
        self.child = tmp / "child"
        self.result_file = tmp / "result"
        gitconfig = tmp / "gitconfig"
        gitconfig.write_text(
            "[user]\n\tname = test\n\temail = test@example.com\n"
            "[init]\n\tdefaultBranch = main\n[advice]\n\tdetachedHead = false\n"
        )
        # Nothing from the machine or the CI runner leaks in (e.g. GITHUB_OUTPUT).
        self.env = {
            k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "GIT_", "RUNNER_"))
        }
        self.env |= {"GIT_CONFIG_GLOBAL": str(gitconfig), "GIT_CONFIG_NOSYSTEM": "1"}

        self.write(self.tpl / ".github/workflows/ci.yml", CI_YML)
        self.write(self.tpl / ".editorconfig", "root = true\nindent_size = 2\n")
        self.write(self.tpl / "shared.txt", "line1\nline2\nline3\nline4\nline5\n")
        self.write(self.tpl / "README.md", "template readme\n")
        self.write(self.tpl / ".templatesyncignore", "README.md\n.templatesyncignore\n")
        self.write(self.tpl / "old.txt", "remove me\n")
        self.git(self.tpl, "init", "-q")
        self.commit(self.tpl, "v1")
        self.git(self.tpl, "tag", "v1.0.0")

    # plumbing

    @staticmethod
    def write(path: Path, content: str | bytes) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        return path

    def git(self, cwd: Path, *args: str, check: bool = True) -> str:
        proc = subprocess.run(["git", *args], cwd=cwd, env=self.env, capture_output=True, text=True)
        if check and proc.returncode != 0:
            raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr}")
        return proc.stdout

    def commit(self, repo: Path, message: str, *extra: str) -> None:
        self.git(repo, "add", "-A")
        self.git(repo, *extra, "commit", "-qm", message)

    def replace(self, path: Path, old: str, new: str) -> None:
        text = path.read_text(encoding="utf-8")
        assert old in text, (path, old)
        path.write_text(text.replace(old, new), encoding="utf-8")

    # template and child

    def tag_template(self, tag: str) -> None:
        self.commit(self.tpl, tag)
        self.git(self.tpl, "tag", tag)

    def make_child(self, ref: str = "v1.0.0") -> None:
        """Like "Use this template": the same files, unrelated history."""
        archive = subprocess.run(
            ["git", "archive", ref], cwd=self.tpl, env=self.env, capture_output=True, check=True
        ).stdout
        self.child.mkdir()
        subprocess.run(["tar", "-x", "-C", str(self.child)], input=archive, check=True)
        self.git(self.child, "init", "-q")
        self.write(self.child / "README.md", "child readme\n")
        self.commit(self.child, "init from template")

    def record_state(self, ref: str = "v1.0.0") -> None:
        sha = self.git(self.tpl, "rev-parse", ref).strip()
        self.write(
            self.child / ".templatesync-version",
            f"source=owner/template\nref={ref}\nsha={sha}\n",
        )
        self.commit(self.child, "state")

    def child_commit(self, message: str) -> None:
        self.commit(self.child, message)

    # running the sync

    def sync(self, live: bool = False, **env: str) -> Run:
        self.result_file.unlink(missing_ok=True)
        run_env = self.env | {
            "RESULT_FILE": str(self.result_file),
            "SOURCE_REPO": "owner/template",
            "TEMPLATE_URL": str(self.tpl),
            "DRY_RUN": "false" if live else "true",
            "BASE_BRANCH": "main",
        }
        run_env |= env
        proc = subprocess.run(
            SYNC,
            cwd=self.child,
            env=run_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        result: dict[str, str] = {}
        if self.result_file.exists():
            for line in self.result_file.read_text(encoding="utf-8").splitlines():
                key, _, value = line.partition("=")
                result[key] = value
        return Run(proc.returncode, proc.stdout, result)

    # GitHub side: a bare origin and the fake gh

    def add_origin(self) -> None:
        self.origin = self.tmp / "origin.git"
        self.git(self.tmp, "init", "-q", "--bare", str(self.origin))
        self.git(self.child, "remote", "add", "origin", str(self.origin))
        self.git(self.child, "push", "-q", "origin", "main")
        self.fake = self.tmp / "fakegh"
        bin_dir = self.fake / "bin"
        bin_dir.mkdir(parents=True)
        (self.fake / "open.json").write_text("[]")
        (self.fake / "closed.json").write_text("[]")
        gh = bin_dir / "gh"
        gh.write_text(f"#!{sys.executable}\n{FAKE_GH}")
        gh.chmod(0o755)
        self.env |= {
            "FAKE_GH": str(self.fake),
            "FAKE_ORIGIN": str(self.origin),
            "PATH": f"{bin_dir}{os.pathsep}{self.env['PATH']}",
        }

    def set_open_prs(self, *prs: tuple[int, bool]) -> None:
        """Open PRs on the sync branch as (number, from a fork)."""
        data = [{"number": n, "isCrossRepository": fork} for n, fork in prs]
        (self.fake / "open.json").write_text(json.dumps(data))

    def add_closed_pr(self, to: str, labels: tuple[str, ...] = (), fork: bool = False) -> None:
        """A sync PR for template version `to`, closed without merging."""
        body = f'body\n<!-- template-sync: {{"from":"v1.0.0","to":"{to}"}} -->\n'
        prs = json.loads((self.fake / "closed.json").read_text())
        prs.append(
            {
                "mergedAt": None,
                "body": body,
                "labels": [{"name": label} for label in labels],
                "isCrossRepository": fork,
            }
        )
        (self.fake / "closed.json").write_text(json.dumps(prs))

    def gh_calls(self) -> str:
        calls = self.fake / "calls"
        return calls.read_text() if calls.exists() else ""

    def remote_head(self) -> str:
        return self.git(self.origin, "rev-parse", "refs/heads/template-sync").strip()
