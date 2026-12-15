---
name: new-stow-package
description: Scaffold a new GNU Stow package under `stow/` (or an overlay's `stow/`) following this repo's conventions — $HOME-mirrored layout, auto-discovery by `stow.sh`, optional `.dotfiles-os` marker, the `stow/README.md` package table, and `TOOL_CONFIGS`. Use when adding configuration for a new tool to the dotfiles repo.
disable-model-invocation: true
argument-hint: <package-name>
---

# New Stow Package

Adds one package to the layered stow engine. A package is a directory whose internal layout **mirrors `$HOME`**:
`stow/<pkg>/.config/foo/bar.conf` deploys to `~/.config/foo/bar.conf`. `stow.sh` discovers every directory under
`<layer>/stow/` (the repo root, then each overlay in the registry), so there is no package list to edit. The procedure
mirrors "Adding a New Dotfile (macOS)" in `.ctx/CONVENTIONS.md`; the guardrails are
`tests/unit/test_docs_consistency.py` (package table vs directories) and the ownership checks in `stow.sh`.

`$ARGUMENTS` is the package name. Ask for whatever is missing before writing files.

## Inputs to confirm with the user

1. **Package name** (the tool, e.g. `alacritty`) → `stow/<name>/`. Names are unique across every layer.
2. **Config file paths**, each as its `$HOME`-relative location (this dictates the in-package layout).
3. **Layer**: the base repo (`stow/`) for anything every machine should get; an overlay under `profiles/<name>/stow/`
   for a single machine or role.
4. **OS scope**: all OSes (default, which includes the NAS), or one OS only.
5. **Shell integration?** A tool that needs shell setup carries its own `.config/zsh/conf.d/NN-<tool>.zsh` snippet.

## Procedure

1. Create `stow/<name>/` and place each file at its `$HOME`-mirrored path. Do not invent a flat layout.
2. If the package applies to one OS only, add a `.dotfiles-os` file at the package root listing the OS ids (`darwin`,
   `linux`), one per line (`#` comments allowed). Without it the package links everywhere, the NAS included. Pair
   OS-specific variants as `<tool>-darwin` and `<tool>-linux`; they may provide the same path.
3. Shell snippets go in `stow/<name>/.config/zsh/conf.d/NN-<tool>.zsh`; pick `NN` from the numbers already used in
   `stow/README.md` so the sort order is right (`ls stow/*/.config/zsh/conf.d/`).
4. Files an app rewrites at runtime (settings JSON) do not belong in a package: `stow.sh` refuses any package that
   provides a render target. Use `render/<target>.json` fragments and `scripts/dotfiles/render.py` instead.
5. Add the package's row to the table in `stow/README.md` (`Package`, what it provides, and its zsh snippets), in
   alphabetical order. `tests/unit/test_docs_consistency.py` fails when the table and the directories disagree.
6. Register the main file under its tool name in `TOOL_CONFIGS` in `cli/infra/config.py` so
   `python3 run.py config <tool>` opens it (`--list` shows the names taken); a unit test fails when a registered file is
   missing.
7. Preview, then apply: `./stow.sh -n <name>`, then `./stow.sh <name>`. Confirm the expected symlinks exist and that no
   runtime-state files were pulled into the repo.
8. Run the docs consistency tests: `uv run pytest tests/unit/test_docs_consistency.py -q`.

## Rules

- **Mirror `$HOME` exactly** — the in-package path *is* the deploy path.
- **No folding decision to make.** `stow.sh` always passes `--no-folding`, so `$HOME` directories stay real and apps'
  runtime writes never land inside the repository.
- **One owner per path.** No two packages may provide the same `$HOME`-relative path, or a file where another has a
  directory; `stow.sh` checks this before it links anything. Use `.dotfiles-os` to split an OS-specific path.
- **Never stow secrets or machine-specific state.** Those stay gitignored or in the inventory, never in a package. The
  repository is public: no hostnames, tokens, or employer-specific values (the leak-check hooks enforce this).
- **Format any README you touch** with `uv run mdformat <files>` (line width 120); never `ruff format`.
- **Preview first** with `./stow.sh -n <name>`. `bootstrap/95-dotfiles.sh` runs `./stow.sh --backup-conflicts` with no
  arguments and links every package from every layer.
