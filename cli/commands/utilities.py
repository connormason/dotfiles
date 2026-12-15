"""
Utility commands (makefile, diagnose)
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import ClassVar

from cli.infra.command import Command
from cli.infra.command import get_commands
from cli.infra.config import DIAGNOSTIC_SCRIPT_PATH
from cli.infra.config import DOTFILES_DIR
from cli.infra.config import MAKEFILE
from cli.infra.config import MAKEFILE_GROUP_EMOJIS
from cli.infra.config import MAKEFILE_HELP_COL_SPACING
from cli.infra.config import MAKEFILE_HELP_WIDTH
from cli.infra.config import MAKEFILE_TITLE_EMOJI
from cli.infra.config import PRUNE_MERGED_SCRIPT
from cli.infra.config import SCRIPT_PATH
from cli.utils.formatting import display_width
from cli.utils.scripts import check_script_validity
from cli.utils.shell import shell_command
from cli.utils.styling import banner
from cli.utils.styling import printf
from cli.utils.styling import style
from cli.utils.styling import unstyle

__all__ = [
    'DiagnoseCommand',
    'MakefileCommand',
    'PruneBranchesCommand',
    'escape_for_make_echo',
]


# ==================================================================================================
# Utilities commands
#
# General repository maintenance commands:
#   - diagnose:       Generate diagnostic report for python environment debug
#   - prune-branches: Delete local branches whose pull request has already merged
#   - makefile:       Generate Makefile targets from registered Command classes
#     - Parses all registered commands and creates equivalent Make targets
#     - Organizes targets by command group
#     - Preserves command descriptions in Make comments
#     - Auto-generates help target with formatted command listing
# ==================================================================================================


class PruneBranchesCommand(Command):
    """
    Delete local branches whose pull request has already merged (dry run unless --delete is given)
    """
    name:   ClassVar[str] = 'prune-branches'
    group:  ClassVar[str] = 'Utilities'
    epilog: ClassVar[str] = (
        'Runs the stowed git-prune-merged script on this repository. The same script is available in any\n'
        'repository as "git prune-merged" once the ghtools stow package is linked (run.py stow ghtools).\n'
        'A branch is deleted only when its pull request merged (into any target branch) and its tip is the merged\n'
        'commit or one of its ancestors, so squash-merged branches are found and unmerged local commits are kept.\n'
        'Checked-out branches, the default branch, and long-lived names (main, dev-*, release/*, backup/*) are\n'
        'skipped.'
    )

    class Args(argparse.Namespace):
        delete:       bool      # --delete
        yes:          bool      # --yes
        prune_remote: bool      # --prune-remote

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        def add_prune_opts() -> None:
            prune_opts = parser.add_argument_group('Prune options')
            prune_opts.add_argument(
                '-d',
                '--delete',
                action='store_true',
                help='Delete the merged branches (default: only list what would be deleted)',
            )
            prune_opts.add_argument(
                '-y',
                '--yes',
                action='store_true',
                help='Skip the confirmation prompt when deleting',
            )
            prune_opts.add_argument(
                '-p',
                '--prune-remote',
                action='store_true',
                help='Run "git fetch --prune" first to drop stale remote-tracking branches',
            )
        add_prune_opts()

    def run(self, args: Args) -> None:
        check_script_validity(PRUNE_MERGED_SCRIPT, 'git-prune-merged script')

        # Inherit stdio (no capture) so the script's confirmation prompt can read the terminal
        result = shell_command(
            [
                str(PRUNE_MERGED_SCRIPT),
                *(['--delete']       if args.delete       else []),
                *(['--yes']          if args.yes          else []),
                *(['--prune-remote'] if args.prune_remote else []),
            ],
            cwd=DOTFILES_DIR,
            check=False,
        )
        if result.returncode != 0:
            sys.exit(result.returncode)


class DiagnoseCommand(Command):
    """
    Gather and output local Python environment information to help triage installation/configuration issues
    """
    name:  ClassVar[str] = 'diagnose'
    group: ClassVar[str] = 'Utilities'

    class Args(argparse.Namespace):
        max_installed_packages: int | None      # --max-installed-packages
        save:                   bool            # --save
        json:                   bool            # --json
        output:                 Path | None     # --output

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        def add_console_out_opts() -> None:
            console_out_opts = parser.add_argument_group('Console output options')
            console_out_opts.add_argument(
                '--max-installed-packages',
                metavar='NUM',
                type=int,
                help='Max number of installed python packages to list under "INSTALLED PACKAGES"',
            )
        add_console_out_opts()

        def add_file_out_opts() -> None:
            file_out_opts = parser.add_argument_group('File output options')
            file_out_opts.add_argument(
                '-s',
                '--save',
                action='store_true',
                help='Save output to file instead of printing',
            )
            file_out_opts.add_argument(
                '-j',
                '--json',
                action='store_true',
                help='Output as JSON format',
            )
            file_out_opts.add_argument(
                '-o',
                '--output',
                type=Path,
                metavar='FILEPATH',
                help='Output file path (default: python_diagnostic_<timestamp>.txt)',
            )
        add_file_out_opts()

    def run(self, args: Args) -> None:
        check_script_validity(DIAGNOSTIC_SCRIPT_PATH, 'python diagnostic script')

        banner('🔧 Running python diagnostic script...')
        shell_command([
            sys.executable,
            str(DIAGNOSTIC_SCRIPT_PATH),
            *(['--max-installed-packages', str(args.max_installed_packages)] if args.max_installed_packages else []),
            *(['--save']                                                     if args.save                   else []),
            *(['--json']                                                     if args.json                   else []),
            *(['--output', str(args.output)]                                 if args.output                 else []),
        ])


class MakefileCommand(Command):
    """
    Generate Makefile from project management script commands
    """
    name:        ClassVar[str] = 'makefile'
    group:       ClassVar[str] = 'Utilities'
    description: ClassVar[str] = ' '.join([
        'Generate Makefile from project management script commands',
        style(f'({SCRIPT_PATH.name})', dim=True),
    ])

    class Args(argparse.Namespace):
        col_spacing: int        # --col-spacing

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            '-c',
            '--col-spacing',
            '--spacing',
            dest='col_spacing',
            metavar='COLS',
            type=int,
            default=MAKEFILE_HELP_COL_SPACING,
            help=(
                f'Width of spacing between command name and command description columns '
                f'in generated Makefile help target\n'
                f'(default: {MAKEFILE_HELP_COL_SPACING})'
            ),
        )

    def run(self, args: Args) -> None:
        command_groups: dict[str, dict[str, Command]] = {}
        command_names:  list[str]                     = []

        for group_name, commands in get_commands(by_group=True).items():
            for cmd_name, cmd_info in commands.items():
                if not cmd_info.script_only:
                    command_groups.setdefault(group_name, {})[cmd_name] = cmd_info
                    command_names.append(cmd_name)

        col1_width = len(max(command_names, key=len))
        rule       = '─' * MAKEFILE_HELP_WIDTH

        def box_row(styled: str = '', plain: str = '') -> str:
            """
            Build one ``echo`` line of the help header box, padded so the right border lines up

            :param styled: row content including color variables
            :param plain: the same content without color variables, used to measure the padding
            :return: the Makefile recipe line
            """
            pad = ' ' * (MAKEFILE_HELP_WIDTH - 2 - display_width(plain))
            return f'\t@echo "  $(BRIGHT_GREEN)│$(NC){styled}{pad}$(BRIGHT_GREEN)│$(NC)"'

        title_plain    = f'  {MAKEFILE_TITLE_EMOJI}  dotfiles Makefile'
        title_styled   = f'  {MAKEFILE_TITLE_EMOJI}  $(BOLD)$(BRIGHT_GREEN)dotfiles Makefile$(NC)'
        subtitle_plain = "      Runner script for Connor's dotfiles"

        lines: list[str] = [
            '#',
            "# Makefile for Connor's dotfiles",
            '#',
            f'# Auto-generated via `{SCRIPT_PATH.name} makefile`',
            '#',
            f'.PHONY: help {" ".join(command_names)}',
            '',
            'BRIGHT_CYAN := \\033[0;96m',
            'BRIGHT_GREEN := \\033[0;92m',
            'BRIGHT_WHITE := \\033[0;97m',
            'BOLD := \\033[1m',
            'DIM := \\033[2m',
            'DIM_BRIGHT_WHITE := \\033[2;97m',
            'NC := \\033[0m',
            '',
            'help: ## Show this help message',
            '\t@echo ""',
            f'\t@echo "  $(BOLD)$(BRIGHT_GREEN)╭{"─" * (MAKEFILE_HELP_WIDTH - 2)}╮$(NC)"',
            box_row(),
            box_row(title_styled, title_plain),
            box_row(f'$(DIM){subtitle_plain}$(NC)', subtitle_plain),
            box_row(),
            f'\t@echo "  $(BOLD)$(BRIGHT_GREEN)╰{"─" * (MAKEFILE_HELP_WIDTH - 2)}╯$(NC)"',
        ]

        # Add grouped help display
        for group_name, commands in command_groups.items():
            emoji = MAKEFILE_GROUP_EMOJIS.get(group_name, '')
            lines.extend([
                '\t@echo ""',
                f'\t@echo "  $(BRIGHT_CYAN){emoji}{group_name}$(NC)"',
                f'\t@echo "  $(DIM){rule}$(NC)"',
            ])
            for cmd_name, cmd_info in commands.items():
                desc = (
                    unstyle(cmd_info.description).splitlines()[0] if cmd_info.description else f'Run {cmd_name} command'
                )
                name_col = f'{cmd_name:<{col1_width + args.col_spacing}}'
                desc     = escape_for_make_echo(desc)
                lines.append(f'\t@echo "    $(BRIGHT_WHITE){name_col}$(NC) $(DIM_BRIGHT_WHITE){desc}$(NC)"')
        lines.extend(['\t@echo ""', ''])

        # Add targets grouped by section
        for group_name, commands in command_groups.items():
            lines.append(f'# {group_name}')
            for cmd_name, cmd_info in commands.items():
                target = f'{cmd_name}:'
                if cmd_info.description:
                    target += f' ## {unstyle(cmd_info.description).splitlines()[0]}'
                lines.extend([target, f'\t@python3 {SCRIPT_PATH.relative_to(DOTFILES_DIR)} {cmd_name}', ''])

        with MAKEFILE.open('w') as f:
            f.write('\n'.join(lines))
        printf('✅ Makefile updated', fg='bright_green')


# ==================================================================================================
# Helpers
# ==================================================================================================


def escape_for_make_echo(text: str) -> str:
    """
    Escape text for a Makefile recipe line of the form ``@echo "..."``

    The shell would expand ``$VISUAL``, a backtick, or an unbalanced quote inside the double quotes, and make would
    first expand ``$VISUAL`` as a variable of its own, so each is escaped for the shell and every ``$`` is doubled for
    make.

    :param text: text to print literally
    :return: text that is safe between the double quotes of an ``@echo`` recipe line
    """
    return re.sub(r'([\\"$`])', r'\\\1', text).replace('$', '$$')
