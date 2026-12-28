# lights-camera-bum-action

Reusable, production-grade GitHub Actions suite for CI/CD pipelines, container packaging, automated SemVer bumping, package retention, and secure deployments across homelab and application repositories.

---

## 🎬 Action Catalog

| Action | Description | Documentation |
| :--- | :--- | :--- |
| **[`pre-commit`](pre-commit/)** | Run containerized pre-commit linters and tests via `ghcr.io/bumuellp/lint-tools`. | [Read Docs](pre-commit/README.md) |
| **[`setup-node`](setup-node/)** | Standardized Node.js setup with npm caching, Playwright, and lint/typecheck/build/test gates. | [Read Docs](setup-node/README.md) |
| **[`build-ghcr-image`](build-ghcr-image/)** | Buildx container image builder with GHA caching and dynamic SemVer tag expansion. | [Read Docs](build-ghcr-image/README.md) |
| **[`bump-version`](bump-version/)** | Automated SemVer release calculator based on Conventional Commits. | [Read Docs](bump-version/README.md) |
| **[`cleanup-ghcr-packages`](cleanup-ghcr-packages/)** | Automated GHCR image retention policy preserving releases and pruning stale SHAs. | [Read Docs](cleanup-ghcr-packages/README.md) |
| **[`plan-image-builds`](plan-image-builds/)** | Smart build matrix planner with git path diffs and workflow dispatch support. | [Read Docs](plan-image-builds/README.md) |
| **[`detect-changes`](detect-changes/)** | Tells whether a pull request changes matching files, so that a required check can be skipped when it isn't needed. | [Read Docs](detect-changes/README.md) |
| **[`free-disk-space`](free-disk-space/)** | Frees 20GB+ disk space on Ubuntu runners by safely removing unused SDKs. | [Read Docs](free-disk-space/README.md) |
| **[`cleanup-docker`](cleanup-docker/)** | Post-test teardown displaying compose logs on failure and stopping containers. | [Read Docs](cleanup-docker/README.md) |
| **[`run-authorized-ssh-script`](run-authorized-ssh-script/)** | Execute deployment scripts on remote hosts over SSH with piped environment payloads. | [Read Docs](run-authorized-ssh-script/README.md) |
| **[`sync-rsync-path`](sync-rsync-path/)** | Synchronize local files and artifacts to remote hosts over SSH using `rsync`. | [Read Docs](sync-rsync-path/README.md) |
| **[`sync-dns-record`](sync-dns-record/)** | Provider-agnostic DNS manager for deSEC.io and IONOS Domain APIs. | [Read Docs](sync-dns-record/README.md) |
| **[`decrypt-sops`](decrypt-sops/)** | Decrypt SOPS-encrypted secrets using an Age secret key with automatic binary resolution. | [Read Docs](decrypt-sops/README.md) |
| **[`setup-tofu-backend`](setup-tofu-backend/)** | Initialize OpenTofu with an S3-compatible remote state backend and masked credentials. | [Read Docs](setup-tofu-backend/README.md) |
| **[`tofu-module-test`](tofu-module-test/)** | Set up OpenTofu, cache providers, and run `tofu validate` + `tofu test` across modules. | [Read Docs](tofu-module-test/README.md) |
| **[`packer-validate`](packer-validate/)** | Set up Packer, install the plugins of a template, and run the full `packer validate`. | [Read Docs](packer-validate/README.md) |
| **[`ansible-test`](ansible-test/)** | Cached `ansible-core` venv, collection build/install, `--syntax-check` across discovered playbooks, and optional runs in a container. | [Read Docs](ansible-test/README.md) |
| **[`helm-chart-test`](helm-chart-test/)** | Set up Helm + verified `helm-unittest`, run strict `helm lint`, unit tests, and optional `ct lint`. | [Read Docs](helm-chart-test/README.md) |
| **[`helm-chart-audit`](helm-chart-audit/)** | Render Helm charts and audit manifests with `kubeconform`, `kube-score`, and `trivy config`. | [Read Docs](helm-chart-audit/README.md) |
| **[`release-helm-charts`](release-helm-charts/)** | Package and idempotently push non-library Helm charts to an OCI registry (GHCR). | [Read Docs](release-helm-charts/README.md) |
| **[`setup-hcloud`](setup-hcloud/)** | Download, cache, and add the official `hcloud` CLI binary to PATH. | [Read Docs](setup-hcloud/README.md) |
| **[`setup-bats`](setup-bats/)** | Download, cache, and add the `bats-core` Bash testing framework CLI to PATH. | [Read Docs](setup-bats/README.md) |
| **[`rotate-hcloud-snapshots`](rotate-hcloud-snapshots/)** | Prune older Hetzner Cloud snapshots matching a label selector to maintain target retention. | [Read Docs](rotate-hcloud-snapshots/README.md) |
| **[`resolve-hcloud-placement`](resolve-hcloud-placement/)** | Evaluate and resolve optimal available server types and datacenters using waterfall priority. | [Read Docs](resolve-hcloud-placement/README.md) |
| **[`template-sync`](template-sync/)** | Renovate-style template sync: 3-way update from the latest template release, keeps local changes and Renovate pins, one self-updating PR, auto-merges only safe updates. | [Read Docs](template-sync/README.md) |
| **[`template-release-check`](template-release-check/)** | Decides whether a template repository needs a release: only commits that change files its children receive count (no Renovate, `docs:` or ignored files). | [Read Docs](template-release-check/README.md) |
| **[`sync-dashboard`](sync-dashboard/)** | One issue listing every repository's template sync status with "sync now" checkboxes; starts all syncs after a template release. | [Read Docs](sync-dashboard/README.md) |


---

## 🚀 Quick Usage Examples

### 1. Continuous Integration & Pre-Commit (`pre-commit`)
```yaml
jobs:
  ci:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - name: Run Linters & Tests
        uses: bumuellp/lights-camera-bum-action/pre-commit@v1
```

### 2. Automatic SemVer Calculation (`bump-version`)
```yaml
jobs:
  version:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
      - id: bump
        uses: bumuellp/lights-camera-bum-action/bump-version@v1
      - run: echo "Next Version: ${{ steps.bump.outputs.next-version }}"
```

### 3. Building & Pushing to GHCR (`build-ghcr-image`)
```yaml
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: bumuellp/lights-camera-bum-action/build-ghcr-image@v1
        with:
          context: ./images/my-service
          dockerfile: ./images/my-service/Dockerfile
          image-name: my-service
          repository-owner: ${{ github.repository_owner }}
          sha: ${{ github.sha }}
          username: ${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}
          extra-tags: ${{ steps.bump.outputs.next-version }}
```

---

## 🔁 Reusable Workflows

Call these with `jobs.<id>.uses: bumuellp/lights-camera-bum-action/.github/workflows/<file>@<sha>`.

| Workflow | Description |
| :--- | :--- |
| **`ci.yml`** | Runs `pre-commit` quality gates via the `pre-commit` action. |
| **`node-ci.yml`** | Installs npm dependencies and runs the `typecheck`, `test` and `build` scripts (optionally `lint` and Playwright) via the `setup-node` action. Complements the `ts-typecheck` / `js-tests` hooks of [`cabumtain-hook`](https://github.com/bumuellp/cabumtain-hook), which skip in CI. |
| **`deploy-pages.yml`** | Builds a static site and deploys it to GitHub Pages. The build step receives `BASE_PATH` (e.g. `/my-repo`, empty for user pages or custom domains), `SITE_URL` and `SITE_ORIGIN` from `actions/configure-pages`. |
| **`template-sync.yml`** | Weekly / on-demand template sync for repositories created from a template, via the `template-sync` action. |
| **`template-release.yml`** | For template repositories: tags a SemVer release from Conventional Commits (`bump-version`) when children would receive something (`template-release-check`), then starts the sync in every child (`sync-dashboard`). |
| **`deploy-images.yml`**, **`helm-ci.yml`**, **`release-helm-charts.yml`**, **`tofu-test.yml`**, **`ansible-test.yml`** | Container image, Helm, OpenTofu and Ansible pipelines. |

### Node.js CI and GitHub Pages for an Astro or Vite site

```yaml
jobs:
  node-ci:
    uses: bumuellp/lights-camera-bum-action/.github/workflows/node-ci.yml@<sha> # v1
    with:
      node-version-file: .node-version
      install-playwright: true   # when the test script runs Playwright

  deploy:
    needs: node-ci
    if: github.ref == 'refs/heads/main'
    permissions:
      contents: read
      pages: write
      id-token: write
    uses: bumuellp/lights-camera-bum-action/.github/workflows/deploy-pages.yml@<sha> # v1
```

Read the base path in the site config instead of hard-coding the repository name:

```js
// astro.config.mjs
export default defineConfig({
  site: process.env.SITE_ORIGIN,
  base: process.env.BASE_PATH || "/",
});
```

---

## 🧪 Testing Pyramid & Quality Assurance

This repository employs a 3-tier testing architecture:
1. **Static Analysis & Schema Validation**:
   - `pre-commit` enforces `yamllint`, `shellcheck`, and `check-jsonschema` (verifying action and workflow manifests against official GitHub Action schemas).
2. **Unit & Behavioral Testing**:
   - Unit tests in `tests/` executed via `pytest`, testing Python helpers, bash execution scripts, exit code propagation, whitespace handling, and error conditions.
3. **Integration Testing (`act`)**:
   - `.github/workflows/integration-tests.yml` exercises every composite action with positive and negative test cases.
   - Runnable in CI on PRs, or locally via `act -W .github/workflows/integration-tests.yml`.
