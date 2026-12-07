[Project Root](../../README.md) > **Dotfiles Tools**

# Dotfiles Tools

Helper tools for the layered dev-environment engine: `render.py` (settings files) and `markedit_sync.py` (MarkEdit's
app-container config).

## render.py

Renders JSON settings files from per-layer fragments. Each layer (the base repo first, then each overlay registered via
`bootstrap/lib.sh`) may provide `render/<target>.json`. Fragments deep-merge in layer order into a **real file** at the
target's path; a drift guard refuses to overwrite edits made in the app since the last render.

### Targets

| Target   | OS         | Rendered file                                           |
| -------- | ---------- | ------------------------------------------------------- |
| `claude` | all        | `~/.claude/settings.json`                               |
| `vscode` | macOS only | `~/Library/Application Support/Code/User/settings.json` |

A target for which no layer provides a fragment is skipped. `stow.sh` refuses any package that provides a target path
(or a path above one), reading the list from `render.py --list-targets` so the table above has one source of truth.

On an OS a target does not apply to, a default run skips it and naming it explicitly exits 2; `--list-targets` still
prints every target, so stow ownership is OS-independent. `DOTFILES_OS` (`darwin` or `linux`) overrides OS detection,
like `dotfiles_os` in `bootstrap/lib.sh`.

### Merge semantics

| Value type | Rule                                                                 |
| ---------- | -------------------------------------------------------------------- |
| Objects    | Deep-merge                                                           |
| Arrays     | Concatenate, de-duplicating by canonical JSON while preserving order |
| Scalars    | Later layer wins                                                     |
| `null`     | In a later layer, deletes the key                                    |

Output is deterministic: sorted keys, 2-space indent, trailing newline.

### `$unmanaged`

A fragment's top-level `"$unmanaged"` is a list of top-level key names owned by the app or an installer. The lists merge
across layers. Those keys are never written from fragments, are preserved from the live file on render, and are ignored
by drift and `--check` comparison. A key that a fragment sets but that is also listed in `$unmanaged` is dropped from
the render with a warning on stderr.

### Drift guard

The last managed render is stored as `${XDG_STATE_HOME:-~/.local/state}/dotfiles/render/<target>.json`. A missing state
file is treated as absent silently (the normal first-render case); an empty, corrupt, unreadable, or non-object one is
treated as absent with a warning on stderr, so it can never wedge a render. Drift means the live managed content differs
from **both** the stored last render and the new render. A drifted target is refused (with a diff on stderr) unless
`--force` is given, which first copies the live file to `~/.dotfiles-backup/<YYYYmmdd-HHMMSS>/<path relative to HOME>`
(directories `0700`, files `0600`; no backup is made when there is no drift). A live file that is not valid JSON, or is
valid JSON but not an object, is refused with a matching message. A pre-existing file equal to the new render is adopted
without `--force`.

### Writes

The target and its state file are written atomically through a temp file in the same directory followed by a replace. An
existing target's mode is preserved; the state file is always written 0600, which also repairs an unreadable one. A
symlink at the target is replaced by a real file (the symlink's target is never written); the former link destination is
reported and the mode of the link's target is inherited when it exists.

All requested targets are composed and validated before any is written: one malformed fragment exits `2` with nothing
rendered.

### Usage

```
render.py [TARGET…] [--diff | --check | --list-targets] [--force] [--repo PATH] [-v]
```

| Flag             | Effect                                                                                         |
| ---------------- | ---------------------------------------------------------------------------------------------- |
| `--diff`         | Show live-vs-rendered differences; write nothing                                               |
| `--check`        | Exit 1 if a target is out of sync; write nothing                                               |
| `--list-targets` | Print each target's path relative to HOME, one per line (read by `stow.sh`); read nothing else |
| `--force`        | Overwrite in-app edits (live file is backed up first)                                          |
| `--repo`         | Base repository root (default: the repo containing this script)                                |
| `-v`             | Report skipped and already-current targets                                                     |

Exit codes: `0` ok / in sync, `1` drift refused or out of sync (the maximum across targets), `2` configuration or I/O
error (bad fragment, unknown target, missing overlay, unreadable or unwritable path, bash unavailable).

### Worked example

Base `render/claude.json`:

```json
{
  "theme": "dark",
  "permissions": {
    "allow": [
      "Read",
      "Grep"
    ]
  },
  "$unmanaged": [
    "installMethod"
  ]
}
```

Overlay `render/claude.json`:

```json
{
  "theme": null,
  "permissions": {
    "allow": [
      "Grep",
      "Bash(ls:*)"
    ]
  },
  "env": {
    "EXAMPLE": "1"
  }
}
```

Rendered `~/.claude/settings.json` (an existing `installMethod` key in the live file is carried over untouched):

```json
{
  "env": {
    "EXAMPLE": "1"
  },
  "permissions": {
    "allow": [
      "Read",
      "Grep",
      "Bash(ls:*)"
    ]
  }
}
```

## markedit_sync.py

Copies MarkEdit's hand-written configuration between [`app-containers/markedit/`](../../app-containers/README.md) and
the app's sandboxed container (`~/Library/Containers/app.cyan.markedit/Data/Documents/`). Stow cannot manage these
files: the sandbox ignores a symlink that leaves the container, so the app reads defaults and its writes never reach the
link.

```
markedit_sync.py {push,pull} [--dry-run] [--force] [--repo PATH] [--container PATH] [-v]
```

| Command | Effect                                                                                                          |
| ------- | --------------------------------------------------------------------------------------------------------------- |
| `push`  | Repo to container. A differing container file is first backed up to `~/.dotfiles-backup/<timestamp>/`           |
| `pull`  | Container to repo; review with `git diff`. Refuses to overwrite repo files with uncommitted changes (`--force`) |

| Flag          | Effect                                                          |
| ------------- | --------------------------------------------------------------- |
| `--dry-run`   | Report what would change; write nothing                         |
| `--force`     | `pull` only: overwrite repo files that have uncommitted changes |
| `--repo`      | Repository root (default: the repo containing this script)      |
| `--container` | The `Documents` directory (default: MarkEdit's app container)   |
| `-v`          | Report when nothing needs to change                             |

A symlink at a `push` destination (left by the retired stow package) is replaced by a real file; the link's target is
never written. A container that does not exist yet (MarkEdit never launched) is a warning for `push` and an error for
`pull`. Only `settings.json`, `pandoc.yaml`, `statistics-rules.json`, `editor.css`, and `editor.js` are tracked;
`extensions.json` is install state the app rewrites, and `scripts/` holds downloaded extension bundles.

Exit codes: `0` ok, `1` `pull` refused (uncommitted repo changes), `2` missing container (`pull`) or I/O error. The
[`98-markedit`](../../bootstrap/README.md) bootstrap stage runs `push`; `run.py markedit-push` and `markedit-pull` wrap
the two commands.
