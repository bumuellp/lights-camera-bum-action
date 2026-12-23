"""Tests for template-release-check: a template only releases when children would receive something."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ACTION_ROOT = Path(__file__).resolve().parent.parent
CHECK = ACTION_ROOT / "template-sync" / "release_check.py"


class Template:
    def __init__(self, tmp: Path):
        self.dir = tmp / "template"
        self.dir.mkdir()
        (tmp / "gitconfig").write_text("[user]\n\tname = me\n\temail = me@example.com\n")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "GIT_"))}
        self.env |= {"GIT_CONFIG_GLOBAL": str(tmp / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1"}
        self.git("init", "-q")
        (self.dir / ".templatesyncignore").write_text("README.md\ndocs/\n")
        self.commit("synced.txt", "feat: initial")
        self.git("tag", "v1.0.0")

    def git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=self.dir, env=self.env, check=True, capture_output=True)

    def commit(self, file: str, message: str, author: str = "me") -> None:
        path = self.dir / file
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a") as fh:
            fh.write(f"{message}\n")
        self.git("add", "-A")
        self.git(
            "-c",
            f"user.name={author}",
            "-c",
            f"user.email={author}@example.com",
            "commit",
            "-qm",
            message,
        )

    def decide(self, previous: str = "v1.0.0", **env: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(CHECK)],
            cwd=self.dir,
            env=self.env | {"PREVIOUS": previous} | env,
            capture_output=True,
            text=True,
        )


@pytest.fixture
def t(tmp_path):
    return Template(tmp_path)


def test_first_release_when_there_is_no_previous_tag(t):
    assert t.decide("").stdout.strip() == "true"


def test_nothing_since_the_last_release_means_no_release(t):
    assert t.decide().stdout.strip() == "false"


def test_a_change_to_a_synced_file_releases(t):
    t.commit("synced.txt", "fix: tweak")
    assert t.decide().stdout.strip() == "true"


def test_changes_only_to_ignored_files_do_not_release(t):
    t.commit("README.md", "chore: readme")
    t.commit("docs/guide.md", "chore: guide")
    assert t.decide().stdout.strip() == "false"


def test_renovate_commits_do_not_release_even_on_synced_files(t):
    t.commit("synced.txt", "chore(deps): update thing", author="renovate[bot]")
    assert t.decide().stdout.strip() == "false"


def test_docs_commits_do_not_release(t):
    t.commit("synced.txt", "docs(synced): explain")
    assert t.decide().stdout.strip() == "false"


def test_one_relevant_commit_among_noise_releases(t):
    t.commit("synced.txt", "chore(deps): update", author="renovate[bot]")
    t.commit("README.md", "docs: readme")
    t.commit("synced.txt", "feat: new default")
    assert t.decide().stdout.strip() == "true"


def test_writes_the_decision_as_a_step_output(t, tmp_path):
    t.commit("synced.txt", "fix: tweak")
    out = tmp_path / "out"
    assert t.decide(GITHUB_OUTPUT=str(out)).returncode == 0
    assert out.read_text().splitlines() == ["release=true"]


def test_an_invalid_ignore_pattern_fails_loudly(t):
    (t.dir / ".templatesyncignore").write_text("../outside\n")
    t.commit("synced.txt", "fix: tweak")
    proc = t.decide()
    assert proc.returncode != 0
    assert "::error::" in proc.stderr


def test_an_unknown_previous_release_fails_instead_of_always_releasing(t):
    proc = t.decide("v9.9.9")
    assert proc.returncode != 0
    assert "fetch-depth: 0" in proc.stderr


def test_merge_commits_do_not_count(t):
    t.git("checkout", "-q", "-b", "side")
    t.commit("README.md", "chore: readme")
    t.git("checkout", "-q", "-")
    t.git("merge", "-q", "--no-ff", "--no-edit", "side")
    assert t.decide().stdout.strip() == "false"


def test_a_shallow_checkout_without_a_previous_tag_fails(t, tmp_path):
    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "-q", "--depth=1", f"file://{t.dir}", str(shallow)],
        env=t.env,
        check=True,
        capture_output=True,
    )
    proc = subprocess.run(
        [sys.executable, str(CHECK)],
        cwd=shallow,
        env=t.env | {"PREVIOUS": ""},
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert "shallow" in proc.stderr
