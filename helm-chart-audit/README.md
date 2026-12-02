# `helm-chart-audit`

Composite GitHub Action that installs SHA256-verified `kubeconform`, `kube-score`, and `trivy` binaries (cached), renders each Helm chart with default and `ci/*-values.yaml` profiles, validates schemas and best practices (`kubeconform` + `kube-score`), optionally checks combined multi-chart renders, and scans rendered manifests with `trivy config`.

## Inputs

| Input | Required | Default | Description |
| :--- | :--- | :--- | :--- |
| `charts-dir` | No | `charts` | Base directory searched for charts when `charts` is empty. |
| `charts` | No | `""` | Explicit space- or newline-separated chart directory list. |
| `helm-version` | No | `v3.17.3` | Pinned Helm CLI version. |
| `k8s-version` | No | `1.36.4` | Target Kubernetes version for `kubeconform`. |
| `k8s-minor` | No | `v1.36` | Target Kubernetes minor version for `kube-score`. |
| `skip-crds` | No | `HelmChart,HelmChartConfig` | Comma-separated CRD kinds skipped by `kubeconform`. |
| `chart-namespaces` | No | `""` | Space- or newline-separated `chart=namespace` overrides. |
| `chart-kube-score-ignores` | No | `""` | Space- or newline-separated `chart=rule1,rule2` overrides. |
| `default-kube-score-ignores` | No | `pod-networkpolicy` | Default `--ignore-test` rules for standalone renders. |
| `combined-kube-score` | No | `""` | Newline-separated `release chart_dir values_file` lines for combined `kube-score`. |
| `trivy-config` | No | `trivy.yaml` | Trivy config path (applied if present). |
| `trivy-ignorefile` | No | `.trivyignore.yaml` | Trivy ignorefile path (applied if present). |
| `skip-kubeconform` | No | `'false'` | Skip `kubeconform` validation (`'true'`/`'false'`). |
| `skip-trivy` | No | `'false'` | Skip `trivy config` scan (`'true'`/`'false'`). |
| `cache` | No | `'true'` | Cache audit binaries and Trivy DB (`'true'`/`'false'`). |

> **Note:** Audit binary downloads target `linux/amd64` runners (`ubuntu-latest`).

## Usage

```yaml
- uses: actions/checkout@v7
- uses: bumuellp/lights-camera-bum-action/helm-chart-audit@v1
  with:
    chart-namespaces: |
      bum-app=apps
      observability-lite=monitoring
```
