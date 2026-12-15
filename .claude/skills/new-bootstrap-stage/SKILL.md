---
name: new-bootstrap-stage
description: Scaffold a new numbered bootstrap provisioning stage (`bootstrap/NN-name.sh` in the base, or `<overlay>/bootstrap/NN-name.sh`) following this repo's conventions — strict mode, lib.sh sourcing, OS gating, idempotency guards, dry-run-safe mutations, the change ledger — and update the stage table in `bootstrap/README.md`. Use when adding a provisioning step to the bootstrap flow.
disable-model-invocation: true
argument-hint: <stage-name> [NN]
---

# New Bootstrap Stage

Adds one numbered stage to the layered bootstrap driver. The driver discovers `<layer>/bootstrap/NN-*.sh` in the repo
root and in every overlay in the registry, merges them, sorts by name, and runs each as its own process. The filename
alone registers a stage and its number sets run order; there is no manifest to edit. The contract (exported variables,
overlay rules) is in `bootstrap/README.md`.

`$ARGUMENTS` is the stage name, optionally followed by a number. Ask for whatever is missing before writing files.

## Inputs to confirm with the user

1. **Stage name** (kebab-case, e.g. `fonts`) → `NN-<name>.sh`.
2. **Layer**: the base (`bootstrap/`) for steps every machine takes, or an overlay (`profiles/<name>/bootstrap/`) for a
   single machine or role.
3. **Number** (`NN`, two digits). **A two-digit number may be used only once across all layers; a repeat is fatal at
   driver start** (the base `98-markedit` once collided with an overlay's 98 stage). Run `bootstrap/bootstrap.sh --list`
   with the overlays registered to see every number in use, then pick a free one that orders the stage correctly: after
   `50-brew` if it needs Homebrew tools, after `90-python` if it needs the repo venv or uv tools, after `95-dotfiles` if
   it needs stowed files, after `97-render` if it needs rendered settings.
4. **OS scope**: all OSes, or macOS/Linux only. Linux here is the NAS, where the engine never runs `apt` or `sudo`.
5. **One-line description** for the stage table.

## Procedure

1. Read `bootstrap/lib.sh` for the helpers that exist (it is the source of truth) and one comparable stage
   (`bootstrap/98-markedit.sh` is a short, complete example with dry-run handling and `note_change`).
2. Create the stage from the template below and `chmod +x` it.
3. Base stages: add a row to the "Stages" table in `bootstrap/README.md`, in run order.
   `tests/unit/test_docs_consistency.py` fails when the table and the `NN-*.sh` files disagree. Overlay stages: list the
   stage in that overlay's own README instead.
4. Manifest fragments (`Brewfile`, `uv-tools.txt`, `vscode-extensions.txt`, `repos.txt`) are not stages: add a line to
   the right file and let the existing stage read it (`manifest_files NAME` enumerates every layer's copy).
5. Validate: `bash -n <stage>`, `shellcheck <stage>`, `shfmt -d <stage>`, then dry-run it:
   `bootstrap/bootstrap.sh --only NN-<name> --dry-run`. Both `/bin/bash` (3.2 on macOS) and the PATH bash must work: run
   the driver as `/bin/bash bootstrap/bootstrap.sh ...` too.
6. Add a unit test under `tests/unit/bootstrap/` (base) or `tests/unit/profiles/` (overlay); `test_stage_changes.py`
   shows how a stage is run in an isolated HOME and how its `note_change` entries are asserted.

## Template

```bash
#!/usr/bin/env bash
# NN-<name>: <one-line description>.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh disable=SC1091
source "$HERE/lib.sh"
require_os darwin   # omit for a stage that applies everywhere

# <Probe current state with read-only commands; these correctly bypass `run`.>
if have <tool> && <already-provisioned-check>; then
    log "<name>: already provisioned"
else
    log "<name>: provisioning"
    # Every mutation goes through `run` (honors --dry-run) or `try` (best-effort, non-fatal).
    run <mutating-command>
    note_change "<name>: <what changed>"
fi
```

An overlay stage lives outside this repository, so it sources the helpers through the exported base root instead:
`source "$DOTFILES_REPO/bootstrap/lib.sh"` (`DOTFILES_LAYER` is the stage's own layer root).

## Rules — idempotency and dry-run safety are non-negotiable

- **Strict mode and sourcing**: start with `#!/usr/bin/env bash`, `set -euo pipefail`, and the `lib.sh` sourcing
  preamble above. The driver runs each stage under the bash that runs the driver, so write for bash 3.2 (no associative
  arrays, `mapfile`, or `${var,,}`; use `${arr[@]+"${arr[@]}"}` for possibly-empty arrays under `set -u`).
- **Idempotent**: guard every mutation so a re-run is a no-op (`have`, `[ -e ]`, `[ -L ]`, `brew list`, `grep -q` before
  appending). Re-running on a provisioned host must record no changes.
- **Dry-run safe**: route every state-changing command through `run` (or `try` for non-critical ones). A raw
  `brew install`, `defaults write`, `git clone`, `ln`, `cp`, `rm`, or redirect into a file executes even under
  `--dry-run`. Read-only probes bypass `run`. Under `--dry-run` a stage must not write anything, so a command whose
  output you need cannot go through `run`; follow `98-markedit` and run a read-only preview instead.
- **Record changes**: call `note_change` for each mutation the stage makes or, under `--dry-run`, would make. The run
  summary prints them and ends with `bootstrap: changes=N`, the signal for unattended NAS runs. Never append to the
  ledger file directly. Preview-only stages say so in the stage table.
- **Helpers, not raw I/O**: `log`/`warn`/`die` for output and exit; `die` for fatal failures, `try`/`warn` for optional
  ones. Name the recovery command in a fatal message (`re-run --from NN-<name>`).
- **Never `prime_sudo`** in a stage: the driver primes sudo once (macOS only). Do not assume an earlier stage's `PATH`
  or env changes persist, since each stage is its own process; sourcing `lib.sh` already runs `ensure_brew_on_path`.
- **OS gating**: `require_os` right after sourcing `lib.sh` for single-OS stages. On Linux never call `apt` or `sudo`;
  `00-preflight` checks the system commands instead.
- **Public repo**: no hostnames, tokens, or employer-specific values in a stage or its manifests; the leak-check hooks
  enforce this.
