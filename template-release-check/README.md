# Template Release Check (`template-release-check`)

Decides whether a template repository needs a release. Used by [`template-release.yml`](../.github/workflows/template-release.yml) after [`bump-version`](../bump-version/), so templates don't cut a release, and start a sync in every child, for changes children would never receive.

A commit since the last release counts if it changes a path that isn't listed in `.templatesyncignore`. These commits never count:

- merge commits
- Renovate commits: children keep their own pins, so template pin bumps reach nobody
- `docs:` commits

Two cases where children still receive something without a release of its own; it arrives with the next release:

- the non-pin parts of Renovate commits, e.g. lock files or `renovate.json`
- files a child re-includes with a `!<line>` in its own `.templatesyncignore`

## 🛠 Usage

```yaml
- uses: actions/checkout@<sha> # v6
  with:
    fetch-depth: 0 # tags and history are needed
- id: bump
  uses: bumuellp/lights-camera-bum-action/bump-version@<sha> # v1
- id: check
  uses: bumuellp/lights-camera-bum-action/template-release-check@<sha> # v1
  with:
    previous-version: ${{ steps.bump.outputs.previous-version }}
- if: steps.check.outputs.release == 'true'
  env:
    GH_TOKEN: ${{ github.token }}
    NEXT_VERSION: ${{ steps.bump.outputs.next-version }}
  run: gh release create "${NEXT_VERSION}" --generate-notes
```

An empty `previous-version` means the first release and always releases. A shallow checkout fails the step (its missing tags would look like "no release yet"), and so does a `previous-version` that isn't in the checkout, e.g. a typo.

## 📋 Inputs

| Input | Required | Default | Description |
| :--- | :---: | :---: | :--- |
| **`previous-version`** | No | `''` | Last release tag. Empty: first release, always `true`. |

## 📤 Outputs

| Output | Description |
| :--- | :--- |
| **`release`** | `'true'` or `'false'`. |

The code is [`template-sync/release_check.py`](../template-sync/release_check.py): it shares the ignore-file rules with the sync. Tests: `tests/test_template_release_check.py`.
