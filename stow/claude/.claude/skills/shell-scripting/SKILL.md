---
name: Shell Scripting
description: 'Shell scripting rules for reliable automation scripts: strict mode, quoting, error handling, macOS vs Linux portability, linting'
---

# Shell Scripting

Check portability before using GNU-only or bash 4+ features. Bootstrap stages and `stow.sh` run on macOS under the
system bash (3.2) with BSD userland, often before Homebrew exists; scripts under `scripts/nas/` and the Ansible roles
run on Debian (bash 5, GNU userland). Code that must work on both takes the stricter side.

- Start with `#!/usr/bin/env bash` and `set -euo pipefail`. `set -e` is suspended in conditionals and on the left of
  `&&`/`||`, so check exit codes explicitly where failure matters.
- Quote every expansion; iterate with globs or `find -print0`, never `$(ls)`; use `mktemp` and remove temp files in an
  `EXIT` trap.
- Send errors to stderr through one helper that exits non-zero; use 2 for usage errors. In bootstrap stages, reuse the
  helpers in `bootstrap/lib.sh` (`log`, `warn`, `die`, `have`, `run`) rather than redefining them.
- BSD vs GNU: `sed -i ''`, `date -r`, no `%N` in `date`; bash 3.2 has no `${var,,}`, associative arrays (use parallel
  arrays) or `mapfile`, and treats an empty array as unset under `set -u` (use `${arr[@]+"${arr[@]}"}`); there is no
  Perl `rename`.
- Run `shellcheck` and `shfmt` before finishing; both are prek hooks. Fix findings; add `# shellcheck disable` only for
  false positives, with the reason. zsh files are outside both tools.
