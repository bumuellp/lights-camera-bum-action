"""What a sync changed, how safe it is (classify) and the PR description (render_body).

Pure functions of an Outcome: no git, no gh, so they are unit-tested directly.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, fields

from config import BOOTSTRAP_MAX_DIFF, STATE_FILE

META_PREFIX = "<!-- template-sync: "


@dataclass
class Changes:
    """What happened to each file the template changed."""

    updated: list[str] = field(default_factory=list)  # unchanged here: template version taken
    merged: list[str] = field(default_factory=list)  # 3-way merged with local changes
    added: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)  # deleted by the template, unchanged here
    conflicts: list[str] = field(default_factory=list)  # conflict markers committed
    not_applied: list[str] = field(default_factory=list)  # binary, symlink, submodule: by hand
    kept_local_deletion: list[str] = field(default_factory=list)  # deleted here on purpose
    kept_local_changes: list[str] = field(default_factory=list)  # template deleted, changed here
    pins_only: list[str] = field(default_factory=list)  # only Renovate-owned pins changed

    def as_dict(self) -> dict[str, list[str]]:
        return {f.name: getattr(self, f.name) for f in fields(self)}


@dataclass
class Outcome:
    source_repo: str
    base_branch: str
    old_sha: str
    old_label: str
    new_sha: str
    new_ref: str
    changes: Changes
    bootstrapped: bool = False  # the starting version was guessed
    best_score: int = 0  # lines the guessed starting version differs by
    state_only: bool = False  # nothing to sync; only records the version
    deleted_lines: int = 0
    version_note: str = ""  # set when syncing a branch instead of a release


def classify(
    o: Outcome, max_deleted_lines: int, automerge_on_merged: bool
) -> tuple[str, list[str]]:
    """("auto" | "needs-review", reasons it needs review)."""
    c = o.changes
    reasons: list[str] = []
    if o.state_only:
        if o.best_score > BOOTSTRAP_MAX_DIFF:
            reasons.append(
                f"synced files differ from template `{o.old_label}` by {o.best_score} lines, so the "
                "starting version is only a guess. Check nothing from the template is missing "
                f"before merging. If something is, close this PR, commit `{STATE_FILE}` with an "
                f"older template `sha=` to `{o.base_branch}`, and run the sync again."
            )
        return ("needs-review" if reasons else "auto"), reasons
    if o.bootstrapped:
        reasons.append(
            f"first sync with the new tool: the starting template version was guessed (`{o.old_label}`)"
        )
    if c.conflicts:
        reasons.append(f"{len(c.conflicts)} file(s) have conflicts")
    if c.not_applied:
        reasons.append(
            f"{len(c.not_applied)} file(s) could not be applied and need a manual change"
        )
    if c.kept_local_changes:
        reasons.append(
            f"the template deleted {len(c.kept_local_changes)} file(s) that were changed here"
        )
    if c.merged and not automerge_on_merged:
        reasons.append(f"{len(c.merged)} file(s) merged template changes with local changes")
    if o.deleted_lines > max_deleted_lines:
        reasons.append(f"removes {o.deleted_lines} lines (limit {max_deleted_lines})")
    if o.version_note:
        reasons.append("not a released template version")
    return ("needs-review" if reasons else "auto"), reasons


def render_body(o: Outcome, classification: str, reasons: list[str]) -> str:
    c = o.changes
    out = [
        f"Template `{o.source_repo}`: `{o.old_label}` → `{o.new_ref}` "
        f"([compare](https://github.com/{o.source_repo}/compare/{o.old_sha}...{o.new_sha}))",
        "",
    ]
    bullets = [f"- {r}" for r in reasons]
    if o.state_only and classification == "needs-review":
        out += [
            f"**Records a guessed template version** (`{o.new_ref}`). Needs review (`sync:needs-review`):",
            "",
            *bullets,
        ]
    elif o.state_only:
        out.append(
            f"**Records the template version** this repository already matches (`{o.new_ref}`), "
            "so later syncs apply only newer template changes. No other file changes."
        )
    elif classification == "auto":
        out.append(
            "**Safe update** (`sync:auto`): every file was unchanged here, nothing conflicts, "
            f"and it removes {o.deleted_lines} line(s)."
        )
    else:
        out += [
            "**Needs review** (`sync:needs-review`), so this PR does not auto-merge:",
            "",
            *bullets,
        ]
    out.append("")
    if c.conflicts:
        out += [
            "Resolve conflicts: `gh pr checkout <this PR>`, fix the `<<<<<<<` markers, commit and push.",
            "While this PR is open with your commits on it, template sync leaves the branch alone.",
            "",
        ]
    if c.not_applied:
        out += [
            "**Not applied** (binary files, symlinks, submodules, or files that aren't regular files "
            "here): merging records the new template version, so **make these changes in this PR "
            "first**. Compare them with the link above.",
            "",
        ]
    out += [
        f"Close this PR without merging to skip template `{o.new_ref}`; the next release opens a new one.",
        "",
    ]
    for title, paths in (
        ("Conflicts (markers committed)", c.conflicts),
        ("Not applied: change these by hand", c.not_applied),
        ("Template deleted these, but they were changed here (kept)", c.kept_local_changes),
        ("Merged with local changes", c.merged),
        ("Updated (unchanged here)", c.updated),
        ("Added", c.added),
        ("Deleted (unchanged here)", c.deleted),
        (
            "Template changed these, but they were deleted here (left deleted)",
            c.kept_local_deletion,
        ),
    ):
        if paths:
            out += [f"### {title}", "", *(f"- `{p}`" for p in paths), ""]
    if c.pins_only:
        out += [
            f"<details><summary>{len(c.pins_only)} file(s) skipped: only version pins changed "
            "(Renovate owns those)</summary>",
            "",
            *(f"- `{p}`" for p in c.pins_only),
            "",
            "</details>",
            "",
        ]
    if o.version_note:
        out += [f"> {o.version_note}", ""]
    out.append(meta_comment(o, classification))
    return "\n".join(out) + "\n"


def meta_comment(o: Outcome, classification: str) -> str:
    """Machine-readable summary at the end of the PR body. Read by the sync dashboard
    (sync-dashboard/dashboard.py) and by the closed-PR skip check: keep the keys stable."""
    meta = {
        "from": o.old_label,
        "to": o.new_ref,
        "classification": classification,
        "conflicts": len(o.changes.conflicts),
        "not_applied": len(o.changes.not_applied),
        "deleted_lines": o.deleted_lines,
    }
    return META_PREFIX + json.dumps(meta, separators=(",", ":")) + " -->"


def parse_meta(body: str) -> dict:
    """The meta_comment of a PR body, or {} if it has none."""
    start = body.rfind(META_PREFIX)
    end = body.find(" -->", start)
    if start < 0 or end < 0:
        return {}
    try:
        meta = json.loads(body[start + len(META_PREFIX) : end])
    except json.JSONDecodeError:
        return {}
    return meta if isinstance(meta, dict) else {}
