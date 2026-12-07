#!/usr/bin/env bash
# 98-markedit: copy MarkEdit's tracked configuration into its sandboxed app container (a symlink there is ignored).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
# shellcheck source=lib.sh disable=SC1091
source "$HERE/lib.sh"
require_os darwin

SYNC="$REPO/scripts/dotfiles/markedit_sync.py"
if ! have python3; then
    die "python3 required to sync MarkEdit's configuration (install the Xcode Command Line Tools)"
fi

# Dry run: `push --dry-run` writes nothing; any output means a real run would copy files.
if [ "${BOOTSTRAP_DRY_RUN}" = "1" ]; then
    rc=0
    out="$(python3 "$SYNC" push --dry-run)" || rc=$?
    if [ "$rc" -ne 0 ]; then
        warn "markedit push --dry-run failed (exit $rc): a real run would fail this stage"
    elif [ -n "$out" ]; then
        printf '%s\n' "$out"
        note_change "markedit: config out of sync"
    fi
    log "markedit OK"
    exit 0
fi

# markedit_sync.py exit codes: 0 ok (a container that does not exist yet is a warning, not a failure), 2 I/O error.
# It prints "markedit: pushed <file>" for every file it writes; that is the change signal.
rc=0
out="$(run python3 "$SYNC" push)" || rc=$?
if [ -n "$out" ]; then
    printf '%s\n' "$out"
fi
case "$out" in
*': pushed '*) note_change "markedit: pushed config" ;;
esac
if [ "$rc" -ne 0 ]; then
    die "markedit sync failed (exit $rc): fix the error above, then re-run --from 98-markedit"
fi
log "markedit OK"
