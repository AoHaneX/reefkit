"""Export and import of the launcher preferences: one readable, versioned JSON file.

The file carries only what is worth moving to another PC or restoring after a reset: general preferences,
favourites, the sidebar order and the chosen mascot variants. It never carries a secret, an unlock, a code, a
developer right, a local path, the window geometry, the catalogue address, a cache or anything about the
applications' own data. Reading a file is *strictly declarative*: it can change the values listed in
``BOOLEANS``/``LISTS``/``mascots`` and nothing else, it never installs, launches, unlocks or asks for a
permission, and an unknown key is ignored.

Format (``schema`` 1)::

    {
      "format": "reefkit-launcher-settings",
      "schema": 1,
      "launcher_version": "1.4.0",
      "exported_on": "2026-12-28",
      "settings": {"check_updates_automatically": true, ..., "favorites": ["manta"], "app_order": ["manta"]},
      "mascots": {"manta": "manta/default"}
    }

Qt-free. The controller supplies what the launcher knows (applications, available variants) through
:class:`Scope`, so a reference to something unavailable here is dropped instead of invented.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from reefkit_launcher.core.library import ordered_ids
from reefkit_launcher.core.mascots import official_id
from reefkit_launcher.core.storage import Settings, write_json_atomic

FORMAT = "reefkit-launcher-settings"
SCHEMA = 1
MAX_BYTES = 256 * 1024  # a real file is a few hundred bytes
MAX_ITEMS = 500
MAX_ID_LENGTH = 120

# Preferences carried by the file, with the wording of the import summary. A new preference joins the export by
# being listed here; anything not listed (see the module docstring) can never be read from a file.
BOOLEANS = {
    "check_updates_automatically": "Recherche automatique des mises à jour",
    "official_catalog": "Actualisation du catalogue officiel en ligne",
    "tool_suggestions": "Suggestion de ReefKit Tools après une installation",
    "start_minimized": "Démarrage réduit dans la zone de notification",
    "close_to_tray": "Fermeture de la fenêtre vers la zone de notification",
    "favorites_first": "Favoris en premier dans la bibliothèque",
    "mascot_animations": "Animations des mascottes",
    "sound_effects": "Effets sonores des mascottes",
    "usage_statistics": "Compteurs d'usage locaux",
}
INTEGERS = {"sound_volume": ("Volume des effets sonores", 0, 100)}  # name -> (label, minimum, maximum)
LISTS = ("favorites", "app_order")
BACKUP_FOLDER = "backups"  # under the launcher's home, next to settings.json
BACKUP_PATTERN = "settings-before-import-*.json"
KEEP_BACKUPS = 5


class PreferencesError(Exception):
    """The file cannot be used; the message is meant for the user (French, no technical detail)."""


@dataclass(frozen=True)
class Scope:
    """What the launcher offers to a file: the applications it may mention and the variants of each."""

    apps: Mapping[str, str]  # application id -> display name
    variants: Callable[[str], Mapping[str, str]]  # application id -> {variant id: name}, the official one first
    private: Collection[str] = ()  # applications that are never exported and never touched by an import
    default_order: list[str] = field(default_factory=list)  # alphabetical ids, for ``ordered_ids``


def build_export(settings: Settings, mascots: Mapping[str, str], scope: Scope, *, version: str, today: date) -> dict:
    """The document for ``settings``/``mascots``, limited to what ``scope`` allows to be written."""
    allowed = {app_id for app_id in scope.apps if app_id not in scope.private}
    values: dict[str, Any] = {name: getattr(settings, name) for name in (*BOOLEANS, *INTEGERS)}
    for name in LISTS:
        values[name] = [item for item in getattr(settings, name) if item in allowed]
    chosen: dict[str, str] = {}
    for app_id in sorted(allowed):
        choice = mascots.get(app_id)
        if choice is None or choice == official_id(app_id):
            chosen[app_id] = official_id(app_id)
        elif choice in scope.variants(app_id):
            chosen[app_id] = choice
        # else: a variant outside this scope (a code's reward): left out, so a restore never resets it
    return {
        "format": FORMAT,
        "schema": SCHEMA,
        "launcher_version": version,
        "exported_on": today.isoformat(),
        "settings": values,
        "mascots": chosen,
    }


def read_document(path: Path) -> dict:
    """The validated content of an export file; raises :class:`PreferencesError` if it is not usable."""
    try:
        size = path.stat().st_size
        if size > MAX_BYTES:
            raise PreferencesError("Ce fichier est trop volumineux pour être une sauvegarde de paramètres ReefKit.")
        text = path.read_bytes().decode("utf-8-sig")
        data = json.loads(text)
    except PreferencesError:
        raise
    except OSError as error:
        raise PreferencesError(f"Le fichier n'a pas pu être lu : {error.strerror or error}.") from error
    except (UnicodeDecodeError, ValueError, RecursionError) as error:
        raise PreferencesError("Ce fichier n'est pas un document JSON lisible.") from error
    return validate(data)


def validate(data: Any) -> dict:
    """``data`` if it is a well-formed document of a version this launcher understands, else an error.

    Every known value is type-checked; an unknown key is ignored (a later minor version may add some)."""
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise PreferencesError("Ce fichier n'est pas une sauvegarde de paramètres ReefKit.")
    schema = data.get("schema")
    if type(schema) is not int or schema < 1:
        raise PreferencesError("Le numéro de version du format est absent ou invalide.")
    if schema > SCHEMA:
        raise PreferencesError(
            "Cette sauvegarde a été créée par une version plus récente de ReefKit : mettez ReefKit à jour avant "
            "de l'importer."
        )
    settings = data.get("settings")
    if not isinstance(settings, dict):
        raise PreferencesError("La section « settings » est absente ou invalide.")
    for name in BOOLEANS:
        if name in settings and type(settings[name]) is not bool:
            raise PreferencesError(f"Valeur invalide pour « {name} » : un booléen est attendu.")
    for name, (_label, low, high) in INTEGERS.items():
        if name in settings and not (type(settings[name]) is int and low <= settings[name] <= high):
            raise PreferencesError(f"Valeur invalide pour « {name} » : un entier de {low} à {high} est attendu.")
    for name in LISTS:
        if name in settings and not _strings(settings[name]):
            raise PreferencesError(f"Valeur invalide pour « {name} » : une liste d'identifiants est attendue.")
    mascots = data.get("mascots", {})
    if not isinstance(mascots, dict) or len(mascots) > MAX_ITEMS:
        raise PreferencesError("La section « mascots » est invalide.")
    if not all(_text(key) and _text(value) for key, value in mascots.items()):
        raise PreferencesError("La section « mascots » est invalide.")
    return data


def _text(value: Any) -> bool:
    return isinstance(value, str) and 0 < len(value) <= MAX_ID_LENGTH


def _strings(value: Any) -> bool:
    return isinstance(value, list) and len(value) <= MAX_ITEMS and all(_text(item) for item in value)


@dataclass(frozen=True)
class ImportPlan:
    """What an import would change, computed without touching anything."""

    settings: Mapping[str, Any] = field(default_factory=dict)  # the new value of each setting that differs
    mascots: Mapping[str, str | None] = field(default_factory=dict)  # app id -> variant id, None: the official one
    changes: tuple[str, ...] = ()  # one line per change, for the confirmation
    ignored: tuple[str, ...] = ()  # what the file asked for and this launcher cannot do
    source_version: str = ""

    @property
    def empty(self) -> bool:
        return not self.settings and not self.mascots


def plan_import(document: dict, settings: Settings, mascots: Mapping[str, str], scope: Scope) -> ImportPlan:
    """Compare a validated ``document`` with the current state; nothing is modified.

    References to an application or a mascot variant that is not available here are dropped, and a setting the
    file leaves out keeps its value. Favourites and order are replaced (a restore), but the ones of
    ``scope.private`` applications stay as they are."""
    incoming = document["settings"]
    new_settings: dict[str, Any] = {}
    changes: list[str] = []
    ignored: list[str] = []

    def state(value: bool) -> str:
        return "activé" if value else "désactivé"

    for name, label in BOOLEANS.items():
        if name in incoming and incoming[name] != getattr(settings, name):
            new_settings[name] = incoming[name]
            changes.append(f"{label} : {state(getattr(settings, name))} → {state(incoming[name])}")
    for name, (label, _low, _high) in INTEGERS.items():
        if name in incoming and incoming[name] != getattr(settings, name):
            new_settings[name] = incoming[name]
            changes.append(f"{label} : {getattr(settings, name)} → {incoming[name]}")

    skipped = 0
    if "favorites" in incoming:
        wanted = [i for i in dict.fromkeys(incoming["favorites"]) if i in scope.apps and i not in scope.private]
        skipped += len(set(incoming["favorites"])) - len(wanted)
        merged = [*wanted, *[i for i in settings.favorites if i in scope.private and i not in wanted]]
        if set(merged) != set(settings.favorites):
            new_settings["favorites"] = merged
            added = [scope.apps[i] for i in merged if i not in settings.favorites]
            removed = [scope.apps.get(i, i) for i in settings.favorites if i not in merged]
            if added:
                changes.append("Favoris ajoutés : " + ", ".join(added))
            if removed:
                changes.append("Favoris retirés : " + ", ".join(removed))
    if "app_order" in incoming:
        order = ordered_ids(incoming["app_order"], scope.default_order)
        skipped += len({i for i in incoming["app_order"] if i not in scope.apps})
        if order != ordered_ids(settings.app_order, scope.default_order):
            new_settings["app_order"] = order
            changes.append("Ordre des applications : modifié")

    new_mascots: dict[str, str | None] = {}
    for app_id, variant_id in document.get("mascots", {}).items():
        available = scope.variants(app_id) if app_id in scope.apps and app_id not in scope.private else {}
        if variant_id not in available:
            skipped += 1
            continue
        official = variant_id == official_id(app_id)
        current = mascots.get(app_id)
        if (current is None and official) or current == variant_id:
            continue
        if current is not None and current not in available:  # a variant a code unlocked: a file never replaces it
            continue
        new_mascots[app_id] = None if official else variant_id
        before = available.get(current or official_id(app_id), "Mascotte officielle")
        changes.append(f"Mascotte de {scope.apps[app_id]} : {before} → {available[variant_id]}")

    if skipped:
        ignored.append(f"{skipped} référence(s) à une application ou à une mascotte indisponible ici : ignorée(s).")
    return ImportPlan(
        new_settings, new_mascots, tuple(changes), tuple(ignored), str(document.get("launcher_version", ""))[:40]
    )


def write_backup(folder: Path, document: dict, now: datetime) -> Path:
    """Save ``document`` (the preferences about to be replaced, in the export format, so it can be imported
    back) and keep the last few such files only. Raises ``OSError`` if it cannot be written."""
    path = folder / BACKUP_PATTERN.replace("*", now.strftime("%Y%m%d-%H%M%S-%f"))
    write_json_atomic(path, document)
    for stale in sorted(folder.glob(BACKUP_PATTERN))[:-KEEP_BACKUPS]:
        with contextlib.suppress(OSError):
            stale.unlink()
    return path
