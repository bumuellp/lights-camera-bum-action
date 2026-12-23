"""Running git and gh, and reporting to the GitHub Actions log."""

from __future__ import annotations

import os
import subprocess
import sys


class SyncError(Exception):
    """A problem the user has to fix; reported as an error annotation."""


def log(msg: str) -> None:
    print(f"template-sync: {msg}", file=sys.stderr)


def warn(msg: str) -> None:
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::warning::{msg}", file=sys.stderr)
    else:
        log(f"WARNING: {msg}")


def error(msg: str) -> None:
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::error::{msg}", file=sys.stderr)
    else:
        log(f"ERROR: {msg}")


def run(
    cmd: list[str], check: bool = True, binary: bool = False, stdin: bytes | None = None
) -> subprocess.CompletedProcess:
    """Run a command. Output is decoded here rather than with text=True: that would
    translate CR LF and use the machine's locale, which can mangle file names.
    surrogateescape keeps any byte, and os functions turn it back into the same bytes."""
    proc = subprocess.run(cmd, capture_output=True, input=stdin)
    proc.stderr = proc.stderr.decode("utf-8", "replace")
    if check and proc.returncode != 0:
        raise SyncError(f"{' '.join(cmd[:3])} … failed: {proc.stderr.strip()}")
    if not binary:
        proc.stdout = proc.stdout.decode("utf-8", "surrogateescape")
    return proc


def git(*args: str, check: bool = True) -> str:
    return run(["git", *args], check=check).stdout


def git_ok(*args: str) -> bool:
    return run(["git", *args], check=False).returncode == 0


def git_bytes(*args: str) -> bytes:
    return run(["git", *args], binary=True).stdout


def gh(*args: str, check: bool = True, stdin: bytes | None = None) -> str:
    return run(["gh", *args], check=check, stdin=stdin).stdout


def verify(rev: str) -> str:
    """The commit rev points to, or "" if there is none."""
    return git("rev-parse", "-q", "--verify", f"{rev}^{{commit}}", check=False).strip()


def lit(path: str) -> str:
    """A pathspec that matches exactly this path, even with * or ? or a leading colon."""
    return f":(literal){path}"


def write_output(values: dict[str, str]) -> None:
    """Step outputs, when running in GitHub Actions."""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8", errors="replace") as fh:
            fh.writelines(f"{k}={v}\n" for k, v in values.items())
