#!/usr/bin/env python3
"""
Sync MarkEdit's configuration between this repo and the app's sandboxed container.

MarkEdit cannot read a symlink that leaves its container (it silently falls back to defaults and never writes through
the link), so stow cannot manage these files. ``push`` copies the tracked files from ``app-containers/markedit/`` into
the container; ``pull`` copies in-app edits back into the repo.
"""
# /// script
# requires-python = ">= 3.9"
# dependencies = []
# ///
from __future__ import annotations

import argparse
import functools
import os
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Sequence
from pathlib import Path
from typing import Literal
from typing import NamedTuple

# ==================================================================================================
# Constants/defaults/globals
# ==================================================================================================


VERBOSE:      bool = False
DEFAULT_REPO: Path = Path(__file__).resolve().parents[2]

TRACKED_DIR:    str = 'app-containers/markedit'
CONTAINER_DOCS: str = 'Library/Containers/app.cyan.markedit/Data/Documents'

# Hand-written configuration only. extensions.json is install state the app rewrites, and scripts/ holds downloaded
# extension bundles; neither is tracked
TRACKED_FILES: tuple[str, ...] = (
    'settings.json',
    'pandoc.yaml',
    'statistics-rules.json',
    'editor.css',
    'editor.js',
)

FILE_MODE:        int = 0o644
BACKUP_FILE_MODE: int = 0o600
BACKUP_DIR_MODE:  int = 0o700


# ==================================================================================================
# Types/protocols
# ==================================================================================================

ChangeKind = Literal['new', 'changed', 'relink']


class Change(NamedTuple):
    """
    One file that differs between source and destination.
    """
    name: str
    kind: ChangeKind   # 'new' (absent at destination), 'changed' (content differs), 'relink' (destination is a symlink)


# ==================================================================================================
# Output
# ==================================================================================================


def info(message: str) -> None:
    """
    Print an informational line to stdout.

    :param message: text to print
    """
    print(f'markedit: {message}')


def warn(message: str) -> None:
    """
    Print a warning line to stderr.

    :param message: text to print
    """
    print(f'markedit: WARNING: {message}', file=sys.stderr)


def error(message: str) -> None:
    """
    Print an error line to stderr.

    :param message: text to print
    """
    print(f'markedit: ERROR: {message}', file=sys.stderr)


# ==================================================================================================
# Core script logic
# ==================================================================================================


def plan(src_dir: Path, dest_dir: Path, *, symlink_dest_ok: bool) -> list[Change]:
    """
    Work out which tracked files need copying from ``src_dir`` to ``dest_dir``.

    A tracked file missing from ``src_dir`` is skipped. A symlink in ``src_dir`` is skipped with a warning, since its
    content is not the app's own.

    :param src_dir: directory holding the desired content
    :param dest_dir: directory to bring up to date
    :param symlink_dest_ok: report a symlink at the destination as ``relink`` (push replaces the stow-era links)
    :return: changes in tracked-file order
    """
    changes: list[Change] = []

    for name in TRACKED_FILES:
        src, dest = src_dir / name, dest_dir / name
        if src.is_symlink():
            warn(f'{src} is a symlink; skipped (run `markedit_sync.py push` to replace it with a real file)')
            continue
        if not src.is_file():
            continue

        if dest.is_symlink() and symlink_dest_ok:
            changes.append(Change(name, 'relink'))
        elif not dest.exists():
            changes.append(Change(name, 'new'))
        elif src.read_bytes() != dest.read_bytes():
            changes.append(Change(name, 'changed'))

    return changes


def copy_file(src: Path, dest: Path) -> None:
    """
    Copy a file through a temp file in the destination directory and ``Path.replace``.

    ``replace`` swaps a symlink at the destination for a real file instead of writing through it.

    :param src: file to read
    :param dest: file to create or replace
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=f'.{dest.name}.', suffix='.tmp')

    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(src.read_bytes())
            handle.flush()
            os.fsync(handle.fileno())
        tmp.chmod(FILE_MODE)
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)


def backup(dest: Path, stamp: str) -> Path:
    """
    Copy a live file to ``~/.dotfiles-backup/<stamp>/<path relative to HOME>`` (directories 0700, file 0600).

    :param dest: live file to preserve
    :param stamp: timestamp directory name shared by every backup of one run
    :return: backup path
    """
    home = Path.home()
    try:
        relative = dest.relative_to(home)
    except ValueError:
        relative = Path(dest.name)

    target  = home / '.dotfiles-backup' / stamp / relative
    current = home
    for part in target.parent.relative_to(home).parts:
        current = current / part
        current.mkdir(mode=BACKUP_DIR_MODE, exist_ok=True)

    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, BACKUP_FILE_MODE)
    with os.fdopen(fd, 'wb') as handle:
        handle.write(dest.read_bytes())

    target.chmod(BACKUP_FILE_MODE)
    return target


def has_uncommitted_changes(repo: Path, paths: Sequence[Path]) -> bool:
    """
    Whether git reports uncommitted changes to any of the given repo files.

    Outside a git checkout (or when git fails) nothing is reported, so the answer never blocks a run by mistake.

    :param repo: repository root, used as the working directory for git
    :param paths: files to check
    :return: True when at least one has staged, unstaged, or untracked changes
    """
    if not paths:
        return False

    result = subprocess.run(
        ['git', 'status', '--porcelain', '--', *map(str, paths)],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0 and bool(result.stdout.strip())


def push(repo: Path, container: Path, *, dry_run: bool) -> int:
    """
    Copy the tracked files from the repo into the container, backing up any file whose content differs.

    A container that does not exist yet (the app has never been launched) is a warning, not a failure, so a
    fresh-machine bootstrap does not abort.

    :param repo: repository root
    :param container: the app's ``Documents`` directory
    :param dry_run: report what would change without writing
    :return: 0 on success or skip
    """
    if not container.is_dir():
        warn(f'{container} not found; launch MarkEdit once, then push again')
        return 0

    repo_dir = repo / TRACKED_DIR
    changes  = plan(repo_dir, container, symlink_dest_ok=True)
    if not changes:
        if VERBOSE:
            info('container already matches the repo')
        return 0

    stamp = time.strftime('%Y%m%d-%H%M%S')
    for change in changes:
        src, dest = repo_dir / change.name, container / change.name
        if dry_run:
            info(f'would push {change.name} ({change.kind})')
            continue

        if change.kind == 'changed':
            info(f'backed up {change.name} to {backup(dest, stamp)}')

        copy_file(src, dest)
        info(f'pushed {change.name} ({change.kind})')

    return 0


def pull(repo: Path, container: Path, *, dry_run: bool, force: bool) -> int:
    """
    Copy in-app edits from the container into the repo's tracked files.

    :param repo: repository root
    :param container: the app's ``Documents`` directory
    :param dry_run: report what would change without writing
    :param force: overwrite repo files that have uncommitted changes
    :return: 0 on success, 1 when uncommitted repo changes would be overwritten, 2 when the container is missing
    """
    if not container.is_dir():
        error(f'{container} not found; launch MarkEdit once first')
        return 2

    repo_dir = repo / TRACKED_DIR
    changes  = plan(container, repo_dir, symlink_dest_ok=False)
    if not changes:
        if VERBOSE:
            info('repo already matches the container')
        return 0

    overwritten = [repo_dir / c.name for c in changes if c.kind == 'changed']
    if not (force or dry_run) and has_uncommitted_changes(repo, overwritten):
        error('a pull would overwrite uncommitted changes in ' + ', '.join(p.name for p in overwritten))
        error('commit or push them first, or re-run with --force to discard them')
        return 1

    for change in changes:
        if dry_run:
            info(f'would pull {change.name} ({change.kind})')
            continue

        copy_file(container / change.name, repo_dir / change.name)
        info(f'pulled {change.name} ({change.kind})')

    return 0


# ==================================================================================================
# CLI
# ==================================================================================================


class Args(argparse.Namespace):
    """
    :class:`argparse.Namespace` annotated with args supported by this script.
    """
    command:   str      # positional arg "COMMAND"
    dry_run:   bool     # --dry-run
    force:     bool     # --force
    repo:      str      # --repo
    container: str      # --container
    verbose:   bool     # --verbose


def parse_args(argv: Sequence[str] | None = None) -> Args:
    """
    Parse command-line arguments.

    :param argv: argument list (default: ``sys.argv[1:]``)
    :return: parsed arguments
    """
    global VERBOSE

    parser = argparse.ArgumentParser(
        description="Sync MarkEdit's configuration between this repo and its app container",
        formatter_class=functools.partial(
            argparse.RawTextHelpFormatter,
            max_help_position=50,
        ),
    )
    parser.add_argument(
        'command',
        choices=('push', 'pull'),
        help='push: repo -> container (backs up differing files)\npull: container -> repo (review with git diff)',
    )
    parser.add_argument(
        '-n',
        '--dry-run',
        action='store_true',
        help='Report what would change; write nothing',
    )
    parser.add_argument(
        '--force',
        action='store_true',
        help='pull: overwrite repo files that have uncommitted changes',
    )
    parser.add_argument(
        '--repo',
        default=str(DEFAULT_REPO),
        help='Repository root (default: this repo)',
    )
    parser.add_argument(
        '--container',
        default=str(Path.home() / CONTAINER_DOCS),
        help="MarkEdit's Documents directory (default: its app container under ~/Library/Containers)",
    )
    parser.add_argument(
        '-v',
        '--verbose',
        action='store_true',
        help='Report when nothing needs to change',
    )

    args = parser.parse_args(argv, namespace=Args())
    VERBOSE = args.verbose
    return args


def main(argv: Sequence[str] | None = None) -> int:
    """
    Push or pull MarkEdit's tracked configuration files.

    An unexpected exception is reported as an error (exit 2), never as a refusal (exit 1).

    :param argv: command-line arguments (default: ``sys.argv[1:]``)
    :return: 0 ok, 1 pull refused (uncommitted changes), 2 missing container or I/O error
    """
    try:
        args      = parse_args(argv)
        repo      = Path(args.repo)
        container = Path(args.container)

        if args.command == 'push':
            return push(repo, container, dry_run=args.dry_run)
        return pull(repo, container, dry_run=args.dry_run, force=args.force)

    except Exception as exc:
        error(f'unexpected {type(exc).__name__}: {exc}')
        if VERBOSE:
            traceback.print_exc()
        return 2


if __name__ == '__main__':
    sys.exit(main())
