"""
Unit tests for the run.py ``snapshot`` and ``snapshot-diff`` commands
"""
from __future__ import annotations

import json
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

import cli.commands  # noqa: F401  (importing registers every command)
from cli.commands import dotfiles as dotfiles_commands
from cli.infra.command import get_commands
from cli.infra.config import DOTFILES_DIR
from cli.infra.config import SNAPSHOT_SCRIPT
from cli.infra.main import Args
from cli.infra.main import build_parser
from cli.utils.styling import unstyle

if TYPE_CHECKING:
    import argparse
    from pathlib import Path


# ==================================================================================================
# Helpers
# ==================================================================================================


def _parse(*argv: str) -> argparse.Namespace:
    """
    Parse a run.py command line into the typed root namespace
    """
    return build_parser().parse_args(list(argv), namespace=Args())


def _run(*argv: str) -> int:
    """
    Run a command and return its exit code (0 when it returns normally)
    """
    try:
        get_commands()[argv[0]](_parse(*argv))
    except SystemExit as e:
        return int(e.code or 0)
    else:
        return 0


# ==================================================================================================
# Fixtures
# ==================================================================================================


class ShellSpy:
    """
    Records the commands passed to shell_command and reports a configurable exit status
    """
    def __init__(self) -> None:
        self.calls:      list[list[str]] = []
        self.returncode: int             = 0

    def __call__(self, cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        self.calls.append(cmd)
        return subprocess.CompletedProcess(cmd, self.returncode)


@pytest.fixture
def shell(monkeypatch: pytest.MonkeyPatch) -> ShellSpy:
    """
    Replace shell_command in the dotfiles command module with a recording spy
    """
    spy = ShellSpy()
    monkeypatch.setattr(dotfiles_commands, 'shell_command', spy)
    return spy


# ==================================================================================================
# Unit tests
# ==================================================================================================


class TestRegistration:
    """
    Tests for how the snapshot commands are registered
    """
    def test_script_path_points_at_the_script(self) -> None:
        """
        Test that the configured script path exists in the repository
        """
        assert SNAPSHOT_SCRIPT == DOTFILES_DIR / 'scripts' / 'dotfiles' / 'snapshot.py'
        assert SNAPSHOT_SCRIPT.is_file()

    @pytest.mark.parametrize('name', ['snapshot', 'snapshot-diff'])
    def test_commands_are_script_only_dotfiles_commands(self, name: str) -> None:
        """
        Test that both commands are in the Dotfiles group and out of the Makefile, whose targets cannot take labels
        """
        command = get_commands()[name]
        assert command.group       == 'Dotfiles'
        assert command.script_only is True

    @pytest.mark.parametrize('name', ['snapshot', 'snapshot-diff'])
    def test_commands_have_no_make_targets(self, name: str) -> None:
        """
        Test that the checked-in Makefile defines no target for either command
        """
        makefile = (DOTFILES_DIR / 'Makefile').read_text()
        phony    = next(line for line in makefile.splitlines() if line.startswith('.PHONY:')).split()

        assert f'\n{name}:' not in makefile
        assert name         not in phony


class TestSnapshotCommand:
    """
    Tests for the snapshot command
    """
    def test_forwards_arguments_to_take(self, shell: ShellSpy) -> None:
        """
        Test that the label and every option reach the script's take subcommand in order
        """
        code = _run(
            'snapshot',
            'before-x',
            '--probe-remote', 'w=git@h:o/r.git',
            '--ssh-host',     'h',
            '--ssh-host',     'g',
            '--force',
        )

        assert code == 0
        assert shell.calls == [[
            sys.executable, str(SNAPSHOT_SCRIPT), 'take', 'before-x',
            '--probe-remote', 'w=git@h:o/r.git',
            '--ssh-host', 'h',
            '--ssh-host', 'g',
            '--force',
        ]]

    def test_minimal_invocation_passes_only_the_label(self, shell: ShellSpy) -> None:
        """
        Test that options left out are not forwarded
        """
        assert _run('snapshot', 'plain') == 0
        assert shell.calls == [[sys.executable, str(SNAPSHOT_SCRIPT), 'take', 'plain']]

    def test_failure_exit_code_is_propagated(self, shell: ShellSpy, capsys: pytest.CaptureFixture[str]) -> None:
        """
        Test that a failing take exits with the script's status and names the label in the failure line
        """
        shell.returncode = 2
        assert _run('snapshot', 'bad') == 2
        assert 'Snapshot bad failed' in unstyle(capsys.readouterr().out)

    def test_label_is_required(self) -> None:
        """
        Test that omitting the label is an argparse error
        """
        with pytest.raises(SystemExit):
            _parse('snapshot')


class TestSnapshotDiffCommand:
    """
    Tests for the snapshot-diff command
    """
    def test_forwards_arguments_to_diff(self, shell: ShellSpy) -> None:
        """
        Test that both references and the options reach the script's diff subcommand
        """
        assert _run('snapshot-diff', 'a', 'b', '--allowlist', 'allow.json', '--allow-mixed-context') == 0
        assert shell.calls == [[
            sys.executable, str(SNAPSHOT_SCRIPT), 'diff', 'a', 'b',
            '--allowlist', 'allow.json',
            '--allow-mixed-context',
        ]]

    @pytest.mark.parametrize(
        ('returncode', 'message'),
        [
            (0, 'Snapshots match'),
            (1, 'Snapshots differ'),
            (2, 'Snapshot comparison failed'),
        ],
    )
    def test_exit_code_and_outcome_line(
        self,
        shell: ShellSpy,
        capsys: pytest.CaptureFixture[str],
        returncode: int,
        message: str,
    ) -> None:
        """
        Test that the script's status is the command's status, with an outcome line after the child's output
        """
        shell.returncode = returncode
        assert _run('snapshot-diff', 'a', 'b') == returncode
        assert message in unstyle(capsys.readouterr().out)


class TestEndToEnd:
    """
    Tests that run the script through the command, against a throwaway state directory
    """
    @staticmethod
    def _store(state: Path, label: str, entries: dict[str, str]) -> None:
        """
        Write a minimal snapshot document under the state directory
        """
        (state / label).mkdir(parents=True)
        (state / label / 'snapshot.json').write_text(json.dumps({'schema': 1, 'label': label, 'entries': entries}))

    def test_diff_reads_labels_from_xdg_state(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that snapshot-diff finds labels under XDG_STATE_HOME and reports identical and differing documents
        """
        state = tmp_path / 'dotfiles-snapshots'
        self._store(state, 'a', {'k': 'v'})
        self._store(state, 'b', {'k': 'v'})
        self._store(state, 'c', {'k': 'changed'})
        monkeypatch.setenv('XDG_STATE_HOME', str(tmp_path))

        assert _run('snapshot-diff', 'a', 'b') == 0
        assert _run('snapshot-diff', 'a', 'c') == 1
