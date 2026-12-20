"""
Container image references, read-only registry lookups, and the pinned-image inventory behind ``nas-outdated``
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import ClassVar

if TYPE_CHECKING:
    from pathlib import Path

__all__ = [
    'ImageRef',
    'ImageStatus',
    'ImageUse',
    'RegistryClient',
    'RegistryError',
    'TagListTruncated',
    'assess_image',
    'collect_images',
    'newest_tag',
    'parse_image',
    'tag_key',
    'tag_shape',
]


# ==================================================================================================
# Image references
# ==================================================================================================

DOCKER_HUB_REGISTRY: str = 'registry-1.docker.io'

# Registry hostnames that are aliases for another registry's API (lscr.io fronts linuxserver's images on ghcr.io)
REGISTRY_ALIASES: dict[str, str] = {
    'docker.io':       DOCKER_HUB_REGISTRY,
    'index.docker.io': DOCKER_HUB_REGISTRY,
    'lscr.io':         'ghcr.io',
}

# Tags that name a moving target rather than a release
FLOATING_TAGS: frozenset[str] = frozenset({'latest', 'stable', 'edge', 'nightly', 'develop', 'main', 'master'})

# A FROM line of a Dockerfile: the image and, optionally, the stage alias
DOCKERFILE_FROM = re.compile(r'^\s*FROM\s+(?:--\S+\s+)*(?P<image>\S+)(?:\s+AS\s+(?P<alias>\S+))?\s*$', re.IGNORECASE)

# A git-hash segment of a tag (``1.43.5.11079-b3b13e506-ls330``): not part of the version, so ignored when comparing
HASH_SEGMENT = re.compile(r'(?<=-)[0-9a-f]{7,}(?=-|$)')

MANIFEST_TYPES: tuple[str, ...] = (
    'application/vnd.oci.image.index.v1+json',
    'application/vnd.docker.distribution.manifest.list.v2+json',
    'application/vnd.oci.image.manifest.v1+json',
    'application/vnd.docker.distribution.manifest.v2+json',
)
MANIFEST_ACCEPT: str = ', '.join(MANIFEST_TYPES)


class RegistryError(Exception):
    """
    A registry could not be queried (network failure, auth refusal, or an unexpected reply)
    """
    pass


class TagListTruncated(RegistryError):
    """
    A repository holds more tags than one listing reads (see :attr:`RegistryClient.MAX_PAGES`)
    """
    pass


@dataclass(frozen=True)
class ImageRef:
    """
    A parsed container image reference

    :param raw: the reference as written in the compose file or Dockerfile
    :param registry: registry API host (Docker Hub and lscr.io aliases already resolved)
    :param repository: repository path within the registry (``library/`` added for Docker Hub official images)
    :param tag: the tag, or None when the reference has none (which means ``latest``)
    :param digest: the ``sha256:...`` digest the reference is pinned to, or None
    """
    raw:        str
    registry:   str
    repository: str
    tag:        str | None
    digest:     str | None

    @property
    def pinned(self) -> bool:
        """
        Whether the reference carries a digest, so a re-push of its tag cannot change what runs
        """
        return self.digest is not None

    @property
    def floating(self) -> bool:
        """
        Whether the tag names a moving target (no tag, ``latest``, ``stable``, ...)
        """
        return (self.tag is None) or (self.tag in FLOATING_TAGS)


def parse_image(raw: str) -> ImageRef:
    """
    Parse an image reference with Docker's own defaulting rules

    :param raw: reference such as ``caddy:2-alpine``, ``lscr.io/linuxserver/x:1.0@sha256:...``
    :return: the parsed reference
    """
    name, _, digest = raw.partition('@')
    first, _, rest  = name.partition('/')
    if rest and (('.' in first) or (':' in first) or (first == 'localhost')):
        registry, path = first, rest
    else:
        registry, path = DOCKER_HUB_REGISTRY, name

    # A colon after the last slash is a tag separator; before it, a registry port
    last = path.rsplit('/', 1)[-1]
    tag: str | None = None
    if ':' in last:
        path, _, tag = path.rpartition(':')

    registry = REGISTRY_ALIASES.get(registry, registry)
    if (registry == DOCKER_HUB_REGISTRY) and ('/' not in path):
        path = f'library/{path}'

    return ImageRef(raw=raw, registry=registry, repository=path, tag=tag, digest=digest or None)


# ==================================================================================================
# Tag comparison
# ==================================================================================================


def tag_shape(tag: str) -> str:
    """
    Reduce a tag to its skeleton so that only tags from the same release line compare

    ``v3.4.3`` and ``v4.0.0`` share a shape; ``v4.0.0-rc.1`` and ``4.0.0`` do not.

    :param tag: image tag
    :return: the tag with digit runs replaced by ``#`` and a git-hash segment by ``H``
    """
    return re.sub(r'\d+', '#', HASH_SEGMENT.sub('H', tag))


def tag_key(tag: str) -> tuple[int, ...]:
    """
    Extract the numbers of a tag, in order, as a sort key

    :param tag: image tag
    :return: the digit runs of the tag, excluding a git-hash segment
    """
    return tuple(int(n) for n in re.findall(r'\d+', HASH_SEGMENT.sub('H', tag)))


def newest_tag(current: str, tags: list[str]) -> str | None:
    """
    Find the highest tag of the same shape as the current one

    :param current: the tag in use
    :param tags: every tag the registry lists
    :return: the newest same-shaped tag when it is higher than the current one, otherwise None
    """
    shape = tag_shape(current)
    peers = [tag for tag in tags if tag_shape(tag) == shape]
    if not peers:
        return None

    best = max(peers, key=tag_key)
    return best if tag_key(best) > tag_key(current) else None


# ==================================================================================================
# Registry client
# ==================================================================================================


class RegistryClient:
    """
    Minimal anonymous reader of the registry v2 API: tag lists and tag digests

    Follows the standard bearer-token challenge, which Docker Hub, ghcr.io and most registries use for public pulls.
    """
    MAX_PAGES: ClassVar[int] = 25
    PAGE_SIZE: ClassVar[int] = 1000

    def __init__(self, timeout: float = 20.0) -> None:
        self.timeout = timeout
        self._tokens: dict[tuple[str, str], str] = {}

    def list_tags(self, ref: ImageRef, *, after: str = '') -> list[str]:
        """
        List the tags of the image's repository, which registries return in lexical order

        :param ref: the image whose repository to list
        :param after: an existing tag to continue after: the registry returns the tags that follow it in its own order
                      (push order on ghcr.io, lexical on Docker Hub), which is how a repository with tens of
                      thousands of per-commit tags (Immich's) is read past its newest release
        :raises TagListTruncated: when the repository has more tags than MAX_PAGES pages hold
        :raises RegistryError: when the registry cannot be read
        :return: tag names
        """
        url = f'https://{ref.registry}/v2/{ref.repository}/tags/list?n={self.PAGE_SIZE}'
        if after:
            url += f'&last={urllib.parse.quote(after)}'

        tags: list[str] = []
        for _ in range(self.MAX_PAGES):
            headers, body = self._get(ref, url)
            tags.extend(json.loads(body).get('tags') or [])

            match = re.search(r'<([^>]+)>\s*;\s*rel="next"', headers.get('link', ''))
            if not match:
                return tags
            url = urllib.parse.urljoin(url, match.group(1))

        raise TagListTruncated(f'{ref.registry}: {ref.repository} has more than {len(tags)} tags')

    def digest(self, ref: ImageRef, tag: str) -> str:
        """
        Resolve a tag to the digest the registry serves for it now

        :param ref: the image whose repository to read
        :param tag: the tag to resolve
        :raises RegistryError: when the registry cannot be read or sends no digest
        :return: the ``sha256:...`` digest of the tag's manifest (the index digest for multi-arch images)
        """
        headers, _ = self._get(ref, f'https://{ref.registry}/v2/{ref.repository}/manifests/{tag}', method='HEAD')
        digest     = headers.get('docker-content-digest')
        if not digest:
            raise RegistryError(f'{ref.registry} sent no digest for {ref.repository}:{tag}')
        return digest

    def _get(self, ref: ImageRef, url: str, *, method: str = 'GET') -> tuple[dict[str, str], bytes]:
        """
        Fetch a URL, answering one bearer-token challenge

        :param ref: the image the request is for (its repository scopes the token)
        :param url: absolute URL
        :param method: HTTP method
        :raises RegistryError: on any failure
        :return: the response headers and body
        """
        key = (ref.registry, ref.repository)
        for attempt in range(2):
            headers = {'Accept': MANIFEST_ACCEPT}
            if key in self._tokens:
                headers['Authorization'] = f'Bearer {self._tokens[key]}'

            try:
                return self._request(url, headers, method)
            except urllib.error.HTTPError as e:
                challenge = e.headers.get('WWW-Authenticate', '')
                if (e.code != 401) or (attempt == 1) or not challenge.lower().startswith('bearer'):
                    raise RegistryError(f'{ref.registry}: HTTP {e.code} for {url}') from e
                self._tokens[key] = self._fetch_token(challenge, ref)
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
                raise RegistryError(f'{ref.registry}: {e}') from e

        raise RegistryError(f'{ref.registry}: authentication failed for {ref.repository}')

    def _fetch_token(self, challenge: str, ref: ImageRef) -> str:
        """
        Answer a ``WWW-Authenticate: Bearer`` challenge for an anonymous pull token

        :param challenge: the header value
        :param ref: the image the token is for
        :raises RegistryError: when the token endpoint refuses
        :return: the bearer token
        """
        params = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
        realm  = params.pop('realm', '')
        if not realm.startswith('https://'):
            raise RegistryError(f'{ref.registry}: unusable auth challenge')

        params.setdefault('scope', f'repository:{ref.repository}:pull')
        try:
            _, body = self._request(f'{realm}?{urllib.parse.urlencode(params)}', {}, 'GET')
            payload = json.loads(body)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            raise RegistryError(f'{ref.registry}: token request failed: {e}') from e

        token = payload.get('token') or payload.get('access_token')
        if not token:
            raise RegistryError(f'{ref.registry}: token response held no token')
        return str(token)

    def _request(self, url: str, headers: dict[str, str], method: str) -> tuple[dict[str, str], bytes]:
        """
        Perform one HTTP request (the seam tests replace)

        :param url: absolute https URL
        :param headers: request headers
        :param method: HTTP method
        :return: the response headers and body
        """
        if not url.startswith('https://'):
            raise urllib.error.URLError(f'refusing non-https URL: {url}')

        request = urllib.request.Request(url, headers=headers, method=method)    # noqa: S310  (scheme checked above)
        with urllib.request.urlopen(request, timeout=self.timeout) as response:  # noqa: S310
            # Registries differ in header casing (HTTP/2 lowercases), so every key is lowercased here
            return {key.lower(): value for key, value in response.headers.items()}, response.read()


# ==================================================================================================
# Pinned-image inventory
# ==================================================================================================


@dataclass(frozen=True)
class ImageUse:
    """
    One image reference found under services/

    :param service: the service directory name
    :param source: where it was found: ``compose.yml`` or ``Dockerfile`` (a base image of a locally built service)
    :param ref: the parsed reference
    """
    service: str
    source:  str
    ref:     ImageRef


def _dockerfile_bases(dockerfile: Path) -> list[str]:
    """
    List the external base images of a Dockerfile

    :param dockerfile: path to the Dockerfile
    :return: image references from its FROM lines, minus ``scratch`` and earlier build stages
    """
    stages: set[str]  = set()
    bases:  list[str] = []

    for line in dockerfile.read_text(encoding='utf-8').splitlines():
        match = DOCKERFILE_FROM.match(line)
        if not match:
            continue

        image = match.group('image')
        if (image.lower() != 'scratch') and (image not in stages) and ('$' not in image):
            bases.append(image)
        if match.group('alias'):
            stages.add(match.group('alias'))

    return bases


def _build_dockerfile(services_dir: Path, build: str | dict[str, str]) -> Path | None:
    """
    Locate the Dockerfile a compose ``build:`` entry points at

    :param services_dir: the services/ directory (deploy.sh resolves build contexts relative to the synced tree)
    :param build: the ``build:`` value, either a context path or a mapping with ``context`` and ``dockerfile``
    :return: the Dockerfile, or None when it does not exist
    """
    if isinstance(build, dict):
        context, name = build.get('context', '.'), build.get('dockerfile', 'Dockerfile')
    else:
        context, name = build, 'Dockerfile'

    dockerfile = services_dir / context / name
    return dockerfile if dockerfile.is_file() else None


def collect_images(services_dir: Path) -> list[ImageUse]:
    """
    Collect every registry image the deployed services use

    Registry images come from ``image:`` in each ``services/*/compose.yml``. A service that is built locally
    (``build:``) contributes the base images of its Dockerfile instead. Disabled services (``compose.yml.disabled``)
    and references with ``${VAR}`` interpolation are skipped.

    :param services_dir: the services/ directory
    :raises ImportError: when PyYAML is missing (imported here, not at module level, because run.py must start before
                         its dependencies are installed)
    :return: one entry per distinct image per service, ordered by service name
    """
    import yaml

    uses: list[ImageUse] = []
    for compose in sorted(services_dir.glob('*/compose.yml')):
        service  = compose.parent.name
        document = yaml.safe_load(compose.read_text(encoding='utf-8')) or {}

        seen: set[str] = set()
        for spec in (document.get('services') or {}).values():
            if build := spec.get('build'):
                dockerfile = _build_dockerfile(services_dir, build)
                candidates = [(base, 'Dockerfile') for base in _dockerfile_bases(dockerfile)] if dockerfile else []
            elif isinstance(spec.get('image'), str):
                candidates = [(spec['image'], 'compose.yml')]
            else:
                candidates = []

            for raw, source in candidates:
                if ('$' in raw) or (raw in seen):
                    continue
                seen.add(raw)
                uses.append(ImageUse(service=service, source=source, ref=parse_image(raw)))

    return uses


# ==================================================================================================
# Assessment
# ==================================================================================================


@dataclass(frozen=True)
class ImageStatus:
    """
    What the registry says about one image in use

    :param use: the image and where it is used
    :param newest: a higher tag of the same release line, or None
    :param rebuilt: True when the pinned digest no longer matches what the pinned tag serves
    :param error: why the registry could not be read, or None
    """
    use:     ImageUse
    newest:  str | None = None
    rebuilt: bool       = False
    error:   str | None = None

    @property
    def major_jump(self) -> bool:
        """
        Whether the newest tag's leading number differs from the current one
        """
        tag = self.use.ref.tag
        return bool(self.newest and tag and (tag_key(self.newest)[:1] != tag_key(tag)[:1]))


def assess_image(use: ImageUse, client: RegistryClient) -> ImageStatus:
    """
    Compare one image with its registry

    A floating or missing tag cannot be compared by version; it is reported through ``ImageRef.floating`` and, when
    digest-pinned, through ``rebuilt``.

    :param use: the image to check
    :param client: registry reader
    :return: the findings (a registry failure lands in ``error``, never raises)
    """
    ref = use.ref
    try:
        newest = None
        if ref.tag and not ref.floating:
            try:
                tags = client.list_tags(ref)
            except TagListTruncated:
                tags = client.list_tags(ref, after=ref.tag)
            newest = newest_tag(ref.tag, tags)

        rebuilt = bool(ref.digest) and (client.digest(ref, ref.tag or 'latest') != ref.digest)
    except RegistryError as e:
        return ImageStatus(use=use, error=str(e))
    else:
        return ImageStatus(use=use, newest=newest, rebuilt=rebuilt)
