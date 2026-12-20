"""
Guard tests: every image a deployed service uses names a release, so Renovate has a version to bump
"""
from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

import pytest

from cli.infra.config import DOTFILES_DIR
from cli.infra.config import SERVICES_DIR
from cli.utils.registry import collect_images

if TYPE_CHECKING:
    from cli.utils.registry import ImageUse

RENOVATE_CONFIG = DOTFILES_DIR / '.github' / 'renovate.json'


class TestImagePins:
    """
    Tests that services/ never falls back to a floating image tag
    """
    @pytest.mark.parametrize('use', collect_images(SERVICES_DIR), ids=lambda use: f'{use.service}:{use.ref.raw}')
    def test_image_names_a_release(self, use: ImageUse) -> None:
        """
        Test that the image carries a tag other than latest/stable, so a deploy cannot silently move to a new release
        """
        assert not use.ref.floating, (
            f'services/{use.service}: {use.ref.raw} floats. Pin it to a release tag '
            f'(and digest) so a deploy only changes when a PR does; see services/README.md, "Updating images"'
        )

    def test_the_inventory_is_not_empty(self) -> None:
        """
        Test that the inventory finds the services (a broken glob would make the pin test vacuous)
        """
        assert len(collect_images(SERVICES_DIR)) >= 20


class TestRenovateConfig:
    """
    Tests for .github/renovate.json
    """
    @pytest.fixture
    def config(self) -> dict:
        """
        Load the Renovate config
        """
        return json.loads(RENOVATE_CONFIG.read_text(encoding='utf-8'))

    def test_is_limited_to_the_image_managers(self, config: dict) -> None:
        """
        Test that Renovate touches compose files and Dockerfiles only (uv.lock and hooks have their own workflow)
        """
        assert sorted(config['enabledManagers']) == ['docker-compose', 'dockerfile']

    def test_linuxserver_images_have_a_versioning_regex_that_matches_their_pinned_tag(self, config: dict) -> None:
        """
        Test that each pinned linuxserver tag parses under the regex versioning rule written for it
        """
        rules = [r for r in config['packageRules'] if str(r.get('versioning', '')).startswith('regex:')]
        for use in collect_images(SERVICES_DIR):
            ref = use.ref
            if not ref.repository.startswith('linuxserver/'):
                continue

            names = {f'{ref.repository}', f'lscr.io/{ref.repository}'}
            rule  = next((r for r in rules if names & set(r['matchPackageNames'])), None)
            assert rule is not None, f'{ref.repository} has no regex versioning rule'

            # Renovate's JavaScript named groups (?<name>...) are (?P<name>...) in Python
            pattern = re.sub(r'\(\?<(\w+)>', r'(?P<\1>', rule['versioning'].removeprefix('regex:'))
            assert re.fullmatch(pattern, ref.tag or ''), f'{ref.tag} does not match {pattern}'

    def test_docker_socket_proxy_is_never_automerged(self, config: dict) -> None:
        """
        Test that the component fronting the Docker socket is not on the unattended merge-and-deploy lane
        """
        for rule in config['packageRules']:
            if rule.get('automerge'):
                assert 'tecnativa/docker-socket-proxy' not in rule['matchPackageNames']
