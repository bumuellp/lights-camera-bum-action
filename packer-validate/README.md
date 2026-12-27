# `packer-validate`

Composite GitHub Action to set up Packer, install the plugins of a template (`packer init`) and run the full `packer validate`.

It finds misspelled variables, missing values and wrong plugin settings. The `packer-lint` hook of [`cabumtain-hook`](https://github.com/bumuellp/cabumtain-hook) complements it: that hook needs no plugins or values, so it runs before each commit, but it only checks format and syntax.

## Inputs

| Input | Required | Default | Description |
| :--- | :--- | :--- | :--- |
| `working-directory` | No | `.` | Folder to run Packer in. Use the same one as for the build, because paths in templates can depend on it. |
| `template` | No | `.` | Template folder or file, relative to `working-directory`. |
| `var-file` | No | `""` | File with variable values (`.pkrvars.hcl` or `.pkrvars.json`), absolute or relative to `working-directory`. |
| `packer-version` | No | `v1.16.3` | Version of Packer to install. |

## Usage

Packer reads environment variables of the job or step, such as `PKR_VAR_<name>`. Use placeholders for credentials, so that pull requests need no secrets. For example, the Hetzner plugin only checks that a token has 64 characters:

```yaml
- uses: actions/checkout@v7
- uses: bumuellp/lights-camera-bum-action/packer-validate@v1
  env:
    HCLOUD_TOKEN: xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
  with:
    working-directory: images/minecraft
```
