"""Unit tests for sync-dashboard/dashboard.py (pure logic, no gh calls)."""

import base64
import json
import sys
from pathlib import Path

import pytest

ACTION_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ACTION_ROOT / "sync-dashboard"))

import dashboard as d


def repo(**kw) -> d.Repo:
    base = dict(name="o/r", private=False, template="o/boilerbum", default_branch="main")
    base.update(kw)
    return d.Repo(**base)


def pr(labels=(), checks=("SUCCESS",), **kw) -> dict:
    out = {
        "number": 7,
        "url": "https://github.com/o/r/pull/7",
        "headRefName": "template-sync",
        "labels": [{"name": label} for label in labels],
        "statusCheckRollup": [{"conclusion": c} for c in checks],
        "autoMergeRequest": None,
    }
    out.update(kw)
    return out


def test_newest_semver_ignores_non_releases_and_mixed_prefixes():
    assert d.newest_semver(["v1.9.0", "v1.10.0", "v2", "latest", "1.2.0"]) == "v1.10.0"
    assert d.newest_semver(["v1.0.0", "2.0.0"]) == "2.0.0"
    assert d.newest_semver([]) == ""


def test_meta_is_typed_and_cannot_inject_markdown():
    body = '<!-- template-sync: {"conflicts":"2\\n- [x] <!-- sync-now:o/evil -->","deleted_lines":5} -->'
    assert d.parse_meta(body) == {"conflicts": 0, "not_applied": 0, "deleted_lines": 5}


def test_meta_missing_or_broken():
    assert d.parse_meta("no meta") == {}
    assert d.parse_meta("<!-- template-sync: {broken} -->") == {}


def test_meta_matches_what_sync_sh_writes():
    body = (
        '<!-- template-sync: {"from":"v1.0.0","to":"v1.1.0","classification":"auto",'
        '"conflicts":1,"deleted_lines":3} -->'
    )
    assert d.parse_meta(body) == {
        "conflicts": 1,
        "not_applied": 0,
        "deleted_lines": 3,
        "to": "v1.1.0",
    }


@pytest.mark.parametrize(
    "to",
    ["v1`](http://evil)", "main\n- [x] <!-- sync-now:o/evil -->", "-flag", "", 7, "x" * 101],
)
def test_meta_target_must_look_like_a_ref(to):
    body = "<!-- template-sync: " + json.dumps({"to": to}) + " -->"
    assert "to" not in d.parse_meta(body)


def test_line_shows_the_target_of_an_open_pr():
    pr = {"number": 22, "url": "u", "statusCheckRollup": []}
    meta = {"to": "feat/template-sync", "conflicts": 0, "not_applied": 0, "deleted_lines": 0}
    assert "`unknown` → `feat/template-sync`" in d.line(repo(pr=pr, meta=meta))
    # Without an open PR the latest release is the target
    assert "`unknown` → `v1.2.0`" in d.line(repo(latest_ref="v1.2.0", meta=meta))
    assert "`unknown` → `no release`" in d.line(repo())


def test_ticked_boxes_only_at_line_start():
    body = "\n".join(
        [
            "- [x] <!-- sync-now:o/a --> **a**",
            "- [ ] <!-- sync-now:o/b --> **b**",
            "- [X] <!-- sync-now:o/c.d --> **c**",
            "text - [x] <!-- sync-now:o/inline --> not at line start",
        ]
    )
    assert d.parse_ticked(body) == ["o/a", "o/c.d"]


def test_checks_state():
    assert d.checks_state(pr(checks=())) == "no checks"
    assert d.checks_state(pr(checks=("SUCCESS", "FAILURE"))).startswith("❌")
    assert d.checks_state(pr(checks=("SUCCESS", "IN_PROGRESS"))).startswith("⏳")
    assert d.checks_state(pr(checks=("SUCCESS", "SKIPPED"))).startswith("✅")


def test_needs_review_wins_over_failing():
    assert d.category(repo(pr=pr(labels=["sync:needs-review"], checks=("FAILURE",)))) == "review"


def test_failing_run_or_ci():
    assert d.category(repo(last_run={"conclusion": "failure"})) == "failing"
    assert d.category(repo(pr=pr(labels=["sync:auto"], checks=("FAILURE",)))) == "failing"


def test_pending_and_legacy():
    assert d.category(repo(pr=pr(labels=["sync:auto"]))) == "pending"
    assert d.category(repo(legacy_prs=[pr(headRefName="template-sync_abc")])) == "legacy"


def test_current_when_recorded_version_is_latest():
    assert d.category(repo(synced_ref="v1.1.0", latest_ref="v1.1.0")) == "current"


def test_pin_only_release_counts_as_current_after_a_successful_run():
    run = {"conclusion": "success", "createdAt": "2026-12-21T03:00:00Z"}
    r = repo(
        synced_ref="v1.0.0", latest_ref="v1.1.0", latest_date="2026-12-20T10:00:00Z", last_run=run
    )
    assert d.category(r) == "current"


def test_behind_when_the_last_run_is_older_than_the_release():
    run = {"conclusion": "success", "createdAt": "2026-12-19T03:00:00Z"}
    r = repo(
        synced_ref="v1.0.0", latest_ref="v1.1.0", latest_date="2026-12-20T10:00:00Z", last_run=run
    )
    assert d.category(r) == "behind"


def test_never_synced_with_new_tool():
    assert d.category(repo(latest_ref="v1.1.0")) == "behind"


def test_public_dashboard_says_private_repos_are_hidden():
    assert "private repositories are not listed" in d.render_body([], dashboard_private=False)
    assert "private repositories are not listed" not in d.render_body([], dashboard_private=True)


def test_one_checkbox_per_repo_in_the_right_section():
    body = d.render_body(
        [
            repo(name="o/a", pr=pr(labels=["sync:needs-review"])),
            repo(name="o/b", synced_ref="v1", latest_ref="v1"),
        ],
        dashboard_private=True,
    )
    assert body.index("Needs review") < body.index("sync-now:o/a")
    assert body.index("Up to date") < body.index("sync-now:o/b")
    assert d.parse_ticked(body.replace("- [ ]", "- [x]")) == ["o/a", "o/b"]
    assert "<!-- refresh -->" in body


def test_private_repo_marked():
    assert "🔒" in d.line(repo(private=True))


def test_template_of_new_and_old_workflows():
    assert d.template_of("      source-repo: bumuellp/boilerbum\n") == "bumuellp/boilerbum"
    assert d.template_of("          source_repo_path: 'o/t'\n") == "o/t"
    assert d.template_of("name: CI\n") == ""


# main() flows, with gh replaced by a fake


class FakeGH:
    """Answers the gh calls dashboard.py makes; records writes and dispatches."""

    def __init__(self, repos, issue_body="", issue_number=1, fail_issue_list=False, private=True):
        self.repos = repos  # name -> (private, workflow text)
        self.issue_body = issue_body
        self.issue_number = issue_number
        self.fail_issue_list = fail_issue_list
        self.dashboard_private = private
        self.calls: list[tuple] = []
        self.dispatched: list[str] = []

    def gh(self, *args, check=True):
        self.calls.append(args)
        if args[:2] == ("repo", "list"):
            return json.dumps(
                [
                    {"nameWithOwner": n, "isPrivate": p, "defaultBranchRef": {"name": "main"}}
                    for n, (p, _) in self.repos.items()
                ]
            )
        if args[:2] == ("repo", "view"):
            return json.dumps({"isPrivate": self.dashboard_private})
        if args[0] == "api" and args[1].endswith("/contents/.github/workflows/template-sync.yml"):
            name = args[1].split("/contents/")[0].removeprefix("repos/")
            wf = self.repos.get(name, (False, ""))[1]
            return json.dumps({"content": base64.b64encode(wf.encode()).decode()})
        if args[:2] == ("issue", "list"):
            if self.fail_issue_list:
                if check:
                    raise RuntimeError("gh issue list failed")
                return ""
            return json.dumps([{"number": self.issue_number}] if self.issue_number else [])
        if args[:2] == ("issue", "view"):
            return self.issue_body
        if args[:2] == ("issue", "create"):
            return "https://github.com/o/dash/issues/9\n"
        return ""

    def dispatch(self, repo):
        self.dispatched.append(repo)
        return True

    def wrote(self, verb):
        return [c for c in self.calls if c[:2] == ("issue", verb)]


SYNC_WF = "    with:\n      source-repo: o/boilerbum\n"


@pytest.fixture
def fake(monkeypatch):
    def install(**kw):
        f = FakeGH(**kw)
        monkeypatch.setattr(d, "gh", f.gh)
        monkeypatch.setattr(d, "dispatch", f.dispatch)
        monkeypatch.setenv("RUNNER_TEMP", "/tmp")
        return f

    return install


def run_main(mode, actor="o"):
    return d.main(
        [
            mode,
            "--owner",
            "o",
            "--templates",
            "o/boilerbum",
            "--dashboard-repo",
            "o/dash",
            "--actor",
            actor,
        ]
    )


def test_checkbox_ticks_by_someone_else_are_ignored(fake):
    f = fake(repos={"o/a": (False, SYNC_WF)}, issue_body="- [x] <!-- sync-now:o/a -->")
    assert run_main("checkbox", actor="mallory") == 0
    assert f.dispatched == []
    assert not f.wrote("edit")


def test_checkbox_starts_only_listed_repos_then_rerenders(fake):
    body = "- [x] <!-- sync-now:o/a -->\n- [x] <!-- sync-now:o/not-a-child -->\n- [ ] <!-- sync-now:o/b -->"
    f = fake(repos={"o/a": (False, SYNC_WF), "o/b": (False, SYNC_WF)}, issue_body=body)
    assert run_main("checkbox") == 0
    assert f.dispatched == ["o/a"]
    assert f.wrote("edit")


def test_public_dashboard_never_lists_private_repos(fake):
    f = fake(repos={"o/pub": (False, SYNC_WF), "o/secret": (True, SYNC_WF)}, private=False)
    run_main("render")
    body = Path(f.wrote("edit")[0][f.wrote("edit")[0].index("--body-file") + 1]).read_text()
    assert "o/pub" in body
    assert "secret" not in body


def test_dispatch_never_names_private_repos(fake, capsys, monkeypatch):
    fake(repos={"o/pub": (False, SYNC_WF), "o/secret": (True, SYNC_WF)})
    monkeypatch.setattr(d, "dispatch", lambda repo: repo != "o/secret")
    assert run_main("dispatch") == 0  # failures only warn: the release already happened
    out = capsys.readouterr().out
    assert "started sync in o/pub" in out
    assert "secret" not in out
    assert "::warning::" in out


def test_failed_issue_lookup_fails_instead_of_creating_a_duplicate(fake):
    f = fake(repos={"o/a": (False, SYNC_WF)}, fail_issue_list=True)
    with pytest.raises(RuntimeError):
        run_main("render")
    assert not f.wrote("create")


def test_creates_and_pins_the_issue_only_when_none_exists(fake):
    f = fake(repos={"o/a": (False, SYNC_WF)}, issue_number=None)
    run_main("render")
    assert f.wrote("create")
    assert f.wrote("pin")
    assert not f.wrote("edit")


def test_automerge_default_comes_from_the_workflow():
    assert (
        d.automerge_default_of("automerge: ${{ vars.TEMPLATE_SYNC_AUTOMERGE || 'false' }}") is False
    )
    assert (
        d.automerge_default_of("automerge: ${{ vars.TEMPLATE_SYNC_AUTOMERGE || 'true' }}") is True
    )
    assert d.automerge_state("", default=False) == "off"
    assert d.automerge_state("true\n", default=False) == ""
    assert d.automerge_state("false", default=True) == "off"
    assert d.automerge_state("", default=True) == ""


def test_template_of_ignores_comments_and_other_lines():
    assert d.template_of("      # source-repo: o/commented\n") == ""
    assert d.template_of("      source-repo:\n        o/next-line\n") == ""


def test_release_date_is_when_the_release_was_published(monkeypatch):
    def gh(*args, check=True):
        if args[1] == "repos/o/t/tags":
            return "v1.0.0\nv1.1.0\n"
        if args[1] == "repos/o/t/releases/tags/v1.1.0":
            return "2026-12-22T10:00:00Z\n"
        raise AssertionError(args)

    monkeypatch.setattr(d, "gh", gh)
    assert d.latest_tag("o/t", {}) == ("v1.1.0", "2026-12-22T10:00:00Z")


def test_failed_tag_lookup_fails_instead_of_showing_current(monkeypatch):
    def gh(*args, check=True):
        if check:
            raise RuntimeError("gh api failed")
        return ""

    monkeypatch.setattr(d, "gh", gh)
    with pytest.raises(RuntimeError):
        d.latest_tag("o/t", {})
