"""
Unit tests for the run.py nas-outdated command with the image inventory and registry lookups faked out
"""
from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

import pytest

import cli.commands  # noqa: F401  (importing registers every command)
from cli.commands import deploy as deploy_commands
from cli.infra.command import REGISTERED_COMMANDS
from cli.infra.command import get_commands
from cli.utils.registry import ImageStatus
from cli.utils.registry import ImageUse
from cli.utils.registry import parse_image
from cli.utils.styling import unstyle

if TYPE_CHECKING:
    from collections.abc import Callable


# ==================================================================================================
# Fixtures
# ==================================================================================================


@pytest.fixture
def fake_report(monkeypatch: pytest.MonkeyPatch) -> Callable[[list[ImageStatus]], None]:
    """
    Return a function that makes the command's inventory and lookups yield the given statuses
    """
    def install(statuses: list[ImageStatus]) -> None:
        by_use = {id(s.use): s for s in statuses}
        monkeypatch.setattr(deploy_commands, 'collect_images', lambda _dir: [s.use for s in statuses])
        monkeypatch.setattr(deploy_commands, 'assess_image',   lambda use, _client: by_use[id(use)])
        monkeypatch.setattr(deploy_commands, 'list_services',  lambda: sorted({s.use.service for s in statuses}))

    return install


# ==================================================================================================
# Helpers
# ==================================================================================================


def _status(service: str, raw: str, **findings: object) -> ImageStatus:
    """
    Build the findings for one image
    """
    use = ImageUse(service=service, source='compose.yml', ref=parse_image(raw))
    return ImageStatus(use=use, **findings)  # type: ignore[arg-type]


def _run(capsys: pytest.CaptureFixture[str], **kwargs: object) -> tuple[int, str]:
    """
    Run nas-outdated and return its exit status and unstyled output
    """
    namespace = argparse.Namespace(**{'service': None, 'exit_code': False, **kwargs})
    code      = 0
    try:
        get_commands()['nas-outdated'](namespace)
    except SystemExit as e:
        code = int(e.code or 0)

    return code, unstyle(capsys.readouterr().out)


# ==================================================================================================
# Unit tests
# ==================================================================================================


class TestNasOutdated:
    """
    Tests for the nas-outdated command
    """
    def test_registered_in_the_deploy_group(self) -> None:
        """
        Test that the command is grouped under Bootstrap & Deploy and gets a Makefile target
        """
        cmd = REGISTERED_COMMANDS['nas-outdated']
        assert cmd.group       == 'Bootstrap & Deploy'
        assert cmd.script_only is False

    def test_arguments(self) -> None:
        """
        Test that the service is optional and --exit-code is a flag
        """
        parser = argparse.ArgumentParser()
        get_commands()['nas-outdated'].add_arguments(parser)

        assert parser.parse_args([]).service                is None
        assert parser.parse_args(['plex']).service          == 'plex'
        assert parser.parse_args(['--exit-code']).exit_code is True

    def test_reports_every_verdict_and_exits_zero(
        self,
        fake_report: Callable[[list[ImageStatus]], None],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test the line printed for a current image, a floating tag, an update, a major jump and a rebuilt tag
        """
        fake_report([
            _status('alpha',   'o/a:1.0@sha256:aaa'),
            _status('bravo',   'o/b:1.0'),
            _status('charlie', 'o/c:v3.4.3@sha256:ccc', newest='v3.5.0'),
            _status('delta',   'o/d:v3.4.3@sha256:ddd', newest='v4.0.0'),
            _status('echo',    'o/e:9@sha256:eee',      rebuilt=True),
            _status('foxtrot', 'o/f'),
        ])
        code, out = _run(capsys)

        assert code == 0
        assert '✅ alpha'                                                in out
        assert 'current'                                                 in out
        assert 'no digest pin yet'                                       in out
        assert 'newer release v3.5.0'                                    in out
        assert 'newer release v4.0.0 (major)'                            in out
        assert 'tag was rebuilt since it was pinned'                     in out
        assert 'floating tag: pin a version'                             in out
        assert '6 images: 3 with updates or rebuilds, 0 lookup failures' in out
        assert '@sha256'                                             not in out

    def test_exit_code_flag_fails_when_updates_exist(
        self,
        fake_report: Callable[[list[ImageStatus]], None],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that --exit-code turns an available update into exit status 1, and stays 0 when all is current
        """
        fake_report([_status('alpha', 'o/a:1.0@sha256:aaa', newest='1.1')])
        assert _run(capsys, exit_code=True)[0]  == 1
        assert _run(capsys, exit_code=False)[0] == 0

        fake_report([_status('alpha', 'o/a:1.0@sha256:aaa')])
        assert _run(capsys, exit_code=True)[0] == 0

    def test_lookup_failures_exit_nonzero_and_are_listed(
        self,
        fake_report: Callable[[list[ImageStatus]], None],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that a registry error is shown against its image and fails the run even without --exit-code
        """
        fake_report([
            _status('alpha', 'o/a:1.0@sha256:aaa'),
            _status('bravo', 'o/b:1.0@sha256:bbb', error='ghcr.io: HTTP 500'),
        ])
        code, out = _run(capsys)

        assert code == 1
        assert '❌ bravo'                                                in out
        assert 'ghcr.io: HTTP 500'                                       in out
        assert '2 images: 0 with updates or rebuilds, 1 lookup failures' in out

    def test_service_argument_filters_the_report(
        self,
        fake_report: Callable[[list[ImageStatus]], None],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that naming a service reports only its images
        """
        fake_report([_status('alpha', 'o/a:1.0@sha256:aaa'), _status('bravo', 'o/b:1.0@sha256:bbb')])
        code, out = _run(capsys, service='bravo')

        assert code == 0
        assert 'bravo'     in out
        assert 'alpha' not in out
        assert '1 images:' in out

    def test_missing_pyyaml_is_a_setup_error(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that running outside uv without PyYAML exits 2 with the remedy, not a traceback
        """
        def no_yaml(_dir: object) -> list[ImageUse]:
            raise ImportError('yaml')

        monkeypatch.setattr(deploy_commands, 'collect_images', no_yaml)
        code, out = _run(capsys)

        assert code == 2
        assert 'PyYAML is required'                          in out
        assert 'uv-public.sh run python run.py nas-outdated' in out

    def test_unknown_service_is_a_setup_error(
        self,
        fake_report: Callable[[list[ImageStatus]], None],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        Test that a service without a compose.yml exits 2 before any registry is contacted
        """
        fake_report([_status('alpha', 'o/a:1.0@sha256:aaa')])
        code, out = _run(capsys, service='nope')

        assert code == 2
        assert 'No services/nope/compose.yml' in out
