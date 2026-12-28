# `ansible-test`

Composite GitHub Action that installs a pinned `ansible-core` into a cached virtualenv, builds and installs the local collection (when `galaxy.yml` exists) plus any Galaxy dependencies (`requirements.yml`), optionally runs `yamllint` + `ansible-lint`, and runs `ansible-playbook --syntax-check` on every playbook matching the configured globs. Both the Python virtualenv and installed Galaxy collections are cached via `actions/cache`. When Ansible Galaxy is unavailable, the cached collections are used as long as their versions still match.

## Inputs

| Input | Required | Default | Description |
| :--- | :--- | :--- | :--- |
| `playbooks-glob` | No | `playbooks/*.yml tests/*playbook*.yml` | Space-separated glob pattern(s) of playbooks to syntax-check. |
| `inventory` | No | `tests/inventory.ini` | Inventory file for `ansible-playbook` (empty to omit `-i`). |
| `galaxy-file` | No | `galaxy.yml` | If the file exists, build and install the collection (empty to skip). |
| `requirements-file` | No | `requirements.yml` | If the file exists, install its collections (empty to skip). |
| `ansible-core-version` | No | from `requirements.txt` | `ansible-core` version. |
| `ansible-lint-version` | No | from `requirements.txt` | `ansible-lint` version (when `run-lint` is `'true'`). |
| `yamllint-version` | No | from `requirements.txt` | `yamllint` version (when `run-lint` is `'true'`). |
| `run-lint` | No | `'false'` | Also run `yamllint` and `ansible-lint`. |
| `container-playbooks-glob` | No | `""` | Space-separated glob pattern(s) of playbooks to run twice in a container (empty to skip). |
| `container-image` | No | `debian:13` | Debian or Ubuntu image for these containers. |
| `cache` | No | `'true'` | Cache the virtualenv and `~/.ansible/collections`. |

The default tool versions are pinned in [`requirements.txt`](requirements.txt), which Renovate updates.

## Usage

```yaml
- uses: actions/checkout@v7
- uses: bumuellp/lights-camera-bum-action/ansible-test@v1
  with:
    playbooks-glob: "playbooks/*.yml tests/smoke-playbook.yml"
```

Or via the reusable workflow:

```yaml
jobs:
  ansible:
    uses: bumuellp/lights-camera-bum-action/.github/workflows/ansible-test.yml@v1
```

## Running playbooks in a container

The syntax check doesn't notice a task that fails on a real system. For this, set `container-playbooks-glob`: every matching playbook gets a new container with systemd and runs twice. The second run must not change anything, so that a role which always reports changes is found, too.

The playbook needs `hosts: all` and brings its own variables, because the inventory only contains the container:

```yaml
- uses: bumuellp/lights-camera-bum-action/ansible-test@v1
  with:
    container-playbooks-glob: tests/run-*.yml
```

The runner needs Docker, and `ansible-core` 2.17 or newer. The containers are privileged, so only run playbooks you trust. Roles that recognize a container and skip a part, such as a firewall, may need a variable that switches it on.
