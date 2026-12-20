# Build / Test / Run

Full command reference for the dotfiles repository. Loaded on demand from [`CLAUDE.md`](../CLAUDE.md).

## Bootstrapping

```bash
# Bootstrap a Mac (stow engine + numbered stages; --dry-run previews, --list shows stages, --resume continues)
bootstrap/bootstrap.sh

# Provision the NAS (Ansible; the become password comes from the vault)
python3 run.py nas-provision --check --diff
python3 run.py nas-provision

# Deploy Compose services to the NAS (the script CI uses); --dry-run previews
python3 run.py nas-deploy glance --dry-run
python3 run.py nas-deploy glance

# Which pinned service images have a newer release or a rebuilt tag (reads services/, queries registries, no NAS access)
python3 run.py nas-outdated [service]       # --exit-code exits 1 when any image has an update

# Home Assistant YAML (the HAOS VM's /config <-> services/homeassistant/config/, over SSH); --dry-run previews both
python3 run.py ha-pull
python3 run.py ha-push --restart
```

## Running Ansible Playbooks (NAS)

```bash
# Run specific tags only (system: debian,zfs,samba,netwatch,mdns,docker,tailscale; $HOME: dotfiles; VM: haos; stack: services; off-site backup: backup)
python3 run.py nas-provision --tags dotfiles,haos

# Extra variables, e.g. test the dotfiles role against a branch
python3 run.py nas-provision --tags dotfiles -e dotfiles_repo_version=my-branch

# Rotate per-service secrets, then restart the service
python3 run.py nas-provision --tags secrets
python3 run.py nas-deploy <svc>

# Syntax check: only parses, but Ansible still loads the vault password file, so vault_password.txt must exist or
# ANSIBLE_VAULT_PASSWORD_FILE must name any existing file
scripts/hooks/uv-public.sh run ansible-playbook --syntax-check -i localhost, playbooks/nas_bootstrap.yml
```

A role-name tag runs the whole role, whereas `configfile` and `secrets` reach only the few tasks that carry them. What
each tag selects is listed in [`playbooks/README.md`](../playbooks/README.md#tags).

## Python Script Commands (`run.py`)

**Running run.py.** Bare `python3 run.py <command>` is enough for the stdlib-only commands. `inventory-hosts` needs
PyYAML, so run it as `scripts/hooks/uv-public.sh run python run.py inventory-hosts`. The NAS commands (`nas-provision`,
`nas-deploy`), the environment commands (`install`, `dev`, `lock*`), and the hooks commands shell out through uv
themselves (installing it on demand). The global `-d/--debug` flag turns on debug output (so does
`DOTFILES_RUN_DEBUG=true`, which `--no-debug` overrides); it goes before the command:
`python3 run.py -d update-inventory`. `--uv-verbose` (or `DOTFILES_UV_VERBOSE=true`) sets `RUST_LOG=uv=debug` for every
subprocess. Setting `NO_COLOR` to any non-empty value strips the ANSI styling from the output.

```bash
# Create .venv and install dependencies (--dev adds dev groups, --hooks installs the prek shims, --shell enters the env)
python3 run.py install --dev --hooks
python3 run.py dev                      # install + dev groups + hooks + enter the venv
python3 run.py shell                    # enter .venv in a subshell

# Environment health: python, uv, hooks, .venv
python3 run.py status

# uv.lock: update / fail when stale / upgrade (all packages, or -P per package)
python3 run.py lock
python3 run.py lock-check
python3 run.py lock-upgrade -P ruff

# Re-sync files derived from the committed uv.lock (requirements.txt, pinned hook versions)
python3 run.py lock-sync

# List available inventory hosts (needs PyYAML: see the note above)
scripts/hooks/uv-public.sh run python run.py inventory-hosts

# Show the inventory clone's git state
python3 run.py inventory-status

# Update inventory from remote repository (--force first discards uncommitted changes in the clone)
python3 run.py update-inventory

# Decrypt / re-encrypt the inventory vault files in place (need vault_password.txt and ansible-vault on PATH)
python3 run.py vault-decrypt
python3 run.py vault-encrypt

# Clean build artifacts and caches (--no-envs keeps .venv)
python3 run.py clean

# Run prek (pre-commit) hooks on all files
python3 run.py pre

# Run hooks on specific hooks/files/refs (names before --files)
python3 run.py run-hooks mdformat --last-commit
python3 run.py run-hooks --files README.md

# Prepare the hook environments ahead of the first commit
python3 run.py prepare-hooks

# Install / remove the prek git hook shims (--overwrite, --hook-type TYPE, --prepare-hooks; --all to uninstall)
python3 run.py install-hooks
python3 run.py uninstall-hooks

# Install uv / hatch with the bundled installers (scripts/install/), or collect a Python environment diagnostic
python3 run.py install-uv
python3 run.py install-hatch
python3 run.py diagnose

# List local branches whose pull request already merged (any target branch); --delete removes them (-y skips the
# prompt, -p runs git fetch --prune first). Wraps the stowed ghtools script, also available in every repo as
# `git prune-merged`
python3 run.py prune-branches
python3 run.py prune-branches --delete

# Generate Makefile from run.py commands
python3 run.py makefile

# Open a tool's config file in $VISUAL / $EDITOR (--list names the tools, --all opens every registered file)
python3 run.py config tmux

# Run a medialink command in its container on the NAS (arguments forwarded unchanged); `uv run medialink` runs it here
python3 run.py medialink once --dry-run
```

## Layered Dev Environment (`run.py` Dotfiles group)

`bootstrap`, `stow`, `render`, `markedit-push`, `markedit-pull`, `snapshot`, and `snapshot-diff` wrap
`bootstrap/bootstrap.sh`, `stow.sh`, `scripts/dotfiles/render.py`, `scripts/dotfiles/markedit_sync.py`, and
`scripts/dotfiles/snapshot.py`; `doctor`
and `track-claude` run their own logic in `run.py`; `test` and its `test-*` siblings run subsets of the suite through
the uv wrapper. (`doctor` belongs to the Setup & Environment group and `bootstrap` to Bootstrap & Deploy; the grouping is only the help layout.) See [`docs/RUN_PY_REFERENCE.md`](../docs/RUN_PY_REFERENCE.md) for options. They are stdlib-only, so bare
`python3 run.py <command>` works (see the note above).

```bash
# Stages across all layers / simulate every stage / run every stage for real, then run doctor
python3 run.py bootstrap --list
python3 run.py bootstrap --dry-run
python3 run.py bootstrap --verify

# Link stow packages from every layer (-n previews, --backup-conflicts moves blockers aside)
python3 run.py stow -n
python3 run.py stow --backup-conflicts

# Render settings from per-layer fragments (--diff previews, --check exits 1 on drift)
python3 run.py render --check

# MarkEdit config lives in its app container, outside stow: push repo -> container, pull in-app edits -> repo
python3 run.py markedit-push
python3 run.py markedit-pull --dry-run

# Verify tools, overlays, python/uv/venv, git version and hooks, links, rendered settings, and Brewfiles
# (--fix asks first; --yes skips)
python3 run.py doctor
python3 run.py doctor --fix

# Move local ~/.claude agents/commands/skills/hooks/rules into stow/claude and restow (--dry-run previews)
python3 run.py track-claude

# Record the managed state of $HOME under a label, change something, record again, and diff (exit 1 on differences)
python3 run.py snapshot before-change
python3 run.py snapshot after-change
python3 run.py snapshot-diff before-change after-change

# Run the unit tests not marked slow through the public-index uv wrapper (PATH... narrows the target)
python3 run.py test

# Other subsets: full suite (as CI does), all unit tests, integration tests, or the full suite under coverage
python3 run.py test-full
python3 run.py test-unit
python3 run.py test-integration
python3 run.py test-cov
python3 run.py test-analyze

# Options on every test command: -m/--marker EXPR, -q/--quick, -v, -d/--durations N, -c/--cov, --analyze,
# --args="PYTEST ARGS" (see docs/RUN_PY_REFERENCE.md); make targets cannot forward flags
python3 run.py test-full -q -d 10 --args="-x"

# Audit per-directory README files: missing, stale, structural, broken links, forbidden patterns
# (--json for machine-readable output, --no-fail to always exit 0; SCOPE paths narrow the audit)
python3 run.py docs-audit
```

## Using Make (auto-generated)

`python3 run.py makefile` writes the `Makefile`: one target per registered command, each running
`python3 run.py <command>` with no arguments. Anything that takes an option or an argument
(`nas-provision --tags ...`, `nas-deploy --dry-run`, `bootstrap --list`, `stow -n`) goes through `python3 run.py`.
`make nas-deploy` prompts for a service instead.

```bash
# Show available targets
make help

# Targets mirror the argument-less commands
make update-inventory
make clean
make pre
make nas-deploy
```

## Git Hooks (prek)

Hooks run via [prek](https://github.com/j178/prek) (a faster pre-commit reimplementation), configured in
`.pre-commit-config.yaml`. `default_install_hook_types` installs six hook types: `pre-commit`, `commit-msg`,
`post-checkout`, `post-merge`, `post-rewrite`, and `pre-push`. Hooks are ordered by `priority`: dependency syncing
(0–6) → read-only checks (10) → whitespace fixers (20–23) → formatters (30–35) → linters (40).

- **Dependency sync**: `uv-lock`, `uv-sync` (the only hook on the post-checkout / post-merge / post-rewrite stages),
  `uv-export` (requirements.txt), `sync-with-uv`, `sync-pre-commit-deps`
- **Checks**: filesystem safety, large files, merge conflicts, `check-vcs-permalinks` (VCS links must be permalinks),
  private keys, `detect-secrets`, submodule ban, shebang/executable, TOML/XML/YAML/JSON syntax, `check-json5`,
  `check-pkl`, `validate-pyproject`, Python AST/debug/test-naming, `docs-audit-readme` (changed `README.md` files must
  satisfy the navigation contract; `docs/plans/` and nested `stow/` READMEs are excluded)
- **Leak guard** (blocks employer-internal identifiers): `check-leaks` (pre-commit, also checks the commit identity),
  `check-leaks-msg` (commit-msg), `check-leaks-push-files` and `check-leaks-push-history` (pre-push)
- **Formatters**: `keep-sorted` (priority 31); Python docstring and header fixers `fix-docstring-format` (32: expands
  single-line docstrings; `# nofmt: docstring` opts out) and `format-module-section-headers` (33: triple-quoted section
  headers → boxed `# ====` comments, borders normalized to 100 columns); at 35, JSON (`.claude` settings via
  `pretty-format-json`), VS Code keybindings (`sort-json-array`), shell (`shfmt`), TOML (`taplo-format`), Pkl
  (`format-pkl`), markdown (`mdformat`; `.ctx/` and `docs/plans/` are excluded), Python (`ruff --fix-only`)
- **Linters** (40): `ruff check`, `mypy`, `interrogate`, `shellcheck`, `yamllint`, `ansible-lint`
- **Fixer at priority 30**: `codespell` runs with `--write-changes`, so it rewrites misspellings instead of reporting
  them

```bash
# All files
prek run --all-files

# Or via the run.py wrapper
python3 run.py pre

# Install / update, or remove, the git hook shims
python3 run.py install-hooks
python3 run.py uninstall-hooks
```

`python3 run.py doctor` fails its `hooks` check while any of the six shims is missing (`doctor --fix` then runs
`prek install`, when `prek` is on `PATH`).

## Ansible Linting

`ansible-lint` runs as a prek hook (`prek run ansible-lint --all-files`) and as a CI job, both through
`scripts/hooks/ansible-lint.sh` (check only, offline; collections must be installed first with
`ansible-galaxy collection install -r roles/requirements.yml`). `shellcheck` is also a prek linter (priority 40).

## CI

Five workflows in `.github/workflows/`:

- **`lint.yml`** (`Lint`, on pull requests to `main`): jobs `ruff`, `mypy`, `interrogate`, `yamllint`, `ansible-lint`,
  `codespell`, `pytest (macOS)`, and `pytest (Linux)`. Both pytest jobs install the Ansible collections, run
  `uv run pytest`, then a `bootstrap/bootstrap.sh --dry-run` against a throwaway `HOME`.
- **`deploy.yml`** (`Deploy NAS Services`, on pushes to `main` that touch `services/**`, or a manual run with a
  `service` input that defaults to `all`): `detect-changes` (push only) lists the changed service directories that have
  a `compose.yml`; a change to `services/compose.base.yml` or a null `before` SHA selects every service that has one.
  `deploy-push` deploys them one at a time, and `deploy-manual` deploys the named service. Both join the tailnet as
  `tag:ci` and call `scripts/nas/deploy-services.sh`. See [`services/README.md`](../services/README.md#ci-deploys).
- **`leaks.yml`** (`gitleaks`, on pull requests, pushes, and manual runs): jobs `gitleaks` and `leak guard`. The latter
  runs `scripts/hooks/check-leaks.py` over the tracked files, the new commit messages, and the identity of every
  reachable commit.
- **`update-dependencies.yml`** (`Update dependencies`, Tuesdays 09:00 UTC or manual, `main` only): runs
  `prek update --cooldown-days 3`, then `run.py lock-upgrade`, and opens or refreshes a PR from
  `maintenance/update-dependencies` covering `.pre-commit-config.yaml`, `uv.lock`, and `requirements.txt`.
- **`update-gitignore.yml`** (`Update gitignore`, Mondays 09:00 UTC or manual, `main` only): runs
  `scripts/codebase/update_gitignore.py` and opens or refreshes a PR from `maintenance/update-gitignore`. Both update
  workflows use the `MAINTENANCE_PR_TOKEN` secret through `.github/actions/open-maintenance-pr` (setup in
  [`scripts/codebase/README.md`](../scripts/codebase/README.md#one-time-setup)).
