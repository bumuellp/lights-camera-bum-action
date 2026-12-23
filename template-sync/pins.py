"""Keep the target repository's own version pins when syncing template files.

Renovate owns version pins in every repository. When the template changes a
file, the template's pins must not overwrite the pins Renovate already moved
forward (or backward) in the target repository. This helper rewrites the pins
in a template file to the values the target repository already uses.

Recognised pins (one per line):
  * GitHub Actions / reusable workflows: ``uses: owner/repo[/path]@ref # vX``
  * Container images:                     ``image: name:tag[@sha256:...]``
  * Dockerfile base images:               ``FROM name:tag[@sha256:...]``
  * ``# renovate: datasource=... depName=...`` annotated values (same line or
    the line below, YAML ``key: value`` and Dockerfile ``ARG/ENV X=value``)
  * pre-commit hooks:                     ``rev: ...`` below ``- repo: url``

Used by sync.py: scan_text() collects the pins a file uses, normalize_bytes()
rewrites a template file's pins to the child's values for the same file
(preferred) or, if unique, to the repository-wide map.
"""

from __future__ import annotations

import re

# The "rest" group is the pin alone: what Renovate changes. Anything after it on the
# line (AS stage names, other comments) belongs to the file and is synced normally.
TOKEN = r"""[^\s"'#]+"""
USES_RE = re.compile(
    r"""^\s*-?\s*uses:\s*(?P<q>["']?)(?P<name>[^@\s"'#]+)(?P<rest>@[^\s"'#]+(?:\s+#\s*\S+)?)"""
)
IMAGE_NAME = r"(?:[a-z0-9.-]+(?::\d+)?/)?[a-z0-9][a-z0-9./_-]*?"
IMAGE_TAG = r"""(?P<rest>:[^\s"'@#]+(?:@sha256:[a-f0-9]+)?)(?=[\s"'#]|$)"""
IMAGE_RE = re.compile(rf"""^\s*-?\s*image:\s*(?P<q>["']?)(?P<name>{IMAGE_NAME}){IMAGE_TAG}""")
FROM_RE = re.compile(
    rf"""^\s*FROM\s+(?:--platform=\S+\s+)?(?P<q>)(?P<name>{IMAGE_NAME}){IMAGE_TAG}""", re.IGNORECASE
)
RENOVATE_RE = re.compile(r"#\s*renovate:\s*datasource=\S+\s+depName=(?P<dep>\S+)")
YAML_VALUE_RE = re.compile(rf"""^(?P<head>\s*-?\s*[\w.-]+:\s*)(?P<q>["']?)(?P<rest>{TOKEN})""")
ARG_VALUE_RE = re.compile(rf"""^(?P<head>\s*(?:ARG|ENV)\s+\w+=)(?P<q>["']?)(?P<rest>{TOKEN})""")
PRECOMMIT_REPO_RE = re.compile(r"""^\s*-\s*repo:\s*["']?(?P<url>[^\s"'#]+)""")
PRECOMMIT_REV_RE = re.compile(rf"""^(?P<head>\s*rev:\s*)(?P<q>["']?)(?P<rest>{TOKEN})""")

Pin = tuple[int, str, str, int, int]  # line index, key, quote char, start and end of the pin
Found = dict[str, list[tuple[str, str]]]  # key -> [(quote char, pin text)]


def find_pins(lines: list[str]) -> list[Pin]:
    pins: list[Pin] = []
    precommit_repo: str | None = None

    def add(i: int, key: str, m: re.Match[str]) -> None:
        pins.append((i, key, m.group("q"), m.start("rest"), m.end("rest")))

    for i, line in enumerate(lines):
        text = line.rstrip("\r\n")

        m = PRECOMMIT_REPO_RE.match(text)
        if m:
            precommit_repo = m.group("url")
            continue

        m = USES_RE.match(text)
        if m and not m.group("name").startswith(("./", "docker://")):
            add(i, "uses:" + m.group("name"), m)
            continue

        m = IMAGE_RE.match(text) or FROM_RE.match(text)
        if m:
            add(i, "image:" + m.group("name"), m)
            continue

        m = RENOVATE_RE.search(text)
        if m:
            dep = m.group("dep")
            comment_at = text.find("#")
            same_line = YAML_VALUE_RE.match(text[:comment_at]) if comment_at > 0 else None
            if same_line:
                add(i, "renovate:" + dep, same_line)
            elif i + 1 < len(lines):
                nxt = lines[i + 1].rstrip("\r\n")
                v = YAML_VALUE_RE.match(nxt) or ARG_VALUE_RE.match(nxt)
                if v and not nxt.lstrip().startswith("#"):
                    add(i + 1, "renovate:" + dep, v)
            continue

        m = PRECOMMIT_REV_RE.match(text)
        if m and precommit_repo:
            add(i, "rev:" + precommit_repo, m)
            precommit_repo = None  # one rev per repo; a later rev: belongs to something else
    return pins


def scan_text(text: str) -> Found:
    """Map key -> list of (quote char, pin) found in text."""
    lines = text.splitlines(keepends=True)
    found: Found = {}
    for idx, key, quote, start, end in find_pins(lines):
        found.setdefault(key, []).append((quote, lines[idx][start:end]))
    return found


def unique(values: list[tuple[str, str]] | None) -> tuple[str, str] | None:
    if not values:
        return None
    return values[0] if len(set(values)) == 1 else None


def normalize(text: str, child: Found, repo: Found) -> tuple[str, int]:
    lines = text.splitlines(keepends=True)
    replaced = 0
    for idx, key, quote, start, end in find_pins(lines):
        pick = unique(child.get(key))
        if pick is None and key not in child:
            pick = unique(repo.get(key))
        if pick is None or pick[0] != quote:
            continue
        line = lines[idx]
        new_line = line[:start] + pick[1] + line[end:]
        if new_line != line:
            lines[idx] = new_line
            replaced += 1
    return "".join(lines), replaced


def normalize_bytes(data: bytes, child: Found, repo_map: Found) -> bytes:
    """normalize() for file contents. Line endings are kept as they are (CRLF stays CRLF);
    files that aren't UTF-8 have no pins to rewrite and are returned unchanged."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data
    return normalize(text, child, repo_map)[0].encode("utf-8")
