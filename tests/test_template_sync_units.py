"""Unit tests for template-sync's pure parts: classification, PR body, config, ignore rules."""

import importlib.util
import sys
from pathlib import Path

import pytest

ACTION_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ACTION_ROOT / "template-sync"))

from commands import SyncError
from config import Config
from ignore import excludes, read_patterns
from report import Changes, Outcome, classify, parse_meta, render_body


def outcome(**kw) -> Outcome:
    o = Outcome("o/t", "main", "a" * 40, "v1.0.0", "b" * 40, "v1.1.0", Changes())
    for key, value in kw.items():
        setattr(o, key, value)
    return o


def changes(**kw) -> Changes:
    return Changes(**{k: list(v) for k, v in kw.items()})


# classify


@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        ({"changes": changes(updated=["a"])}, "auto"),
        ({"changes": changes(added=["a"], deleted=["b"]), "deleted_lines": 50}, "auto"),
        ({"changes": changes(updated=["a"]), "deleted_lines": 51}, "needs-review"),
        ({"changes": changes(conflicts=["a"])}, "needs-review"),
        ({"changes": changes(not_applied=["a"])}, "needs-review"),
        ({"changes": changes(kept_local_changes=["a"])}, "needs-review"),
        ({"changes": changes(merged=["a"])}, "needs-review"),
        ({"changes": changes(updated=["a"]), "bootstrapped": True}, "needs-review"),
        ({"changes": changes(updated=["a"]), "version_note": "branch"}, "needs-review"),
        ({"state_only": True, "bootstrapped": True, "best_score": 10}, "auto"),
        ({"state_only": True, "bootstrapped": True, "best_score": 11}, "needs-review"),
    ],
)
def test_classify(kw, expected):
    classification, reasons = classify(
        outcome(**kw), max_deleted_lines=50, automerge_on_merged=False
    )
    assert classification == expected
    assert bool(reasons) == (expected == "needs-review")


def test_clean_merges_can_count_as_safe():
    o = outcome(changes=changes(merged=["a"]))
    assert classify(o, max_deleted_lines=50, automerge_on_merged=True)[0] == "auto"


# render_body


def test_body_lists_files_and_gives_conflict_instructions_only_when_there_are_markers():
    o = outcome(changes=changes(updated=["u.txt"], not_applied=["logo.png"]))
    body = render_body(o, *classify(o, 50, False))
    assert "### Not applied: change these by hand\n\n- `logo.png`" in body
    assert "### Updated (unchanged here)\n\n- `u.txt`" in body
    assert "<<<<<<<" not in body
    o = outcome(changes=changes(conflicts=["c.txt"]))
    assert "fix the `<<<<<<<` markers" in render_body(o, *classify(o, 50, False))


def test_meta_comment_round_trips():
    o = outcome(changes=changes(conflicts=["c"], not_applied=["n"]), deleted_lines=3)
    meta = parse_meta(render_body(o, "needs-review", ["x"]))
    assert meta == {
        "from": "v1.0.0",
        "to": "v1.1.0",
        "classification": "needs-review",
        "conflicts": 1,
        "not_applied": 1,
        "deleted_lines": 3,
    }
    assert parse_meta("no marker") == {}
    assert parse_meta("<!-- template-sync: {broken -->") == {}


def test_the_dashboard_reads_what_the_sync_writes():
    """Contract between template-sync (writer) and sync-dashboard (reader)."""
    spec = importlib.util.spec_from_file_location(
        "dashboard", ACTION_ROOT / "sync-dashboard" / "dashboard.py"
    )
    dashboard = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("dashboard", dashboard)  # dataclasses look their module up there
    spec.loader.exec_module(dashboard)
    o = outcome(changes=changes(conflicts=["c"], not_applied=["n", "m"]), deleted_lines=7)
    meta = dashboard.parse_meta(render_body(o, "needs-review", ["x"]))
    assert (meta["conflicts"], meta["not_applied"], meta["deleted_lines"]) == (1, 2, 7)
    assert meta["to"] == "v1.1.0"


# config


def test_config_defaults_and_empty_values():
    cfg = Config.from_env({"SOURCE_REPO": "o/t", "AUTOMERGE": "", "MAX_DELETED_LINES": ""})
    assert cfg.template_url == "https://github.com/o/t.git"
    assert (cfg.automerge, cfg.max_deleted_lines, cfg.dry_run) == (True, 50, False)
    assert cfg.signed_commits is True


def test_config_booleans_ignore_case():
    assert Config.from_env({"SOURCE_REPO": "o/t", "AUTOMERGE": "False"}).automerge is False
    assert Config.from_env({"SOURCE_REPO": "o/t", "DRY_RUN": "TRUE"}).dry_run is True


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"SOURCE_REPO": "o/t", "AUTOMERGE": "yes"},
        {"SOURCE_REPO": "o/t", "SIGNED_COMMITS": "no"},
        {"SOURCE_REPO": "o/t", "MAX_DELETED_LINES": "fifty"},
        {"SOURCE_REPO": "o/t", "MAX_DELETED_LINES": "-1"},
    ],
)
def test_config_rejects_invalid_values(env):
    with pytest.raises(SyncError):
        Config.from_env(env)


# ignore rules (shared with the release check)


def test_read_patterns():
    text = "# comment\r\n /LICENSE \n!/docs/x\nissue#12.md\n\n"
    assert read_patterns(text) == ["LICENSE", "!docs/x", "issue#12.md"]


def test_excludes_skip_bang_lines_and_kept_patterns():
    assert excludes(["a", "!b", "c"], keep=frozenset({"c"})) == [":(exclude)a"]
