"""
Unit tests for the plain-text formatting helpers
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from cli.utils.formatting import display_width


class TestDisplayWidth:
    """
    Tests for display_width, which counts terminal columns rather than characters
    """
    @pytest.mark.parametrize(
        ('text', 'columns'),
        [
            ('',                  0),
            ('plain text',       10),
            ('📦',                2),
            ('📦 Setup',          8),
            ('日本語',             6),
            ('\uff21\uff22',      4),   # fullwidth A and B
            ('🖥',                1),
            ('🖥  Testing',       10),
            ('─' * 5,             5),
            ('│  🏠  title  │',  15),
        ],
    )
    def test_counts_wide_characters_as_two_columns(self, text: str, columns: int) -> None:
        """
        Test that East Asian wide and fullwidth characters take two columns and everything else takes one
        """
        assert display_width(text) == columns
