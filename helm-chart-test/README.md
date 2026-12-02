# `helm-chart-test`

Composite GitHub Action that sets up Helm, installs a SHA256-verified `helm-unittest` plugin (cached), runs `helm lint --strict` on library and application charts (including `ci/*-values.yaml` profiles), executes `helm unittest` suites, and runs `ct lint` on pull requests.

## Inputs

| Input | Required | Default | Description |
| :--- | :--- | :--- | :--- |
| `charts-dir` | No | `charts` | Directory searched for `*/Chart.yaml` when `charts` is empty. |
| `charts` | No | `""` | Explicit space- or newline-separated chart directory list. |
| `helm-version` | No | `v3.17.3` | Pinned Helm CLI version. |
| `helm-unittest-version` | No | `v0.7.2` | Pinned `helm-unittest` plugin tag. |
| `helm-unittest-sha256` | No | `""` | SHA256 checksum (required when overriding `helm-unittest-version`). |
| `ct-config` | No | `ct.yaml` | `chart-testing` configuration file used on PRs. |
| `run-ct` | No | `'true'` | Run `ct lint` on `pull_request` events (`'true'`/`'false'`). |
| `cache` | No | `'true'` | Cache `~/.local/share/helm/plugins` (`'true'`/`'false'`). |

## Usage

```yaml
- uses: actions/checkout@v7
  with:
    fetch-depth: 0
- uses: bumuellp/lights-camera-bum-action/helm-chart-test@v1
```

Or via the reusable workflow [`helm-ci.yml`](../.github/workflows/helm-ci.yml) (ensure caller job grants `permissions: contents: read`):

```yaml
jobs:
  helm-ci:
    permissions:
      contents: read
    uses: bumuellp/lights-camera-bum-action/.github/workflows/helm-ci.yml@v1
```
