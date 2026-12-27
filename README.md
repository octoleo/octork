# Octork

Run a GitHub Actions workflow by a short local name. Each task remembers the
repository, workflow file, branch or tag, inputs and a reusable token alias.
Octork runs once and exits. Schedule the same command with
[OctoSerat](https://github.com/octoleo/octoserat) or another scheduler.

## Install on Ubuntu

On Ubuntu **24.04 LTS (Noble)** or **26.04 LTS (Resolute)**, follow the
[OctoLeo APT setup guide](https://get.vastdevelopmentmethod.com/assets/install.html?owner=octoleo)
once per machine. Use your installed suite and verify the signing key against
the [reviewed fingerprint](.github/vdm-apt-fingerprint). Existing OctoLeo
users can reuse their feed.

Even for a package marked `all`, use the native architecture shown by
`dpkg --print-architecture`. On amd64, check the OctoLeo entry in
`/etc/apt/sources.list.d/` to avoid requests for the `i386` index.
Keep the existing suite and keyring and use only one source.

- In the website’s `.sources` block, add `Architectures: amd64` above `Signed-By:` if missing.
- In `gitea.list`, put `arch=amd64` before `signed-by=` inside the brackets on the OctoLeo line.

```bash
sudo apt update
sudo apt install octork
octork --version
```

The package supplies the Python application, Bash completion, manual and
two systemd user service templates. Installation leaves scheduling off.
Run the following commands as the user who will own the tasks.

## Configure a task

```bash
octork
```

1. Choose **Create a task** and give it a short name, for example `serat-tests`.
2. Add a named GitHub token or reuse one. The token prompt hides your input.
3. Enter the owner and repository. Press Return to accept the default branch
   or enter a branch or tag.
4. Select a workflow from the GitHub list. Octork checks that the workflow
   is active and declares `workflow_dispatch` on the default and selected refs.
5. Supply the requested inputs and confirm the task. Both the wizard and
   `octork add` print manual commands and an example daily 03:00 trigger
   for the Octork dry-run service.

Use `:q` to cancel. When editing inputs, Return keeps a saved override,
`:clear` restores the workflow default and `:empty` enters an empty string.
The wizard handles string, boolean, number, choice and environment inputs.
GitHub checks environment availability and any deployment approvals.

### Try a read-only run

This example targets OctoSerat's test workflow on GitHub. For the wizard's
equivalent configuration use the owner `octoleo`, repository `octoserat`
and file `tests.yml`. Skip the first two commands if the task already exists.

```bash
octork tokens add work
octork add serat-tests --owner octoleo --repo octoserat \
  --workflow tests.yml --ref master --token work
octork run serat-tests --dry-run
```

A dry run makes read requests to GitHub. It checks the current workflow and
inputs without starting a run or writing a dispatch receipt. A successful
check cannot guarantee write access, runner availability or job success.
For workflows with inputs, repeat `--input KEY=VALUE` on `octork add`, for
example `--input region=west --input publish=false`. Omit optional overrides
to follow future workflow defaults.

### Commands

| Task | Command |
| --- | --- |
| Open the wizard | `octork` |
| Add or edit a task | `octork add` or `octork edit serat-tests` |
| List tasks and targets | `octork list` |
| Inspect one task and its input names | `octork show serat-tests` |
| Validate one or all tasks | `octork check serat-tests` or `octork check --all` |
| Preview a run | `octork run serat-tests --dry-run` |
| **Submit a real workflow run** | `octork run serat-tests` |
| Check the most recent dispatch and job result | `octork status serat-tests` |
| Print OctoSerat commands for a saved task | `octork octoserat serat-tests --trigger 03:00` |
| Manage credentials | `octork tokens` |
| List token aliases and their tasks | `octork tokens list` |
| Check a personal token's login | `octork tokens test work` |
| Rotate a credential for all its tasks | `octork tokens replace work` |
| Remove a task after removing its schedule | `octork remove serat-tests` |
| Remove an unused token | `octork tokens remove work` |

See `man octork`, `octork --help` and `octork add --help` for details.
Use letters, digits, underscores and hyphens for task and token names.
Start with a letter or digit and keep each name to 64 characters or fewer.

## Credentials

Use a fine-grained personal access token limited to the selected repositories.
Allow **Contents read** for inspecting workflow files and **Actions read**
for discovery. Give **Actions write** only when ready to dispatch.
Use separate aliases for different owners or accounts. Organization approval
may be required. A task stores only the alias. For unattended provisioning,
`octork tokens add work --stdin` reads a token from a protected pipe or file.
The optional login test uses GitHub's user endpoint. For an installation
token, verify repository access with `octork check` instead.

| Default path | Contents |
| --- | --- |
| `~/.config/octork/tasks/` | One JSON document per task |
| `~/.config/octork/tokens/` | Private plaintext credential files, mode 0600 |
| `~/.local/state/octork/` | Dispatch receipts and locks |

Octork uses absolute `XDG_CONFIG_HOME` and `XDG_STATE_HOME` overrides. Use
the same account and directories for interactive and scheduled runs.
Protect this account and any backups. Keep secrets in GitHub Actions
secrets, never in workflow inputs, task names or command arguments.

## Schedule a dry run with OctoSerat

In Octork 1.1.0, `octork octoserat` **only prints instructions** for a saved
task. It never changes a schedule, starts a service or dispatches a workflow,
even with `--live`. Triggers require OctoSerat 3.2.0 or newer.

```bash
octork octoserat serat-tests
octork octoserat serat-tests --schedule weekly --day Friday --trigger 03:00
octork octoserat serat-tests --schedule monthly --day 5 --start 03:00 --end 03:02
```

The first command prints an example daily `--trigger 03:00`. Choose your
time in 24-hour `HH:MM` or `HH:MM:SS` format. OctoSerat uses the system
timezone unless its process has a
[`TZ` override](https://github.com/octoleo/octoserat#fixed-time-services).

- **Trigger** — OctoSerat attempts each occurrence at most once and skips
  starts that are at least 60 seconds late. It releases the slot when the
  local Octork command exits, without waiting for GitHub Actions to finish.
- **Window** — Use `--start` in place of `--trigger` to reserve a fixed
  window. It ends one minute later by default, including across midnight.
  An explicit `--end` requires `--start`. Windows work with OctoSerat 3.1.0
  or newer.

| `--schedule` | `--day` |
| --- | --- |
| `daily` (default) | Omit it |
| `weekly` | Required. Use a weekday name, common abbreviation or 1 (Monday) through 7 (Sunday) |
| `monthly` | Required. Use 1–31. Months without that date are skipped |

### Preview and save

To try the daily example, install OctoSerat and preview the configuration
as the task owner. OctoSerat's `--dry-run` checks the proposed change
without saving it or contacting systemd.

```bash
sudo apt install octoserat
systemctl --user daemon-reload
octoserat add --unit octork-dry@serat-tests.service --schedule daily --trigger 03:00 --dry-run
```

To save, omit `--dry-run`. The `octork-dry@` service still makes only
read requests to GitHub. **Saving can restart an active scheduler** and
start due work immediately. Enable only the scheduler.

```bash
octoserat add --unit octork-dry@serat-tests.service --schedule daily --trigger 03:00
octoserat --check
systemctl --user enable --now octoserat.service
journalctl --user -u octork-dry@serat-tests.service -n 20 --no-pager
```

After the scheduled run, look for **No dispatch sent** in the journal. If user
services need to run after logout or at boot, review the account-wide
effect of `loginctl enable-linger "$USER"`. Each unit can appear once. For
two daily runs targeting the same workflow, use two task names with the
same credential.

### Print live instructions

Add `--live` to print commands for `octork@serat-tests.service`.

```bash
octork octoserat serat-tests --trigger 03:00 --live
```

Before saving an overlapping live schedule, remove the test entry with
`octoserat remove --unit octork-dry@serat-tests.service`. Check for other
schedules, including GitHub cron, to avoid duplicate dispatches. Keep the
individual instances disabled. Octork submits once and exits. Ending the
local window cannot cancel a remote job. OctoSerat skips expired windows.

## Dispatch results and recovery

A successful submission prints the run URL when provided. Inspect
`octork status serat-tests` for the remote result. Equivalent requests under
one account share a lock and a 120-second repeat guard, even across aliases.
The guard covers identical workflow, ref and explicit inputs. It cannot
prevent retries from other machines or tools. Make jobs that publish or
charge customers safe to repeat.

Octork records intent before the POST and never automatically retries it.
If the result is uncertain, inspect GitHub Actions first. Use
`octork acknowledge serat-tests` to resume future dispatches without a new
request. If a fresh submission is necessary after checking, the explicit
command `octork run serat-tests --force` bypasses the time and uncertainty
guards. It still respects the concurrent dispatch lock.

## Upgrade, remove or build

```bash
sudo apt update
sudo apt install --only-upgrade octork
```

Before `sudo apt remove octork`, remove its service entries with
`octoserat remove --unit UNIT` or `octoserat configure`.
APT leaves personal files in the home directory.
Remove unwanted tasks and credentials with Octork before uninstalling.

For source development install Python 3.12 or newer, PyYAML, Make and the
Debian packaging tools. On supported Ubuntu versions run the following.

```bash
sudo apt install python3 python3-yaml ca-certificates make dpkg-dev
make check test PYTHON=/usr/bin/python3
make deb
./bin/octork --version
```

The [release workflow](.github/workflows/tests.yml) builds a single
architecture-independent Debian package, installs it on Ubuntu 24.04 and
26.04 AMD64 and exercises OctoSerat under a disposable user. Pull requests
and manual tests have no publication step. A new VERSION on main publishes
the tested package to both signed OctoLeo APT suites, verifies downloads and
installation, and creates the [GitHub release](https://github.com/octoleo/octork/releases)
with the package and its SHA-256 checksum. The publisher uses the
`vdm-packages` environment, `VDM_PACKAGES_USER`, `VDM_PACKAGES_TOKEN` and
optional `VDM_PACKAGES_URL` origin. Publishing credentials are separate from
local workflow tokens.

[Apache License 2.0](LICENSE)
