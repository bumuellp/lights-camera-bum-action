#!/usr/bin/env python3
"""Tell whether a pull request changes files that match the given path patterns."""

import os
import re
import subprocess
import sys

# "**/" also matches no folder at all, like in a workflow's paths filter
WILDCARDS = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*"}


def compile_pattern(pattern: str) -> re.Pattern[str]:
    """Translate a paths filter pattern into a regular expression for the whole path."""
    if re.search(r"[?+\[\]]", pattern):
        raise ValueError(f"'{pattern}': only the wildcards * and ** are supported")
    parts = re.split(r"(\*\*/|\*\*|\*)", pattern)
    return re.compile("".join(WILDCARDS.get(part, re.escape(part)) for part in parts))


def parse_paths(raw: str) -> list[tuple[bool, re.Pattern[str]]]:
    """Return (include, regex) for each pattern."""
    patterns = [line.strip() for line in raw.splitlines() if line.strip()]
    if all(pattern.startswith("!") for pattern in patterns):
        raise ValueError("paths needs at least one pattern without '!'")
    return [(not p.startswith("!"), compile_pattern(p.removeprefix("!"))) for p in patterns]


def matches(file: str, rules: list[tuple[bool, re.Pattern[str]]]) -> bool:
    """Apply the rules in order: the last matching one decides."""
    result = False
    for include, regex in rules:
        if regex.fullmatch(file):
            result = include
    return result


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def changed_files() -> list[str]:
    """List the files of the pull request. HEAD is its merge commit, HEAD^1 the target branch."""
    try:
        git("rev-parse", "--verify", "HEAD^2")
        # Without renames, so that a file moved out of a matching folder counts as well
        output = git("diff", "--name-only", "--no-renames", "-z", "HEAD^1", "HEAD")
    except subprocess.CalledProcessError as error:
        raise ValueError(
            "HEAD is not the merge commit of the pull request. "
            "Use actions/checkout with fetch-depth: 2 and without ref."
        ) from error
    return [file for file in output.split("\0") if file]


def main() -> int:
    try:
        rules = parse_paths(os.environ.get("INPUT_PATHS", ""))
        if os.environ.get("GITHUB_EVENT_NAME") == "pull_request":
            matching = [file for file in changed_files() if matches(file, rules)]
            changed = bool(matching)
            print("Matching files:", *(matching or ["none"]), sep="\n  ")
        else:
            changed = True
            print("Not a pull request: counts as changed")
    except ValueError as error:
        print(f"::error::{error}")
        return 1

    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"changed={str(changed).lower()}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
