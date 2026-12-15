"""
Unit tests for scripts/dotfiles/rollback.sh (throwaway HOME and repo copy; skipped without GNU stow)
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import NamedTuple

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]

pytestmark = pytest.mark.skipif(shutil.which('stow') is None, reason='GNU stow is not installed')

# Inherited variables that would leak the developer's own configuration into the tests
_SCRUBBED_VARS: tuple[str, ...] = (
    'BOOTSTRAP_DRY_RUN',
    'DOTFILES_LAYER',
    'DOTFILES_OS',
    'DOTFILES_OVERLAYS_FILE',
    'DOTFILES_REPO',
    'XDG_CONFIG_HOME',
)

# Keeps lib.sh from appending a real Homebrew prefix to PATH
_NO_BREW = 'ensure_brew_on_path() { return 0; }\n'

ABSENT = '<absent>'


# ==================================================================================================
# Helpers
# ==================================================================================================


def content(path: Path) -> str:
    """
    Read a file, or return the absent marker
    """
    try:
        return path.read_text(encoding='utf-8').strip()
    except OSError:
        return ABSENT


def is_link(path: Path) -> str:
    """
    Describe whether a path is a symlink or a real directory
    """
    return 'link' if path.is_symlink() else 'real'


# ==================================================================================================
# Fixtures
# ==================================================================================================


class Rig(NamedTuple):
    """
    A throwaway HOME plus a copy of the rollback script inside a fake base repo with one registered overlay
    """
    home:    Path
    repo:    Path
    overlay: Path
    env:     dict[str, str]
    shell:   str

    def run(self, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        """
        Run rollback.sh under the parametrized bash and capture both streams
        """
        return subprocess.run(
            [self.shell, str(self.repo / 'scripts' / 'dotfiles' / 'rollback.sh'), *args],
            capture_output=True,
            text=True,
            check=False,
            env=env if env is not None else self.env,
            timeout=120,
        )

    def stow(self, layer: Path, package: str) -> None:
        """
        Link a package the way stow.sh does (--no-folding)
        """
        subprocess.run(
            ['stow', '--no-folding', '-d', str(layer / 'stow'), '-t', str(self.home), package],
            check=True,
            capture_output=True,
            env=self.env,
        )

    def render_targets(self, *targets: str) -> None:
        """
        Stub render.py so that --list-targets prints the given $HOME-relative paths
        """
        body = ''.join(f'print({target!r})\n' for target in targets)
        (self.repo / 'scripts' / 'dotfiles' / 'render.py').write_text(body, encoding='utf-8')

    def state(self) -> str:
        """
        Summarize the files the fixture packages provide (the base .zshrc and the overlay's .zshrc.local)
        """
        return f'{content(self.home / ".zshrc")}|{content(self.home / ".zshrc.local")}'


@pytest.fixture
def rig(tmp_path: Path, shell: str) -> Rig:
    """
    Fake base repo (stow/shell, stow/foldpkg) and overlay (stow/extras), both linked into an empty HOME
    """
    home    = tmp_path / 'home'
    repo    = tmp_path / 'repo'
    overlay = tmp_path / 'overlay'
    home.mkdir()

    for rel in ('scripts/dotfiles', 'bootstrap'):
        (repo / rel).mkdir(parents=True)
    shutil.copy2(REPO_ROOT / 'scripts' / 'dotfiles' / 'rollback.sh', repo / 'scripts' / 'dotfiles' / 'rollback.sh')
    shutil.copy2(REPO_ROOT / 'bootstrap' / 'lib.sh', repo / 'bootstrap' / 'lib.sh')
    (overlay / 'bootstrap').mkdir(parents=True)
    (overlay / 'bootstrap' / 'env.sh').write_text(_NO_BREW, encoding='utf-8')

    (repo / 'stow' / 'shell').mkdir(parents=True)
    (repo / 'stow' / 'shell' / '.zshrc').write_text('base\n', encoding='utf-8')
    (repo / 'stow' / 'foldpkg' / '.foldcfg').mkdir(parents=True)
    (repo / 'stow' / 'foldpkg' / '.foldcfg' / 'rc').write_text('base\n', encoding='utf-8')
    (overlay / 'stow' / 'extras').mkdir(parents=True)
    (overlay / 'stow' / 'extras' / '.zshrc.local').write_text('extra\n', encoding='utf-8')

    registry = tmp_path / 'overlays'
    registry.write_text(f'{overlay}\n', encoding='utf-8')

    base = {key: value for key, value in os.environ.items() if key not in _SCRUBBED_VARS}
    env = {
        **base,
        'HOME':                   str(home),
        'XDG_CONFIG_HOME':        str(home / '.config'),
        'DOTFILES_OVERLAYS_FILE': str(registry),
    }

    result = Rig(home=home, repo=repo, overlay=overlay, env=env, shell=shell)
    result.render_targets('.zshrc')
    result.stow(repo, 'shell')
    result.stow(overlay, 'extras')

    assert result.state() == 'base|extra'
    return result


# ==================================================================================================
# Unit tests
# ==================================================================================================


class TestValidation:
    """
    Tests that every argument is checked before anything changes
    """
    def test_nothing_to_do(self, rig: Rig) -> None:
        """
        Test that running with no action is an error
        """
        result = rig.run()
        assert result.returncode != 0
        assert 'nothing to do' in result.stderr

    @pytest.mark.parametrize('name', ['', '..', 'shell/../shell', '-x', '.hidden'])
    def test_invalid_package_name(self, rig: Rig, name: str) -> None:
        """
        Test that a malformed package name is refused even when a valid unstow comes first
        """
        result = rig.run('--unstow', 'shell', '--unstow', name)
        assert result.returncode != 0
        assert 'invalid package name' in result.stderr
        assert rig.state() == 'base|extra'

    def test_unknown_package(self, rig: Rig) -> None:
        """
        Test that a package no layer provides is refused before the valid unstow runs
        """
        result = rig.run('--unstow', 'shell', '--unstow', 'nope')
        assert result.returncode != 0
        assert "package 'nope' not found" in result.stderr
        assert rig.state() == 'base|extra'

    @pytest.mark.parametrize('flag', ['--unstow', '--restore-backup', '--unrender-target'])
    def test_flag_without_value(self, rig: Rig, flag: str) -> None:
        """
        Test that a trailing value-taking flag is an error
        """
        result = rig.run(flag)
        assert result.returncode != 0
        assert 'needs a' in result.stderr

    def test_unknown_argument(self, rig: Rig) -> None:
        """
        Test that an unknown flag is refused, including the work-layout --restow of the old rollback
        """
        result = rig.run('--restow', 'shell')
        assert result.returncode != 0
        assert 'unknown argument: --restow' in result.stderr

    def test_help_works_with_a_broken_registry(self, rig: Rig) -> None:
        """
        Test that --help is answered before the overlay registry is read
        """
        Path(rig.env['DOTFILES_OVERLAYS_FILE']).write_text('/nonexistent/overlay\n', encoding='utf-8')
        result = rig.run('--help')

        assert result.returncode == 0
        assert 'Usage: rollback.sh' in result.stdout

    def test_broken_registry_blocks_a_real_run(self, rig: Rig) -> None:
        """
        Test that a registry naming a missing overlay fails before anything changes
        """
        Path(rig.env['DOTFILES_OVERLAYS_FILE']).write_text('/nonexistent/overlay\n', encoding='utf-8')
        result = rig.run('--unstow', 'shell')

        assert result.returncode != 0
        assert 'overlay not found' in result.stderr
        assert rig.state() == 'base|extra'


class TestUnstow:
    """
    Tests for --unstow across the layers
    """
    def test_unstows_from_every_layer(self, rig: Rig) -> None:
        """
        Test that a base package and an overlay package are both found and unlinked
        """
        result = rig.run('--unstow', 'shell', '--unstow', 'extras')
        assert result.returncode == 0, result.stderr
        assert 'rollback: done' in result.stdout
        assert rig.state() == f'{ABSENT}|{ABSENT}'

    def test_dry_run_changes_nothing(self, rig: Rig) -> None:
        """
        Test that a dry run lists the unstow and leaves the links alone
        """
        result = rig.run('-n', '--unstow', 'shell', '--unstow', 'extras')
        assert result.returncode == 0, result.stderr
        assert 'unstow shell' in result.stdout
        assert rig.state() == 'base|extra'

    def test_mid_run_failure_reports_progress(self, rig: Rig, tmp_path: Path) -> None:
        """
        Test that a failing unstow reports what was done, what was not, and a retry line
        """
        shim = tmp_path / 'shim'
        shim.mkdir()

        real = shutil.which('stow')
        (shim / 'stow').write_text(
            f'#!/bin/sh\ncase " $* " in *" extras "*) exit 1 ;; esac\nexec {real} "$@"\n',
            encoding='utf-8',
        )
        (shim / 'stow').chmod(0o755)

        result = rig.run(
            '--unstow', 'shell', '--unstow', 'extras',
            # The shim directory leads PATH, so it wins whatever Homebrew prefix lib.sh appends
            env={**rig.env, 'PATH': f'{shim}{os.pathsep}{rig.env["PATH"]}'},
        )
        assert result.returncode != 0

        assert 'rollback incomplete: unstow extras failed' in result.stderr
        assert 'already unstowed: shell'                   in result.stderr
        assert 'not yet unstowed: extras'                  in result.stderr
        assert '--unstow shell --unstow extras'            in result.stderr

        assert rig.state() == f'{ABSENT}|extra'

    def test_no_folding_directory_is_pruned(self, rig: Rig) -> None:
        """
        Test that the empty real directory a --no-folding stow leaves behind is removed
        """
        rig.stow(rig.repo, 'foldpkg')
        assert is_link(rig.home / '.foldcfg') == 'real'

        result = rig.run('--unstow', 'foldpkg')
        assert result.returncode == 0, result.stderr
        assert not (rig.home / '.foldcfg').exists()

    def test_prune_keeps_a_directory_with_foreign_files(self, rig: Rig) -> None:
        """
        Test that a directory still holding a file the package did not provide survives the prune
        """
        rig.stow(rig.repo, 'foldpkg')
        (rig.home / '.foldcfg' / 'foreign').write_text('foreign\n', encoding='utf-8')

        result = rig.run('--unstow', 'foldpkg')
        assert result.returncode == 0, result.stderr
        assert content(rig.home / '.foldcfg' / 'foreign') == 'foreign'
        assert content(rig.home / '.foldcfg' / 'rc')      == ABSENT

    def test_prune_leaves_a_symlinked_directory_alone(self, rig: Rig, tmp_path: Path) -> None:
        """
        Test that a symlink standing where the package had a directory is never removed or followed
        """
        elsewhere = tmp_path / 'elsewhere'
        elsewhere.mkdir()
        (rig.home / '.foldcfg').symlink_to(elsewhere)

        result = rig.run('--unstow', 'foldpkg')
        assert result.returncode == 0, result.stderr
        assert is_link(rig.home / '.foldcfg') == 'link'
        assert elsewhere.is_dir()

    def test_prune_preview(self, rig: Rig) -> None:
        """
        Test that a dry run names the directory it would remove and removes nothing
        """
        rig.stow(rig.repo, 'foldpkg')

        result = rig.run('-n', '--unstow', 'foldpkg')
        assert result.returncode == 0, result.stderr
        assert 'would remove ~/.foldcfg if it is empty after the unstows' in result.stdout
        assert content(rig.home / '.foldcfg' / 'rc') == 'base'


class TestUnrender:
    """
    Tests for --unrender and --unrender-target
    """
    @staticmethod
    def _render(rig: Rig) -> None:
        """
        Replace the stowed .zshrc with a rendered regular file and add a second rendered target
        """
        rig.render_targets('.zshrc', '.rendered2')

        stow_dir = str(rig.repo / 'stow')
        subprocess.run(['stow', '-D', '-d', stow_dir, '-t', str(rig.home), 'shell'], check=True, env=rig.env)

        (rig.home / '.zshrc').write_text('rendered\n', encoding='utf-8')
        (rig.home / '.rendered2').write_text('second\n', encoding='utf-8')

    @staticmethod
    def _backups(rig: Rig) -> list[Path]:
        """
        The rollback-<stamp> directories under ~/.dotfiles-backup
        """
        return sorted((rig.home / '.dotfiles-backup').glob('rollback-*'))

    def test_unrender_alone_moves_every_target(self, rig: Rig) -> None:
        """
        Test that bare --unrender is a complete action and moves every rendered file aside
        """
        self._render(rig)

        result = rig.run('--unrender')
        assert result.returncode == 0, result.stderr
        assert content(rig.home / '.zshrc')     == ABSENT
        assert content(rig.home / '.rendered2') == ABSENT

        [backup] = self._backups(rig)
        assert content(backup / '.zshrc')     == 'rendered'
        assert content(backup / '.rendered2') == 'second'

    def test_dry_run_moves_nothing(self, rig: Rig) -> None:
        """
        Test that a dry run names the rendered file and moves nothing
        """
        self._render(rig)

        result = rig.run('-n', '--unrender')
        assert result.returncode == 0, result.stderr

        assert 'would move rendered ~/.zshrc' in result.stdout
        assert content(rig.home / '.zshrc') == 'rendered'
        assert self._backups(rig) == []

    def test_target_limits_and_implies_unrender(self, rig: Rig) -> None:
        """
        Test that --unrender-target moves only the named file and needs no --unrender
        """
        self._render(rig)

        result = rig.run('--unrender-target', '.zshrc')
        assert result.returncode == 0, result.stderr

        assert content(rig.home / '.zshrc')     == ABSENT
        assert content(rig.home / '.rendered2') == 'second'

    def test_target_dry_run_skips_the_other_file(self, rig: Rig) -> None:
        """
        Test that a scoped dry run mentions only the named target
        """
        self._render(rig)

        result = rig.run('-n', '--unrender-target', '.zshrc')
        assert result.returncode == 0, result.stderr

        assert 'would move rendered ~/.zshrc' in result.stdout
        assert '.rendered2'               not in result.stdout

    def test_unknown_target_is_refused(self, rig: Rig) -> None:
        """
        Test that a target render.py does not list is refused before anything changes
        """
        self._render(rig)

        result = rig.run('--unstow', 'extras', '--unrender-target', 'nope')
        assert result.returncode != 0
        assert "'nope' is not a render target" in result.stderr

        assert content(rig.home / '.rendered2')   == 'second'
        assert content(rig.home / '.zshrc.local') == 'extra'

    def test_failing_listing_is_refused(self, rig: Rig) -> None:
        """
        Test that a failing render.py --list-targets stops the run before anything changes
        """
        self._render(rig)
        (rig.repo / 'scripts' / 'dotfiles' / 'render.py').write_text('import sys\nsys.exit(3)\n', encoding='utf-8')

        result = rig.run('--unstow', 'extras', '--unrender')
        assert result.returncode != 0
        assert 'cannot list render targets' in result.stderr
        assert content(rig.home / '.zshrc.local') == 'extra'

    def test_missing_render_script_is_refused(self, rig: Rig) -> None:
        """
        Test that --unrender names the missing script instead of failing obscurely
        """
        (rig.repo / 'scripts' / 'dotfiles' / 'render.py').unlink()

        result = rig.run('--unrender')
        assert result.returncode != 0
        assert 'render.py is missing' in result.stderr

    def test_symlinks_are_not_moved(self, rig: Rig) -> None:
        """
        Test that only regular files move: a stowed symlink at a render target is left in place
        """
        result = rig.run('--unrender')
        assert result.returncode == 0, result.stderr
        assert is_link(rig.home / '.zshrc') == 'link'
        assert self._backups(rig) == []

    def test_failed_move_reports_incomplete(self, rig: Rig) -> None:
        """
        Test that an unrender that cannot create its backup directory reports a retry line that keeps the unstow
        """
        self._render(rig)
        (rig.home / '.dotfiles-backup').write_text('', encoding='utf-8')

        result = rig.run('--unrender-target', '.zshrc', '--unstow', 'extras')
        assert result.returncode != 0

        assert 'rollback incomplete: unrender .zshrc failed' in result.stderr
        assert '--unrender-target .zshrc --unstow extras'    in result.stderr

        assert content(rig.home / '.zshrc') == 'rendered'

    def test_bare_retry_line_repeats_unrender(self, rig: Rig) -> None:
        """
        Test that the retry line of a bare --unrender stays bare
        """
        self._render(rig)
        (rig.home / '.dotfiles-backup').write_text('', encoding='utf-8')

        result = rig.run('--unrender', '--unstow', 'extras')
        assert result.returncode != 0
        assert 'with: --unrender --unstow extras' in result.stderr

    def test_same_second_backups_do_not_collide(self, rig: Rig, tmp_path: Path) -> None:
        """
        Test that two unrenders in one second keep separate backup directories
        """
        shim = tmp_path / 'shim'
        shim.mkdir()
        (shim / 'date').write_text('#!/bin/sh\necho 20260105T000000Z\n', encoding='utf-8')
        (shim / 'date').chmod(0o755)
        env = {**rig.env, 'PATH': f'{shim}{os.pathsep}{rig.env["PATH"]}'}

        self._render(rig)
        rig.run('--unrender-target', '.zshrc', env=env)

        (rig.home / '.zshrc').write_text('again\n', encoding='utf-8')
        rig.run('--unrender-target', '.zshrc', env=env)

        root = rig.home / '.dotfiles-backup'
        assert content(root / 'rollback-20260105T000000Z' / '.zshrc')   == 'rendered'
        assert content(root / 'rollback-20260105T000000Z-1' / '.zshrc') == 'again'


class TestRestoreBackup:
    """
    Tests for --restore-backup
    """
    @staticmethod
    def _stamp(rig: Rig, name: str = '20260101-000000') -> Path:
        """
        Create a ~/.dotfiles-backup/<stamp> directory
        """
        path = rig.home / '.dotfiles-backup' / name
        path.mkdir(parents=True)
        return path

    def test_restores_displaced_files(self, rig: Rig) -> None:
        """
        Test that displaced files, nested ones included, come back and an existing path is kept
        """
        stamp = self._stamp(rig)
        (stamp / '.config' / 'sub').mkdir(parents=True)
        (stamp / '.displaced').write_text('displaced\n', encoding='utf-8')
        (stamp / '.config' / 'sub' / 'nested').write_text('nested\n', encoding='utf-8')
        (stamp / '.exists').write_text('backed-up\n', encoding='utf-8')
        (rig.home / '.exists').write_text('mine\n', encoding='utf-8')

        result = rig.run('--restore-backup', str(stamp))
        assert result.returncode == 0, result.stderr
        assert content(rig.home / '.displaced')                 == 'displaced'
        assert content(rig.home / '.config' / 'sub' / 'nested') == 'nested'
        assert content(rig.home / '.exists')                    == 'mine'
        assert content(stamp / '.displaced')                    == 'displaced'

    def test_dry_run_copies_nothing(self, rig: Rig) -> None:
        """
        Test that a dry run lists each file it would restore and writes nothing
        """
        stamp = self._stamp(rig)
        (stamp / '.displaced').write_text('displaced\n', encoding='utf-8')

        result = rig.run('-n', '--restore-backup', str(stamp))
        assert result.returncode == 0, result.stderr
        assert 'would restore ~/.displaced' in result.stdout
        assert content(rig.home / '.displaced') == ABSENT

    def test_refuses_directories_outside_the_backup_root(self, rig: Rig, tmp_path: Path) -> None:
        """
        Test that a directory outside ~/.dotfiles-backup, a missing one, and the root itself are refused
        """
        self._stamp(rig)
        outside = tmp_path / 'outside'
        outside.mkdir()

        for target, message in (
            (outside,                                'not inside'),
            (rig.home / '.dotfiles-backup' / 'nope', 'not a directory'),
            (rig.home / '.dotfiles-backup',          'not inside'),
        ):
            result = rig.run('--unstow', 'shell', '--restore-backup', str(target))
            assert result.returncode != 0
            assert message in result.stderr
            assert rig.state() == 'base|extra'

    def test_failed_copy_reports_incomplete(self, rig: Rig) -> None:
        """
        Test that a copy blocked by a regular file where a directory is needed stops with a retry line
        """
        stamp = self._stamp(rig)
        (stamp / '.blocked').mkdir()
        (stamp / '.blocked' / 'file').write_text('x\n', encoding='utf-8')
        (rig.home / '.blocked').write_text('file\n', encoding='utf-8')

        result = rig.run('--restore-backup', str(stamp))
        assert result.returncode != 0
        assert 'restore .blocked/file failed' in result.stderr
        assert f'--restore-backup {stamp}'    in result.stderr

    def test_symlinked_parent_is_kept(self, rig: Rig, tmp_path: Path) -> None:
        """
        Test that nothing is written through a symlinked directory into wherever it points
        """
        stamp = self._stamp(rig)
        (stamp / '.linked' / 'sub').mkdir(parents=True)
        (stamp / '.linked' / 'leak').write_text('leak\n', encoding='utf-8')
        (stamp / '.linked' / 'sub' / 'f').write_text('deep\n', encoding='utf-8')
        target = tmp_path / 'repo-like'
        target.mkdir()
        (rig.home / '.linked').symlink_to(target)

        result = rig.run('--restore-backup', str(stamp))
        assert result.returncode == 0, result.stderr
        assert 'a parent directory is a symlink' in result.stdout
        assert list(target.iterdir()) == []

    def test_symlinks_round_trip(self, rig: Rig) -> None:
        """
        Test that a backed-up symlink returns as a symlink while an existing or dangling link is kept
        """
        stamp = self._stamp(rig)
        (stamp / '.lnk').symlink_to('some-target')
        (stamp / '.keeplink').symlink_to('backup-target')
        (stamp / '.dangling').symlink_to('backup-target')
        (rig.home / '.keeplink').symlink_to('mine-target')
        (rig.home / '.dangling').symlink_to('nowhere-at-all')

        result = rig.run('--restore-backup', str(stamp))
        assert result.returncode == 0, result.stderr
        assert (rig.home / '.lnk').readlink()      == Path('some-target')
        assert (rig.home / '.keeplink').readlink() == Path('mine-target')
        assert (rig.home / '.dangling').readlink() == Path('nowhere-at-all')

    def test_file_names_with_spaces(self, rig: Rig) -> None:
        """
        Test that a backed-up file whose name contains a space is restored
        """
        stamp = self._stamp(rig)
        (stamp / '.name with space').write_text('spaced\n', encoding='utf-8')

        result = rig.run('--restore-backup', str(stamp))
        assert result.returncode == 0, result.stderr
        assert content(rig.home / '.name with space') == 'spaced'


class TestEndToEnd:
    """
    Tests the intended workflow: unstow, unrender, restore what a --backup-conflicts run displaced
    """
    def test_unstow_unrender_and_restore(self, rig: Rig) -> None:
        """
        Test that one run unlinks a package, moves a rendered file aside, and restores the displaced original
        """
        stamp = rig.home / '.dotfiles-backup' / '20260101-000000'
        stamp.mkdir(parents=True)
        (stamp / '.zshrc').write_text('original\n', encoding='utf-8')
        (stamp / '.rendered').write_text('original-rendered\n', encoding='utf-8')

        rig.render_targets('.zshrc', '.rendered')
        (rig.home / '.rendered').write_text('rendered\n', encoding='utf-8')

        result = rig.run('--unstow', 'shell', '--unrender', '--restore-backup', str(stamp))
        assert result.returncode == 0, result.stderr

        assert content(rig.home / '.zshrc')       == 'original'
        assert content(rig.home / '.rendered')    == 'original-rendered'
        assert content(rig.home / '.zshrc.local') == 'extra'

        [moved] = (rig.home / '.dotfiles-backup').glob('rollback-*')
        assert content(moved / '.rendered') == 'rendered'
