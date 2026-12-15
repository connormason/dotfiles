#!/usr/bin/env python3
"""
Capture and compare snapshots of the dotfiles-managed state of $HOME.

A snapshot is one JSON document whose ``entries`` map flat ``section:key`` names to strings. ``take`` records the
current machine state; ``diff`` compares two snapshots and exits non-zero when they differ. Secret values are never
recorded: secret-bearing keys are replaced by ``<redacted>`` and credential files are recorded as existence, mode, and
size only.

The managed paths come from the engine's layers: the base repository plus every overlay in the overlays registry, each
contributing the packages under its ``stow/`` directory.
"""
# /// script
# requires-python = ">= 3.9"
# dependencies = []
# ///
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Sequence


SCHEMA_VERSION = 1
REDACTED       = '<redacted>'
DEFAULT_REPO   = Path(__file__).resolve().parents[2]

# Key names are matched after camelCase is split and the name lowercased (``smtpPass`` -> ``smtp_pass``), so a "word"
# is a run of letters. Substring words catch compounds such as ``authToken``; short or ambiguous words must stand alone
# (``pat``, ``pass``, ``pwd``, ``cred``/``creds``, ``dsn``); ``key`` counts only as a trailing ``_key``/``-key``; and a
# name ending in ``pass`` counts unless it ends in an ordinary word (``bypass``, ``compass``, ``askpass``, ...).
# ``auth(?!or(?!ization))`` keeps ``author`` and ``authority`` visible while still catching ``authorization``.
SECRET_KEY_RE = re.compile(
    r'token|secret|passw|passphrase|credential|api[_-]?key|private[_-]?key|auth(?!or(?!ization))|bearer|cookie'
    r'|header|webhook'
    r'|(?<![a-z])(?:pat|pass|pwd|creds?|dsn)(?![a-z])'
    r'|[_-]key$'
    r'|(?<!by)(?<!com)(?<!sur)(?<!tres)(?<!over)(?<!under)(?<!ask)pass$'
)

# A delimited ``helper`` word names a command that obtains a secret, not the secret itself (``credential.helper``,
# ``apiKeyHelper``, ``*_API_KEY_HELPER_TTL_MS``): only the part of the name after it is checked for secret words.
HELPER_WORD_RE    = re.compile(r'(?<![a-z])helper(?![a-z])')
CAMEL_BOUNDARY_RE = re.compile(r'(?<=[a-z])(?=[A-Z])')

# What may follow a delimited ``helper`` word while the name still describes the helper command rather than a value:
# a timeout, location, or switch (``*_HELPER_TTL_MS``, ``credential.helper.path``). Any other tail (``_VALUE``,
# ``_RESULT``) means the name may carry the secret itself, so the whole name is judged.
HELPER_TAIL_RE = re.compile(
    r'(?:[_.-](?:ttl|ms|sec|secs|seconds|timeout|path|dir|file|command|cmd|args|opts|options|enabled|debug))*'
)


class SnapshotError(Exception):
    """
    Raised when a snapshot cannot be taken, loaded, or compared.
    """
    pass


# ==================================================================================================
# Redaction and flattening
# ==================================================================================================


def is_secret_key(name: str) -> bool:
    """
    Report whether a key or variable name suggests its value is a secret.

    Helper-style names (a delimited ``helper`` word, as in ``credential.helper`` or ``apiKeyHelper``) are exempt only
    when the tail after the last ``helper`` is empty or a benign suffix such as a timeout or path (``_TTL_MS``,
    ``.path``); any other tail (``_VALUE``, ``_RESULT``) keeps the whole name under judgement. Their values are still
    scrubbed by the caller.

    :param name: key or variable name
    :return: True when the value must not be recorded
    """
    normalized = CAMEL_BOUNDARY_RE.sub('_', name.strip()).lower()
    if helpers := list(HELPER_WORD_RE.finditer(normalized)):
        tail = normalized[helpers[-1].end():]
        if HELPER_TAIL_RE.fullmatch(tail):
            normalized = tail
    return SECRET_KEY_RE.search(normalized) is not None


def redact(value: Any, key: str = '') -> Any:
    """
    Replace the values of secret-bearing keys, at any depth, with ``<redacted>``.

    :param value: parsed JSON value
    :param key: key under which ``value`` is stored
    :return: a copy of ``value`` with secrets replaced
    """
    if key and is_secret_key(key):
        return REDACTED
    if isinstance(value, dict):
        return {k: redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(item, key) for item in value]
    return value


def flatten(value: Any, path: str = '') -> dict[str, str]:
    """
    Flatten parsed JSON into ``path -> JSON-encoded leaf`` entries.

    Lists of scalars become order-insensitive presence entries (``path[]"item"``); lists containing containers keep
    positional indexes.

    :param value: parsed JSON value
    :param path: dotted path of ``value``
    :return: flat mapping
    """
    if isinstance(value, dict) and value:
        out: dict[str, str] = {}
        for key in sorted(value, key=str):
            out.update(flatten(value[key], f'{path}.{key}' if path else str(key)))
        return out

    if isinstance(value, list) and value:
        if all(not isinstance(item, (dict, list)) for item in value):
            return {f'{path}[]{json.dumps(item)}': 'present' for item in value}

        out = {}
        for index, item in enumerate(value):
            out.update(flatten(item, f'{path}[{index}]'))
        return out

    return {path: json.dumps(value)}


# ==================================================================================================
# Subprocess helpers
# ==================================================================================================


def run_capture(
    cmd: list[str],
    *,
    timeout: float = 30,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str] | None:
    """
    Run a command without a terminal and capture its output.

    :param cmd: argv
    :param timeout: seconds before the command is abandoned
    :param env: environment for the child; ``None`` inherits
    :return: the completed process (undecodable output bytes become U+FFFD), or ``None`` if it could not start or
             timed out
    """
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            errors='replace',
            timeout=timeout,
            check=False,
            env=env,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def run_text(cmd: list[str], *, timeout: float = 30, env: dict[str, str] | None = None) -> str | None:
    """
    Run a command and return stdout only when it exits zero.

    :param cmd: argv
    :param timeout: seconds before the command is abandoned
    :param env: environment for the child; ``None`` inherits
    :return: stdout, or ``None`` on any failure
    """
    result = run_capture(cmd, timeout=timeout, env=env)
    if (result is None) or (result.returncode != 0):
        return None
    return result.stdout


# ==================================================================================================
# Managed paths
# ==================================================================================================


EXTRA_PATHS = (
    '.zshrc',
    '.zshrc.local',
    '.gitconfig',
    '.gitconfig.local',
    '.gitconfig.overlay',
    '.ssh/config',
    '.ssh/known_hosts',
    '.npmrc',
    '.pip/pip.conf',
    '.config/pip/pip.conf',
    '.config/uv/uv.toml',
    '.claude/settings.json',
    'Library/Application Support/Code/User/settings.json',
)
SECRET_PATHS  = ('.netrc', '.config/gh/hosts.yml')
STOW_SKIP_TOP = ('README', 'LICENSE', 'COPYING', '.dotfiles-os', '.stow-local-ignore', '.gitignore')

# Names stow.sh prunes at any depth, so they are never linked and never snapshotted
STOW_PRUNE_NAMES = frozenset({'.git', '.DS_Store', '.backups', '.dotfiles-os'})
SUPPORTED_OS     = ('darwin', 'linux')
ANSI_ESCAPE      = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')


def current_os(env: dict[str, str] | None = None) -> str:
    """
    Resolve the engine's OS id the way ``dotfiles_os`` in ``bootstrap/lib.sh`` does.

    :param env: environment whose ``DOTFILES_OS`` override is honored; ``None`` uses the current one
    :return: ``darwin`` or ``linux``
    :raises SnapshotError: on an invalid override or an unsupported kernel
    """
    context = os.environ if env is None else env

    os_id = context.get('DOTFILES_OS') or {'Darwin': 'darwin', 'Linux': 'linux'}.get(platform.system(), '')
    if os_id not in SUPPORTED_OS:
        raise SnapshotError(f'unsupported OS {os_id or platform.system()!r} (the engine supports darwin and linux)')
    return os_id


def layers(repo: Path, home: Path | None = None) -> list[Path]:
    """
    Resolve the layer roots (the base repository, then each registered overlay) through ``bootstrap/lib.sh``.

    Going through ``dotfiles_layers`` keeps registry parsing in one place, as ``render.py`` does. Anything the library
    or a layer's ``env.sh`` prints while being sourced goes to stderr so it cannot be mistaken for a layer root.

    :param repo: base repository root
    :param home: ``HOME`` for the lookup (``~/`` registry entries and the default registry path); ``None`` keeps it
    :return: layer roots, base first
    :raises SnapshotError: if bash cannot run, the registry is invalid, or a non-absolute root is produced
    """
    env = {**os.environ, 'DOTFILES_REPO': str(repo)}
    if home is not None:
        env['HOME'] = str(home)

    result = run_capture(['bash', '-c', 'source "$1/bootstrap/lib.sh" >&2 && dotfiles_layers', '_', str(repo)], env=env)
    if result is None:
        raise SnapshotError('cannot run bash to resolve the dotfiles layers')
    if result.returncode != 0:
        raise SnapshotError(ANSI_ESCAPE.sub('', result.stderr).strip() or 'dotfiles_layers failed')

    roots: list[Path] = []
    for line in result.stdout.splitlines():
        if not line:
            continue

        root = Path(line)
        if not root.is_absolute():
            raise SnapshotError(f'dotfiles_layers produced a non-absolute layer path: {ANSI_ESCAPE.sub("", line)!r}')
        roots.append(root)

    return roots


def package_applies(package: Path, os_id: str) -> bool:
    """
    Report whether a stow package applies to an OS, per its optional ``.dotfiles-os`` marker (see ``stow.sh``).

    :param package: package directory
    :param os_id: ``darwin`` or ``linux``
    :return: True when the package has no marker or the marker lists ``os_id``
    :raises SnapshotError: if the marker names an unknown OS or lists none
    """
    marker = package / '.dotfiles-os'
    if not marker.is_file():
        return True

    listed: list[str] = []
    for raw in marker.read_text().splitlines():
        line = ''.join(raw.partition('#')[0].split())
        if not line:
            continue
        if line not in SUPPORTED_OS:
            raise SnapshotError(f'unknown OS {line!r} in {marker} (expected darwin or linux, one per line)')
        listed.append(line)

    if not listed:
        raise SnapshotError(f'{marker} lists no OS (expected darwin and/or linux)')
    return os_id in listed


def stow_targets(stow_dir: Path, os_id: str) -> set[str]:
    """
    List the HOME-relative file paths every applicable package under ``stow_dir`` would link.

    :param stow_dir: a ``stow/`` directory containing one subdirectory per package
    :param os_id: ``darwin`` or ``linux``; packages whose ``.dotfiles-os`` excludes it are invisible
    :return: POSIX-style relative paths; empty if ``stow_dir`` does not exist
    """
    targets: set[str] = set()
    if not stow_dir.is_dir():
        return targets

    for package in sorted(p for p in stow_dir.iterdir() if p.is_dir() and package_applies(p, os_id)):
        for item in package.rglob('*'):
            if item.is_dir() and (not item.is_symlink()):
                continue

            rel = item.relative_to(package)
            if STOW_PRUNE_NAMES.intersection(rel.parts):
                continue
            if (len(rel.parts) == 1) and rel.name.startswith(STOW_SKIP_TOP):
                continue

            targets.add(rel.as_posix())

    return targets


def render_targets(repo: Path, env: dict[str, str] | None = None) -> list[str]:
    """
    List the files ``render.py`` writes (as HOME-relative paths), so rendered settings are hashed like stowed ones.

    :param repo: base repository root
    :param env: environment for the child; ``None`` inherits
    :return: target paths; empty when the repository has no ``scripts/dotfiles/render.py``
    :raises SnapshotError: if ``render.py`` fails
    """
    script = repo / 'scripts' / 'dotfiles' / 'render.py'
    if not script.is_file():
        return []

    result = run_capture([sys.executable, str(script), '--repo', str(repo), '--list-targets'], env=env)
    if (result is None) or (result.returncode != 0):
        detail = ANSI_ESCAPE.sub('', result.stderr).strip() if result else 'could not start'
        raise SnapshotError(f'render.py --list-targets failed: {detail}')

    return [line for line in result.stdout.splitlines() if line]


def sha256_of(path: Path) -> str:
    """
    Hash a file's content.

    :param path: file to read
    :return: hex SHA-256 digest
    """
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def describe_path(home: Path, rel: str) -> dict[str, str]:
    """
    Describe one managed path by resolved content, so a relink to identical content is not a difference.

    :param home: home directory
    :param rel: path relative to ``home``
    :return: ``paths:<rel>`` plus, for symlinks, an informational ``links:<rel>``
    """
    entries: dict[str, str] = {}

    path = home / rel
    if path.is_symlink():
        entries[f'links:{rel}'] = str(path.readlink())
    if path.is_file():
        try:
            mode = path.stat().st_mode & 0o777
            entries[f'paths:{rel}'] = f'file {mode:04o} {sha256_of(path)}'
        except OSError:
            entries[f'paths:{rel}'] = 'unreadable'
    elif path.is_dir():
        entries[f'paths:{rel}'] = 'dir'
    elif path.is_symlink():
        entries[f'paths:{rel}'] = 'broken-symlink'
    else:
        entries[f'paths:{rel}'] = 'missing'

    return entries


def describe_secret(home: Path, rel: str) -> dict[str, str]:
    """
    Describe a credential file by existence, mode, and size only.

    :param home: home directory
    :param rel: path relative to ``home``
    :return: ``secrets:<rel>``
    """
    path = home / rel
    try:
        info = path.stat()
    except OSError:
        return {f'secrets:{rel}': 'missing'}
    else:
        return {f'secrets:{rel}': f'file {info.st_mode & 0o777:04o} {info.st_size}'}


def collect_paths(
    home: Path,
    stow_dirs: Sequence[Path],
    os_id: str,
    rendered: Sequence[str] = (),
) -> dict[str, str]:
    """
    Describe every managed path: stow package targets, rendered files, fixed extras, and credential files.

    :param home: home directory
    :param stow_dirs: ``stow/`` directories of every layer
    :param os_id: ``darwin`` or ``linux``, selecting which packages apply
    :param rendered: HOME-relative paths ``render.py`` writes
    :return: flat snapshot entries
    """
    rels = set(EXTRA_PATHS) | set(rendered)
    for stow_dir in stow_dirs:
        rels |= stow_targets(stow_dir, os_id)

    secret_rels = set(SECRET_PATHS)

    entries: dict[str, str] = {}
    for rel in sorted(rels - secret_rels):
        entries.update(describe_path(home, rel))
    for rel in sorted(secret_rels):
        entries.update(describe_secret(home, rel))
    return entries


# ==================================================================================================
# Interactive shell
# ==================================================================================================


SECTION_MARK  = '@@SECTION '
ENV_RECORD_RE = re.compile(r'^([A-Za-z_][A-Za-z0-9_]*)=(.*)$', re.DOTALL)

# Session-specific variables that differ between two otherwise identical shells. ZDOTDIR is deliberately kept: it
# decides which zsh startup files load. UV_* is not dropped either, because settings such as UV_INDEX_URL matter.
VOLATILE_ENV = frozenset({
    '_',
    'COLUMNS',
    'GIT_ASKPASS',
    'LINES',
    'LaunchInstanceID',
    'OLDPWD',
    'PATH',
    'PWD',
    'SECURITYSESSIONID',
    'SHLVL',
    'SSH_AUTH_SOCK',
    'TMUX',
    'TMUX_PANE',
    'VIRTUAL_ENV',
    'VIRTUAL_ENV_PROMPT',
    'XPC_SERVICE_NAME',
    '__CF_USER_TEXT_ENCODING',
})
VOLATILE_ENV_PREFIXES = ('ITERM_', 'TERM_SESSION', 'STARSHIP_', 'VSCODE_')
ZSH_PROBE = (
    'print -r -- "@@SECTION path"; print -rl -- $path; '
    'print -r -- "@@SECTION fpath"; print -rl -- $fpath; '
    'print -r -- "@@SECTION alias"; alias; '
    'print -r -- "@@SECTION functions"; print -rl -- ${(ok)functions}; '
    'print -r -- "@@SECTION env"; env -0'
)


def split_sections(text: str) -> dict[str, list[str]]:
    """
    Split probe output into named sections; anything before the first marker (such as a shell banner) is dropped.

    Every section is line-based except ``env``, which must be last: it holds NUL-terminated ``NAME=value`` records
    whose values may span several lines.

    :param text: stdout of the zsh probe
    :return: section name to its lines (or, for ``env``, its records)
    """
    env_marker = re.search(rf'^{re.escape(SECTION_MARK)}env\n', text, re.MULTILINE)
    head       = text if env_marker is None else text[: env_marker.start()]

    sections: dict[str, list[str]] = {}
    current:  list[str] | None     = None
    for line in head.splitlines():
        if line.startswith(SECTION_MARK):
            current = sections.setdefault(line[len(SECTION_MARK):].strip(), [])
        elif current is not None:
            current.append(line)

    if env_marker is not None:
        sections['env'] = [record for record in text[env_marker.end():].split('\0') if record]
    return sections


def shell_entries(sections: dict[str, list[str]]) -> dict[str, str]:
    """
    Convert probe sections into snapshot entries.

    :param sections: output of :func:`split_sections`
    :return: flat snapshot entries
    """
    entries: dict[str, str] = {}

    for section, label in (('path', 'PATH'), ('fpath', 'FPATH')):
        items = [line for line in sections.get(section, []) if line]
        entries[f'{label}-order'] = ':'.join(items)
        for item in items:
            entries[f'{label}:{item}'] = 'present'

    for line in sections.get('alias', []):
        name, sep, value = line.partition('=')
        if sep:
            entries[f'alias:{name}'] = scrub_value(value)

    for name in sections.get('functions', []):
        if name and not name.startswith('_'):
            entries[f'func:{name}'] = 'defined'

    for record in sections.get('env', []):
        match = ENV_RECORD_RE.match(record)
        if match is None:
            continue

        name, value = match.groups()
        if name in VOLATILE_ENV or name.startswith(VOLATILE_ENV_PREFIXES):
            continue

        entries[f'env:{name}'] = REDACTED if is_secret_key(name) else scrub_value(value)

    return entries


def collect_shell(env: dict[str, str] | None = None) -> dict[str, str]:
    """
    Capture PATH, fpath, aliases, function names, and environment from an interactive zsh.

    :param env: environment for the shell; ``None`` inherits
    :return: flat snapshot entries
    :raises SnapshotError: if the shell could not run, printed no probe sections, or printed no environment records
    """
    result = run_capture(['zsh', '-i', '-c', ZSH_PROBE], timeout=90, env=env)
    if (result is None) or (f'{SECTION_MARK}env' not in result.stdout):
        raise SnapshotError('interactive zsh probe failed; fix the shell startup before taking a snapshot')

    sections = split_sections(result.stdout)
    if not sections.get('env'):
        raise SnapshotError('interactive zsh probe printed no environment records (does this env support -0?)')

    return shell_entries(sections)


# ==================================================================================================
# Git and ssh
# ==================================================================================================

# The probe URLs are chosen against the ``includeIf "hasconfig:remote.*.url:..."`` globs in ``stow/git/.gitconfig``:
# ``personal`` matches the personal-identity glob, ``default`` matches none and so shows the identity git falls back to
# (the user section of ``~/.gitconfig``, or what a layer's ``~/.gitconfig.overlay`` sets).
DEFAULT_PROBES = {
    'personal': 'git@github.com:connormason/snapshot-probe.git',
    'default':  'git@github.com:snapshot-probe/snapshot-probe.git',
}
DEFAULT_SSH_HOSTS = ['github.com']
SSH_KEYS = frozenset({
    'hostname',
    'identitiesonly',
    'identityfile',
    'port',
    'proxycommand',
    'proxyjump',
    'stricthostkeychecking',
    'user',
})
GIT_KEPT_SCOPES = frozenset({'system', 'global'})
URL_USERINFO_RE = re.compile(r'//[^/@\s]+@')


def scrub_url_userinfo(text: str) -> str:
    """
    Replace URL userinfo (``//user:password@``) with ``//<redacted>@``.

    :param text: arbitrary text such as a config key or value
    :return: the text with every URL userinfo component redacted
    """
    return URL_USERINFO_RE.sub('//<redacted>@', text)


def parse_git_config(listing: str) -> list[tuple[str, str]]:
    """
    Parse ``git config --list -z --show-scope`` into sanitized ``(key, value)`` pairs.

    Records are NUL-terminated and laid out as ``<scope>\\0<key>\\n<value>\\0`` (a valueless key is
    ``<scope>\\0<key>\\0``), so a value may contain newlines without being mistaken for further records. Only the
    system and global scopes are kept. Secret-named keys and multi-line values are redacted, every other value is
    passed through :func:`scrub_value`, and URL userinfo is scrubbed from keys.

    :param listing: raw stdout of the git command
    :return: sanitized pairs in git's order
    """

    # Layout verified on git 2.54: '<scope>\0<key>\n<value>\0' per entry; valueless key: '<scope>\0<key>\0'.
    fields = listing.split('\0')

    pairs: list[tuple[str, str]] = []
    for scope, record in zip(fields[0::2], fields[1::2]):
        if scope not in GIT_KEPT_SCOPES:
            continue

        key, _, value = record.partition('\n')
        value         = REDACTED if is_secret_key(key) or '\n' in value else scrub_value(value)
        pairs.append((scrub_url_userinfo(key), value))

    return pairs


def collect_git(probes: dict[str, str], env: dict[str, str] | None = None) -> dict[str, str]:
    """
    Record the effective global git configuration and the identity git would use for each probe remote.

    Each probe creates a throwaway repository under ``$TMPDIR`` with the probe URL as ``origin``, so
    ``includeIf hasconfig:remote`` rules are evaluated exactly as in a real repository.

    :param probes: probe name to remote URL
    :param env: environment for git; ``None`` inherits
    :return: flat snapshot entries
    """
    entries: dict[str, str] = {}

    with tempfile.TemporaryDirectory() as neutral:
        # Run from an empty non-repo directory so repo-local config can never leak into the "global" listing.
        listing = run_text(['git', '-C', neutral, 'config', '--list', '-z', '--show-scope'], env=env)

    if listing is None:
        entries['git:_error'] = 'git config --list failed'
    else:
        values: dict[str, list[str]] = {}
        for key, value in parse_git_config(listing):
            values.setdefault(key, []).append(value)
        for key in sorted(values):
            entries[f'git:{key}'] = '|'.join(values[key])

    for name, url in sorted(probes.items()):
        with tempfile.TemporaryDirectory() as tmp:
            ready = (
                (run_text(['git', 'init', '-q', tmp], env=env)                         is not None) and
                (run_text(['git', '-C', tmp, 'remote', 'add', 'origin', url], env=env) is not None)
            )
            for option in ('user.name', 'user.email'):
                current = run_text(['git', '-C', tmp, 'config', option], env=env) if ready else None
                entries[f'identity:{name}.{option}'] = current.strip() if current else '<unset>'

    return entries


def collect_ssh(hosts: list[str], env: dict[str, str] | None = None) -> dict[str, str]:
    """
    Record the resolved ssh options (``ssh -G``, which does not connect) for each host.

    :param hosts: host names to resolve
    :param env: environment for ssh; ``None`` inherits
    :return: flat snapshot entries
    """
    entries: dict[str, str] = {}
    for host in hosts:
        out = run_text(['ssh', '-G', host], env=env)
        if out is None:
            entries[f'ssh:{host}.error'] = 'ssh -G failed'
            continue

        grouped: dict[str, list[str]] = {}
        for line in out.splitlines():
            key, _, value = line.partition(' ')
            if key in SSH_KEYS:
                grouped.setdefault(key, []).append(scrub_value(value))

        for key in sorted(grouped):
            entries[f'ssh:{host}.{key}'] = scrub_value('|'.join(grouped[key]))

    return entries


# ==================================================================================================
# Package indexes, tools, settings JSON
# ==================================================================================================

INDEX_FILES   = ('.npmrc', '.pip/pip.conf', '.config/pip/pip.conf', '.config/uv/uv.toml')
INDEX_LINE_RE = re.compile(r'(registry|index|url|cafile|cert|repository)', re.IGNORECASE)

# Only tools whose --version is side-effect free are executed. ``claude`` is deliberately absent: it can rewrite
# ~/.claude/settings.json and install files on first run, and --version checks the network.
TOOL_VERSIONS = {
    'git':  ['git', '--version'],
    'stow': ['stow', '--version'],
    'uv':   ['uv', '--version'],
    'zsh':  ['zsh', '--version'],
}
PATH_VERSION_TOOLS = ('claude',)
PATH_VERSION_RE = re.compile(r'\d+(?:\.\d+)+')
JSON_DOCS = {
    'claude': '.claude/settings.json',
    'vscode': 'Library/Application Support/Code/User/settings.json',
}

# Operating systems a settings document exists on (absent: every OS); VS Code keeps user settings under ~/Library only
# on macOS, as in ``render.py``.
JSON_DOC_OS = {
    'vscode': frozenset({'darwin'}),
}

# Free-text scrubbers find a candidate name (a flag, a ``Name:`` header, or a ``NAME=`` assignment), decide in Python
# whether the name is secret, and only then match the value that follows. Every candidate pattern is a single greedy
# run anchored by a lookbehind to the start of a token, and the scan never revisits text it has redacted, so the work is
# linear in the input. A flag name may carry any prefix or suffix around a secret word (``--github-token``,
# ``--secret-access-key``); ``auth(?!or(?!ization))`` keeps ``--author``, ``--authority``, and ``--authorize`` out while
# still catching ``--authorization``; ``pass`` counts only as a whole word (``-pass``, ``-passin``, ``-passout``).
FLAG_SECRET_RE = re.compile(
    r'token|passw(?:or)?d|passphrase|secret|api[-_]?key|access[-_]?key|private[-_]?key|credential|webhook|cookie'
    r'|auth(?!or(?!ization))|(?<![a-z])(?:pass(?:in|out)?|pat|dsn)$',
    re.IGNORECASE,
)

# A flag that names a quantity (``--max-tokens``, ``--token-limit``) takes a number, not a secret
FLAG_COUNT_RE = re.compile(
    r'(?:^|[-_])(?:max|min|num)(?:[-_][a-z]+)?[-_]tokens$|tokens?[-_](?:limit|count|budget)$',
    re.IGNORECASE,
)

# A flag whose name ends in a location word (``--token-file``) takes a path, not the secret, so its argument is kept.
FLAG_LOCATION_RE  = re.compile(r'[-_](?:file|path|dir)$', re.IGNORECASE)
FLAG_TOKEN_RE     = re.compile(r'--?[\w-]+')
FLAG_CANDIDATE_RE = re.compile(r'(?<![\w-])(--?[\w-]+)(?:=|\s+)')

# The argument of a secret flag: a JSON-escaped double-quoted string (``\"..\"``, how a command string looks after
# ``json.dumps``), a double-quoted string, a single-quoted string, or an unquoted run. A quoted form whose closing quote
# is missing runs to the end of the text, so an unterminated quote over-redacts rather than leaks. Unquoted characters
# stop at whitespace, quotes, and backslashes so JSON-encoded strings keep their delimiters.
FLAG_ARGUMENT_RE = re.compile(r'\\"[^"\\]*(?:\\")?|"[^"]*"?|\'[^\']*\'?|[^\s"\'\\]+')

# ``NAME=value`` inside a value: a shell prefix assignment (``GITHUB_TOKEN=... gh``), a ``-e NAME=value`` argument, or a
# query parameter (``?access_token=...``). The value takes the flag-argument forms; an unquoted one also ends at the
# query separator ``&`` and the shell operators ``;``, ``|``, and ``)``.
ASSIGNMENT_CANDIDATE_RE = re.compile(r'(?<![\w-])([A-Za-z_][\w-]*)=')
ASSIGNMENT_VALUE_RE     = re.compile(r'\\"[^"\\]*(?:\\")?|"[^"]*"?|\'[^\']*\'?|[^\s"\'\\&;|)]+')

# ``Name: value`` headers. The whole rest of the value (up to a quote, backslash, or line end) is the secret, except
# that an ``Authorization`` scheme word (``Bearer``, ``Basic``, ``token``, ...) is kept. The space after the colon is
# required, so permission rules such as ``Bash(gh auth:*)`` are not mistaken for headers.
HEADER_CANDIDATE_RE = re.compile(r'(?<![\w-])([A-Za-z][\w-]*):[ \t]+')
AUTH_SCHEME_RE      = re.compile(r'[A-Za-z]+[ \t]+')
HEADER_VALUE_RE     = re.compile(r'[^\r\n"\'\\]+')
BEARER_RE           = re.compile(r'(\bBearer\s+)[^\s"\'\\]+', re.IGNORECASE)

# Scheme-less ``user:password@host``. The password forbids ``/`` so paths such as ``node@20/bin`` stay intact, and the
# user forbids ``=`` so ``NAME=user:pw@host`` keeps its name. The lookbehind restricts matches to token starts and the
# bounded quantifiers cap the work per start, so the scan is linear on adversarial input. Used only by
# :func:`scrub_value`.
SCHEMELESS_USERINFO_RE = re.compile(r'(?<![\w/@.:-])[^\s/@:=\'"]{1,64}:[^\s/@\'"]{1,256}@(?=[\w.\[])')


def is_secret_flag(flag: str) -> bool:
    """
    Report whether a command-line flag takes a secret argument.

    :param flag: flag including its leading dashes, such as ``--api-key``
    :return: True when ``flag`` is a single flag token whose name holds a secret word and does not end in ``-file``,
             ``-path``, or ``-dir`` or name a count (``--max-tokens``, ``--token-limit``)
    """
    if FLAG_TOKEN_RE.fullmatch(flag) is None:
        return False
    name = flag.lstrip('-')
    return (
        (FLAG_SECRET_RE.search(name) is not None)
        and (FLAG_LOCATION_RE.search(name) is None)
        and (FLAG_COUNT_RE.search(name) is None)
    )


def _flag_value_start(match: re.Match[str]) -> int | None:
    return match.end() if is_secret_flag(match.group(1)) else None


def _assignment_value_start(match: re.Match[str]) -> int | None:
    return match.end() if is_secret_key(match.group(1)) else None


def _header_value_start(match: re.Match[str]) -> int | None:
    name = match.group(1)
    if not is_secret_key(name):
        return None

    start = match.end()
    if name.lower().endswith('authorization'):
        scheme = AUTH_SCHEME_RE.match(match.string, start)
        if scheme is not None:
            start = scheme.end()

    return start


def _redact_values(
    text: str,
    candidates: re.Pattern[str],
    value_start: Callable[[re.Match[str]], int | None],
    value_re: re.Pattern[str],
) -> str:
    """
    Replace the value that follows each secret candidate name with ``<redacted>``.

    :param text: text to scrub
    :param candidates: pattern locating candidate names
    :param value_start: offset where a candidate's secret value begins, or ``None`` when the candidate is not secret
    :param value_re: pattern matching the value at that offset
    :return: the scrubbed text
    """
    out: list[str] = []

    pos = 0
    for match in candidates.finditer(text):
        if match.start() < pos:
            continue

        start = value_start(match)
        if start is None:
            continue

        value = value_re.match(text, start)
        if value is None:
            continue

        out += [text[pos:start], REDACTED]
        pos = value.end()

    out.append(text[pos:])
    return ''.join(out)


def redact_split_flag_args(value: Any) -> Any:
    """
    Redact the element following a bare secret flag in every list, at any depth.

    Covers ``["--token", "abc"]``, where the flag and its value are separate elements and so escape
    :func:`scrub_secret_values`. A flag written ``--token=abc`` is left to that function.

    :param value: parsed JSON value
    :return: a copy of ``value`` with those following elements replaced by ``<redacted>``
    """
    if isinstance(value, dict):
        return {k: redact_split_flag_args(v) for k, v in value.items()}
    if not isinstance(value, list):
        return value

    items = [redact_split_flag_args(item) for item in value]
    for index in range(len(items) - 1):
        flag, following = items[index], items[index + 1]
        if isinstance(flag, str) and is_secret_flag(flag) and isinstance(following, str):
            items[index + 1] = REDACTED

    return items


def scrub_secret_values(text: str) -> str:
    """
    Redact credentials that appear in recognizable forms inside free text.

    Name-based redaction cannot see credentials embedded in otherwise innocuous strings such as MCP server ``args``,
    hook commands, or alias bodies. Replaced are: the rest of a header whose name looks secret (``X-Api-Key: ...``;
    for ``Authorization`` everything after the scheme word), the value of a ``NAME=value`` assignment or query
    parameter whose name looks secret, the argument of a secret-looking flag (``--token``, ``--secret-key``, ...), and
    ``Bearer <token>``. Names, scheme words, and all other text are kept.

    :param text: arbitrary text such as a flattened settings path or value
    :return: the text with those secret values replaced by ``<redacted>``
    """
    text = _redact_values(text, HEADER_CANDIDATE_RE,     _header_value_start,     HEADER_VALUE_RE)
    text = _redact_values(text, ASSIGNMENT_CANDIDATE_RE, _assignment_value_start, ASSIGNMENT_VALUE_RE)
    text = _redact_values(text, FLAG_CANDIDATE_RE,       _flag_value_start,       FLAG_ARGUMENT_RE)
    return BEARER_RE.sub(lambda match: match.group(1) + REDACTED, text)


def scrub_value(text: str) -> str:
    """
    Remove credentials embedded in a value whose key gives no hint.

    Covers URL userinfo (``//user:pw@``), scheme-less ``user:pw@host`` (as accepted by ``http_proxy`` and similar),
    and everything :func:`scrub_secret_values` recognizes: secret headers, ``NAME=value`` assignments and query
    parameters with a secret-looking name, the arguments of secret-looking flags such as ``--token``, and ``Bearer``
    tokens. It cannot see secrets with no recognizable shape, for example a bare token passed positionally.

    :param text: a recorded value such as an alias body, environment value, git config value, or ssh option
    :return: the text with embedded credentials replaced by ``<redacted>``
    """
    return scrub_secret_values(SCHEMELESS_USERINFO_RE.sub(f'{REDACTED}@', scrub_url_userinfo(text)))


def collect_indexes(home: Path, env: dict[str, str] | None = None) -> dict[str, str]:
    """
    Record which package index and CA settings are configured, without credentials.

    Lines whose key looks secret (for example ``_authToken``) are dropped, and kept lines and the npm registry are
    passed through :func:`scrub_value` (URL userinfo, query-string credentials, and the other embedded forms). A file
    that cannot be read is omitted, and one that is not valid UTF-8 is recorded as ``<unreadable>``.

    :param home: home directory
    :param env: environment for npm; ``None`` inherits
    :return: flat snapshot entries
    """
    entries: dict[str, str] = {}

    for rel in INDEX_FILES:
        path = home / rel
        try:
            text = path.read_text()
        except OSError:
            continue
        except ValueError:
            entries[f'index:{rel}'] = '<unreadable>'
            continue

        lines: list[str] = []
        for raw in text.splitlines():
            line = raw.strip()

            # The key is everything before '=': npm scopes auth per host ('//registry.example/:_authToken=...'), so
            # the host part must stay in the secrecy check or such lines would pass the index filter and leak.
            if (not INDEX_LINE_RE.search(line)) or is_secret_key(line.partition('=')[0]):
                continue
            lines.append(scrub_value(line))

        entries[f'index:{rel}'] = '\n'.join(lines)

    registry = run_text(['npm', 'config', 'get', 'registry'], timeout=20, env=env)
    entries['index:npm.registry'] = scrub_value(registry.strip()) if registry else '<unavailable>'
    return entries


def tool_path_version(name: str, env: dict[str, str] | None = None) -> str:
    """
    Identify a tool by the file its PATH entry resolves to, without executing it.

    :param name: executable name looked up on ``PATH``
    :param env: environment whose ``PATH`` is searched; ``None`` uses the current one
    :return: ``<version> (<resolved path>)`` when the resolved file name or its parent directory name contains a
             dotted version, otherwise the resolved path; ``<unavailable>`` when the tool is not on ``PATH``
    """
    context = os.environ if env is None else env

    found = shutil.which(name, path=context.get('PATH', ''))
    if found is None:
        return '<unavailable>'

    resolved = Path(found).resolve()
    for part in (resolved.name, resolved.parent.name):
        if match := PATH_VERSION_RE.search(part):
            return f'{match.group(0)} ({resolved})'
    return str(resolved)


def collect_system(env: dict[str, str] | None = None) -> dict[str, str]:
    """
    Record each tool's version.

    Tools in :data:`TOOL_VERSIONS` contribute the first line of their ``--version`` output; tools in
    :data:`PATH_VERSION_TOOLS` (``claude``) are identified by :func:`tool_path_version` and never executed.

    :param env: environment for the child processes; ``None`` inherits
    :return: flat snapshot entries
    """
    entries: dict[str, str] = {}

    for name, cmd in TOOL_VERSIONS.items():
        out = run_text(cmd, timeout=20, env=env)
        entries[f'tools:{name}'] = out.splitlines()[0].strip() if out and out.strip() else '<unavailable>'

    for name in PATH_VERSION_TOOLS:
        entries[f'tools:{name}'] = tool_path_version(name, env)

    return entries


def collect_json_docs(home: Path, os_id: str | None = None) -> dict[str, str]:
    """
    Record the redacted, flattened contents of the Claude Code and VS Code settings files.

    Secret-named keys are redacted by :func:`redact`; URL userinfo and secret-looking flag/bearer values are
    additionally scrubbed from every flattened path and value, since scalar list items are encoded into the path.
    Documents that do not exist on the OS (see :data:`JSON_DOC_OS`) are skipped.

    :param home: home directory
    :param os_id: ``darwin`` or ``linux``; ``None`` resolves it with :func:`current_os`
    :return: flat snapshot entries
    """
    entries: dict[str, str] = {}

    os_id = os_id or current_os()
    for name, rel in JSON_DOCS.items():
        if os_id not in JSON_DOC_OS.get(name, SUPPORTED_OS):
            continue

        try:
            data = json.loads((home / rel).read_text())
        except OSError:
            entries[f'json:{name}'] = '<missing>'
            continue
        except ValueError:
            entries[f'json:{name}'] = '<unparsable>'
            continue

        for path, value in flatten(redact_split_flag_args(redact(data))).items():
            key = scrub_secret_values(scrub_url_userinfo(f'json:{name}:{path}'))
            entries[key] = scrub_secret_values(scrub_url_userinfo(value))

    return entries


# ==================================================================================================
# Snapshot documents and diff
# ==================================================================================================

INFO_PREFIXES = ('links:',)
LABEL_RE      = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]*$')


def check_label(label: str) -> None:
    """
    Reject labels that could escape the state directory.

    :param label: snapshot label
    :raises SnapshotError: if the label is not a plain name
    """
    if not LABEL_RE.match(label):
        raise SnapshotError(f'invalid snapshot label {label!r} (use letters, digits, ".", "_", "-")')


def default_state_dir(home: Path) -> Path:
    """
    Resolve the directory holding snapshots.

    :param home: home directory used when ``XDG_STATE_HOME`` is unset
    :return: ``$XDG_STATE_HOME/dotfiles-snapshots`` or ``<home>/.local/state/dotfiles-snapshots``
    """
    xdg  = os.environ.get('XDG_STATE_HOME')
    root = Path(xdg) if xdg else home / '.local' / 'state'
    return root / 'dotfiles-snapshots'


def take_snapshot(  # noqa: PLR0917
    label: str,
    home: Path,
    repo: Path,
    probes: dict[str, str],
    ssh_hosts: list[str],
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """
    Collect every section into one snapshot document.

    :param label: snapshot label
    :param home: home directory to describe
    :param repo: base repository root; its overlays come from the overlays registry
    :param probes: git identity probe name to remote URL
    :param ssh_hosts: hosts to resolve with ``ssh -G``
    :param env: environment for child processes; ``None`` inherits
    :return: the snapshot document
    """
    entries: dict[str, str] = {}

    os_id     = current_os(env)
    stow_dirs = [root / 'stow' for root in layers(repo, home)]

    entries.update(collect_paths(home, stow_dirs, os_id, render_targets(repo, env)))
    entries.update(collect_shell(env))
    entries.update(collect_git(probes, env))
    entries.update(collect_ssh(ssh_hosts, env))
    entries.update(collect_indexes(home, env))
    entries.update(collect_system(env))
    entries.update(collect_json_docs(home, os_id))

    context = os.environ if env is None else env
    return {
        'schema':        SCHEMA_VERSION,
        'label':         label,
        'created':       datetime.now().isoformat(timespec='seconds'),
        'home':          str(home),
        'inside_claude': bool(context.get('CLAUDECODE')),
        'entries':       dict(sorted(entries.items())),
    }


def write_snapshot(doc: dict[str, Any], state_dir: Path, *, force: bool = False) -> Path:
    """
    Store a snapshot as ``<state_dir>/<label>/snapshot.json`` with private permissions.

    The document is written to a ``0600`` temporary file in the label directory and renamed over the final name, so an
    interrupted write (even with ``force``) leaves any existing snapshot intact. Directories this call creates are
    made ``0700``; existing directories, such as a user-supplied ``--state-dir``, keep their mode.

    :param doc: snapshot document
    :param state_dir: snapshot directory
    :param force: overwrite an existing snapshot with the same label
    :return: the written file
    :raises SnapshotError: if the label is invalid or the snapshot exists and ``force`` is false
    """
    check_label(doc['label'])

    target_dir = state_dir / doc['label']
    path       = target_dir / 'snapshot.json'
    if path.exists() and not force:
        raise SnapshotError(f'snapshot {doc["label"]!r} already exists (use --force to replace it)')

    for directory in (state_dir, target_dir):
        if not directory.is_dir():
            directory.mkdir(parents=True, mode=0o700)
            directory.chmod(0o700)

    # mkstemp creates the file with O_EXCL and mode 0600, so the data is never readable by others.
    fd, tmp_name = tempfile.mkstemp(prefix='.snapshot.', suffix='.tmp', dir=target_dir)
    try:
        with os.fdopen(fd, 'w') as handle:
            handle.write(json.dumps(doc, indent=2, sort_keys=True) + '\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)  # noqa: PTH105 - an atomic rename of a str path from mkstemp
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise

    return path


def load_snapshot(ref: str, state_dir: Path) -> dict[str, Any]:
    """
    Load a snapshot by label, or by path to a ``snapshot.json`` file.

    :param ref: label or file path
    :param state_dir: snapshot directory searched for labels
    :return: the snapshot document
    :raises SnapshotError: if it cannot be read, is not a well-formed snapshot, or has an unknown schema
    """
    labeled = state_dir / ref / 'snapshot.json'
    path    = labeled if labeled.is_file() else Path(ref)
    try:
        doc = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise SnapshotError(f'cannot load snapshot {ref!r}: {exc}') from exc
    if not isinstance(doc, dict):
        raise SnapshotError(f'snapshot {ref!r} is malformed: top level must be an object')
    if doc.get('schema') != SCHEMA_VERSION:
        raise SnapshotError(f'snapshot {ref!r} has schema {doc.get("schema")!r}, expected {SCHEMA_VERSION}')

    entries = doc.get('entries')
    if not isinstance(entries, dict):
        raise SnapshotError(f'snapshot {ref!r} is malformed: "entries" must be an object')
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in entries.items()):
        raise SnapshotError(f'snapshot {ref!r} is malformed: "entries" must map strings to strings')

    return doc


@dataclass
class SnapshotDiff:
    """
    Differences between two snapshots.
    """
    added:   dict[str, str]                           = field(default_factory=dict)
    removed: dict[str, str]                           = field(default_factory=dict)
    changed: dict[str, tuple[str, str]]               = field(default_factory=dict)
    info:    dict[str, tuple[str | None, str | None]] = field(default_factory=dict)
    ignored: int                                      = 0

    @property
    def clean(self) -> bool:
        """
        Whether there are no failing differences (informational and ignored differences do not count).
        """
        return not (self.added or self.removed or self.changed)


def diff_entries(before: dict[str, str], after: dict[str, str], ignore: list[str]) -> SnapshotDiff:
    """
    Compare two entry maps.

    :param before: entries of the earlier snapshot
    :param after: entries of the later snapshot
    :param ignore: ``fnmatch`` patterns of keys whose differences are allowed
    :return: the classified differences
    """
    result = SnapshotDiff()

    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        if old == new:
            continue

        if any(fnmatch.fnmatchcase(key, pattern) for pattern in ignore):
            result.ignored += 1
        elif key.startswith(INFO_PREFIXES):
            result.info[key] = (old, new)
        elif old is None:
            result.added[key] = after[key]
        elif new is None:
            result.removed[key] = before[key]
        else:
            result.changed[key] = (old, new)

    return result


def format_diff(diff: SnapshotDiff) -> str:
    """
    Render a diff as text, one difference per line, ending with a summary line.

    :param diff: the diff to render
    :return: multi-line text
    """
    lines =  [f'added    {key} = {value}'       for key, value      in diff.added.items()]
    lines += [f'removed  {key} (was {value})'   for key, value      in diff.removed.items()]
    lines += [f'changed  {key}: {old} -> {new}' for key, (old, new) in diff.changed.items()]
    lines += [f'info     {key}: {old} -> {new}' for key, (old, new) in diff.info.items()]
    lines.append(
        f'{len(diff.added)} added, '
        f'{len(diff.removed)} removed, '
        f'{len(diff.changed)} changed, '
        f'{diff.ignored} ignored'
    )
    return '\n'.join(lines)


def load_ignore(path: Path | None) -> list[str]:
    """
    Read an allowlist file of the form ``{"ignore": ["pattern", ...]}``.

    :param path: allowlist file, or ``None`` for no allowlist
    :return: the patterns
    :raises SnapshotError: if the file cannot be read or has the wrong shape
    """
    if path is None:
        return []

    try:
        data     = json.loads(path.read_text())
        patterns = data['ignore']
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SnapshotError(f'cannot read allowlist {path}: {exc}') from exc

    if (not isinstance(patterns, list)) or (not all(isinstance(p, str) for p in patterns)):
        raise SnapshotError(f'allowlist {path}: "ignore" must be a list of strings')
    return patterns


DEGRADED_VALUES = {
    'index:': frozenset({'<unavailable>', '<unreadable>'}),
    'tools:': frozenset({'<unavailable>'}),
    'json:':  frozenset({'<unparsable>', '<missing>'}),
}


def degraded_entries(entries: dict[str, str]) -> list[str]:
    """
    List the entries recorded where a collector failed, so a snapshot that cannot see a section does not look clean.

    :param entries: snapshot entries
    :return: sorted keys of ``git:_error``, ``ssh:<host>.error``, and the sentinel values in :data:`DEGRADED_VALUES`
    """
    degraded: list[str] = []
    for key, value in entries.items():
        section = key[: key.find(':') + 1]
        if (
            key == 'git:_error'
            or (key.startswith('ssh:') and key.endswith('.error'))
            or value in DEGRADED_VALUES.get(section, ())
        ):
            degraded.append(key)

    return sorted(degraded)


# ==================================================================================================
# Command line
# ==================================================================================================


def parse_probes(items: list[str] | None) -> dict[str, str]:
    """
    Parse ``NAME=URL`` probe options, falling back to the defaults.

    :param items: raw ``--probe-remote`` values
    :return: probe name to remote URL
    :raises SnapshotError: on a malformed item
    """
    if not items:
        return dict(DEFAULT_PROBES)

    probes: dict[str, str] = {}
    for item in items:
        name, sep, url = item.partition('=')
        if not (sep and name and url):
            raise SnapshotError(f'--probe-remote expects NAME=URL (got {item!r})')
        probes[name] = url

    return probes


def cmd_take(args: argparse.Namespace) -> int:
    """
    Handle ``take``.

    :param args: parsed arguments
    :return: exit code
    """
    check_label(args.label)
    home: Path = args.home

    doc = take_snapshot(
        args.label,
        home,
        args.repo or DEFAULT_REPO,
        parse_probes(args.probe_remote),
        args.ssh_host or DEFAULT_SSH_HOSTS,
    )
    if doc.get('inside_claude'):
        print('warning: taken inside Claude Code; take baselines from a plain terminal', file=sys.stderr)

    if degraded := degraded_entries(doc['entries']):
        lines = [f'  {key} = {doc["entries"][key]}' for key in degraded]
        print(
            f'warning: {len(degraded)} degraded entries (a collector failed, so this snapshot cannot detect changes '
            'there):',
            *lines,
            sep='\n',
            file=sys.stderr,
        )

    path = write_snapshot(doc, args.state_dir or default_state_dir(home), force=args.force)
    print(f'snapshot {args.label}: {len(doc["entries"])} entries -> {path}')
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    """
    Handle ``diff``.

    :param args: parsed arguments
    :return: 0 when clean, 1 when there are differences
    """
    state_dir = args.state_dir or default_state_dir(Path.home())
    before    = load_snapshot(args.before, state_dir)
    after     = load_snapshot(args.after, state_dir)

    if (before.get('inside_claude') != after.get('inside_claude')) and (not args.allow_mixed_context):
        raise SnapshotError(
            'snapshots were taken in different contexts (inside vs outside Claude Code); '
            'retake one or pass --allow-mixed-context'
        )

    diff = diff_entries(before['entries'], after['entries'], load_ignore(args.allowlist))
    print(format_diff(diff))
    return 0 if diff.clean else 1


def build_parser() -> argparse.ArgumentParser:
    """
    Build the argument parser.

    :return: parser with ``take`` and ``diff`` subcommands
    """
    parser = argparse.ArgumentParser(description='Capture and compare snapshots of dotfiles-managed machine state.')
    sub    = parser.add_subparsers(dest='command', required=True)

    take = sub.add_parser('take', help='record a snapshot')
    take.add_argument('label')
    take.add_argument('--home',         type=Path, default=Path.home())
    take.add_argument('--repo',         type=Path)
    take.add_argument('--probe-remote', action='append', metavar='NAME=URL')
    take.add_argument('--ssh-host',     action='append', metavar='HOST')
    take.add_argument('--state-dir',    type=Path)
    take.add_argument('--force',        action='store_true')
    take.set_defaults(func=cmd_take)

    diff = sub.add_parser('diff', help='compare two snapshots')
    diff.add_argument('before')
    diff.add_argument('after')
    diff.add_argument('--allowlist',           type=Path)
    diff.add_argument('--state-dir',           type=Path)
    diff.add_argument('--allow-mixed-context', action='store_true')
    diff.set_defaults(func=cmd_diff)

    return parser


def main(argv: list[str] | None = None) -> int:
    """
    Run the command line.

    :param argv: arguments; ``None`` uses ``sys.argv``
    :return: exit code (0 clean, 1 differences, 2 error)
    """
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (SnapshotError, OSError) as exc:
        print(f'error: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
