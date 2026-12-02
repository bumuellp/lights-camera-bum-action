"""Unit tests for helm-chart-test, helm-chart-audit, release-helm-charts, and workflows."""

import hashlib
import os
import subprocess
import tarfile
from pathlib import Path

import yaml

ACTION_ROOT = Path(__file__).resolve().parent.parent

TEST_ACTION_DIR = ACTION_ROOT / "helm-chart-test"
AUDIT_ACTION_DIR = ACTION_ROOT / "helm-chart-audit"
RELEASE_ACTION_DIR = ACTION_ROOT / "release-helm-charts"

HELM_CI_WF = ACTION_ROOT / ".github" / "workflows" / "helm-ci.yml"
HELM_RELEASE_WF = ACTION_ROOT / ".github" / "workflows" / "release-helm-charts.yml"

INSTALL_UNITTEST = TEST_ACTION_DIR / "install_unittest.sh"
LINT_AND_TEST = TEST_ACTION_DIR / "lint_and_test.sh"
INSTALL_TOOLS = AUDIT_ACTION_DIR / "install_tools.sh"
AUDIT_CHARTS = AUDIT_ACTION_DIR / "audit.sh"
RELEASE_CHARTS = RELEASE_ACTION_DIR / "release.sh"


def _write_exec(path: Path, body: str) -> None:
    path.write_text("#!/usr/bin/env bash\n" + body)
    path.chmod(0o755)


def _make_chart(
    base: Path,
    name: str,
    *,
    is_library: bool = False,
    with_tests: bool = False,
    with_ci_values: bool = False,
) -> Path:
    cdir = base / name
    cdir.mkdir(parents=True, exist_ok=True)
    chart_yaml = f"apiVersion: v2\nname: {name}\nversion: 0.1.0\n"
    chart_yaml += "type: library\n" if is_library else "type: application\n"
    (cdir / "Chart.yaml").write_text(chart_yaml)
    if with_tests:
        (cdir / "tests").mkdir(exist_ok=True)
        (cdir / "tests" / "basic_test.yaml").write_text("suite: test\n")
    if with_ci_values:
        (cdir / "ci").mkdir(exist_ok=True)
        (cdir / "ci" / "standard-values.yaml").write_text("foo: bar\n")
    return cdir


def test_helm_actions_and_workflows_valid():
    for path in (
        TEST_ACTION_DIR / "action.yml",
        AUDIT_ACTION_DIR / "action.yml",
        RELEASE_ACTION_DIR / "action.yml",
    ):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert data["runs"]["using"] == "composite"

    ci_wf = yaml.safe_load(HELM_CI_WF.read_text(encoding="utf-8"))
    assert ci_wf["permissions"] == {"contents": "read"}
    assert "workflow_call" in ci_wf["on"]
    assert ci_wf["concurrency"]["group"].startswith("helm-ci-")

    rel_wf = yaml.safe_load(HELM_RELEASE_WF.read_text(encoding="utf-8"))
    assert rel_wf["permissions"] == {"contents": "read", "packages": "write"}
    assert rel_wf["jobs"]["verify"]["permissions"] == {"contents": "read"}
    assert rel_wf["jobs"]["release"]["permissions"] == {
        "contents": "read",
        "packages": "write",
    }
    assert rel_wf["jobs"]["release"]["needs"] == ["verify"]
    assert rel_wf["concurrency"]["group"].startswith("release-helm-charts-")
    assert "helm-unittest-sha256" in rel_wf["on"]["workflow_call"]["inputs"]
    assert "workflow_call" in rel_wf["on"]


def test_helm_scripts_are_executable():
    for script in (
        INSTALL_UNITTEST,
        LINT_AND_TEST,
        INSTALL_TOOLS,
        AUDIT_CHARTS,
        RELEASE_CHARTS,
    ):
        assert os.access(script, os.X_OK), f"{script} is not executable"


def test_lint_and_test_separates_library_runs_profiles_tests_and_ct(tmp_path):
    charts = tmp_path / "charts"
    _make_chart(charts, "bum-common", is_library=True)
    _make_chart(charts, "bum-app", with_tests=True, with_ci_values=True)
    (tmp_path / "ct.yaml").write_text("target-branch: main\n")

    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    log = tmp_path / "calls.log"
    _write_exec(mock_bin / "helm", f'echo "helm $*" >> "{log}"\nexit 0\n')
    _write_exec(mock_bin / "ct", f'echo "ct $*" >> "{log}"\nexit 0\n')

    res = subprocess.run(
        ["bash", str(LINT_AND_TEST)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": f"{mock_bin}:{os.environ.get('PATH', '')}",
            "CHARTS_DIR": "charts",
            "CT_CONFIG": "ct.yaml",
            "RUN_CT": "true",
            "GITHUB_EVENT_NAME": "pull_request",
        },
    )
    assert res.returncode == 0, res.stderr
    lines = log.read_text().splitlines()
    assert lines == [
        "helm lint --strict charts/bum-common",
        "helm dependency update charts/bum-app",
        "helm lint --strict charts/bum-app",
        "helm lint --strict charts/bum-app -f charts/bum-app/ci/standard-values.yaml",
        "helm unittest charts/bum-app",
        "ct lint --config ct.yaml",
    ]


def test_lint_and_test_fails_when_no_charts_found(tmp_path):
    (tmp_path / "charts").mkdir()
    res = subprocess.run(
        ["bash", str(LINT_AND_TEST)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": os.environ.get("PATH", ""), "CHARTS_DIR": "charts"},
    )
    assert res.returncode == 1
    assert "No Helm charts found" in res.stderr


def test_lint_and_test_fails_on_missing_custom_ct_config(tmp_path):
    _make_chart(tmp_path / "charts", "bum-app")
    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    _write_exec(mock_bin / "helm", "exit 0\n")

    res = subprocess.run(
        ["bash", str(LINT_AND_TEST)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": f"{mock_bin}:{os.environ.get('PATH', '')}",
            "CHARTS_DIR": "charts",
            "CT_CONFIG": "custom-ct.yaml",
            "RUN_CT": "true",
            "GITHUB_EVENT_NAME": "pull_request",
        },
    )
    assert res.returncode == 1
    assert "ct-config file not found" in res.stderr


def test_audit_isolates_combined_manifest_outside_render_dir(tmp_path):
    charts = tmp_path / "charts"
    _make_chart(charts, "bum-common", is_library=True)
    _make_chart(charts, "zero-trust-namespace")
    _make_chart(charts, "observability-lite", with_ci_values=True)
    (tmp_path / "trivy.yaml").write_text("severity: HIGH\n")
    (tmp_path / ".trivyignore.yaml").write_text("misconfigurations: []\n")

    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    log = tmp_path / "calls.log"
    render_files_log = tmp_path / "render_files.log"
    _write_exec(
        mock_bin / "helm",
        f'echo "helm $*" >> "{log}"\n'
        'if [ "$1" = "template" ]; then echo "kind: Namespace"; fi\n'
        "exit 0\n",
    )
    _write_exec(mock_bin / "kubeconform", f'echo "kubeconform $*" >> "{log}"\nexit 0\n')
    _write_exec(mock_bin / "kube-score", f'echo "kube-score $*" >> "{log}"\nexit 0\n')
    _write_exec(
        mock_bin / "trivy",
        f'echo "trivy $*" >> "{log}"\nls -1 "${{@: -1}}" > "{render_files_log}"\nexit 0\n',
    )

    render_dir = tmp_path / "rendered"
    res = subprocess.run(
        ["bash", str(AUDIT_CHARTS)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": f"{mock_bin}:{os.environ.get('PATH', '')}",
            "HOME": str(tmp_path / "home"),
            "TMPDIR": str(tmp_path),
            "BIN_DIR": str(tmp_path / "missing-bin"),
            "RENDER_DIR": str(render_dir),
            "CHARTS_DIR": "charts",
            "CHART_NAMESPACES": "observability-lite=monitoring",
            "CHART_KUBE_SCORE_IGNORES": "zero-trust-namespace=pod-networkpolicy,networkpolicy-targets-pod",
            "COMBINED_KUBE_SCORE": "obs charts/observability-lite charts/observability-lite/ci/standard-values.yaml",
        },
    )
    assert res.returncode == 0, res.stderr
    lines = log.read_text().splitlines()

    assert "helm template ci-default charts/observability-lite --namespace monitoring" in lines
    assert "helm template ci-default charts/zero-trust-namespace --namespace default" in lines
    assert any(
        "kube-score score --kubernetes-version v1.36 --ignore-test pod-networkpolicy,networkpolicy-targets-pod"
        in line
        for line in lines
    )
    assert any(
        line.startswith(
            "helm template obs charts/observability-lite -f charts/observability-lite/ci/standard-values.yaml"
        )
        for line in lines
    )
    assert any(
        line.startswith("kube-score score --kubernetes-version v1.36 ")
        and f"{render_dir}/_combined.yaml" not in line
        for line in lines
    )
    assert "_combined.yaml" not in render_files_log.read_text()
    assert f"trivy config --config trivy.yaml --ignorefile .trivyignore.yaml {render_dir}" in lines


def test_audit_adds_exit_code_1_when_trivy_config_absent_and_fails_on_missing_chart(
    tmp_path,
):
    charts = tmp_path / "charts"
    _make_chart(charts, "bum-app")
    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    log = tmp_path / "calls.log"
    _write_exec(mock_bin / "helm", 'echo "kind: Pod"\nexit 0\n')
    _write_exec(mock_bin / "kubeconform", "exit 0\n")
    _write_exec(mock_bin / "kube-score", "exit 0\n")
    _write_exec(mock_bin / "trivy", f'echo "trivy $*" >> "{log}"\nexit 0\n')

    render_dir = tmp_path / "rendered"
    res = subprocess.run(
        ["bash", str(AUDIT_CHARTS)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": f"{mock_bin}:{os.environ.get('PATH', '')}",
            "HOME": str(tmp_path / "home"),
            "TMPDIR": str(tmp_path),
            "RENDER_DIR": str(render_dir),
            "CHARTS_DIR": "charts",
        },
    )
    assert res.returncode == 0, res.stderr
    assert f"trivy config --exit-code 1 {render_dir}" in log.read_text().splitlines()

    res_missing = subprocess.run(
        ["bash", str(AUDIT_CHARTS)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": f"{mock_bin}:{os.environ.get('PATH', '')}",
            "HOME": str(tmp_path / "home"),
            "TMPDIR": str(tmp_path),
            "CHARTS": "charts/bum-app charts/typo-chart",
        },
    )
    assert res_missing.returncode == 1
    assert "Chart.yaml not found in 'charts/typo-chart'" in res_missing.stderr


def test_release_skips_published_pushes_new_and_fails_on_missing_chart(tmp_path):
    charts = tmp_path / "charts"
    _make_chart(charts, "bum-common", is_library=True)
    _make_chart(charts, "bum-app")
    _make_chart(charts, "edge-gateway")

    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    log = tmp_path / "calls.log"
    _write_exec(
        mock_bin / "helm",
        f'echo "helm $*" >> "{log}"\n'
        'if [ "$1" = "show" ] && [ "$2" = "chart" ]; then\n'
        '  case "$3" in\n'
        "    oci://ghcr.io/myorg/charts/bum-app) exit 0 ;;\n"
        "    oci://ghcr.io/myorg/charts/edge-gateway) exit 1 ;;\n"
        '    charts/bum-app) echo -e "name: bum-app\\nversion: 0.1.0"; exit 0 ;;\n'
        '    charts/edge-gateway) echo -e "name: edge-gateway\\nversion: 0.1.0"; exit 0 ;;\n'
        "  esac\n"
        "fi\n"
        'if [ "$1" = "package" ]; then\n'
        '  cname="$(basename "$2")"\n'
        '  dest=""\n'
        '  prev=""\n'
        '  for a in "$@"; do\n'
        '    if [ "$prev" = "--destination" ]; then dest="$a"; fi\n'
        '    prev="$a"\n'
        "  done\n"
        '  touch "${dest}/${cname}-0.1.0.tgz"\n'
        "fi\n"
        "exit 0\n",
    )

    pkg_dir = tmp_path / "pkgs"
    res = subprocess.run(
        ["bash", str(RELEASE_CHARTS)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": f"{mock_bin}:{os.environ.get('PATH', '')}",
            "TMPDIR": str(tmp_path),
            "CHARTS_DIR": "charts",
            "PKG_DIR": str(pkg_dir),
            "REGISTRY_USER": "bot",
            "REGISTRY_TOKEN": "secret-token",
            "REPOSITORY_OWNER": "MyOrg",
        },
    )
    assert res.returncode == 0, res.stderr
    assert "secret-token" not in res.stdout
    lines = log.read_text().splitlines()
    assert "helm registry login ghcr.io -u bot --password-stdin" in lines
    assert not any("push" in line and "bum-app" in line for line in lines)
    assert f"helm push {pkg_dir}/edge-gateway-0.1.0.tgz oci://ghcr.io/myorg/charts" in lines
    assert "helm registry logout ghcr.io" in lines

    res_missing = subprocess.run(
        ["bash", str(RELEASE_CHARTS)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": f"{mock_bin}:{os.environ.get('PATH', '')}",
            "CHARTS": "charts/bum-app charts/missing-chart",
            "REGISTRY_USER": "bot",
            "REGISTRY_TOKEN": "secret-token",
            "REPOSITORY_OWNER": "MyOrg",
        },
    )
    assert res_missing.returncode == 1
    assert "Chart.yaml not found in 'charts/missing-chart'" in res_missing.stderr


def test_install_unittest_skips_when_present_and_installs_with_sha256(tmp_path):
    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()

    # Exercise skip branch when plugin already exists.
    _write_exec(
        mock_bin / "helm",
        'if [ "$1" = "plugin" ]; then printf "NAME\\tVERSION\\nunittest\\t0.7.2\\n"; fi\nexit 0\n',
    )
    res_skip = subprocess.run(
        ["bash", str(INSTALL_UNITTEST)],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": f"{mock_bin}:{os.environ.get('PATH', '')}", "TMPDIR": str(tmp_path)},
    )
    assert res_skip.returncode == 0, res_skip.stderr
    assert "already installed" in res_skip.stdout

    # Exercise SHA256-verified installation branch.
    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir()
    src = tmp_path / "src"
    src.mkdir()
    (src / "plugin.yaml").write_text("name: unittest\n")
    tar_path = tmp_path / "helm-unittest.tgz"
    with tarfile.open(tar_path, "w:gz") as tar:
        tar.add(src / "plugin.yaml", arcname="plugin.yaml")
    digest = hashlib.sha256(tar_path.read_bytes()).hexdigest()

    _write_exec(
        mock_bin / "helm",
        'if [ "$1" = "plugin" ]; then printf "NAME\\tVERSION\\n"; exit 0; fi\n'
        f'if [ "$1" = "env" ]; then echo "{plugin_dir}"; exit 0; fi\n',
    )
    _write_exec(
        mock_bin / "curl",
        'out=""\n'
        'while [ "$#" -gt 0 ]; do\n'
        '  if [ "$1" = "-o" ]; then out="$2"; fi\n'
        "  shift\n"
        "done\n"
        f'cp "{tar_path}" "$out"\n',
    )

    res = subprocess.run(
        ["bash", str(INSTALL_UNITTEST)],
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": f"{mock_bin}:{os.environ.get('PATH', '')}",
            "TMPDIR": str(tmp_path),
            "HELM_UNITTEST_VERSION": "v9.9.9",
            "HELM_UNITTEST_SHA256": digest,
        },
    )
    assert res.returncode == 0, res.stderr
    assert (plugin_dir / "helm-unittest" / "plugin.yaml").is_file()


def test_install_tools_uses_cache_marker_when_already_installed(tmp_path):
    bin_dir = tmp_path / "tools"
    bin_dir.mkdir()
    for tool, ver in (
        ("kubeconform", "v0.6.7"),
        ("kube-score", "v1.18.0"),
        ("trivy", "v0.76.2"),
    ):
        _write_exec(bin_dir / tool, "exit 0\n")
        (bin_dir / f".{tool}-version").write_text(ver)

    github_path = tmp_path / "github_path"
    res = subprocess.run(
        ["bash", str(INSTALL_TOOLS)],
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(tmp_path),
            "TMPDIR": str(tmp_path),
            "BIN_DIR": str(bin_dir),
            "GITHUB_PATH": str(github_path),
        },
    )
    assert res.returncode == 0, res.stderr
    assert "kubeconform v0.6.7 already installed." in res.stdout
    assert "kube-score v1.18.0 already installed." in res.stdout
    assert "trivy v0.76.2 already installed." in res.stdout
    assert str(bin_dir) in github_path.read_text()
