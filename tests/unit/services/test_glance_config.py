"""
Guards for the Glance config: Glance splices ``$include`` files into glance.yml textually
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT  = Path(__file__).resolve().parents[3]
CONFIG_DIR = REPO_ROOT / 'services' / 'glance' / 'config'
ROOT_FILE  = CONFIG_DIR / 'glance.yml'

INCLUDE_RE = re.compile(r'^[ \t]*-?[ \t]*\$include:\s*(\S+)\s*$', re.MULTILINE)


# ==================================================================================================
# Helpers
# ==================================================================================================


def _included_files() -> list[Path]:
    """
    Return the files glance.yml pulls in with ``$include``
    """
    return [CONFIG_DIR / name for name in INCLUDE_RE.findall(ROOT_FILE.read_text())]


def _splice(root: str, base: Path) -> str:
    """
    Mimic Glance's include expansion: replace each include line with the file's lines at the include's indent
    """
    def expand(match: re.Match[str]) -> str:
        indent = ' ' * (len(match.group(0)) - len(match.group(0).lstrip()))
        lines  = (base / match.group(1)).read_text().splitlines()
        # The "- " list marker of the include line is replaced by the included list itself
        return '\n'.join(indent + line for line in lines)

    return INCLUDE_RE.sub(expand, root)


# ==================================================================================================
# Unit tests
# ==================================================================================================


class TestGlanceIncludes:
    """
    Tests for the files included by glance.yml
    """
    def test_includes_are_discovered(self) -> None:
        """
        Test that glance.yml includes at least one existing file
        """
        files = _included_files()
        assert files
        assert all(f.is_file() for f in files)

    @pytest.mark.parametrize('path', _included_files(), ids=lambda p: p.name)
    def test_included_file_has_no_document_marker(self, path: Path) -> None:
        """
        Test that an included file has no document-start or document-end marker

        A marker is spliced mid-document and fails with "mapping values are not allowed in this context",
        which put Glance into a restart loop.
        """
        markers = [n for n, line in enumerate(path.read_text().splitlines(), 1) if line.rstrip() in ('---', '...')]
        assert not markers, f'{path.name}: document marker on line(s) {markers}'

    def test_spliced_document_parses(self) -> None:
        """
        Test that glance.yml parses as one YAML document once its includes are spliced in
        """
        merged = yaml.safe_load(_splice(ROOT_FILE.read_text(), CONFIG_DIR))
        names  = [page['name'] for page in merged['pages']]
        assert names == ['Home', 'Infrastructure']
