"""Tests for template-sync/sync.py: the 3-way update, against throwaway local git repos."""

import os

import pytest
from template_sync_support import Repos


@pytest.fixture
def r(tmp_path):
    return Repos(tmp_path)


def test_up_to_date_when_the_recorded_version_is_the_latest_release(r):
    r.make_child()
    r.record_state()
    run = r.sync()
    assert run.code == 0
    assert run["status"] == "up-to-date"


def test_a_pin_only_template_release_produces_no_pr_and_renovates_pin_is_kept(r):
    r.make_child()
    r.replace(r.child / ".github/workflows/ci.yml", "aaaaaaa # v1.0.0", "ccccccc # v1.2.0")
    r.child_commit("renovate")
    r.record_state()
    r.replace(r.tpl / ".github/workflows/ci.yml", "aaaaaaa # v1.0.0", "bbbbbbb # v1.1.0")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert run["status"] == "no-changes"
    assert run["pins_only"] == ".github/workflows/ci.yml"


def test_template_change_plus_pin_bump_in_the_same_file_keeps_the_local_pin(r):
    r.make_child()
    r.replace(r.child / ".github/workflows/ci.yml", "aaaaaaa # v1.0.0", "ccccccc # v1.2.0")
    r.child_commit("renovate")
    r.record_state()
    ci = r.tpl / ".github/workflows/ci.yml"
    r.replace(ci, "aaaaaaa # v1.0.0", "bbbbbbb # v1.1.0")
    r.replace(ci, "name: CI\n", "name: CI pipeline\n")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert run["status"] == "dry-run"
    text = (r.child / ".github/workflows/ci.yml").read_text()
    assert "name: CI pipeline" in text
    assert "ccccccc # v1.2.0" in text


def test_untouched_file_is_updated_and_the_pr_is_safe(r):
    r.make_child()
    r.record_state()
    r.write(r.tpl / ".editorconfig", "root = true\nindent_size = 4\n")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert run["classification"] == "auto"
    assert run["updated"] == ".editorconfig"
    assert "indent_size = 4" in (r.child / ".editorconfig").read_text()
    state = (r.child / ".templatesync-version").read_text()
    assert "\nsha=" in state
    assert "\nref=v1.1.0\n" in state


def test_local_changes_survive_a_non_overlapping_template_change(r):
    r.make_child()
    r.replace(r.child / "shared.txt", "line1", "line1 local")
    r.child_commit("local")
    r.record_state()
    r.replace(r.tpl / "shared.txt", "line5", "line5 template")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert run["merged"] == "shared.txt"
    assert run["classification"] == "needs-review"  # by default
    text = (r.child / "shared.txt").read_text()
    assert "line1 local" in text
    assert "line5 template" in text


def test_overlapping_changes_become_conflict_markers_instead_of_silent_overwrites(r):
    r.make_child()
    r.replace(r.child / "shared.txt", "line3", "line3 local")
    r.child_commit("local")
    r.record_state()
    r.replace(r.tpl / "shared.txt", "line3", "line3 template")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert run["conflicts"] == "shared.txt"
    assert run["classification"] == "needs-review"
    text = (r.child / "shared.txt").read_text()
    assert "\n<<<<<<<" in "\n" + text
    assert "line3 local" in text


def test_a_file_the_template_deleted_is_kept_when_it_was_changed_locally(r):
    r.make_child()
    with open(r.child / "old.txt", "a") as fh:
        fh.write("local edit\n")
    r.child_commit("local")
    r.record_state()
    r.git(r.tpl, "rm", "-q", "old.txt")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert run["kept_local_changes"] == "old.txt"
    assert run["classification"] == "needs-review"
    assert (r.child / "old.txt").is_file()


def test_a_file_the_template_deleted_is_removed_when_unchanged_locally(r):
    r.make_child()
    r.record_state()
    r.git(r.tpl, "rm", "-q", "old.txt")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert run["deleted"] == "old.txt"
    assert not (r.child / "old.txt").exists()


def test_ignored_files_are_never_synced(r):
    r.make_child()
    r.record_state()
    r.write(r.tpl / "README.md", "new template readme\n")
    r.write(r.tpl / ".editorconfig", "root = true\nindent_size = 4\n")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert "child readme" in (r.child / "README.md").read_text()
    assert run["updated"] == ".editorconfig"


def test_local_ignore_file_adds_patterns_and_bang_re_includes_a_template_ignored_path(r):
    r.make_child()
    r.write(r.child / ".templatesyncignore", ".editorconfig\n!README.md\n")
    r.child_commit("ignore")
    r.record_state()
    r.write(r.tpl / "README.md", "new template readme\n")
    r.write(r.tpl / ".editorconfig", "root = true\nindent_size = 4\n")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert "indent_size = 2" in (r.child / ".editorconfig").read_text()
    assert run["conflicts"] == "README.md"  # local and template both changed it


def test_a_locally_deleted_file_stays_deleted(r):
    r.make_child()
    r.git(r.child, "rm", "-q", "shared.txt")
    r.child_commit("drop")
    r.record_state()
    r.replace(r.tpl / "shared.txt", "line5", "line5 template")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert run["kept_local_deletion"] == "shared.txt"
    assert not (r.child / "shared.txt").exists()


def test_bootstrap_without_a_state_file_guesses_the_closest_template_version(r):
    r.write(r.tpl / ".editorconfig", "root = true\nindent_size = 3\n")
    r.tag_template("v1.1.0")
    r.make_child("v1.1.0")
    r.replace(r.tpl / "shared.txt", "line5", "line5 template")
    r.tag_template("v1.2.0")
    run = r.sync()
    assert run["bootstrapped"] == "true"
    assert run["from"] == "v1.1.0"
    assert run["updated"] == "shared.txt"
    assert run["classification"] == "needs-review"


def test_large_removals_need_review(r):
    r.make_child()
    r.record_state()
    r.write(r.tpl / "shared.txt", "line1\n")
    r.tag_template("v1.1.0")
    run = r.sync(MAX_DELETED_LINES="2")
    assert run["classification"] == "needs-review"


def test_without_release_tags_it_syncs_the_default_branch_and_needs_review(r):
    r.git(r.tpl, "tag", "-d", "v1.0.0")
    r.make_child("main")
    r.record_state("main")
    r.write(r.tpl / ".editorconfig", "root = true\nindent_size = 4\n")
    r.commit(r.tpl, "change")
    run = r.sync()
    assert run["to"].startswith("main@")
    assert run["classification"] == "needs-review"


def test_bootstrap_on_an_up_to_date_repo_only_records_the_version_as_a_safe_pr(r):
    r.make_child()
    run = r.sync()
    assert run["status"] == "dry-run"
    assert run["classification"] == "auto"
    files = r.git(r.child, "show", "--name-only", "--format=", "HEAD").strip()
    assert files == ".templatesync-version"


def test_bootstrap_on_a_drifted_repo_records_the_guess_but_needs_review(r):
    r.make_child()
    r.write(r.child / "shared.txt", "".join(f"{i}\n" for i in range(1, 41)))
    r.child_commit("drift")
    run = r.sync()
    assert run["classification"] == "needs-review"


def test_paths_with_non_ascii_characters_spaces_and_glob_characters_are_synced(r):
    r.write(r.tpl / "dé jà.txt", "a\n")
    r.write(r.tpl / "star*.txt", "b\n")
    r.tag_template("v1.1.0")
    r.make_child("v1.1.0")
    r.record_state("v1.1.0")
    r.write(r.tpl / "dé jà.txt", "a2\n")
    r.write(r.tpl / "star*.txt", "b2\n")
    r.tag_template("v1.2.0")
    run = r.sync()
    assert run["status"] == "dry-run"
    assert (r.child / "dé jà.txt").read_text() == "a2\n"
    assert (r.child / "star*.txt").read_text() == "b2\n"


def test_refuses_to_run_with_uncommitted_changes(r):
    """Otherwise local work would land in the sync commit."""
    r.make_child()
    r.record_state()
    with open(r.child / "shared.txt", "a") as fh:
        fh.write("wip\n")
    r.write(r.tpl / ".editorconfig", "root = true\nindent_size = 4\n")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert run.code != 0
    assert "uncommitted" in run.output
    assert "wip" in (r.child / "shared.txt").read_text()


def test_an_unknown_source_ref_fails_with_a_clear_message(r):
    r.make_child()
    run = r.sync(SOURCE_REF="nope")
    assert run.code != 0
    assert "neither a tag nor a branch" in run.output


def test_template_refs_are_cleaned_up_afterwards(r):
    r.make_child()
    r.record_state()
    r.sync()
    assert r.git(r.child, "for-each-ref", "refs/template/") == ""


def test_inside_github_actions_errors_reach_the_log_as_annotations(r):
    r.make_child()
    run = r.sync(GITHUB_ACTIONS="true", SOURCE_REF="nope")
    assert run.code != 0
    assert "::error::source-ref 'nope' is neither a tag nor a branch" in run.output


def test_inside_github_actions_results_are_written_as_step_outputs(r):
    r.make_child()
    r.record_state()
    r.write(r.tpl / ".editorconfig", "root = true\nindent_size = 4\n")
    r.tag_template("v1.1.0")
    out = r.tmp / "out"
    run = r.sync(GITHUB_ACTIONS="true", GITHUB_OUTPUT=str(out))
    assert run.code == 0
    lines = out.read_text().splitlines()
    assert "status=dry-run" in lines
    assert "classification=auto" in lines
    assert "template_ref=v1.1.0" in lines


def test_a_change_to_a_non_utf8_text_file_is_applied_not_mistaken_for_pins_only(r):
    r.write(r.tpl / "latin1.txt", b"caf\xe9 1\n")
    r.tag_template("v1.1.0")
    r.make_child("v1.1.0")
    r.record_state("v1.1.0")
    r.write(r.tpl / "latin1.txt", b"caf\xe9 2\n")
    r.tag_template("v1.2.0")
    run = r.sync()
    assert run["updated"] == "latin1.txt"
    assert (r.child / "latin1.txt").read_bytes() == b"caf\xe9 2\n"


def test_a_mode_only_template_change_is_applied(r):
    r.make_child()
    r.record_state()
    (r.tpl / "shared.txt").chmod(0o755)
    r.tag_template("v1.1.0")
    run = r.sync()
    assert run["updated"] == "shared.txt"
    assert os.access(r.child / "shared.txt", os.X_OK)
    assert r.git(r.child, "ls-tree", "HEAD", "shared.txt").startswith("100755")


def test_an_invalid_ignore_pattern_fails_loudly_instead_of_reporting_no_changes(r):
    r.make_child()
    r.record_state()
    with open(r.child / ".templatesyncignore", "a") as fh:
        fh.write("shared.txt\n../outside\n")
    r.child_commit("bad ignore")
    with open(r.tpl / "shared.txt", "a") as fh:
        fh.write("changed\n")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert run.code != 0
    assert "Invalid pattern '../outside'" in run.output


def test_gitignore_style_root_patterns_work(r):
    r.make_child()
    r.record_state()
    with open(r.child / ".templatesyncignore", "a") as fh:
        fh.write("/shared.txt\n")
    r.child_commit("ignore shared")
    with open(r.tpl / "shared.txt", "a") as fh:
        fh.write("changed\n")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert run.code == 0
    assert run["status"] == "no-changes"


def test_an_untouched_crlf_file_is_updated_not_turned_into_a_conflict(r):
    r.write(r.tpl / "win.bat", b"a\r\nb\r\n")
    r.commit(r.tpl, "crlf")
    r.git(r.tpl, "tag", "-f", "v1.0.0")
    r.make_child()
    r.record_state()
    r.write(r.tpl / "win.bat", b"a\r\nb\r\nc\r\n")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert run["updated"] == "win.bat"
    assert run["conflicts"] == ""
    assert (r.child / "win.bat").read_bytes() == b"a\r\nb\r\nc\r\n"


def test_symlinks_from_the_template_are_left_to_a_person_never_written_as_files(r):
    r.make_child()
    r.record_state()
    (r.tpl / "link.txt").symlink_to("shared.txt")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert run["not_applied"] == "link.txt"
    assert not os.path.lexists(r.child / "link.txt")


def test_file_names_that_are_not_utf8_are_synced(r):
    name = os.fsdecode(b"caf\xe9.txt")  # Latin-1 name, as bytes on disk
    r.write(r.tpl / name, "a\n")
    r.tag_template("v1.1.0")
    r.make_child("v1.1.0")
    r.record_state("v1.1.0")
    r.write(r.tpl / name, "a2\n")
    r.tag_template("v1.2.0")
    run = r.sync()
    assert run.code == 0, run.output
    assert (r.child / name).read_text() == "a2\n"


def test_a_binary_file_changed_on_both_sides_is_listed_to_change_by_hand(r):
    r.write(r.tpl / "logo.bin", b"\x00\x01template-v1")
    r.commit(r.tpl, "logo")
    r.git(r.tpl, "tag", "-f", "v1.0.0")
    r.make_child()
    r.write(r.child / "logo.bin", b"\x00\x01local")
    r.child_commit("local logo")
    r.record_state()
    r.write(r.tpl / "logo.bin", b"\x00\x01template-v2")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert run["not_applied"] == "logo.bin"
    assert run["conflicts"] == ""
    assert run["classification"] == "needs-review"
    body = run.output
    assert "Not applied: change these by hand" in body
    assert "<<<<<<<" not in body  # no misleading "fix the markers" instructions


def test_a_symlink_here_is_never_written_through(r):
    r.make_child()
    (r.child / "real.cfg").write_text((r.child / ".editorconfig").read_text())
    (r.child / ".editorconfig").unlink()
    (r.child / ".editorconfig").symlink_to("real.cfg")
    r.child_commit("editorconfig is a link here")
    r.record_state()
    r.write(r.tpl / ".editorconfig", "root = true\nindent_size = 4\n")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert run["not_applied"] == ".editorconfig"
    assert "indent_size = 2" in (r.child / "real.cfg").read_text()
    assert r.git(r.child, "status", "--porcelain") == ""


def test_runs_from_a_subdirectory_like_from_the_root(r):
    r.make_child()
    r.record_state()
    r.write(r.tpl / ".editorconfig", "root = true\nindent_size = 4\n")
    r.tag_template("v1.1.0")
    (r.child / ".github").mkdir(exist_ok=True)
    r.child = r.child / ".github"  # run the sync from here
    run = r.sync()
    assert run["updated"] == ".editorconfig"


def test_invalid_settings_fail_with_a_clear_message(r):
    r.make_child()
    run = r.sync(MAX_DELETED_LINES="fifty")
    assert run.code == 1
    assert "MAX_DELETED_LINES must be a whole number" in run.output
    assert "Traceback" not in run.output


def test_nothing_is_written_through_a_symlinked_folder(r, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    r.make_child()
    (r.child / "docs").symlink_to(outside)
    r.child_commit("docs lives elsewhere")
    r.record_state()
    r.write(r.tpl / "docs" / "new.md", "hello\n")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert run.code == 0, run.output
    assert run["not_applied"] == "docs/new.md"
    assert list(outside.iterdir()) == []


def test_a_file_where_the_template_has_a_folder_is_left_to_a_person(r):
    r.make_child()
    r.write(r.child / "docs", "a file here\n")
    r.child_commit("docs is a file")
    r.record_state()
    r.write(r.tpl / "docs" / "new.md", "hello\n")
    r.tag_template("v1.1.0")
    run = r.sync()
    assert run.code == 0, run.output
    assert run["not_applied"] == "docs/new.md"
    assert (r.child / "docs").read_text() == "a file here\n"
