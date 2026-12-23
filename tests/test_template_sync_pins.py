"""Unit tests for template-sync/pins.py: template pins are rewritten to the repository's own pins."""

import sys
from pathlib import Path

ACTION_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ACTION_ROOT / "template-sync"))

import pins


def norm(child: str, template: str, repo_map: dict | None = None) -> str:
    text, _ = pins.normalize(template + "\n", pins.scan_text(child + "\n"), repo_map or {})
    return text.rstrip("\n")


def test_action_pins_and_version_comments_come_from_the_child():
    out = norm(
        "      - uses: actions/checkout@111 # v7.0.1", "      - uses: actions/checkout@222 # v6"
    )
    assert out == "      - uses: actions/checkout@111 # v7.0.1"


def test_reusable_workflow_refs_are_matched_by_full_path():
    out = norm(
        "    uses: o/r/.github/workflows/ci.yml@aaa # v1.19.0",
        "    uses: o/r/.github/workflows/ci.yml@bbb # v1.14.0",
    )
    assert out == "    uses: o/r/.github/workflows/ci.yml@aaa # v1.19.0"


def test_local_actions_are_left_alone():
    assert norm("    uses: ./.github/actions/x", "    uses: ./.github/actions/x") == (
        "    uses: ./.github/actions/x"
    )


def test_container_image_tags_and_digests_come_from_the_child():
    out = norm("    image: ghcr.io/o/app:1.5.0@sha256:abc", "    image: ghcr.io/o/app:1.2.0")
    assert out == "    image: ghcr.io/o/app:1.5.0@sha256:abc"


def test_registry_with_port_is_part_of_the_image_name():
    out = norm("    image: reg.local:5000/other:2.0", "    image: reg.local:5000/app:1.0")
    assert out == "    image: reg.local:5000/app:1.0"
    out = norm("    image: reg.local:5000/app:2.0", "    image: reg.local:5000/app:1.0")
    assert out == "    image: reg.local:5000/app:2.0"


def test_dockerfile_from_lines_come_from_the_child():
    out = norm("FROM python:3.13-slim@sha256:def", "FROM python:3.12-slim")
    assert out == "FROM python:3.13-slim@sha256:def"
    out = norm("FROM localhost:5000/base:2", "FROM localhost:5000/base:1")
    assert out == "FROM localhost:5000/base:2"


def test_renovate_annotated_values_on_the_next_line_come_from_the_child():
    child = (
        '# renovate: datasource=github-releases depName=opentofu/opentofu\ntofu_version: "1.10.0"'
    )
    template = (
        '# renovate: datasource=github-releases depName=opentofu/opentofu\ntofu_version: "1.8.0"'
    )
    assert norm(child, template) == child


def test_renovate_annotated_dockerfile_arg():
    child = "# renovate: datasource=pypi depName=uv\nARG UV_VERSION=0.9.0"
    template = "# renovate: datasource=pypi depName=uv\nARG UV_VERSION=0.5.0"
    assert norm(child, template) == child


def test_pre_commit_revs_are_matched_by_repo_url():
    child = "  - repo: https://github.com/a/b\n    rev: v5.0.0"
    template = "  - repo: https://github.com/a/b\n    rev: v4.0.0"
    assert norm(child, template) == child


def test_a_dependency_the_child_does_not_use_keeps_the_template_value():
    out = norm(
        "      - uses: actions/setup-node@111 # v5", "      - uses: actions/checkout@222 # v6"
    )
    assert out == "      - uses: actions/checkout@222 # v6"


def test_ambiguous_child_pins_are_not_guessed():
    out = norm("  - uses: a/b@1 # v1\n  - uses: a/b@2 # v2", "  - uses: a/b@3 # v3")
    assert out == "  - uses: a/b@3 # v3"


def test_different_quoting_is_left_alone_instead_of_producing_broken_yaml():
    out = norm('    uses: "a/b@1" # v1', "    uses: a/b@3 # v3")
    assert out == "    uses: a/b@3 # v3"


def test_the_repository_wide_map_is_used_when_the_file_is_new_to_the_child():
    repo_map = pins.scan_text("      - uses: actions/checkout@111 # v7\n")
    text, replaced = pins.normalize("      - uses: actions/checkout@222 # v6\n", {}, repo_map)
    assert text == "      - uses: actions/checkout@111 # v7\n"
    assert replaced == 1


def test_normalize_bytes_passes_non_utf8_files_through_unchanged():
    data = "caf\xe9 uses: a/b@1\n".encode("latin-1")
    assert pins.normalize_bytes(data, pins.scan_text("uses: a/b@2\n"), {}) == data


def test_files_without_trailing_newline_keep_it_that_way():
    text, _ = pins.normalize("uses: a/b@2 # v2", pins.scan_text("uses: a/b@1 # v1\n"), {})
    assert text == "uses: a/b@1 # v1"


def test_normalize_bytes_keeps_crlf_line_endings():
    child = pins.scan_text("  - uses: actions/checkout@111 # v7\r\n")
    data = b"a: 1\r\n  - uses: actions/checkout@222 # v6\r\n"
    assert (
        pins.normalize_bytes(data, child, {}) == b"a: 1\r\n  - uses: actions/checkout@111 # v7\r\n"
    )


def test_only_the_pin_is_replaced_the_rest_of_the_line_still_syncs():
    """The template renamed the build stage; the child's newer tag must not undo that."""
    out = norm("FROM python:3.13 AS build", "FROM python:3.12 AS builder")
    assert out == "FROM python:3.13 AS builder"
    out = norm("  image: redis:8 # cache", "  image: redis:7 # cache for sessions")
    assert out == "  image: redis:8 # cache for sessions"
    out = norm("      - uses: a/b@111 # v2", "      - uses: a/b@222 # v1  # see docs")
    assert out == "      - uses: a/b@111 # v2  # see docs"


def test_renovate_values_end_at_the_value():
    child = "    # renovate: datasource=github-releases depName=x/y\n    version: 2.0.0 # pinned"
    template = "    # renovate: datasource=github-releases depName=x/y\n    version: 1.0.0 # why"
    assert norm(child, template).endswith("version: 2.0.0 # why")


def test_a_rev_after_the_pre_commit_repos_is_not_mistaken_for_a_hook_pin():
    child = "  - repo: https://github.com/a/b\n    rev: v2\nother:\n  rev: keep-child"
    template = "  - repo: https://github.com/a/b\n    rev: v1\nother:\n  rev: from-template"
    assert norm(child, template).splitlines()[-1] == "  rev: from-template"
