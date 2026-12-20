# run.py - Command Reference

Python CLI tool for managing the dotfiles repository. Provides commands for the Python environment (install, status,
doctor, lock), prek hooks, inventory management, NAS provisioning and service deploys, tool installers, and the layered
dev environment (stow, bootstrap, render, track-claude), with ANSI styling and retry logic for robustness. `run.py` is
the entry point; the code behind it lives in the [`cli/`](../cli/README.md) package.

<!-- mdformat-toc start --slug=github --maxlevel=3 --minlevel=2 -->

- [Quick Start](#quick-start)
- [Command Categories](#command-categories)
  - [Setup & Environment](#setup--environment)
  - [Hooks](#hooks)
  - [Bootstrap & Deploy](#bootstrap--deploy)
  - [Dotfiles](#dotfiles)
  - [Inventory Management](#inventory-management)
  - [Tool Installation](#tool-installation)
  - [Testing](#testing)
  - [Static Analysis](#static-analysis)
  - [Utilities](#utilities)
- [Architecture](#architecture)
  - [Command Registration System](#command-registration-system)
  - [uv helpers](#uv-helpers)
  - [ANSI Styling System](#ansi-styling-system)
  - [Shell Command Execution](#shell-command-execution)
  - [Retry Logic](#retry-logic)
- [Configuration](#configuration)
  - [Constants](#constants)
  - [Type System](#type-system)
- [Error Handling](#error-handling)
  - [Formatted Error Display](#formatted-error-display)
  - [Exception Types](#exception-types)
- [Usage Examples](#usage-examples)
  - [Basic Command Execution](#basic-command-execution)
  - [Using Make Targets](#using-make-targets)
  - [Environment Variable Configuration](#environment-variable-configuration)
  - [Programmatic Usage](#programmatic-usage)
- [Extension Guide](#extension-guide)
  - [Adding New Commands](#adding-new-commands)
  - [Adding New Command Groups](#adding-new-command-groups)
  - [Custom Clean Patterns](#custom-clean-patterns)
- [Best Practices](#best-practices)
  - [Command Implementation](#command-implementation)
  - [Shell Command Execution](#shell-command-execution-1)
  - [Styling Guidelines](#styling-guidelines)
- [Troubleshooting](#troubleshooting)
  - [Inventory Update Failures](#inventory-update-failures)
  - [YAML Parsing Errors](#yaml-parsing-errors)
  - [Pre-commit Hook Failures](#pre-commit-hook-failures)
- [Implementation Details](#implementation-details)
  - [Argument Parser Construction](#argument-parser-construction)
  - [Makefile Generation](#makefile-generation)
  - [Live Output with `tee`](#live-output-with-tee)

<!-- mdformat-toc end -->

## Quick Start<a name="quick-start"></a>

```bash
# Show all available commands
python3 run.py --help

# Enable debug output for any command (--no-debug overrides DOTFILES_RUN_DEBUG=true)
python3 run.py --debug <command>

# Verbose logging from uv (sets RUST_LOG=uv=debug for every subprocess)
python3 run.py --uv-verbose <command>

# Or use the generated Makefile
make help
```

Commands that set up the environment or run hooks (`install`, `dev`, `lock*`, `run-hooks`, …) install `uv` on demand and
use it themselves, so they work from a bare `python3`. `inventory-hosts` is the exception that needs PyYAML.

## Command Categories<a name="command-categories"></a>

### Setup & Environment<a name="setup--environment"></a>

Commands that create, inspect, repair, and clean the project's Python environment (`.venv`, managed with
[`uv`](https://docs.astral.sh/uv/)) and its lockfile. Every project-scoped `uv` call goes through
[`scripts/hooks/uv-public.sh`](../scripts/hooks/uv-public.sh) so `uv.lock` only references public PyPI (see
[uv helpers](#uv-helpers)).

| Command        | Purpose                                                        | Options                                  |
| -------------- | -------------------------------------------------------------- | ---------------------------------------- |
| `install`      | Install dependencies into the active environment (or `.venv`)  | `-d/--dev`, `--hooks`, `--shell`/`--env` |
| `dev`          | `install` with dev dependencies and hooks, then enter the venv | `--no-hooks`, `--no-shell`/`--no-env`    |
| `shell`        | Enter `.venv` in a subshell                                    | none                                     |
| `status`       | Show environment health                                        | none                                     |
| `doctor`       | Verify the whole environment                                   | `-f/--fix`, `-y/--yes`                   |
| `clean`        | Remove environments, build artifacts, caches                   | `--no-envs`/`--no-env`                   |
| `lock`         | Update `uv.lock`                                               | `--refresh`                              |
| `lock-check`   | Fail if `uv.lock` is stale                                     | none                                     |
| `lock-upgrade` | Upgrade locked versions                                        | `-P/--package PACKAGE` (repeatable)      |
| `lock-sync`    | Re-sync derived files from the committed `uv.lock`             | none                                     |

#### `install`

Install dependencies into the active environment, or into `.venv` when no environment is active.

```bash
python3 run.py install                 # runtime dependencies
python3 run.py install --dev --hooks   # plus the dev groups and the prek git shims
python3 run.py install --shell         # then enter the environment
```

**Behavior:**

- Checks python and ensures `uv` is installed (an interactive run asks before installing it; with `CI=true` it installs
  without asking, via [`scripts/install/install_uv.py`](../scripts/install/install_uv.py))
- If `$VIRTUAL_ENV` is set, runs `uv sync --active --inexact` into that environment
- Otherwise recreates `.venv` if its symlinks are broken, runs `uv venv` if it is missing, then `uv sync --inexact`
- Dev dependency groups are excluded unless `-d/--dev` is given (the project defines no extras, so there is no `--all`)
- `--hooks` runs `uv run -- prek install -f`; `--shell` (alias `--env`) then enters the environment with
  [`venvshell.py`](../scripts/env/venvshell.py), otherwise a `make shell` hint is printed

#### `dev`

`install` for day-to-day development: dev groups included, `prek install` run, and the environment entered afterwards.
Opt out of the last two with `--no-hooks` and `--no-shell` (alias `--no-env`).

#### `shell`

Enter `.venv` in an interactive subshell by running `scripts/env/venvshell.py --path .venv`. Exits 2 when `.venv` does
not exist (run `install` first); Ctrl-C prints "Exiting virtual environment".

#### `status`

Read-only environment health summary, one line each for `python`, `uv`, `hooks`, and the virtual environment, then a
summary line. The hooks line is the same `hooks` check `doctor` runs. The virtual environment line describes `.venv`, or
the externally activated environment when `$VIRTUAL_ENV` points elsewhere, as healthy, missing, not activated, stale
(`uv sync --check` says it differs from `uv.lock`), or broken. `status` only reports; it always exits 0.

#### `doctor`

Runs one check per line and exits 1 if any check fails. `tools` and `layers` run first; the remaining checks are skipped
when either fails. The order after that is `python`, `uv`, `git`, `hooks`, `venv`, `links`, `render`, `brewfile`.

| Check      | Passes when                                                                                                                          | Fix (`--fix`)                                  |
| ---------- | ------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------- |
| `tools`    | `brew`, `git`, `stow`, `uv`, `zsh` are on `PATH`                                                                                     | none                                           |
| `layers`   | the overlay registry resolves (`dotfiles_layers` in `bootstrap/lib.sh`) and every overlay exists                                     | none                                           |
| `python`   | the running python meets `MIN_PYTHON` (unset, so it always passes today)                                                             | none                                           |
| `uv`       | `uv` is installed (on `PATH` or a common install location)                                                                           | `scripts/install/install_uv.py --ensure`       |
| `git`      | `git --version` is at least 2.36 (needed for `includeIf "hasconfig:remote.*.url:"`)                                                  | none                                           |
| `hooks`    | every hook type in `default_install_hook_types` has a prek-generated shim in the git hooks directory                                 | `prek install`                                 |
| `venv`     | `.venv` (or the externally active venv) exists and matches `uv.lock` (`uv sync --check`); a venv that is merely not activated passes | `run.py install` (project `.venv` only)        |
| `links`    | `stow.sh -n` reports `no changes` or `no packages found`                                                                             | `stow.sh --backup-conflicts`                   |
| `render`   | `render.py --check` exits 0 (exit 1 is drift; exit 2 is a config or I/O error with no fix)                                           | `render.py` (without `--force`)                |
| `brewfile` | `brew bundle check --no-upgrade` passes for every layer's `bootstrap/Brewfile`                                                       | `brew bundle --no-upgrade --file` per Brewfile |

`--fix` asks before running each failing check's fix, then re-runs every check and reports the final state; `-y/--yes`
applies the fixes without asking (and implies `--fix`). The `links` fix runs `stow.sh --backup-conflicts`, which moves
any blocking files into `~/.dotfiles-backup/<timestamp>/` before linking. The `brewfile` check passes when every
declared entry is installed: outdated entries are not drift (`--no-upgrade`), and its fix installs the missing entries
without upgrading anything. Without `--fix`, every probe is read-only (`stow.sh -n`, `render.py --check`,
`brew bundle check --no-upgrade`). The `hooks` check resolves the hooks directory with `git rev-parse --git-path hooks`,
so it is correct in linked worktrees; it matters because `pre-push` runs the public-repo leak guard and no bootstrap
stage installs hooks. When `prek` is not on `PATH` the check offers no `--fix`; once prek is available, the manual path
is `python3 run.py install-hooks` (it runs `prek install -f`). `bootstrap --verify` invokes `doctor` after all stages
succeed, so it fails the `hooks` check until the shims are installed.

#### `clean`

Remove all environments, build artifacts, and caches.

```bash
python3 run.py clean
python3 run.py clean --no-envs      # keep the virtual environments (--no-env is an alias)
```

`--no-envs` skips the **Virtual environments** group below; every other group is still removed.

**Cleaned patterns:**

**Package build artifacts:**

- `build/`
- `dist/`
- `*.egg-info`

**Package cache files:**

- `**/__pycache__/`
- `**/*.pyc`

**Tool cache files:**

- `.mypy_cache`
- `.pytest_cache`
- `.ruff_cache`
- `.tox`
- `.nox`
- `.coverage`

**Virtual environments:**

- `venv`
- `.venv`

**Output:**

```
🧹 Cleaning project workspace...
   Cleaning package build artifacts...
   Cleaning package cache files...
   Cleaning tool cache files...
   Cleaning virtual environments...
✅ Cleanup complete
```

**Debug mode:** Shows each file/directory removed, then the total count (enable with `--debug` flag).

#### `lock`

Update `uv.lock` from `pyproject.toml` (`uv lock`).

```bash
python3 run.py lock
python3 run.py lock --refresh       # refresh cached package metadata first
```

Exits with uv's return code.

#### `lock-check`

Verify that `uv.lock` is up to date (`uv lock --check`) without writing it. Exits 1 and prints a `make lock` hint when
the lockfile is stale.

#### `lock-upgrade`

Upgrade locked dependency versions (`uv lock --upgrade`, or `--upgrade-package` once per `-P`).

```bash
python3 run.py lock-upgrade                         # upgrade everything
python3 run.py lock-upgrade -P ruff -P pytest       # only these packages
```

On success it reminds you that the `uv-export` and `sync-with-uv` hooks refresh `requirements.txt` and the hook versions
on the next commit. Exits with uv's return code.

#### `lock-sync`

Re-sync everything derived from the committed `uv.lock` without touching the lockfile itself. It checks python, ensures
`uv` is installed, syncs `.venv` with the `lint` dependency group from the lockfile as-is (`--inexact --frozen`), then
runs the `uv-export`, `sync-with-uv`, and `sync-pre-commit-deps` prek hooks against all files to rewrite
`requirements.txt` and the pinned hook versions.

```bash
python3 run.py lock-sync
```

The hooks are fixers that exit nonzero when they rewrite a file, so their exit status is ignored; review the resulting
`git diff` instead.

### Hooks<a name="hooks"></a>

Wrappers over [prek](https://github.com/j178/prek). Each one checks python, ensures `uv` is installed, ensures `.venv`
exists with the `lint` dependency group (`uv sync --inexact`), and runs prek through `uv run`, so prek does not need to
be on `PATH`. All five exit with prek's return code.

#### `run-hooks`

Run prek hooks on modified or specified project files.

```bash
python3 run.py run-hooks                          # hooks on the staged files
python3 run.py run-hooks mdformat ruff            # only these hooks (names go before --files)
python3 run.py run-hooks --files README.md docs/README.md
python3 run.py run-hooks --last-commit            # the files of the last commit
python3 run.py run-hooks -s main -o HEAD          # the files changed between two refs
python3 run.py run-hooks --stage pre-push --dry-run
```

| Option                                                     | Forwards                              |
| ---------------------------------------------------------- | ------------------------------------- |
| `HOOK\|PROJECT...`                                         | hook or project filter (placed first) |
| `-a/--all-files`, `--files`, `-d/--directory`              | file selection                        |
| `-s/--from-ref`, `-o/--to-ref`, `--last-commit`            | ref range selection                   |
| `--skip` (repeatable), `--stage`                           | skip hooks, choose the git stage      |
| `--show-diff-on-failure`, `--fail-fast`, `--dry-run`, `-v` | run behavior                          |

**Behavior:** like every hooks command, it checks python, ensures `uv` is installed, ensures `.venv` exists with the
`lint` dependency group (`uv sync --inexact`), then runs `prek run …` through `uv run` and exits with prek's return code
(so `make pre` fails when a hook fails). The hook filter is placed before the options because prek's `--files` is
greedy.

#### `pre`

Run prek hooks on all project files. This is `run-hooks --all-files`: it accepts the same hook filter and run options,
but no file or ref selection, because prek rejects `--all-files` combined with `--files`, `--directory`, `--from-ref`,
`--to-ref`, or `--last-commit`. Use `run-hooks` for those.

```bash
python3 run.py pre
python3 run.py pre mdformat               # one hook over every file
```

**Hooks include:**

- File integrity checks (large files, merge conflicts, private keys, detect-secrets)
- Leak guard (`check-leaks`: employer-internal identifiers in file contents and paths, and in the commit identity)
- Python validation (syntax, debug statements, ruff, mypy, interrogate)
- Data format validation (JSON, YAML, TOML, XML)
- Formatters (shfmt, taplo, mdformat, ruff --fix-only)
- Linters (shellcheck, yamllint, ansible-lint) and the codespell spelling fixer
- Whitespace and line ending fixers

See [`.pre-commit-config.yaml`](../.pre-commit-config.yaml) for complete hook configuration.

#### `prepare-hooks`

Prepare the environments of all prek hooks (`prek prepare-hooks`) so the first commit does not pay for it. Accepts a
`HOOK|PROJECT` filter, `--skip` (repeatable), and `-v/--verbose`. Exits with prek's return code.

#### `install-hooks`

Install the prek git hook shims.

```bash
python3 run.py install-hooks
python3 run.py install-hooks --overwrite --prepare-hooks
python3 run.py install-hooks -t pre-push
```

| Option                | Forwards                                         |
| --------------------- | ------------------------------------------------ |
| `-f/--overwrite`      | `--overwrite`: replace existing git shims        |
| `-t/--hook-type TYPE` | `--hook-type`: which shim(s) to install (repeat) |
| `--prepare-hooks`     | `--prepare-hooks`: also prepare the hook envs    |
| `-v/--verbose`        | `--verbose`                                      |

**Behavior:** runs `prek install …` through `uv run` (after the same python/uv/`.venv` setup as `run-hooks`) and exits
with prek's return code. With no `--hook-type`, prek installs the hook types named by `default_install_hook_types` in
`.pre-commit-config.yaml` (`pre-commit`, `commit-msg`, `post-checkout`, `post-merge`, `post-rewrite`, and `pre-push`
here).

#### `uninstall-hooks`

Uninstall the prek git hook shims.

```bash
python3 run.py uninstall-hooks --all
```

| Option                | Forwards                                       |
| --------------------- | ---------------------------------------------- |
| `-a/--all`            | `--all`: uninstall every prek-managed git shim |
| `-t/--hook-type TYPE` | `--hook-type` (repeatable)                     |
| `-v/--verbose`        | `--verbose`                                    |

**Behavior:** runs `prek uninstall …` through `uv run` and exits with prek's return code.

### Bootstrap & Deploy<a name="bootstrap--deploy"></a>

Provision machines: `bootstrap` runs the layered stage driver on this Mac, and the two NAS commands provision and deploy
the home NAS over SSH (tailnet or LAN).

| Command         | Forwards to                      | Options                                                                                   |
| --------------- | -------------------------------- | ----------------------------------------------------------------------------------------- |
| `bootstrap`     | `bootstrap/bootstrap.sh`         | `--dry-run`, `--list`, `--only STAGE`, `--from STAGE`, `--resume`, `--verify`, `--no-log` |
| `nas-provision` | `playbooks/nas_bootstrap.yml`    | see below                                                                                 |
| `nas-deploy`    | `scripts/nas/deploy-services.sh` | see below                                                                                 |
| `nas-outdated`  | registry v2 API (no SSH)         | see below                                                                                 |
| `ha-pull`       | tar over SSH from the HAOS VM    | see [Home Assistant commands](#home-assistant-commands)                                   |
| `ha-push`       | tar over SSH to the HAOS VM      | see [Home Assistant commands](#home-assistant-commands)                                   |

```bash
python3 run.py bootstrap --list           # stages across all layers
python3 run.py bootstrap --dry-run        # simulate every stage
```

`bootstrap` forwards its flags and exits with the script's return code. `--verify` runs `doctor` after all stages
succeed.

#### NAS commands

The NAS commands provision the home NAS and deploy its Compose services from this machine. Both commands belong to the
`Bootstrap & Deploy` group and run the same preflight first: the inventory is present, `vault_password.txt` exists, and
the `nas` host answers a non-interactive SSH probe (`ConnectTimeout=5`, `BatchMode=yes`) as the user from the inventory.
A failed probe exits 1 with a remedy.

| Command         | Runs                                                     | Options                                                                                                          |
| --------------- | -------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `nas-provision` | `playbooks/nas_bootstrap.yml` through `ansible-playbook` | `--tags TAGS`, `--check`, `--diff`, `--limit HOSTS`, `-e/--extra-vars KEY=VALUE` (repeatable), `-v` (repeatable) |
| `nas-deploy`    | `scripts/nas/deploy-services.sh`                         | `[service\|all]`, `--dry-run`                                                                                    |

```bash
python3 run.py nas-provision --check --diff                  # preview the whole playbook (converged host)
python3 run.py nas-provision --tags dotfiles,haos            # selected roles only
python3 run.py nas-provision --tags secrets                  # re-render per-service secrets
python3 run.py nas-deploy glance --dry-run                   # preview the rsync and the remote command
python3 run.py nas-deploy all
python3 run.py nas-deploy                                    # prompt for a service (also: make nas-deploy)
```

#### `nas-provision`

Runs the preflight, installs the Ansible collections with `ansible-galaxy collection install -r roles/requirements.yml`,
then runs `ansible-playbook playbooks/nas_bootstrap.yml` (with the inventory and vault password file) through
[`scripts/hooks/uv-public.sh`](../scripts/hooks/uv-public.sh). A failed collection install prints a warning and the
playbook still runs with the collections already installed. The exit status is Ansible's. `--check --diff` previews the
whole playbook on a converged host. On a fresh host, where `smbd` or `tailscale` is not installed yet, the Samba version
probe fails and the Tailscale status probe returns nothing for the next task to parse, so `--check` stops there (the
real run installs those tools first). Both probes are read-only and carry `check_mode: false`. The `mdns` role also
fails under `--check` on a host where it has never run: "Configure Avahi" fails because `/etc/avahi` does not exist
(Avahi is not installed in check mode), and the two "Enable and start" tasks fail because the systemd module errors for
a unit that does not exist yet, ignoring check mode. Run the real play for `mdns` first (`--tags mdns`).

#### `nas-deploy`

Without a `service`, the command shows a numbered menu (`all` first, then each directory under `services/` that holds a
`compose.yml`) and reads a number or a name; an unrecognized entry re-prompts, and an empty answer or EOF exits 3 (user
cancelled) before anything is probed or deployed. When stdin is not a terminal there is nothing to prompt on, so the
command exits 1 and asks for an explicit service. That prompt is what lets the command carry a Makefile target:
`make nas-deploy` runs it with no arguments.

Resolves `ansible_host` and `ansible_user` of the `nas` host with `ansible-inventory` (literal values are required;
templated values are rejected, and the user falls back to the local login), warns when `services/` has uncommitted
changes (a deploy ships the working tree), then runs `scripts/nas/deploy-services.sh` with `NAS_HOST` and `NAS_USER` set
and exits with the script's status. `all` syncs the whole `services/` tree to `~/docker/`; a single service syncs
`compose.base.yml` plus `services/<svc>/`. Either way the script then runs `~/docker/deploy.sh <svc|all>` on the NAS. A
`<svc>` outside `^[a-z0-9][a-z0-9_-]*$`, or one without `services/<svc>/compose.yml`, is rejected by the script (exit 2)
before it syncs anything. It is the same script CI uses (see [`scripts/nas/README.md`](../scripts/nas/README.md)).
`make` cannot forward flags, so a dry run still goes through `python3 run.py nas-deploy --dry-run`.

#### `nas-outdated`

```bash
python3 run.py nas-outdated                 # every pinned image
python3 run.py nas-outdated immich          # one service
python3 run.py nas-outdated --exit-code     # exit 1 when anything has an update (for scripts and cron)
```

Reads the images pinned in `services/*/compose.yml` (plus the `FROM` bases of the locally built `medialink` and
`netwatch`; `compose.yml.disabled` files are skipped) and asks each image's registry, anonymously over HTTPS, two
questions in parallel. First, is there a higher tag of the same shape (`v3.4.3` → `v4.0.0`, `4.0.20.3014-ls2` →
`4.0.20.3014-ls329`; release candidates and other tag shapes never match; a first digit that changes is marked
`(major)`)? Second, does a digest-pinned tag still serve the pinned digest, or was it rebuilt upstream? It needs no
inventory, vault password or SSH access, because it reads the repository and the registries rather than the NAS.

One line per image: ✅ current, 🟡 an update, a rebuilt tag or a floating tag, ❌ a failed lookup. A repository too big to
list (Immich's per-commit tags on ghcr.io) is read from the pinned tag onward in the registry's own order instead. The
exit status is 1 when any lookup fails, or, with `--exit-code`, when any image has an update or a rebuild; an unknown
`service` exits 2. Renovate (see [`services/README.md`](../services/README.md#updating-images)) opens the pull requests;
this command answers "what is stale right now" without waiting for it.

#### Home Assistant commands<a name="home-assistant-commands"></a>

`ha-pull` and `ha-push` sync the tracked part of the Home Assistant VM's `/config` (the `HA_SYNC_PATHS` allowlist in
`run.py`) with [`services/homeassistant/config/`](../services/homeassistant/README.md). They talk to the VM directly
rather than through the NAS inventory: `ssh` with `BatchMode=yes` to `DOTFILES_HA_USER@DOTFILES_HA_HOST` on
`DOTFILES_HA_PORT` (defaults `root@homeassistant.local:22`, the Advanced SSH & Terminal app). Both probe the connection
first and exit 1 with a remedy when it fails, and both declare `script_only = True`.

| Command   | Does                                                                                           | Options                                 |
| --------- | ---------------------------------------------------------------------------------------------- | --------------------------------------- |
| `ha-pull` | Downloads the tracked files and mirrors them into the repo (additions, edits, and deletions)   | `-n/--dry-run`, `--force`               |
| `ha-push` | Uploads the repo's tracked files, runs `ha core check`, and restores the VM if the check fails | `-n/--dry-run`, `--restart`, `-y/--yes` |

```bash
python3 run.py ha-pull --dry-run         # what the VM has that the repo lacks
python3 run.py ha-pull                   # refuses while tracked files have uncommitted edits (--force overrides)
python3 run.py ha-push --dry-run         # the diff the VM would receive
python3 run.py ha-push --restart         # confirm, upload, check, restart Core
```

`ha-push` snapshots the VM's tracked files before writing and uploads the snapshot back when the check rejects the
result. It refuses to run when the repo holds no tracked files. `.storage/`, the database, and logs are never
transferred. `secrets.yaml` is not copied either: `ha-push` renders
[`secrets.yaml.j2`](../services/homeassistant/config/secrets.yaml.j2) with Ansible from the inventory's `nas` host
(vault included), uploads it with the config, and restores the previous file if the check fails. See
[`services/homeassistant/README.md`](../services/homeassistant/README.md) for setup and workflow.

### Dotfiles<a name="dotfiles"></a>

Wrappers over the layered dev-env engine: [`stow.sh`](../stow.sh),
[`scripts/dotfiles/render.py`](../scripts/dotfiles/render.py), and
[`scripts/dotfiles/markedit_sync.py`](../scripts/dotfiles/markedit_sync.py), and
[`scripts/dotfiles/snapshot.py`](../scripts/dotfiles/snapshot.py), plus `track-claude`, which runs its own logic.
`stow`, `render`, `markedit-push`, `markedit-pull`, `snapshot`, and `snapshot-diff` forward their flags and exit with
the underlying script's return code.

| Command         | Forwards to                              | Options                                                               |
| --------------- | ---------------------------------------- | --------------------------------------------------------------------- |
| `stow`          | `stow.sh`                                | `[PACKAGE...]`, `-n/--simulate`, `--backup-conflicts`, `-v/--verbose` |
| `render`        | `scripts/dotfiles/render.py`             | `[TARGET...]`, `--diff`, `--check`, `--force`, `-v/--verbose`         |
| `markedit-push` | `scripts/dotfiles/markedit_sync.py push` | `-n/--dry-run`, `-v/--verbose`                                        |
| `markedit-pull` | `scripts/dotfiles/markedit_sync.py pull` | `-n/--dry-run`, `--force`, `-v/--verbose`                             |
| `snapshot`      | `scripts/dotfiles/snapshot.py take`      | `LABEL`, `--probe-remote NAME=URL`, `--ssh-host HOST`, `--force`      |
| `snapshot-diff` | `scripts/dotfiles/snapshot.py diff`      | `BEFORE AFTER`, `--allowlist FILE`, `--allow-mixed-context`           |
| `track-claude`  | (moves files, then `stow.sh claude`)     | `-n/--dry-run`                                                        |

```bash
python3 run.py stow -n                    # preview links; writes nothing
python3 run.py render --check             # exit 1 if rendered settings drifted
```

#### `snapshot` and `snapshot-diff`

`snapshot LABEL` records the dotfiles-managed state of `$HOME` (hashes of every stow and rendered path across the base
and registered overlay layers, the interactive-zsh environment, git and ssh configuration, package-index settings, tool
versions, and the Claude Code and VS Code settings) to
`${XDG_STATE_HOME:-~/.local/state}/dotfiles-snapshots/<LABEL>/snapshot.json`. Secret values are never written.
`snapshot-diff BEFORE AFTER` compares two snapshots and exits 0 when identical, 1 on differences, and 2 on an error.
Both take positional labels, so they are `run.py`-only (the generated `Makefile` has no targets for them). The script's
`--home`, `--repo`, and `--state-dir` options are reachable by running it directly. See
[`scripts/dotfiles/README.md`](../scripts/dotfiles/README.md#snapshotpy) for what is recorded, redaction, and
allowlists.

```bash
python3 run.py snapshot before-change
python3 run.py snapshot after-change
python3 run.py snapshot-diff before-change after-change
```

#### `track-claude`

Moves real files that Claude Code (or you) created under `~/.claude/{agents,commands,skills,hooks,rules}` into
`stow/claude/.claude`, then restows the `claude` package so the originals become symlinks into the repo.

```bash
python3 run.py track-claude --dry-run     # list what would be ingested
python3 run.py track-claude               # confirm, move, restow
```

A file whose repo counterpart already exists (including a dangling symlink at that path) is reported as a conflict and
left alone. Because `stow.sh` is all-or-nothing and refuses to run while a local regular file blocks a target, the
restow is skipped while any conflict remains: the command prints the recovery steps instead (resolve the conflicts, then
`python3 run.py stow claude`; add `--backup-conflicts` to move the blocking local files to `~/.dotfiles-backup/`). When
no conflict remains, the command first simulates the restow (`stow.sh -n claude`) and, if that fails, prints the first
lines of stow's output and exits 1 before prompting or moving anything (under `--dry-run` it only warns). If the real
restow still fails after the move, the files are in the repo but not linked back into `~/.claude`; fix what stow
reported and run `python3 run.py stow claude`. Stowed files are symlinks, so any regular file counts as local-only
(except `.DS_Store`, `.backups/` and `__pycache__/` directories, and `.pyc` files, which are gitignored and skipped);
`plugins/`, `projects/`, and other state directories are never touched. Review and commit the result with
`git add stow/claude/.claude && git commit`.

### Inventory Management<a name="inventory-management"></a>

Commands for managing the separate inventory repository containing host definitions and encrypted vault files.

#### `inventory-hosts`

List all bootstrap targets from the inventory file.

```bash
scripts/hooks/uv-public.sh run python run.py inventory-hosts
```

PyYAML is the one third-party import in `run.py`, and `inventory-hosts` imports it inside its body. Under a bare
`python3` that lacks PyYAML the command prints `PyYAML is required to read the inventory` with the uv-wrapper command
above and exits 2 (a setup error), which is why the example goes through the uv wrapper. `make inventory-hosts` runs
bare `python3 run.py inventory-hosts`, so that target needs PyYAML in that interpreter. The dependency is also declared
in the PEP 723 `# /// script` block at the top of `run.py`.

**Output example:**

```
Available Bootstrap Targets
============================================================

macos:
  └─ connors-macbook
        (connects to: localhost)

servers:
  └─ nas
        (connects to: 192.168.1.100)

============================================================
Total hosts: 2
```

**Error handling:**

- Checks if `inventory/inventory.yml` exists
- Validates YAML structure
- Suggests running `update-inventory` if missing

#### `inventory-status`

Show the state of the inventory clone.

```bash
python3 run.py inventory-status
```

**Reports:**

- Whether `inventory/` exists (if not, says so and suggests `update-inventory`)
- Whether it is a git repository (if not, says so and suggests `update-inventory`)
- The `origin` remote URL (`No remote configured` when absent), the current branch, and the last commit
  (`git log -1 --format='%h - %s (%cr)'`)
- Uncommitted changes: a warning plus the first five lines of `git status --porcelain`
- Whether `inventory/inventory.yml` exists

#### `update-inventory`

Update (or clone) the inventory repository from remote.

```bash
python3 run.py update-inventory
python3 run.py update-inventory --force
```

**Options:**

- `-f`, `--force`: before pulling, discard uncommitted local changes in the clone. When `git status --porcelain` is not
  empty it runs `git reset --hard HEAD` (which leaves untracked files alone), then pulls. It only affects the pull case
  below

**Behavior:**

- **If inventory exists and is git repo**: Pulls latest changes with `git pull origin main`
- **If inventory exists but not git repo**: Removes directory and clones fresh
- **If inventory doesn't exist**: Clones repository

**Retry logic:**

- Pull operation: 3 attempts with 2s delay, exponential backoff (2x multiplier)
- Clone operation: 3 attempts with 5s delay, exponential backoff (2x multiplier)
- 30s timeout for pull, 60s timeout for clone

**Configuration:**

- Repository URL: `DOTFILES_INVENTORY_REPO_URL` environment variable
- Default: `git@github.com:connormason/dotfiles-inventory.git`

#### `vault-decrypt`

Decrypt all inventory vault files in place for editing.

```bash
python3 run.py vault-decrypt
```

**Behavior:**

- Requires `vault_password.txt` and the `inventory/` directory; exits 1 with a remedy when either is missing
- Finds the vault files under `inventory/` that match `group_vars/*/vault.yml` and `host_vars/*/vault.yml` (warns and
  stops when none are found)
- Runs `ansible-vault decrypt` on each file with its output captured. The command passes no password option, so
  `ansible-vault` takes the password from `vault_password_file` in `ansible.cfg`: run it from the repository root, with
  `ansible-vault` on `PATH`
- A file that is already decrypted is reported and skipped; any other failure is reported with its error text. Exits 1
  after the last file when any failed

**Output example:**

```
🔓 Decrypting vault files...
   └─ group_vars/all/vault.yml decrypted
   └─ host_vars/nas/vault.yml already decrypted, skipping
✅ All vault files decrypted
```

Decrypted files stay decrypted in the inventory clone until `vault-encrypt` runs.

#### `vault-encrypt`

Re-encrypt all inventory vault files in place after editing.

```bash
python3 run.py vault-encrypt
```

**Behavior:** The same checks, file discovery, and password handling as `vault-decrypt`, running `ansible-vault encrypt`
on each file. A file that is already encrypted is reported and skipped (`already encrypted, skipping`); other failures
are reported and exit 1 after the last file.

**Output example:**

```
🔒 Encrypting vault files...
   └─ group_vars/all/vault.yml encrypted
   └─ host_vars/nas/vault.yml encrypted
✅ All vault files encrypted
```

### Tool Installation<a name="tool-installation"></a>

#### `install-uv` and `install-hatch`

Run the standalone installers [`scripts/install/install_uv.py`](../scripts/install/install_uv.py) and
[`scripts/install/install_hatch.py`](../scripts/install/install_hatch.py) with the current interpreter. A missing or
non-executable script exits 2; otherwise the command exits with the installer's return code.

```bash
python3 run.py install-uv
python3 run.py install-hatch --force --retries 5
```

| Option                  | Forwards                                            |
| ----------------------- | --------------------------------------------------- |
| `-f/--force`            | reinstall even if the tool is present               |
| `-v/--verbose`          | verbose output                                      |
| `--retries N`           | maximum download attempts                           |
| `--retry-delay SECONDS` | initial delay between retries (exponential backoff) |

The installers have more options of their own (`--ensure`, `--print-path`, `--timeout`, `--download-method`); see
[`scripts/install/README.md`](../scripts/install/README.md).

### Testing<a name="testing"></a>

Every testing command runs through the public-index uv wrapper (`scripts/hooks/uv-public.sh run --group test ...`),
accepts optional `PATH...` arguments that replace its default target, takes the options below, and exits with the return
code of the first failing step.

| Command            | Runs                                                            |
| ------------------ | --------------------------------------------------------------- |
| `test`             | `pytest tests/unit -m "not slow"`: fast feedback                |
| `test-full`        | `pytest tests`: the full suite (unit + integration), as CI does |
| `test-unit`        | `pytest tests/unit`: all unit tests, including slow ones        |
| `test-integration` | `pytest tests/integration`                                      |
| `test-cov`         | `test-full --coverage`                                          |
| `test-analyze`     | `test-full --analyze`: coverage plus the slowest-test durations |

| Option                      | Effect                                                                                           |
| --------------------------- | ------------------------------------------------------------------------------------------------ |
| `-m`, `--marker EXPR`       | Mark expression, AND-ed with the command's own (`test -m timing` runs `(timing) and (not slow)`) |
| `-q`, `--quick`             | Exclude slow tests (`-m "not slow"`); not offered by `test`, which already does                  |
| `-v`, `--verbose`           | pytest verbosity; repeat for more (`-vv`)                                                        |
| `-d`, `--durations N`       | Show the N slowest tests (`--durations=N`)                                                       |
| `-c`, `--cov`, `--coverage` | Run `coverage run -m pytest ...`, then `coverage html` and `coverage report`                     |
| `--analyze`                 | Shortcut for `--durations 20 --coverage`; not offered by `test-analyze`                          |
| `--args="..."`              | Extra pytest arguments, split like a shell command line                                          |

Use the `=` form for `--args` (`--args="-x -k foo"`): argparse reads a bare `--args -x` as a missing value. Coverage
runs delete stale `.coverage*` data files first and write the HTML report to `.reports/coverage`; they fail when total
coverage is under the `fail_under` threshold in `pyproject.toml`, and `PATH...` narrows only the pytest step. The
generated `Makefile` cannot forward flags, so `make test-cov` and `make test-analyze` are the flag-free presets; use
`run.py` for the rest.

```bash
python3 run.py test tests/unit/cli
python3 run.py test-full -q -d 10
python3 run.py test-integration -m integration --args="-x"
python3 run.py test-analyze
```

### Static Analysis<a name="static-analysis"></a>

#### `docs-audit`

Audit the per-directory `README.md` files: directories that should have a README and do not, READMEs older than their
newest sibling file, and READMEs with a missing breadcrumb or down-link, a broken relative link or anchor, or a
forbidden command pattern. The engine is [`scripts/docs_audit/`](../scripts/docs_audit/README.md).

```bash
python3 run.py docs-audit                         # whole repo
python3 run.py docs-audit roles playbooks         # only these paths
python3 run.py docs-audit --json --no-fail        # machine-readable, always exit 0
```

| Option      | Effect                                                 |
| ----------- | ------------------------------------------------------ |
| `SCOPE...`  | repo-relative paths to audit (default: the whole repo) |
| `--json`    | emit the JSON envelope instead of styled text          |
| `--no-fail` | always exit `0`, even when findings exist              |

**Behavior:** runs `python -m scripts.docs_audit` with the repo root as the working directory, using the interpreter
that is running `run.py` (the engine is standard-library only, so no environment is needed). Exits `0` when clean (or
with `--no-fail`), `1` when any finding exists, and `2` on a usage or internal error. The status line is suppressed
under `--json`, so stdout is a single JSON object. The stale-candidate check is a commit-timestamp heuristic, so it
reports candidates rather than confirmed drift. The structural, link, and policy checks also run per changed README as
the `docs-audit-readme` prek hook (see [`scripts/hooks/`](../scripts/hooks/README.md#docs_audit_hookpy)).

### Utilities<a name="utilities"></a>

#### `makefile`

Generate `Makefile` from registered commands in `run.py`.

```bash
python3 run.py makefile
python3 run.py makefile --col-spacing 6
```

`-c/--col-spacing COLS` (alias `--spacing`, default 4) sets the width of the gap between the command-name and
description columns in the generated `make help` output.

**Behavior:**

- Reads every registered `Command` in `run.py`
- Generates `Makefile` with targets for each command
- Excludes commands with `script_only = True`
- Organizes targets by command groups
- Includes color-coded help text

**Generated Makefile usage:**

```bash
# Show help
make help

# Run any command
make update-inventory
make clean
make pre
make lock-check
```

**Auto-generated structure:**

```makefile
.PHONY: help install dev shell status doctor clean lock ...

# Setup & Environment
install: ## Install dependencies into active environment (or .venv if no active environment)
	@python3 run.py install

# Inventory
inventory-hosts: ## List available bootstrap targets from inventory
	@python3 run.py inventory-hosts

update-inventory: ## Update inventory repo
	@python3 run.py update-inventory
...
```

#### `diagnose`

Gather and print local Python environment information to help triage installation and configuration problems. Runs
[`scripts/env/python_diagnostic.py`](../scripts/env/python_diagnostic.py) with the current interpreter (exiting 2 if the
script is missing or not executable) and shows its output.

```bash
python3 run.py diagnose
python3 run.py diagnose --max-installed-packages 25
python3 run.py diagnose --json --output diag.json
```

| Option                         | Forwards                                                         |
| ------------------------------ | ---------------------------------------------------------------- |
| `--max-installed-packages NUM` | cap the "INSTALLED PACKAGES" list                                |
| `-s/--save`                    | write to `python_diagnostic_<timestamp>.txt` instead of printing |
| `-j/--json`                    | JSON output                                                      |
| `-o/--output FILEPATH`         | explicit output path                                             |

#### `prune-branches`

Delete local branches whose pull request has already merged. It lists what it would delete and changes nothing unless
`--delete` is given. The command is a wrapper: it runs the stowed
[`git-prune-merged`](../stow/ghtools/.local/bin/git-prune-merged) script on this repository (from the repository root,
with the terminal attached so the confirmation prompt works) and exits with the script's exit code. The same script is
available in every repository as `git prune-merged` once the `ghtools` stow package is linked
(`python3 run.py stow ghtools`); see [`stow/README.md`](../stow/README.md#pruning-merged-branches).

```bash
python3 run.py prune-branches                  # dry run: list merged, kept, and skipped branches
python3 run.py prune-branches --delete         # delete the merged branches after a confirmation prompt
python3 run.py prune-branches -d -y -p         # delete without prompting, after "git fetch --prune"
```

| Option              | Effect                                                           |
| ------------------- | ---------------------------------------------------------------- |
| `-d/--delete`       | delete the merged branches (default: list only)                  |
| `-y/--yes`          | skip the confirmation prompt                                     |
| `-p/--prune-remote` | run `git fetch --prune` first to drop stale remote-tracking refs |

**Behavior:** each branch is looked up with `gh pr list --state merged --head <branch>`, so squash- and rebase-merged
branches are found and the target branch (`main`, `dev-patch`, ...) is whatever the pull request merged into. A branch
is deleted only when its tip is the commit that merged or an ancestor of it; commits made after the merge keep the
branch (the reason shows how many). If the merged head commit is not local, it is fetched from `refs/pull/<N>/head` on
`origin` (objects only). Fork pull requests that reuse the branch name are ignored.

Branches that are checked out in any worktree, the default branch (`origin/HEAD`), names matching `main`, `master`,
`develop`, `dev`, `dev-*`, `release/*`, or `backup/*`, and any branch that other merged pull requests targeted are
skipped. Branches with no merged pull request are kept. When `gh` is missing or every query fails, the command falls
back to git history (`merged into origin/HEAD`), which cannot see squash merges, and says so. Deleted branches print
their former sha so one can be restored with `git branch <name> <sha>`. Cancelling at the prompt exits `3`; a failed
deletion exits `1` after the remaining branches are processed.

#### `config`

Open a tool's config file in your editor, by tool name. The editor is `$VISUAL`, then `$EDITOR`, then `vi`; a multi-word
value such as `code --wait` is split into command and arguments. The editor's exit code becomes the command's exit code.

```bash
python3 run.py config tmux            # open the primary file (stow/tmux/.config/tmux/tmux.conf)
python3 run.py config yazi --all      # open every registered file for the tool, as editor arguments
python3 run.py config --list          # tools with their primary file; "(+N more)" marks extra files for --all
python3 run.py config git -p -a       # print the paths instead of opening an editor
```

| Option            | Effect                                                                        |
| ----------------- | ----------------------------------------------------------------------------- |
| `TOOL`            | tool name; omitting it prints the tool list and exits 1                       |
| `-a/--all`        | open every file registered for the tool, not just the first                   |
| `-l/--list`       | list the tools with their primary file, paths relative to the repository root |
| `-p/--print-path` | print the path(s), one per line and unstyled, instead of opening an editor    |

The tool-to-file mapping is the `TOOL_CONFIGS` registry in [`cli/infra/config.py`](../cli/infra/config.py), the first
file of each entry being the primary one. The registry is explicit because stow package names do not identify tools
(`os_tools` holds btop, eza, fastfetch, htop, ranger, and sshm). Settings files that apps rewrite at runtime are not
stowed, so `claude-settings` and `vscode-settings` point at their [`render/`](../render/) fragments, which is where an
edit takes lasting effect. An unknown tool exits 1 with the closest names (or the full list when none is close); an
editor that cannot be executed exits 2. A unit test fails when a registered file does not exist.

#### `medialink`

Run a [medialink](../services/README.md#medialink) command in its container on the NAS. It resolves and probes the NAS
as `nas-deploy` does, then runs `docker exec medialink python -m medialink ARGS` over SSH, so the credentials, mounts
and Transmission network the service was deployed with are the ones the command sees. The exit status is medialink's own
(0 ok, 1 some torrents could not be placed, 2 Transmission unreachable, 3 unusable configuration), or ssh's 255. The
command is left out of the generated `Makefile`, because a make target cannot take arguments.

```bash
python3 run.py medialink once --dry-run           # report what a pass would link; change nothing
python3 run.py medialink dedupe                   # dry run: what dedupe would reclaim
python3 run.py medialink dedupe --apply --quick   # replace/remove duplicates, comparing sampled blocks
python3 run.py medialink reorganize               # dry run: what would move into the Jellyfin/Plex layout
python3 run.py medialink reorganize --apply --limit 3   # move three torrents' links, journalled for --undo
python3 run.py medialink once --help              # medialink's own help
python3 run.py medialink -- --verbose once        # `--` lets an option precede the medialink command
```

| Argument | Effect                                                                                                                                                                   |
| -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `ARGS`   | everything after `medialink`, forwarded unchanged (`run`, `once [-n]`, `dedupe [--apply] [--quick]`, `reorganize [--apply] [--limit N] [--only REGEX] [--undo JOURNAL]`) |

A `--help` directly after `medialink` is answered by `run.py`; put it after a medialink command to reach medialink's.
Stdin and stdout must both be terminals for a pseudo-terminal to be requested (so Ctrl-C stops a long `dedupe` inside
the container); piped output still works.

## Architecture<a name="architecture"></a>

### Command Registration System<a name="command-registration-system"></a>

Commands are classes deriving from the abstract `Command` base. Defining a subclass registers an instance of it
(`Command.__init_subclass__`), so no separate registration call exists:

```python
class InventoryHostsCommand(Command):
    """
    List available bootstrap targets from inventory
    """
    name:  ClassVar[str] = 'inventory-hosts'
    group: ClassVar[str] = 'Inventory'

    def run(self, args: argparse.Namespace) -> None:
        ...
```

**Class attributes:**

| Attribute       | Default                                                      | Meaning                                                      |
| --------------- | ------------------------------------------------------------ | ------------------------------------------------------------ |
| `name`          | class name minus its `Command` suffix, lowercased, `_` → `-` | Subcommand name; multi-word commands set it explicitly       |
| `description`   | class docstring                                              | First line feeds the script help, Makefile help, and targets |
| `epilog`        | `None`                                                       | Text shown after the subcommand's arguments                  |
| `group`         | `None` (listed under "Other commands")                       | Help-output section                                          |
| `add_help`      | `True`                                                       | Add `-h/--help` to a trailing "Other options" group          |
| `script_only`   | `False`                                                      | Exclude from Makefile generation                             |
| `makefile_only` | `False`                                                      | Exclude from the script's own help output                    |

Setting both `script_only` and `makefile_only` raises `ValueError` at class definition. Pass `register=False` in the
class statement (`class _Base(Command, register=False)`) for an intermediate base that should not become a command.
Override the `help_formatter_type` property to change a subcommand's formatter (default:
`get_default_help_formatter_cls()`, a `RawTextHelpFormatter` that does not re-wrap help text).

**Registry:** `REGISTERED_COMMANDS` maps `name -> Command` instance. Query it with
`get_commands(by_group=..., group_order=..., exclude=...)`, which returns commands by name, or by group then name.

### uv helpers<a name="uv-helpers"></a>

`run.py` drives `uv` through a small set of helpers rather than building argv by hand:

| Helper                               | Purpose                                                                               |
| ------------------------------------ | ------------------------------------------------------------------------------------- |
| `find_uv_executable()`               | `uv` on `PATH`, else a common install location (`~/.cargo/bin`, `~/.local/bin`, …)    |
| `check_uv()` / `ensure_uv()`         | version probe / prompt-or-auto install via `run_installer('uv')` when missing         |
| `uv_command(*args, public=True)`     | build the argv; `public=True` routes through `scripts/hooks/uv-public.sh`             |
| `uv_run()`, `uv_sync()`, `uv_lock()` | `uv run`, `uv sync` (full option set), `uv lock` (`check_only`, `refresh`, `upgrade`) |
| `validate_venv()`, `is_venv_stale()` | classify `.venv` as healthy / missing / broken / not activated / stale                |
| `ensure_venv()`, `enter_venv()`      | create/repair and sync `.venv`; enter it through `venvshell.py`                       |

`uv-public.sh` neutralizes internal-index configuration (`UV_*` index variables and the user-level `uv.toml`), which is
what keeps `uv.lock` pointing at public PyPI only. It `exec`s a bare `uv`, so when `uv` was found outside `PATH` (right
after `install-uv`, before the shell restarts) `uv_command` wraps the call in `env PATH=<uv dir>:$PATH`. Pass
`public=False` for tool-level calls such as `uv --version`.

### ANSI Styling System<a name="ansi-styling-system"></a>

The `style()` function provides rich terminal formatting:

```python
# Colors
style('text', fg='green')
style('text', bg='blue')
style('text', fg=(255, 128, 0))  # RGB
style('text', fg=123)  # 256-color code

# Text attributes
style('text', bold=True, underline=True)
style('text', dim=True, italic=True)
style('text', blink=True, reverse=True)
style('text', strikethrough=True, overline=True)

# Combine styles
style('IMPORTANT', fg='red', bold=True, underline=True)
```

**Available colors:**

- Basic: `black`, `red`, `green`, `yellow`, `blue`, `magenta`, `cyan`, `white`
- Bright: `bright_black`, `bright_red`, `bright_green`, etc.
- 256-color codes: `0-255`
- RGB tuples: `(r, g, b)` where each component is `0-255`

**Plain output:** when `NO_COLOR` is set to any non-empty value (the no-color.org convention), `style()` returns its
text unchanged, so `printf()` prints no escape codes.

**Helper function:**

```python
printf('Styled output', fg='green', bold=True, indent=4, debug=True)
banner('🔎 Linting code...')    # blank line, bright-cyan title, dim rule as wide as the terminal
```

`banner()` heads every step that runs a child process; the child's output follows unindented. Its rule is
`shutil.get_terminal_size().columns` wide, so it honors `COLUMNS` and is 80 columns when stdout is not a terminal.

### Shell Command Execution<a name="shell-command-execution"></a>

The `shell_command()` function provides robust subprocess execution:

```python
# Capture output
result = shell_command(['ls', '-la'], capture_output=True, text=True)
print(result.stdout)

# Live output: the child inherits stdio and draws on the terminal itself, under a banner
banner('📦 Building...')
shell_command(['make', 'build'])

# Live output that is also returned (pty; raw passthrough)
result = shell_command(['git', 'pull'], tee=True, check=False)

# Custom environment and working directory
shell_command(
    ['git', 'status'],
    cwd='/path/to/repo',
    env={'GIT_PAGER': 'cat'},
    timeout=30.0,
)
```

**Parameters:**

- `cmd`: List of command arguments
- `text`: If True, return `str` (default); if False, return `bytes`
- `encoding`: Text encoding (when `text=True`)
- `check`: If True, raise exception on non-zero exit (default: True)
- `capture_output`: If True, capture stdout/stderr instead of printing
- `tee`: If True, run in a pty, pass the output through unmodified and also return it (mutually exclusive with
  `capture_output`; see [Live Output with `tee`](#live-output-with-tee))
- `cwd`: Working directory for command execution
- `env`: Environment variables (merged with `os.environ` and `RUN_COMMAND_ENVVARS`)
- `timeout`: Command timeout in seconds

**Error handling:**

- Raises `ShellCommandError` (extends `CalledProcessError`) with formatted output
- Timeout handling with graceful process termination
- `sys.stdout` and `sys.stderr` are flushed before the child starts, so output stays ordered when stdout is piped

**Global environment:** Commands inherit environment from:

1. `os.environ` (system environment)
2. `RUN_COMMAND_ENVVARS` (global script environment)
3. `env` parameter (command-specific overrides)

### Retry Logic<a name="retry-logic"></a>

The `@retry_on_failure` decorator provides exponential backoff:

```python
@retry_on_failure(max_attempts=3, delay=2.0, backoff=2.0)
def network_operation():
    # Code that might fail
    pass
```

**Behavior:**

- Attempt 1: Immediate execution
- Attempt 2: Wait `delay` seconds (2.0s)
- Attempt 3: Wait `delay * backoff` seconds (4.0s)
- Attempt N (N ≥ 2): Wait `delay * (backoff ** (N-2))` seconds, which is the wait after attempt N-1 fails

**Output:**

```
  └─ Attempt 1/3 failed, retrying in 2.0s...
  └─ Attempt 2/3 failed, retrying in 4.0s...
  └─ All 3 attempts failed
```

Used by `update-inventory` for git operations with different parameters:

- Pull: 3 attempts, 2s initial delay, 2x backoff
- Clone: 3 attempts, 5s initial delay, 2x backoff

## Configuration<a name="configuration"></a>

### Constants<a name="constants"></a>

Selected constants from `run.py`. The listings leave out `REQUIRED_TOOLS` and `MIN_GIT_VERSION` (what `doctor` checks)
and `SCRIPT_HELP_COL_SPACING`, and show `ENVVAR_PREFIX` only as a comment.

**File paths:**

```python
SCRIPT_PATH            = Path(__file__)
DOTFILES_DIR           = SCRIPT_PATH.parent

VENV_DIR               = DOTFILES_DIR / '.venv'
BOOTSTRAP_DIR          = DOTFILES_DIR / 'bootstrap'
BOOTSTRAP_SCRIPT       = BOOTSTRAP_DIR / 'bootstrap.sh'
DOCS_DIR               = DOTFILES_DIR / 'docs'
INVENTORY_DIR          = DOTFILES_DIR / 'inventory'
INVENTORY_FILE         = INVENTORY_DIR / 'inventory.yml'
PLAYBOOKS_DIR          = DOTFILES_DIR / 'playbooks'
PROFILES_DIR           = DOTFILES_DIR / 'profiles'
RENDER_DIR             = DOTFILES_DIR / 'render'
NAS_BOOTSTRAP_PLAYBOOK = PLAYBOOKS_DIR / 'nas_bootstrap.yml'
ROLES_DIR              = DOTFILES_DIR / 'roles'
ANSIBLE_REQUIREMENTS   = ROLES_DIR / 'requirements.yml'
SCRIPTS_DIR            = DOTFILES_DIR / 'scripts'
RENDER_SCRIPT          = SCRIPTS_DIR / 'dotfiles' / 'render.py'
LOADENV_SCRIPT_PATH    = SCRIPTS_DIR / 'env' / 'loadenv.py'
DIAGNOSTIC_SCRIPT_PATH = SCRIPTS_DIR / 'env' / 'python_diagnostic.py'
VENVSHELL_SCRIPT_PATH  = SCRIPTS_DIR / 'env' / 'venvshell.py'
UV_PUBLIC_SCRIPT       = SCRIPTS_DIR / 'hooks' / 'uv-public.sh'
NAS_DEPLOY_SCRIPT      = SCRIPTS_DIR / 'nas' / 'deploy-services.sh'
INSTALLER_SCRIPTS      = {                       # keyed by InstallableTool = Literal['hatch', 'uv']
    'hatch': SCRIPTS_DIR / 'install' / 'install_hatch.py',
    'uv':    SCRIPTS_DIR / 'install' / 'install_uv.py',
}
STOW_DIR               = DOTFILES_DIR / 'stow'
CLAUDE_STOW_DIR        = STOW_DIR / 'claude' / '.claude'
MAKEFILE               = DOTFILES_DIR / 'Makefile'
STOW_SCRIPT            = DOTFILES_DIR / 'stow.sh'
VAULT_PASSWORD         = DOTFILES_DIR / 'vault_password.txt'

# Hostname in the Ansible inventory for the NAS
NAS_INVENTORY_HOST = 'nas'
```

**Vault files:** `VAULT_FILE_PATTERNS` lists the globs (relative to `inventory/`) that `vault-decrypt` and
`vault-encrypt` operate on:

```python
VAULT_FILE_PATTERNS = [
    'group_vars/*/vault.yml',
    'host_vars/*/vault.yml',
]
```

**Claude config ingestion (`track-claude`):**

```python
CLAUDE_CONFIG_DIR      = Path.home() / '.claude'
CLAUDE_TRACKED_SUBDIRS = ['agents', 'commands', 'skills', 'hooks', 'rules']

# Never ingested: directories are pruned from the walk by name, files skipped by name or suffix
CLAUDE_IGNORE_NAMES    = {'.DS_Store'}
CLAUDE_IGNORE_DIRS     = {'.backups', '__pycache__'}
CLAUDE_IGNORE_SUFFIXES = {'.pyc'}

# Lines of a failed `stow.sh -n claude` shown by the preflight
TRACK_CLAUDE_PREFLIGHT_LINES = 8
```

**Python and uv:**

```python
# Minimum python for command execution; None skips the check (currently None)
MIN_PYTHON = None

# Where find_uv_executable() looks when uv is not on PATH
UV_COMMON_EXECUTABLE_PATHS = [~/.cargo/bin/uv, ~/.local/bin/uv, /usr/local/bin/uv, /usr/bin/uv, /opt/homebrew/bin/uv]
```

**Git hook shims (`doctor` `hooks` check):**

```python
GIT_HOOK_TYPES = (
    'pre-commit',
    'commit-msg',
    'post-checkout',
    'post-merge',
    'post-rewrite',
    'pre-push',
)
PREK_SHIM_MARKER = 'generated by prek'
```

`GIT_HOOK_TYPES` mirrors `default_install_hook_types` in `.pre-commit-config.yaml` (a test keeps the two in sync). A
shim counts as installed when the file under the git hooks directory (from `git rev-parse --git-path hooks`) contains
`PREK_SHIM_MARKER`.

**Environment variables:**

```python
# Debug mode toggle (ENVVAR_PREFIX = 'DOTFILES')
RUN_DEBUG_ENVVAR = f'{ENVVAR_PREFIX}_RUN_DEBUG'
RUN_DEBUG = os.getenv(RUN_DEBUG_ENVVAR, 'false').lower() == 'true'

# Parsed the same way as RUN_DEBUG; --uv-verbose / --no-uv-verbose override it. When on, main() puts
# RUST_LOG=uv=debug into RUN_COMMAND_ENVVARS, which shell_command merges into every subprocess environment
UV_VERBOSE_ENVVAR = f'{ENVVAR_PREFIX}_UV_VERBOSE'
UV_VERBOSE = os.getenv(UV_VERBOSE_ENVVAR, 'false').lower() == 'true'

# Inventory repository URL
INVENTORY_REPO_URL_ENVVAR = f'{ENVVAR_PREFIX}_INVENTORY_REPO_URL'
INVENTORY_REPO_URL_DEFAULT = 'git@github.com:connormason/dotfiles-inventory.git'
INVENTORY_REPO_URL = os.getenv(INVENTORY_REPO_URL_ENVVAR, INVENTORY_REPO_URL_DEFAULT)

# Disable ANSI styling (any non-empty value)
NO_COLOR = bool(os.getenv('NO_COLOR'))
```

**Clean patterns:** See `CLEAN_PATTERN_GROUPS` dict for complete list of glob patterns removed by `clean` command.

**Script metadata:** `run.py` opens with a PEP 723 `# /// script` block that declares `requires-python = ">=3.9"` and
the `PyYaml >= 6.0` dependency (the one used by `inventory-hosts`); a test keeps the dependency in line with
`pyproject.toml`.

### Type System<a name="type-system"></a>

**Key type aliases:**

```python
PathLike   = Union[str, Path]
StyleColor = Union[int, tuple[int, int, int], str]
```

**Exit codes:**

```python
class ExitCode(int, enum.Enum):
    SUCCESS        = 0
    COMMAND_FAILED = 1
    SETUP_ERROR    = 2   # unknown command, missing PyYAML (inventory-hosts)
    USER_CANCELLED = 3   # Ctrl-C
```

**Parsed arguments:** `main()` parses into the root `Args(argparse.Namespace)` (`command: str | None`, `debug: bool`,
`uv_verbose: bool`). Commands with options declare a nested `Args(argparse.Namespace)` listing their own fields and
annotate `run(self, args: Args)` with it.

## Error Handling<a name="error-handling"></a>

### Formatted Error Display<a name="formatted-error-display"></a>

The `handle_command_error()` function provides rich error output:

```python
try:
    shell_command(['git', 'push'])
except subprocess.CalledProcessError as e:
    handle_command_error(
        e,
        context='Failed to push to remote',
        suggestion='Check your SSH keys and network connection'
    )
    raise
```

**Output format:**

```
❌ Failed to push to remote
    └─ Exit code: 128
    └─ Command: git push
   └─ Error output:
      fatal: Could not read from remote repository
      Please make sure you have the correct access rights
   └─ 💡 Check your SSH keys and network connection
```

### Exception Types<a name="exception-types"></a>

**ShellCommandError:** Raised by `shell_command()` when subprocess exits with non-zero code and `check=True`. Extends
`subprocess.CalledProcessError` with formatted `__str__()` that includes stdout/stderr.

**Standard subprocess exceptions:**

- `subprocess.CalledProcessError`: Non-zero exit code
- `subprocess.TimeoutExpired`: Command exceeded timeout
- `KeyboardInterrupt`: User cancelled operation (caught in `main()`, exits `ExitCode.USER_CANCELLED` = 3)

## Usage Examples<a name="usage-examples"></a>

### Basic Command Execution<a name="basic-command-execution"></a>

```bash
# List available hosts (PyYAML comes from the uv environment)
scripts/hooks/uv-public.sh run python run.py inventory-hosts

# Set up the environment, then check it
python3 run.py install --dev --hooks
python3 run.py status

# Update inventory with debug output
python3 run.py --debug update-inventory

# Clean and run prek
python3 run.py clean
python3 run.py pre
```

### Using Make Targets<a name="using-make-targets"></a>

```bash
# Generate Makefile first
python3 run.py makefile

# Then use make for any command (make inventory-hosts needs PyYAML in the python3 that make finds)
make inventory-hosts
make update-inventory
make clean
make pre
```

### Environment Variable Configuration<a name="environment-variable-configuration"></a>

```bash
# Enable debug output globally
export DOTFILES_RUN_DEBUG=true
python3 run.py update-inventory

# Use custom inventory repository
export DOTFILES_INVENTORY_REPO_URL=git@github.com:myuser/my-inventory.git
python3 run.py update-inventory

# Plain output (also useful when piping to a file)
export NO_COLOR=1
```

### Programmatic Usage<a name="programmatic-usage"></a>

While primarily a CLI tool, you can import and use components:

```python
from run import shell_command, style, printf, retry_on_failure

# Execute commands
result = shell_command(['git', 'status'], capture_output=True)

# Styled output
print(style('Success!', fg='green', bold=True))
printf('Warning!', fg='yellow', indent=4)

# Retry logic
@retry_on_failure(max_attempts=5, delay=1.0, backoff=1.5)
def flaky_operation():
    # Your code here
    pass
```

## Extension Guide<a name="extension-guide"></a>

### Adding New Commands<a name="adding-new-commands"></a>

1. **Subclass `Command`** (the docstring becomes the help description; defining the class registers it):

```python
class MyThingCommand(Command):
    """
    Does something useful
    """
    name:  ClassVar[str] = 'my-thing'
    group: ClassVar[str] = 'My Group'

    def run(self, args: argparse.Namespace) -> None:
        printf('Executing my command...', fg='bright_cyan')
        # Implementation here
        printf('✅ Complete', fg='bright_green')
```

2. **Add arguments (optional):** override `add_arguments` and type the parsed fields with a nested `Args`:

```python
class MyThingCommand(Command):
    """
    Does something useful
    """
    name:  ClassVar[str] = 'my-thing'
    group: ClassVar[str] = 'My Group'

    class Args(argparse.Namespace):
        option: str | None

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument('--option', help='Some option')

    def run(self, args: Args) -> None:
        if args.option:
            printf(f'Option: {args.option}')
```

3. **Regenerate Makefile:**

```bash
python3 run.py makefile
```

`tests/unit/test_run_commands.py` fails if the checked-in `Makefile` drifts from the generated one.

### Adding New Command Groups<a name="adding-new-command-groups"></a>

Groups are created by the `group` class attribute:

```python
class DeployCommand(Command):
    """
    Deploy the application
    """
    group: ClassVar[str] = 'Deployment'

    def run(self, args: argparse.Namespace) -> None: ...


class RollbackCommand(Command):
    """
    Rollback deployment
    """
    group: ClassVar[str] = 'Deployment'

    def run(self, args: argparse.Namespace) -> None: ...
```

Both commands (`deploy`, `rollback`) will appear under "Deployment" in help output.

### Custom Clean Patterns<a name="custom-clean-patterns"></a>

Add new patterns to `CLEAN_PATTERN_GROUPS`:

```python
CLEAN_PATTERN_GROUPS: dict[str, list[str]] = {
    'package build artifacts': [
        'build',
        'dist',
        '*.egg-info',
    ],
    'my custom artifacts': [
        'output/*.log',
        'temp_files',
    ],
}
```

## Best Practices<a name="best-practices"></a>

### Command Implementation<a name="command-implementation"></a>

1. **Use printf for output:** Consistent styling and debug support
2. **Handle errors gracefully:** Use `handle_command_error()` for subprocess failures
3. **Provide helpful messages:** Clear success/failure indicators with emojis
4. **Support debug mode:** Add debug output with `printf(..., debug=True)`
5. **Return appropriate exit codes:** Use `sys.exit(ExitCode.COMMAND_FAILED)` on failure

### Shell Command Execution<a name="shell-command-execution-1"></a>

1. **Use shell_command:** Don't call `subprocess.run()` directly
2. **Set appropriate timeouts:** Prevent hanging on network operations
3. **Capture when needed:** Use `capture_output=True` for parsing, `tee=True` to parse output and keep live progress,
   and the default (inherited stdio) for everything else
4. **Head each child with a banner:** Call `banner('📦 Doing the thing...')` before a child runs; never indent a child's
   output
5. **Check return codes:** Use `check=True` (default) unless failure is expected

### Styling Guidelines<a name="styling-guidelines"></a>

1. **Success:** `fg='bright_green'`, checkmark emoji ✅
2. **Error:** `fg='red'`, bold, X emoji ❌
3. **Warning:** `fg='yellow'`, warning emoji ⚠️
4. **Info:** `fg='bright_cyan'` or `fg='bright_white'`
5. **Debug:** `dim=True`, `debug=True` parameter
6. **Highlights:** `fg='bright_magenta'` for commands/files

## Troubleshooting<a name="troubleshooting"></a>

### Inventory Update Failures<a name="inventory-update-failures"></a>

**Symptom:** `update-inventory` fails with SSH errors

**Solution:**

```bash
# Verify SSH key access
ssh -T git@github.com

# Check SSH agent
ssh-add -l

# Add your SSH key if needed
ssh-add ~/.ssh/id_ed25519
```

**Alternative:** Use HTTPS URL instead of SSH

```bash
export DOTFILES_INVENTORY_REPO_URL=https://github.com/connormason/dotfiles-inventory.git
python3 run.py update-inventory
```

### YAML Parsing Errors<a name="yaml-parsing-errors"></a>

**Symptom:** `inventory-hosts` fails with "PyYAML is required to read the inventory" (exit 2) or "Failed to parse
inventory file" (exit 1)

**Solution:** The first message means the `python3` in use lacks PyYAML (which also affects `make inventory-hosts`); run
`scripts/hooks/uv-public.sh run python run.py inventory-hosts` instead. The second means the file itself failed to
parse, so validate it:

```bash
# Validate YAML syntax
scripts/hooks/uv-public.sh run python -c "import yaml; yaml.safe_load(open('inventory/inventory.yml'))"

# Check for common issues
yamllint inventory/inventory.yml
```

### Pre-commit Hook Failures<a name="pre-commit-hook-failures"></a>

**Symptom:** `pre` command shows hook failures

**Solution:**

```bash
# Update prek hooks
prek auto-update

# Clear hook cache
prek cache clean
prek prepare-hooks

# Run again
python3 run.py pre
```

## Implementation Details<a name="implementation-details"></a>

### Argument Parser Construction<a name="argument-parser-construction"></a>

1. **Main parser:** Built with `build_parser()`; a "Debug Options" group holds `-d/--debug/--no-debug` (default from
   `DOTFILES_RUN_DEBUG`) and `--uv-verbose/--no-uv-verbose` (default from `DOTFILES_UV_VERBOSE`), and an "Other Options"
   group holds `-h/--help`
2. **Subparsers:** One subparser per registered command, using the command's `help_formatter_type`
3. **Command arguments:** Added by the command's `add_arguments()`; `-h/--help` follows in an "Other options" group
   unless `add_help = False`
4. **Help text:** Custom formatted using `style()` for colors, organized by groups

### Makefile Generation<a name="makefile-generation"></a>

1. **Filters commands:** Excludes commands with `script_only = True`
2. **Groups targets:** Organizes by `group` attribute with section headers
3. **Generates help:** A boxed, color-coded `help` target built from Make variables: a rounded green header
   (`MAKEFILE_TITLE_EMOJI` plus title and a dim subtitle, `MAKEFILE_HELP_WIDTH` = 100 columns wide), then per group a
   bright-cyan heading (emoji from `MAKEFILE_GROUP_EMOJIS`; a group missing from the map gets a plain heading) above a
   dim 100-column rule, with command names in bright white and descriptions dim, indented four spaces. `display_width()`
   counts emoji and East Asian wide characters as two columns so the box borders line up, and `$` in a description is
   escaped so `$VISUAL` prints literally
4. **Phony targets:** All targets marked `.PHONY` (no file dependencies)

### Live Output with `tee`<a name="live-output-with-tee"></a>

The default mode needs no machinery: the child inherits stdio, so progress bars and prompts work as in any shell. Only
`tee=True` runs the child in a pseudo-terminal, for callers that parse the output of a command whose live display must
survive (for example `update-inventory`, whose failure output feeds `detect_ssh_error`):

1. Opens pseudo-terminal (PTY) with master/slave file descriptors, sized from the real terminal (`pty_window_size()`
   packs rows before columns, as `struct winsize` expects) and with `ONLCR` cleared so newlines stay LF
2. Spawns subprocess with stdin/stdout/stderr connected to slave FD
3. Reads from master FD in 1024-byte chunks, decoding UTF-8 incrementally across chunk boundaries
4. Writes each chunk to stdout unmodified (carriage returns and ANSI sequences included) and accumulates it
5. Handles timeout and cleanup gracefully; both pty descriptors are closed if the spawn fails

The accumulated output is returned as `stdout` (or as `stderr` of the `ShellCommandError` on a nonzero exit).
