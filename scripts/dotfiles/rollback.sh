#!/usr/bin/env bash
# Undo a stow run: unstow packages from any layer, move rendered files aside, and restore displaced files.
#
# Usage: rollback.sh [-n|--dry-run] [--unrender] [--unrender-target TARGET]... [--unstow PACKAGE]...
#                    [--restore-backup DIR]...
#
#   --unstow PACKAGE   unstow PACKAGE from whichever layer provides it (<layer>/stow for the repo root, then each overlay
#                      in the registry, in that order; bootstrap/lib.sh: dotfiles_layers); repeatable
#   --unrender         move every rendered file (each path `render.py --list-targets` prints) aside after the unstows;
#                      only regular files move, and nothing is deleted
#   --unrender-target TARGET
#                      limit --unrender to the named target (a $HOME-relative path exactly as `render.py --list-targets`
#                      prints it, e.g. .claude/settings.json); implies --unrender; repeatable
#   --restore-backup DIR
#                      copy every file under DIR (a ~/.dotfiles-backup/<stamp> directory made by
#                      `stow.sh --backup-conflicts`) back to its $HOME path when nothing is there; an existing path, or
#                      one below a symlinked directory, is kept, and the backup itself is never modified; repeatable
#   -n, --dry-run      show which links, rendered files and backups would change; nothing is written
#
# Every argument is validated before anything changes. Steps run in this order: unstows, unrender, removal of the
# directories the unstowed packages provided (stow.sh uses --no-folding, so they are left behind empty), backup restore.
# Rendered files are moved to ~/.dotfiles-backup/rollback-<UTC timestamp>/, so a rendered target can be handed back to
# its pre-render content with --restore-backup.
#
# Env: DOTFILES_OVERLAYS_FILE overrides the overlay registry (default ~/.config/dotfiles/overlays)
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"

usage() { sed -n '2,/^set -euo pipefail/p' "${BASH_SOURCE[0]}" | sed -e '$d' -e 's/^# \{0,1\}//'; }

# Help must work even when the overlay registry is broken, so it is handled before lib.sh is sourced.
for arg in "$@"; do
    case "$arg" in
    -h | --help)
        usage
        exit 0
        ;;
    esac
done

# Pin the base layer to this checkout: an inherited DOTFILES_REPO from another checkout must not redirect it.
DOTFILES_REPO="$REPO_DIR"
export DOTFILES_REPO
# shellcheck source=/dev/null  # lib.sh is sourced at runtime from the repo root; shellcheck runs without -x
source "$REPO_DIR/bootstrap/lib.sh"

RENDER_SCRIPT="$REPO_DIR/scripts/dotfiles/render.py"
DRY_RUN=0
UNRENDER=0
UNRENDER_TARGETS=()
UNSTOW=()
RESTORE_DIRS=()
RESTORE_RESOLVED=()

say() { printf 'rollback: %s\n' "$*"; }
# Replaces lib.sh's die so every message, including those from lib.sh functions, carries the rollback prefix.
die() {
    printf 'rollback: error: %s\n' "$*" >&2
    exit 1
}

while [ $# -gt 0 ]; do
    case "$1" in
    -n | --dry-run) DRY_RUN=1 ;;
    --unstow)
        [ $# -ge 2 ] || die "$1 needs a package name"
        UNSTOW+=("$2")
        shift
        ;;
    --restore-backup)
        [ $# -ge 2 ] || die "$1 needs a backup directory"
        RESTORE_DIRS+=("$2")
        shift
        ;;
    --unrender) UNRENDER=1 ;;
    --unrender-target)
        [ $# -ge 2 ] || die "$1 needs a render target"
        UNRENDER=1
        UNRENDER_TARGETS+=("$2")
        shift
        ;;
    *) die "unknown argument: $1 (see --help)" ;;
    esac
    shift
done

[ $((${#UNSTOW[@]} + ${#RESTORE_DIRS[@]} + UNRENDER)) -gt 0 ] || die "nothing to do (see --help)"
have stow || die "GNU stow not found"

LAYERS="$(dotfiles_layers)" || exit 1

# find_stow_dir PACKAGE -> print the <layer>/stow directory that holds PACKAGE (the first layer that has it)
find_stow_dir() {
    local layer
    while IFS= read -r layer; do
        if [ -d "$layer/stow/$1" ]; then
            printf '%s\n' "$layer/stow"
            return 0
        fi
    done <<EOF
$LAYERS
EOF
    return 1
}

# check_name NAME -> die unless NAME is a plain package name (no empty string, slash, or leading '-' or '.')
check_name() {
    case "$1" in
    '' | */* | -* | .*) die "invalid package name '$1' (must be non-empty, contain no '/', and not start with '-' or '.')" ;;
    esac
}

# check_backup_dir DIR -> print DIR resolved, or die unless it is a directory strictly inside ~/.dotfiles-backup
check_backup_dir() {
    local dir="$1" root resolved
    [ -d "$dir" ] || die "--restore-backup: '$dir' is not a directory (nothing was changed)"
    root="$(cd "$HOME/.dotfiles-backup" 2>/dev/null && pwd -P)" ||
        die "--restore-backup: $HOME/.dotfiles-backup does not exist (nothing was changed)"
    resolved="$(cd "$dir" && pwd -P)"
    case "$resolved/" in
    "$root"/?*) ;;
    *) die "--restore-backup: '$dir' is not inside $HOME/.dotfiles-backup (nothing was changed)" ;;
    esac
    printf '%s\n' "$resolved"
}

# Validate everything first so a typo cannot leave a half-applied rollback.
for pkg in ${UNSTOW[@]+"${UNSTOW[@]}"}; do
    check_name "$pkg"
done
for pkg in ${UNSTOW[@]+"${UNSTOW[@]}"}; do
    find_stow_dir "$pkg" >/dev/null || die "package '$pkg' not found in any layer's stow/ directory (nothing was changed)"
done
for dir in ${RESTORE_DIRS[@]+"${RESTORE_DIRS[@]}"}; do
    resolved="$(check_backup_dir "$dir")" || exit 1
    RESTORE_RESOLVED+=("$resolved")
done
# List the render targets once, up front: the unrender step runs after the unstows and must not be able to die there.
RENDER_LISTING=""
if [ "$UNRENDER" = 1 ]; then
    [ -f "$RENDER_SCRIPT" ] || die "$RENDER_SCRIPT is missing; --unrender needs it to list the render targets"
    RENDER_LISTING="$(python3 "$RENDER_SCRIPT" --list-targets)" ||
        die "cannot list render targets (render.py --list-targets failed); nothing was changed"
    for target in ${UNRENDER_TARGETS[@]+"${UNRENDER_TARGETS[@]}"}; do
        printf '%s\n' "$RENDER_LISTING" | grep -Fxq -- "$target" ||
            die "'$target' is not a render target; valid targets: $(printf '%s\n' "$RENDER_LISTING" | tr '\n' ' ')(nothing was changed)"
    done
fi

# Progress counter: how many entries of UNSTOW have completed.
UNSTOWED=0

# incomplete STEP -> report how far a failed run got and exit 1
incomplete() {
    local step="$1" k done_u="" todo_u="" retry=""
    if [ "$DRY_RUN" = 1 ]; then
        die "$step failed during the dry run; nothing was changed"
    fi
    if [ "$UNRENDER" = 1 ] && [ "${#UNRENDER_TARGETS[@]}" -eq 0 ]; then retry=" --unrender"; fi
    for target in ${UNRENDER_TARGETS[@]+"${UNRENDER_TARGETS[@]}"}; do
        retry="$retry --unrender-target $(printf '%q' "$target")"
    done
    for ((k = 0; k < UNSTOWED; k++)); do done_u="$done_u ${UNSTOW[$k]}"; done
    # Every unstow is repeated: unstowing an unstowed package is a no-op, and the prune needs the full list
    for ((k = 0; k < ${#UNSTOW[@]}; k++)); do
        retry="$retry --unstow ${UNSTOW[$k]}"
        if [ "$k" -ge "$UNSTOWED" ]; then todo_u="$todo_u ${UNSTOW[$k]}"; fi
    done
    for dir in ${RESTORE_DIRS[@]+"${RESTORE_DIRS[@]}"}; do
        retry="$retry --restore-backup $(printf '%q' "$dir")"
    done
    {
        printf 'rollback: error: rollback incomplete: %s failed\n' "$step"
        printf 'rollback: already unstowed:%s\n' "${done_u:- none}"
        printf 'rollback: not yet unstowed:%s\n' "${todo_u:- none}"
        printf 'rollback: recovery: fix the cause, then re-run with:%s\n' "$retry"
    } >&2
    exit 1
}

while [ "$UNSTOWED" -lt "${#UNSTOW[@]}" ]; do
    pkg="${UNSTOW[$UNSTOWED]}"
    dir="$(find_stow_dir "$pkg")"
    say "unstow $pkg (from $dir)"
    # The ignores match stow.sh, so the package's file set is the same one it linked
    if [ "$DRY_RUN" = 1 ]; then
        stow -n -v -D --ignore='\.DS_Store' --ignore='\.backups' --ignore='\.dotfiles-os' -d "$dir" -t "$HOME" "$pkg" ||
            incomplete "unstow $pkg"
    else
        stow -D --ignore='\.DS_Store' --ignore='\.backups' --ignore='\.dotfiles-os' -d "$dir" -t "$HOME" "$pkg" ||
            incomplete "unstow $pkg"
    fi
    UNSTOWED=$((UNSTOWED + 1))
done

# render.py writes its targets as real files, which block a later stow of the same path. Move each aside; never delete.
unrender() {
    local scope="$RENDER_LISTING" target stamp root dest n=0
    if [ "${#UNRENDER_TARGETS[@]}" -gt 0 ]; then
        scope="$(printf '%s\n' "${UNRENDER_TARGETS[@]}")"
    fi
    stamp="$(date -u +%Y%m%dT%H%M%SZ)"
    root="$HOME/.dotfiles-backup/rollback-$stamp"
    while [ -e "$root" ]; do
        n=$((n + 1))
        root="$HOME/.dotfiles-backup/rollback-$stamp-$n"
    done
    while IFS= read -r target; do
        [ -n "$target" ] || continue
        if [ ! -f "$HOME/$target" ] || [ -L "$HOME/$target" ]; then
            continue
        fi
        dest="$root/$target"
        if [ "$DRY_RUN" = 1 ]; then
            say "would move rendered ~/$target to $dest"
        else
            say "move rendered ~/$target to $dest"
            mkdir -p "$(dirname "$dest")" || incomplete "unrender $target"
            mv -n "$HOME/$target" "$dest" || incomplete "unrender $target"
        fi
    done <<EOF
$scope
EOF
}
if [ "$UNRENDER" = 1 ]; then
    unrender
fi

# stow.sh stows with --no-folding, so an unstow leaves empty real directories behind. rmdir only removes a directory that
# is empty, and a symlinked directory is never touched.
prune_empty_dirs() {
    local pkg root rel
    for pkg in ${UNSTOW[@]+"${UNSTOW[@]}"}; do
        root="$(find_stow_dir "$pkg")/$pkg"
        # Reverse lexical order visits children before their parents.
        while IFS= read -r rel; do
            [ -n "$rel" ] || continue
            if [ "$DRY_RUN" = 1 ]; then
                if [ -d "$HOME/$rel" ] && [ ! -L "$HOME/$rel" ]; then
                    say "would remove ~/$rel if it is empty after the unstows"
                fi
            else
                rmdir "$HOME/$rel" 2>/dev/null || true
            fi
        done <<EOF
$(cd "$root" && find . -mindepth 1 -type d | sed 's|^\./||' | sort -r)
EOF
    done
}
prune_empty_dirs

# has_symlinked_parent REL -> succeed when a directory component between $HOME and ~/REL is a symlink (cp would write
# through it, for example into a repository)
has_symlinked_parent() {
    local parent="${1%/*}" path="$HOME" part
    [ "$parent" != "$1" ] || return 1
    while [ -n "$parent" ]; do
        part="${parent%%/*}"
        path="$path/$part"
        if [ -L "$path" ]; then return 0; fi
        if [ "$parent" = "$part" ]; then parent=""; else parent="${parent#*/}"; fi
    done
    return 1
}

# Put back files that `stow.sh --backup-conflicts` moved aside. Never overwrite, never modify the backup.
restore_backups() {
    local dir rel src dest
    for dir in ${RESTORE_RESOLVED[@]+"${RESTORE_RESOLVED[@]}"}; do
        while IFS= read -r rel; do
            [ -n "$rel" ] || continue
            src="$dir/$rel"
            dest="$HOME/$rel"
            if [ "$DRY_RUN" = 1 ]; then
                say "would restore ~/$rel from $src if nothing is there after the unstows"
            elif has_symlinked_parent "$rel"; then
                say "keep ~/$rel: a parent directory is a symlink (not restoring $src)"
            elif [ -e "$dest" ] || [ -L "$dest" ]; then
                say "keep existing ~/$rel (not restoring $src)"
            else
                say "restore ~/$rel from $src"
                { mkdir -p "$(dirname "$dest")" && cp -pP "$src" "$dest"; } || incomplete "restore $rel"
            fi
        done <<EOF
$(cd "$dir" && find . \( -type f -o -type l \) | sed 's|^\./||' | sort)
EOF
    done
}
restore_backups

say "done"
