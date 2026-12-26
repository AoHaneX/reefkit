"""Minimal HTTPS transport (standard library) restricted to GitHub hosts.

Everything network-related goes through :class:`Transport`, so tests replace it with a fake and never
touch the network.
"""

from __future__ import annotations

import urllib.error
import urllib.request
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import urlsplit

from reefkit_launcher import __version__

USER_AGENT = f"ReefKit-Launcher/{__version__} (+https://github.com/AoHaneX)"
DEFAULT_TIMEOUT = 20.0
MAX_PARALLEL_REQUESTS = 4  # a check asks GitHub for at most this many things at once
# api.github.com for metadata, github.com for release downloads, then GitHub's asset CDN after redirects.
ALLOWED_HOSTS = frozenset(
    {
        "api.github.com",
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "raw.githubusercontent.com",
    }
)


class NetworkError(Exception):
    """The request could not complete (DNS, TLS, timeout, connection reset...)."""


class ForbiddenHost(NetworkError):
    """A URL or a redirect left the allowed HTTPS hosts."""


def check_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or (parts.hostname or "").lower() not in ALLOWED_HOSTS:
        raise ForbiddenHost(f"adresse non autorisée : {parts.scheme}://{parts.hostname}")


@dataclass
class Response:
    status: int
    headers: Mapping[str, str]
    _stream: object = field(default=None, repr=False)
    _body: bytes | None = field(default=None, repr=False)

    def header(self, name: str) -> str | None:
        lowered = name.lower()
        return next((value for key, value in self.headers.items() if key.lower() == lowered), None)

    def read(self, limit: int | None = None) -> bytes:
        """The whole body, or at most ``limit + 1`` bytes so callers can detect an oversized answer cheaply."""
        if self._body is None:
            if self._stream is None:
                self._body = b""
            elif limit is None:
                self._body = self._stream.read()  # type: ignore[attr-defined]
            else:
                self._body = self._stream.read(limit + 1)  # type: ignore[attr-defined]
        return self._body if limit is None else self._body[: limit + 1]

    def iter_chunks(self, size: int = 256 * 1024) -> Iterator[bytes]:
        if self._stream is None:
            body = self._body or b""
            for start in range(0, len(body), size):
                yield body[start : start + size]
            return
        while True:
            chunk = self._stream.read(size)  # type: ignore[attr-defined]
            if not chunk:
                return
            yield chunk

    def close(self) -> None:
        close = getattr(self._stream, "close", None)
        if close:
            close()


class Transport(Protocol):
    def get(self, url: str, headers: Mapping[str, str] | None = None, timeout: float = DEFAULT_TIMEOUT) -> Response:
        """Return the response whatever its status; raise :class:`NetworkError` only when none arrived."""
        ...


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class UrllibTransport:
    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(_SafeRedirect())

    def get(self, url: str, headers: Mapping[str, str] | None = None, timeout: float = DEFAULT_TIMEOUT) -> Response:
        check_url(url)
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})  # noqa: S310 - check_url() allows https GitHub hosts only
        try:
            stream = self._opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            return Response(error.code, dict(error.headers or {}), _body=_safe_read(error))
        except ForbiddenHost:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise NetworkError(str(getattr(error, "reason", error))) from error
        check_url(stream.geturl())
        return Response(stream.status, dict(stream.headers), _stream=stream)


def _safe_read(error: urllib.error.HTTPError) -> bytes:
    try:
        return error.read()
    except OSError:
        return b""
