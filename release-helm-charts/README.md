# `release-helm-charts`

Composite GitHub Action that logs into an OCI registry (defaulting to `ghcr.io`), packages non-library Helm charts, skips versions already published at `<registry>/<name>:<version>`, pushes new chart packages, and logs out on exit.

## Inputs

| Input | Required | Default | Description |
| :--- | :--- | :--- | :--- |
| `charts-dir` | No | `charts` | Directory searched for charts when `charts` is empty. |
| `charts` | No | `""` | Explicit space- or newline-separated chart directory list. |
| `helm-version` | No | `v3.17.3` | Pinned Helm CLI version. |
| `registry` | No | `""` | Explicit OCI base URL (defaults to `oci://<registry-host>/<owner>/charts`). |
| `registry-host` | No | `ghcr.io` | OCI registry hostname used for login/logout. |
| `registry-user` | No | `${{ github.actor }}` | Registry username. |
| `registry-token` | Yes | — | Registry token with package write permissions. |
| `repository-owner` | No | `${{ github.repository_owner }}` | Lowercased owner used in default OCI URL. |

## Usage

```yaml
- uses: actions/checkout@v7
- uses: bumuellp/lights-camera-bum-action/release-helm-charts@v1
  with:
    registry-token: ${{ secrets.GITHUB_TOKEN }}
```

Or via the reusable workflow [`release-helm-charts.yml`](../.github/workflows/release-helm-charts.yml) (caller jobs must grant `contents: read` and `packages: write`):

```yaml
jobs:
  release-charts:
    permissions:
      contents: read
      packages: write
    uses: bumuellp/lights-camera-bum-action/.github/workflows/release-helm-charts.yml@v1
```
