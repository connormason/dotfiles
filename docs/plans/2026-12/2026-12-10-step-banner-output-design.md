# `run.py` output: step banners instead of indented child output

Port of a console-output restyle first made in a sibling project's `manage.py` tooling. The rationale: indenting a
child's byte stream cannot be done correctly for cursor-addressed output such as uv's progress bar, so each step prints
a `banner()` heading and the child inherits stdio; the generated Makefile `help` is restyled to match. This document
records the design as it applies to this repository.

## Differences from the sibling project

- **Structure.** The change lands in the `cli/` package instead of one `manage.py`: `banner` in `cli/utils/styling.py`,
  `shell_command` / `tee_command` / `pty_window_size` in `cli/utils/shell.py`, `display_width` in
  `cli/utils/formatting.py`, the Makefile constants in `cli/infra/config.py`, and the call sites in `cli/commands/`.
- **`tee` has a caller.** `update-inventory` runs `git pull` / `git clone` through `shell_command`, and on failure
  `handle_command_error` -> `detect_ssh_error` scans the child's output for SSH problems. With inherited stdio that
  output would be `None` (and `detect_ssh_error` would crash on `None.decode()`), so both calls use `tee=True`; they
  keep the pty they always had, minus the re-indenting.
- **`tee` keeps `timeout`.** The old pty branch here already enforced a timeout with `select()`; `tee_command` keeps
  that loop, so `timeout=` works in all three modes. The inherited and captured modes use `subprocess.run(timeout=...)`
  and print the same "timed out" message.
- **Fewer pty children than before.** `uv_sync` and `uv_lock` defaulted to `indent=0`, which routed them through the pty
  branch even though nothing was indented. Every such call is now inherited, which is what fixes the uv progress bar.
- **Interactive children.** No caller depended on the pty for prompts: the one place that needs stdin (`prune-branches`)
  already ran with inherited stdio, and inherited stdio is strictly better for `ansible`, `ssh`, `brew` and `sudo` than
  a pty whose slave end replaced stdin.
- **Makefile `help`.** Groups here are Setup & Environment, Bootstrap & Deploy, Dotfiles, Inventory, Tool Installation,
  Hooks, Testing, Static Analysis, Dependencies and Utilities. Emojis come from the status table of the global
  script-style rule (💾, 📦, 💿, 🔎, 🖥) and this repo's `scripts/STYLE-GUIDE.md` (🔗, 🕝, 🔧, 🔒); 🔐 (Inventory: the vault) and
  🏠 (header box) are new. 🖥 takes two trailing spaces because it renders one column wide. A group missing from
  `MAKEFILE_GROUP_EMOJIS` renders with a plain heading.
- **A latent `help` bug is fixed on the way.** A description containing `$VISUAL / $EDITOR` (the `config` command) was
  echoed unescaped, so make and then the shell expanded the variables and `make help` printed "ISUAL / DITOR" (or the
  user's editor). `escape_for_make_echo()` now escapes `$`, backticks, quotes and backslashes for both.

## Call-site migration

| Command                                                                 | Change                                                                                                              |
| ----------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| `install`, `dev`                                                        | 📦 banner (active venv), 💾 / 📦 banners from `ensure_venv`, 💿 hooks banner; blank line before "Environment ready" |
| `install-hooks`, `prepare-hooks`, `uninstall-hooks`, `run-hooks`, `pre` | one banner each                                                                                                     |
| `lock`, `lock-check`, `lock-upgrade`, `lock-sync`                       | 🔒 / 🔎 / ⏬ banners, then the 📦 "derived files" banner; `lock-check` outcome after a blank line                   |
| `test*`                                                                 | 🖥 banner, modifier lines directly beneath it (unindented), then pytest                                              |
| `docs-audit`                                                            | 🔎 banner (omitted under `--json`, which must stay machine-readable)                                                |
| `diagnose`                                                              | 🔧 banner                                                                                                           |
| `doctor --fix`                                                          | 🔧 banner per repair, blank line before the re-check results                                                        |
| `track-claude`                                                          | 🔗 restow banner                                                                                                    |
| `update-inventory`                                                      | 🔄 banner; `git pull` / `git clone` use `tee=True`; reset warning unindented; blank line before the outcome         |
| `nas-provision`                                                         | 📦 collections banner, 🔧 playbook banner; blank line before the collection-failure warning                         |
| `nas-deploy`                                                            | 📦 banner naming the service                                                                                        |
| `ensure_uv` / `run_installer`                                           | 💿 banner for the installer; blank line before "installed successfully"                                             |

Left unchanged on purpose: `status`, `clean`, `shell`, `makefile`, `ha-pull`, `ha-push`, `inventory-*`, `vault-*`
(static status or captured output, nothing to protect); `bootstrap` (`--list` output is machine-readable and
`bootstrap.sh` prints its own stage headings); `stow`, `render`, `markedit-*`, `install-uv`, `install-hatch` (the
scripts print their own headings); `config` (opens an editor), `medialink` (a pass-through to a remote tool),
`prune-branches` (interactive script with its own output).

## Verification

Unit suite including `tests/unit/cli/commands/test_banners.py` (an AST walk proves no child-running helper receives
`indent`) and the Makefile drift test; live runs with `COLUMNS=60 NO_COLOR=true` piped through `cat -A` to check rule
width, banner / child ordering and the absence of carriage returns. The in-place progress-bar redraw can only be
confirmed in a real terminal.
