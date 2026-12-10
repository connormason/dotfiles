"""
Unit tests for ANSI styling
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from cli.utils import styling
from cli.utils.styling import style

ROOT = Path(__file__).resolve().parents[4]


class TestNoColor:
    """
    Tests for NO_COLOR handling in style()
    """
    def test_style_emits_ansi_by_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that styling is applied when NO_COLOR is off
        """
        monkeypatch.setattr(styling, 'NO_COLOR', False)
        assert style('hi', fg='red') == '\033[31mhi\033[0m'

    def test_style_is_plain_when_no_color_is_set(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that every style attribute is dropped when NO_COLOR is on
        """
        monkeypatch.setattr(styling, 'NO_COLOR', True)
        assert style('hi', fg='red', bg='blue', bold=True, dim=True, italic=True) == 'hi'

    def test_plain_style_still_stringifies(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        Test that non-str values are converted to str on the unstyled path
        """
        monkeypatch.setattr(styling, 'NO_COLOR', True)
        assert style(42, fg='red') == '42'

    @pytest.mark.parametrize(
        ('value', 'styled'),
        [
            (None,    True),
            ('',      True),
            ('1',     False),
            ('0',     False),
            ('false', False),
        ],
    )
    def test_env_var_follows_no_color_convention(self, value: str | None, styled: bool) -> None:
        """
        Test that any non-empty NO_COLOR value (even "0") disables styling and an empty or unset one does not
        """
        env = {key: val for key, val in os.environ.items() if key != 'NO_COLOR'}
        if value is not None:
            env['NO_COLOR'] = value

        code = (
            f'import sys; sys.path.insert(0, {str(ROOT)!r}); '
            'from cli.utils.styling import style; print(style("x", fg="red"))'
        )
        result = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True, check=True)
        assert (result.stdout.strip() != 'x') is styled


class TestBanner:
    """
    Tests for banner(), the heading printed above every step that runs a child process
    """
    def test_prints_blank_line_title_then_rule(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that the banner is a blank line, the title, and a rule as wide as the terminal
        """
        monkeypatch.setattr(styling, 'NO_COLOR', True)
        monkeypatch.setenv('COLUMNS', '60')

        styling.banner('📦 Building project...')

        assert capsys.readouterr().out == f'\n📦 Building project...\n{"─" * 60}\n'

    @pytest.mark.parametrize('columns', [20, 80, 133])
    def test_rule_width_follows_the_terminal(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        columns: int,
    ) -> None:
        """
        Test that the rule spans the terminal width reported through COLUMNS
        """
        monkeypatch.setattr(styling, 'NO_COLOR', True)
        monkeypatch.setenv('COLUMNS', str(columns))

        styling.banner('title')

        assert capsys.readouterr().out.splitlines()[2] == '─' * columns

    def test_title_is_bright_cyan_and_rule_is_dim(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that the title is bright cyan and the rule is dim when color is enabled
        """
        monkeypatch.setattr(styling, 'NO_COLOR', False)
        monkeypatch.setenv('COLUMNS', '10')

        styling.banner('title')

        out = capsys.readouterr().out

        assert styling.unstyle(out).startswith('\n')
        assert out.endswith(f'\033[96mtitle\033[0m\n\033[2m{"─" * 10}\033[0m\n')

    def test_no_carriage_returns(self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
        """
        Test that the banner is LF-only so piped logs stay clean
        """
        monkeypatch.setattr(styling, 'NO_COLOR', True)
        monkeypatch.setenv('COLUMNS', '30')

        styling.banner('title')

        assert '\r' not in capsys.readouterr().out
