"""
Unit tests for the step banners that head every command which runs a child process
"""
from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

import cli.commands  # noqa: F401  (registers every command)
from cli.commands import analysis as analysis_commands
from cli.commands import dependencies as dependencies_commands
from cli.commands import hooks as hooks_commands
from cli.commands import setup as setup_commands
from cli.commands import testing as testing_commands
from cli.commands import utilities as utilities_commands
from cli.infra.command import get_commands
from cli.infra.config import DOTFILES_DIR
from cli.infra.main import Args
from cli.infra.main import build_parser
from cli.utils import styling

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable
    from types import ModuleType

CLI_DIR = DOTFILES_DIR / 'cli'
RULE    = '─' * 40
CHILD   = '<<child output>>'

# Helpers that run a child process: they must never be asked to re-indent its output
CHILD_RUNNING_HELPERS = frozenset({
    'ensure_venv',
    'regenerate_derived_files',
    'shell_command',
    'tee_command',
    'uv_lock',
    'uv_run',
    'uv_sync',
})


# ==================================================================================================
# Helpers
# ==================================================================================================


def _parse(*argv: str) -> argparse.Namespace:
    """
    Parse a run.py command line into the typed root namespace
    """
    return build_parser().parse_args(list(argv), namespace=Args())


def _called_name(node: ast.Call) -> str | None:
    """
    Get the bare name of the function a call expression invokes
    """
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


class _Harness:
    """
    Run a command with its environment helpers stubbed and a fake child that announces itself on stdout
    """
    NOOPS         = ('check_python', 'ensure_uv', 'ensure_venv', 'enter_venv', 'check_script_validity')
    CHILD_HELPERS = ('shell_command', 'uv_run', 'uv_lock', 'uv_sync')

    def __init__(self, monkeypatch: pytest.MonkeyPatch, module: ModuleType) -> None:
        self.monkeypatch = monkeypatch
        self.module      = module

        self.calls: list[tuple[str, list[str] | dict[str, object]]] = []

        monkeypatch.setattr(styling, 'NO_COLOR', True)
        monkeypatch.setenv('COLUMNS', '40')
        monkeypatch.delenv('VIRTUAL_ENV', raising=False)

        for name in self.NOOPS:
            if hasattr(module, name):
                monkeypatch.setattr(module, name, lambda *_a, **_k: None)
        for name in self.CHILD_HELPERS:
            if hasattr(module, name):
                monkeypatch.setattr(module, name, self._child(name))

    def _child(self, helper: str) -> Callable[..., subprocess.CompletedProcess[str]]:
        """
        Build a fake child-running helper that records its call and prints a marker line
        """
        def fake(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
            self.calls.append((helper, kwargs))
            print(CHILD, flush=True)
            return subprocess.CompletedProcess([], 0, stdout='', stderr='')
        return fake

    def run(self, *argv: str) -> None:
        """
        Run a command line, tolerating the SystemExit commands use to report the child's exit code
        """
        try:
            get_commands()[argv[0]](_parse(*argv))
        except SystemExit:
            pass


def _banner_before_each_child(out: str) -> list[str]:
    """
    Get the title of the banner that heads each child's output, failing when a child has none

    A banner is a blank line, a title, and a full-width rule; other lines may sit between the rule and the child.
    """
    lines = out.splitlines()

    titles: list[str] = []
    for index, line in enumerate(lines):
        if line != CHILD:
            continue

        rules = [i for i in range(index) if lines[i] == RULE]
        assert rules, f'no banner before child at line {index}:\n{out}'

        rule = rules[-1]
        assert lines[rule - 2] == '', f'banner is not preceded by a blank line:\n{out}'
        assert not any(lines[i] == CHILD for i in range(rule, index)), f'child shares a banner with another:\n{out}'
        titles.append(lines[rule - 1])

    return titles


# ==================================================================================================
# Unit tests
# ==================================================================================================


class TestNoIndentedChildOutput:
    """
    Tests that no call site still asks a child-running helper to indent its output
    """
    def test_no_child_running_helper_receives_indent(self) -> None:
        """
        Test that shell_command, uv_run, uv_sync, uv_lock, ensure_venv and friends are never passed indent
        """
        offenders: list[str] = []
        for path in sorted(CLI_DIR.rglob('*.py')):
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if isinstance(node, ast.Call) and (_called_name(node) in CHILD_RUNNING_HELPERS):
                    if any(keyword.arg == 'indent' for keyword in node.keywords):
                        offenders.append(f'{path.relative_to(DOTFILES_DIR)}:{node.lineno} {_called_name(node)}')

        assert offenders == []

    def test_the_walk_would_catch_an_offender(self) -> None:
        """
        Test that the AST check flags a child-running call that passes indent
        """
        [call] = [n for n in ast.walk(ast.parse("uv_run(['x'], indent=3)")) if isinstance(n, ast.Call)]
        assert _called_name(call) in CHILD_RUNNING_HELPERS
        assert any(keyword.arg == 'indent' for keyword in call.keywords)


@pytest.mark.parametrize(
    ('module', 'argv', 'titles'),
    [
        (hooks_commands,        ['install-hooks'],   ['🪝 Installing prek git hook shims...']),
        (hooks_commands,        ['prepare-hooks'],   ['⏬ Preparing prek hook environments...']),
        (hooks_commands,        ['uninstall-hooks'], ['🧹 Uninstalling prek git hook shims...']),
        (hooks_commands,        ['run-hooks'],       ['🕝 Running prek hooks...']),
        (hooks_commands,        ['run-hooks', '-a'], ['🕝 Running prek hooks on all project files...']),
        (hooks_commands,        ['pre'],             ['🕝 Running prek hooks on all project files...']),
        (dependencies_commands, ['lock'],            [
            '🔒 Updating uv.lock...',
            '📦 Regenerating files derived from uv.lock...',
        ]),
        (dependencies_commands, ['lock-check'],      ['🔎 Checking uv.lock...']),
        (dependencies_commands, ['lock-upgrade'],    [
            '⏬ Upgrading uv.lock...',
            '📦 Regenerating files derived from uv.lock...',
        ]),
        (dependencies_commands, ['lock-sync'],       ['📦 Regenerating files derived from uv.lock...']),
        (utilities_commands,    ['diagnose'],        ['🔧 Running python diagnostic script...']),
        (analysis_commands,     ['docs-audit'],      ['🔎 Auditing README documentation...']),
        (testing_commands,      ['test'],            ['🖥  Running tests...']),
    ],
)
def test_every_child_runs_under_a_banner(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    module: ModuleType,
    argv: list[str],
    titles: list[str],
) -> None:
    """
    Test that each child process is preceded by its own blank line, title, and terminal-wide rule
    """
    _Harness(monkeypatch, module).run(*argv)
    assert _banner_before_each_child(capsys.readouterr().out) == titles


class TestInstallBanners:
    """
    Tests for the banners printed by install and dev
    """
    @pytest.mark.parametrize('command', ['install', 'dev'])
    def test_active_environment_sync_and_hooks_get_banners(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        command: str,
    ) -> None:
        """
        Test that syncing into an active venv and installing hooks each print a banner and no stray blank lines
        """
        harness = _Harness(monkeypatch, setup_commands)
        monkeypatch.setenv('VIRTUAL_ENV', '/somewhere/venv')

        harness.run(*([command, '--hooks'] if command == 'install' else [command]))

        out = capsys.readouterr().out
        assert _banner_before_each_child(out) == [
            '📦 Installing dependencies into active environment: /somewhere/venv',
            '💿 Installing pre-commit hooks...',
        ]

    def test_ready_line_is_separated_from_child_output(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that exactly one blank line separates the last child's output from the "Environment ready" line
        """
        harness = _Harness(monkeypatch, setup_commands)
        monkeypatch.setenv('VIRTUAL_ENV', '/somewhere/venv')

        harness.run('install', '--hooks')

        lines = capsys.readouterr().out.splitlines()
        ready = next(i for i, line in enumerate(lines) if line.startswith('✅ Environment ready'))
        assert lines[ready - 2:ready] == [CHILD, '']


class TestDoctorFixBanner:
    """
    Tests for the banner printed above each doctor --fix repair
    """
    def test_each_fix_runs_under_a_banner(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that the repair command is announced by a banner and runs with inherited stdio
        """
        harness = _Harness(monkeypatch, setup_commands)
        failing = SimpleNamespace(ok=False, fix=['echo', 'fix'], name='hooks', detail='missing')
        fixed   = SimpleNamespace(ok=True,  fix=None,            name='hooks', detail='ok')
        rounds  = iter([[failing], [fixed]])
        monkeypatch.setattr(setup_commands, 'doctor_checks', lambda: next(rounds))

        harness.run('doctor', '--yes')

        assert _banner_before_each_child(capsys.readouterr().out) == ['🔧 hooks: echo fix']
        assert harness.calls == [('shell_command', {'check': False, 'cwd': DOTFILES_DIR})]


class TestTestBanner:
    """
    Tests for the heading of the test command
    """
    def test_modifiers_sit_beneath_the_banner_unindented(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that the modifier lines follow the banner rule directly and are not indented
        """
        _Harness(monkeypatch, testing_commands).run('test-full', '--analyze', '--quick')

        lines = capsys.readouterr().out.splitlines()
        rule  = lines.index(RULE)
        assert lines[rule - 2:rule]  == ['', '🖥  Running tests...']
        assert all(not line.startswith(' ') for line in lines[rule + 1:rule + 4])
        assert re.search(r'coverage', lines[rule + 1])
