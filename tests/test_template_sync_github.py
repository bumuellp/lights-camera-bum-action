"""Tests for template-sync/sync.py: pushing and PRs, with a bare repo as origin and a fake gh."""

import re
from pathlib import Path

import pytest
from template_sync_support import Repos


@pytest.fixture
def r(tmp_path):
    repos = Repos(tmp_path)
    repos.make_child()
    repos.record_state()
    repos.add_origin()
    repos.write(repos.tpl / ".editorconfig", "root = true\nindent_size = 4\n")
    repos.tag_template("v1.1.0")
    return repos


def clone_as_human(r: Repos):
    human = r.tmp / "human"
    r.git(r.tmp, "clone", "-q", str(r.origin), str(human))
    return human


def human_commit_on_branch(r: Repos) -> None:
    """Somebody else pushes a commit to the sync branch on origin."""
    human = clone_as_human(r)
    r.git(human, "checkout", "-q", "template-sync")
    with open(human / "shared.txt", "a") as fh:
        fh.write("fix\n")
    r.commit(human, "human fix", "-c", "user.email=human@example.com")
    r.git(human, "push", "-q", "origin", "template-sync")


def test_opens_a_pr_with_labels_and_enables_auto_merge_for_a_safe_update(r):
    run = r.sync(live=True)
    assert run.code == 0, run.output
    assert run["status"] == "opened"
    assert run["pr_number"] == "7"
    assert r.remote_head()
    assert re.search(r"pr create .*--label template-sync --label sync:auto", r.gh_calls())
    assert "pr merge 7 --auto --squash" in r.gh_calls()


def test_updates_the_existing_pr_in_place_and_swaps_labels(r):
    r.set_open_prs((7, False))
    run = r.sync(live=True)
    assert run["status"] == "updated"
    assert re.search(
        r"pr edit 7 .*--add-label template-sync,sync:auto --remove-label sync:needs-review",
        r.gh_calls(),
    )
    assert "pr create" not in r.gh_calls()


def test_needs_review_prs_never_get_auto_merge(r):
    r.replace(r.child / "shared.txt", "line1", "line1 local")
    r.child_commit("local")
    r.replace(r.tpl / "shared.txt", "line1", "line1 template")
    r.tag_template("v1.2.0")
    run = r.sync(live=True)
    assert run["classification"] == "needs-review"
    assert "--label sync:needs-review" in r.gh_calls()
    assert "pr merge 7 --disable-auto" in r.gh_calls()
    assert "--auto --squash" not in r.gh_calls()


def test_automerge_false_opens_the_pr_without_auto_merge(r):
    run = r.sync(live=True, AUTOMERGE="false")
    assert run["status"] == "opened"
    assert "--auto --squash" not in r.gh_calls()


def test_leaves_the_branch_alone_while_its_pr_is_open_and_has_someone_elses_commits(r):
    r.sync(live=True)
    human_commit_on_branch(r)
    before = r.remote_head()
    run = r.sync(live=True)
    assert run["status"] == "skipped-human-edits"
    assert r.remote_head() == before


def test_takes_the_branch_over_again_once_the_pr_with_someone_elses_commits_is_gone(r):
    r.sync(live=True)
    human_commit_on_branch(r)
    r.set_open_prs()  # the PR was merged (squash) or closed
    before = r.remote_head()
    run = r.sync(live=True)
    assert run["status"] == "opened"
    assert r.remote_head() != before


def test_does_not_push_again_when_nothing_changed(r):
    r.sync(live=True)
    before = r.remote_head()
    run = r.sync(live=True)
    assert run["status"] == "updated"
    assert r.remote_head() == before


def test_a_pr_closed_without_merging_skips_that_template_version(r):
    r.add_closed_pr("v1.1.0")
    run = r.sync(live=True)
    assert run["status"] == "skipped-closed"
    assert "pr create" not in r.gh_calls()


def test_a_closed_pr_for_an_older_version_does_not_block_a_newer_one(r):
    r.add_closed_pr("v1.0.5")
    run = r.sync(live=True)
    assert run["status"] == "opened"


def test_closes_a_stale_pr_when_the_repository_already_matches_the_template(r):
    sha = r.git(r.tpl, "rev-parse", "v1.1.0").strip()
    r.write(r.child / ".templatesync-version", f"source=owner/template\nref=v1.1.0\nsha={sha}\n")
    r.child_commit("state")
    r.git(r.child, "push", "-q", "origin", "main")
    r.set_open_prs((7, False))
    run = r.sync(live=True)
    assert run["status"] == "up-to-date"
    assert "pr close 7 --delete-branch" in r.gh_calls()


def test_builds_on_the_base_branch_even_when_another_branch_is_checked_out(r):
    r.git(r.child, "checkout", "-q", "-b", "feature")
    r.write(r.child / "feature.txt", "wip\n")
    r.child_commit("wip")
    run = r.sync(live=True)
    assert run["status"] == "opened"
    assert "feature.txt" not in r.git(r.origin, "ls-tree", "--name-only", "template-sync")


def test_githubs_update_branch_merge_commit_does_not_freeze_the_sync_pr(r):
    r.sync(live=True)
    human = clone_as_human(r)
    r.git(human, "checkout", "-q", "main")
    r.write(human / "unrelated.txt", "unrelated\n")
    r.commit(human, "main moves on", "-c", "user.email=human@example.com")
    r.git(human, "push", "-q", "origin", "main")
    r.git(human, "checkout", "-q", "template-sync")
    r.git(human, "-c", "user.email=human@example.com", "merge", "-q", "--no-edit", "main")
    r.git(human, "push", "-q", "origin", "template-sync")
    r.set_open_prs((7, False))
    r.git(r.child, "checkout", "-q", "main")
    r.git(r.child, "pull", "-q", "--ff-only", "origin", "main")
    run = r.sync(live=True)
    assert run["status"] == "updated"


def test_a_pr_from_a_forks_template_sync_branch_is_never_touched(r):
    r.set_open_prs((9, True))  # someone else's fork, same branch name
    run = r.sync(live=True)
    assert run["status"] == "opened"
    assert run["pr_number"] == "7"
    assert "pr edit 9" not in r.gh_calls()
    assert "pr merge 9" not in r.gh_calls()


def test_a_closed_fork_pr_cannot_skip_a_version(r):
    r.add_closed_pr("v1.1.0", fork=True)
    assert r.sync(live=True)["status"] == "opened"


def test_a_pr_the_sync_closed_itself_does_not_skip_the_version(r):
    r.add_closed_pr("v1.1.0", labels=("template-sync", "sync:superseded"))
    assert r.sync(live=True)["status"] == "opened"


def test_closing_a_stale_pr_marks_it_as_superseded(r):
    sha = r.git(r.tpl, "rev-parse", "v1.1.0").strip()
    r.write(r.child / ".templatesync-version", f"source=owner/template\nref=v1.1.0\nsha={sha}\n")
    r.child_commit("state")
    r.set_open_prs((7, False))
    r.sync(live=True)
    calls = r.gh_calls()
    assert calls.index("pr edit 7 --add-label sync:superseded") < calls.index("pr close 7")


def test_assignees_are_set_on_new_prs(r):
    r.sync(live=True, PR_ASSIGNEES="octocat")
    assert re.search(r"pr create .*--assignee octocat", r.gh_calls())


def test_a_rejected_push_fails_the_run(r):
    hook = r.origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'protected branch' >&2\nexit 1\n")
    hook.chmod(0o755)
    run = r.sync(live=True, SIGNED_COMMITS="false")
    assert run.code == 1
    assert "protected branch" in run.output
    assert "pr create" not in r.gh_calls()


def test_a_stale_pr_that_cannot_be_labelled_is_left_open(r):
    sha = r.git(r.tpl, "rev-parse", "v1.1.0").strip()
    r.write(r.child / ".templatesync-version", f"source=owner/template\nref=v1.1.0\nsha={sha}\n")
    r.child_commit("state")
    r.set_open_prs((7, False))
    gh = r.fake / "bin" / "gh"
    gh.write_text(gh.read_text() + 'if args[:2] == ["pr", "edit"]:\n    sys.exit(1)\n')
    r.sync(live=True)
    assert "pr close 7" not in r.gh_calls()


# Signed commits: GitHub creates the sync commit through its API


def remote_branches(r: Repos) -> list[str]:
    return r.git(r.origin, "for-each-ref", "--format=%(refname:short)", "refs/heads/").split()


def remote_commit(r: Repos, rev: str = "template-sync") -> str:
    """committer | author | Template-sync trailer"""
    fmt = "%cn|%an|%(trailers:key=Template-sync,valueonly,separator=%x2C)"
    return r.git(r.origin, "log", "-1", f"--format={fmt}", rev).strip()


def make_executable(path: Path) -> None:
    path.chmod(0o755)


def test_the_sync_commit_is_created_by_github_on_top_of_main(r):
    run = r.sync(live=True)
    assert run.code == 0, run.output
    assert "api graphql --input -" in r.gh_calls()
    assert remote_commit(r) == "GitHub|token-user|owner/template"
    assert r.git(r.origin, "rev-parse", "template-sync^") == r.git(r.origin, "rev-parse", "main")
    assert r.git(r.origin, "rev-parse", "template-sync^{tree}") == r.git(
        r.child, "rev-parse", "template-sync^{tree}"
    )
    assert remote_branches(r) == ["main", "template-sync"]


def test_an_open_pr_is_updated_through_a_short_lived_branch_and_stays_signed(r):
    r.sync(live=True)
    first = r.remote_head()
    earlier_calls = len(r.gh_calls())
    r.set_open_prs((7, False))
    r.replace(r.tpl / "shared.txt", "line5", "line5 v1.2")
    r.tag_template("v1.2.0")
    run = r.sync(live=True)
    # The earlier API commit is authored by the token's account: the trailer marks it as the sync's own.
    assert run["status"] == "updated", run.output
    assert r.remote_head() != first
    assert remote_commit(r) == "GitHub|token-user|owner/template"
    assert r.git(r.origin, "rev-parse", "template-sync^") == r.git(r.origin, "rev-parse", "main")
    assert "line5 v1.2" in r.git(r.origin, "show", "template-sync:shared.txt")
    calls = r.gh_calls()[earlier_calls:]
    assert re.search(r"ref=refs/heads/template-sync-signing-[0-9a-f]{8} ", calls)
    assert "ref=refs/heads/template-sync " not in calls  # the PR branch never points at main
    assert remote_branches(r) == ["main", "template-sync"]


def test_commits_by_the_token_account_without_the_trailer_are_someone_elses(r):
    r.sync(live=True)
    human = clone_as_human(r)
    r.git(human, "checkout", "-q", "template-sync")
    r.write(human / "shared.txt", "edited in the web UI\n")
    r.commit(human, "web edit", "-c", "user.email=token-user@example.com")
    r.git(human, "push", "-q", "origin", "template-sync")
    r.set_open_prs((7, False))
    before = r.remote_head()
    assert r.sync(live=True)["status"] == "skipped-human-edits"
    assert r.remote_head() == before


def test_a_sync_commit_from_before_signed_commits_is_replaced_by_a_signed_one(r):
    r.sync(live=True, SIGNED_COMMITS="false")
    human = clone_as_human(r)  # rewrite it as an older sync version did: no trailer
    r.git(human, "checkout", "-q", "template-sync")
    r.git(
        human, "-c", "user.name=github-actions[bot]",
        "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "commit", "-q", "--amend", "--reset-author", "-m", "chore(template): sync template to v1.1.0",
    )  # fmt: skip
    r.git(human, "push", "-q", "--force", "origin", "template-sync")
    r.set_open_prs((7, False))
    run = r.sync(live=True)
    assert run["status"] == "updated", run.output
    assert remote_commit(r) == "GitHub|token-user|owner/template"
    before = r.remote_head()
    assert r.sync(live=True)["status"] == "updated"
    assert r.remote_head() == before  # replaced once, not on every run


def test_an_unsigned_fallback_commit_is_not_pushed_again_on_every_run(r):
    make_executable(r.write(r.tpl / "run.sh", "#!/bin/sh\n"))
    r.tag_template("v1.2.0")
    r.sync(live=True)
    r.set_open_prs((7, False))
    before = r.remote_head()
    assert r.sync(live=True)["status"] == "updated"
    assert r.remote_head() == before


def test_a_new_executable_file_is_pushed_unsigned_with_a_warning(r):
    make_executable(r.write(r.tpl / "run.sh", "#!/bin/sh\n"))
    r.tag_template("v1.2.0")
    run = r.sync(live=True)
    assert run["status"] == "opened", run.output
    assert "unsigned sync commit" in run.output
    assert "run.sh (file mode 000000 -> 100755)" in run.output
    assert "api graphql" not in r.gh_calls()
    assert r.git(r.origin, "ls-tree", "template-sync", "run.sh").startswith("100755")
    assert remote_commit(r) == "github-actions[bot]|github-actions[bot]|owner/template"


def test_a_base_commit_github_does_not_have_yet_is_pushed_unsigned(r):
    r.write(r.child / "local.txt", "not pushed\n")
    r.child_commit("local, not pushed")
    run = r.sync(live=True)
    assert run["status"] == "opened", run.output
    assert "(not on GitHub yet)" in run.output
    assert "api graphql" not in r.gh_calls()


def test_a_commit_github_got_wrong_is_replaced_by_the_local_one(r):
    make_executable(r.write(r.tpl / "tool.sh", "echo 1\n"))
    r.tag_template("v1.2.0")
    make_executable(r.write(r.child / "tool.sh", "echo 1\n"))
    r.record_state("v1.2.0")
    r.git(r.child, "push", "-q", "origin", "main")
    r.replace(r.tpl / "tool.sh", "echo 1", "echo 2")
    r.tag_template("v1.3.0")
    run = r.sync(live=True, FAKE_GH_DROP_MODES="1")
    assert run["status"] == "opened", run.output
    assert "api graphql" in r.gh_calls()
    assert "differs from the local one" in run.output
    assert r.git(r.origin, "ls-tree", "template-sync", "tool.sh").startswith("100755")
    assert remote_commit(r).startswith("github-actions[bot]|github-actions[bot]|")
    assert remote_branches(r) == ["main", "template-sync"]


def test_an_api_error_fails_the_run_and_leaves_no_branch_behind(r):
    run = r.sync(live=True, FAKE_GH_GRAPHQL_FAIL="1")
    assert run.code == 1
    assert "Resource not accessible" in run.output
    assert "pr create" not in r.gh_calls()
    assert remote_branches(r) == ["main"]


def test_signed_commits_false_pushes_the_local_commit(r):
    run = r.sync(live=True, SIGNED_COMMITS="false")
    assert run["status"] == "opened", run.output
    assert "api " not in r.gh_calls().replace("pr ", "")
    assert remote_commit(r) == "github-actions[bot]|github-actions[bot]|owner/template"
