"""The blue dot: what is new in the catalogue since the user last looked at an application.

An application has news when it is new to this launcher, when it has a release newer than the one the user saw, or
when the catalogue carries an editorial note (``news``) the user has not seen. Opening its page marks it seen. The
dot is only a reminder to look: it never opens, installs or downloads anything, and it is independent of the
« update available » badge (an installed application can have both).

Only what is stored per application is a *token*, ``"<latest version>|<editorial note>"``. The first time the
launcher runs, every application already known is taken as seen, so nobody starts with a screen full of dots.
Qt-free, local, nothing is sent anywhere.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from reefkit_launcher.core import versions
from reefkit_launcher.core.catalog import AppEntry

NEW_APPLICATION = "Nouvelle application"


def token(latest_version: str | None, note: str) -> str:
    return f"{latest_version or ''}|{note}"


def unread(app: AppEntry, latest_version: str | None, seen: Mapping[str, str]) -> str:
    """Why ``app`` has news (a short sentence for the tooltip), or an empty string when it has none.

    A version learned for an application whose stored token had none (it was first seen offline) is not news."""
    stored = seen.get(app.id)
    if stored is None:
        return NEW_APPLICATION
    old_version, _, old_note = stored.partition("|")
    if app.news and app.news != old_note:
        return f"Nouveauté : {app.news}"
    if old_version and latest_version and versions.is_newer(latest_version, old_version):
        return f"Nouvelle version {latest_version}"
    return ""


def silent_updates(apps: Iterable[tuple[AppEntry, str | None]], seen: Mapping[str, str], ready: bool) -> dict[str, str]:
    """The tokens to store without telling the user.

    Before the first run was recorded (``ready`` false) that is every application; afterwards only a version learned
    for an application first seen without one."""
    found = {}
    for app, latest in apps:
        current = token(latest, app.news)
        stored = seen.get(app.id)
        if not ready:
            found[app.id] = current
        elif stored is not None and not stored.partition("|")[0] and latest:
            found[app.id] = token(latest, stored.partition("|")[2])
    return found
