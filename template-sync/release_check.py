#!/usr/bin/env python3
"""Decide whether a template repository needs a release (the template-release-check action).

True if any commit since PREVIOUS (the last release tag) changes a file children
receive, i.e. a path not listed in .templatesyncignore. Not counted: merge commits,
Renovate commits (children keep their own pins) and docs: commits.

Prints "true" or "false" and writes release=<value> to $GITHUB_OUTPUT.
Environment: PREVIOUS, the last release tag; empty for the first release.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ignore import excludes, read_patterns  # noqa: E402

IGNORE_FILE = ".templatesyncignore"
DOCS = re.compile(r"^docs(\(.*\))?!?:")
RENOVATE = re.compile(r"renovate\[bot\]")


class CheckError(Exception):
    pass


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def should_release(previous: str) -> bool:
    if not previous:
        # No release yet: the first one is always made. Unless tags are just missing:
        # bump-version reads local tags, so a shallow checkout looks like "no release".
        shallow = git("rev-parse", "--is-shallow-repository").strip() == "true"
        if shallow:
            raise CheckError("The checkout is shallow, so tags may be missing. Use fetch-depth: 0.")
        return True
    known = subprocess.run(
        ["git", "rev-parse", "-q", "--verify", f"{previous}^{{commit}}"], capture_output=True
    )
    if known.returncode:
        # A typo or a checkout without tags would otherwise release on every push.
        raise CheckError(
            f"Previous release '{previous}' is not in this checkout. "
            "Check out with fetch-depth: 0 so tags are present."
        )
    path = Path(IGNORE_FILE)
    specs = excludes(read_patterns(path.read_text(encoding="utf-8") if path.is_file() else ""))
    log = git("log", "--no-merges", "--format=%H%x09%an <%ae>%x09%s", f"{previous}..HEAD")
    for line in log.splitlines():
        commit, author, subject = line.split("\t", 2)
        if RENOVATE.search(author) or DOCS.match(subject):
            continue
        # check=True: an invalid ignore pattern fails loudly instead of meaning "no changes".
        if git("diff-tree", "--no-commit-id", "--name-only", "-r", commit, "--", ".", *specs):
            return True
    return False


def main() -> int:
    try:
        release = should_release(os.environ.get("PREVIOUS", ""))
    except CheckError as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as exc:
        print(f"::error::{' '.join(exc.cmd[:2])} failed: {exc.stderr.strip()}", file=sys.stderr)
        return 1
    value = str(release).lower()
    print(value)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(f"release={value}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
