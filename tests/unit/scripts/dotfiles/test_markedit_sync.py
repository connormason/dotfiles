"""
Unit tests for scripts/dotfiles/markedit_sync.py
"""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from types import ModuleType

REPO_ROOT   = Path(__file__).resolve().parents[4]
SCRIPT_PATH = REPO_ROOT / 'scripts' / 'dotfiles' / 'markedit_sync.py'


def _load_module() -> ModuleType:
    """
    Import markedit_sync.py as module ``markedit_sync``
    """
    spec = importlib.util.spec_from_file_location('markedit_sync', SCRIPT_PATH)
    assert spec        is not None
    assert spec.loader is not None

    module = importlib.util.module_from_spec(spec)
    sys.modules['markedit_sync'] = module
    spec.loader.exec_module(module)
    return module


sync = _load_module()


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """
    Fixture repo with tracked files, an empty container, and an isolated HOME
    """
    home = tmp_path / 'home'
    home.mkdir()
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setattr(sync, 'VERBOSE', False)

    repo    = tmp_path / 'repo'
    tracked = repo / sync.TRACKED_DIR
    tracked.mkdir(parents=True)
    for name in sync.TRACKED_FILES:
        (tracked / name).write_text(f'repo {name}\n', encoding='utf-8')

    container = home / sync.CONTAINER_DOCS
    container.mkdir(parents=True)
    return {'home': home, 'repo': repo, 'tracked': tracked, 'container': container}


def _git_init(repo: Path) -> None:
    """
    Initialise a git repo with everything committed
    """
    for cmd in (
        ['git', 'init', '-q'],
        ['git', 'add', '-A'],
        ['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', 'commit', '-q', '-m', 'init'],
    ):
        subprocess.run(cmd, cwd=repo, check=True, capture_output=True)


class TestTrackedFiles:
    """
    Tests for the tracked-file lists
    """
    def test_every_tracked_file_exists_in_the_repo(self) -> None:
        """
        Test that each name the script syncs is present under app-containers/markedit
        """
        missing = [n for n in sync.TRACKED_FILES if not (REPO_ROOT / sync.TRACKED_DIR / n).is_file()]
        assert missing == []

    def test_run_py_config_registry_matches(self) -> None:
        """
        Test that the run.py config registry lists exactly the files the script syncs
        """
        from cli.infra.config import TOOL_CONFIGS

        registered = sorted(p.name for p in TOOL_CONFIGS['markedit'])
        assert registered == sorted(sync.TRACKED_FILES)

    def test_extensions_json_is_not_tracked(self) -> None:
        """
        Test that app-managed install state stays out of the tracked set
        """
        assert 'extensions.json' not in sync.TRACKED_FILES


class TestPush:
    """
    Tests for push
    """
    def test_new_files_are_copied(self, world: dict[str, Path]) -> None:
        """
        Test that an empty container receives every tracked file
        """
        assert sync.push(world['repo'], world['container'], dry_run=False) == 0
        for name in sync.TRACKED_FILES:
            assert (world['container'] / name).read_text(encoding='utf-8') == f'repo {name}\n'

    def test_second_push_is_a_no_op(self, world: dict[str, Path], capsys: pytest.CaptureFixture[str]) -> None:
        """
        Test that pushing identical content prints nothing
        """
        sync.push(world['repo'], world['container'], dry_run=False)
        capsys.readouterr()

        assert sync.push(world['repo'], world['container'], dry_run=False) == 0
        assert capsys.readouterr().out == ''

    def test_differing_file_is_backed_up_then_overwritten(self, world: dict[str, Path]) -> None:
        """
        Test that an in-app edit is preserved under ~/.dotfiles-backup before push overwrites it
        """
        live = world['container'] / 'settings.json'
        live.write_text('edited in app\n', encoding='utf-8')

        sync.push(world['repo'], world['container'], dry_run=False)

        assert live.read_text(encoding='utf-8') == 'repo settings.json\n'
        backups = list((world['home'] / '.dotfiles-backup').rglob('settings.json'))
        assert [b.read_text(encoding='utf-8') for b in backups] == ['edited in app\n']
        assert backups[0].stat().st_mode & 0o777 == 0o600

    def test_symlink_is_replaced_without_writing_through(self, world: dict[str, Path]) -> None:
        """
        Test that a stow-era symlink becomes a real file and its target is left untouched
        """
        target = world['repo'] / 'elsewhere.json'
        target.write_text('link target\n', encoding='utf-8')
        live = world['container'] / 'settings.json'
        live.symlink_to(target)

        sync.push(world['repo'], world['container'], dry_run=False)

        assert not live.is_symlink()
        assert live.read_text(encoding='utf-8') == 'repo settings.json\n'
        assert target.read_text(encoding='utf-8') == 'link target\n'

    def test_dry_run_writes_nothing(self, world: dict[str, Path], capsys: pytest.CaptureFixture[str]) -> None:
        """
        Test that dry-run reports the pending files and leaves the container empty
        """
        assert sync.push(world['repo'], world['container'], dry_run=True) == 0

        out = capsys.readouterr().out
        assert all(f'would push {name}' in out for name in sync.TRACKED_FILES)
        assert list(world['container'].iterdir()) == []

    def test_untracked_container_files_are_left_alone(self, world: dict[str, Path]) -> None:
        """
        Test that files the script does not track, such as extensions.json, survive a push
        """
        (world['container'] / 'extensions.json').write_text('{}\n', encoding='utf-8')

        sync.push(world['repo'], world['container'], dry_run=False)

        assert (world['container'] / 'extensions.json').read_text(encoding='utf-8') == '{}\n'

    def test_missing_container_warns_and_succeeds(
        self,
        world: dict[str, Path],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that a never-launched app does not fail the bootstrap stage
        """
        shutil.rmtree(world['container'])

        assert sync.push(world['repo'], world['container'], dry_run=False) == 0
        assert 'launch MarkEdit once' in capsys.readouterr().err


class TestPull:
    """
    Tests for pull
    """
    def test_in_app_edit_is_copied_into_the_repo(self, world: dict[str, Path]) -> None:
        """
        Test that a changed container file overwrites the repo copy
        """
        sync.push(world['repo'], world['container'], dry_run=False)
        (world['container'] / 'settings.json').write_text('edited in app\n', encoding='utf-8')

        assert sync.pull(world['repo'], world['container'], dry_run=False, force=False) == 0
        assert (world['tracked'] / 'settings.json').read_text(encoding='utf-8') == 'edited in app\n'

    def test_refuses_to_overwrite_uncommitted_repo_changes(self, world: dict[str, Path]) -> None:
        """
        Test that pull exits 1 and keeps the repo edit when git reports uncommitted changes
        """
        sync.push(world['repo'], world['container'], dry_run=False)
        _git_init(world['repo'])
        (world['tracked'] / 'settings.json').write_text('uncommitted repo edit\n', encoding='utf-8')
        (world['container'] / 'settings.json').write_text('edited in app\n', encoding='utf-8')

        assert sync.pull(world['repo'], world['container'], dry_run=False, force=False) == 1
        assert (world['tracked'] / 'settings.json').read_text(encoding='utf-8') == 'uncommitted repo edit\n'

    def test_force_overwrites_uncommitted_repo_changes(self, world: dict[str, Path]) -> None:
        """
        Test that --force discards the uncommitted repo edit
        """
        sync.push(world['repo'], world['container'], dry_run=False)
        _git_init(world['repo'])
        (world['tracked'] / 'settings.json').write_text('uncommitted repo edit\n', encoding='utf-8')
        (world['container'] / 'settings.json').write_text('edited in app\n', encoding='utf-8')

        assert sync.pull(world['repo'], world['container'], dry_run=False, force=True) == 0
        assert (world['tracked'] / 'settings.json').read_text(encoding='utf-8') == 'edited in app\n'

    def test_symlinked_container_file_is_skipped(
        self,
        world: dict[str, Path],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that a container symlink is never read as the app's own content
        """
        decoy = world['repo'] / 'decoy.json'
        decoy.write_text('decoy\n', encoding='utf-8')
        (world['container'] / 'settings.json').symlink_to(decoy)

        assert sync.pull(world['repo'], world['container'], dry_run=False, force=False) == 0
        assert (world['tracked'] / 'settings.json').read_text(encoding='utf-8') == 'repo settings.json\n'
        assert 'is a symlink' in capsys.readouterr().err

    def test_dry_run_writes_nothing(self, world: dict[str, Path]) -> None:
        """
        Test that dry-run leaves the repo copy untouched
        """
        sync.push(world['repo'], world['container'], dry_run=False)
        (world['container'] / 'settings.json').write_text('edited in app\n', encoding='utf-8')

        assert sync.pull(world['repo'], world['container'], dry_run=True, force=False) == 0
        assert (world['tracked'] / 'settings.json').read_text(encoding='utf-8') == 'repo settings.json\n'

    def test_missing_container_is_an_error(self, world: dict[str, Path]) -> None:
        """
        Test that pull exits 2 when the app container does not exist
        """
        shutil.rmtree(world['container'])

        assert sync.pull(world['repo'], world['container'], dry_run=False, force=False) == 2


class TestMain:
    """
    Tests for the command-line entry point
    """
    @pytest.mark.parametrize(
        ('argv', 'expected'),
        [
            (['push', '--dry-run'],         0),
            (['pull', '--dry-run'],         0),
            (['push', '-v'],                0),
        ],
    )
    def test_exit_codes(self, world: dict[str, Path], argv: list[str], expected: int) -> None:
        """
        Test that main returns the documented exit code for the supported flags
        """
        full = [*argv, '--repo', str(world['repo']), '--container', str(world['container'])]
        assert sync.main(full) == expected

    def test_unknown_command_exits_with_usage_error(self, world: dict[str, Path]) -> None:
        """
        Test that an unsupported command is rejected by argparse
        """
        with pytest.raises(SystemExit) as exc_info:
            sync.main(['sideways', '--repo', str(world['repo'])])
        assert exc_info.value.code == 2
