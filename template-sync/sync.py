#!/usr/bin/env python3
"""Template sync: bring template changes into this repository, Renovate-style.

How it differs from a plain "pull the template" sync:
  * 3-way update: only the template's changes since the last synced version
    (recorded in .templatesync-version) are applied, so local changes survive
    and only real overlaps conflict.
  * Version pins stay owned by Renovate: template pins are rewritten to the pins
    this repository already uses before comparing (pins.py), so a template
    release that only moves pins produces no PR at all.
  * One fixed PR branch, updated in place; never force-pushed over commits
    somebody else added while its PR is open.
  * The sync commit is created through the GitHub API, so GitHub signs it and
    repositories that require signed commits can merge it.
  * Closing a sync PR without merging skips that template version (github.py).
  * Every PR is classified (report.py): "sync:auto" (safe, may auto-merge) or
    "sync:needs-review" (conflicts, deletions, guessed baseline, ...).

Runs inside a clean checkout of the target repository. Configuration comes from
environment variables (config.py), set by action.yml.
"""

from __future__ import annotations

import os
import re
import secrets
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pins  # noqa: E402
from commands import (  # noqa: E402
    SyncError,
    error,
    git,
    git_bytes,
    git_ok,
    lit,
    log,
    run,
    verify,
    warn,
    write_output,
)
from config import IGNORE_FILE, STATE_FILE, TRAILER, Config  # noqa: E402
from github import GitHub  # noqa: E402
from ignore import excludes, read_patterns  # noqa: E402
from report import Changes, Outcome, classify, render_body  # noqa: E402

SEMVER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
PIN_FILES = re.compile(r"(\.ya?ml|\.tftpl|Dockerfile[^/]*|\.dockerfile)$")
LINK_OR_SUBMODULE = ("120000", "160000")
EXECUTABLE, REGULAR = "100755", "100644"
FILE_MODES = (REGULAR, EXECUTABLE)


class NotRegular(Exception):
    """The path is a symlink, directory or other non-file here: never written through."""


def local_file(path: str) -> bytes | None:
    """Content of the regular file at path; None if there is nothing.

    Raises NotRegular if the path or any parent folder is a symlink or not a folder,
    so nothing is ever written through a link, possibly outside the repository."""
    parts = Path(path).parts
    for depth in range(1, len(parts) + 1):
        try:
            st = os.lstat(os.path.join(*parts[:depth]))
        except FileNotFoundError:
            return None  # this part and everything below it doesn't exist yet
        is_last = depth == len(parts)
        if not (stat.S_ISREG(st.st_mode) if is_last else stat.S_ISDIR(st.st_mode)):
            raise NotRegular(path)
    return Path(path).read_bytes()


def decode(data: bytes | None) -> str:
    """Text for pin scanning; files that aren't UTF-8 have no pins we rewrite."""
    try:
        return data.decode("utf-8") if data else ""
    except UnicodeDecodeError:
        return ""


def version_key(name: str) -> list:
    """Natural sort, like sort -V: v1.10.0 after v1.9.0."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"(\d+)", name)]


def set_executable(path: str, on: bool) -> None:
    mode = os.stat(path).st_mode
    os.chmod(path, mode | 0o111 if on else mode & ~0o111)


def apply_mode(path: str, old_mode: str, new_mode: str) -> bool:
    """Apply a mode change the template made (100644 <-> 100755). Local mode choices
    are kept when the template didn't change the mode. True if the file changed."""
    if not old_mode or old_mode == new_mode or new_mode not in (EXECUTABLE, REGULAR):
        return False
    want = new_mode == EXECUTABLE
    if os.access(path, os.X_OK) == want:
        return False
    set_executable(path, want)
    return True


def tree_mode(rev: str, path: str) -> str:
    out = git("ls-tree", rev, "--", lit(path))
    return out.split(" ", 1)[0] if out else ""


class TemplateSync:
    def __init__(self, cfg: Config, work: Path, github: GitHub):
        self.cfg = cfg
        self.work = work
        self.github = github
        self.base_rev = ""
        self.excludes: list[str] = []
        self.pin_map: pins.Found = {}
        self.o = Outcome(cfg.source_repo, cfg.base_branch, "", "", "", "", Changes())

    # Preconditions and template version

    def require_clean_tree(self) -> None:
        if git("status", "--porcelain").strip():
            raise SyncError(
                "The working tree has uncommitted or untracked changes. Commit or stash them first."
            )

    def resolve_base(self) -> None:
        b = self.cfg.base_branch
        self.base_rev = verify(f"refs/heads/{b}") or verify(f"refs/remotes/origin/{b}")
        if not self.base_rev:
            raise SyncError(f"Base branch {b} not found locally or on origin.")

    def resolve_template_version(self) -> None:
        cfg, o = self.cfg, self.o
        # Authentication for github.com comes from the http extraheader action.yml sets.
        git(
            "fetch", "--quiet", "--no-tags", cfg.template_url,
            "+refs/heads/*:refs/template/heads/*", "+refs/tags/*:refs/template/tags/*",
        )  # fmt: skip
        tags = git("for-each-ref", "--format=%(refname:lstrip=3)", "refs/template/tags/").split()
        releases = [t for t in tags if SEMVER.match(t)]
        if cfg.source_ref:
            o.new_ref = cfg.source_ref
            o.new_sha = verify(f"refs/template/tags/{o.new_ref}") or verify(
                f"refs/template/heads/{o.new_ref}"
            )
            if not o.new_sha:
                raise SyncError(
                    f"source-ref '{o.new_ref}' is neither a tag nor a branch of {cfg.source_repo}."
                )
        elif releases:
            # v1.2.0 and 1.2.0 both present: prefer the v-prefixed one.
            o.new_ref = max(
                releases,
                key=lambda t: (tuple(int(x) for x in SEMVER.match(t).groups()), t[0] == "v"),  # type: ignore[union-attr]
            )
            o.new_sha = verify(f"refs/template/tags/{o.new_ref}")
        else:
            symref = git("ls-remote", "--symref", cfg.template_url, "HEAD")
            m = re.search(r"^ref: refs/heads/(.+)\tHEAD$", symref, re.MULTILINE)
            if not m:
                raise SyncError(f"Could not find the default branch of {cfg.source_repo}.")
            head = m.group(1)
            o.new_sha = verify(f"refs/template/heads/{head}")
            o.new_ref = f"{head}@{o.new_sha[:7]}"
            o.version_note = (
                f"The template has no release tags yet, so this syncs its `{head}` branch. "
                "Tag a release (e.g. `v1.0.0`) to sync only released versions."
            )
            warn(o.version_note)
        log(f"template {cfg.source_repo} -> {o.new_ref} ({o.new_sha})")

    # Which paths are synced

    def build_excludes(self) -> None:
        def patterns(rev: str) -> list[str]:
            return read_patterns(git("show", f"{rev}:{IGNORE_FILE}", check=False))

        local = patterns(self.base_rev)
        # Local "!pattern" lines re-include a path the template ignores (exact line match).
        negations = frozenset(p[1:] for p in local if p.startswith("!"))
        combined = sorted(set(patterns(self.o.new_sha)) | set(local))
        self.excludes = [*excludes(combined, keep=negations), f":(exclude,literal){STATE_FILE}"]
        # An invalid pathspec would make every later git diff fail: name the line instead.
        for spec in self.excludes:
            proc = run(["git", "ls-files", "--", ".", spec], check=False)
            if proc.returncode != 0:
                raise SyncError(
                    f"Invalid pattern '{spec.removeprefix(':(exclude)')}' in {IGNORE_FILE} "
                    f"(patterns are git pathspecs): {proc.stderr.strip().split('fatal: ')[-1]}"
                )

    def synced_paths(self, old: str, new: str) -> list[str]:
        # -z: paths with non-ASCII characters, tabs or newlines arrive unquoted.
        out = git("diff", "-z", "--no-renames", "--name-only", old, new, "--", ".", *self.excludes)
        return [p for p in out.split("\0") if p]

    # Last synced template version (or a guessed one)

    def resolve_baseline(self) -> None:
        o = self.o
        state = git("show", f"{self.base_rev}:{STATE_FILE}", check=False)
        m = re.search(r"^sha=(\S+)", state, re.MULTILINE)
        o.old_sha = m.group(1) if m else ""
        if o.old_sha and not git_ok("cat-file", "-e", f"{o.old_sha}^{{commit}}"):
            warn(
                f"Last synced template commit {o.old_sha} is not in the template history "
                "any more; guessing again."
            )
            o.old_sha = ""
        if not o.old_sha:
            self.guess_baseline()
        tags = git(
            "for-each-ref", "--points-at", o.old_sha, "--format=%(refname:lstrip=3)",
            "refs/template/tags/",
        ).split()  # fmt: skip
        o.old_label = max(tags, key=version_key) if tags else o.old_sha[:7]

    def guess_baseline(self) -> None:
        """No record yet: the template commit whose synced files are closest to this
        repository. Ties go to the newest commit."""
        o = self.o
        o.bootstrapped = True
        empty_tree = git("hash-object", "-t", "tree", "/dev/null").strip()
        best, best_score = "", None
        for candidate in git("rev-list", "--max-count=200", o.new_sha).split():
            files = self.synced_paths(empty_tree, candidate)
            if not files:
                continue
            numstat = git(
                "diff", "--no-renames", "--numstat", candidate, self.base_rev, "--",
                *map(lit, files),
            )  # fmt: skip
            score = sum(
                1 if n == "-" else int(n)
                for line in numstat.splitlines()
                for n in line.split("\t")[:2]
            )
            if best_score is None or score < best_score:
                best, best_score = candidate, score
        if not best:
            raise SyncError(f"No template commit has any synced file; check {IGNORE_FILE}.")
        o.old_sha, o.best_score = best, best_score or 0
        log(f"guessed baseline {o.old_sha} ({o.best_score} differing lines)")

    # Apply the template's changes old -> new, file by file

    def scan_pins(self) -> None:
        """Pins used anywhere in this repository, for files that are new to it."""
        for path in git("ls-files", "-z").split("\0"):
            if not path or not PIN_FILES.search(path):
                continue
            try:
                found = pins.scan_text(decode(local_file(path)))
            except NotRegular:
                continue
            for key, values in found.items():
                self.pin_map.setdefault(key, []).extend(values)

    def apply_changes(self) -> None:
        git("checkout", "--quiet", "-B", self.cfg.pr_branch, self.base_rev)
        self.scan_pins()
        for path in self.synced_paths(self.o.old_sha, self.o.new_sha):
            try:
                self.apply_file(path)
            except NotRegular:
                self.o.changes.not_applied.append(path)

    def apply_file(self, path: str) -> None:
        o, c = self.o, self.o.changes
        old_mode, new_mode = tree_mode(o.old_sha, path), tree_mode(o.new_sha, path)
        in_old, in_new = bool(old_mode), bool(new_mode)
        # Symlinks and submodules are not synced as files: a person decides.
        if old_mode in LINK_OR_SUBMODULE or new_mode in LINK_OR_SUBMODULE:
            c.not_applied.append(path)
            return
        local = local_file(path)
        numstat = git("diff", "--no-renames", "--numstat", o.old_sha, o.new_sha, "--", lit(path))
        binary = numstat.startswith("-")
        base = git_bytes("cat-file", "blob", f"{o.old_sha}:{path}") if in_old else b""
        theirs = git_bytes("cat-file", "blob", f"{o.new_sha}:{path}") if in_new else b""

        if not binary:
            child_pins = pins.scan_text(decode(local))
            base = pins.normalize_bytes(base, child_pins, self.pin_map)
            theirs = pins.normalize_bytes(theirs, child_pins, self.pin_map)
            if in_old and in_new and base == theirs and old_mode == new_mode:
                c.pins_only.append(path)
                return

        if not in_new:  # the template deleted the file
            if local is None:
                return
            if local == base:
                git("rm", "--quiet", "--", lit(path))
                c.deleted.append(path)
            else:
                c.kept_local_changes.append(path)
            return

        if local is None:
            if in_old:  # deleted here on purpose earlier; respect that
                c.kept_local_deletion.append(path)
                return
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_bytes(theirs)
            c.added.append(path)
        elif local == theirs:
            # Same content; only the template's mode change (e.g. chmod +x) may be missing.
            if apply_mode(path, old_mode, new_mode):
                c.updated.append(path)
                git("add", "--", lit(path))
            return
        elif in_old and local == base:
            Path(path).write_bytes(theirs)
            c.updated.append(path)
        elif binary:
            c.not_applied.append(path)  # changed on both sides; no markers possible
            return
        elif self.merge_file(path, base, theirs):
            c.merged.append(path)
        else:
            c.conflicts.append(path)

        if in_old:
            apply_mode(path, old_mode, new_mode)
        elif new_mode == EXECUTABLE:
            set_executable(path, True)
        git("add", "--", lit(path))

    def merge_file(self, path: str, base: bytes, theirs: bytes) -> bool:
        """3-way merge into path; False if conflict markers were written."""
        (self.work / "base").write_bytes(base)
        (self.work / "theirs").write_bytes(theirs)
        o = self.o
        proc = run(
            [
                "git", "merge-file",
                "-L", f"{path} (this repository)",
                "-L", f"template {o.old_label}",
                "-L", f"template {o.new_ref}",
                path, str(self.work / "base"), str(self.work / "theirs"),
            ],
            check=False,
        )  # fmt: skip
        if proc.returncode < 0 or proc.returncode > 127:
            raise SyncError(f"git merge-file failed on {path}: {proc.stderr.strip()}")
        return proc.returncode == 0

    # Record

    def has_changes(self) -> bool:
        c = self.o.changes
        staged = not git_ok("diff", "--cached", "--quiet")
        return staged or bool(c.kept_local_changes or c.conflicts or c.not_applied)

    @staticmethod
    def count_deleted_lines() -> int:
        return sum(
            int(cols[1])
            for line in git("diff", "--cached", "--numstat").splitlines()
            if (cols := line.split("\t"))[1] != "-"
        )

    def write_state(self) -> None:
        o = self.o
        Path(STATE_FILE).write_text(
            "# Managed by template sync: last template version applied to this repository.\n"
            "# Do not edit by hand unless you want to re-apply template changes.\n"
            f"source={o.source_repo}\nref={o.new_ref}\nsha={o.new_sha}\n",
            encoding="utf-8",
        )
        git("add", "--", lit(STATE_FILE))

    # Pushing

    def push_branch(self) -> bool:
        """Push the sync branch. False if it must be left alone."""
        branch = f"refs/heads/{self.cfg.pr_branch}"
        remote_sha = git("ls-remote", "origin", branch).split("\t", 1)[0].strip()
        if remote_sha:
            git("fetch", "--quiet", "origin", f"+{branch}:refs/remotes/origin/{self.cfg.pr_branch}")
            if self.has_foreign_commits(remote_sha) and self.github.open_pr_number():
                return False
            same_tree = git("rev-parse", f"{remote_sha}^{{tree}}") == git(
                "rev-parse", "HEAD^{tree}"
            )
            same_parent = git("rev-parse", f"{remote_sha}^") == git("rev-parse", "HEAD^")
            # A commit from a sync version before signed commits (no trailer) is replaced once,
            # so its PR can merge where signed commits are required.
            current = not self.cfg.signed_commits or self.trailer(remote_sha)
            if same_tree and same_parent and current:
                log(f"branch {self.cfg.pr_branch} is already up to date")
                return True
        if not (self.cfg.signed_commits and self.push_signed(remote_sha)):
            # The lease fails instead of overwriting a commit pushed since we looked
            # (or, with no remote_sha, a branch created since we looked).
            git(
                "push", "--quiet", f"--force-with-lease={branch}:{remote_sha}",
                "origin", f"HEAD:{branch}",
            )  # fmt: skip
        return True

    @staticmethod
    def trailer(rev: str) -> str:
        fmt = f"%(trailers:key={TRAILER},valueonly,separator=%x2C)"
        return git("log", "-1", f"--format={fmt}", rev).strip()

    def has_foreign_commits(self, remote_sha: str) -> bool:
        """Commits on the remote sync branch that the sync didn't make. Its own carry the
        trailer (API commits are authored by the token's account) or, from git pushes,
        the configured author email. --no-merges: GitHub's "Update branch" merge commit
        doesn't count as someone's edit."""
        out = git(
            "log", "--no-merges", "-z",
            f"--format=%ae%n%(trailers:key={TRAILER},valueonly,separator=%x2C)",
            f"{self.base_rev}..{remote_sha}",
        )  # fmt: skip
        for entry in filter(None, out.split("\0")):
            email, _, trailer = entry.strip("\n").partition("\n")
            if email != self.cfg.git_user_email and trailer.strip() != self.cfg.source_repo:
                return True
        return False

    def api_changes(self) -> tuple[list[tuple[str, bytes]], list[str], list[str]]:
        """The local sync commit as GitHub API file changes: (additions, deletions,
        problems). The API only writes file contents: it can't set file modes or write
        symlinks, and its JSON can't carry file names that aren't UTF-8."""
        additions: list[tuple[str, bytes]] = []
        deletions: list[str] = []
        problems: list[str] = []
        fields = git_bytes("diff-tree", "-r", "-z", "--no-renames", self.base_rev, "HEAD")
        parts = fields.split(b"\0")
        for meta, raw_path in zip(parts[0::2], parts[1::2], strict=False):
            if not meta:
                continue
            old_mode, new_mode, _, new_sha, status = meta.lstrip(b":").decode().split(" ")
            try:
                path = raw_path.decode("utf-8")
            except UnicodeDecodeError:
                problems.append(f"{raw_path.decode('utf-8', 'replace')} (file name not UTF-8)")
                continue
            if status == "D" and old_mode in FILE_MODES:
                deletions.append(path)
            elif (status == "A" and new_mode == REGULAR) or (
                status == "M" and old_mode == new_mode and new_mode in FILE_MODES
            ):
                additions.append((path, git_bytes("cat-file", "blob", new_sha)))
            else:
                problems.append(f"{path} (file mode {old_mode} -> {new_mode})")
        return additions, deletions, problems

    def push_signed(self, remote_sha: str) -> bool:
        """Have GitHub create the sync commit, so it is signed, and point the sync branch
        at it. False if the API can't express the commit: then the caller pushes the
        local, unsigned one."""
        cfg, gh_api = self.cfg, self.github
        additions, deletions, problems = self.api_changes()
        if not git("for-each-ref", "--contains", self.base_rev, "refs/remotes/origin/").strip():
            problems.append(f"base commit {self.base_rev[:7]} (not on GitHub yet)")
        if problems:
            warn(
                "Pushing an unsigned sync commit: the GitHub API can't create it because of "
                f"{', '.join(problems)}. Where signed commits are required, re-sign it by hand."
            )
            return False
        # A new sync branch is built in place. An existing one (its PR may be open) never
        # points at the base commit, which GitHub would take as "merged": the commit is
        # made on a short-lived branch and then pushed with a lease, which keeps the signature.
        work = (
            cfg.pr_branch if not remote_sha else f"{cfg.pr_branch}-signing-{secrets.token_hex(4)}"
        )
        gh_api.create_branch(work, self.base_rev)
        done = False
        try:
            message = git("log", "-1", "--format=%B", "HEAD")
            oid = gh_api.commit_on_branch(work, self.base_rev, message, additions, deletions)
            if not self.matches_local_commit(work, oid):
                warn(
                    "The commit GitHub created differs from the local one; pushing the "
                    "local, unsigned commit instead."
                )
                return False
            if remote_sha:
                git(
                    "push", "--quiet", f"--force-with-lease=refs/heads/{cfg.pr_branch}:{remote_sha}",
                    "origin", f"{oid}:refs/heads/{cfg.pr_branch}",
                )  # fmt: skip
            done = not remote_sha
            log(f"pushed commit {oid[:7]}, created and signed by GitHub")
            return True
        finally:
            if not done:
                gh_api.delete_branch(work)

    def matches_local_commit(self, branch: str, oid: str) -> bool:
        """GitHub's commit has exactly the local tree, on top of the base commit."""
        git("fetch", "--quiet", "origin", f"+refs/heads/{branch}:refs/template/signed")
        return (
            verify("refs/template/signed") == oid
            and git("rev-parse", f"{oid}^{{tree}}") == git("rev-parse", "HEAD^{tree}")
            and git("rev-list", "--parents", "-n", "1", oid).split()[1:] == [self.base_rev]
        )

    # Results

    def result(self, status: str, classification: str, pr: str = "") -> str:
        o = self.o
        write_output(
            {
                "status": status,
                "classification": classification,
                "pr_number": pr,
                "template_ref": o.new_ref,
            }
        )
        if self.cfg.result_file:
            lines = [
                f"status={status}",
                f"classification={classification}",
                f"pr_number={pr}",
                f"from={o.old_label}",
                f"to={o.new_ref}",
                f"bootstrapped={str(o.bootstrapped).lower()}",
                *(f"{name}={' '.join(paths)}" for name, paths in o.changes.as_dict().items()),
                f"deleted_lines={o.deleted_lines}",
            ]
            Path(self.cfg.result_file).write_text(
                "\n".join(lines) + "\n", encoding="utf-8", errors="replace"
            )
        return status

    def close_stale_pr(self) -> None:
        if not self.cfg.dry_run:
            self.github.close_stale_pr(self.o.new_ref)

    # Flow

    def sync(self) -> str:
        cfg, o = self.cfg, self.o
        self.require_clean_tree()
        self.resolve_base()
        self.resolve_template_version()
        self.build_excludes()
        self.resolve_baseline()

        if o.old_sha == o.new_sha and not o.bootstrapped:
            log(f"already at {o.new_ref}")
            self.close_stale_pr()
            return self.result("up-to-date", "none")

        self.apply_changes()
        if not self.has_changes():
            if not o.bootstrapped:
                log("nothing to change (pin-only or already applied template changes)")
                self.close_stale_pr()
                return self.result("no-changes", "none")
            # Nothing to sync, but record the guessed version once so later runs don't guess again.
            o.state_only = True

        o.deleted_lines = self.count_deleted_lines()
        self.write_state()
        classification, reasons = classify(o, cfg.max_deleted_lines, cfg.automerge_on_merged)

        title = f"chore(template): sync {cfg.source_repo.rsplit('/', 1)[-1]} to {o.new_ref}"
        body = render_body(o, classification, reasons)
        body_file = self.work / "body.md"
        body_file.write_text(body, encoding="utf-8", errors="replace")  # odd file names
        git(
            "-c", f"user.name={cfg.git_user_name}", "-c", f"user.email={cfg.git_user_email}",
            "commit", "--quiet", "--no-verify",
            "-m", title, "-m", f"Template {cfg.source_repo} {o.old_label} -> {o.new_ref}",
            "-m", f"{TRAILER}: {cfg.source_repo}",
        )  # fmt: skip

        if cfg.dry_run:
            log(
                f"dry run: not pushing. The result is on local branch {cfg.pr_branch} "
                "(git switch - to go back). PR would be:"
            )
            print(f"# {title}\n{body}", file=sys.stderr)
            return self.result("dry-run", classification)

        if self.github.closed_pr_skips_version(o.new_ref):
            log(f"a sync PR for {o.new_ref} was closed without merging; skipping this version")
            return self.result("skipped-closed", classification)

        if not self.push_branch():
            warn(
                f"Branch {cfg.pr_branch} has commits from someone else and its PR is open; "
                "leaving it alone."
            )
            return self.result("skipped-human-edits", "needs-review", self.github.open_pr_number())

        auto = classification == "auto"
        state, number = self.github.upsert_pr(title, body_file, auto, cfg.assignees)
        self.github.set_automerge(number, enable=auto and cfg.automerge)
        log(f"{state} PR #{number} ({classification})")
        return self.result(state, classification, number)


def cleanup() -> None:
    for ref in git("for-each-ref", "--format=%(refname)", "refs/template/", check=False).split():
        git("update-ref", "-d", ref, check=False)


def main() -> int:
    try:
        cfg = Config.from_env(os.environ)
        top = run(["git", "rev-parse", "--show-toplevel"], check=False).stdout.strip()
        if not top:
            raise SyncError("Run the template sync inside a git repository.")
        os.chdir(top)  # paths from git are relative to the root
        with tempfile.TemporaryDirectory() as work:
            try:
                TemplateSync(cfg, Path(work), GitHub(cfg.base_branch, cfg.pr_branch)).sync()
            finally:
                cleanup()
    except SyncError as exc:
        error(str(exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
