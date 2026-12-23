#!/usr/bin/env python3
"""Template Sync Dashboard: one issue that shows every repository's sync status.

Modes:
  render    Find the repositories that sync from a template and rewrite the
            dashboard issue (create it if needed).
  checkbox  Handle an edited dashboard issue: start the sync in every
            repository whose "sync now" box was ticked, then re-render.
  dispatch  Start the sync in every repository (used on template releases).

Repositories are discovered automatically: every repository of OWNER whose
.github/workflows/template-sync.yml names one of the templates.

Privacy: if the dashboard repository is public, private repositories are left
out, because an issue is exactly as readable as its repository.

Needs the GitHub CLI and GH_TOKEN with read access to the repositories, issue
write access to the dashboard repository and actions:write to dispatch syncs.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field

LABEL = "template-sync-dashboard"
TITLE = "Template Sync Dashboard"
WORKFLOW = "template-sync.yml"
SYNC_BRANCH = "template-sync"
SEMVER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
BOX = re.compile(r"^- \[[xX]\] <!-- sync-now:(?P<repo>[\w.-]+/[\w.-]+) -->", re.MULTILINE)
REFRESH = re.compile(r"^- \[[xX]\] <!-- refresh -->", re.MULTILINE)
META = re.compile(r"<!-- template-sync: (?P<json>\{.*?\}) -->")
# What a PR body may name as its target version: git ref characters only, so it can't inject Markdown
SAFE_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}")


def gh(*args: str, check: bool = True) -> str:
    proc = subprocess.run(["gh", *args], capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout if proc.returncode == 0 else ""


def gh_json(*args: str, default=None):
    out = gh(*args, check=False)
    try:
        return json.loads(out) if out.strip() else default
    except json.JSONDecodeError:
        return default


@dataclass
class Repo:
    name: str
    private: bool
    template: str
    default_branch: str
    synced_ref: str = ""
    latest_ref: str = ""
    latest_date: str = ""  # when the latest template release was published (ISO 8601)
    pr: dict | None = None
    legacy_prs: list[dict] = field(default_factory=list)
    last_run: dict | None = None
    automerge: str = ""  # "off" when sync PRs won't auto-merge
    automerge_default: bool = True  # what the repository's workflow does without the variable
    meta: dict = field(default_factory=dict)


def file_content(repo: str, path: str) -> str:
    data = gh_json("api", f"repos/{repo}/contents/{path}", default=None)
    if not isinstance(data, dict) or "content" not in data:
        return ""
    return base64.b64decode(data["content"]).decode("utf-8", "replace")


def newest_semver(tags: list[str]) -> str:
    semver = [t for t in tags if SEMVER.match(t)]
    semver.sort(key=lambda t: tuple(int(x) for x in SEMVER.match(t).groups()))  # type: ignore[union-attr]
    return semver[-1] if semver else ""


def latest_tag(template: str, cache: dict[str, tuple[str, str]]) -> tuple[str, str]:
    """(latest semver tag, when its release was published) of a template, cached per run.

    The publish time, not the tagged commit's date: a release cut later on an older commit
    must not make an earlier sync run count as "after the release". A tag without a release
    has no date, so only a recorded version can mark a repository as current.
    """
    if template not in cache:
        # check=True: a failed lookup must not leave latest_ref empty, which reads as "current".
        # One name per line: --paginate with a JSON array filter would print one array per page.
        tags = gh("api", f"repos/{template}/tags", "--paginate", "-q", ".[].name").split()
        tag = newest_semver(tags)
        date = (
            gh(
                "api", f"repos/{template}/releases/tags/{tag}", "-q", ".published_at", check=False
            ).strip()
            if tag
            else ""
        )
        cache[template] = (tag, date)
    return cache[template]


def template_of(workflow: str) -> str:
    """Template named in a template-sync workflow: source-repo (reusable workflow / action)
    or source_repo_path (the older actions-template-sync)."""
    m = re.search(
        r"^[ \t]*source[-_]repo(?:_path)?:[ \t]*['\"]?([\w.-]+/[\w.-]+)", workflow, re.MULTILINE
    )
    return m.group(1) if m else ""


def automerge_default_of(workflow: str) -> bool:
    """False when the workflow defaults auto-merge to off (vars.TEMPLATE_SYNC_AUTOMERGE || 'false')."""
    return not re.search(r"TEMPLATE_SYNC_AUTOMERGE\s*\|\|\s*['\"]false['\"]", workflow)


def automerge_state(variable: str, default: bool) -> str:
    value = variable.strip().lower()
    on = value == "true" if value in ("true", "false") else default
    return "" if on else "off"


def discover(owner: str, templates: list[str], include_private: bool) -> list[Repo]:
    # check=True: if the token can't list repositories, fail instead of rendering an empty dashboard.
    repos = json.loads(
        gh(
            "repo",
            "list",
            owner,
            "--no-archived",
            "--limit",
            "1000",
            "--json",
            "nameWithOwner,isPrivate,defaultBranchRef",
        )
        or "[]"
    )
    found: list[Repo] = []
    for r in repos:
        name = r["nameWithOwner"]
        if r["isPrivate"] and not include_private:
            continue
        if name.lower() in (t.lower() for t in templates):
            continue
        wf = file_content(name, f".github/workflows/{WORKFLOW}")
        template = template_of(wf)
        if not template or template.lower() not in (t.lower() for t in templates):
            continue
        branch = (r.get("defaultBranchRef") or {}).get("name") or "main"
        found.append(
            Repo(
                name=name,
                private=r["isPrivate"],
                template=template,
                default_branch=branch,
                automerge_default=automerge_default_of(wf),
            )
        )
    return sorted(found, key=lambda x: x.name.lower())


def parse_meta(body: str) -> dict:
    """The machine-readable summary template-sync/sync.py writes into the PR body; only known keys, typed."""
    m = META.search(body or "")
    if not m:
        return {}
    try:
        raw = json.loads(m.group("json"))
    except json.JSONDecodeError:
        return {}
    meta: dict = {}
    for key in ("conflicts", "not_applied", "deleted_lines"):
        try:
            meta[key] = int(raw.get(key, 0))
        except (TypeError, ValueError):
            meta[key] = 0
    to = raw.get("to")
    if isinstance(to, str) and SAFE_REF.fullmatch(to):
        meta["to"] = to
    return meta


def parse_ticked(body: str) -> list[str]:
    return [m.group("repo") for m in BOX.finditer(body or "")]


def collect(repo: Repo, tag_cache: dict[str, tuple[str, str]]) -> None:
    state = file_content(repo.name, ".templatesync-version")
    m = re.search(r"^ref=(.+)$", state, re.MULTILINE)
    repo.synced_ref = m.group(1).strip() if m else ""
    repo.latest_ref, repo.latest_date = latest_tag(repo.template, tag_cache)

    prs = (
        gh_json(
            "pr",
            "list",
            "-R",
            repo.name,
            "--state",
            "open",
            "--limit",
            "100",
            "--json",
            "number,url,headRefName,labels,statusCheckRollup,autoMergeRequest,body,title",
            default=[],
        )
        or []
    )
    for pr in prs:
        if pr["headRefName"] == SYNC_BRANCH:
            repo.pr = pr
            repo.meta = parse_meta(pr.get("body") or "")
        elif pr["headRefName"].startswith(SYNC_BRANCH + "_"):
            repo.legacy_prs.append(pr)

    runs = (
        gh_json(
            "run",
            "list",
            "-R",
            repo.name,
            "--workflow",
            WORKFLOW,
            "-L",
            "1",
            "--json",
            "conclusion,status,url,createdAt",
            default=[],
        )
        or []
    )
    repo.last_run = runs[0] if runs else None

    value = gh("variable", "get", "TEMPLATE_SYNC_AUTOMERGE", "-R", repo.name, check=False)
    repo.automerge = automerge_state(value, repo.automerge_default)


def checks_state(pr: dict) -> str:
    states = {
        (c.get("conclusion") or c.get("state") or c.get("status") or "").upper()
        for c in pr.get("statusCheckRollup") or []
    }
    if not states:
        return "no checks"
    if states & {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED"}:
        return "❌ CI failing"
    if states & {"PENDING", "IN_PROGRESS", "QUEUED", "EXPECTED", ""}:
        return "⏳ CI running"
    return "✅ CI green"


def labels(pr: dict) -> set[str]:
    return {lbl["name"] for lbl in pr.get("labels") or []}


def category(repo: Repo) -> str:
    run_failed = repo.last_run and repo.last_run.get("conclusion") in (
        "failure",
        "startup_failure",
        "timed_out",
    )
    if repo.pr and "sync:needs-review" in labels(repo.pr):
        return "review"
    if run_failed or (repo.pr and checks_state(repo.pr).startswith("❌")):
        return "failing"
    if repo.pr:
        return "pending"
    if repo.legacy_prs:
        return "legacy"
    if repo.synced_ref and (not repo.latest_ref or repo.synced_ref == repo.latest_ref):
        return "current"
    # A release that only moves pins opens no PR and leaves .templatesync-version
    # alone; a successful sync run after the release means the repository is current.
    ran_after_release = (
        repo.synced_ref
        and repo.latest_date
        and repo.last_run
        and repo.last_run.get("conclusion") == "success"
        and (repo.last_run.get("createdAt") or "") > repo.latest_date
    )
    return "current" if ran_after_release else "behind"


SECTIONS = [
    (
        "review",
        "🔍 Needs review",
        "Conflicts, removed lines or files where local changes would be lost. These never auto-merge.",
    ),
    ("failing", "❌ Failing", "The sync run or the sync PR's CI failed."),
    (
        "pending",
        "⏳ Open safe updates",
        "Classified safe; merge themselves once CI is green (unless auto-merge is off).",
    ),
    (
        "legacy",
        "🧹 Old-style sync PRs",
        "PRs from the previous sync action. Close them; the new sync replaces them.",
    ),
    (
        "behind",
        "🕒 Not synced yet",
        "No sync PR open, but not at the latest template release (or never synced with the new tool).",
    ),
    ("current", "✅ Up to date", ""),
]


def line(repo: Repo) -> str:
    short = repo.name.split("/", 1)[1]
    bits = [f"**[{short}](https://github.com/{repo.name})**"]
    if repo.private:
        bits.append("🔒")
    synced = repo.synced_ref or "unknown"
    # An open PR shows the version it brings, e.g. a branch while testing a template change
    target = (repo.pr and repo.meta.get("to")) or repo.latest_ref or "no release"
    bits.append(f"`{synced}` → `{target}`" if synced != target else f"`{synced}`")
    if repo.pr:
        bits.append(f"[#{repo.pr['number']}]({repo.pr['url']})")
        bits.append(checks_state(repo.pr))
        if repo.meta:
            bits.append(f"−{repo.meta.get('deleted_lines', 0)} lines")
            if repo.meta.get("conflicts"):
                bits.append(f"⚠️ {repo.meta['conflicts']} conflict(s)")
            if repo.meta.get("not_applied"):
                bits.append(f"✋ {repo.meta['not_applied']} file(s) to change by hand")
        if repo.pr.get("autoMergeRequest"):
            bits.append("auto-merge on")
    if repo.legacy_prs:
        nums = ", ".join(f"[#{p['number']}]({p['url']})" for p in repo.legacy_prs)
        bits.append(f"old PRs: {nums}")
    if repo.last_run and repo.last_run.get("conclusion") not in (None, "", "success"):
        bits.append(f"[last run: {repo.last_run['conclusion']}]({repo.last_run['url']})")
    if repo.automerge == "off":
        bits.append("auto-merge disabled")
    return f"- [ ] <!-- sync-now:{repo.name} --> " + " · ".join(bits)


def render_body(repos: list[Repo], dashboard_private: bool) -> str:
    out = [
        "This issue lists every repository that syncs from a template. Tick a box to run that repository's sync now.",
        "",
    ]
    if not dashboard_private:
        out += [
            "> This dashboard repository is public, so private repositories are not listed.",
            "",
        ]
    by_cat: dict[str, list[Repo]] = {}
    for r in repos:
        by_cat.setdefault(category(r), []).append(r)
    for key, title, help_text in SECTIONS:
        items = by_cat.get(key, [])
        if not items:
            continue
        out.append(f"## {title} ({len(items)})")
        out.append("")
        if help_text:
            out += [help_text, ""]
        out += [line(r) for r in items]
        out.append("")
    if not repos:
        out += ["No repositories found that sync from the configured templates.", ""]
    out += ["---", "", "- [ ] <!-- refresh --> Refresh this dashboard now", ""]
    return "\n".join(out)


def find_issue(dashboard_repo: str) -> int | None:
    # check=True: a failed lookup must not look like "no issue yet" and create a duplicate.
    issues = json.loads(
        gh(
            "issue",
            "list",
            "-R",
            dashboard_repo,
            "--label",
            LABEL,
            "--state",
            "open",
            "--json",
            "number",
        )
        or "[]"
    )
    return issues[0]["number"] if issues else None


def write_issue(dashboard_repo: str, body: str) -> None:
    gh(
        "label",
        "create",
        LABEL,
        "-R",
        dashboard_repo,
        "--color",
        "5319e7",
        "--description",
        "Template sync dashboard",
        check=False,
    )
    number = find_issue(dashboard_repo)
    path = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "template-sync-dashboard.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(body)
    if number:
        gh("issue", "edit", str(number), "-R", dashboard_repo, "--body-file", path)
    else:
        url = gh(
            "issue",
            "create",
            "-R",
            dashboard_repo,
            "--title",
            TITLE,
            "--label",
            LABEL,
            "--body-file",
            path,
        ).strip()
        gh("issue", "pin", url, check=False)


def dispatch(repo: str) -> bool:
    proc = subprocess.run(
        ["gh", "workflow", "run", WORKFLOW, "-R", repo], capture_output=True, text=True
    )
    return proc.returncode == 0


def dispatch_all(repos: list[Repo]) -> None:
    """Start every sync. Logs of a public repository are public, so private repositories
    are never named or counted in the output. Failures (e.g. a sync workflow GitHub
    disabled after 60 days without activity) only warn: the release already happened."""
    failed_public: list[str] = []
    any_private_failed = False
    for r in repos:
        ok = dispatch(r.name)
        if not r.private:
            print(f"{'started' if ok else 'could not start'} sync in {r.name}")
            if not ok:
                failed_public.append(r.name)
        elif not ok:
            any_private_failed = True
    if failed_public or any_private_failed:
        names = ", ".join(failed_public) or "a private repository"
        print(
            f"::warning::Could not start the template sync in: {names}. Is the workflow disabled?"
        )


def handle_checkboxes(args, templates: list[str], dashboard_private: bool) -> bool:
    """Start syncs for ticked boxes. Returns True if the dashboard should be re-rendered."""
    allowed = args.allowed_actor or args.owner
    if args.actor.lower() != allowed.lower():
        print(f"ignoring edit by {args.actor}: only {allowed} may trigger syncs")
        return False
    number = find_issue(args.dashboard_repo)
    if not number:
        return False
    body = gh(
        "issue", "view", str(number), "-R", args.dashboard_repo, "--json", "body", "-q", ".body"
    )
    ticked = parse_ticked(body)
    if not ticked and not REFRESH.search(body):
        return False
    # Only start syncs in repositories the dashboard would list, whatever the body says.
    known = {r.name.lower() for r in discover(args.owner, templates, dashboard_private)}
    for name in ticked:
        if name.lower() in known:
            print(
                f"started sync in {name}" if dispatch(name) else f"could not start sync in {name}"
            )
        else:
            print("ignoring a ticked box for a repository the dashboard does not list")
    return True


def render(args, templates: list[str], dashboard_private: bool) -> None:
    repos = discover(args.owner, templates, include_private=dashboard_private)
    cache: dict[str, tuple[str, str]] = {}
    for repo in repos:
        collect(repo, cache)
    body = render_body(repos, dashboard_private)
    if args.dry_run:
        print(body)
    else:
        write_issue(args.dashboard_repo, body)


def is_private_repo(repo: str) -> bool:
    """Unknown counts as public, so a failed lookup never exposes private repositories."""
    if not repo:
        return True  # local preview: output goes to the terminal only
    info = gh_json("repo", "view", repo, "--json", "isPrivate", default={}) or {}
    return bool(info.get("isPrivate", False))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("mode", choices=["render", "checkbox", "dispatch"])
    parser.add_argument("--owner", required=True)
    parser.add_argument("--templates", required=True, help="comma-separated owner/name list")
    parser.add_argument("--dashboard-repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--actor", default=os.environ.get("GITHUB_ACTOR", ""))
    parser.add_argument("--allowed-actor", default="")
    parser.add_argument(
        "--dry-run", action="store_true", help="print the dashboard instead of writing it"
    )
    args = parser.parse_args(argv)
    templates = [t.strip() for t in args.templates.split(",") if t.strip()]

    if args.mode == "dispatch":
        # Private repositories are synced too; dispatch_all keeps them out of the log.
        dispatch_all(discover(args.owner, templates, include_private=True))
        return 0

    dashboard_private = is_private_repo(args.dashboard_repo)
    if args.mode == "checkbox" and not handle_checkboxes(args, templates, dashboard_private):
        return 0
    render(args, templates, dashboard_private)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
