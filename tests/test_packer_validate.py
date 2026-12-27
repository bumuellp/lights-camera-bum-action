"""Unit tests for the packer-validate composite action and script."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ACTION_DIR = Path(__file__).resolve().parent.parent / "packer-validate"


def _run(tmp_path, failing_command="", **env):
    """Run the script with a fake Packer. Returns the result and the recorded calls."""
    log = tmp_path / "packer.log"
    packer = tmp_path / "bin" / "packer"
    packer.parent.mkdir()
    packer.write_text(
        f'#!/usr/bin/env bash\necho "$*" >>"{log}"\n[ "$1" != "{failing_command}" ] || exit 3\n'
    )
    packer.chmod(0o755)
    res = subprocess.run(
        ["bash", str(ACTION_DIR / "validate.sh")],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": f"{packer.parent}:{os.environ['PATH']}", **env},
    )
    return res, log.read_text().splitlines()


def test_script_receives_every_input():
    action = yaml.safe_load((ACTION_DIR / "action.yml").read_text(encoding="utf-8"))
    setup, validate = action["runs"]["steps"]
    assert setup["with"]["version"] == "${{ inputs.packer-version }}"
    assert validate["working-directory"] == "${{ inputs.working-directory }}"
    assert validate["env"]["TEMPLATE"] == "${{ inputs.template }}"
    assert validate["env"]["VAR_FILE"] == "${{ inputs.var-file }}"


def test_installs_plugins_before_validating(tmp_path):
    res, calls = _run(tmp_path, TEMPLATE="images/a", VAR_FILE="values.pkrvars.json")
    assert res.returncode == 0, res.stderr
    assert calls == ["init images/a", "validate -var-file=values.pkrvars.json images/a"]


def test_checks_the_current_folder_without_values_by_default(tmp_path):
    res, calls = _run(tmp_path, TEMPLATE="", VAR_FILE="")
    assert res.returncode == 0, res.stderr
    assert calls == ["init .", "validate ."]


@pytest.mark.parametrize(
    ("command", "expected"), [("init", ["init ."]), ("validate", ["init .", "validate ."])]
)
def test_fails_when_packer_fails(tmp_path, command, expected):
    res, calls = _run(tmp_path, failing_command=command)
    assert res.returncode == 3
    assert calls == expected
