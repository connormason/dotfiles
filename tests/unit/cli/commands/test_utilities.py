"""
Unit tests for the prune-branches command (a wrapper around the stowed git-prune-merged script)
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

import cli.commands  # noqa: F401  (registers every command)
from cli.infra.command import get_commands
from cli.infra.config import DOTFILES_DIR
from cli.infra.config import PRUNE_MERGED_SCRIPT
from cli.infra.main import Args
from cli.infra.main import build_parser

if TYPE_CHECKING:
    import argparse


# ==================================================================================================
# Helpers
# ==================================================================================================


def _parse(*argv: str) -> argparse.Namespace:
    """
    Parse a run.py command line into the typed root namespace
    """
    return build_parser().parse_args(list(argv), namespace=Args())


def _run(monkeypatch: pytest.MonkeyPatch, *argv: str, returncode: int = 0) -> list[tuple[list[str], dict[str, object]]]:
    """
    Run prune-branches with the script call recorded (command and keyword args) and exiting with ``returncode``
    """
    calls: list[tuple[list[str], dict[str, object]]] = []

    def fake_shell(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, returncode, stdout='', stderr='')

    monkeypatch.setattr('cli.commands.utilities.shell_command', fake_shell)
    get_commands()['prune-branches'](_parse('prune-branches', *argv))
    return calls


# ==================================================================================================
# Unit tests
# ==================================================================================================


class TestPruneBranchesArguments:
    """
    Tests for prune-branches option parsing
    """
    def test_defaults_are_a_dry_run(self) -> None:
        """
        Test that no option means list-only without remote pruning
        """
        args = _parse('prune-branches')
        assert (args.delete, args.yes, args.prune_remote) == (False, False, False)

    @pytest.mark.parametrize(
        ('argv', 'attr'),
        [
            (['-d'],             'delete'),
            (['--delete'],       'delete'),
            (['-y'],             'yes'),
            (['--yes'],          'yes'),
            (['-p'],             'prune_remote'),
            (['--prune-remote'], 'prune_remote'),
        ],
    )
    def test_flags_set_their_attribute(self, argv: list[str], attr: str) -> None:
        """
        Test that each short and long flag sets the matching attribute
        """
        assert getattr(_parse('prune-branches', *argv), attr) is True


class TestPruneBranchesRun:
    """
    Tests for the prune-branches wrapper
    """
    def test_script_exists_and_is_executable(self) -> None:
        """
        Test that the configured path points at the stowed script and that it can be executed
        """
        assert PRUNE_MERGED_SCRIPT.is_file()
        assert os.access(PRUNE_MERGED_SCRIPT, os.X_OK)

    @pytest.mark.parametrize(
        ('argv', 'flags'),
        [
            ([],                 []),
            (['--delete'],       ['--delete']),
            (['-d', '-y', '-p'], ['--delete', '--yes', '--prune-remote']),
            (['--prune-remote'], ['--prune-remote']),
        ],
    )
    def test_forwards_flags_to_the_script(
        self,
        monkeypatch: pytest.MonkeyPatch,
        argv: list[str],
        flags: list[str],
    ) -> None:
        """
        Test that the script is run with exactly the flags that were given
        """
        [(cmd, _kwargs)] = _run(monkeypatch, *argv)
        assert cmd == [str(PRUNE_MERGED_SCRIPT), *flags]

    def test_runs_from_the_repo_root_with_inherited_stdio(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that the script runs in this repository, and that its output is neither captured nor indented so the
        confirmation prompt can read the terminal
        """
        [(_cmd, kwargs)] = _run(monkeypatch)

        assert kwargs['cwd'] == DOTFILES_DIR
        assert kwargs['check'] is False

        assert 'capture_output' not in kwargs
        assert 'indent'         not in kwargs

    def test_success_returns_normally(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that a zero exit from the script does not exit run.py
        """
        _run(monkeypatch)

    @pytest.mark.parametrize('returncode', [1, 2, 3])
    def test_script_exit_code_is_propagated(self, monkeypatch: pytest.MonkeyPatch, returncode: int) -> None:
        """
        Test that a failing script (deletion error, setup error, cancelled prompt) exits run.py with the same code
        """
        with pytest.raises(SystemExit) as exc_info:
            _run(monkeypatch, returncode=returncode)

        assert exc_info.value.code == returncode
