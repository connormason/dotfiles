"""
Unit tests for scripts/dotfiles/snapshot.py
"""
# The `# pragma: allowlist secret` markers on the fake-credential fixtures push those lines past the width limit
# ruff: noqa: E501
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

import pytest

if TYPE_CHECKING:
    from types import ModuleType

REPO_ROOT   = Path(__file__).resolve().parents[4]
SCRIPT_PATH = REPO_ROOT / 'scripts' / 'dotfiles' / 'snapshot.py'

# Inherited variables that would leak the developer's own configuration into the tests
_SCRUBBED_VARS: tuple[str, ...] = (
    'DOTFILES_REPO',
    'DOTFILES_OVERLAYS_FILE',
    'CLAUDECODE',
)


def _load_module() -> ModuleType:
    """
    Import snapshot.py as module ``dotfiles_snapshot``
    """
    spec = importlib.util.spec_from_file_location('dotfiles_snapshot', SCRIPT_PATH)
    assert spec        is not None
    assert spec.loader is not None

    module = importlib.util.module_from_spec(spec)
    sys.modules['dotfiles_snapshot'] = module
    spec.loader.exec_module(module)
    return module


snapshot = _load_module()


# ==================================================================================================
# Fixtures
# ==================================================================================================


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Drop inherited variables that select layers or the Claude Code context, and pin the OS to darwin
    """
    for var in _SCRUBBED_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv('DOTFILES_OS', 'darwin')


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """
    Fixture repo with lib.sh and one registered overlay, plus an isolated HOME and state directory
    """
    monkeypatch.setenv('DOTFILES_OS', 'darwin')

    repo = tmp_path / 'repo'
    (repo / 'bootstrap').mkdir(parents=True)
    shutil.copy2(REPO_ROOT / 'bootstrap' / 'lib.sh', repo / 'bootstrap' / 'lib.sh')

    overlay = tmp_path / 'overlay'
    overlay.mkdir()

    home = tmp_path / 'home'
    home.mkdir()

    registry = tmp_path / 'overlays'
    registry.write_text(f'# overlays\n{overlay}\n', encoding='utf-8')

    monkeypatch.setenv('HOME',                   str(home))
    monkeypatch.setenv('XDG_CONFIG_HOME',        str(home / '.config'))
    monkeypatch.setenv('DOTFILES_OVERLAYS_FILE', str(registry))

    return {'repo': repo, 'overlay': overlay, 'home': home, 'registry': registry, 'state': tmp_path / 'state'}


# ==================================================================================================
# Helpers
# ==================================================================================================


def _git_supports_hasconfig() -> bool:
    out = snapshot.run_text(['git', '--version'])
    if out is None:
        return False

    parts = out.split()[2].split('.')
    return (int(parts[0]), int(parts[1])) >= (2, 36)


# ==================================================================================================
# Unit tests
# ==================================================================================================


class TestSecretKeys:
    """
    Tests for is_secret_key
    """
    @pytest.mark.parametrize(
        ('name', 'expected'),
        [
            ('GITHUB_TOKEN',                 True),
            ('ANTHROPIC_CUSTOM_HEADERS',     True),
            ('db_password',                  True),
            ('//host/:_authToken',           True),
            ('apiKeyHelper',                 False),
            ('PATH',                         False),
            ('model',                        False),
            ('GITHUB_PAT',                   True),
            ('gh-pat',                       True),
            ('MY_PAT_VALUE',                 True),
            ('path',                         False),
            ('compat',                       False),
            ('PYTHONPATH',                   False),
            ('JIRA_PASS',                    True),
            ('DB_PWD',                       True),
            ('GPG_PASSPHRASE',               True),
            ('SSH_PRIVATE_KEY',              True),
            ('privateKey',                   True),
            ('OPENAI_KEY',                   True),
            ('openai-key',                   True),
            ('sshKey',                       True),
            ('MY_CREDS',                     True),
            ('MY_CRED',                      True),
            ('SLACK_WEBHOOK',                True),
            ('webhookUrl',                   True),
            ('SENTRY_DSN',                   True),
            ('sendemail.smtppass',           True),
            ('sendemail.smtpPass',           True),
            ('imap.pass',                    True),
            ('PASS_FILE',                    True),
            ('HELPER_TOKEN',                 True),
            ('compass',                      False),
            ('COMPASS_HEADING',              False),
            ('proxy.bypass',                 False),
            ('disableBypassPermissionsMode', False),
            ('passthrough',                  False),
            ('PASSIVE_FTP',                  False),
            ('SSH_ASKPASS',                  False),
            ('MONKEY',                       False),
            ('KEYBOARD_LAYOUT',              False),
            ('user.signingkey',              False),
            ('HISTFILE',                     False),
            ('PWDX_HOME',                    False),
            ('dsnotify',                     False),
        ],
    )
    def test_is_secret_key(self, name: str, expected: bool) -> None:
        """
        Test that secret-looking names are flagged and the apiKeyHelper command path is exempt
        """
        assert snapshot.is_secret_key(name) is expected

    @pytest.mark.parametrize(
        ('name', 'expected'),
        [
            ('GIT_AUTHOR_NAME',                       False),
            ('GIT_AUTHOR_EMAIL',                      False),
            ('author',                                False),
            ('authority',                             False),
            ('authorization',                         True),
            ('AUTH_TOKEN',                            True),
            ('credential.helper',                     False),
            ('credential.https://ghe.example.helper', False),
            ('GIT_CREDENTIAL_HELPER',                 False),
            ('CLAUDE_CODE_API_KEY_HELPER_TTL_MS',     False),
            ('apiKeyHelper',                          False),
            ('awsAuthRefresh',                        True),
            ('credential.username',                   True),
            ('HELPER_PASSWORD_FILE',                  True),
            ('GITHUB_TOKEN_HELPER_VALUE',             True),
            ('AUTH_HELPER_RESULT',                    True),
            ('GITHUB_TOKEN_HELPER_TTL_MS',            False),
        ],
    )
    def test_author_and_helper_keys(self, name: str, expected: bool) -> None:
        """
        Test that author keys and helper-named configuration stay visible unless a secret word follows the helper word
        """
        assert snapshot.is_secret_key(name) is expected

    @pytest.mark.parametrize('unit', ['aA', 'a_', 'helper_', 'pass', '_key', 'bypass', 'a'])
    def test_is_secret_key_is_linear_on_adversarial_names(self, unit: str) -> None:
        """
        Test that a 100k-character name is classified in well under a second
        """
        name  = (unit * (100_000 // len(unit) + 1))[:100_000]
        start = time.perf_counter()

        snapshot.is_secret_key(name)
        assert time.perf_counter() - start < 1.0


class TestRedact:
    """
    Tests for redact
    """
    def test_redacts_nested_secret_keys(self) -> None:
        """
        Test that secret values are replaced at every depth while other values survive
        """
        data = {'env': {'API_TOKEN': 'abc', 'KEEP': 'yes'}, 'hooks': [{'password': 'p', 'cmd': 'ls'}]}
        assert snapshot.redact(data) == {
            'env':   {'API_TOKEN': snapshot.REDACTED, 'KEEP': 'yes'},
            'hooks': [{'password': snapshot.REDACTED, 'cmd': 'ls'}],
        }

    def test_redacts_whole_container_under_secret_key(self) -> None:
        """
        Test that a container stored under a secret key is replaced wholesale
        """
        assert snapshot.redact({'credentials': {'user': 'u'}}) == {'credentials': snapshot.REDACTED}


class TestFlatten:
    """
    Tests for flatten
    """
    def test_flattens_dicts_with_dotted_paths(self) -> None:
        """
        Test that nested dicts become dotted paths with JSON-encoded leaves
        """
        assert snapshot.flatten({'a': {'b': 1, 'c': 'x'}}) == {'a.b': '1', 'a.c': '"x"'}

    def test_scalar_lists_use_set_semantics(self) -> None:
        """
        Test that scalar lists are order-insensitive presence entries
        """
        assert snapshot.flatten({'allow': ['b', 'a']}) == {'allow[]"b"': 'present', 'allow[]"a"': 'present'}

    def test_object_lists_are_indexed(self) -> None:
        """
        Test that lists containing objects keep positional indexes
        """
        assert snapshot.flatten({'hooks': [{'cmd': 'x'}]}) == {'hooks[0].cmd': '"x"'}

    def test_empty_containers_are_leaves(self) -> None:
        """
        Test that empty dicts and lists are recorded as leaf values
        """
        assert snapshot.flatten({'a': {}, 'b': []}) == {'a': '{}', 'b': '[]'}


class TestRunHelpers:
    """
    Tests for run_capture and run_text
    """
    def test_run_text_returns_stdout(self) -> None:
        """
        Test that run_text returns stdout of a successful command
        """
        assert snapshot.run_text(['echo', 'hi']) == 'hi\n'

    def test_run_text_none_on_failure(self) -> None:
        """
        Test that run_text returns None for a failing command
        """
        assert snapshot.run_text(['false']) is None

    def test_run_text_none_when_missing(self) -> None:
        """
        Test that run_text returns None when the executable does not exist
        """
        assert snapshot.run_text(['definitely-not-a-real-command-xyz']) is None

    def test_non_utf8_output_is_replaced(self) -> None:
        """
        Test that undecodable child output becomes replacement characters instead of raising
        """
        assert snapshot.run_text(['printf', 'a\\377b']) == 'a�b'


HELLO_SHA256 = '2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824'  # pragma: allowlist secret


class TestStowTargets:
    """
    Tests for stow_targets
    """
    def test_lists_package_files_and_skips_stow_metadata(self, tmp_path: Path) -> None:
        """
        Test that package files map to HOME-relative paths while stow metadata files are skipped
        """
        stow = tmp_path / 'stow'
        (stow / 'shell').mkdir(parents=True)
        (stow / 'shell' / '.zshrc').write_text('x')
        (stow / 'git' / '.config' / 'git').mkdir(parents=True)
        (stow / 'git' / '.config' / 'git' / 'config').write_text('y')
        (stow / 'git' / 'README.md').write_text('docs')
        (stow / 'git' / '.dotfiles-os').write_text('darwin')
        assert snapshot.stow_targets(stow, 'darwin') == {'.zshrc', '.config/git/config'}

    def test_missing_directory_is_empty(self, tmp_path: Path) -> None:
        """
        Test that a nonexistent stow directory yields no targets
        """
        assert snapshot.stow_targets(tmp_path / 'nope', 'darwin') == set()

    def test_prunes_names_stow_sh_never_links(self, tmp_path: Path) -> None:
        """
        Test that editor backup directories and .DS_Store files inside a package are not recorded
        """
        pkg = tmp_path / 'stow' / 'claude' / '.claude' / 'rules'
        (pkg / '.backups').mkdir(parents=True)
        (pkg / '.backups' / 'old.md').write_text('x')
        (pkg / 'testing.md').write_text('y')
        (pkg / '.DS_Store').write_text('z')
        assert snapshot.stow_targets(tmp_path / 'stow', 'linux') == {'.claude/rules/testing.md'}

    def test_packages_excluded_by_os_marker_are_invisible(self, tmp_path: Path) -> None:
        """
        Test that a package whose .dotfiles-os omits the OS contributes nothing on it
        """
        stow = tmp_path / 'stow'
        (stow / 'mac-only').mkdir(parents=True)
        (stow / 'mac-only' / '.macrc').write_text('x')
        (stow / 'mac-only' / '.dotfiles-os').write_text('# macOS only\ndarwin\n')
        (stow / 'both').mkdir()
        (stow / 'both' / '.bothrc').write_text('y')
        (stow / 'both' / '.dotfiles-os').write_text('darwin\nlinux\n')

        assert snapshot.stow_targets(stow, 'darwin') == {'.macrc', '.bothrc'}
        assert snapshot.stow_targets(stow, 'linux')  == {'.bothrc'}


class TestPackageApplies:
    """
    Tests for package_applies, which mirrors package_os_ok in stow.sh
    """
    def test_no_marker_applies_everywhere(self, tmp_path: Path) -> None:
        """
        Test that a package without a .dotfiles-os file applies to every OS
        """
        assert snapshot.package_applies(tmp_path, 'darwin')
        assert snapshot.package_applies(tmp_path, 'linux')

    @pytest.mark.parametrize(
        ('content', 'os_id', 'expected'),
        [
            ('darwin\n',                    'darwin', True),
            ('darwin\n',                    'linux',  False),
            ('linux # servers\n\n',         'linux',  True),
            ('  darwin  \n# note\nlinux\n', 'linux',  True),
            ('darwin',                      'linux',  False),
        ],
    )
    def test_marker_lists_applicable_systems(self, tmp_path: Path, content: str, os_id: str, expected: bool) -> None:
        """
        Test that the marker is read one OS id per line with comments and whitespace ignored
        """
        (tmp_path / '.dotfiles-os').write_text(content)
        assert snapshot.package_applies(tmp_path, os_id) is expected

    @pytest.mark.parametrize(('content', 'message'), [('freebsd\n', 'unknown OS'), ('# nothing\n\n', 'lists no OS')])
    def test_invalid_marker_is_an_error(self, tmp_path: Path, content: str, message: str) -> None:
        """
        Test that an unknown OS id or an empty marker is refused, as stow.sh refuses it
        """
        (tmp_path / '.dotfiles-os').write_text(content)
        with pytest.raises(snapshot.SnapshotError, match=message):
            snapshot.package_applies(tmp_path, 'darwin')


class TestCurrentOs:
    """
    Tests for current_os
    """
    def test_override_wins(self) -> None:
        """
        Test that DOTFILES_OS selects the OS, as in dotfiles_os in lib.sh
        """
        assert snapshot.current_os({'DOTFILES_OS': 'linux'})  == 'linux'
        assert snapshot.current_os({'DOTFILES_OS': 'darwin'}) == 'darwin'

    def test_invalid_override_is_an_error(self) -> None:
        """
        Test that an OS id the engine does not support is refused
        """
        with pytest.raises(snapshot.SnapshotError, match='unsupported OS'):
            snapshot.current_os({'DOTFILES_OS': 'plan9'})

    def test_detects_the_running_kernel(self) -> None:
        """
        Test that without an override the kernel decides
        """
        expected = {'Darwin': 'darwin', 'Linux': 'linux'}[os.uname().sysname]
        assert snapshot.current_os({}) == expected


class TestLayers:
    """
    Tests for layers, which resolves roots through bootstrap/lib.sh
    """
    def test_base_first_then_registered_overlays(self, world: dict[str, Path]) -> None:
        """
        Test that the repo root comes first and each registered overlay follows
        """
        roots = snapshot.layers(world['repo'])
        assert [r.resolve() for r in roots] == [world['repo'].resolve(), world['overlay'].resolve()]

    def test_missing_registry_means_base_only(self, world: dict[str, Path]) -> None:
        """
        Test that without a registry file the base repository is the only layer
        """
        world['registry'].unlink()
        assert [r.resolve() for r in snapshot.layers(world['repo'])] == [world['repo'].resolve()]

    def test_tilde_entries_expand_against_the_given_home(self, world: dict[str, Path], tmp_path: Path) -> None:
        """
        Test that a ~/ registry entry resolves under the home passed to layers, not the caller's HOME
        """
        other = tmp_path / 'other-home'
        (other / 'ov').mkdir(parents=True)
        world['registry'].write_text('~/ov\n', encoding='utf-8')

        roots = snapshot.layers(world['repo'], other)
        assert [r.resolve() for r in roots] == [world['repo'].resolve(), (other / 'ov').resolve()]

    def test_registry_naming_a_missing_overlay_is_an_error(self, world: dict[str, Path], tmp_path: Path) -> None:
        """
        Test that lib.sh's complaint about a missing overlay surfaces as a SnapshotError
        """
        world['registry'].write_text(f'{tmp_path / "gone"}\n', encoding='utf-8')
        with pytest.raises(snapshot.SnapshotError, match='overlay not found'):
            snapshot.layers(world['repo'])

    def test_repo_without_lib_sh_is_an_error(self, tmp_path: Path) -> None:
        """
        Test that a directory that is not a dotfiles repository is refused
        """
        with pytest.raises(snapshot.SnapshotError):
            snapshot.layers(tmp_path)


class TestRenderTargets:
    """
    Tests for render_targets
    """
    def test_repo_without_render_script_has_none(self, tmp_path: Path) -> None:
        """
        Test that a repository lacking scripts/dotfiles/render.py reports no rendered files
        """
        assert snapshot.render_targets(tmp_path) == []

    def test_lists_the_script_output(self, tmp_path: Path) -> None:
        """
        Test that the lines printed by render.py --list-targets are returned
        """
        script = tmp_path / 'scripts' / 'dotfiles' / 'render.py'
        script.parent.mkdir(parents=True)
        script.write_text('print(".claude/settings.json")\nprint("Library/x.json")\n')
        assert snapshot.render_targets(tmp_path) == ['.claude/settings.json', 'Library/x.json']

    def test_failing_script_is_an_error(self, tmp_path: Path) -> None:
        """
        Test that a render.py that exits non-zero fails the snapshot instead of silently dropping rendered files
        """
        script = tmp_path / 'scripts' / 'dotfiles' / 'render.py'
        script.parent.mkdir(parents=True)
        script.write_text('import sys\nprint("bad layer", file=sys.stderr)\nsys.exit(2)\n')
        with pytest.raises(snapshot.SnapshotError, match='bad layer'):
            snapshot.render_targets(tmp_path)

    def test_real_repository_targets_are_listed(self, world: dict[str, Path]) -> None:
        """
        Test against the real render.py that the Claude settings file is among the targets
        """
        shutil.copytree(REPO_ROOT / 'scripts' / 'dotfiles', world['repo'] / 'scripts' / 'dotfiles')
        assert '.claude/settings.json' in snapshot.render_targets(world['repo'])


class TestDescribePath:
    """
    Tests for describe_path and describe_secret
    """
    def test_regular_file_records_mode_and_hash(self, tmp_path: Path) -> None:
        """
        Test that a regular file is recorded with its mode and SHA-256
        """
        target = tmp_path / '.zshrc'
        target.write_text('hello')
        target.chmod(0o644)

        entries = snapshot.describe_path(tmp_path, '.zshrc')
        assert entries == {'paths:.zshrc': f'file 0644 {HELLO_SHA256}'}

    def test_symlink_hashes_resolved_content_and_records_link(self, tmp_path: Path) -> None:
        """
        Test that a symlink is hashed by resolved content and its target is recorded separately
        """
        (tmp_path / 'real').write_text('hello')
        (tmp_path / '.zshrc').symlink_to('real')

        entries = snapshot.describe_path(tmp_path, '.zshrc')
        assert entries['links:.zshrc'] == 'real'
        assert entries['paths:.zshrc'].startswith('file ')
        assert entries['paths:.zshrc'].endswith(HELLO_SHA256)

    @pytest.mark.parametrize(
        ('setup', 'expected'),
        [
            ('missing', 'missing'),
            ('dir',     'dir'),
            ('broken',  'broken-symlink'),
        ],
    )
    def test_non_file_states(self, tmp_path: Path, setup: str, expected: str) -> None:
        """
        Test the recorded state for missing paths, directories, and broken symlinks
        """
        if setup == 'dir':
            (tmp_path / 'x').mkdir()
        elif setup == 'broken':
            (tmp_path / 'x').symlink_to('nowhere')
        assert snapshot.describe_path(tmp_path, 'x')['paths:x'] == expected

    def test_secret_file_records_mode_and_size_only(self, tmp_path: Path) -> None:
        """
        Test that credential files never have their content or hash recorded
        """
        netrc = tmp_path / '.netrc'
        netrc.write_text('machine h password hunter2')
        netrc.chmod(0o600)

        entries = snapshot.describe_secret(tmp_path, '.netrc')
        assert entries == {'secrets:.netrc': 'file 0600 26'}
        assert 'hunter2' not in str(entries)


class TestCollectPaths:
    """
    Tests for collect_paths
    """
    def test_combines_stow_extra_and_secret_paths(self, tmp_path: Path) -> None:
        """
        Test that stow targets, fixed extras, and credential files are all collected without leaking secrets
        """
        home = tmp_path / 'home'
        stow = tmp_path / 'stow'

        (stow / 'git' / '.config' / 'gh').mkdir(parents=True)
        (stow / 'git' / '.config' / 'gh' / 'hosts.yml').write_text('oauth_token: abc')
        (stow / 'shell').mkdir()
        (stow / 'shell' / '.profile').write_text('p')
        home.mkdir()
        (home / '.profile').write_text('p')
        (home / '.netrc').write_text('machine h password hunter2')

        entries = snapshot.collect_paths(home, [stow], 'darwin')
        assert entries['paths:.profile'].startswith('file ')
        assert entries['paths:.zshrc'] == 'missing'
        assert entries['secrets:.netrc'].startswith('file ')

        assert 'secrets:.config/gh/hosts.yml'   in entries
        assert 'paths:.config/gh/hosts.yml' not in entries

        assert 'hunter2'     not in str(entries)
        assert 'oauth_token' not in str(entries)

    def test_rendered_targets_are_hashed_like_stowed_paths(self, tmp_path: Path) -> None:
        """
        Test that files render.py writes are recorded under paths: even when no package provides them
        """
        home = tmp_path / 'home'
        (home / '.config' / 'app').mkdir(parents=True)
        (home / '.config' / 'app' / 'settings.json').write_text('{}')

        entries = snapshot.collect_paths(home, [], 'linux', ['.config/app/settings.json'])
        assert entries['paths:.config/app/settings.json'].startswith('file ')

    def test_packages_from_every_layer_are_collected(self, tmp_path: Path) -> None:
        """
        Test that targets of several stow directories merge, while OS-excluded packages stay out
        """
        home = tmp_path / 'home'
        home.mkdir()

        base, overlay = tmp_path / 'base' / 'stow', tmp_path / 'overlay' / 'stow'
        (base / 'shell').mkdir(parents=True)
        (base / 'shell' / '.profile').write_text('p')
        (overlay / 'work-shell').mkdir(parents=True)
        (overlay / 'work-shell' / '.profile.local').write_text('w')
        (overlay / 'mac').mkdir()
        (overlay / 'mac' / '.macrc').write_text('m')
        (overlay / 'mac' / '.dotfiles-os').write_text('darwin\n')

        entries = snapshot.collect_paths(home, [base, overlay], 'linux')
        assert 'paths:.profile'       in entries
        assert 'paths:.profile.local' in entries
        assert 'paths:.macrc'     not in entries


PROBE_OUTPUT = """\
banner line printed by the user's zshrc
@@SECTION path
/opt/homebrew/bin
/usr/bin

@@SECTION fpath
/usr/share/zsh/site-functions
@@SECTION alias
ll='ls -l'
@@SECTION functions
_comp_helper
mkcd
@@SECTION env
"""
ENV_RECORDS = [
    'HOME=/Users/test',
    'PATH=/opt/homebrew/bin:/usr/bin',
    'GITHUB_TOKEN=ghp_secret',
    'SHLVL=2',
    'ITERM_SESSION_ID=w0t0p0',
    'EDITOR=nvim',
]
# ``env -0`` terminates every record with NUL, so values may safely contain newlines
PROBE_OUTPUT += ''.join(f'{record}\0' for record in ENV_RECORDS)


class TestShellProbe:
    """
    Tests for split_sections, shell_entries, and collect_shell
    """
    def test_split_sections_drops_banner_and_keeps_order(self) -> None:
        """
        Test that output before the first marker is discarded and sections keep their lines
        """
        sections = snapshot.split_sections(PROBE_OUTPUT)
        assert list(sections) == ['path', 'fpath', 'alias', 'functions', 'env']
        assert sections['path'] == ['/opt/homebrew/bin', '/usr/bin', '']

    def test_shell_entries(self) -> None:
        """
        Test PATH ordering, aliases, functions, and env filtering and redaction
        """
        entries = snapshot.shell_entries(snapshot.split_sections(PROBE_OUTPUT))
        assert entries['PATH-order']                          == '/opt/homebrew/bin:/usr/bin'
        assert entries['PATH:/usr/bin']                       == 'present'
        assert entries['FPATH:/usr/share/zsh/site-functions'] == 'present'
        assert entries['alias:ll']                            == "'ls -l'"
        assert entries['func:mkcd']                           == 'defined'

        assert 'func:_comp_helper' not in entries

        assert entries['env:EDITOR']       == 'nvim'
        assert entries['env:GITHUB_TOKEN'] == snapshot.REDACTED

        assert 'env:SHLVL'            not in entries
        assert 'env:ITERM_SESSION_ID' not in entries
        assert 'env:PATH'             not in entries

    def test_multiline_secret_value_does_not_leak_continuation_lines(self) -> None:
        """
        Test that continuation lines of a multi-line secret value never become separate env entries
        """
        text = (
            '@@SECTION env\n'
            'DEPLOY_TOKEN=-----BEGIN\nFOO=bar\n-----END\0'
            'NOTE=line one\nline two\0'
            'EDITOR=nvim\0'
        )
        entries = snapshot.shell_entries(snapshot.split_sections(text))
        assert entries['env:DEPLOY_TOKEN'] == snapshot.REDACTED

        assert 'env:FOO' not in entries
        assert 'bar'     not in str(entries)

        assert entries['env:NOTE']   == 'line one\nline two'
        assert entries['env:EDITOR'] == 'nvim'

    def test_alias_values_are_scrubbed_of_embedded_credentials(self) -> None:
        """
        Test that tokens and bearer credentials inside alias values are redacted while the rest of the alias survives
        """
        sections = {
            'alias': [
                "foo='tool --token=abc123 --verbose'",                      # pragma: allowlist secret
                "curl='curl -H \"Authorization: Bearer abc123def\" -s'",    # pragma: allowlist secret
                "ll='ls -l'",
            ],
        }
        entries = snapshot.shell_entries(sections)
        joined  = str(entries)

        assert 'abc123' not in joined
        assert entries['alias:foo']  == f"'tool --token={snapshot.REDACTED} --verbose'"
        assert entries['alias:curl'] == f"'curl -H \"Authorization: Bearer {snapshot.REDACTED}\" -s'"
        assert entries['alias:ll']   == "'ls -l'"

    def test_authorization_flag_in_alias_and_env_is_scrubbed(self) -> None:
        """
        Test that --authorization arguments are redacted in alias and env values while --author is untouched
        """
        text = (
            '@@SECTION alias\n'
            "call='curl --authorization abc123 --author=bob'\n"     # pragma: allowlist secret
            '@@SECTION env\n'
            'CURL_OPTS=--authorization=abc123 --author bob\0'       # pragma: allowlist secret
        )
        entries = snapshot.shell_entries(snapshot.split_sections(text))

        assert 'abc123' not in str(entries)
        assert entries['alias:call']    == f"'curl --authorization {snapshot.REDACTED} --author=bob'"
        assert entries['env:CURL_OPTS'] == f'--authorization={snapshot.REDACTED} --author bob'

    def test_env_values_are_scrubbed_of_url_credentials(self) -> None:
        """
        Test that URL userinfo in a non-secret-named variable is redacted while the host survives
        """
        text = (
            '@@SECTION env\n'
            'HTTPS_PROXY=http://user:S3CRETPW@proxy.example:8080\0'  # pragma: allowlist secret
            'EDITOR=nvim\0'
        )
        entries = snapshot.shell_entries(snapshot.split_sections(text))

        assert 'S3CRETPW' not in str(entries)
        assert entries['env:HTTPS_PROXY'] == f'http://{snapshot.REDACTED}@proxy.example:8080'
        assert entries['env:EDITOR']      == 'nvim'

    def test_scheme_less_credentials_in_env_and_alias_are_scrubbed(self) -> None:
        """
        Test that scheme-less user:password@host in an env value or alias body is redacted and the host survives
        """
        text = (
            '@@SECTION alias\n'
            "tun='nc u:S3CRETPW@host 22'\n"                 # pragma: allowlist secret
            '@@SECTION env\n'
            'http_proxy=u:S3CRETPW@proxy.example:8080\0'    # pragma: allowlist secret
            'EDITOR=nvim\0'
        )
        entries = snapshot.shell_entries(snapshot.split_sections(text))

        assert 'S3CRETPW' not in str(entries)
        assert entries['env:http_proxy'] == f'{snapshot.REDACTED}@proxy.example:8080'
        assert entries['alias:tun']      == f"'nc {snapshot.REDACTED}@host 22'"
        assert entries['env:EDITOR']     == 'nvim'

    def test_new_credential_forms_in_env_and_alias(self) -> None:
        """
        Test widened key names, author visibility, headers, and inline assignments across env and alias values
        """
        text = (
            '@@SECTION alias\n'
            "ghpr='GITHUB_TOKEN=ghp_abc123def456 gh pr list'\n"             # pragma: allowlist secret
            "api='curl -H \"Authorization: token ghp_abc123def456\" -s'\n"  # pragma: allowlist secret
            '@@SECTION env\n'
            'JIRA_PASS=hunter2hunter2\0'                                    # pragma: allowlist secret
            'DB_PWD=hunter2hunter2\0'                                       # pragma: allowlist secret
            'SLACK_WEBHOOK=https://hooks.example/T0/B0/hunter2hunter2\0'    # pragma: allowlist secret
            'GIT_AUTHOR_NAME=Connor Mason\0'
            'GIT_AUTHOR_EMAIL=me@example.com\0'
            'CURL_HDR=X-Api-Key: hunter2hunter2\0'                          # pragma: allowlist secret
        )
        entries = snapshot.shell_entries(snapshot.split_sections(text))

        assert 'hunter2hunter2'   not in str(entries)
        assert 'ghp_abc123def456' not in str(entries)

        assert entries['env:JIRA_PASS']        == snapshot.REDACTED
        assert entries['env:DB_PWD']           == snapshot.REDACTED
        assert entries['env:SLACK_WEBHOOK']    == snapshot.REDACTED
        assert entries['env:GIT_AUTHOR_NAME']  == 'Connor Mason'
        assert entries['env:GIT_AUTHOR_EMAIL'] == 'me@example.com'
        assert entries['env:CURL_HDR']         == f'X-Api-Key: {snapshot.REDACTED}'
        assert entries['alias:ghpr']           == f"'GITHUB_TOKEN={snapshot.REDACTED} gh pr list'"
        assert entries['alias:api']            == f"'curl -H \"Authorization: token {snapshot.REDACTED}\" -s'"

    def test_collect_shell_uses_probe_output(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that collect_shell runs an interactive zsh and parses its sections
        """
        calls: list[list[str]] = []

        def fake_run(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, PROBE_OUTPUT, '')

        monkeypatch.setattr(snapshot, 'run_capture', fake_run)
        entries = snapshot.collect_shell()
        assert calls[0][:3] == ['zsh', '-i', '-c']
        assert entries['env:EDITOR'] == 'nvim'

    def test_collect_shell_raises_when_probe_produced_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that a broken shell startup is an error rather than an empty section
        """
        monkeypatch.setattr(snapshot, 'run_capture', lambda *a, **k: None)
        with pytest.raises(snapshot.SnapshotError):
            snapshot.collect_shell()

    def test_collect_shell_raises_when_env_section_is_empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that an env section with no records (an env without -0 support) is an error, not an empty environment
        """
        out = '@@SECTION path\n/usr/bin\n@@SECTION env\n'
        monkeypatch.setattr(snapshot, 'run_capture', lambda cmd, **_: subprocess.CompletedProcess(cmd, 0, out, ''))
        with pytest.raises(snapshot.SnapshotError, match='no environment records'):
            snapshot.collect_shell()

    def test_volatile_session_variables_are_dropped(self) -> None:
        """
        Test that terminal-multiplexer, virtualenv, askpass, and VS Code session variables are not recorded
        """
        records = [
            'TMUX=/private/tmp/tmux-501/default,123,0',
            'TMUX_PANE=%3',
            'VIRTUAL_ENV=/Users/me/dotfiles/.venv',
            'VIRTUAL_ENV_PROMPT=dotfiles',
            'GIT_ASKPASS=/Applications/VS Code.app/askpass.sh',
            'VSCODE_GIT_IPC_HANDLE=/tmp/vscode-git-1.sock',
            'VSCODE_INJECTION=1',
            'ZDOTDIR=/Users/me/.config/zsh',
            'UV_INDEX_URL=https://pypi.example/simple',
        ]
        text    = '@@SECTION env\n' + ''.join(f'{record}\0' for record in records)
        entries = snapshot.shell_entries(snapshot.split_sections(text))
        assert entries == {
            'PATH-order': '',
            'FPATH-order': '',
            'env:ZDOTDIR': '/Users/me/.config/zsh',
            'env:UV_INDEX_URL': 'https://pypi.example/simple',
        }

    @pytest.mark.skipif(shutil.which('zsh') is None, reason='zsh not available')
    def test_collect_shell_with_real_zsh(self, tmp_path: Path) -> None:
        """
        Test the probe against a real interactive zsh with an empty startup file
        """
        (tmp_path / '.zshrc').write_text('alias zz="echo zz"\n')
        env     = {**os.environ, 'HOME': str(tmp_path), 'ZDOTDIR': str(tmp_path)}
        entries = snapshot.collect_shell(env=env)

        assert entries['alias:zz'] in {'"echo zz"', "'echo zz'", 'echo zz'}
        assert entries['env:HOME'] == str(tmp_path)
        assert 'PATH-order' in entries

    @pytest.mark.skipif(shutil.which('zsh') is None, reason='zsh not available')
    def test_collect_shell_with_real_zsh_multiline_secret(self, tmp_path: Path) -> None:
        """
        Test that a real multi-line secret variable is redacted and its continuation lines are not parsed as variables
        """
        (tmp_path / '.zshrc').write_text('')
        env = {
            **os.environ,
            'HOME': str(tmp_path),
            'ZDOTDIR': str(tmp_path),
            'DEPLOY_TOKEN': '-----BEGIN\nZZZ=secretcontinuation\n-----END',
        }

        entries = snapshot.collect_shell(env=env)
        assert entries['env:DEPLOY_TOKEN'] == snapshot.REDACTED
        assert 'env:ZZZ' not in entries
        assert 'secretcontinuation' not in str(entries)


class TestCollectGit:
    """
    Tests for collect_git
    """
    @pytest.mark.skipif(not _git_supports_hasconfig(), reason='git >= 2.36 required for hasconfig')
    def test_identity_switches_by_remote(self, tmp_path: Path) -> None:
        """
        Test that the identity probe reflects includeIf hasconfig:remote rules and redacts credential config
        """
        (tmp_path / 'personal.inc').write_text('[user]\n\temail = me@personal.example\n')
        (tmp_path / '.gitconfig').write_text(
            '[user]\n\tname = Test User\n\temail = me@work.example\n'
            '[credential]\n\thelper = secretive\n'
            f'[includeIf "hasconfig:remote.*.url:git@github.com:me/**"]\n\tpath = {tmp_path}/personal.inc\n'
        )

        env     = {'HOME': str(tmp_path), 'PATH': os.environ['PATH'], 'GIT_CONFIG_NOSYSTEM': '1'}
        probes  = {'personal': 'git@github.com:me/x.git', 'work': 'git@ghe.example:me/x.git'}
        entries = snapshot.collect_git(probes, env=env)

        assert entries['identity:personal.user.email'] == 'me@personal.example'
        assert entries['identity:work.user.email']     == 'me@work.example'
        assert entries['identity:work.user.name']      == 'Test User'
        assert entries['git:credential.helper']        == 'secretive'

    def test_values_are_scrubbed_of_embedded_credentials(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that headers, secret flags, scheme-less userinfo, and inline assignments inside git values are redacted
        """
        records = [
            ('alias.api', '!curl -H "Authorization: Bearer ghp_abc123def456" -s'),            # pragma: allowlist secret
            ('alias.gl', '!curl -H "PRIVATE-TOKEN: glpat-abc123def456" https://gl.example'),  # pragma: allowlist secret
            ('alias.tok', '!mycli --token ghp_abc123def456 sync'),                            # pragma: allowlist secret
            ('http.proxy', 'u:S3CRETPW@proxy.example:8080'),                                  # pragma: allowlist secret
            ('alias.pr', '!GITHUB_TOKEN=ghp_abc123def456 gh pr list'),                        # pragma: allowlist secret
            ('credential.helper', '!f() { echo password=S3CRETPW; }; f'),                     # pragma: allowlist secret
            ('alias.lg', 'log --author=Connor --pretty=format:%an'),
        ]

        listing = ''.join(f'global\0{key}\n{value}\0' for key, value in records)
        monkeypatch.setattr(snapshot, 'run_text', lambda cmd, **_: listing if '--list' in cmd else None)
        entries = snapshot.collect_git({})

        assert 'ghp_abc123def456'   not in str(entries)
        assert 'glpat-abc123def456' not in str(entries)
        assert 'S3CRETPW'           not in str(entries)

        assert entries['git:alias.api']         == f'!curl -H "Authorization: Bearer {snapshot.REDACTED}" -s'
        assert entries['git:alias.gl']          == f'!curl -H "PRIVATE-TOKEN: {snapshot.REDACTED}" https://gl.example'
        assert entries['git:alias.tok']         == f'!mycli --token {snapshot.REDACTED} sync'
        assert entries['git:http.proxy']        == f'{snapshot.REDACTED}@proxy.example:8080'
        assert entries['git:alias.pr']          == f'!GITHUB_TOKEN={snapshot.REDACTED} gh pr list'
        assert entries['git:credential.helper'] == f'!f() {{ echo password={snapshot.REDACTED}; }}; f'
        assert entries['git:alias.lg']          == 'log --author=Connor --pretty=format:%an'

    def test_secret_named_values_stay_redacted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that secret-named keys such as sendemail.smtppass are still redacted outright
        """
        listing = 'global\0sendemail.smtppass\nhunter2\0global\0user.name\nT\0'  # pragma: allowlist secret
        monkeypatch.setattr(snapshot, 'run_text', lambda cmd, **_: listing if '--list' in cmd else None)

        entries = snapshot.collect_git({})
        assert entries['git:sendemail.smtppass'] == snapshot.REDACTED
        assert entries['git:user.name']          == 'T'

    def test_unset_identity_is_marked(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that a missing identity is recorded explicitly instead of being dropped
        """
        def fake_run_text(cmd: list[str], **_: object) -> str | None:
            return 'global\0a.b\nc\0' if '--list' in cmd else None

        monkeypatch.setattr(snapshot, 'run_text', fake_run_text)
        entries = snapshot.collect_git({'p': 'git@h:o/r.git'})

        assert entries['git:a.b']               == 'c'
        assert entries['identity:p.user.email'] == '<unset>'

    def test_repo_local_config_is_not_captured(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that running inside a repository neither leaks its local credentials nor mixes its identity into globals
        """
        home = tmp_path / 'home'
        home.mkdir()
        (home / '.gitconfig').write_text('[user]\n\temail = global@example.test\n')

        repo = tmp_path / 'repo'
        subprocess.run(['git', 'init', '-q', str(repo)], check=True)

        origin = 'https://x:S3CRETPW@host/o/r.git'          # pragma: allowlist secret
        subprocess.run(['git', '-C', str(repo), 'remote', 'add', 'origin', origin],            check=True)
        subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'local@example.test'], check=True)
        monkeypatch.chdir(repo)

        env     = {'HOME': str(home), 'PATH': os.environ['PATH'], 'GIT_CONFIG_NOSYSTEM': '1'}
        entries = snapshot.collect_git({}, env=env)

        assert 'S3CRETPW'              not in str(entries)
        assert 'git:remote.origin.url' not in entries

        assert entries['git:user.email'] == 'global@example.test'

    def test_url_userinfo_in_key_is_scrubbed(self, tmp_path: Path) -> None:
        """
        Test that credentials embedded in a config key such as url.<base>.insteadOf never reach an entry
        """
        config = '[url "https://u:tok123@h.example/"]\n\tinsteadOf = x\n'  # pragma: allowlist secret
        (tmp_path / '.gitconfig').write_text(config)

        env     = {'HOME': str(tmp_path), 'PATH': os.environ['PATH'], 'GIT_CONFIG_NOSYSTEM': '1'}
        entries = snapshot.collect_git({}, env=env)

        assert 'tok123' not in str(entries)
        assert entries['git:url.https://<redacted>@h.example/.insteadof'] == 'x'

    def test_url_userinfo_in_value_is_scrubbed(self, tmp_path: Path) -> None:
        """
        Test that credentials embedded in a config value never reach an entry
        """
        config = '[remote "r"]\n\turl = https://u:tok456@h.example/o/r.git\n'  # pragma: allowlist secret
        (tmp_path / '.gitconfig').write_text(config)

        env     = {'HOME': str(tmp_path), 'PATH': os.environ['PATH'], 'GIT_CONFIG_NOSYSTEM': '1'}
        entries = snapshot.collect_git({}, env=env)

        assert 'tok456' not in str(entries)
        assert entries['git:remote.r.url'] == 'https://<redacted>@h.example/o/r.git'

    def test_multiline_value_does_not_leak_continuation_lines(self, tmp_path: Path) -> None:
        """
        Test that a multi-line value stays inside its record and its continuation lines are not parsed as keys
        """
        (tmp_path / '.gitconfig').write_text('[alias]\n\tfoo = "line1\\nhunter2=x"\n[user]\n\tname = T\n')

        env     = {'HOME': str(tmp_path), 'PATH': os.environ['PATH'], 'GIT_CONFIG_NOSYSTEM': '1'}
        entries = snapshot.collect_git({}, env=env)

        assert 'git:hunter2' not in entries
        assert 'hunter2'     not in str(entries)

        assert entries['git:user.name'] == 'T'

    def test_local_and_command_scopes_are_dropped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that only system and global scoped records are kept
        """
        listing = 'system\0a.s\n1\0global\0a.g\n2\0local\0a.l\n3\0worktree\0a.w\n4\0command\0a.c\n5\0global\0a.flag\0'
        monkeypatch.setattr(snapshot, 'run_text', lambda cmd, **_: listing if '--list' in cmd else None)

        entries = {k: v for k, v in snapshot.collect_git({}).items() if k.startswith('git:')}
        assert entries == {'git:a.s': '1', 'git:a.g': '2', 'git:a.flag': ''}


class TestScrubUrlUserinfo:
    """
    Tests for scrub_url_userinfo
    """
    @pytest.mark.parametrize(
        ('text', 'expected'),
        [
            ('https://u:pw@host/x',     'https://<redacted>@host/x'),  # pragma: allowlist secret
            ('git@github.com:me/x.git', 'git@github.com:me/x.git'),
            ('ssh://git@host/x',        'ssh://<redacted>@host/x'),
            ('no urls here',            'no urls here'),
        ],
    )
    def test_scrub(self, text: str, expected: str) -> None:
        """
        Test userinfo replacement across URL shapes
        """
        assert snapshot.scrub_url_userinfo(text) == expected


class TestRedactSplitFlagArgs:
    """
    Tests for redact_split_flag_args
    """
    @pytest.mark.parametrize(
        ('value', 'expected'),
        [
            (['--api-key', 'abc12', '--verbose'], ['--api-key', '<redacted>', '--verbose']),  # pragma: allowlist secret
            (['--github-token', 'abc123'],        ['--github-token', '<redacted>']),          # pragma: allowlist secret
            (['--verbose', 'abc'],                ['--verbose', 'abc']),
            (['--author', 'bob'],                 ['--author', 'bob']),
            (['--authority', 'x'],                ['--authority', 'x']),
            (['--authorization', 'abc123'],       ['--authorization', '<redacted>']),         # pragma: allowlist secret
            (['--token=abc', 'next'],             ['--token=abc', 'next']),
            (['--token'],                         ['--token']),
            (['--token', 7],                      ['--token', 7]),
            ({'a': {'args': [['--password', 'p1'], 'x']}}, {'a': {'args': [['--password', '<redacted>'], 'x']}}),
        ],
    )
    def test_redact(self, value: object, expected: object) -> None:
        """
        Test that the element following a bare secret flag is redacted at any depth and nothing else changes
        """
        assert snapshot.redact_split_flag_args(value) == expected


class TestScrubSecretValues:
    """
    Tests for scrub_secret_values
    """
    @pytest.mark.parametrize(
        ('text', 'expected'),
        [
            ('--token=abc123',                    '--token=<redacted>'),                    # pragma: allowlist secret
            ('--api-key abc123',                  '--api-key <redacted>'),                  # pragma: allowlist secret
            ('-password=hunter2',                 '-password=<redacted>'),                  # pragma: allowlist secret
            ('--auth-token xyz',                  '--auth-token <redacted>'),
            ('Authorization: Bearer abc123def',   'Authorization: Bearer <redacted>'),      # pragma: allowlist secret
            ('authorization: bearer abc123def',   'authorization: bearer <redacted>'),      # pragma: allowlist secret
            ('Bash(ls)',                          'Bash(ls)'),
            ('/usr/local/author/bin',             '/usr/local/author/bin'),
            ('--verbose --output=/tmp/x',         '--verbose --output=/tmp/x'),
            ('my-token abc',                      'my-token abc'),
            ('--github-token=abc123',             '--github-token=<redacted>'),             # pragma: allowlist secret
            ('--access-token abc123',             '--access-token <redacted>'),             # pragma: allowlist secret
            ('--client-secret abc123',            '--client-secret <redacted>'),            # pragma: allowlist secret
            ('--author=bob',                      '--author=bob'),
            ('--authorize bob',                   '--authorize bob'),
            ('--authority x',                     '--authority x'),
            ('--author bob',                      '--author bob'),
            ('--authorization abc123',            '--authorization <redacted>'),            # pragma: allowlist secret
            ('--authorization=abc123',            '--authorization=<redacted>'),            # pragma: allowlist secret
            ('--auth abc123',                     '--auth <redacted>'),                     # pragma: allowlist secret
            ('--authtoken=abc123',                '--authtoken=<redacted>'),                # pragma: allowlist secret
            ('--token "abc123"',                  '--token <redacted>'),                    # pragma: allowlist secret
            ("--token 'abc123'",                  '--token <redacted>'),                    # pragma: allowlist secret
            ('--token="abc123"',                  '--token=<redacted>'),                    # pragma: allowlist secret
            ('--authorization "Basic abc123"',    '--authorization <redacted>'),            # pragma: allowlist secret
            ('--api-key "abc 123 def" --verbose', '--api-key <redacted> --verbose'),        # pragma: allowlist secret
            ("--api-key 'abc 123 def' --verbose", '--api-key <redacted> --verbose'),        # pragma: allowlist secret
            ('--token "abc" --verbose "abc"',     '--token <redacted> --verbose "abc"'),    # pragma: allowlist secret
            ('--token "abc def',                  '--token <redacted>'),                    # pragma: allowlist secret
            ("--token 'abc def",                  '--token <redacted>'),                    # pragma: allowlist secret
            ('--token=abc"x',                     '--token=<redacted>"x'),                  # pragma: allowlist secret
            ('--token abc def',                   '--token <redacted> def'),                # pragma: allowlist secret
            (r'--token \"abc 123\" --verbose',    '--token <redacted> --verbose'),          # pragma: allowlist secret
            (r'--token=\"abc123\"',               '--token=<redacted>'),                    # pragma: allowlist secret
            (r'--token \"abc 123',                '--token <redacted>'),                    # pragma: allowlist secret
            ('--verbose "abc"',                   '--verbose "abc"'),
            ('--author "Bob Smith"',              '--author "Bob Smith"'),
            ("--authority 'Bob Smith'",           "--authority 'Bob Smith'"),

            # Flags with a suffix after any secret word
            ('--secret-key abc123',               '--secret-key <redacted>'),               # pragma: allowlist secret
            ('--private-key=abc123',              '--private-key=<redacted>'),              # pragma: allowlist secret
            ('--access-key abc123',               '--access-key <redacted>'),               # pragma: allowlist secret
            ('--secret-access-key=abc123',        '--secret-access-key=<redacted>'),        # pragma: allowlist secret
            ('--token-value abc123',              '--token-value <redacted>'),              # pragma: allowlist secret
            ('--password-stdin x',                '--password-stdin <redacted>'),
            ('--passphrase abc123',               '--passphrase <redacted>'),               # pragma: allowlist secret
            ('-passin pass:abc123',               '-passin <redacted>'),                    # pragma: allowlist secret
            ('--verbose --token abc123',          '--verbose --token <redacted>'),          # pragma: allowlist secret

            # Flags naming a file, path, or directory keep their argument: it is a location, not the secret
            ('--token-file /run/tok',             '--token-file /run/tok'),
            ('--client-secret-file=/etc/cs.json', '--client-secret-file=/etc/cs.json'),
            ('--password-path ~/.pw',             '--password-path ~/.pw'),
            ('--passthrough x',                   '--passthrough x'),
            ('--bypass x',                        '--bypass x'),
            ('--keyboard us',                     '--keyboard us'),

            # Webhook, cookie, whole-word pat/dsn flags are redacted; count flags keep their number
            ('--webhook-url https://hooks.example/T0/B0/X', '--webhook-url <redacted>'),  # pragma: allowlist secret
            ('--cookie sessionid=abc',                      '--cookie <redacted>'),       # pragma: allowlist secret
            ('--pat abc123',                                '--pat <redacted>'),          # pragma: allowlist secret
            ('--dsn https://key@o.ingest.example/1',        '--dsn <redacted>'),          # pragma: allowlist secret
            ('--compat abc',                                '--compat abc'),
            ('--max-tokens 4096',                           '--max-tokens 4096'),
            ('--max-output-tokens=1024',                    '--max-output-tokens=1024'),
            ('--token-limit 100',                           '--token-limit 100'),
            ('--github-token abc123',                       '--github-token <redacted>'), # pragma: allowlist secret

            # Authorization with any scheme, and headers whose name holds a secret word
            ('-H "Authorization: token ab12"',         '-H "Authorization: token <redacted>"'),     # pragma: allowlist secret
            ("-H 'Authorization: Basic dXNlcjpwYXNz'", "-H 'Authorization: Basic <redacted>'"),
            ('-H "Authorization: Digest ab"',          '-H "Authorization: Digest <redacted>"'),    # pragma: allowlist secret
            ('-H "Authorization: ghp_abc123 x"',       '-H "Authorization: <redacted>"'),           # pragma: allowlist secret
            ('-H "Proxy-Authorization: Basic abc"',    '-H "Proxy-Authorization: Basic <redacted>"'),
            ('-H "X-Api-Key: abc 123"',                '-H "X-Api-Key: <redacted>"'),               # pragma: allowlist secret
            ('-H "X-Auth-Token: abc123"',              '-H "X-Auth-Token: <redacted>"'),            # pragma: allowlist secret
            ('-H "PRIVATE-TOKEN: abc123"',             '-H "PRIVATE-TOKEN: <redacted>"'),           # pragma: allowlist secret
            ('-H "X-Gitlab-Token: abc123"',            '-H "X-Gitlab-Token: <redacted>"'),          # pragma: allowlist secret
            ('-H "Cookie: sid=abc123"',                '-H "Cookie: <redacted>"'),                  # pragma: allowlist secret
            (r'-H \"X-Api-Key: abc123\" -s',           r'-H \"X-Api-Key: <redacted>\" -s'),         # pragma: allowlist secret
            ('-H "Content-Type: application/json"',    '-H "Content-Type: application/json"'),
            ('Bash(gh auth:*)',                        'Bash(gh auth:*)'),
            ('Bash(npm run token:*)',                  'Bash(npm run token:*)'),
            ('https://h.example:8443/x',               'https://h.example:8443/x'),
            ('author: Bob',                            'author: Bob'),

            # Inline assignments with a secret-looking name
            ('GITHUB_TOKEN=ghp_abc123 gh pr list', 'GITHUB_TOKEN=<redacted> gh pr list'),   # pragma: allowlist secret
            ('-e API_KEY=abc123 img',              '-e API_KEY=<redacted> img'),            # pragma: allowlist secret
            ('DB_PASS="a b c" ./run',              'DB_PASS=<redacted> ./run'),             # pragma: allowlist secret
            ("OPENAI_KEY='abc' cmd",               'OPENAI_KEY=<redacted> cmd'),            # pragma: allowlist secret
            ('Bash(GITHUB_TOKEN=abc123 gh:*)',     'Bash(GITHUB_TOKEN=<redacted> gh:*)'),   # pragma: allowlist secret
            ('EDITOR=nvim LANG=C cmd',             'EDITOR=nvim LANG=C cmd'),
            ('GIT_AUTHOR_NAME=Bob git commit',     'GIT_AUTHOR_NAME=Bob git commit'),
            ('rs=0:di=01;34:ln=01;36:*.tar=01;31', 'rs=0:di=01;34:ln=01;36:*.tar=01;31'),

            # Query-string credentials
            ('https://h.x/p?token=abc123&y=1',     'https://h.x/p?token=<redacted>&y=1'),       # pragma: allowlist secret
            ('https://h.x/p?y=1&access_token=abc', 'https://h.x/p?y=1&access_token=<redacted>'),
            ('https://h.x/p?api_key=abc123',       'https://h.x/p?api_key=<redacted>'),         # pragma: allowlist secret
            ('https://h.x/p?u=m&password=pw',      'https://h.x/p?u=m&password=<redacted>'),    # pragma: allowlist secret
            ('https://h.x/p?page=2&sort=asc',      'https://h.x/p?page=2&sort=asc'),
        ],
    )
    def test_scrub(self, text: str, expected: str) -> None:
        """
        Test redaction of secret flag arguments and bearer tokens, and that ordinary text is untouched
        """
        assert snapshot.scrub_secret_values(text) == expected

    @pytest.mark.parametrize(
        'unit',
        [
            '--token "', "--token '", '--token \\"', '--token="', '--token ', '--token', '-', '--a', '"', 'Bearer ',
            'a: ', 'Authorization: ', 'Authorization: Basic ', 'X-Api-Key: "', 'a=', 'TOKEN=', 'TOKEN="', '?token=',
            '&a=', '--secret-key', '--tokentoken', '--a-', '--token-file ', 'a:a:', '-a=',
        ],
    )
    def test_scrub_is_linear_on_adversarial_input(self, unit: str) -> None:
        """
        Test that 100k-character inputs, including unterminated quotes, are scrubbed in well under a second
        """
        for filler in ('', 'a', 'a b'):
            text  = (unit + filler) * (100_000 // (len(unit) + len(filler)) + 1)
            start = time.perf_counter()
            snapshot.scrub_secret_values(text[:100_000])
            assert time.perf_counter() - start < 1.0

        text  = unit + 'a' * 100_000
        start = time.perf_counter()
        snapshot.scrub_secret_values(text)
        assert time.perf_counter() - start < 1.0

    def test_scrub_json_encoded_command_string(self) -> None:
        """
        Test a flag with a quoted argument inside a json.dumps'd command string, as flatten stores it
        """
        encoded = json.dumps('curl --token "abc 123" --author "Bob Smith" -s')  # pragma: allowlist secret
        assert snapshot.scrub_secret_values(encoded) == '"curl --token <redacted> --author \\"Bob Smith\\" -s"'


class TestCollectSsh:
    """
    Tests for collect_ssh
    """
    def test_keeps_only_relevant_options(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that ssh -G output is reduced to the options that matter and multi-values are joined
        """
        out = 'hostname github.com\nuser git\nidentityfile ~/.ssh/a\nidentityfile ~/.ssh/b\ncompression no\n'
        monkeypatch.setattr(snapshot, 'run_text', lambda cmd, **_: out)

        entries = snapshot.collect_ssh(['github.com'])
        assert entries == {
            'ssh:github.com.hostname':     'github.com',
            'ssh:github.com.identityfile': '~/.ssh/a|~/.ssh/b',
            'ssh:github.com.user':         'git',
        }

    def test_failure_is_recorded(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that a failing ssh -G is recorded as an error entry
        """
        monkeypatch.setattr(snapshot, 'run_text', lambda cmd, **_: None)
        assert snapshot.collect_ssh(['h']) == {'ssh:h.error': 'ssh -G failed'}

    def test_scrubs_credentials_embedded_in_option_values(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that tokens and URL userinfo inside option values (single and joined multi-value) are redacted
        """
        out = (
            'hostname github.com\n'
            'proxycommand ssh -W %h:%p --token abc123 jump\n'
            'proxycommand corkscrew http://user:S3CRETPW@proxy.example 8080 %h %p\n'  # pragma: allowlist secret
        )
        monkeypatch.setattr(snapshot, 'run_text', lambda cmd, **_: out)

        entries = snapshot.collect_ssh(['github.com'])
        joined  = str(entries)

        assert 'abc123'   not in joined
        assert 'S3CRETPW' not in joined

        assert entries['ssh:github.com.hostname']     == 'github.com'
        assert entries['ssh:github.com.proxycommand'] == (
            f'ssh -W %h:%p --token {snapshot.REDACTED} jump'
            f'|corkscrew http://{snapshot.REDACTED}@proxy.example 8080 %h %p'
        )

    def test_scrubs_scheme_less_userinfo_in_option_values(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that a scheme-less user:password@host inside an ssh option value is redacted and ordinary users survive
        """
        out = (
            'hostname github.com\n'
            'proxycommand nc u:S3CRETPW@host 22\n'  # pragma: allowlist secret
            'proxyjump user@jump\n'
        )
        monkeypatch.setattr(snapshot, 'run_text', lambda cmd, **_: out)

        entries = snapshot.collect_ssh(['github.com'])
        assert 'S3CRETPW' not in str(entries)
        assert entries['ssh:github.com.proxycommand'] == f'nc {snapshot.REDACTED}@host 22'
        assert entries['ssh:github.com.proxyjump']    == 'user@jump'
        assert entries['ssh:github.com.hostname']     == 'github.com'


class TestScrubValue:
    """
    Tests for scrub_value
    """
    @pytest.mark.parametrize(
        ('text', 'expected'),
        [
            ('ls -l',                                     'ls -l'),
            ('nvim',                                      'nvim'),
            ('github.com',                                'github.com'),
            ('tool --token=abc123',                       f'tool --token={snapshot.REDACTED}'),
            ('http://u:pw@proxy:8080',                    f'http://{snapshot.REDACTED}@proxy:8080'),  # pragma: allowlist secret
            ('curl -H "Authorization: Bearer abc123def"', f'curl -H "Authorization: Bearer {snapshot.REDACTED}"'),
        ],
    )
    def test_scrub_value(self, text: str, expected: str) -> None:
        """
        Test that userinfo and secret flag values are redacted and plain text is untouched
        """
        assert snapshot.scrub_value(text) == expected

    @pytest.mark.parametrize(
        'text',
        [
            'git@github.com:foo',
            '/opt/homebrew/opt/node@20/bin:/usr/bin',
            '%n@%m',
            'me@example.com',
            'ssh -W %h:%p user@jump',
            'git log --author=Connor --pretty=format:%an',
            'hostname github.com',
            'EDITOR=nvim',
            'ls -l',
            '--author Bob --authority x',
            '%F{cyan}%n@%m%f:%~ %# ',
            '\\u@\\h:\\w\\$ ',
            'rs=0:di=01;34:ln=01;36:mh=00:pi=40;33:so=01;35:bd=40;33;01:*.tar=01;31:*.key=01;35',
            'exfxcxdxbxegedabagacad',
            'GIT_AUTHOR_NAME=Connor git commit',
        ],
    )
    def test_scheme_less_scrub_leaves_lookalikes_unchanged(self, text: str) -> None:
        """
        Test that values merely resembling credentials are not altered
        """
        assert snapshot.scrub_value(text) == text

    @pytest.mark.parametrize(
        ('text', 'expected'),
        [
            ('u:S3CRETPW@proxy.example:8080', f'{snapshot.REDACTED}@proxy.example:8080'),   # pragma: allowlist secret
            ('nc u:S3CRETPW@host 22',         f'nc {snapshot.REDACTED}@host 22'),           # pragma: allowlist secret
            ('x=u:S3CRETPW@[::1]:3128',       f'x={snapshot.REDACTED}@[::1]:3128'),         # pragma: allowlist secret
            ('"u:S3CRETPW@host"',             f'"{snapshot.REDACTED}@host"'),               # pragma: allowlist secret
        ],
    )
    def test_scheme_less_userinfo_is_redacted(self, text: str, expected: str) -> None:
        """
        Test that scheme-less user:password@host is redacted while the host survives
        """
        assert snapshot.scrub_value(text) == expected

    @pytest.mark.parametrize(
        'unit',
        ['%', 'a:a=', 'a:', ':a', '=:', 'a@', 'a:a@a:a@', ' a:', 'a: ', 'TOKEN=', 'Authorization: ', '?token='],
    )
    def test_scrub_value_is_linear_on_adversarial_input(self, unit: str) -> None:
        """
        Test that a 100k-character adversarial input is scrubbed in well under a second
        """
        text  = (unit * (100_000 // len(unit) + 1))[:100_000]
        start = time.perf_counter()
        snapshot.scrub_value(text)
        assert time.perf_counter() - start < 1.0


class TestCollectIndexes:
    """
    Tests for collect_indexes
    """
    def test_records_index_lines_and_strips_credentials(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that registry lines are recorded while auth tokens and URL userinfo are never captured
        """
        (tmp_path / '.npmrc').write_text(
            'registry=https://user:pw@npm.example.com/\n'  # pragma: allowlist secret
            '//npm.example.com/:_authToken=sekrit\n'
            'strict-ssl=true\n'
            'cafile=/etc/ssl/corp.pem\n'
        )

        monkeypatch.setattr(snapshot, 'run_text', lambda cmd, **_: 'https://npm.example.com/\n')
        entries = snapshot.collect_indexes(tmp_path)

        assert entries['index:.npmrc']       == 'registry=https://<redacted>@npm.example.com/\ncafile=/etc/ssl/corp.pem'
        assert entries['index:npm.registry'] == 'https://npm.example.com/'

        assert 'sekrit' not in str(entries)
        assert 'pw@'    not in str(entries)

    def test_scoped_auth_line_matching_index_pattern_is_dropped(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """
        Test that a host-scoped auth line whose host contains "registry" is dropped, not recorded
        """
        (tmp_path / '.npmrc').write_text(
            '//registry.npmjs.org/:_authToken=sekrit\n'
            '//registry.npmjs.org/:_auth=c2VrcmV0\n'
            'registry=https://registry.npmjs.org/\n'
        )
        monkeypatch.setattr(snapshot, 'run_text', lambda cmd, **_: None)

        entries = snapshot.collect_indexes(tmp_path)
        assert entries['index:.npmrc'] == 'registry=https://registry.npmjs.org/'
        assert 'sekrit'   not in str(entries)
        assert 'c2VrcmV0' not in str(entries)

    def test_npm_registry_userinfo_is_scrubbed(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that credentials echoed by npm config get registry are scrubbed while the host survives
        """
        echoed = 'https://u:S3CRETPW@host.example/\n'  # pragma: allowlist secret
        monkeypatch.setattr(snapshot, 'run_text', lambda cmd, **_: echoed)

        entries = snapshot.collect_indexes(tmp_path)
        assert entries['index:npm.registry'] == 'https://<redacted>@host.example/'
        assert 'S3CRETPW' not in str(entries)

    def test_missing_files_and_npm(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that absent config files are omitted and an unavailable npm is recorded explicitly
        """
        monkeypatch.setattr(snapshot, 'run_text', lambda cmd, **_: None)
        assert snapshot.collect_indexes(tmp_path) == {'index:npm.registry': '<unavailable>'}

    def test_non_utf8_file_is_recorded_as_unreadable(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that an index file that is not valid UTF-8 is recorded as unreadable instead of aborting the snapshot
        """
        (tmp_path / '.npmrc').write_bytes(b'registry=https://npm.example/\xff\n')
        monkeypatch.setattr(snapshot, 'run_text', lambda cmd, **_: None)
        assert snapshot.collect_indexes(tmp_path)['index:.npmrc'] == '<unreadable>'

    def test_query_string_credentials_are_scrubbed(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that token, key, and password query parameters in index lines and the npm registry are redacted
        """
        (tmp_path / '.pip').mkdir()
        (tmp_path / '.pip' / 'pip.conf').write_text(
            '[global]\n'
            'index-url = https://pypi.example/simple?token=abc123def\n'                 # pragma: allowlist secret
            'extra-index-url = https://h.example/simple/?page=1&api_key=abc123def\n'    # pragma: allowlist secret
        )

        echoed = 'https://npm.example/?access_token=abc123def\n'                        # pragma: allowlist secret
        monkeypatch.setattr(snapshot, 'run_text', lambda cmd, **_: echoed)

        entries = snapshot.collect_indexes(tmp_path)
        assert 'abc123def' not in str(entries)                                          # pragma: allowlist secret
        assert entries['index:.pip/pip.conf'] == (
            f'index-url = https://pypi.example/simple?token={snapshot.REDACTED}\n'
            f'extra-index-url = https://h.example/simple/?page=1&api_key={snapshot.REDACTED}'
        )
        assert entries['index:npm.registry'] == f'https://npm.example/?access_token={snapshot.REDACTED}'


class TestCollectSystem:
    """
    Tests for collect_system
    """
    def test_tool_versions_use_the_first_line(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that the first line of each tool's version output is recorded
        """
        def fake_run_text(cmd: list[str], **_: object) -> str | None:
            if cmd[0] == 'git':
                return 'git version 2.50.0\nextra line\n'
            return None

        monkeypatch.setattr(snapshot, 'run_text', fake_run_text)
        entries = snapshot.collect_system(env={'PATH': str(tmp_path)})

        assert entries['tools:git']    == 'git version 2.50.0'
        assert entries['tools:uv']     == '<unavailable>'
        assert entries['tools:claude'] == '<unavailable>'

    def test_claude_is_never_executed(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that claude is identified by its resolved path and never run, directly or through the run helpers
        """
        marker = tmp_path / 'claude-ran'
        real = tmp_path / 'Caskroom' / 'claude-code' / '2.0.14' / 'claude'
        real.parent.mkdir(parents=True)
        real.write_text(f'#!/bin/sh\ntouch {marker}\necho "2.0.14 (Claude Code)"\n')
        real.chmod(0o755)

        bin_dir = tmp_path / 'bin'
        bin_dir.mkdir()
        (bin_dir / 'claude').symlink_to(real)
        original = snapshot.run_capture

        def guarded(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str] | None:
            if any('claude' in Path(part).name for part in cmd):
                pytest.fail(f'claude was executed: {cmd}')
            return original(cmd, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(snapshot, 'run_capture', guarded)
        entries = snapshot.collect_system(env={'PATH': str(bin_dir)})

        assert not marker.exists()
        assert entries['tools:claude'] == f'2.0.14 ({real.resolve()})'
        assert 'claude' not in snapshot.TOOL_VERSIONS

    def test_no_launchd_section(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that only tools: entries are produced, even when every command fails
        """
        monkeypatch.setattr(snapshot, 'run_text', lambda cmd, **_: None)
        entries = snapshot.collect_system(env={'PATH': ''})
        assert set(entries) == {'tools:git', 'tools:stow', 'tools:uv', 'tools:zsh', 'tools:claude'}
        assert set(entries.values()) == {'<unavailable>'}


class TestToolPathVersion:
    """
    Tests for tool_path_version
    """
    @pytest.mark.parametrize(
        ('rel', 'version'),
        [
            ('Caskroom/claude-code/2.0.14/claude',                '2.0.14'),
            ('.local/share/claude/versions/2.0.31',               '2.0.31'),
            ('lib/node_modules/@anthropic-ai/claude-code/cli.js', None),
        ],
    )
    def test_version_from_resolved_path(self, tmp_path: Path, rel: str, version: str | None) -> None:
        """
        Test that the version comes from the resolved binary name or its parent, falling back to the path itself
        """
        real = tmp_path / rel
        real.parent.mkdir(parents=True)
        real.write_text('#!/bin/sh\n')
        real.chmod(0o755)

        bin_dir = tmp_path / 'bin'
        bin_dir.mkdir()
        (bin_dir / 'claude').symlink_to(real)

        resolved = str(real.resolve())
        expected = f'{version} ({resolved})' if version else resolved
        assert snapshot.tool_path_version('claude', {'PATH': str(bin_dir)}) == expected

    def test_not_on_path_is_unavailable(self, tmp_path: Path) -> None:
        """
        Test that a tool missing from PATH is recorded as unavailable
        """
        assert snapshot.tool_path_version('claude', {'PATH': str(tmp_path)}) == '<unavailable>'


class TestCollectJsonDocs:
    """
    Tests for collect_json_docs
    """
    def test_parses_redacts_and_flattens(self, tmp_path: Path) -> None:
        """
        Test that settings JSON is flattened with secrets redacted and the apiKeyHelper command kept
        """
        claude = tmp_path / '.claude'
        claude.mkdir()
        (claude / 'settings.json').write_text(
            '{"apiKeyHelper": "/bin/helper", "env": {"AUTH_TOKEN": "t", "X": "1"}, '
            '"permissions": {"allow": ["Bash(ls)"]}}'
        )

        entries = snapshot.collect_json_docs(tmp_path)
        assert entries['json:claude:apiKeyHelper']                  == '"/bin/helper"'
        assert entries['json:claude:env.AUTH_TOKEN']                == f'"{snapshot.REDACTED}"'
        assert entries['json:claude:permissions.allow[]"Bash(ls)"'] == 'present'
        assert entries['json:vscode']                               == '<missing>'

    def test_vscode_settings_are_only_read_on_macos(self, tmp_path: Path) -> None:
        """
        Test that the VS Code document is skipped on linux, where it lives elsewhere, and still read on darwin
        """
        vscode = tmp_path / 'Library' / 'Application Support' / 'Code' / 'User'
        vscode.mkdir(parents=True)
        (vscode / 'settings.json').write_text('{"editor.fontSize": 13}')

        assert 'json:vscode:editor.fontSize' not in snapshot.collect_json_docs(tmp_path, 'linux')
        assert 'json:vscode'                 not in snapshot.collect_json_docs(tmp_path, 'linux')

        assert snapshot.collect_json_docs(tmp_path, 'darwin')['json:vscode:editor.fontSize'] == '13'

    def test_scrubs_url_credentials_in_values(self, tmp_path: Path) -> None:
        """
        Test that URL userinfo in a non-secret-named value is scrubbed while the rest of the URL survives
        """
        claude = tmp_path / '.claude'
        claude.mkdir()
        (claude / 'settings.json').write_text(
            '{"mcpServers": {"gh": {"url": "https://u:tok123@ghe.example/mcp"}}, '  # pragma: allowlist secret
            '"allow": ["Fetch(https://u:tok456@h.example/x)"]}'  # pragma: allowlist secret
        )

        entries = snapshot.collect_json_docs(tmp_path)
        assert entries['json:claude:mcpServers.gh.url'] == '"https://<redacted>@ghe.example/mcp"'
        assert entries['json:claude:allow[]"Fetch(https://<redacted>@h.example/x)"'] == 'present'

        assert 'tok123' not in str(entries)
        assert 'tok456' not in str(entries)

    def test_scrubs_secret_flags_and_bearer_tokens(self, tmp_path: Path) -> None:
        """
        Test that flag arguments and bearer tokens under non-secret keys are redacted while surrounding text survives
        """
        claude = tmp_path / '.claude'
        claude.mkdir()

        args     = ['--token=abc123', '--api-key abc123', '--verbose']                    # pragma: allowlist secret
        header   = 'Bash(curl -H "Authorization: Bearer abc123def" https://h.example/)'   # pragma: allowlist secret
        settings = {'mcpServers': {'x': {'args': args}}, 'permissions': {'allow': [header]}}

        (claude / 'settings.json').write_text(json.dumps(settings))
        entries = snapshot.collect_json_docs(tmp_path)

        assert 'json:claude:mcpServers.x.args[]"--token=<redacted>"'   in entries
        assert 'json:claude:mcpServers.x.args[]"--api-key <redacted>"' in entries
        assert 'json:claude:mcpServers.x.args[]"--verbose"'            in entries

        assert any(('Authorization: Bearer <redacted>' in key) and ('https://h.example/' in key) for key in entries)
        assert 'abc123' not in str(entries)

    def test_redacts_split_flag_arguments(self, tmp_path: Path) -> None:
        """
        Test that a secret flag and its value in separate args elements leave no secret in the entries
        """
        claude = tmp_path / '.claude'
        claude.mkdir()

        settings = {'mcpServers': {'x': {'args': ['--api-key', 'abc123', '--verbose', ['--token', 'def456']]}}}
        (claude / 'settings.json').write_text(json.dumps(settings))  # pragma: allowlist secret

        entries = snapshot.collect_json_docs(tmp_path)
        assert 'abc123'                                     not in str(entries)
        assert 'def456'                                     not in str(entries)
        assert 'json:claude:mcpServers.x.args[]"--verbose"' not in entries         # mixed list keeps positional indexes

        assert entries['json:claude:mcpServers.x.args[2]'] == '"--verbose"'
        assert entries['json:claude:mcpServers.x.args[1]'] == f'"{snapshot.REDACTED}"'

    def test_redacts_split_authorization_flag_arguments(self, tmp_path: Path) -> None:
        """
        Test that --authorization and its value in separate args elements leave no secret in the entries
        """
        claude = tmp_path / '.claude'
        claude.mkdir()

        settings = {'mcpServers': {'x': {'args': ['--authorization', 'abc123', '--author', 'bob']}}}
        (claude / 'settings.json').write_text(json.dumps(settings))  # pragma: allowlist secret

        entries = snapshot.collect_json_docs(tmp_path)
        assert 'abc123'                                            not in str(entries)
        assert f'json:claude:mcpServers.x.args[]"{snapshot.REDACTED}"' in entries
        assert 'json:claude:mcpServers.x.args[]"bob"'                  in entries

    def test_scrubs_assignments_headers_and_query_credentials(self, tmp_path: Path) -> None:
        """
        Test that inline assignments, secret headers, and query credentials in MCP args and permissions are redacted
        """
        claude = tmp_path / '.claude'
        claude.mkdir()

        settings = {
            'mcpServers': {
                'gh':  {'args': ['run', '-e', 'GITHUB_TOKEN=ghp_abc123def456', 'img']},         # pragma: allowlist secret
                'web': {'url':  'https://mcp.example/sse?api_key=abc123def456&v=1'},            # pragma: allowlist secret
                'gl':  {'args': ['-H', 'PRIVATE-TOKEN: abc123def456', '--secret-key', 'x1']},   # pragma: allowlist secret
            },
            'permissions': {'allow': ['Bash(GITHUB_TOKEN=ghp_abc123def456 gh pr list:*)']},     # pragma: allowlist secret
        }
        (claude / 'settings.json').write_text(json.dumps(settings))

        entries = snapshot.collect_json_docs(tmp_path)
        assert 'abc123def456' not in str(entries)  # pragma: allowlist secret

        assert entries['json:claude:mcpServers.gh.args[]"GITHUB_TOKEN=<redacted>"'] == 'present'
        assert entries['json:claude:mcpServers.web.url'] == '"https://mcp.example/sse?api_key=<redacted>&v=1"'
        assert entries['json:claude:mcpServers.gl.args[]"PRIVATE-TOKEN: <redacted>"'] == 'present'

        assert 'json:claude:permissions.allow[]"Bash(GITHUB_TOKEN=<redacted> gh pr list:*)"' in entries

    def test_helper_and_author_settings_stay_visible(self, tmp_path: Path) -> None:
        """
        Test that helper-style and author-named settings are recorded, with tokens inside their values still scrubbed
        """
        claude = tmp_path / '.claude'
        claude.mkdir()

        settings = {
            'apiKeyHelper': '/bin/helper --token abc123def456',  # pragma: allowlist secret
            'env': {'CLAUDE_CODE_API_KEY_HELPER_TTL_MS': '3600000', 'GIT_AUTHOR_NAME': 'Connor', 'JIRA_PASS': 'x'},
        }
        (claude / 'settings.json').write_text(json.dumps(settings))

        entries = snapshot.collect_json_docs(tmp_path)
        assert 'abc123def456' not in str(entries)  # pragma: allowlist secret
        assert entries['json:claude:apiKeyHelper'] == f'"/bin/helper --token {snapshot.REDACTED}"'

        assert entries['json:claude:env.CLAUDE_CODE_API_KEY_HELPER_TTL_MS'] == '"3600000"'
        assert entries['json:claude:env.GIT_AUTHOR_NAME']                   == '"Connor"'
        assert entries['json:claude:env.JIRA_PASS']                         == f'"{snapshot.REDACTED}"'

    def test_unparseable_document(self, tmp_path: Path) -> None:
        """
        Test that invalid JSON is recorded as unparsable rather than raising
        """
        claude = tmp_path / '.claude'
        claude.mkdir()
        (claude / 'settings.json').write_text('{not json')
        assert snapshot.collect_json_docs(tmp_path)['json:claude'] == '<unparsable>'


class TestStateDir:
    """
    Tests for default_state_dir and check_label
    """
    def test_uses_xdg_state_home(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that XDG_STATE_HOME wins over the home fallback
        """
        monkeypatch.setenv('XDG_STATE_HOME', str(tmp_path / 'xdg'))
        assert snapshot.default_state_dir(tmp_path) == tmp_path / 'xdg' / 'dotfiles-snapshots'

    def test_falls_back_to_local_state(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test the ~/.local/state fallback
        """
        monkeypatch.delenv('XDG_STATE_HOME', raising=False)
        assert snapshot.default_state_dir(tmp_path) == tmp_path / '.local' / 'state' / 'dotfiles-snapshots'

    @pytest.mark.parametrize('label', ['..', '../x', 'a/b', '', '.hidden', 'sp ace'])
    def test_rejects_unsafe_labels(self, label: str) -> None:
        """
        Test that labels able to escape the state directory are refused
        """
        with pytest.raises(snapshot.SnapshotError):
            snapshot.check_label(label)

    def test_accepts_plain_labels(self) -> None:
        """
        Test that typical labels pass
        """
        assert snapshot.check_label('before-tmux')         is None
        assert snapshot.check_label('golden_2026-11-06.a') is None


class TestTakeAndStore:
    """
    Tests for take_snapshot, write_snapshot, and load_snapshot
    """
    @pytest.fixture
    def stubbed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Replace every collector with a one-entry stub
        """
        monkeypatch.setattr(snapshot, 'layers',         lambda repo, home=None: [repo])
        monkeypatch.setattr(snapshot, 'render_targets', lambda repo, env=None: [])
        monkeypatch.setattr(snapshot, 'collect_paths',  lambda home, stow_dirs, os_id, rendered=(): {'paths:a': 'x'})
        for name in ('collect_shell', 'collect_indexes', 'collect_system', 'collect_json_docs'):
            monkeypatch.setattr(snapshot, name, lambda *a, _n=name, **k: {f'{_n}:k': 'v'})

        monkeypatch.setattr(snapshot, 'collect_git', lambda probes, env=None: {'git:k': 'v'})
        monkeypatch.setattr(snapshot, 'collect_ssh', lambda hosts,  env=None: {'ssh:k': 'v'})

    def test_take_merges_sections_and_records_context(self, tmp_path: Path, stubbed: None) -> None:
        """
        Test that all sections are merged in sorted order and the Claude Code context is recorded
        """
        doc = snapshot.take_snapshot('t', tmp_path, tmp_path, {}, [], env={'CLAUDECODE': '1', 'DOTFILES_OS': 'linux'})
        assert doc['inside_claude'] is True
        assert doc['schema']        == snapshot.SCHEMA_VERSION

        assert list(doc['entries']) == sorted(doc['entries'])
        assert {'paths:a', 'git:k', 'ssh:k', 'collect_shell:k'} <= set(doc['entries'])

        env = {'DOTFILES_OS': 'linux'}
        assert snapshot.take_snapshot('t', tmp_path, tmp_path, {}, [], env=env)['inside_claude'] is False

    def test_take_passes_every_layer_and_the_os_to_collect_paths(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        stubbed: None,
    ) -> None:
        """
        Test that stow directories come from each resolved layer and rendered targets reach the path collector
        """
        seen: dict[str, object] = {}

        def spy(home: Path, stow_dirs: list[Path], os_id: str, rendered: tuple[str, ...] = ()) -> dict[str, str]:
            seen.update(home=home, stow_dirs=stow_dirs, os_id=os_id, rendered=list(rendered))
            return {}

        monkeypatch.setattr(snapshot, 'layers',         lambda repo, home=None: [repo, tmp_path / 'overlay'])
        monkeypatch.setattr(snapshot, 'render_targets', lambda repo, env=None:  ['.claude/settings.json'])
        monkeypatch.setattr(snapshot, 'collect_paths',  spy)

        snapshot.take_snapshot('t', tmp_path, tmp_path / 'repo', {}, [], env={'DOTFILES_OS': 'linux'})
        assert seen == {
            'home':      tmp_path,
            'stow_dirs': [tmp_path / 'repo' / 'stow', tmp_path / 'overlay' / 'stow'],
            'os_id':     'linux',
            'rendered':  ['.claude/settings.json'],
        }

    def test_roundtrip_permissions_and_overwrite_guard(self, tmp_path: Path, stubbed: None) -> None:
        """
        Test private permissions, load by label and by path, and the refusal to overwrite without force
        """
        state = tmp_path / 'state'
        doc   = snapshot.take_snapshot('one', tmp_path, tmp_path, {}, [], env={'DOTFILES_OS': 'linux'})
        path  = snapshot.write_snapshot(doc, state)

        assert path == state / 'one' / 'snapshot.json'

        assert oct(path.stat().st_mode & 0o777)        == '0o600'
        assert oct(path.parent.stat().st_mode & 0o777) == '0o700'

        assert snapshot.load_snapshot('one', state)['entries']   == doc['entries']
        assert snapshot.load_snapshot(str(path), state)['label'] == 'one'

        with pytest.raises(snapshot.SnapshotError):
            snapshot.write_snapshot(doc, state)
        snapshot.write_snapshot(doc, state, force=True)

    def test_existing_state_dir_mode_is_left_alone(self, tmp_path: Path) -> None:
        """
        Test that a pre-existing state directory (such as HOME) keeps its mode while created directories are private
        """
        state = tmp_path / 'home'
        state.mkdir()
        state.chmod(0o751)

        doc  = {'schema': snapshot.SCHEMA_VERSION, 'label': 'one', 'entries': {}}
        path = snapshot.write_snapshot(doc, state)

        assert state.stat().st_mode & 0o777       == 0o751
        assert path.parent.stat().st_mode & 0o777 == 0o700
        assert path.stat().st_mode & 0o777        == 0o600

        path.parent.chmod(0o755)
        snapshot.write_snapshot(doc, state, force=True)
        assert path.parent.stat().st_mode & 0o777 == 0o755

    def test_created_parents_of_state_dir_are_private(self, tmp_path: Path) -> None:
        """
        Test that the state directory and the label directory the tool creates are 0700
        """
        state = tmp_path / 'xdg' / 'dotfiles-snapshots'
        path  = snapshot.write_snapshot({'schema': snapshot.SCHEMA_VERSION, 'label': 'a', 'entries': {}}, state)
        assert state.stat().st_mode & 0o777       == 0o700
        assert path.parent.stat().st_mode & 0o777 == 0o700

    def test_temp_file_is_private_from_creation(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that the data is written to a 0600 temporary file in the target directory and then renamed into place
        """
        seen: list[tuple[Path, int, Path]] = []
        real_replace = os.replace

        def spy(src: str, dst: str) -> None:
            seen.append((Path(src).parent, Path(src).stat().st_mode & 0o777, Path(dst)))
            real_replace(src, dst)

        monkeypatch.setattr(snapshot.os, 'replace', spy)
        path = snapshot.write_snapshot({'schema': snapshot.SCHEMA_VERSION, 'label': 'a', 'entries': {}}, tmp_path)
        assert seen == [(path.parent, 0o600, path)]

    def test_failed_replace_keeps_existing_snapshot(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that an interrupted --force write leaves the old snapshot intact and no temporary file behind
        """
        old    = {'schema': snapshot.SCHEMA_VERSION, 'label': 'golden', 'entries': {'k': 'old'}}
        path   = snapshot.write_snapshot(old, tmp_path)
        before = path.read_bytes()

        def broken(src: str, dst: str) -> None:
            raise OSError('disk full')

        monkeypatch.setattr(snapshot.os, 'replace', broken)
        new = {'schema': snapshot.SCHEMA_VERSION, 'label': 'golden', 'entries': {'k': 'new'}}
        with pytest.raises(OSError, match='disk full'):
            snapshot.write_snapshot(new, tmp_path, force=True)

        assert path.read_bytes() == before
        assert sorted(p.name for p in path.parent.iterdir()) == ['snapshot.json']

    def test_load_errors(self, tmp_path: Path) -> None:
        """
        Test that missing and wrong-schema snapshots raise SnapshotError
        """
        with pytest.raises(snapshot.SnapshotError):
            snapshot.load_snapshot('missing', tmp_path)

        bad = tmp_path / 'bad.json'
        bad.write_text(json.dumps({'schema': 999, 'entries': {}}))
        with pytest.raises(snapshot.SnapshotError):
            snapshot.load_snapshot(str(bad), tmp_path)


class TestDiff:
    """
    Tests for diff_entries and format_diff
    """
    def test_classifies_differences(self) -> None:
        """
        Test added, removed, and changed classification
        """
        diff = snapshot.diff_entries({'a': '1', 'b': '2', 'c': '3'}, {'a': '1', 'b': '9', 'd': '4'}, [])
        assert diff.added   == {'d': '4'}
        assert diff.removed == {'c': '3'}
        assert diff.changed == {'b': ('2', '9')}
        assert not diff.clean

    def test_ignore_patterns_and_info_keys(self) -> None:
        """
        Test that allowlisted keys are counted as ignored and link retargets do not fail the diff
        """
        before = {'env:FOO': '1', 'links:.zshrc': 'old', 'paths:.zshrc': 'same'}
        after  = {'env:FOO': '2', 'links:.zshrc': 'new', 'paths:.zshrc': 'same'}
        diff   = snapshot.diff_entries(before, after, ['env:F*'])

        assert diff.clean
        assert diff.ignored == 1
        assert diff.info    == {'links:.zshrc': ('old', 'new')}

    def test_format_diff_summary(self) -> None:
        """
        Test that the formatted diff lists each difference and ends with a summary line
        """
        diff = snapshot.diff_entries({'b': '2'}, {'b': '3', 'd': '4'}, [])
        text = snapshot.format_diff(diff)

        assert 'added    d = 4'     in text
        assert 'changed  b: 2 -> 3' in text
        assert text.splitlines()[-1] == '1 added, 0 removed, 1 changed, 0 ignored'


class TestMain:
    """
    Tests for the command-line entry point
    """
    def _store(self, state: Path, label: str, entries: dict[str, str], inside_claude: bool = False) -> None:
        doc: dict[str, Any] = {
            'schema':        snapshot.SCHEMA_VERSION,
            'label':         label,
            'created':       'now',
            'home':          '/h',
            'inside_claude': inside_claude,
            'entries':       entries,
        }
        snapshot.write_snapshot(doc, state)

    def test_diff_exit_codes(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        """
        Test exit 0 for identical snapshots, 1 for differences, and 0 again when an allowlist covers them
        """
        state = tmp_path / 'state'
        self._store(state, 'a', {'k': '1'})
        self._store(state, 'b', {'k': '1'})
        self._store(state, 'c', {'k': '2'})

        assert snapshot.main(['diff', 'a', 'b', '--state-dir', str(state)]) == 0
        assert snapshot.main(['diff', 'a', 'c', '--state-dir', str(state)]) == 1

        allow = tmp_path / 'allow.json'
        allow.write_text(json.dumps({'ignore': ['k']}))
        assert snapshot.main(['diff', 'a', 'c', '--state-dir', str(state), '--allowlist', str(allow)]) == 0
        assert capsys.readouterr().out.splitlines()[-1] == '0 added, 0 removed, 0 changed, 1 ignored'

    def test_mixed_context_is_an_error(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        """
        Test that comparing a snapshot taken inside Claude Code with one taken outside is refused
        """
        state = tmp_path / 'state'
        self._store(state, 'a', {'k': '1'}, inside_claude=True)
        self._store(state, 'b', {'k': '1'}, inside_claude=False)

        assert snapshot.main(['diff', 'a', 'b', '--state-dir', str(state)]) == 2
        assert 'different contexts' in capsys.readouterr().err
        assert snapshot.main(['diff', 'a', 'b', '--state-dir', str(state), '--allow-mixed-context']) == 0

    def test_take_writes_snapshot(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that take wires its options through to take_snapshot and stores the result
        """
        seen: dict[str, object] = {}

        def fake_take(
            label: str,
            home: Path,
            repo: Path,
            probes: dict[str, str],
            hosts: list[str],
            env: dict[str, str] | None = None,
        ) -> dict[str, object]:
            seen.update(label=label, repo=repo, probes=probes, hosts=hosts)
            return {'schema': snapshot.SCHEMA_VERSION, 'label': label, 'entries': {'k': 'v'}, 'inside_claude': False}

        monkeypatch.setattr(snapshot, 'take_snapshot', fake_take)

        state = tmp_path / 'state'
        code  = snapshot.main(
            ['take', 'lbl', '--home', str(tmp_path), '--state-dir', str(state), '--probe-remote', 'w=git@h:o/r.git']
        )
        assert code == 0
        assert (state / 'lbl' / 'snapshot.json').is_file()

        assert seen['probes'] == {'w': 'git@h:o/r.git'}
        assert seen['hosts']  == snapshot.DEFAULT_SSH_HOSTS
        assert seen['repo']   == snapshot.DEFAULT_REPO

    def test_take_honors_the_repo_option(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that --repo selects the base repository passed to take_snapshot
        """
        seen: dict[str, object] = {}

        def fake_take(
            label: str,
            home: Path,
            repo: Path,
            probes: dict[str, str],
            hosts: list[str],
            env: dict[str, str] | None = None,
        ) -> dict[str, object]:
            seen['repo'] = repo
            return {'schema': snapshot.SCHEMA_VERSION, 'label': label, 'entries': {'k': 'v'}, 'inside_claude': False}

        monkeypatch.setattr(snapshot, 'take_snapshot', fake_take)
        code = snapshot.main(
            ['take', 'lbl', '--home', str(tmp_path), '--state-dir', str(tmp_path / 's'), '--repo', str(tmp_path / 'r')]
        )
        assert code == 0
        assert seen['repo'] == tmp_path / 'r'

    def test_invalid_layers_fail_the_take(self, tmp_path: Path) -> None:
        """
        Test that a --repo that is not a dotfiles repository exits with the setup-error code and writes nothing
        """
        state = tmp_path / 'state'
        code  = snapshot.main(
            ['take', 'lbl', '--home', str(tmp_path), '--state-dir', str(state), '--repo', str(tmp_path / 'nope')]
        )
        assert code == 2
        assert not state.exists()

    def test_bad_probe_is_an_error(self, tmp_path: Path) -> None:
        """
        Test that a malformed --probe-remote exits with the setup-error code
        """
        assert snapshot.main(['take', 'x', '--home', str(tmp_path), '--probe-remote', 'oops']) == 2

    def test_take_warns_about_degraded_entries(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that take still writes the snapshot and exits 0 but lists every degraded entry on stderr
        """
        degraded: dict[str, str] = {
            'git:_error':           'git config --list failed',
            'ssh:github.com.error': 'ssh -G failed',
            'index:npm.registry':   '<unavailable>',
            'index:.npmrc':         '<unreadable>',
            'tools:uv':             '<unavailable>',
            'json:claude':          '<unparsable>',
            'json:vscode':          '<missing>',
        }
        healthy: dict[str, str] = {
            'env:EDITOR': 'nvim',
            'tools:git':  'git version 2.50.0',
            'env:X':      '<missing>',
        }

        def fake_take(
            label: str,
            home: Path,
            repo: Path,
            probes: dict[str, str],
            hosts: list[str],
            env: dict[str, str] | None = None,
        ) -> dict[str, object]:
            entries = {**degraded, **healthy}
            return {'schema': snapshot.SCHEMA_VERSION, 'label': label, 'entries': entries, 'inside_claude': False}

        monkeypatch.setattr(snapshot, 'take_snapshot', fake_take)

        code     = snapshot.main(['take', 'lbl', '--home', str(tmp_path), '--state-dir', str(tmp_path / 'state')])
        captured = capsys.readouterr()

        assert code == 0
        assert (tmp_path / 'state' / 'lbl' / 'snapshot.json').is_file()
        assert 'warning: 7 degraded entries' in captured.err

        for key, value in degraded.items():
            assert f'  {key} = {value}' in captured.err
        for key in healthy:
            assert key not in captured.err

    def test_degraded_entries(self) -> None:
        """
        Test that only collector failures are reported as degraded, in sorted order
        """
        entries: dict[str, str] = {
            'tools:zsh':             '<unavailable>',
            'git:_error':            'git config --list failed',
            'identity:p.user.email': '<unset>',
            'json:vscode':           '<missing>',
            'paths:.zshrc':          'missing',
        }
        assert snapshot.degraded_entries(entries) == ['git:_error', 'json:vscode', 'tools:zsh']


class TestCorruptSnapshots:
    """
    Tests that malformed snapshots and I/O failures map to the error exit code rather than a traceback
    """
    @pytest.mark.parametrize(
        'content',
        [
            [],
            {'schema': 1},
            {'schema': 1, 'entries': []},
            {'schema': 1, 'entries': {'k': 1}},
            {'schema': 1, 'entries': {'k': None}},
        ],
    )
    def test_load_rejects_malformed_documents(self, tmp_path: Path, content: object) -> None:
        """
        Test that a non-object root, missing or non-dict entries, and non-string values raise SnapshotError
        """
        bad = tmp_path / 'bad.json'
        bad.write_text(json.dumps(content))
        with pytest.raises(snapshot.SnapshotError, match=r'bad\.json'):
            snapshot.load_snapshot(str(bad), tmp_path)

    def test_diff_on_corrupt_baseline_exits_2(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        """
        Test that a corrupt baseline is a setup error (exit 2) with a one-line message, not drift or a traceback
        """
        (tmp_path / 'corrupt.json').write_text('[]')
        (tmp_path / 'fine.json').write_text(
            json.dumps({'schema': snapshot.SCHEMA_VERSION, 'entries': {'k': 'v'}})
        )
        code = snapshot.main(
            ['diff', str(tmp_path / 'corrupt.json'), str(tmp_path / 'fine.json'), '--state-dir', str(tmp_path)]
        )

        captured = capsys.readouterr()
        assert code == 2
        assert captured.err.startswith('error: ')
        assert 'Traceback' not in captured.err

    def test_diff_on_missing_snapshots_exits_2(self, tmp_path: Path) -> None:
        """
        Test that unknown snapshot references exit with the error code
        """
        assert snapshot.main(['diff', 'missing', 'missing2', '--state-dir', str(tmp_path)]) == 2

    def test_take_with_unwritable_state_dir_exits_2(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that an OSError while storing a snapshot exits with the error code
        """
        def fake_take(
            label: str,
            home: Path,
            repo: Path,
            probes: dict[str, str],
            hosts: list[str],
            env: dict[str, str] | None = None,
        ) -> dict[str, object]:
            return {'schema': snapshot.SCHEMA_VERSION, 'label': label, 'entries': {'k': 'v'}, 'inside_claude': False}

        monkeypatch.setattr(snapshot, 'take_snapshot', fake_take)

        blocker = tmp_path / 'file'
        blocker.write_text('not a directory')

        code = snapshot.main(['take', 'x', '--home', str(tmp_path), '--state-dir', str(blocker / 'state')])
        assert code == 2
        assert capsys.readouterr().err.count('error: ') == 1


class TestDefaultProbes:
    """
    Tests for the default identity probes against the repository's real git configuration
    """
    @pytest.mark.skipif(not _git_supports_hasconfig(), reason='git >= 2.36 required for hasconfig')
    def test_probes_exercise_the_personal_identity_rule(self, tmp_path: Path) -> None:
        """
        Test that the personal probe follows includeIf into identity-personal while the default probe keeps the overlay
        """
        git_dir = REPO_ROOT / 'stow' / 'git'
        shutil.copy2(git_dir / '.gitconfig', tmp_path / '.gitconfig')
        (tmp_path / '.config' / 'git').mkdir(parents=True)

        shutil.copy2(
            git_dir / '.config' / 'git' / 'identity-personal',
            tmp_path / '.config' / 'git' / 'identity-personal',
        )
        (tmp_path / '.gitconfig.overlay').write_text('[user]\n\temail = overlay@example.test\n')

        personal_email = next(
            line.split('=', 1)[1].strip()
            for line in (git_dir / '.config' / 'git' / 'identity-personal').read_text().splitlines()
            if line.strip().startswith('email')
        )

        env     = {'HOME': str(tmp_path), 'PATH': os.environ['PATH'], 'GIT_CONFIG_NOSYSTEM': '1'}
        entries = snapshot.collect_git(dict(snapshot.DEFAULT_PROBES), env=env)

        assert entries['identity:personal.user.email'] == personal_email
        assert entries['identity:default.user.email']  == 'overlay@example.test'

    def test_defaults_name_no_employer_hosts_and_resolve_only_github(self) -> None:
        """
        Test that the built-in probes and ssh hosts are public GitHub remotes
        """
        assert snapshot.DEFAULT_SSH_HOSTS == ['github.com']
        assert all(url.startswith('git@github.com:') for url in snapshot.DEFAULT_PROBES.values())
        assert set(snapshot.DEFAULT_PROBES) == {'personal', 'default'}


class TestTakeEndToEnd:
    """
    Tests for take against a fixture repository and overlay, with the external probes stubbed out
    """
    @pytest.fixture
    def quiet(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Replace the collectors that run external programs
        """
        for name in ('collect_shell', 'collect_indexes', 'collect_system'):
            monkeypatch.setattr(snapshot, name, lambda *a, **k: {})

        monkeypatch.setattr(snapshot, 'collect_git', lambda probes, env=None: {})
        monkeypatch.setattr(snapshot, 'collect_ssh', lambda hosts,  env=None: {})

    def test_records_base_and_overlay_packages_for_the_current_os(self, world: dict[str, Path], quiet: None) -> None:
        """
        Test that packages of the base and of a registered overlay are hashed and OS-excluded packages are not
        """
        base, overlay, home = world['repo'], world['overlay'], world['home']

        (base / 'stow' / 'shell').mkdir(parents=True)
        (base / 'stow' / 'shell' / '.profile').write_text('base')
        (base / 'stow' / 'macapp').mkdir()
        (base / 'stow' / 'macapp' / '.macrc').write_text('mac')
        (base / 'stow' / 'macapp' / '.dotfiles-os').write_text('darwin\n')
        (overlay / 'stow' / 'extra').mkdir(parents=True)
        (overlay / 'stow' / 'extra' / '.extrarc').write_text('overlay')
        (overlay / 'stow' / 'linuxonly').mkdir()
        (overlay / 'stow' / 'linuxonly' / '.linuxrc').write_text('lx')
        (overlay / 'stow' / 'linuxonly' / '.dotfiles-os').write_text('linux\n')
        (home / '.profile').write_text('base')

        code = snapshot.main(
            ['take', 'e2e', '--home', str(home), '--state-dir', str(world['state']), '--repo', str(base)]
        )
        assert code == 0

        entries = snapshot.load_snapshot('e2e', world['state'])['entries']
        assert entries['paths:.profile'].startswith('file ')
        assert entries['paths:.macrc']   == 'missing'
        assert entries['paths:.extrarc'] == 'missing'
        assert 'paths:.linuxrc' not in entries

    def test_snapshot_before_and_after_a_link_change_differs(self, world: dict[str, Path], quiet: None) -> None:
        """
        Test that changing a managed file between two takes shows up as one changed entry in the diff
        """
        base, home, state = world['repo'], world['home'], world['state']
        (base / 'stow' / 'shell').mkdir(parents=True)
        (base / 'stow' / 'shell' / '.profile').write_text('x')
        (home / '.profile').write_text('before')

        args = ['--home', str(home), '--state-dir', str(state), '--repo', str(base)]
        assert snapshot.main(['take', 'before', *args]) == 0

        (home / '.profile').write_text('after')
        assert snapshot.main(['take', 'after', *args]) == 0

        assert snapshot.main(['diff', 'before', 'after',  '--state-dir', str(state)]) == 1
        assert snapshot.main(['diff', 'before', 'before', '--state-dir', str(state)]) == 0
