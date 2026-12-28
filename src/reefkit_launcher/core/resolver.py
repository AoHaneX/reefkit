"""Which files of a release install an application (convention 1 first, then ``legacy`` rules)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from reefkit_launcher.core.catalog import AppEntry
from reefkit_launcher.core.github import AssetInfo, ReleaseInfo

_SHA256 = re.compile(r"\b[0-9a-fA-F]{64}\b")


@dataclass(frozen=True)
class ResolvedRelease:
    release: ReleaseInfo
    portable: AssetInfo | None
    installer: AssetInfo | None
    checksums: AssetInfo | None
    executable_relative_path: str
    integrity: str  # checksums-file | release-notes | none
    legacy: bool

    @property
    def version(self) -> str:
        return self.release.version

    def asset_for(self, kind: str) -> AssetInfo | None:
        return self.portable if kind == "portable" else self.installer


def resolve(app: AppEntry, release: ReleaseInfo) -> ResolvedRelease | None:
    """Mirror of ``validate_catalog.resolve_assets``; ``None`` when nothing installable matches.

    GitHub's automatic "Source code" archives are not release assets, so they can never be picked.
    """
    version, names = release.version, release.asset_names
    standard = app.assets.format(version)
    if standard.portable in names:
        return ResolvedRelease(
            release,
            release.asset(standard.portable),
            release.asset(standard.installer),
            release.asset(standard.checksums),
            app.executable_relative_path,
            "checksums-file",
            legacy=False,
        )
    for rule in app.legacy:
        if not rule.covers(version):
            continue
        legacy = rule.assets.format(version)
        if legacy.portable in names:
            return ResolvedRelease(
                release,
                release.asset(legacy.portable),
                release.asset(legacy.installer),
                release.asset(legacy.checksums),
                rule.executable_relative_path,
                rule.integrity,
                legacy=True,
            )
    return None


def has_trusted_hash(resolved: ResolvedRelease, asset: AssetInfo | None) -> bool:
    """A reference exists to verify ``asset`` with (GitHub digest, checksums file, release notes); no network.

    Installing, repairing or going back to a version all need one: without it ReefKit never downloads the file.
    """
    if asset is None:
        return False
    if asset.sha256:
        return True
    if resolved.integrity == "checksums-file":
        return resolved.checksums is not None
    noted = hashes_from_release_notes(resolved.release.body, asset.name)
    return resolved.integrity == "release-notes" and noted is not None


def parse_checksums_file(text: str) -> dict[str, str]:
    """``<sha256>  <name>`` lines (``*name`` for binary mode is accepted) -> {name: sha256}."""
    result = {}
    for line in text.splitlines():
        parts = line.strip().split(maxsplit=1)
        if len(parts) == 2 and _SHA256.fullmatch(parts[0]):
            result[parts[1].lstrip("*").strip()] = parts[0].lower()
    return result


def hashes_from_release_notes(body: str, file_name: str) -> str | None:
    """SHA-256 written next to ``file_name`` in the release text (pre-convention Shrimp'It releases).

    Only an unambiguous match is accepted: one hash on the line naming the file, or on the line right after.
    """
    lines = body.splitlines()
    for index, line in enumerate(lines):
        if file_name not in line:
            continue
        for candidate in (line, lines[index + 1] if index + 1 < len(lines) else ""):
            found = {match.lower() for match in _SHA256.findall(candidate)}
            if len(found) == 1:
                return found.pop()
    return None
