"""
Utility commands (makefile, diagnose)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import ClassVar

from cli.infra.command import Command
from cli.infra.command import get_commands
from cli.infra.config import DIAGNOSTIC_SCRIPT_PATH
from cli.infra.config import DOTFILES_DIR
from cli.infra.config import MAKEFILE
from cli.infra.config import MAKEFILE_HELP_COL_SPACING
from cli.infra.config import SCRIPT_PATH
from cli.infra.config import ExitCode
from cli.utils.branches import BranchAction
from cli.utils.branches import BranchVerdict
from cli.utils.branches import delete_branch
from cli.utils.branches import find_prunable_branches
from cli.utils.formatting import folduser
from cli.utils.prompts import confirm
from cli.utils.scripts import check_script_validity
from cli.utils.shell import shell_command
from cli.utils.styling import optstyle
from cli.utils.styling import printf
from cli.utils.styling import style
from cli.utils.styling import unstyle

__all__ = [
    'DiagnoseCommand',
    'MakefileCommand',
    'PruneBranchesCommand',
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

    @staticmethod
    def _print_group(title: str, emoji: str, fg: str, verdicts: list[BranchVerdict]) -> None:
        """
        Print one action group: a heading and a line per branch with its reason

        :param title: group heading
        :param emoji: heading emoji
        :param fg: heading color
        :param verdicts: the group's verdicts (nothing is printed when empty)
        """
        if not verdicts:
            return

        printf('')
        printf(f'{emoji} {title} ({len(verdicts)})', fg=fg, bold=True)

        width = max(len(verdict.branch.name) for verdict in verdicts)
        for verdict in verdicts:
            reason = folduser(verdict.reason) if verdict.action is BranchAction.SKIP else verdict.reason
            printf(f'{style(verdict.branch.name.ljust(width), fg="bright_white")}  {style(reason, dim=True)}', indent=3)

    def run(self, args: Args) -> None:
        if args.prune_remote:
            printf('🧹 Pruning stale remote-tracking branches...', fg='bright_cyan')
            shell_command(['git', 'fetch', '--prune'], indent=3)

        printf('🔎 Checking local branches against merged pull requests...', fg='bright_cyan')
        verdicts, used_fallback = find_prunable_branches()
        if used_fallback:
            printf(
                '🟡 GitHub is unreachable: using git history only, which cannot see squash-merged branches',
                fg='bright_yellow',
                indent=3,
            )

        by_action = {action: [v for v in verdicts if v.action is action] for action in BranchAction}
        deletable = by_action[BranchAction.DELETE]

        self._print_group('Merged, safe to delete',     '🗑 ', 'bright_green',  deletable)
        self._print_group('Kept (not provably merged)', '🟡',  'bright_yellow', by_action[BranchAction.KEEP])
        self._print_group('Skipped (protected)',        '⏩',  'bright_white',  by_action[BranchAction.SKIP])
        printf('')

        if not deletable:
            printf('✅ No merged branches to delete', fg='bright_green')
            return
        if not args.delete:
            printf(f'Run with {optstyle("--delete")} to delete the {len(deletable)} merged branch(es)', dim=True)
            return

        noun = 'branch' if len(deletable) == 1 else 'branches'
        if not (args.yes or confirm(f'Delete {len(deletable)} local {noun}?', default=False)):
            printf('⚠️  Cancelled, no branches deleted', fg='yellow')
            sys.exit(ExitCode.USER_CANCELLED)

        failures = 0
        for verdict in deletable:
            error = delete_branch(verdict.branch)
            if error is None:
                printf(
                    f'✅ Deleted {style(verdict.branch.name, fg="bright_white")} '
                    f'{style(f"(was {verdict.branch.tip[:7]})", dim=True)}',
                    fg='bright_green',
                )
            else:
                failures += 1
                printf(f'❌ Could not delete {verdict.branch.name}: {error}', fg='bright_red')

        if failures:
            sys.exit(ExitCode.COMMAND_FAILED)
        printf('Restore a deleted branch with: git branch <name> <sha>', dim=True)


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

        printf('🔧 Running python diagnostic script...', fg='bright_cyan')
        shell_command([
            sys.executable,
            str(DIAGNOSTIC_SCRIPT_PATH),
            *(['--max-installed-packages', str(args.max_installed_packages)] if args.max_installed_packages else []),
            *(['--save']                                                     if args.save                   else []),
            *(['--json']                                                     if args.json                   else []),
            *(['--output', str(args.output)]                                 if args.output                 else []),
        ], indent=3)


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

        lines: list[str] = [
            '#',
            "# Makefile for Connor's dotfiles",
            '#',
            f'# Auto-generated via `{SCRIPT_PATH.name} makefile`',
            '#',
            f'.PHONY: help {" ".join(command_names)}',
            '',
            'BRIGHT_GREEN := \\033[0;92m',
            'BRIGHT_WHITE := \\033[0;97m',
            'YELLOW := \\033[0;33m',
            'NC := \\033[0m',
            '',
            'help: ## Show this help message',
            '\t@echo "$(BRIGHT_GREEN)Runner script for Connor\'s dotfiles$(NC)"',
            '\t@echo ""',
        ]

        # Add grouped help display
        col1_width = len(max(command_names, key=len))
        for group_name, commands in command_groups.items():
            lines.append(f'\t@echo "$(BRIGHT_WHITE){group_name}:$(NC)"')
            for cmd_name, cmd_info in commands.items():
                desc = (
                    unstyle(cmd_info.description).splitlines()[0] if cmd_info.description else f'Run {cmd_name} command'
                )
                lines.append(f'\t@echo "  $(YELLOW){cmd_name:<{col1_width + args.col_spacing}}$(NC) {desc}"')
            lines.append('\t@echo ""')
        lines.append('')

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
