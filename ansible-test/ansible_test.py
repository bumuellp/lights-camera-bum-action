#!/usr/bin/env python3
"""Build collections, install dependencies, check the syntax of playbooks, and run them in containers."""

from __future__ import annotations

import argparse
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

VERSIONS_FILE = Path(__file__).resolve().parent / "requirements.txt"
DEFAULT_PLAYBOOKS_GLOB = "playbooks/*.yml tests/*playbook*.yml"
DEFAULT_INVENTORY = "tests/inventory.ini"
DEFAULT_GALAXY_FILE = "galaxy.yml"
DEFAULT_REQUIREMENTS_FILE = "requirements.yml"
CONTAINER_DIR = Path(__file__).resolve().parent / "container"
DEFAULT_CONTAINER_IMAGE = "debian:13"


def _env_or_default(name: str, default: str) -> str:
    """Return environment variable value, keeping explicit empty strings."""
    return os.environ[name] if name in os.environ else default


def _venv_dir() -> Path:
    """Resolve the isolated Ansible virtualenv path."""
    raw = os.environ.get("ANSIBLE_VENV_DIR", "").strip()
    if raw:
        return Path(raw)
    return Path.home() / ".local" / "share" / "ansible-test-venv"


def _run_cmd(cmd: list[str], env: dict[str, str] | None = None) -> int:
    """Run a subprocess without raising, returning its exit code."""
    sys.stdout.flush()
    sys.stderr.flush()
    return subprocess.run(cmd, env=env, check=False).returncode


def _packages(run_lint: bool) -> dict[str, str]:
    """Return the packages to install with their versions, inputs before requirements.txt."""
    lines = VERSIONS_FILE.read_text(encoding="utf-8").splitlines()
    defaults = dict(line.strip().split("==", 1) for line in lines if "==" in line)
    names = ["ansible-core", "ansible-lint", "yamllint"] if run_lint else ["ansible-core"]
    return {
        name: os.environ.get(f"{name.upper().replace('-', '_')}_VERSION") or defaults[name]
        for name in names
    }


def cmd_cache_key() -> int:
    """Write the version part of the virtualenv cache key to the step outputs."""
    run_lint = os.environ.get("RUN_LINT", "false").strip().lower() == "true"
    key = "-".join([*_packages(run_lint).values(), *([] if run_lint else ["nolint"])])
    print(f"Tool versions: {key}")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"key={key}\n")
    return 0


def cmd_setup() -> int:
    """Ensure the isolated ansible-core (and optional lint) venv matches spec."""
    venv_dir = _venv_dir()
    run_lint = os.environ.get("RUN_LINT", "false").strip().lower() == "true"
    marker_file = venv_dir / ".installed-spec"

    pkgs = [f"{name}=={version}" for name, version in _packages(run_lint).items()]
    required_bins = ["python", "ansible-playbook", "ansible-galaxy"]
    if run_lint:
        required_bins.extend(["ansible-lint", "yamllint"])

    spec = f"py{sys.version_info.major}.{sys.version_info.minor} {' '.join(pkgs)}"
    bins_ready = all(
        (venv_dir / "bin" / name).is_file() and os.access(venv_dir / "bin" / name, os.X_OK)
        for name in required_bins
    )
    if bins_ready and marker_file.is_file() and marker_file.read_text(encoding="utf-8") == spec:
        print(f"Ansible environment already installed: {spec}")
        return 0

    print(f"Installing {spec} into {venv_dir}...")
    rc = _run_cmd([sys.executable, "-m", "venv", "--clear", str(venv_dir)])
    if rc != 0:
        return rc

    uv_bin = shutil.which("uv")
    if uv_bin:
        install_cmd = [
            uv_bin,
            "pip",
            "install",
            "--python",
            str(venv_dir / "bin" / "python"),
            "--quiet",
            *pkgs,
        ]
    else:
        install_cmd = [
            str(venv_dir / "bin" / "pip"),
            "install",
            "--quiet",
            "--no-cache-dir",
            *pkgs,
        ]

    rc = _run_cmd(install_cmd)
    if rc != 0:
        return rc

    marker_file.write_text(spec, encoding="utf-8")
    return 0


def _install_requirements(requirements: str, collections_dir: Path, env: dict[str, str]) -> int:
    """Install the newest matching collections, or keep cached ones if that fails."""
    install = ["ansible-galaxy", "collection", "install"]
    args = ["-r", requirements, "-p", str(collections_dir)]
    if _run_cmd([*install, "--upgrade", *args], env=env) == 0:
        return 0

    # Without --upgrade, ansible-galaxy does not contact the server for collections that are
    # already installed in a suitable version, so cached ones still work during an outage.
    print("::warning::Could not update the Ansible collections, trying the cached versions")
    path = os.pathsep.join(
        filter(None, [str(collections_dir), env.get("ANSIBLE_COLLECTIONS_PATH")])
    )
    return _run_cmd([*install, *args], env={**env, "ANSIBLE_COLLECTIONS_PATH": path})


def _install_galaxy_dependencies(
    galaxy_file: Path, tmp_dir: Path, collections_dir: Path, env: dict[str, str]
) -> int:
    """Install dependencies declared in galaxy.yml into the cached dir."""
    import yaml

    data = yaml.safe_load(galaxy_file.read_text(encoding="utf-8")) or {}
    deps = data.get("dependencies") or {}
    if not deps:
        return 0
    if not isinstance(deps, dict):
        print(
            f"ERROR: dependencies in {galaxy_file} must be a mapping",
            file=sys.stderr,
        )
        return 1

    deps_req = tmp_dir / "galaxy-deps.yml"
    items = [
        {"name": name, "version": str(ver)}
        if ver is not None and str(ver).strip()
        else {"name": name}
        for name, ver in deps.items()
    ]
    deps_req.write_text(yaml.safe_dump({"collections": items}), encoding="utf-8")
    print(f"=== Installing collection dependencies from {galaxy_file} ===")
    return _install_requirements(str(deps_req), collections_dir, env)


def _build_local_collection(
    galaxy_file: Path, tmp_dir: Path, collections_dir: Path, env: dict[str, str]
) -> tuple[int, Path | None]:
    """Build local collection and install it into an uncached temp directory."""
    rc = _install_galaxy_dependencies(galaxy_file, tmp_dir, collections_dir, env)
    if rc != 0:
        return rc, None

    galaxy_dir = str(galaxy_file.parent) or "."
    print(f"=== Building collection from {galaxy_dir} ===")
    rc = _run_cmd(
        [
            "ansible-galaxy",
            "collection",
            "build",
            "--force",
            "--output-path",
            str(tmp_dir),
            galaxy_dir,
        ],
        env=env,
    )
    if rc != 0:
        return rc, None

    tarballs = sorted(tmp_dir.glob("*.tar.gz"))
    if not tarballs:
        print("ERROR: collection build produced no tarball", file=sys.stderr)
        return 1, None

    local_dir = tmp_dir / "collections"
    local_dir.mkdir(parents=True, exist_ok=True)
    rc = _run_cmd(
        [
            "ansible-galaxy",
            "collection",
            "install",
            "--no-deps",
            "--force",
            str(tarballs[0]),
            "-p",
            str(local_dir),
        ],
        env=env,
    )
    return rc, local_dir


def _discover_playbooks(playbooks_glob: str) -> list[str]:
    """Expand space/newline-separated glob patterns while preserving order."""
    seen: set[str] = set()
    playbooks: list[str] = []
    for pattern in playbooks_glob.split():
        for match in sorted(glob.glob(pattern, recursive=True)):
            if Path(match).is_file() and match not in seen:
                seen.add(match)
                playbooks.append(match)
    return playbooks


def _compose_collections_path(local_dir: Path | None, collections_dir: Path, existing: str) -> str:
    """Build colon-separated ANSIBLE_COLLECTIONS_PATH without empty entries."""
    parts: list[str] = []
    if local_dir is not None:
        parts.append(str(local_dir))
    parts.append(str(collections_dir))
    if existing:
        parts.append(existing)
    return os.pathsep.join(parts)


def _run_twice(playbook: str, container: str, env: dict[str, str]) -> int:
    """Run a playbook in a running container. The second run must not change anything."""
    # The comma makes it a list of hosts instead of a file
    cmd = ["ansible-playbook", "-i", f"{container},", "-c", "community.docker.docker", playbook]
    print(f"=== Running {playbook} in a container ===")
    rc = _run_cmd(cmd, env=env)
    if rc != 0:
        return rc

    print(f"=== Running {playbook} again, which must not change anything ===")
    second = subprocess.run(cmd, env=env, check=False, stdout=subprocess.PIPE, text=True)
    print(second.stdout)
    if second.returncode == 0 and not re.search(r"\bchanged=0\b", second.stdout):
        print(
            f"ERROR: the second run of {playbook} changed something, or no host matched",
            file=sys.stderr,
        )
        return 1
    return second.returncode


def _run_in_containers(playbooks: list[str], image: str, env: dict[str, str]) -> int:
    """Run every playbook in its own container with systemd."""
    tag = "ansible-test-container"
    build = ["docker", "build", "-q", "-t", tag, "--build-arg", f"IMAGE={image}"]
    rc = _run_cmd([*build, str(CONTAINER_DIR)], env=env)
    if rc != 0:
        return rc

    for number, playbook in enumerate(playbooks):
        name = f"ansible-test-{os.getpid()}-{number}"
        # systemd needs these rights, and roles that set up a firewall or a tunnel do, too
        start = ["docker", "run", "-d", "--privileged", "--tmpfs", "/run", "--name", name, tag]
        try:
            rc = _run_cmd(start, env=env)
            if rc == 0:
                # Its exit code also tells about units that never work in a container
                _run_cmd(["docker", "exec", name, "systemctl", "is-system-running", "--wait"], env)
                rc = _run_twice(playbook, name, env)
        finally:
            subprocess.run(["docker", "rm", "-f", name], env=env, check=False, capture_output=True)
        if rc != 0:
            return rc
    return 0


def cmd_run() -> int:
    """Build/install Ansible collections, optionally lint, then check and run playbooks."""
    playbooks_glob = os.environ.get("PLAYBOOKS_GLOB") or DEFAULT_PLAYBOOKS_GLOB
    inventory = _env_or_default("INVENTORY", DEFAULT_INVENTORY)
    galaxy_raw = _env_or_default("GALAXY_FILE", DEFAULT_GALAXY_FILE)
    requirements_raw = _env_or_default("REQUIREMENTS_FILE", DEFAULT_REQUIREMENTS_FILE)
    run_lint = os.environ.get("RUN_LINT", "false").strip().lower() == "true"
    container_glob = os.environ.get("CONTAINER_PLAYBOOKS_GLOB", "")
    container_image = os.environ.get("CONTAINER_IMAGE") or DEFAULT_CONTAINER_IMAGE

    env = os.environ.copy()
    venv_bin = _venv_dir() / "bin"
    if venv_bin.is_dir():
        existing_path = env.get("PATH", "")
        env["PATH"] = f"{venv_bin}{os.pathsep}{existing_path}" if existing_path else str(venv_bin)

    collections_raw = env.get("ANSIBLE_TEST_COLLECTIONS_DIR", "").strip()
    collections_dir = (
        Path(collections_raw) if collections_raw else Path.home() / ".ansible" / "collections"
    )
    collections_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        local_dir: Path | None = None

        if galaxy_raw and Path(galaxy_raw).is_file():
            rc, local_dir = _build_local_collection(Path(galaxy_raw), tmp_dir, collections_dir, env)
            if rc != 0:
                return rc

        if requirements_raw and Path(requirements_raw).is_file():
            print(f"=== Installing collections from {requirements_raw} ===")
            rc = _install_requirements(requirements_raw, collections_dir, env)
            if rc != 0:
                return rc

        if container_glob:
            print("=== Installing the Docker connection plugin ===")
            rc = _install_requirements(
                str(CONTAINER_DIR / "requirements.yml"), collections_dir, env
            )
            if rc != 0:
                return rc

        env["ANSIBLE_COLLECTIONS_PATH"] = _compose_collections_path(
            local_dir, collections_dir, env.get("ANSIBLE_COLLECTIONS_PATH", "")
        )

        if run_lint:
            print("=== Running yamllint ===")
            rc = _run_cmd(["yamllint", "."], env=env)
            if rc != 0:
                return rc
            print("=== Running ansible-lint ===")
            rc = _run_cmd(["ansible-lint"], env=env)
            if rc != 0:
                return rc

        inv_args: list[str] = []
        if inventory:
            if not Path(inventory).is_file():
                print(f"ERROR: Inventory file not found: {inventory}", file=sys.stderr)
                return 1
            inv_args = ["-i", inventory]

        playbooks = _discover_playbooks(playbooks_glob)
        if not playbooks:
            print(f"ERROR: No playbooks found matching: {playbooks_glob}", file=sys.stderr)
            return 1

        for pb in playbooks:
            print(f"=== Syntax-checking {pb} ===")
            rc = _run_cmd(["ansible-playbook", *inv_args, pb, "--syntax-check"], env=env)
            if rc != 0:
                return rc

        if container_glob:
            playbooks = _discover_playbooks(container_glob)
            if not playbooks:
                print(f"ERROR: No playbooks found matching: {container_glob}", file=sys.stderr)
                return 1
            return _run_in_containers(playbooks, container_image, env)

    return 0


def main(argv: list[str] | None = None) -> int:
    """Parse CLI subcommands and dispatch them."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    parser = argparse.ArgumentParser(description="Ansible collection test helper")
    parser.add_argument("command", choices=["cache-key", "setup", "run"])
    args = parser.parse_args(argv)
    if args.command == "cache-key":
        return cmd_cache_key()
    if args.command == "setup":
        return cmd_setup()
    return cmd_run()


if __name__ == "__main__":
    raise SystemExit(main())
