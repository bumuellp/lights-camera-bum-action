# Detect Changes (`detect-changes`)

Tells whether a pull request changes files that match the given paths. Use it to make an expensive check **required** and still skip it when it isn't needed.

A workflow with a `paths` filter can't be required: without matching changes it never starts, and the pull request waits for it forever. Start the workflow on every pull request instead, skip the job, and require a last job that reports the result.

## Usage

```yaml
on:
  pull_request:

jobs:
  changes:
    runs-on: ubuntu-latest
    outputs:
      changed: ${{ steps.detect.outputs.changed }}
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 2
      - id: detect
        uses: bumuellp/lights-camera-bum-action/detect-changes@v1
        with:
          paths: |
            charts/**
            !charts/**/README.md

  checks:
    needs: changes
    if: needs.changes.outputs.changed == 'true'
    # ... the expensive job or reusable workflow

  # Require this one: passes if the checks passed or were not needed
  result:
    name: Chart Checks
    needs: [changes, checks]
    if: always()
    runs-on: ubuntu-latest
    steps:
      - env:
          RESULTS: ${{ join(needs.*.result, ' ') }}
        run: |
          echo "Results: $RESULTS"
          [[ "$RESULTS" =~ ^success\ (success|skipped)$ ]]
```

## Inputs

| Input | Description | Required | Default |
| :--- | :--- | :---: | :--- |
| `paths` | Newline-separated patterns in the syntax of a workflow's `paths` filter: `*` (within a folder), `**` (across folders) and `!` for exclusions. The last matching pattern wins. The wildcards `?`, `+` and `[]` are not supported and fail the step. | Yes | |

## Outputs

| Output | Description | Example |
| :--- | :--- | :--- |
| `changed` | `'true'` if a changed, added, deleted or moved file matches. Always `'true'` for events other than `pull_request`, so pushes and releases are never skipped. | `'true'` |

The checkout needs `fetch-depth: 2` and the default `ref` (the merge commit of the pull request). Otherwise the step fails instead of skipping checks by mistake.
