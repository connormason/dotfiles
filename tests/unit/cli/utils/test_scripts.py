"""
Unit tests for the script helpers (run_installer)
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from cli.utils import scripts
from cli.utils import styling
from cli.utils.shell import ShellCommandError


class TestRunInstaller:
    """
    Tests for run_installer
    """
    @pytest.fixture(autouse=True)
    def installer(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
        """
        Point the uv installer at a script that exists, with plain output on a 40-column terminal
        """
        script = tmp_path / 'install_uv.py'
        script.write_text('#!/usr/bin/env python3\n')
        script.chmod(0o755)

        monkeypatch.setitem(scripts.INSTALLER_SCRIPTS, 'uv', script)
        monkeypatch.setattr(styling, 'NO_COLOR', True)
        monkeypatch.setenv('COLUMNS', '40')
        return script

    def test_heads_the_installer_with_a_banner_and_runs_it_unindented(
        self,
        installer: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that the installer runs under a banner and its output is not re-indented
        """
        calls: list[tuple[list[str], dict[str, object]]] = []

        def fake_shell_command(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            calls.append((cmd, kwargs))
            return subprocess.CompletedProcess(cmd, 0)

        monkeypatch.setattr(scripts, 'shell_command', fake_shell_command)

        assert scripts.run_installer('uv', indent=3) is True

        assert capsys.readouterr().out == f'\n💿 Installing uv...\n{"─" * 40}\n'
        assert calls == [([sys.executable, str(installer), '--ensure'], {})]

    def test_failure_message_keeps_the_requested_indent(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that a failed install reports its exit code at the caller's indent
        """
        def failing(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            raise ShellCommandError(7, 'install_uv.py')

        monkeypatch.setattr(scripts, 'shell_command', failing)

        assert scripts.run_installer('uv', indent=3) is False

        assert '   ❌ uv installation failed (exit code 7)' in capsys.readouterr().out
