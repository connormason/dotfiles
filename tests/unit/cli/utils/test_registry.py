"""
Unit tests for image-reference parsing, tag comparison, the registry client, and the services/ image inventory
"""
from __future__ import annotations

import email.message
import json
import urllib.error
from typing import TYPE_CHECKING

import pytest

from cli.utils.registry import DOCKER_HUB_REGISTRY
from cli.utils.registry import ImageUse
from cli.utils.registry import RegistryClient
from cli.utils.registry import RegistryError
from cli.utils.registry import TagListTruncated
from cli.utils.registry import assess_image
from cli.utils.registry import collect_images
from cli.utils.registry import newest_tag
from cli.utils.registry import parse_image
from cli.utils.registry import tag_key
from cli.utils.registry import tag_shape

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from cli.utils.registry import ImageRef

    Handler = Callable[[str, dict[str, str], str], tuple[dict[str, str], bytes]]

# ==================================================================================================
# Helpers
# ==================================================================================================


def _http_error(url: str, code: int, **headers: str) -> urllib.error.HTTPError:
    """
    Build an HTTPError carrying response headers
    """
    message = email.message.Message()
    for key, value in headers.items():
        message[key.replace('_', '-')] = value
    return urllib.error.HTTPError(url, code, 'fake', message, None)


class ScriptedClient(RegistryClient):
    """
    A RegistryClient whose HTTP layer is a function from (url, headers, method) to a reply or an exception
    """
    def __init__(self, handler: Handler) -> None:
        super().__init__()
        self.handler = handler
        self.requests: list[tuple[str, dict[str, str], str]] = []

    def _request(self, url: str, headers: dict[str, str], method: str) -> tuple[dict[str, str], bytes]:
        """
        Record the request and let the handler answer it
        """
        self.requests.append((url, headers, method))
        return self.handler(url, headers, method)


class FakeRegistry:
    """
    Stands in for RegistryClient in assess_image: fixed tag lists and digests, with the real client's call shape
    """
    def __init__(
        self,
        tags: list[str] | None = None,
        digest: str = 'sha256:aaa',
        *,
        truncate_first: bool = False,
    ) -> None:
        self.tags           = tags or []
        self.current_digest = digest
        self.truncate_first = truncate_first
        self.list_calls: list[str] = []

    def list_tags(self, ref: ImageRef, *, after: str = '') -> list[str]:
        """
        Return the tags, raising TagListTruncated on the first unscoped call when asked to
        """
        self.list_calls.append(after)
        if self.truncate_first and not after:
            raise TagListTruncated('too many tags')
        return self.tags

    def digest(self, _ref: ImageRef, _tag: str) -> str:
        """
        Return the digest the tag serves
        """
        return self.current_digest


def _use(raw: str) -> ImageUse:
    """
    Wrap an image reference as the use of a service
    """
    return ImageUse(service='svc', source='compose.yml', ref=parse_image(raw))


# ==================================================================================================
# Image references
# ==================================================================================================


class TestParseImage:
    """
    Tests for parse_image
    """
    @pytest.mark.parametrize(
        ('raw', 'expected'),
        [
            ('caddy:2-alpine',       (DOCKER_HUB_REGISTRY, 'library/caddy', '2-alpine', None)),
            ('linuxserver/plex',     (DOCKER_HUB_REGISTRY, 'linuxserver/plex', None, None)),
            ('localhost:5000/app:1', ('localhost:5000', 'app', '1', None)),
            ('ghcr.io/o/r@sha256:d', ('ghcr.io', 'o/r', None, 'sha256:d')),
            (
                'docker.io/valkey/valkey:9@sha256:abc',
                (DOCKER_HUB_REGISTRY, 'valkey/valkey', '9', 'sha256:abc'),
            ),
            (
                'ghcr.io/immich-app/immich-server:v3.4.3',
                ('ghcr.io', 'immich-app/immich-server', 'v3.4.3', None),
            ),
            (
                'lscr.io/linuxserver/smokeping:2.9.0-r0-ls194',
                ('ghcr.io', 'linuxserver/smokeping', '2.9.0-r0-ls194', None),
            ),
        ],
    )
    def test_applies_docker_defaulting(self, raw: str, expected: tuple[str, str, str | None, str | None]) -> None:
        """
        Test registry, repository, tag and digest for the reference forms the compose files use
        """
        ref = parse_image(raw)
        assert (ref.registry, ref.repository, ref.tag, ref.digest) == expected
        assert ref.raw == raw

    @pytest.mark.parametrize(
        ('raw', 'floating', 'pinned'),
        [
            ('linuxserver/plex',               True,  False),
            ('foo/bar:latest',                 True,  False),
            ('ghcr.io/o/r:stable',             True,  False),
            ('foo/bar:1.2.3',                  False, False),
            ('foo/bar:1.2.3@sha256:abc',       False, True),
        ],
    )
    def test_floating_and_pinned(self, raw: str, floating: bool, pinned: bool) -> None:
        """
        Test that a missing or moving tag is floating, and that only a digest counts as pinned
        """
        ref = parse_image(raw)
        assert ref.floating is floating
        assert ref.pinned   is pinned


# ==================================================================================================
# Tag comparison
# ==================================================================================================


class TestNewestTag:
    """
    Tests for tag_shape, tag_key and newest_tag
    """
    def test_shape_ignores_numbers_and_git_hashes(self) -> None:
        """
        Test that two releases of one line share a shape and a release candidate does not
        """
        assert tag_shape('1.43.5.11079-b3b13e506-ls330') == tag_shape('1.43.6.11212-fa660d0cd-ls338')
        assert tag_shape('v3.4.3')                       == tag_shape('v4.0.0')
        assert tag_shape('v3.4.3')                       != tag_shape('v4.0.0-rc.1')
        assert tag_shape('v3.4.3')                       != tag_shape('3.4.3')

    def test_key_excludes_the_git_hash(self) -> None:
        """
        Test that a hash made of digits and letters contributes no numbers to the sort key
        """
        assert tag_key('1.43.5.11079-b3b13e506-ls330') == (1, 43, 5, 11079, 330)

    @pytest.mark.parametrize(
        ('current', 'tags', 'expected'),
        [
            ('v3.4.3',  ['v3.4.2', 'v3.4.3', 'v3.5.0', 'v4.0.0', 'v4.0.0-rc.1', 'latest'], 'v4.0.0'),
            ('v3.4.3',  ['v3.4.2', 'v3.4.3'],                                              None),
            ('v3.9.0',  ['v3.10.0', 'v3.9.0'],                                             'v3.10.0'),
            ('4.0.20.3014-ls2', ['4.0.20.3014-ls329', '4.0.21.3030-ls330', 'latest'],     '4.0.21.3030-ls330'),
            (
                '1.43.5.11079-b3b13e506-ls330',
                ['1.43.6.11212-fa660d0cd-ls338', '1.43.5.11079-b3b13e506-ls330'],
                '1.43.6.11212-fa660d0cd-ls338',
            ),
            ('2.11.7-alpine', ['2.11.9-alpine', '2.11.9', '2.11.9-windowsservercore'],     '2.11.9-alpine'),
            ('v1.0.0',  [],                                                                None),
        ],
    )
    def test_picks_the_highest_tag_of_the_same_shape(self, current: str, tags: list[str], expected: str | None) -> None:
        """
        Test that numeric ordering (not lexical) decides, and that other tag shapes are never suggested
        """
        assert newest_tag(current, tags) == expected


# ==================================================================================================
# Registry client
# ==================================================================================================


class TestRegistryClient:
    """
    Tests for RegistryClient against a scripted HTTP layer
    """
    def test_answers_a_bearer_challenge_once_and_reuses_the_token(self) -> None:
        """
        Test the anonymous token flow: 401 with a challenge, a token fetch, a retry, then no further challenge
        """
        challenge = 'Bearer realm="https://auth.example/token",service="reg.example"'

        def handler(url: str, headers: dict[str, str], _method: str) -> tuple[dict[str, str], bytes]:
            if url.startswith('https://auth.example/token'):
                return {}, json.dumps({'token': 'tok'}).encode()
            if headers.get('Authorization') != 'Bearer tok':
                raise _http_error(url, 401, WWW_Authenticate=challenge)
            return {}, json.dumps({'tags': ['v1']}).encode()

        client = ScriptedClient(handler)
        ref    = parse_image('reg.example/team/app:v1')

        assert client.list_tags(ref) == ['v1']
        assert client.list_tags(ref) == ['v1']
        token_calls = [url for url, _h, _m in client.requests if url.startswith('https://auth.example/token')]
        assert len(token_calls) == 1
        assert 'scope=repository%3Ateam%2Fapp%3Apull' in token_calls[0]
        assert 'service=reg.example' in token_calls[0]

    def test_follows_pagination_links(self) -> None:
        """
        Test that Link rel=next headers are followed and the pages concatenated
        """
        def handler(url: str, _headers: dict[str, str], _method: str) -> tuple[dict[str, str], bytes]:
            if 'last=b' in url:
                return {}, json.dumps({'tags': ['c']}).encode()
            return {'link': '</v2/o/r/tags/list?n=1000&last=b>; rel="next"'}, json.dumps({'tags': ['a', 'b']}).encode()

        assert ScriptedClient(handler).list_tags(parse_image('reg.example/o/r:a')) == ['a', 'b', 'c']

    def test_cursor_is_sent_as_last(self) -> None:
        """
        Test that the after argument becomes the registry's last cursor
        """
        client = ScriptedClient(lambda *_: ({}, b'{"tags": []}'))
        client.list_tags(parse_image('reg.example/o/r:v1'), after='v1')

        assert client.requests[0][0].endswith('&last=v1')

    def test_a_huge_repository_raises_instead_of_returning_a_partial_list(self) -> None:
        """
        Test that exhausting MAX_PAGES is an error, never a silently short list
        """
        client = ScriptedClient(lambda *_: ({'link': '</v2/o/r/tags/list?last=x>; rel="next"'}, b'{"tags": ["t"]}'))
        client.MAX_PAGES = 3

        with pytest.raises(TagListTruncated):
            client.list_tags(parse_image('reg.example/o/r:v1'))
        assert len(client.requests) == 3

    def test_digest_reads_the_header_whatever_its_case(self) -> None:
        """
        Test that the digest comes from the lowercased header the transport layer produces
        """
        client = ScriptedClient(lambda *_: ({'docker-content-digest': 'sha256:abc'}, b''))

        assert client.digest(parse_image('reg.example/o/r:v1'), 'v1') == 'sha256:abc'
        assert client.requests[0][2] == 'HEAD'

    def test_missing_digest_header_is_an_error(self) -> None:
        """
        Test that a reply without a digest raises rather than comparing against nothing
        """
        client = ScriptedClient(lambda *_: ({}, b''))

        with pytest.raises(RegistryError, match='no digest'):
            client.digest(parse_image('reg.example/o/r:v1'), 'v1')

    @pytest.mark.parametrize(
        'failure',
        [
            urllib.error.URLError('unreachable'),
            TimeoutError('slow'),
        ],
    )
    def test_transport_failures_become_registry_errors(self, failure: Exception) -> None:
        """
        Test that network failures surface as RegistryError, chained from the original
        """
        def handler(*_args: object) -> tuple[dict[str, str], bytes]:
            raise failure

        with pytest.raises(RegistryError) as exc_info:
            ScriptedClient(handler).list_tags(parse_image('reg.example/o/r:v1'))
        assert exc_info.value.__cause__ is failure

    def test_non_https_token_realm_is_refused(self) -> None:
        """
        Test that a challenge pointing at a plain-http realm is not followed
        """
        def handler(url: str, _headers: dict[str, str], _method: str) -> tuple[dict[str, str], bytes]:
            raise _http_error(url, 401, WWW_Authenticate='Bearer realm="http://evil.example/token"')

        client = ScriptedClient(handler)
        with pytest.raises(RegistryError, match='unusable auth challenge'):
            client.list_tags(parse_image('reg.example/o/r:v1'))
        assert len(client.requests) == 1

    def test_a_second_401_after_authenticating_fails(self) -> None:
        """
        Test that a registry which keeps refusing the token does not loop
        """
        def handler(url: str, _headers: dict[str, str], _method: str) -> tuple[dict[str, str], bytes]:
            if url.startswith('https://auth.example'):
                return {}, b'{"token": "t"}'
            raise _http_error(url, 401, WWW_Authenticate='Bearer realm="https://auth.example/token"')

        with pytest.raises(RegistryError, match='HTTP 401'):
            ScriptedClient(handler).list_tags(parse_image('reg.example/o/r:v1'))

    def test_request_refuses_non_https_urls(self) -> None:
        """
        Test that the real transport never speaks plain http, even if a Link header asks it to
        """
        with pytest.raises(urllib.error.URLError, match='non-https'):
            RegistryClient()._request('http://reg.example/v2/', {}, 'GET')


# ==================================================================================================
# Assessment
# ==================================================================================================


class TestAssessImage:
    """
    Tests for assess_image
    """
    def test_reports_a_newer_release(self) -> None:
        """
        Test that a higher tag of the same shape is reported, with major jumps flagged
        """
        status = assess_image(_use('o/r:v3.4.3@sha256:aaa'), FakeRegistry(['v3.4.3', 'v4.0.0']))  # type: ignore[arg-type]

        assert status.newest      == 'v4.0.0'
        assert status.major_jump  is True
        assert status.rebuilt     is False

    def test_minor_bumps_are_not_major_jumps(self) -> None:
        """
        Test that a newer minor release is reported without the major flag
        """
        status = assess_image(_use('o/r:v3.4.3'), FakeRegistry(['v3.5.0']))  # type: ignore[arg-type]

        assert (status.newest, status.major_jump) == ('v3.5.0', False)

    def test_reports_a_rebuilt_tag(self) -> None:
        """
        Test that a pinned digest differing from what the tag serves now is a rebuild
        """
        status = assess_image(_use('o/r:9@sha256:old'), FakeRegistry(['9'], digest='sha256:new'))  # type: ignore[arg-type]

        assert status.rebuilt is True

    def test_matching_digest_is_not_a_rebuild(self) -> None:
        """
        Test that an unchanged tag reports nothing
        """
        status = assess_image(_use('o/r:v1@sha256:aaa'), FakeRegistry(['v1']))  # type: ignore[arg-type]

        assert (status.newest, status.rebuilt, status.error) == (None, False, None)

    def test_unpinned_reference_is_never_a_rebuild(self) -> None:
        """
        Test that without a digest there is nothing to compare, so no rebuild is claimed
        """
        status = assess_image(_use('o/r:v1'), FakeRegistry(['v1'], digest='sha256:zzz'))  # type: ignore[arg-type]

        assert status.rebuilt is False

    def test_floating_tag_skips_the_version_comparison(self) -> None:
        """
        Test that a floating tag lists no tags and suggests nothing
        """
        registry = FakeRegistry(['v9.9.9'])
        status   = assess_image(_use('o/r:stable'), registry)  # type: ignore[arg-type]

        assert status.newest      is None
        assert registry.list_calls == []

    def test_a_truncated_listing_falls_back_to_the_cursor_at_the_current_tag(self) -> None:
        """
        Test that an oversized repository is read from the current tag onward instead of being given up on
        """
        registry = FakeRegistry(['pr-1', 'v4.0.0'], truncate_first=True)
        status   = assess_image(_use('o/r:v3.4.3'), registry)  # type: ignore[arg-type]

        assert registry.list_calls == ['', 'v3.4.3']
        assert status.newest       == 'v4.0.0'

    def test_registry_failures_are_captured_not_raised(self) -> None:
        """
        Test that a lookup failure lands in the status so one bad registry cannot abort the report
        """
        class Broken(FakeRegistry):
            def list_tags(self, ref: ImageRef, *, after: str = '') -> list[str]:
                raise RegistryError('boom')

        status = assess_image(_use('o/r:v1'), Broken())  # type: ignore[arg-type]

        assert status.error == 'boom'


# ==================================================================================================
# Inventory
# ==================================================================================================


class TestCollectImages:
    """
    Tests for collect_images
    """
    @staticmethod
    def _write(path: Path, text: str) -> None:
        """
        Write a file, creating its directory
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def test_reads_compose_images_and_dockerfile_bases(self, tmp_path: Path) -> None:
        """
        Test that a built service contributes its Dockerfile bases and not its local image tag
        """
        self._write(tmp_path / 'web' / 'compose.yml', 'services:\n  web:\n    image: caddy:2-alpine\n')
        self._write(
            tmp_path / 'tool' / 'compose.yml',
            'services:\n  tool:\n    build:\n      context: tool\n    image: nas-tool:local\n',
        )
        self._write(
            tmp_path / 'tool' / 'Dockerfile',
            'FROM --platform=linux/amd64 golang:1.22 AS build\n'
            'FROM scratch AS empty\n'
            'FROM build AS again\n'
            'FROM python:3.12-slim\n',
        )

        found = [(use.service, use.source, use.ref.raw) for use in collect_images(tmp_path)]

        assert found == [
            ('tool', 'Dockerfile',  'golang:1.22'),
            ('tool', 'Dockerfile',  'python:3.12-slim'),
            ('web',  'compose.yml', 'caddy:2-alpine'),
        ]

    def test_skips_disabled_services_and_interpolated_images(self, tmp_path: Path) -> None:
        """
        Test that compose.yml.disabled, ${VAR} references and image-less services contribute nothing
        """
        self._write(tmp_path / 'off' / 'compose.yml.disabled', 'services:\n  off:\n    image: pihole/pihole:latest\n')
        self._write(
            tmp_path / 'dyn' / 'compose.yml',
            'services:\n  dyn:\n    image: ${DYN_IMAGE}:1\n  other:\n    container_name: x\n',
        )

        assert collect_images(tmp_path) == []

    def test_deduplicates_an_image_within_a_service(self, tmp_path: Path) -> None:
        """
        Test that two containers of one service sharing an image are listed once
        """
        self._write(
            tmp_path / 'pair' / 'compose.yml',
            'services:\n  a:\n    image: o/r:1\n  b:\n    image: o/r:1\n',
        )

        assert len(collect_images(tmp_path)) == 1
