"""
Unit tests for run.py command registration, parser construction, and dispatch
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
import types
from typing import TYPE_CHECKING
from typing import ClassVar

import pytest

import cli.commands  # noqa: F401  (importing registers every command)
from cli.commands import inventory as inventory_commands
from cli.commands import utilities as utilities_commands
from cli.infra import command as command_module
from cli.infra import config
from cli.infra import main as main_module
from cli.infra.command import Command
from cli.infra.command import get_commands
from cli.infra.config import DOTFILES_DIR
from cli.infra.config import MAKEFILE_GROUP_EMOJIS
from cli.infra.config import MAKEFILE_HELP_WIDTH
from cli.infra.config import MAKEFILE_TITLE_EMOJI
from cli.infra.config import SCRIPT_PATH
from cli.infra.config import ExitCode
from cli.infra.main import Args
from cli.infra.main import build_parser
from cli.infra.main import main
from cli.utils import shell as shell_module
from cli.utils.formatting import display_width
from cli.utils.styling import unstyle

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


# ==================================================================================================
# Fixtures
# ==================================================================================================


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch) -> dict[str, Command]:
    """
    Swap in an empty command registry so test-defined commands never leak into the real one
    """
    isolated: dict[str, Command] = {}
    monkeypatch.setattr(command_module, 'REGISTERED_COMMANDS', isolated)
    monkeypatch.setattr(main_module,    'REGISTERED_COMMANDS', isolated)
    return isolated


# ==================================================================================================
# Helpers
# ==================================================================================================


def _make_command(cls_name: str, *, register: bool = True, **attrs: object) -> type[Command]:
    """
    Define (and, by default, register) a no-op Command subclass with the given class attributes
    """
    namespace: dict[str, object] = {'run': lambda self, args: None, **attrs}
    return types.new_class(
        cls_name,
        (Command,),
        {'register': register},
        lambda ns: ns.update(namespace),
    )


def _subparsers(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    """
    Get the subcommand parsers of the root parser
    """
    action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    return dict(action.choices)


# ==================================================================================================
# Unit tests
# ==================================================================================================


class TestCommandRegistration:
    """
    Tests for Command subclass auto-registration
    """
    def test_subclass_registers_instance_under_derived_name(self, registry: dict[str, Command]) -> None:
        """
        Test that defining a subclass registers an instance named after the class minus its Command suffix
        """
        cls = _make_command('SampleCommand', __doc__='Do a sample thing')
        assert list(registry) == ['sample']
        assert isinstance(registry['sample'], cls)
        assert registry['sample'].description == 'Do a sample thing'

    def test_derived_name_lowercases_and_dashes_underscores(self, registry: dict[str, Command]) -> None:
        """
        Test that underscores become dashes and CamelCase is lowercased (not kebab-cased)
        """
        _make_command('Multi_WordCommand')
        assert list(registry) == ['multi-word']

    def test_explicit_name_and_description_win(self, registry: dict[str, Command]) -> None:
        """
        Test that explicit name and description class attributes override the derived values
        """
        _make_command('WhateverCommand', name='custom-name', description='Explicit', __doc__='Docstring')
        assert registry['custom-name'].description == 'Explicit'

    def test_register_false_skips_registration(self, registry: dict[str, Command]) -> None:
        """
        Test that register=False keeps an intermediate base class out of the registry, but not its subclasses
        """
        base = _make_command('BaseCommand', register=False)
        assert registry == {}

        types.new_class('ChildCommand', (base,), {}, lambda ns: ns.update({'__doc__': 'Child'}))
        assert list(registry) == ['child']

    def test_script_only_and_makefile_only_conflict(self, registry: dict[str, Command]) -> None:
        """
        Test that a command cannot be both script-only and makefile-only
        """
        with pytest.raises(ValueError, match='script_only'):
            _make_command('BothCommand', script_only=True, makefile_only=True)
        assert registry == {}

    def test_call_dispatches_to_run(self, registry: dict[str, Command]) -> None:
        """
        Test that calling a command instance invokes its run method with the parsed args
        """
        seen: list[argparse.Namespace] = []
        _make_command('RecordCommand', run=lambda self, args: seen.append(args))

        args = argparse.Namespace(flag=True)
        registry['record'](args)
        assert seen == [args]

    def test_real_commands_registered(self) -> None:
        """
        Test that every run.py command is registered, in definition order
        """
        assert list(command_module.REGISTERED_COMMANDS) == [
            'install', 'dev', 'shell', 'status', 'doctor', 'clean',
            'bootstrap', 'nas-provision', 'nas-deploy', 'ha-pull', 'ha-push',
            'stow', 'render', 'markedit-push', 'markedit-pull', 'track-claude',
            'inventory-hosts', 'inventory-status', 'update-inventory', 'vault-decrypt', 'vault-encrypt',
            'install-uv', 'install-hatch',
            'install-hooks', 'prepare-hooks', 'uninstall-hooks', 'run-hooks', 'pre',
            'test', 'test-full', 'test-unit', 'test-integration', 'test-cov', 'test-analyze',
            'docs-audit',
            'lock', 'lock-check', 'lock-upgrade', 'lock-sync',
            'prune-branches', 'diagnose', 'makefile', 'config', 'medialink',
        ]


class TestGetCommands:
    """
    Tests for get_commands filtering and grouping
    """
    @pytest.fixture(autouse=True)
    def _commands(self, registry: dict[str, Command]) -> None:
        """
        Register two grouped commands plus one ungrouped command
        """
        _make_command('AlphaCommand', group='G1')
        _make_command('BetaCommand',  group='G2')
        _make_command('GammaCommand')

    def test_by_name(self) -> None:
        """
        Test that commands are returned by name in registration order
        """
        assert list(get_commands()) == ['alpha', 'beta', 'gamma']

    def test_exclude(self) -> None:
        """
        Test that excluded names are dropped
        """
        assert list(get_commands(exclude=['beta'])) == ['alpha', 'gamma']

    def test_by_group_defaults_ungrouped_to_other_commands(self) -> None:
        """
        Test that grouping preserves insertion order and files ungrouped commands under Other commands
        """
        groups = get_commands(by_group=True)
        assert {group: list(cmds) for group, cmds in groups.items()} == {
            'G1':             ['alpha'],
            'G2':             ['beta'],
            'Other commands': ['gamma'],
        }

    def test_group_order(self) -> None:
        """
        Test that listed groups come first and unlisted groups follow in insertion order
        """
        groups = get_commands(by_group=True, group_order=['G2'])
        assert list(groups) == ['G2', 'G1', 'Other commands']


class TestBuildParser:
    """
    Tests for argument parser construction
    """
    def test_every_command_has_subparser(self) -> None:
        """
        Test that each registered command gets a subparser
        """
        assert set(_subparsers(build_parser())) == set(command_module.REGISTERED_COMMANDS)

    def test_help_option_in_other_options_group(self) -> None:
        """
        Test that subcommand -h/--help lives in a trailing Other options group
        """
        for name, subparser in _subparsers(build_parser()).items():
            last_group = subparser._action_groups[-1]
            assert last_group.title == 'Other options', name
            assert ['-h', '--help'] in [a.option_strings for a in last_group._group_actions], name

    def test_add_help_false_omits_help(self, registry: dict[str, Command]) -> None:
        """
        Test that add_help=False suppresses the subcommand help option
        """
        _make_command('QuietCommand', add_help=False)
        subparser = _subparsers(build_parser())['quiet']
        assert not any('-h' in a.option_strings for a in subparser._actions)

    def test_parses_into_typed_args(self) -> None:
        """
        Test that subcommand options land on the root Args namespace
        """
        args = build_parser().parse_args(['stow', '-n', 'zsh'], namespace=Args())
        assert args.command  == 'stow'
        assert args.simulate is True
        assert args.packages == ['zsh']

    @pytest.mark.parametrize(
        ('argv',                   'expected'),
        [
            (['-d',         'pre'], True),
            (['--debug',    'pre'], True),
            (['--no-debug', 'pre'], False),
            (['pre'],               False),
        ],
    )
    def test_debug_flag(self, monkeypatch: pytest.MonkeyPatch, argv: list[str], expected: bool) -> None:
        """
        Test the -d/--debug/--no-debug root option
        """
        monkeypatch.setattr(config, 'RUN_DEBUG', False)
        assert build_parser().parse_args(argv, namespace=Args()).debug is expected


class TestMain:
    """
    Tests for main() dispatch and exit codes
    """
    @pytest.fixture(autouse=True)
    def _no_debug(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Keep main() from leaking a debug-mode change into other tests
        """
        monkeypatch.setattr(config, 'RUN_DEBUG', False)

    def test_no_command_prints_help_and_fails(self, capsys: pytest.CaptureFixture[str]) -> None:
        """
        Test that running without a command prints help and exits 1
        """
        with pytest.raises(SystemExit) as exc_info:
            main([])
        assert exc_info.value.code == ExitCode.COMMAND_FAILED
        assert "Runner script for Connor's dotfiles" in capsys.readouterr().out

    def test_dispatches_to_command(self, registry: dict[str, Command]) -> None:
        """
        Test that main() runs the selected command with the parsed args
        """
        seen: list[argparse.Namespace] = []
        _make_command('RecordCommand', run=lambda self, args: seen.append(args))
        main(['record'])
        assert [a.command for a in seen] == ['record']

    @pytest.mark.parametrize(
        ('env_debug', 'argv', 'expected'),
        [
            (False, ['probe'],               False),
            (False, ['-d',         'probe'], True),
            (True,  ['probe'],               True),
            (True,  ['--no-debug', 'probe'], False),
        ],
    )
    def test_debug_flag_sets_run_debug(
        self,
        registry: dict[str, Command],
        monkeypatch: pytest.MonkeyPatch,
        env_debug: bool,
        argv: list[str],
        expected: bool,
    ) -> None:
        """
        Test that the parsed --debug/--no-debug value (defaulting to the env var) is what commands see as RUN_DEBUG
        """
        monkeypatch.setattr(config, 'RUN_DEBUG', env_debug)

        seen: list[bool] = []
        _make_command('ProbeCommand', run=lambda self, args: seen.append(config.RUN_DEBUG))
        main(argv)
        assert seen == [expected]

    @pytest.mark.parametrize(
        ('argv', 'expected'),
        [
            (['probe'],                 None),
            (['--uv-verbose', 'probe'], 'uv=debug'),
        ],
    )
    def test_uv_verbose_sets_rust_log(
        self,
        registry: dict[str, Command],
        monkeypatch: pytest.MonkeyPatch,
        argv: list[str],
        expected: str | None,
    ) -> None:
        """
        Test that --uv-verbose exports RUST_LOG=uv=debug to every subprocess the command runs
        """
        envvars: dict[str, str] = {}
        monkeypatch.setattr(main_module,  'UV_VERBOSE',          False)
        monkeypatch.setattr(main_module,  'RUN_COMMAND_ENVVARS', envvars)
        monkeypatch.setattr(shell_module, 'RUN_COMMAND_ENVVARS', envvars)
        _make_command('ProbeCommand')
        main(argv)
        assert envvars.get('RUST_LOG') == expected

    def test_keyboard_interrupt_exits_user_cancelled(self, registry: dict[str, Command]) -> None:
        """
        Test that Ctrl-C inside a command exits with USER_CANCELLED
        """
        def interrupt(self: Command, args: argparse.Namespace) -> None:
            raise KeyboardInterrupt

        _make_command('InterruptCommand', run=interrupt)
        with pytest.raises(SystemExit) as exc_info:
            main(['interrupt'])
        assert exc_info.value.code == ExitCode.USER_CANCELLED

    @pytest.mark.parametrize(
        ('argv', 'traceback_shown'),
        [
            (['explode'],       False),
            (['-d', 'explode'], True),
        ],
    )
    def test_unexpected_error_exits_command_failed(
        self,
        registry: dict[str, Command],
        capsys: pytest.CaptureFixture[str],
        argv: list[str],
        traceback_shown: bool,
    ) -> None:
        """
        Test that an unexpected exception exits 1, with a traceback only in debug mode
        """
        def explode(self: Command, args: argparse.Namespace) -> None:
            raise RuntimeError('boom')

        _make_command('ExplodeCommand', run=explode)
        with pytest.raises(SystemExit) as exc_info:
            main(argv)

        captured = capsys.readouterr()
        assert exc_info.value.code == ExitCode.COMMAND_FAILED
        assert 'Unexpected error: boom' in captured.out
        assert ('Traceback' in captured.err) is traceback_shown


class TestUpdateInventory:
    """
    Tests for the update-inventory command's pull/clone dispatch and retry behavior
    """
    PULL:   ClassVar[list[str]] = ['git', 'pull', 'origin', 'main']
    STATUS: ClassVar[list[str]] = ['git', 'status', '--porcelain']
    RESET:  ClassVar[list[str]] = ['git', 'reset', '--hard', 'HEAD']

    @pytest.fixture
    def calls(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[list[str]]:
        """
        Point the inventory at a temp dir, fake shell_command, and record every command it is asked to run
        """
        monkeypatch.setattr(inventory_commands, 'INVENTORY_DIR',        tmp_path / 'inventory')
        monkeypatch.setattr(inventory_commands, 'handle_command_error', lambda *args, **kwargs: None)
        monkeypatch.setattr(time,               'sleep',                lambda seconds: None)

        self.failing: set[str]                = set()
        self.kwargs:  list[dict[str, object]] = []
        self.dirty:   bool                    = False
        recorded:     list[list[str]]         = []

        def fake_shell_command(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            recorded.append(cmd)
            self.kwargs.append(kwargs)
            if cmd[1] in self.failing:
                raise subprocess.CalledProcessError(1, cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout=' M hosts.yml\n' if self.dirty else '')

        monkeypatch.setattr(inventory_commands, 'shell_command', fake_shell_command)
        return recorded

    @staticmethod
    def _run(force: bool = False) -> None:
        """
        Invoke update-inventory through the registry
        """
        get_commands()['update-inventory'](argparse.Namespace(force=force))

    def test_pulls_existing_repo(self, calls: list[list[str]]) -> None:
        """
        Test that an existing git checkout is pulled without touching local changes
        """
        (inventory_commands.INVENTORY_DIR / '.git').mkdir(parents=True)
        self._run()
        assert calls == [self.PULL]

    def test_force_resets_dirty_checkout_before_pull(self, calls: list[list[str]]) -> None:
        """
        Test that --force discards uncommitted changes before pulling
        """
        (inventory_commands.INVENTORY_DIR / '.git').mkdir(parents=True)
        self.dirty = True
        self._run(force=True)
        assert calls == [self.STATUS, self.RESET, self.PULL]

    def test_force_skips_reset_on_clean_checkout(self, calls: list[list[str]]) -> None:
        """
        Test that --force only resets when the status shows changes
        """
        (inventory_commands.INVENTORY_DIR / '.git').mkdir(parents=True)
        self._run(force=True)
        assert calls == [self.STATUS, self.PULL]

    def test_clones_when_missing(self, calls: list[list[str]]) -> None:
        """
        Test that a missing inventory directory is cloned
        """
        self._run()
        assert calls == [[
            'git', 'clone', '--no-progress',
            inventory_commands.INVENTORY_REPO_URL,
            str(inventory_commands.INVENTORY_DIR),
        ]]

    def test_reclones_non_git_directory(self, calls: list[list[str]]) -> None:
        """
        Test that an inventory directory that is not a git repo is removed and re-cloned
        """
        inventory_commands.INVENTORY_DIR.mkdir()
        (inventory_commands.INVENTORY_DIR / 'stale.yml').write_text('x')
        self._run()

        assert not (inventory_commands.INVENTORY_DIR / 'stale.yml').exists()
        assert [cmd[1] for cmd in calls] == ['clone']

    def test_exhausted_retries_exit_command_failed(self, calls: list[list[str]]) -> None:
        """
        Test that a pull failing on every attempt is retried three times (re-running the force reset) then exits 1
        """
        (inventory_commands.INVENTORY_DIR / '.git').mkdir(parents=True)
        self.failing = {'pull'}
        with pytest.raises(SystemExit) as exc_info:
            self._run(force=True)

        assert exc_info.value.code == ExitCode.COMMAND_FAILED
        assert calls == [self.STATUS, self.PULL] * 3

    @pytest.mark.parametrize('existing', [True, False])
    def test_pull_and_clone_tee_their_output_for_ssh_diagnosis(
        self,
        calls: list[list[str]],
        existing: bool,
    ) -> None:
        """
        Test that git pull and clone run with tee, so a failure still carries the output detect_ssh_error inspects, and
        that neither asks for indented output
        """
        if existing:
            (inventory_commands.INVENTORY_DIR / '.git').mkdir(parents=True)
        self._run()

        [kwargs] = self.kwargs
        assert kwargs['tee'] is True
        assert 'indent' not in kwargs

    def test_force_reset_runs_unindented(self, calls: list[list[str]]) -> None:
        """
        Test that the hard reset, which only prints a failure message, inherits stdio instead of being indented
        """
        (inventory_commands.INVENTORY_DIR / '.git').mkdir(parents=True)
        self.dirty = True
        self._run(force=True)

        assert [kwargs.get('indent') for kwargs in self.kwargs] == [None, None, None]

    def test_update_runs_under_a_banner(
        self,
        calls: list[list[str]],
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that the update is headed by a banner and the outcome is separated from git's output by a blank line
        """
        monkeypatch.setenv('COLUMNS', '40')
        (inventory_commands.INVENTORY_DIR / '.git').mkdir(parents=True)
        self._run()

        lines = unstyle(capsys.readouterr().out).splitlines()
        assert lines == ['', '🔄 Updating inventory...', '─' * 40, '', '✅ Inventory updated']


class TestMakefileCommand:
    """
    Tests for the makefile command
    """
    def test_generated_makefile_matches_checked_in(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that regenerating the Makefile reproduces the checked-in file (drift guard)
        """
        generated = tmp_path / 'Makefile'
        monkeypatch.setattr(utilities_commands, 'MAKEFILE', generated)
        get_commands()['makefile'](build_parser().parse_args(['makefile']))
        assert generated.read_text() == (DOTFILES_DIR / 'Makefile').read_text()

    @pytest.mark.parametrize('no_color', [None, '1'])
    def test_generated_makefile_is_independent_of_no_color(self, tmp_path: Path, no_color: str | None) -> None:
        """
        Test that the generated Makefile matches the checked-in file whether or not NO_COLOR is set
        """
        generated = tmp_path / 'Makefile'
        env = {key: val for key, val in os.environ.items() if key != 'NO_COLOR'}
        if no_color is not None:
            env['NO_COLOR'] = no_color

        code = (
            'import sys; '
            f'sys.path.insert(0, {str(DOTFILES_DIR)!r}); '
            'import run; '
            'from pathlib import Path; '
            'from cli.commands import utilities; '
            'from cli.infra.command import get_commands; '
            'from cli.infra.main import build_parser; '
            f'utilities.MAKEFILE = Path({str(generated)!r}); '
            "get_commands()['makefile'](build_parser().parse_args(['makefile']))"
        )
        subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True, check=True)
        assert generated.read_text() == (DOTFILES_DIR / 'Makefile').read_text()


class TestMakefileHelp:
    """
    Tests for the boxed, grouped `help` target that the makefile command generates
    """
    VAR = re.compile(r'\$\(([A-Z_]+)\)')

    @pytest.fixture
    def generate(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[], list[str]]:
        """
        Build a function that runs the makefile command into a temp file and returns the generated lines
        """
        generated = tmp_path / 'Makefile'
        monkeypatch.setattr(utilities_commands, 'MAKEFILE', generated)

        def run() -> list[str]:
            get_commands()['makefile'](build_parser().parse_args(['makefile']))
            return generated.read_text().splitlines()

        return run

    @classmethod
    def _help_recipe(cls, lines: list[str]) -> list[str]:
        """
        Get the echo lines of the help target as the text they print: variable references removed, quotes stripped
        """
        start = lines.index('help: ## Show this help message') + 1
        end   = next(i for i in range(start, len(lines)) if not lines[i].startswith('\t'))
        return [cls.VAR.sub('', line.removeprefix('\t@echo "').removesuffix('"')) for line in lines[start:end]]

    def test_header_is_a_box_whose_borders_line_up(self, generate: Callable[[], list[str]]) -> None:
        """
        Test that every row of the header box, emoji line included, is the same number of terminal columns wide
        """
        rows = self._help_recipe(generate())[1:7]

        assert rows[0].lstrip().startswith('╭')
        assert rows[-1].lstrip().startswith('╰')
        assert {display_width(row) for row in rows} == {2 + MAKEFILE_HELP_WIDTH}
        assert all(row.lstrip().startswith('│') and row.endswith('│') for row in rows[1:-1])

    def test_header_titles_the_project_with_a_subtitle(self, generate: Callable[[], list[str]]) -> None:
        """
        Test that the box carries the emoji and title, then a subtitle line
        """
        rows = self._help_recipe(generate())[1:7]

        assert MAKEFILE_TITLE_EMOJI in rows[2]
        assert 'dotfiles Makefile'  in rows[2]
        assert 'Runner script'      in rows[3]

    def test_each_group_has_an_emoji_heading_above_a_full_width_rule(self, generate: Callable[[], list[str]]) -> None:
        """
        Test that a group heading is directly followed by a rule exactly MAKEFILE_HELP_WIDTH columns wide
        """
        recipe = self._help_recipe(generate())

        for group, emoji in MAKEFILE_GROUP_EMOJIS.items():
            heading = recipe.index(f'  {emoji}{group}')
            assert recipe[heading + 1] == f'  {"─" * MAKEFILE_HELP_WIDTH}'

    def test_commands_are_indented_four_spaces_under_their_group(self, generate: Callable[[], list[str]]) -> None:
        """
        Test that command rows sit four spaces in, between their group's rule and the blank line closing the group
        """
        recipe = self._help_recipe(generate())

        rule  = recipe.index(f'  {"─" * MAKEFILE_HELP_WIDTH}')
        first = recipe[rule + 1]
        assert first.startswith('    ')
        assert not first.startswith('     ')

    def test_group_missing_from_the_emoji_map_gets_a_plain_heading(
        self,
        generate: Callable[[], list[str]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """
        Test that a group with no emoji still renders its heading, with no stray padding
        """
        monkeypatch.setattr(utilities_commands, 'MAKEFILE_GROUP_EMOJIS', {})
        recipe = self._help_recipe(generate())

        assert '  Setup & Environment' in recipe
        assert recipe[recipe.index('  Setup & Environment') + 1] == f'  {"─" * MAKEFILE_HELP_WIDTH}'

    def test_every_color_variable_the_help_uses_is_defined(self, generate: Callable[[], list[str]]) -> None:
        """
        Test that each $(VAR) referenced in the help recipe has a matching assignment, and that YELLOW is gone
        """
        lines   = generate()
        defined = {line.split(' :=')[0] for line in lines if ' := ' in line}
        used    = {name for line in lines if line.startswith('\t@echo') for name in self.VAR.findall(line)}

        assert used <= defined
        assert 'YELLOW' not in defined
        assert {'BRIGHT_CYAN', 'BOLD', 'DIM', 'DIM_BRIGHT_WHITE'} <= defined

    def test_targets_and_recipes_are_unchanged(self, generate: Callable[[], list[str]]) -> None:
        """
        Test that each command keeps its documented target line and its run.py recipe beneath the help target
        """
        lines = generate()

        assert 'install: ## Install dependencies into active environment (or .venv if no active environment)' in lines
        assert f'\t@python3 {SCRIPT_PATH.relative_to(DOTFILES_DIR)} install' in lines

    def test_dollar_signs_in_descriptions_are_escaped_for_make(self, generate: Callable[[], list[str]]) -> None:
        """
        Test that a literal $ in a description survives both make and the shell, which would otherwise expand $VISUAL
        """
        config_row = next(line for line in generate() if '$(BRIGHT_WHITE)config ' in line)

        assert '\\$$VISUAL / \\$$EDITOR' in config_row

    @pytest.mark.skipif(not shutil.which('make'), reason='make not available')
    def test_make_prints_the_dollar_signs_literally(self, tmp_path: Path, generate: Callable[[], list[str]]) -> None:
        """
        Test that `make help` shows $VISUAL and $EDITOR even when those variables are set in the environment
        """
        generate()
        env    = {**os.environ, 'VISUAL': 'leaked-visual', 'EDITOR': 'leaked-editor'}
        result = subprocess.run(
            ['make', '-f', str(tmp_path / 'Makefile'), 'help'],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )

        assert '$VISUAL / $EDITOR' in unstyle(result.stdout)
        assert 'leaked' not in result.stdout


class TestEscapeForMakeEcho:
    """
    Tests for escape_for_make_echo
    """
    @pytest.mark.parametrize(
        ('text', 'expected'),
        [
            ('plain text',        'plain text'),
            ('$VISUAL',           '\\$$VISUAL'),
            ('say "hi"',          'say \\"hi\\"'),
            ('`date`',            '\\`date\\`'),
            ('back\\slash',       'back\\\\slash'),
            ("it's fine",         "it's fine"),
        ],
    )
    def test_escapes_for_the_shell_then_for_make(self, text: str, expected: str) -> None:
        """
        Test that shell-significant characters inside double quotes are escaped and every dollar sign is doubled
        """
        assert utilities_commands.escape_for_make_echo(text) == expected
