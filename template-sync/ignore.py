""".templatesyncignore parsing, shared by sync.py and release_check.py.

Lines are git pathspecs relative to the repository root, so they can be passed to
git as ":(exclude)<line>". Comment lines (starting with "#", as in
.gitignore), blank lines and surrounding whitespace are dropped; a "#" later
in a line is part of the pattern, so file names with "#" can be listed. A leading "/" (gitignore style for "at the root") is dropped too, because
pathspecs are relative to the root already. "!<line>" lines are kept as they are.
"""

from __future__ import annotations

import re

_LEADING_SLASH = re.compile(r"^(!?)/+")


def read_patterns(text: str) -> list[str]:
    patterns = []
    for line in text.replace("\r", "").splitlines():
        line = line.strip()
        if line.startswith("#"):
            continue
        line = _LEADING_SLASH.sub(r"\1", line)
        if line:
            patterns.append(line)
    return patterns


def excludes(patterns: list[str], keep: frozenset[str] = frozenset()) -> list[str]:
    """Pathspecs that leave out every pattern, except "!" lines and those listed in keep."""
    return [f":(exclude){p}" for p in patterns if not p.startswith("!") and p not in keep]
