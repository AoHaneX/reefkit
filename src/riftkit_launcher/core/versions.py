"""Version parsing and comparison (PEP 440 via ``packaging``, never string order)."""

from __future__ import annotations

import re

from packaging.version import InvalidVersion, Version

_STRICT = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def parse(text: str | None) -> Version | None:
    """Parse ``1.2.0``, ``v1.2.0`` or a Windows file version ``1.2.0.0``; ``None`` when unusable."""
    if not text:
        return None
    candidate = text.strip()
    if candidate[:1] in ("v", "V"):
        candidate = candidate[1:]
    try:
        return Version(candidate)
    except InvalidVersion:
        return None


def is_strict(text: str) -> bool:
    """``MAJOR.MINOR.PATCH`` as required by the release convention."""
    return bool(_STRICT.match(text))


def version_from_tag(tag: str) -> str | None:
    """``v1.2.0`` -> ``1.2.0``; tags outside the convention return ``None``."""
    if not tag.startswith("v"):
        return None
    candidate = tag[1:]
    return candidate if is_strict(candidate) else None


def normalize(text: str | None) -> str | None:
    """Canonical ``MAJOR.MINOR.PATCH`` text, dropping a trailing ``.0`` build number from file versions."""
    version = parse(text)
    if version is None:
        return None
    release = [*list(version.release), 0, 0, 0]
    if len(version.release) == 4 and version.release[3] == 0:
        release = list(version.release[:3])
    return ".".join(str(part) for part in release[:3]) if not version.pre and not version.dev else str(version)


def is_newer(candidate: str | None, current: str | None) -> bool:
    """True when ``candidate`` is strictly greater than ``current``. Unknown versions never compare newer."""
    new, old = parse(candidate), parse(current)
    if new is None or old is None:
        return False
    return new > old
