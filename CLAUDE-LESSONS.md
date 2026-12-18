# Lessons Learned

Patterns and corrections captured during development to prevent repeated mistakes. Append new lessons here.

## Format

Each lesson follows this pattern:

- **Context**: What was happening
- **Mistake**: What went wrong
- **Rule**: The rule to prevent recurrence

---

## Lessons

### Keep this repo's Claude config self-contained — don't assume global `~/.claude` exists

- **Context**: Porting Claude Code infra from the work `~/dotfiles` repo into this personal repo. The work repo's
  `.claude/rules/*.md` are thin "deltas" that inherit a global baseline at `~/.claude/rules/`.
- **Mistake**: Wrote the personal repo's rule files the same way — as deltas that reference `~/.claude/rules/`. But this
  repo cannot guarantee the global `~/.claude` configuration is present (it is only reliably set up alongside the work
  dotfiles), so the "inherited" baseline could be missing entirely, leaving the rules referencing nothing.
- **Rule**: Everything under this repo's `.claude/` (and `.ctx/`, `CLAUDE.md`) must stand on its own. Rule files carry
  the full guidance rather than deferring to a global baseline; agents and skills reference only in-repo artifacts. If
  the global config is later guaranteed for personal use, rules may optionally be slimmed back to deltas.

### A dry run cannot see competing install channels — probe the real machine before declaring a cask

- **Context**: Phase B, first real bootstrap of the personal MacBook. `profiles/personal-mac/bootstrap/Brewfile`
  declared `cask "claude-code"`.
- **Mistake**: The dry run passed, but an npm global install already owned `/opt/homebrew/bin/claude` and a stale native
  install sat in `~/.local/bin`. The cask failed with "already a Binary" and stopped `50-brew`. The same run hit three
  other machine-state surprises a dry run cannot predict (untrusted taps, a disabled upstream cask, a TCC-protected app
  container).
- **Rule**: When a Brewfile entry names a tool with several install channels (npm, native installer, cask), check
  `which -a <tool>` and the other channels on the target machine before the first real run, and record which channel is
  authoritative. Treat the first real run on a new machine as an experiment: read every log, not just the final summary.

### A regression test must fail against the old code, and for the stated reason

- **Context**: Fixing `run.py` `shell_command` (`return` inside `finally`). The first draft test passed against the
  unfixed code.
- **Mistake**: That test asserted an exception propagated, but closing the pty master sends SIGHUP to the child, so the
  swallow path was effectively unreachable and the test passed for the wrong reason. Running the draft against the old
  code, plus a probe script, exposed the larger defect: the streaming path never enforced `timeout` at all.
- **Rule**: Run a new regression test against the unfixed code and confirm it fails with the expected message before
  writing the fix. For time-based behavior, assert on elapsed time, not only on the exception or return value.

### The edit-time ruff hook rewrites Python mid-refactor — add imports with their first use

- **Context**: Migrating `run.py` from the `@command` decorator to `Command` classes in several sequential edits. The
  project `PostToolUse` hook runs `ruff check --fix-only` on every edited `.py` file.
- **Mistake**: Added the new imports (`abc`, `enum`, `ClassVar`, `Sequence`, `traceback`) in their own edit ahead of the
  code using them; the hook deleted them as unused (F401). Worse, while `abc` was briefly missing, B027 stopped firing
  on the intentional no-op `Command.add_arguments`, so the hook also stripped its now-"unused" `# noqa: B027` (RUF100).
- **Rule**: In multi-step Python refactors, add an import in the same edit as (or after) its first use, and after any
  edit that leaves the file temporarily broken, re-check that `noqa` comments and imports survived before moving on.

### Hand-maintained inventories in docs drift: guard each with a test

- **Context**: READMEs and `.ctx/` files list stages, packages, roles, containers, and `run.py` commands.
  `tests/unit/test_docs_consistency.py` already cites this lesson in its docstring, but it was never written down.
- **Mistake**: After NAS sub-projects 1-3 the root README still listed retired roles, five registered commands were
  missing from the reference, and `--tags docker` was documented as the way to update the stack.
- **Rule**: When a doc enumerates something the code defines, add a parse-the-table test beside it (and a "parsed zero
  rows" companion). Add the guard in the same change that adds the inventory.

### String-matching Ansible YAML is not verification: run the role

- **Context**: NAS sub-project 3 added per-service secret rendering. Unit tests that read the role's YAML passed.
- **Mistake**: Two real bugs shipped past them: `lookup('fileglob', '.../*/env.j2')` matched nothing (so no secret was
  rendered) and a template used a variable another role defines.
- **Rule**: Exercise role tasks against localhost with `ansible-playbook` and assert on the result
  (`tests/unit/test_services_role.py`). Structural tests only pin wiring, never behavior.

### `--check --diff` of a template prints the old file

- **Context**: A secrets template whose target already holds secrets, run with `--check --diff`.
- **Mistake**: Check mode diffs the current file against the new one, so it prints the existing secret values.
- **Rule**: Set `diff: false` on any task whose target holds secrets, and `no_log` where values could print.

### A tag on `include_role` selects only the include

- **Context**: Every role include in the NAS play carried `configfile`, and `playbooks/README.md` said
  `--tags configfile` ran the whole stow engine.
- **Mistake**: Tasks inside an included role see only its `apply:` tags plus their own, so a tag nothing inside the role
  carries selects the include and nothing else. Only three tasks carried `configfile`.
- **Rule**: Every tag on an include must be the apply tag or be carried by a task in the role
  (`tests/unit/test_nas_playbook.py::TestPlaybookTags`). Prove tag semantics with a real run before documenting them.

### Claude Code hooks read tool data from stdin JSON, not from environment variables

- **Context**: The project `.claude/settings.json` hooks (vault/inventory edit guard, ruff on `.py`, yamllint on YAML)
  read `$CLAUDE_TOOL_ARG_FILE_PATH`. An automation review noticed that no other hook on the machine used it.
- **Mistake**: Claude Code exports no such variable. The documented contract is a JSON payload on stdin
  (`tool_input.file_path`, always absolute for Write and Edit), plus `CLAUDE_PROJECT_DIR`. Every hook therefore saw an
  empty path and silently did nothing, including the guard protecting `vault_password.txt`. Nothing failed, because each
  command ended in `exit 0`.
- **Rule**: Write hooks as scripts under `.claude/hooks/` that parse stdin with `jq`, and cover them with
  `tests/unit/claude/test_project_hooks.py`, which feeds real payloads. A PostToolUse hook can only reach Claude by
  exiting 2 with the message on stderr. A security guard must prove it blocks (exit 2) for a protected path, not merely
  that it exits 0 for others.

### A runbook step must be runnable at the point it appears, and its filters must be anchored

- **Context**: Handing over the before/after-merge commands for the SMART and ZED PR, then reading the output of the
  baseline commands the user ran on the NAS.
- **Mistake**: The pre-merge baseline called `smartctl`, which the PR itself installs, so the first step failed with
  "command not found". A later `dmesg | grep -E 'sde|ata[0-9]+'` matched "dre**sde**n" (a USB vendor name) and, with
  `tail`, buried the real disk errors. The first draft of `smartd.conf` also passed ATA-only directives (`-o on`) to a
  scan that covers WD disks and an NVMe root disk, and the audit's disk list had omitted the NVMe root disk entirely.
- **Rule**: Before giving a command sequence, check each tool exists at that step (what installs it, and when). Anchor
  device-name filters (`\bsde\b`, `\[sde\]`) and list devices with `lsblk` rather than from memory. Check directives
  against the manual for every device type the scan reaches, and enumerate every disk, including the boot disk.

### Re-check the live layout before designing on a plan's premise

- **Context**: The audit plan and the sanoid/ZFS role docs said the pool was "a single dataset today". Designing the
  restic backup, `zfs list` showed `storage/backups` as its own dataset.
- **Mistake**: The interim sanoid policy covers `[storage]` with `recursive = no`, so `storage/backups` (one of the two
  backup sources) had no snapshots at all. A backup reading "the latest sanoid snapshot" would have found nothing there.
- **Rule**: Before building on a statement about the live system, run the read-only command that proves it (`zfs list`,
  `lsblk`, `ss`). The backup job takes its own recursive snapshot instead of depending on another job's policy.

### Verify with the suite CI runs, and regenerate the golden link set when adding a stow package

- **Context**: Shipping the `ghtools` stow package (`gh-labels`). The plan's verification step and my own "all green"
  report ran `tests/unit` only. CI and the user's local run execute the whole suite.
- **Mistake**: `tests/integration/test_os_layout.py` stows the base layer into an empty `HOME` and compares the symlinks
  with `tests/fixtures/os_layout/darwin-links.txt` (the Linux test derives its set from the same file). The new package
  added `.config/gh-labels/labels.toml` and `.local/bin/gh-labels`, so three integration tests failed. The `yazi`
  package PR had already updated this file, which was the precedent to find before claiming the branch was green.
- **Rule**: Before reporting a branch green, run the same command CI runs (`uv run pytest`), not a hand-picked
  subdirectory. When a change adds or removes a stow package, regenerate the golden file on macOS with
  `DOTFILES_UPDATE_GOLDEN=1 uv run pytest tests/integration/test_os_layout.py::TestDarwinLayout::test_darwin_links_match_golden`
  and check that `git diff` shows only the intended paths.

### A sandboxed app cannot follow a symlink out of its container, and a one-off check proves little

- **Context**: Tracking MarkEdit's config (`~/Library/Containers/app.cyan.markedit/Data/Documents/`) as a stow package
  linked the files into the container. The user confirmed "everything is working" after launching the app once.
- **Mistake**: The sandbox ignores a link whose target lies outside the container. MarkEdit read defaults, showed no
  extensions, and its installs never reached the linked `extensions.json`. The first launch had worked only because the
  app still held its old settings in memory. The PR also merged with red CI: only `tests/unit` had been run, and the
  `darwin-links.txt` golden file was never regenerated (the lesson above, repeated).
- **Rule**: For an app whose data lives under `~/Library/Containers/`, do not symlink: copy the files in and out (see
  `app-containers/` and `scripts/dotfiles/markedit_sync.py`). Verify a link-based setup by relaunching the app and
  changing a setting through its UI, not by checking that it starts. Run `uv run pytest` (the CI command) before
  reporting a branch green.

### Removing the pty from a child changes what its failure carries: `stderr` becomes `None`

- **Context**: Replacing `shell_command`'s indenting pty with inherited stdio (step banners). `update-inventory` ran
  `git pull` / `git clone` with `indent=3`, so the pty branch handed `ShellCommandError` the child's whole output as
  `stderr`.
- **Mistake**: Dropping `indent=` is a mechanical edit at every call site, but an inherited child's failure has
  `stderr=None`. `handle_command_error` -> `detect_ssh_error` calls `e.stderr.decode()`, so the SSH diagnosis would have
  crashed on exactly the failure it exists for.
- **Rule**: Before removing a call's output mode, grep what reads the result or exception (`.stdout`, `.stderr`,
  `handle_command_error`). A caller that parses output keeps live progress with `tee=True`; do not rely on a green test
  suite, since the fakes return canned `CompletedProcess` objects.

### A registry client that passes its unit tests can still report "up to date" from a truncated or empty reply

- **Context**: Building `run.py nas-outdated` (`cli/utils/registry.py`): anonymous registry v2 reads for tag lists and
  digests, compared against the images pinned in `services/`.
- **Mistake**: The first run against real registries showed every digest lookup failing and Immich as "current" while
  Renovate saw v4.0.0. Registries return header names in different cases (HTTP/2 lowercases them), so a case-sensitive
  `Docker-Content-Digest` / `Link` lookup found nothing and pagination stopped after one page. Fixing that exposed a
  second silent failure: a capped page loop returned the first 25,000 of Immich's per-commit ghcr.io tags, and `v4.0.0`
  sat beyond the cut. ghcr.io lists in push order and accepts only an existing tag as the `last` cursor, so the
  "continue from a lexical prefix" shortcut returned nothing at all.
- **Rule**: A tool whose answer is "nothing is newer" must treat an incomplete read as an error, never as that answer:
  raise on truncation, then fall back deliberately. Check such a tool against the real service and cross-check one
  result against an independent implementation (here a local `renovate --platform=local --dry-run=lookup` run) before
  trusting it; scripted fakes encode what the author already believes about the protocol.
