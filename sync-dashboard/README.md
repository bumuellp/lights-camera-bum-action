# Template Sync Dashboard (`sync-dashboard`)

One issue listing every repository that syncs from your templates, like Renovate's Dependency Dashboard. It shows what needs review, what's failing, open safe updates and old-style sync PRs, with a "sync now" checkbox per repository. It can also start the sync in every child (`mode: dispatch`), which [`template-release.yml`](../.github/workflows/template-release.yml) uses after a release.

Repositories are discovered automatically: every repository of `owner` whose `.github/workflows/template-sync.yml` names one of the `templates`.

---

## 🔒 Privacy

An issue is exactly as readable as its repository. **Put the dashboard in a private repository.** In a public repository, private repositories are left out automatically. `dispatch` never prints private repository names, because logs of a public repository are public.

Only `allowed-actor`'s checkbox ticks start syncs (default: the repository owner; set it for organization-owned dashboard repositories). Ticks for repositories the dashboard does not list are ignored.

A repository counts as up to date when it records the latest template release, or when its last sync run succeeded after that release (pin-only releases open no PR).

A box ticked while a render is running can be overwritten by that render; tick it again. A failed GitHub API call fails the run instead of creating a second dashboard issue.

---

## 🛠 Usage

`.github/workflows/sync-dashboard.yml` in a **private** repository:

```yaml
name: Template Sync Dashboard
'on':
  schedule:
    - cron: '0 5 * * 1' # weekly, after the Monday syncs; tick "Refresh" for more
  issues:
    types: [edited]
  workflow_dispatch:
permissions: {} # all API calls use the PAT
concurrency:
  group: sync-dashboard
  cancel-in-progress: false
jobs:
  dashboard:
    if: github.event_name != 'issues' || contains(github.event.issue.labels.*.name, 'template-sync-dashboard')
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - uses: bumuellp/lights-camera-bum-action/sync-dashboard@<sha> # v1
        with:
          token: ${{ secrets.PAT_TEMPLATE_SYNC }}
          mode: ${{ github.event_name == 'issues' && 'checkbox' || 'render' }}
          templates: my-org/my-template,my-org/other-template
```

Add `if: github.event_name != 'issues' || contains(github.event.issue.body, '- [x]')` to the job: each render edits the issue too, and without it every render starts a run that has nothing to do.

The token needs read access to the repositories (contents, pull requests, actions, and **variables** for the auto-merge column), issues write access in the dashboard repository, and actions write access in the synced repositories.

**GitHub App**: create the token in a step before this one and pass it as `token`:

```yaml
      - id: app
        uses: actions/create-github-app-token@<sha> # v3
        with:
          client-id: ${{ vars.TEMPLATE_SYNC_APP_CLIENT_ID }}
          private-key: ${{ secrets.TEMPLATE_SYNC_APP_PRIVATE_KEY }}
          owner: ${{ github.repository_owner }} # all repositories the app is installed on
```

Leave out the `permission-*` inputs: `create-github-app-token` cannot request the variables permission, and without any the token gets exactly what the app was granted. Install the app on every synced repository and on the dashboard repository.

For `mode: dispatch` in public template repositories (the fan-out in `template-release.yml`), prefer a separate token with only actions write and metadata read on the child repositories, rather than the sync PAT. Failed dispatches (e.g. a sync workflow GitHub disabled after 60 days) only warn, and private repositories are never named in the log.

---

## 📋 Inputs

| Input | Required | Default | Description |
| :--- | :---: | :---: | :--- |
| **`token`** | Yes | | PAT or GitHub App token (see above). |
| **`templates`** | Yes | | Comma-separated template repositories (`owner/name`). |
| **`mode`** | No | `render` | `render`, `checkbox` (handle ticked boxes, then render) or `dispatch` (start every sync). |
| **`owner`** | No | repository owner | Account whose repositories are listed. |
| **`allowed-actor`** | No | repository owner | Only this user's ticks start syncs. |

Local preview, read-only: `python3 sync-dashboard/dashboard.py render --owner <you> --templates <owner/name> --dashboard-repo "" --dry-run`

Tests: `tests/test_sync_dashboard.py` (pytest).
