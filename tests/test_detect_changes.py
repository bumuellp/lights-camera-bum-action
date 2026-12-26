"""Tests for detect-changes: a pull request runs the checks only if a matching file changed."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ACTION_DIR = Path(__file__).resolve().parent.parent / "detect-changes"
sys.path.insert(0, str(ACTION_DIR))

from detect import matches, parse_paths


@pytest.mark.parametrize(
    ("paths", "file", "expected"),
    [
        ("charts/**", "charts/app/values.yaml", True),
        ("charts/**", "docs/charts/app.md", False),
        ("ct.yaml", "ct.yaml", True),
        ("ct.yaml", "sub/ct.yaml", False),
        ("ct.yaml", "ct_yaml", False),
        (".trivyignore*", ".trivyignore.yaml", True),
        ("*.md", "docs/guide.md", False),
        ("**/*.md", "docs/guide.md", True),
        ("**/*.md", "README.md", True),
        ("charts/**\n!charts/**/README.md", "charts/app/README.md", False),
        ("charts/**\n!charts/**/README.md", "charts/README.md", False),
        ("charts/**\n!charts/**/README.md\ncharts/app/**", "charts/app/README.md", True),
        ("  charts/**  \n\n  ct.yaml", "ct.yaml", True),
    ],
)
def test_patterns(paths, file, expected):
    assert matches(file, parse_paths(paths)) is expected


@pytest.mark.parametrize("paths", ["", "\n", "!docs/**", "charts/[ab]/**", "file?.md"])
def test_rejects_unusable_patterns(paths):
    with pytest.raises(ValueError):
        parse_paths(paths)


@pytest.fixture
def repo(tmp_path):
    """A repository whose HEAD merges a branch into main, like the checkout of a pull request."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "GIT_"))}
    env |= {
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "GITHUB_EVENT_NAME": "pull_request",
        "INPUT_PATHS": "charts/**",
    }
    work = tmp_path / "work"
    (work / "charts").mkdir(parents=True)

    def git(*args):
        identity = ["-c", "user.name=me", "-c", "user.email=me@example.com"]
        subprocess.run(["git", *identity, *args], cwd=work, env=env, check=True)

    def commit(message):
        git("add", "-A")
        git("commit", "-qm", message)

    def merge_request(change):
        (work / "charts" / "values.yaml").write_text("image: sample\nreplicas: 1\n")
        (work / "charts" / "keep.yaml").write_text("c: d\n")
        git("init", "-qb", "main")
        commit("initial")
        git("switch", "-qc", "feature")
        change(work)
        commit("change")
        git("switch", "-q", "main")
        # A newer commit on main must not count as a change of the pull request
        (work / "charts" / "other.yaml").write_text("a: b\n")
        commit("meanwhile on main")
        git("merge", "-q", "--no-ff", "-m", "merge", "feature")

    def detect(**extra):
        result = subprocess.run(
            [sys.executable, str(ACTION_DIR / "detect.py")],
            cwd=work,
            env=env | extra,
            capture_output=True,
            text=True,
            check=False,
        )
        output = tmp_path / "output"
        return result, output.read_text() if output.exists() else ""

    return git, merge_request, detect


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda work: (work / "README.md").write_text("docs\n"), "false"),
        (lambda work: (work / "charts" / "values.yaml").write_text("image: new\n"), "true"),
        (lambda work: (work / "charts" / "values.yaml").unlink(), "true"),
        (lambda work: (work / "charts" / "values.yaml").rename(work / "moved.yaml"), "true"),
        (lambda work: (work / "charts" / "grün und neu.yaml").write_text("a: b\n"), "true"),
    ],
    ids=["unrelated", "modified", "deleted", "moved away", "special characters"],
)
def test_pull_request(repo, change, expected):
    _, merge_request, detect = repo
    merge_request(change)
    result, output = detect()
    assert result.returncode == 0, result.stdout + result.stderr
    assert output == f"changed={expected}\n"


@pytest.mark.parametrize("event", ["push", "release", "workflow_dispatch"])
def test_other_events_always_count_as_changed(repo, event):
    _, merge_request, detect = repo
    merge_request(lambda work: (work / "README.md").write_text("docs\n"))
    assert detect(GITHUB_EVENT_NAME=event)[1] == "changed=true\n"


def test_fails_without_the_merge_commit(repo):
    git, merge_request, detect = repo
    merge_request(lambda work: (work / "README.md").write_text("docs\n"))
    git("checkout", "-q", "feature")
    result, output = detect()
    assert result.returncode == 1
    assert "fetch-depth: 2" in result.stdout
    assert output == ""


def test_action_is_valid():
    action = yaml.safe_load((ACTION_DIR / "action.yml").read_text(encoding="utf-8"))
    assert action["runs"]["using"] == "composite"
    assert action["inputs"]["paths"]["required"] is True
