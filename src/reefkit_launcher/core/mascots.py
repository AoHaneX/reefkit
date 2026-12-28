"""Mascot variants of an application: the official one, plus what the secrets registry offers or the user unlocked.

Each application has its own variants and its own choice: picking one for Shrimp'It never touches another
application. A variant id is ``<app id>/<name>``; ``<app id>/default`` is always the official mascot.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

from reefkit_launcher.core.catalog import AppEntry
from reefkit_launcher.core.reef_secrets import SecretBook

OFFICIAL_NAME = "Mascotte officielle"
LAUNCHER_ID = (
    "reefkit"  # the launcher's own mascot (the logo of the sidebar) is owned by ReefKit, not by an application
)
LAUNCHER_ICON = "reefkit.png"  # its official picture, in assets/brand


def official_id(app_id: str) -> str:
    return f"{app_id}/default"


@dataclass(frozen=True)
class MascotVariant:
    id: str
    app_id: str
    name: str
    icon: str | None  # PNG file name (bundled assets/apps, or downloaded with the catalogue); None: monogram

    @property
    def official(self) -> bool:
        return self.id == official_id(self.app_id)


def launcher_entry() -> AppEntry:
    """ReefKit as the owner of a mascot: an id, a name and the official picture, never listed in the catalogue.

    Its variants are declared like any other (``mascot:reefkit/<name>`` in the secrets registry, free or behind a
    code) and its official mascot is named by ``officialNames.reefkit``."""
    return AppEntry(LAUNCHER_ID, "ReefKit", "Le lanceur ReefKit.", icon=LAUNCHER_ICON)


def official(app: AppEntry, book: SecretBook | None = None) -> MascotVariant:
    name = (book.official_names.get(app.id) if book else None) or OFFICIAL_NAME
    return MascotVariant(official_id(app.id), app.id, name, app.icon)


def variants(app: AppEntry, book: SecretBook, unlocked: Collection[str]) -> list[MascotVariant]:
    """The official mascot first, then the free and unlocked variants in the registry's order."""
    result = [official(app, book)]
    for reward in book.rewards.values():
        if reward.kind == "mascot" and reward.app == app.id and (reward.free or reward.id in unlocked):
            result.append(MascotVariant(reward.variant_id, app.id, reward.name, reward.icon))
    return result


def has_hidden(app: AppEntry, book: SecretBook, unlocked: Collection[str]) -> bool:
    """Some variant of this application is still waiting for a code (the gallery may hint at it, never name it)."""
    return any(
        reward.kind == "mascot" and reward.app == app.id and not reward.free and reward.id not in unlocked
        for reward in book.rewards.values()
    )


def selected(app: AppEntry, book: SecretBook, unlocked: Collection[str], choice: str | None) -> MascotVariant:
    """The chosen variant, or the official one when none was chosen or the choice is not available (any more).

    The stored choice is kept as it is: if the variant comes back, it is used again."""
    available = variants(app, book, unlocked)
    return next((variant for variant in available if variant.id == choice), available[0])
