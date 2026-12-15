[Project Root](../../README.md) > **Dotfiles Tools**

# Dotfiles Tools

Helper tools for the layered dev-environment engine: `render.py` (settings files), `markedit_sync.py` (MarkEdit's
app-container config), `rollback.sh` (undo a stow run), and `snapshot.py` (record and diff the managed state of
`$HOME`).

<!-- mdformat-toc start --slug=github --maxlevel=3 --minlevel=2 -->

- [render.py](#renderpy)
  - [Targets](#targets)
  - [Merge semantics](#merge-semantics)
  - [`$unmanaged`](#unmanaged)
  - [Drift guard](#drift-guard)
  - [Writes](#writes)
  - [Usage](#usage)
  - [Worked example](#worked-example)
- [markedit_sync.py](#markedit_syncpy)
- [rollback.sh](#rollbacksh)
- [snapshot.py](#snapshotpy)
  - [What a snapshot records](#what-a-snapshot-records)
  - [Redaction](#redaction)
  - [Known limits](#known-limits)
  - [Snapshot usage](#snapshot-usage)
  - [Typical workflows](#typical-workflows)

<!-- mdformat-toc end -->

## render.py<a name="renderpy"></a>

Renders JSON settings files from per-layer fragments. Each layer (the base repo first, then each overlay registered via
`bootstrap/lib.sh`) may provide `render/<target>.json`. Fragments deep-merge in layer order into a **real file** at the
target's path; a drift guard refuses to overwrite edits made in the app since the last render.

### Targets<a name="targets"></a>

| Target   | OS         | Rendered file                                           |
| -------- | ---------- | ------------------------------------------------------- |
| `claude` | all        | `~/.claude/settings.json`                               |
| `vscode` | macOS only | `~/Library/Application Support/Code/User/settings.json` |

A target for which no layer provides a fragment is skipped. `stow.sh` refuses any package that provides a target path
(or a path above one), reading the list from `render.py --list-targets` so the table above has one source of truth.

On an OS a target does not apply to, a default run skips it and naming it explicitly exits 2; `--list-targets` still
prints every target, so stow ownership is OS-independent. `DOTFILES_OS` (`darwin` or `linux`) overrides OS detection,
like `dotfiles_os` in `bootstrap/lib.sh`.

### Merge semantics<a name="merge-semantics"></a>

| Value type | Rule                                                                 |
| ---------- | -------------------------------------------------------------------- |
| Objects    | Deep-merge                                                           |
| Arrays     | Concatenate, de-duplicating by canonical JSON while preserving order |
| Scalars    | Later layer wins                                                     |
| `null`     | In a later layer, deletes the key                                    |

Output is deterministic: sorted keys, 2-space indent, trailing newline.

### `$unmanaged`<a name="unmanaged"></a>

A fragment's top-level `"$unmanaged"` is a list of top-level key names owned by the app or an installer. The lists merge
across layers. Those keys are never written from fragments, are preserved from the live file on render, and are ignored
by drift and `--check` comparison. A key that a fragment sets but that is also listed in `$unmanaged` is dropped from
the render with a warning on stderr.

### Drift guard<a name="drift-guard"></a>

The last managed render is stored as `${XDG_STATE_HOME:-~/.local/state}/dotfiles/render/<target>.json`. A missing state
file is treated as absent silently (the normal first-render case); an empty, corrupt, unreadable, or non-object one is
treated as absent with a warning on stderr, so it can never wedge a render. Drift means the live managed content differs
from **both** the stored last render and the new render. A drifted target is refused (with a diff on stderr) unless
`--force` is given, which first copies the live file to `~/.dotfiles-backup/<YYYYmmdd-HHMMSS>/<path relative to HOME>`
(directories `0700`, files `0600`; no backup is made when there is no drift). A live file that is not valid JSON, or is
valid JSON but not an object, is refused with a matching message. A pre-existing file equal to the new render is adopted
without `--force`.

### Writes<a name="writes"></a>

The target and its state file are written atomically through a temp file in the same directory followed by a replace. An
existing target's mode is preserved; the state file is always written 0600, which also repairs an unreadable one. A
symlink at the target is replaced by a real file (the symlink's target is never written); the former link destination is
reported and the mode of the link's target is inherited when it exists.

All requested targets are composed and validated before any is written: one malformed fragment exits `2` with nothing
rendered.

### Usage<a name="usage"></a>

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

### Worked example<a name="worked-example"></a>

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

## markedit_sync.py<a name="markedit_syncpy"></a>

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

## rollback.sh<a name="rollbacksh"></a>

Undoes a stow run. It unstows packages from any layer (the repo root, then each overlay in the registry), moves rendered
files aside, and puts back the files that `stow.sh --backup-conflicts` displaced. Nothing is deleted: rendered files
move to `~/.dotfiles-backup/rollback-<UTC timestamp>/`, and the backup it restores from is never modified. Pair it with
[`snapshot.py`](snapshot.py) (below) to confirm that the machine is back to a recorded state.

```
rollback.sh [-n|--dry-run] [--unrender] [--unrender-target TARGET]... [--unstow PACKAGE]... [--restore-backup DIR]...
```

| Flag                       | Effect                                                                                                     |
| -------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `--unstow PACKAGE`         | `stow -D` the package from the first layer that provides it; repeatable                                    |
| `--unrender`               | Move every rendered regular file (`render.py --list-targets`) aside after the unstows                      |
| `--unrender-target TARGET` | Limit `--unrender` to the named target (a `$HOME`-relative path as `--list-targets` prints it); repeatable |
| `--restore-backup DIR`     | Copy files from a `~/.dotfiles-backup/<stamp>` directory back to `$HOME` where nothing exists; repeatable  |
| `-n`, `--dry-run`          | List the unstows via `stow -n -v -D` and what would be moved or restored; change nothing                   |

Steps run in a fixed order: unstows, unrender, removal of emptied directories, backup restore. The removal step exists
because `stow.sh` stows with `--no-folding`, so an unstow leaves empty real directories behind; `rmdir` skips any
directory that still has content, and a symlinked directory is never touched.

Everything is validated before anything changes: GNU `stow` must be installed; package names must be non-empty, contain
no `/`, and not start with `-` or `.`; each package must exist in a layer; each `--unrender-target` must be listed by
`render.py --list-targets`; each `--restore-backup` directory must lie strictly inside `~/.dotfiles-backup`. A failure
exits `1` with nothing changed. If a step fails mid-run, the script prints `rollback incomplete` with what was already
unstowed and a retry line, then exits `1`.

An existing path is never overwritten by a restore, and neither is a path below a symlinked directory (`cp` would write
through the link). Use `--unrender-target` to roll back one rendered file (`--unrender-target .claude/settings.json`);
bare `--unrender` moves every rendered file. The overlay registry is read from `DOTFILES_OVERLAYS_FILE` (default
`~/.config/dotfiles/overlays`). Tests:
[`tests/unit/bootstrap/test_rollback.py`](../../tests/unit/bootstrap/test_rollback.py).

## snapshot.py<a name="snapshotpy"></a>

Records and compares the dotfiles-managed state of `$HOME`, so a change to the engine, a stow package, an overlay, or a
bootstrap stage can be checked for side effects and, with [`rollback.sh`](rollback.sh), undone. `snapshot.py` is
stdlib-only; run it through `run.py snapshot` / `run.py snapshot-diff`.

### What a snapshot records<a name="what-a-snapshot-records"></a>

A snapshot is one JSON document whose `entries` map flat `section:key` names to strings.

| Section prefix                                 | Content                                                                                                                                                                                                             |
| ---------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `paths:` / `links:`                            | Mode and SHA-256 of the resolved content of every stow target in every layer, every file `render.py` writes, and fixed extras (including credential-bearing config files; see Redaction); `links:` is informational |
| `secrets:`                                     | `~/.netrc` and `~/.config/gh/hosts.yml`: existence, mode, and size only. Never content or hash (unlike `paths:` files)                                                                                              |
| `PATH` / `FPATH` / `alias:` / `func:` / `env:` | From an interactive `zsh -i`; volatile variables dropped, secret-named variables redacted, embedded credentials in alias and env values scrubbed                                                                    |
| `git:` / `identity:`                           | `git config --list` (system and global scope only) and the `user.name` / `user.email` git selects for each probe remote                                                                                             |
| `ssh:`                                         | Selected `ssh -G` options (`hostname`, `identityfile`, `proxyjump`, ...) for `github.com` by default; values scrubbed                                                                                               |
| `index:`                                       | Registry, index, URL, and CA lines from `.npmrc`, `pip.conf`, `uv.toml`; the result of `npm config get registry`                                                                                                    |
| `json:`                                        | Redacted, flattened `~/.claude/settings.json` and (macOS only) VS Code `settings.json`                                                                                                                              |
| `tools:`                                       | First version line of `git`, `stow`, `uv`, `zsh`; `claude` by resolved binary path only (never executed, see below)                                                                                                 |

Details that decide what a diff means:

- **Layers.** The managed paths follow the engine's layer model. The base layer is the repository containing the script
  (`--repo PATH` selects another checkout); each overlay in the overlays registry (`$DOTFILES_OVERLAYS_FILE`, default
  `${XDG_CONFIG_HOME:-~/.config}/dotfiles/overlays`) follows it. Layers are resolved by `dotfiles_layers` in
  [`bootstrap/lib.sh`](../../bootstrap/lib.sh), the same function `stow.sh` and `render.py` use, so a registry error
  fails the snapshot (exit 2) exactly as it fails a stow run; the lookup runs with `HOME` set to `--home`. Every
  `<layer>/stow/<package>` contributes its files. A package whose `.dotfiles-os` marker omits the current OS (`darwin`
  or `linux`, overridable with `DOTFILES_OS`) is skipped, as in `stow.sh`; `.git`, `.DS_Store`, `.backups`, and the
  top-level `README*`, `LICENSE*`, `COPYING`, and `.stow-local-ignore` files are not recorded.
- **Rendered files.** The paths printed by `scripts/dotfiles/render.py --list-targets` are hashed as well, so rendered
  settings are covered even though no package provides them. A repository without `render.py` records none; a failing
  `render.py` fails the snapshot.
- **Fixed extras.** `~/.zshrc`, `~/.zshrc.local`, `~/.gitconfig`, `~/.gitconfig.local`, `~/.gitconfig.overlay`,
  `~/.ssh/config`, `~/.ssh/known_hosts`, `~/.npmrc`, the pip and uv configs, `~/.claude/settings.json`, and the VS Code
  `settings.json` are always included.
- **Resolved content.** `paths:` entries hash the file a path resolves to (`file <mode> <sha256>`, or `dir`,
  `broken-symlink`, `missing`, `unreadable`), so relinking a path to identical content is not a difference. The symlink
  target itself is recorded under `links:`, which a diff prints as `info` without failing.
- **Git.** Config is read from system and global scope only, from a neutral temporary directory, so repo-local config is
  deliberately excluded. Each identity probe creates a throwaway repository whose `origin` is the probe URL, so
  `includeIf hasconfig:remote` rules are evaluated as in a real clone. The default probes follow the identity rules in
  `stow/git/.gitconfig`: `personal` is a remote that matches the personal-identity glob, and `default` is one that
  matches none and so shows the identity git falls back to (including what an overlay's `~/.gitconfig.overlay` sets).
  `--probe-remote NAME=URL` (repeatable) replaces them.
- **Shell.** The `zsh -i` probe must run (90 second limit) and print an `env` section with at least one record;
  otherwise the snapshot fails with exit 2. The shell's exit status is not checked, and any banner printed before the
  first section marker is dropped. Function names beginning with `_` are skipped. `PATH` appears both as an ordered
  `PATH-order` entry and as per-directory presence entries (likewise `FPATH`). Session-specific variables are dropped:
  `_`, `COLUMNS`, `GIT_ASKPASS`, `LINES`, `LaunchInstanceID`, `OLDPWD`, `PATH`, `PWD`, `SECURITYSESSIONID`, `SHLVL`,
  `SSH_AUTH_SOCK`, `TMUX`, `TMUX_PANE`, `VIRTUAL_ENV`, `VIRTUAL_ENV_PROMPT`, `XPC_SERVICE_NAME`,
  `__CF_USER_TEXT_ENCODING`, and names beginning `ITERM_`, `TERM_SESSION`, `STARSHIP_`, or `VSCODE_`. `ZDOTDIR` and
  `UV_*` settings are kept.
- **Read-only.** Apart from the snapshot file itself and throwaway probe repositories under `$TMPDIR`, `take` writes
  nothing. The only programs it runs are `bash` (sourcing `bootstrap/lib.sh` to resolve layers), the Python interpreter
  running `snapshot.py` (for `render.py --list-targets`), `zsh -i`, `git` (config reads, plus `git init` and
  `git remote add` in the probe repositories), `ssh -G`, `npm config get registry`, and `--version` of `git`, `stow`,
  `uv`, and `zsh`; what those programs do on their own (the user's zsh startup files under `zsh -i`, for example) is
  outside its control. It never runs `claude`: the binary can rewrite `~/.claude/settings.json` and install files on
  first run, and `claude --version` checks the network. `tools:claude` is instead `<version> (<resolved path>)`, the
  version taken from the name of the file `claude` resolves to on `PATH` or of its parent directory (as in
  `/opt/homebrew/Caskroom/claude-code/2.0.14/claude`); it is the bare resolved path when neither name contains a dotted
  version, and `<unavailable>` when `claude` is not on `PATH`.

### Redaction<a name="redaction"></a>

Secret values are never written deliberately, but redaction is a stack of pattern-based scrubbers, and which ones run
depends on the section. The protections are:

- **Key name.** Names are matched after camelCase is split and the name lowercased (`smtpPass` reads as `smtp_pass`).
  The value of a key or variable is replaced by `<redacted>` when its name:
  - contains `token`, `secret`, `passw`, `passphrase`, `credential`, `apikey` / `api_key` / `api-key`, `privatekey` /
    `private_key` / `private-key`, `auth`, `bearer`, `cookie`, `header`, or `webhook`. `auth` does not match `author` or
    `authority` (so `GIT_AUTHOR_NAME` is recorded), but does match `authorization`;
  - has `pat`, `pass`, `pwd`, `cred`, `creds`, or `dsn` as a whole word, bounded by non-letters (`GITHUB_PAT`,
    `JIRA_PASS`, `DB_PWD`, `MY_CREDS`, `SENTRY_DSN`), so `compat`, `bypass`, `passthrough`, and `PASSIVE_FTP` are not
    matched;
  - ends in `_key` or `-key` (`OPENAI_KEY`, `sshKey`), but not `key` alone or `monkey` / `user.signingkey`;
  - or ends in `pass` (git lowercases keys, so `sendemail.smtpPass` arrives as `sendemail.smtppass`), unless it ends in
    `bypass`, `compass`, `surpass`, `trespass`, `overpass`, `underpass`, or `askpass`.
- **Helper exemption.** A delimited `helper` word names the command that obtains a secret, not the secret, so a name
  containing it is judged only by the part after the last `helper`, and only when that part is empty or a benign suffix
  (`ttl`, `ms`, `sec`, `secs`, `seconds`, `timeout`, `path`, `dir`, `file`, `command`, `cmd`, `args`, `opts`, `options`,
  `enabled`, `debug`, each after `_`, `.`, or `-`). `credential.helper`, `credential.<url>.helper`, `apiKeyHelper`,
  `GIT_CREDENTIAL_HELPER`, and `CLAUDE_CODE_API_KEY_HELPER_TTL_MS` are therefore recorded, while `HELPER_TOKEN` stays
  redacted. Any other tail means the name may carry the secret itself, so the whole name is judged and
  `GITHUB_TOKEN_HELPER_VALUE` and `AUTH_HELPER_RESULT` stay redacted too. Their values still pass through the section's
  value scrubbers, but those only recognise a token in a known form (URL userinfo, scheme-less userinfo, header,
  assignment, flag, or query parameter): `store --token abc` and `echo password=abc` are scrubbed, whereas
  `echo sk-ant-...` (a bare positional token) is recorded as written. See Known limits.
- **URL userinfo.** `//user:pass@host` becomes `//<redacted>@`.
- **Scheme-less userinfo.** `user:pass@host` (as accepted by `http_proxy` and similar) becomes `<redacted>@host`. A
  match cannot begin after a word character, `/`, `@`, `.`, `:`, or `-`; the user is 1-64 characters without whitespace,
  `/`, `@`, `:`, `=`, or a quote; the password is 1-256 characters without whitespace, `/`, `@`, or a quote; and the
  host must start with a word character, `.`, or `[`.
- **Headers.** In `Name: value` text whose name is secret by the key-name rule (`Authorization`, `Proxy-Authorization`,
  `X-Api-Key`, `X-Auth-Token`, `PRIVATE-TOKEN`, `X-Gitlab-Token`, `Cookie`, ...), the rest of the value, up to the next
  quote, backslash, or line end, is replaced. For a name ending in `Authorization`, a leading scheme word of letters
  followed by a space is kept, whatever the scheme: `Authorization: token ghp_...` becomes
  `Authorization: token <redacted>`, and likewise for `Basic`, `Bearer`, and `Digest`. At least one space or tab must
  follow the colon, so permission rules such as `Bash(gh auth:*)` are not taken for headers.
- **Inline assignments and query parameters.** The value of `NAME=value` whose name is secret by the key-name rule is
  replaced: a shell prefix assignment (`GITHUB_TOKEN=... gh pr list`), a `-e NAME=value` argument, or a query parameter
  (`?token=...`, `&access_token=...`, `?api_key=...`, `&password=...`). The name must begin a token (not follow a word
  character or `-`). The value may be quoted exactly as a flag argument (below); unquoted, it ends at whitespace, a
  quote, a backslash, `&`, `;`, `|`, or `)`.
- **Flags.** The argument of a flag (`-x` or `--x`, as `--flag=value` or `--flag value`) is replaced when the flag name
  contains `token`, `password`, `passwd`, `passphrase`, `secret`, `apikey` / `api-key` / `api_key`, `accesskey` /
  `access-key` / `access_key`, `privatekey` / `private-key` / `private_key`, `credential`, `webhook`, `cookie`, or
  `auth`, with any prefix or suffix (`--github-token`, `--secret-key`, `--secret-access-key`, `--webhook-url`), or when
  it ends in a whole-word `pass` optionally followed by `in` or `out` (openssl's `-pass`, `-passin`, `-passout`, as in
  `-passin pass:...`), or in a whole-word `pat` or `dsn` (`--pat`, `--dsn`; `--compat` is not a match). A flag whose
  name ends in `-file`, `-path`, or `-dir` (or `_file`, `_path`, `_dir`) takes a location rather than the secret, so its
  argument is kept: `--token-file /run/tok` and `--client-secret-file=/etc/cs.json` are recorded as written. A count
  flag (`--max-tokens`, `--max-output-tokens`, `--min-tokens`, `--num-tokens`, or a name ending in `-token-limit`,
  `-tokens-count`, `-token-budget`, and so on) takes a number, so its argument is kept: `--max-tokens 4096` is recorded
  as written. The argument may be unquoted (up to the next whitespace, quote, or backslash), double-quoted, or
  single-quoted; a quoted argument is replaced whole, quotes included, even when it contains spaces
  (`--api-key "abc 123"` becomes `--api-key <redacted>`). The backslash-escaped double-quoted form that a command string
  takes after JSON encoding is handled the same way. A quoted argument with no closing quote is replaced through the end
  of the text, so an unterminated quote over-redacts rather than leaks. Among `auth` flags, `--authorization` and any
  name that extends it (`--authorization-mode`, `--authorizations`) is scrubbed, while names beginning `--author` that
  do not form `--authorization` are not: `--author`, `--authority`, `--authorize`, and `--authorisation` stay
  unscrubbed.
- **Bearer.** `Bearer <token>` is replaced wherever it appears.
- **Split flag and value.** In settings JSON, the list element following a bare secret flag (`["--token", "abc"]`) is
  replaced, by the same flag rule.
- **Multi-line git config values** are recorded as `<redacted>`. Git config is read NUL-delimited, so such a value
  cannot spawn bogus entries.
- **NUL-delimited env.** The environment is captured with `env -0`, so a multi-line value cannot create phantom
  variables.
- **Credential files** (`~/.netrc`, `~/.config/gh/hosts.yml`) are recorded as existence, mode, and size only.

The "value scrubbers" below are, in order: URL userinfo, scheme-less userinfo, headers, inline assignments and query
parameters, flags, and Bearer. Which protections apply to which section:

| Section                                             | Protections                                                                                                                                                                                                                                 |
| --------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `secrets:`                                          | Credential files: existence, mode, and size only                                                                                                                                                                                            |
| `env:`                                              | NUL-delimited capture; key name (value redacted); otherwise all value scrubbers                                                                                                                                                             |
| `alias:`                                            | All value scrubbers on the value (the alias name is not checked)                                                                                                                                                                            |
| `ssh:`                                              | All value scrubbers on every option value                                                                                                                                                                                                   |
| `git:`                                              | NUL-delimited capture; system and global scope only; key name (value redacted); multi-line values redacted; all value scrubbers on every other value (aliases and helper commands included); URL userinfo in keys                           |
| `index:`                                            | A `.npmrc` / `pip.conf` / `uv.toml` line whose key looks secret (such as a per-host `//registry.example/:_authToken=...`) is dropped entirely; all value scrubbers on kept lines and on the npm registry                                    |
| `json:`                                             | Key name at any depth; split flag and value; all value scrubbers except scheme-less userinfo on every flattened path and value (scheme-less matching would misread paths such as `json:claude:enabledPlugins.name@marketplace` as userinfo) |
| `paths:`                                            | Mode and SHA-256 of file content (see below); no scrubbing, and the hash is recorded                                                                                                                                                        |
| `links:`                                            | Symlink target recorded verbatim; informational, never a failing difference                                                                                                                                                                 |
| `PATH` / `FPATH` / `func:` / `identity:` / `tools:` | Recorded as found; no scrubbing                                                                                                                                                                                                             |

Hashing. `secrets:` files are existence, mode, and size only. Every other managed path is recorded under `paths:` with
its mode and a SHA-256 of its content. The fixed extras are `~/.zshrc`, `~/.zshrc.local`, `~/.gitconfig`,
`~/.gitconfig.local`, `~/.gitconfig.overlay`, `~/.ssh/config`, `~/.ssh/known_hosts`, `~/.npmrc`, `~/.pip/pip.conf`,
`~/.config/pip/pip.conf`, `~/.config/uv/uv.toml`, `~/.claude/settings.json`, and the VS Code `settings.json`; every stow
and rendered target is hashed as well, except targets whose path collides with a credential file (`~/.netrc`,
`~/.config/gh/hosts.yml`), which are recorded under `secrets:` as existence, mode, and size only. Several of these (the
npm, pip, uv, git, ssh, and `.zshrc.local` files) can contain credentials. A hash is not practically reversible for a
high-entropy token, but it is recorded.

### Known limits<a name="known-limits"></a>

Redacted values are invisible to a diff by design. A secret-named value that changes is `<redacted>` on both sides, so
`snapshot-diff` reports nothing for it; only the `paths:` hash of the file that holds it (when that file is a managed
path) and structural changes (the key appearing or disappearing) reveal the change. No fingerprint or hash of a redacted
value is recorded. The helper exemption above keeps credential and API-key helpers diffable, since `apiKeyHelper` and a
lost login are exactly the changes a before-and-after diff should surface.

Redaction is best-effort heuristics, not a guarantee. Not detected:

- A secret with no recognizable shape: a bare positional argument, or a secret held in a non-secret-named variable or
  value with no URL, header, assignment, flag, or Bearer form around it.
- A name that contains none of the key-name words, such as `MY_SIG` or `SIGNING_KEYS` (only a trailing singular `_key`
  counts), and so a query parameter such as `?sig=...` or `?key=...`.
- Credential arguments of flags whose names carry no secret word (`-u user:pw`, `--proxy-user u:pw`), and forms with no
  `@` in a value whose name gives no hint.
- A header with no space after the colon (`X-Api-Key:abc`), a header whose name has no secret word (`X-Custom: abc`),
  and anything after the first quote of a header value: `Authorization: Digest username="u", response="..."` keeps
  `"u", response="..."`.
- A token that appears bare in a helper command, such as `credential.helper = echo sk-ant-...`, an `apiKeyHelper` of
  `echo sk-ant-...`, or `!f() { echo ghp_...; }; f`. These keys are exempt from key-name redaction and the value has no
  recognisable shape, so the token is recorded as written.
- A user longer than 64 characters, a password longer than 256 characters, or a password containing whitespace, `/`, or
  a quote (scheme-less form). A password containing `@` is only partly covered: for `u:p@ss@host` the tail `ss@host`
  remains, and when the character after the first `@` is not a word character, `.`, or `[` (for example `u:p@#ss@host`)
  nothing is scrubbed at all.
- Anything in the "no scrubbing" rows above, and, in the JSON section, scheme-less userinfo.

The scrubbers also over-redact lookalikes: `bastion:2222,me@inner` in a `proxyjump` value and digest-pinned image names
such as `nginx:1.25@sha256:...` (scheme-less form); the arguments of flags such as `--no-auth`, `--auth-mode`, and
`--password-stdin` (which takes none, so the next word is redacted); whatever follows a secret flag even when it is
another flag (`--token --verbose`); an unquoted header value through the end of the text (`X-Api-Key: abc --verbose`
becomes `X-Api-Key: <redacted>`); the argument of `--cookie-jar`, which names a path but is redacted because `cookie` is
a secret word and `jar` is not a location word; and names that merely contain a secret word, such as
`credential.username`, `PASSWORD_STORE_DIR`, or `GPG_KEY`.

Treat snapshot files as private: they are written with mode `0600` (inside a label directory created `0700`), and must
never be committed or shared. Audit a new baseline before relying on it.

### Snapshot usage<a name="snapshot-usage"></a>

`snapshot` and `snapshot-diff` are `run.py`-only commands (they take positional labels, so the generated Makefile has no
target for them):

```bash
uv run run.py snapshot before-tmux                  # record
uv run run.py snapshot before-tmux --force          # replace an existing snapshot with that label
uv run run.py snapshot-diff before-tmux after-tmux  # exit 0 identical, 1 differences, 2 error
uv run run.py snapshot-diff before-shell after-shell --allowlist allow-shell.json
```

| Command                | Options                                                                                           |
| ---------------------- | ------------------------------------------------------------------------------------------------- |
| `run.py snapshot`      | `LABEL`; `--probe-remote NAME=URL` (repeatable); `--ssh-host HOST` (repeatable); `--force`        |
| `run.py snapshot-diff` | `BEFORE AFTER`; `--allowlist FILE`; `--allow-mixed-context`                                       |
| `snapshot.py take`     | As `run.py snapshot`, plus `--home`, `--repo`, `--state-dir` (the last three are not in `run.py`) |
| `snapshot.py diff`     | As `run.py snapshot-diff`, plus `--state-dir`                                                     |

Invoke `snapshot.py` directly (`uv run scripts/dotfiles/snapshot.py take LABEL --repo PATH`) to reach the flags `run.py`
does not expose.

#### Storage and exit codes

Snapshots are stored in `${XDG_STATE_HOME:-~/.local/state}/dotfiles-snapshots/<label>/snapshot.json` with mode `0600`.
The state and label directories are created `0700` when `take` creates them; a directory that already exists, such as
one passed with `--state-dir`, keeps its mode. The document is written to a temporary `0600` file in the label directory
and renamed over `snapshot.json`, so an interrupted write, `--force` included, leaves an existing snapshot intact. A
label is letters, digits, `.`, `_`, or `-`, starting with a letter or digit. Taking a snapshot with an existing label
fails unless `--force` is passed. `snapshot-diff` accepts a label or the path to a `snapshot.json`.

| Exit code | Meaning                                                                                                                                                                                                   |
| --------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `0`       | Snapshot recorded (even with degraded entries; see below), or diff clean                                                                                                                                  |
| `1`       | Diff found differences                                                                                                                                                                                    |
| `2`       | Error: bad label, existing label without `--force`, an invalid overlay registry or `.dotfiles-os` marker, failed `zsh -i` probe or one with no environment records, unreadable or malformed snapshot, I/O |

Take baselines from a plain terminal. A snapshot taken inside Claude Code records `inside_claude` (and prints a
warning), and `snapshot-diff` refuses (exit 2) to compare it with one taken outside unless `--allow-mixed-context` is
passed.

#### Degraded-entry warnings

A collector that fails records a sentinel instead of aborting, so a snapshot can be taken on a partly broken machine.
`take` then prints `warning: N degraded entries (...)` on stderr, followed by one `  key = value` line per entry:

| Entry                                | Recorded when                                                                         |
| ------------------------------------ | ------------------------------------------------------------------------------------- |
| `git:_error`                         | `git config --list` failed                                                            |
| `ssh:<host>.error`                   | `ssh -G <host>` failed                                                                |
| `index:npm.registry = <unavailable>` | `npm config get registry` failed or npm is missing                                    |
| `index:<file> = <unreadable>`        | An index config file is not valid UTF-8                                               |
| `tools:<name> = <unavailable>`       | A tool's `--version` failed, or `claude` is not on `PATH`                             |
| `json:<doc> = <unparsable>`          | The settings file is not valid JSON                                                   |
| `json:<doc> = <missing>`             | The settings file cannot be read (absent included; VS Code is not looked up on Linux) |

The snapshot is still written and `take` exits `0`; the warning is advisory. A baseline with degraded entries cannot
detect changes in those sections, so fix the cause and retake it with `--force` before relying on it.

#### Diffing and allowlists

The diff lists `added`, `removed`, and `changed` entries, plus `info` lines for `links:` entries, and ends with a
summary count. Only added, removed, and changed entries make the exit code `1`.

An allowlist is a JSON file, `{"ignore": ["fnmatch-pattern", ...]}`. Patterns match entry keys case-sensitively, such as
`paths:.zshrc` or `env:FOO*`; ignored differences are counted in the summary but not listed.

### Typical workflows<a name="typical-workflows"></a>

The command pair answers one question: did this change alter anything else on the machine?

1. Record a baseline: `uv run run.py snapshot before-X`.
2. Make the change: edit a stow package or an overlay and run `./stow.sh`, change `stow.sh` or `bootstrap/lib.sh`
   itself, re-run `run.py bootstrap`, or re-render settings.
3. Record again and diff: `uv run run.py snapshot after-X`, then `uv run run.py snapshot-diff before-X after-X`. An
   empty diff means the change had no visible effect; every `added`, `removed`, or `changed` line is either intended or
   a finding. Differences that are expected and uninteresting (a version bump, a session variable) go into an allowlist.
4. When the result is wrong, [`rollback.sh`](rollback.sh) unstows packages, moves rendered files aside, and puts back
   files that `stow.sh --backup-conflicts` displaced into `~/.dotfiles-backup/<timestamp>/`.

Tests: [`tests/unit/scripts/dotfiles/test_snapshot.py`](../../tests/unit/scripts/dotfiles/test_snapshot.py) and
[`tests/unit/cli/commands/test_snapshot_commands.py`](../../tests/unit/cli/commands/test_snapshot_commands.py).
