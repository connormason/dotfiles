"""
Unit tests for the prune-branches command
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

import cli.commands  # noqa: F401  (registers every command)
from cli.infra.command import get_commands
from cli.infra.config import ExitCode
from cli.infra.main import Args
from cli.infra.main import build_parser
from cli.utils.branches import BranchAction
from cli.utils.branches import BranchVerdict
from cli.utils.branches import LocalBranch
from cli.utils.styling import unstyle

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable


# ==================================================================================================
# Helpers
# ==================================================================================================


def _verdict(name: str, action: BranchAction, reason: str = 'because') -> BranchVerdict:
    """
    Build a verdict for a branch with a fixed tip
    """
    return BranchVerdict(LocalBranch(name=name, tip='1' * 40), action, reason)


def _parse(*argv: str) -> argparse.Namespace:
    """
    Parse a run.py command line into the typed root namespace
    """
    return build_parser().parse_args(list(argv), namespace=Args())


# ==================================================================================================
# Fixtures
# ==================================================================================================


@pytest.fixture
def prune(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[str]]:
    """
    Run prune-branches against canned verdicts, returning the names of the branches it deleted

    Keyword arguments: ``verdicts`` (the classification result), ``confirmed`` (the prompt answer), ``failing``
    (branch names whose deletion fails), ``fallback`` (whether the git-history fallback was used).
    """
    def run(
        *argv: str,
        verdicts: list[BranchVerdict],
        confirmed: bool = True,
        failing: tuple[str, ...] = (),
        fallback: bool = False,
    ) -> list[str]:
        deleted: list[str] = []

        def fake_delete(branch: LocalBranch) -> str | None:
            if branch.name in failing:
                return 'boom'
            deleted.append(branch.name)
            return None

        monkeypatch.setattr('cli.commands.utilities.find_prunable_branches', lambda: (verdicts, fallback))
        monkeypatch.setattr('cli.commands.utilities.delete_branch',          fake_delete)
        monkeypatch.setattr('cli.commands.utilities.confirm',                lambda *_a, **_k: confirmed)

        get_commands()['prune-branches'](_parse('prune-branches', *argv))
        return deleted

    return run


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
    Tests for the prune-branches run flow
    """
    VERDICTS: tuple[BranchVerdict, ...] = (
        _verdict('merged-a', BranchAction.DELETE),
        _verdict('merged-b', BranchAction.DELETE),
        _verdict('wip',      BranchAction.KEEP),
        _verdict('main',     BranchAction.SKIP),
    )

    def test_dry_run_lists_without_deleting(
        self,
        prune: Callable[..., list[str]],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that the default run reports every group, deletes nothing, and points at --delete
        """
        deleted = prune(verdicts=list(self.VERDICTS))
        out     = unstyle(capsys.readouterr().out)

        assert deleted == []
        for name in ('merged-a', 'merged-b', 'wip', 'main'):
            assert name in out
        assert 'Run with --delete' in out

    def test_delete_with_yes_removes_the_merged_branches(
        self,
        prune: Callable[..., list[str]],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that --delete --yes deletes only the DELETE verdicts and prints the sha for restoring them
        """
        deleted = prune('--delete', '--yes', verdicts=list(self.VERDICTS))
        out     = unstyle(capsys.readouterr().out)

        assert deleted == ['merged-a', 'merged-b']
        assert 'was 1111111' in out

    def test_declined_confirmation_deletes_nothing(self, prune: Callable[..., list[str]]) -> None:
        """
        Test that answering no to the prompt cancels with the user-cancelled exit code
        """
        deleted: list[str] = []
        with pytest.raises(SystemExit) as exc_info:
            deleted = prune('--delete', verdicts=list(self.VERDICTS), confirmed=False)

        assert exc_info.value.code == ExitCode.USER_CANCELLED
        assert deleted == []

    def test_failed_deletion_exits_nonzero_after_trying_the_rest(self, prune: Callable[..., list[str]]) -> None:
        """
        Test that one failing deletion does not stop the others but fails the command
        """
        with pytest.raises(SystemExit) as exc_info:
            prune('--delete', '--yes', verdicts=list(self.VERDICTS), failing=('merged-a',))

        assert exc_info.value.code == ExitCode.COMMAND_FAILED

    def test_nothing_to_delete(self, prune: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]) -> None:
        """
        Test that a run with no merged branches says so, even with --delete
        """
        deleted = prune('--delete', '--yes', verdicts=[_verdict('wip', BranchAction.KEEP)])

        assert deleted == []
        assert 'No merged branches to delete' in unstyle(capsys.readouterr().out)

    def test_fallback_warning(self, prune: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]) -> None:
        """
        Test that the git-history fallback is announced
        """
        prune(verdicts=list(self.VERDICTS), fallback=True)
        assert 'GitHub is unreachable' in unstyle(capsys.readouterr().out)

    def test_prune_remote_fetches_first(
        self,
        prune: Callable[..., list[str]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """
        Test that --prune-remote runs git fetch --prune before classifying
        """
        calls: list[list[str]] = []

        def fake_shell(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout='', stderr='')

        monkeypatch.setattr('cli.commands.utilities.shell_command', fake_shell)
        prune('--prune-remote', verdicts=list(self.VERDICTS))

        assert calls == [['git', 'fetch', '--prune']]
