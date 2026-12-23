# Template Sync (`template-sync`)

Renovate-style sync for repositories created from a template repository: one self-updating PR per template release. Local changes and Renovate-owned version pins are kept, and only safe updates auto-merge.

Usually called through the reusable workflow [`template-sync.yml`](../.github/workflows/template-sync.yml). Template repositories pair it with [`template-release.yml`](../.github/workflows/template-release.yml), which tags releases and starts the sync in every child right away.

---

## 🚀 How it works

- **Only released versions**: syncs the latest `vX.Y.Z` tag of the template, not every commit to `main`. Without tags it falls back to the default branch and labels the PR `sync:needs-review`.
- **3-way update**: `.templatesync-version` in the child records the last synced template commit. Only the template's changes since then are applied (`git merge-file` per file), so local edits survive and only real overlaps conflict. A plain "copy the template over" sync, such as `-X theirs`, silently overwrites them.
- **Renovate owns pins**: before comparing, template pins are replaced with the pins the child already has (`uses: …@sha # vX`, `image:`, `FROM`, `# renovate:` values, pre-commit `rev:`; see [`pins.py`](pins.py)). A template release that only moves pins produces no PR.
- **One PR, updated in place** on the `template-sync` branch, pushed with `--force-with-lease`. While that PR is open and has someone else's commits (e.g. resolved conflicts), the sync leaves the branch alone. GitHub's "Update branch" merge commit doesn't count, so clicking it doesn't freeze the PR.
- **Signed commits**: GitHub creates the sync commit through its API (GraphQL `createCommitOnBranch`), so it is signed ("Verified") and repositories that require signed commits can merge it. It is authored by the token's account (your user for a PAT, the app for a GitHub App); the sync recognizes its own commits by their `Template-sync:` trailer. An open PR's branch is never reset to the base commit (GitHub would mark the PR merged): the commit is made on a short-lived `template-sync-signing-<hex>` branch and then pushed with the lease, which keeps the signature. The API only writes file contents: a sync that adds an executable file, changes a file mode, writes a symlink or has a non-UTF-8 file name pushes the local, unsigned commit instead, with a warning. So does a commit GitHub created differently from the local one. A sync commit from a version before signed commits (no trailer) is replaced by a signed one on the next run. Other API errors (e.g. a missing permission or a file too large for the API) fail the run instead, so they show up rather than leaving a PR that can't merge.
  Creating the sync branch (at the base commit, then the commit on it) and the short-lived branch are pushes: workflows that run `on: push` without a branch filter start for them. Exclude `template-sync-signing-*` there, or filter on the branches you need.
- **Mode changes** the template makes (`chmod +x`) are applied; files that aren't UTF-8 are synced byte for byte without pin rewriting, and line endings (CRLF) are kept.
- **Not applied** (listed in the PR as "change these by hand", always `sync:needs-review`): symlinks and submodules, binary files changed on both sides, and paths that are (or sit below) a symlink, or where the child has a file instead of a folder or the other way round. Merging records the new template version, so make these changes in the PR before merging.
- **Close to skip**: closing a sync PR without merging skips that template version; the next release opens a new PR. PRs the sync closes itself (labelled `sync:superseded`) don't count.
- **Only this repository's PRs**: a PR from a fork's branch with the same name is never edited, labelled or auto-merged.
- **Classified**:
  - `sync:auto`: every changed file was untouched in the child, nothing conflicts, and it removes at most `max-deleted-lines` lines. It auto-merges once CI is green.
  - `sync:needs-review`: everything else. The PR body says why: conflicts (markers committed), files to change by hand, files the template deleted but the child changed (kept), clean merges with local changes, large removals, or a guessed starting version.
- **First run**: without `.templatesync-version`, the sync guesses the closest template commit and always labels the PR `sync:needs-review`. One exception: if nothing but `.templatesync-version` would change and the guess matches closely (≤ 10 differing lines), the PR only adds that file and counts as safe.

**Ignore files**: `.templatesyncignore` lines are git pathspecs relative to the repository root, not `.gitignore` globs (a leading `/` is accepted and ignored). Lines starting with `#` are comments; a `#` later in a line is part of the pattern. An invalid line fails the sync with a message naming it. For example, `README.md` matches only the root file, `docs/` matches a whole folder, and `*.md` matches Markdown files at any depth. The template's list always applies. The child adds its own lines to ignore more, or `!<line>` to receive a file the template ignores (it must repeat the template's line exactly).

---

## 🛠 Usage

In the template repository, add a `.github/workflows/template-sync.yml`. It is synced to every child:

```yaml
name: Template Sync
'on':
  schedule:
    - cron: '0 3 * * 1' # same slot as Renovate
  workflow_dispatch:
permissions:
  contents: read
jobs:
  sync:
    uses: bumuellp/lights-camera-bum-action/.github/workflows/template-sync.yml@<sha> # v1
    with:
      source-repo: my-org/my-template
      automerge: ${{ vars.TEMPLATE_SYNC_AUTOMERGE || 'true' }}
      app-client-id: ${{ vars.TEMPLATE_SYNC_APP_CLIENT_ID }} # empty: use the PAT
    secrets:
      token: ${{ secrets.PAT_TEMPLATE_SYNC }}
      app-private-key: ${{ secrets.TEMPLATE_SYNC_APP_PRIVATE_KEY }}
```

Each child needs a `PAT_TEMPLATE_SYNC` secret: a fine-grained PAT or GitHub App token with contents, pull requests and **workflows** write access. The token only reaches the sync's own `git` calls (through `GIT_CONFIG_*` environment variables, nothing written to `.git/config`), and it replaces any credentials `actions/checkout` persisted. `GITHUB_TOKEN` cannot change workflow files, and PRs it opens don't trigger CI. Turn on **Allow auto-merge** and require a CI check so safe PRs wait for CI. To opt out of auto-merge, set the repository variable `TEMPLATE_SYNC_AUTOMERGE=false` (only `true` and `false` are accepted; anything else fails the sync).

**GitHub App instead of a PAT**: set the repository variable `TEMPLATE_SYNC_APP_CLIENT_ID` and the secret `TEMPLATE_SYNC_APP_PRIVATE_KEY`; the PAT secret is then not needed. Each run creates a one-hour token (`actions/create-github-app-token`) limited to this repository and to contents, pull requests and workflows write, so the app needs at least those permissions and must be installed on the repository. Sync PRs are then opened by `<app>[bot]`: you can approve them yourself, and they still start CI. Without the variable the PAT is used, so repositories created from your template keep working with their own PAT.

`template-release.yml` takes the same two values for its fan-out. Its token is created for all repositories the app is installed on, with only actions write and contents read.

**Resolve conflicts**: `gh pr checkout <n>`, fix the `<<<<<<<` markers and make the "change by hand" edits, commit, push, merge.

**Preview locally**: needs a clean working tree; run it anywhere inside the repository. It builds on your local base branch, pushes nothing, and leaves the result on a local `template-sync` branch.

```bash
DRY_RUN=true SOURCE_REPO=my-org/my-template BASE_BRANCH=main python3 /path/to/lights-camera-bum-action/template-sync/sync.py
git diff main template-sync   # inspect, test, then: git switch main && git branch -D template-sync
```

For tests and previews only: `TEMPLATE_URL` (a local template path instead of GitHub) and `RESULT_FILE` (a summary of what happened to each file).

---

## 📋 Inputs

| Input | Required | Default | Description |
| :--- | :---: | :---: | :--- |
| **`token`** | Yes | | Token that can push workflow files and open PRs. |
| **`source-repo`** | Yes | | Template repository (`owner/name`). |
| **`source-ref`** | No | `''` | Template tag or branch. Empty: latest semver tag. |
| **`base-branch`** | No | default branch | Branch the PR targets. |
| **`pr-branch`** | No | `template-sync` | Fixed PR branch. |
| **`automerge`** | No | `'true'` | Auto-merge `sync:auto` PRs (squash). |
| **`automerge-on-merged`** | No | `'false'` | Treat clean merges with local changes as safe too. |
| **`max-deleted-lines`** | No | `'50'` | More removed lines need review. |
| **`assignees`** | No | `''` | PR assignees. |
| **`dry-run`** | No | `'false'` | Compute and print the PR without pushing. |
| **`signed-commits`** | No | `'true'` | Create the sync commit through the GitHub API, signed by GitHub. `'false'` pushes the local commit. |
| **`git-user-name`** / **`git-user-email`** | No | `github-actions[bot]` | Author of the local commit, pushed when signing is off or not possible. Commits by anyone else on the PR branch stop updates while its PR is open. |

## 📤 Outputs

| Output | Description |
| :--- | :--- |
| **`status`** | `up-to-date`, `no-changes`, `opened`, `updated`, `skipped-human-edits`, `skipped-closed` or `dry-run`. |
| **`classification`** | `auto`, `needs-review` or `none`. |
| **`pr-number`** | Number of the sync PR, if any. |
| **`template-ref`** | Template version synced to. |

## 🗂 Code

| File | Responsibility |
| :--- | :--- |
| [`sync.py`](sync.py) | Entry point and the 3-way update with git |
| [`report.py`](report.py) | What changed, `classify`, the PR body and its metadata comment (pure) |
| [`github.py`](github.py) | The sync PR through `gh`: find, open, update, close, auto-merge |
| [`pins.py`](pins.py) | Finds and rewrites Renovate-owned pins |
| [`config.py`](config.py) | Settings from the environment, validated |
| [`commands.py`](commands.py) | Running git and gh, log annotations |
| [`ignore.py`](ignore.py) | `.templatesyncignore` rules, shared with `release_check.py` |
| [`release_check.py`](release_check.py) | Code of the [`template-release-check`](../template-release-check/) action |

## 🧪 Tests

pytest, in pre-commit (`python-tests`) and CI:

- `tests/test_template_sync_units.py`: `classify`, the PR body, the metadata contract with `sync-dashboard`, config validation, ignore rules.
- `tests/test_template_sync_pins.py`: pin normalization, including CRLF, non-UTF-8 files and registry ports.
- `tests/test_template_sync.py`: the 3-way update against throwaway local git repos: modes, odd file names, line endings, symlinks, ignore files, subdirectories, GitHub Actions output and annotations.
- `tests/test_template_sync_github.py`: pushing and the PR, with a bare repository as origin and a fake `gh` that also emulates the refs API and `createCommitOnBranch`: forks, skip rules, rejected pushes, signed commits and their fallbacks.

Shared fixtures: `tests/template_sync_support.py`.
