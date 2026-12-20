# Architecture

Key components and provisioning flow for the dotfiles repository; the directory tree is in the "Project Structure"
section of the [README](../README.md). Loaded on demand from [`CLAUDE.md`](../CLAUDE.md).

## Two Provisioning Systems

- **macOS** — the stow engine and `bootstrap/` stage scripts. Entry point: `bootstrap/bootstrap.sh`.
- **NAS** — Ansible plus the stow engine. Entry point: `run.py nas-provision` → `playbooks/nas_bootstrap.yml`; services
  deploy with `run.py nas-deploy`.

The retired Ansible macOS setup survives as a frozen, unmaintained snapshot in `archive/ansible-macos/` (reference only;
skipped by the lint tooling).

`run.py nas-provision`:

1. Preflight: `inventory/` present, vault password file present, then `ansible_host` and `ansible_user` of the `nas`
   host resolved through `ansible-inventory` (templated values are refused; `resolve_nas_target`), and the host
   reachable over SSH
2. Installs the Ansible collections from `roles/requirements.yml`; a failed install only warns, and the playbook still
   runs with the collections already installed
3. Runs `playbooks/nas_bootstrap.yml` in the uv environment and exits with its status

## Stow Engine and Bootstrap Stages (macOS + Linux)

Layered: the repo root is the base layer; machine-specific overlays (see `profiles/`) are directories listed in the
overlays registry (`~/.config/dotfiles/overlays`, honouring `XDG_CONFIG_HOME`, or `$DOTFILES_OVERLAYS_FILE`). Layers are
ordered base first, then overlays in file order. Full contract in [`bootstrap/README.md`](../bootstrap/README.md).

- **`bootstrap/bootstrap.sh`**: discovers numbered stage scripts (`NN-*.sh`) in every layer's `bootstrap/` directory,
  merges them by number, and runs each as a separate bash process. Flags: `--dry-run`, `--list`, `--only`, `--from`,
  `--resume`, `--verify`, `--no-log`. Shared helpers live in `bootstrap/lib.sh`.
- **Stages** (base): `00-preflight`, `20-ssh-key`, `50-brew`, `58-defaults-backup` (macOS only), `60-macos` (macOS
  only), `72-vscode` (macOS only), `80-repos`, `90-python`, `95-dotfiles`, `96-iterm2` (macOS only), `97-render`,
  `98-markedit` (macOS only). The
  macOS-only stages call `require_os darwin`, which logs the skip and exits 0 elsewhere.
- **Manifests**: `bootstrap/Brewfile`, `vscode-extensions.txt`, `repos.txt`, `uv-tools.txt`; each stage reads the base
  copy then every overlay's copy.
- **`stow.sh`**: links every layer's `stow/<package>/` into `$HOME` with `--no-folding`. All-or-nothing: layers are
  simulated first and unresolvable conflicts abort with nothing changed; `--backup-conflicts` moves blocking files to
  `~/.dotfiles-backup/<timestamp>/`. Package inventory: [`stow/README.md`](../stow/README.md).
- **`scripts/dotfiles/render.py`**: renders JSON settings files that apps rewrite at runtime (`render/<target>.json`
  fragments merged across layers, with a drift guard).
- **`scripts/dotfiles/rollback.sh`** and **`scripts/dotfiles/snapshot.py`**: undo a stow run (unstow across layers,
  unrender, restore `~/.dotfiles-backup/<stamp>` files) and record/diff the managed state of `$HOME`
  (`run.py snapshot`, `snapshot-diff`) to verify it.
- **`run.py doctor`**: verifies tools, the overlay registry, python, uv, the git version (>= 2.36, for the per-remote
  `includeIf` identity), the prek hook shims, the `.venv`, links, rendered settings, and Brewfiles (`--fix` asks before
  each repair; `--yes` skips the prompts).
- **`run.py track-claude`**: moves hand-authored files under `~/.claude/{agents,commands,skills,hooks,rules}` into the
  `claude` stow package (`stow/claude/.claude`) and restows it. A file whose repo path already exists is a conflict and
  is left untouched; any conflict skips the restow, and without one the restow is simulated before anything moves
  (`--dry-run` previews).
- **`profiles/`**: per-machine overlays; see [`profiles/README.md`](../profiles/README.md).
- **OS support**: `lib.sh` `dotfiles_os` (`darwin`/`linux`, `DOTFILES_OS` override) and `require_os` gate stages;
  `.dotfiles-os` markers scope stow packages; `render.py` `TARGET_OS` scopes render targets; the Brewfile's `if OS.mac?`
  block holds macOS-only entries. Linux means Debian-family with Linuxbrew; the engine never runs `apt` or `sudo` there
  (root-level setup is the NAS Ansible's job). Contract in [`bootstrap/README.md`](../bootstrap/README.md).

## Inventory Management

- **Primary inventory**: `inventory/` (standalone git clone, managed by `run.py`)
- **Repository**: Cloned from `git@github.com:connormason/dotfiles-inventory.git` (override with
  `DOTFILES_INVENTORY_REPO_URL`)
- **Contains**: Host definitions, encrypted vault files for secrets
- **Setup command**: `python3 run.py update-inventory` clones when `inventory/` is missing and runs
  `git pull origin main` when it is a git clone. A directory that is not a git repository is removed and re-cloned
  automatically.
- **Local changes**: `python3 run.py update-inventory --force` discards uncommitted changes in the clone
  (`git reset --hard HEAD`) before pulling
- **Recovery**: for a corrupted clone, remove `inventory/` and re-run `python3 run.py update-inventory`
- **Vault password**: Stored in `vault_password.txt` (gitignored, must be created manually)

**Note**: The inventory is NOT a git submodule. It is a separate git repository cloned into the `inventory/` directory
by `run.py`. This simplifies the mental model for personal dotfiles while maintaining version control. The directory is
excluded from the main repository via `.gitignore`.

Inventory structure:

```
inventory/
├── inventory.yml             # Host definitions
├── group_vars/
│   └── all/vault.yml         # Shared secrets
└── host_vars/
    └── nas/
        ├── vars.yml          # NAS-specific variables
        └── vault.yml         # NAS-specific secrets
```

## Role System (NAS)

Ansible roles, all run by `playbooks/nas_bootstrap.yml`, listed in playbook order (`tests/unit/test_docs_consistency.py`
fails when this list drifts from the playbook):

- `debian`: base Debian configuration, covering system packages (including the stow engine's prerequisites), the
  Linuxbrew prefix, the systemd sleep targets, alerting (`nas-notify`, smartd), and unattended security upgrades with a
  reboot alert
- `zfs`: adds the `contrib` apt component and installs the kernel packages, `zfs-dkms`, `zfsutils-linux`; manages no
  pools
- `backup`: nightly restic backup of a ZFS snapshot of `config` and `backups` to Backblaze B2 (systemd timer, prune,
  failure alert through `nas-notify`); does nothing until `backup_b2_bucket` is set
- `samba`: Samba file sharing
- `netwatch`: probe-only Wi-Fi link to the AT&T gateway for the outage logger; does nothing until
  `netwatch_wifi_ssid` is set
- `mdns`: Avahi and a systemd publisher announcing `<name>.local` for each web UI in `local_services`
- `docker`: Docker Engine and compose plugin (the v1 `docker-compose` package is removed), `daemon.json` log limits, a
  weekly image-prune timer, docker-group membership, the `~/docker` skeleton and shared `.env`, `deploy.sh`
- `tailscale`: Tailscale install and configuration, HTTPS certificates, and the Caddyfile Caddy reads
- `dotfiles`: `$HOME` via the stow engine: clone, `profiles/nas` overlay, login shell, `bootstrap.sh`
- `haos`: Home Assistant OS VM via `vms/haos/setup.sh` (never `bridge.sh`)
- `services`: syncs `services/` to `~/docker`, renders per-service secrets from `services/*/env.j2` (only for services
  with a `compose.yml`), runs `deploy.sh all`

## Python Management Script (`run.py`)

`run.py` provides a CLI interface to repository operations. It is only the entry point (PEP 723 header, imports
`cli.commands`, calls `main()`); the implementation is the [`cli/`](../cli/README.md) package:

- `cli/infra/`: `config.py` (constants, env vars, project paths, `ExitCode`, the mutable `RUN_DEBUG` flag), `types.py`,
  `command.py` (the `Command` base and registry), `main.py` (argparse construction and `main()`)
- `cli/utils/`: styling, subprocess execution, and the uv / venv / ansible / NAS / Home Assistant / doctor helpers
- `cli/commands/`: one module per command group; `cli/commands/__init__.py` imports them in the order the groups appear
  in help text and in the generated `Makefile`

**Command categories** (the `group` class attribute of each `Command` subclass):

- **Setup & Environment**: `install`, `dev`, `shell`, `status`, `doctor`, `clean`
- **Bootstrap & Deploy**: `bootstrap`, `nas-provision`, `nas-deploy`
- **Dotfiles**: `stow`, `render`, `track-claude`, `snapshot`, `snapshot-diff`
- **Inventory**: `inventory-hosts`, `inventory-status`, `update-inventory`, `vault-decrypt`, `vault-encrypt`
- **Tool Installation**: `install-uv`, `install-hatch`
- **Hooks**: `install-hooks`, `prepare-hooks`, `uninstall-hooks`, `run-hooks`, `pre`
- **Testing**: `test`, `test-full`, `test-unit`, `test-integration`, `test-cov`, `test-analyze`
- **Dependencies**: `lock`, `lock-check`, `lock-upgrade`, `lock-sync`
- **Utilities**: `makefile`, `diagnose`, `config`

Every project-scoped `uv` call is built by `uv_command()` and runs through `scripts/hooks/uv-public.sh`, so `uv.lock`
only references public PyPI. Hooks commands and `install`/`dev` call `ensure_uv()` / `ensure_venv()` first, so they work
from a bare `python3`.

**Key features**:

- Type-annotated with full typing support
- ANSI styling via a custom `style()` function
- Command registration via `Command` subclasses (auto-registered by `__init_subclass__`)
- Auto-generates the `Makefile` from registered commands; script-only commands (`nas-deploy`) get no target
- Retry logic with exponential backoff, applied only to the `update-inventory` git pull and clone (3 attempts each)

**Environment variables and flags**:

- `DOTFILES_RUN_DEBUG`: enables debug output only when set to `true` (case-insensitive)
- `-d/--debug`: global flag with the same effect; it goes before the command (`python3 run.py -d doctor`). `--no-debug`
  overrides `DOTFILES_RUN_DEBUG=true`
- `DOTFILES_INVENTORY_REPO_URL`: Override inventory repo URL
- `NO_COLOR`: any non-empty value strips the ANSI styling from the output
- `DOTFILES_UV_VERBOSE` / `--uv-verbose`: parsed like the debug flag; when on, `RUST_LOG=uv=debug` is added to the
  environment of every subprocess `run.py` starts

## Docker Stack (NAS)

Media server stack defined by `services/compose.base.yml` plus one `services/<name>/compose.yml` per service. The
`services` role, CI, and `run.py nas-deploy` sync them to `~/docker/` and run `deploy.sh`:

**Services**:

- **Media**: Plex, Jellyfin, Radarr (movies), Sonarr (TV), Bazarr (subtitles), Transmission (torrents), Prowlarr (indexer), Flaresolverr
- **Network**: Caddy (reverse proxy: Tailscale HTTPS routes and plain-HTTP `.local` hostnames), PiHole (DNS/ad-blocking; disabled)
- **Dashboard**: Glance (status page), Homarr (launchboard)
- **Photos**: Immich (server, machine learning, Postgres, Valkey; library in `/storage/media/immich`)
- **Files**: FileBrowser Quantum (read-only web view of `/storage`), copyparty (uploads to `/storage/media/copyparty`)
- **Support**: medialink (hardlinks completed downloads into the Plex/Jellyfin library trees)
- **Home automation**: Home Assistant runs as a libvirt VM provisioned by `vms/haos/` scripts; its container definition
  is disabled. The VM's hand-editable YAML is tracked in `services/homeassistant/config/` and synced with `run.py ha-pull` /
  `ha-push` over SSH (not part of the Ansible flow)

**Disabling a service**: rename its `compose.yml` to `compose.yml.disabled` (`pihole` and `homeassistant` today).
`deploy.sh`, `scripts/nas/deploy-services.sh`, and the CI workflow pick up only directories containing a `compose.yml`.
The repository change stops nothing on the NAS; see [`services/README.md`](../services/README.md).

**Storage paths**: `/storage/media/*` mounted into containers

## Key Configuration Files

- **`.pre-commit-config.yaml`**: Code quality hooks
- **`pyproject.toml`**: Project metadata, uv dependency groups (`dev`, `lint`, `test`), and tool settings (ruff, mypy,
  interrogate, codespell, mdformat, pytest, coverage)
- **`.yamllint.yaml`**: YAML linting rules
- **`.ansible-lint.yaml`**: Ansible best practices
- **`.ansible-lint-ignore`**: ansible-lint findings accepted on purpose, each with its reason
- **`ansible.cfg`**: Ansible defaults (`roles_path`, `vault_password_file`)
- **`vault_password.txt`**: Ansible Vault password (gitignored, create manually)
- **`roles/requirements.yml`**: External Ansible collection dependencies
- **`.github/workflows/{lint,deploy,leaks,update-dependencies,update-gitignore}.yml`**: CI: lint and tests, service
  deploys, leak scanning, scheduled dependency and `.gitignore` update PRs (see [`BUILD.md`](BUILD.md#ci))

## Bootstrap Script Security

- Homebrew installer pinned to an upstream commit URL and checksum-verified before execution (`bootstrap/50-brew.sh`)
- To update, put a commit SHA from the upstream history of `install.sh` in the URL, then take the SHA-256 of that exact
  URL: `curl -fsSL https://raw.githubusercontent.com/Homebrew/install/<commit-sha>/install.sh | shasum -a 256`
