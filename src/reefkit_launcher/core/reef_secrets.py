"""Secrets du récif: codes that unlock rewards (hidden applications, mascot variants, later themes and backgrounds).

Everything is plain data (``assets/secrets.json`` shipped with ReefKit, optionally completed by a signed manifest of
the same shape published next to the official catalogue, see ``remote_catalog``). A reward never carries code: it
names something ReefKit already knows how to show. Codes are not protected (they are in a public repository, no
account, no server): hiding is only a way to let people discover things.

Reward ids are stable and independent of the codes that grant them: ``application:<app id>``,
``mascot:<app id>/<variant>``, ``theme:<name>``, ``background:<name>``, ``easter_egg:<name>``. Only applications and
mascots do something today; the other kinds are accepted, kept in the user's unlocked list and shown by name, so a
future theme only needs its own screen, not a new registry.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Collection
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from reefkit_launcher.core import versions
from reefkit_launcher.core.catalog import (
    AppEntry,
    Catalog,
    CatalogError,
    IconSpec,
    parse_applications,
    parse_icons,
)

log = logging.getLogger(__name__)

SUPPORTED_VERSION = 1
KINDS = ("application", "mascot", "theme", "background", "easter_egg")
MAX_CODE_LENGTH = 40
MAX_NAME_LENGTH = 60
MAX_DESCRIPTION_LENGTH = 200
MAX_ENTRIES = 200  # rewards, and codes, in one manifest

INVALID, NEW, KNOWN = "invalid", "new", "known"
RARITIES = ("common", "rare", "epic", "legendary", "unique")  # their names and colors are the interface's business

_SLUG = r"[a-z0-9]+(?:-[a-z0-9]+)*"
_REWARD_ID = re.compile(rf"([a-z][a-z_]*):({_SLUG})(?:/({_SLUG}))?")  # matched with fullmatch
_PNG = re.compile(r"[a-z0-9-]+\.png")  # matched with fullmatch
_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


class SecretsError(ValueError):
    """A secrets manifest that must not be used; the message lists every problem."""


@dataclass(frozen=True)
class Card:
    """What the card shown at unlock says about a mascot (the one of the portfolio's Shrimpy collection)."""

    title: str
    description: str
    rarity: str = "common"
    collection: str = "Originale"
    color: str = ""  # replaces the rarity's color (border, name) when set: ``#rrggbb``
    image: str = ""  # PNG of ``assets/cards``; without it the card shows the mascot's own picture


@dataclass(frozen=True)
class Reward:
    id: str
    kind: str
    name: str
    app: str = ""  # a hidden application: its own id; a mascot: the application it belongs to
    icon: str = ""  # PNG file shown with the reward (the mascot itself, for a mascot)
    free: bool = False  # a mascot offered to everybody, no code needed
    card: Card | None = None  # a mascot's card, shown when a code unlocks it

    @property
    def variant_id(self) -> str:
        """``shrimpit/missingno`` for ``mascot:shrimpit/missingno``."""
        return self.id.split(":", 1)[1]


@dataclass(frozen=True)
class SecretBook:
    """The registry in use: bundled, or bundled completed by the last valid signed manifest."""

    rewards: dict[str, Reward] = field(default_factory=dict)
    codes: dict[str, tuple[str, ...]] = field(default_factory=dict)  # normalised code -> reward ids
    applications: dict[str, AppEntry] = field(default_factory=dict)  # hidden applications, by id
    icons: dict[str, IconSpec] = field(default_factory=dict, compare=False)  # remote images: name -> hash and size
    official_names: dict[str, str] = field(default_factory=dict)  # app id -> name of its official mascot
    updated: str = ""
    revision: int = 0
    minimum_launcher: str = ""
    source: str = "bundled"

    @property
    def order(self) -> tuple[str, int]:
        return self.updated, self.revision

    def merged(self, newer: SecretBook) -> SecretBook:
        """This registry completed by ``newer`` (which wins on the same id or code): nothing is ever taken away."""
        return replace(
            self,
            rewards={**self.rewards, **newer.rewards},
            codes={**self.codes, **newer.codes},
            applications={**self.applications, **newer.applications},
            icons={**self.icons, **newer.icons},
            official_names={**self.official_names, **newer.official_names},
            updated=max(self.order, newer.order)[0],  # a manifest never makes the registry look older
            revision=max(self.order, newer.order)[1],
            minimum_launcher=newer.minimum_launcher,
            source=newer.source,
        )


def normalize_code(text: str) -> str:
    """What is compared: no case, no space around."""
    return text.strip().casefold()


def _parse_reward(item: Any, apps: dict[str, AppEntry], problems: list[str], ignored: set[str]) -> Reward | None:
    if not isinstance(item, dict) or not isinstance(item.get("id"), str):
        problems.append("rewards : objets avec un id attendus")
        return None
    reward_id = item["id"]
    where = f"rewards[{reward_id}]"
    match = _REWARD_ID.fullmatch(reward_id)
    if not match:
        problems.append(f"{where}.id : <type>:<nom> (<type>:<application>/<variante> pour une mascotte)")
        return None
    kind, first, second = match.groups()
    if kind not in KINDS:  # a kind of a newer ReefKit: this one ignores it instead of refusing everything
        log.info("secrets.reward_ignored id=%s", reward_id)
        ignored.add(reward_id)
        return None
    count = len(problems)
    name = item.get("name")
    icon = item.get("icon", "")
    if kind == "application":
        app = apps.get(first)
        if app is None or second:
            problems.append(f"{where} : application:<id> d'une application de « applications »")
            return None
        name = name or app.display_name
        icon = icon or app.icon or ""
    elif kind == "mascot":
        if not second or second == "default":
            problems.append(f"{where}.id : mascot:<application>/<variante> (« default » est la mascotte officielle)")
        if not (isinstance(icon, str) and _PNG.fullmatch(icon)):
            problems.append(f"{where}.icon : nom de fichier .png en minuscules")
    elif second:
        problems.append(f"{where}.id : pas de « / » pour ce type")
    if not (isinstance(name, str) and 0 < len(name) <= MAX_NAME_LENGTH):
        problems.append(f"{where}.name : texte de 1 à {MAX_NAME_LENGTH} caractères")
    if not isinstance(icon, str) or (icon and not _PNG.fullmatch(icon)):
        problems.append(f"{where}.icon : nom de fichier .png en minuscules")
    free = item.get("free", False)
    if not isinstance(free, bool) or (free and kind != "mascot"):
        problems.append(f"{where}.free : booléen, pour une mascotte seulement")
    card = _parse_card(item.get("card"), where, problems) if kind == "mascot" and "card" in item else None
    if len(problems) != count:
        return None
    return Reward(reward_id, kind, str(name), first, str(icon), free is True, card)


def _parse_card(raw: Any, where: str, problems: list[str]) -> Card | None:
    where += ".card"
    if not isinstance(raw, dict):
        problems.append(f"{where} : objet attendu")
        return None
    count = len(problems)
    texts = {}
    for key, limit in (("title", MAX_NAME_LENGTH), ("description", MAX_DESCRIPTION_LENGTH), ("collection", 40)):
        value = raw.get(key, "Originale" if key == "collection" else "")
        if not (isinstance(value, str) and 0 < len(value) <= limit):
            problems.append(f"{where}.{key} : texte de 1 à {limit} caractères")
        texts[key] = value
    rarity = raw.get("rarity", "common")
    if rarity not in RARITIES:
        problems.append(f"{where}.rarity : {', '.join(RARITIES)}")
    color = raw.get("color", "")
    if color and not (isinstance(color, str) and _COLOR.fullmatch(color)):
        problems.append(f"{where}.color : #rrggbb")
    image = raw.get("image", "")
    if image and not (isinstance(image, str) and _PNG.fullmatch(image)):
        problems.append(f"{where}.image : nom de fichier .png en minuscules")
    if len(problems) != count:
        return None
    return Card(texts["title"], texts["description"], rarity, texts["collection"], color, image)


def _parse_codes(raw: Any, rewards: dict[str, Reward], ignored: set[str], problems: list[str]) -> dict[str, tuple]:
    if not isinstance(raw, dict) or len(raw) > MAX_ENTRIES:
        problems.append(f"codes : objet de {MAX_ENTRIES} codes au plus")
        return {}
    codes: dict[str, tuple[str, ...]] = {}
    seen: set[str] = set()
    for text, ids in raw.items():
        code = normalize_code(text)
        where = f"codes[{text}]"
        if not code or len(code) > MAX_CODE_LENGTH:
            problems.append(f"{where} : de 1 à {MAX_CODE_LENGTH} caractères")
        elif code in seen:
            problems.append(f"{where} : déjà défini (les codes ne tiennent pas compte de la casse)")
        seen.add(code)
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
            problems.append(f"{where} : liste non vide d'identifiants de récompenses")
            continue
        known = [i for i in dict.fromkeys(ids) if i in rewards]
        problems += [f"{where} : récompense inconnue {i!r}" for i in ids if i not in rewards and i not in ignored]
        if known and code:
            codes[code] = tuple(known)
    return codes


def _is_date(text: str) -> bool:
    try:
        return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", text)) and date.fromisoformat(text) is not None
    except ValueError:
        return False


def parse_secrets(data: Any, source: str = "bundled", known: SecretBook | None = None) -> SecretBook:
    """Validate a decoded manifest. Raises :class:`SecretsError` listing every problem.

    ``known`` is the registry it will complete: its codes may point at rewards that registry already defines, so a
    manifest that only adds codes need not repeat them."""
    if not isinstance(data, dict):
        raise SecretsError("secrets : objet JSON attendu")
    problems: list[str] = []
    if data.get("secretsVersion") != SUPPORTED_VERSION:
        problems.append(f"secretsVersion {data.get('secretsVersion')!r} non pris en charge")
    updated = str(data.get("updated", ""))
    if not _is_date(updated):
        problems.append("updated : date AAAA-MM-JJ")
    revision = data.get("revision", 0)
    if type(revision) is not int or revision < 0:
        problems.append("revision : entier positif ou nul")
        revision = 0
    minimum = data.get("minLauncherVersion", "")
    if minimum and not (isinstance(minimum, str) and versions.is_strict(minimum)):
        problems.append("minLauncherVersion : MAJOR.MINOR.PATCH")
        minimum = ""
    for key in ("icons", "applications", "officialNames"):  # every picture is downloaded: the lists are bounded
        if isinstance(data.get(key), dict | list) and len(data[key]) > MAX_ENTRIES:
            problems.append(f"{key} : {MAX_ENTRIES} entrées au plus")
    icons = parse_icons(data.get("icons", {}), problems)
    try:
        apps = {app.id: app for app in parse_applications(data.get("applications", []))}
    except CatalogError as error:
        problems.append(str(error))
        apps = {}
    names = data.get("officialNames", {})
    if not isinstance(names, dict) or not all(
        isinstance(k, str) and isinstance(v, str) and 0 < len(v) <= MAX_NAME_LENGTH for k, v in names.items()
    ):
        problems.append("officialNames : objet {identifiant d'application: nom}")
        names = {}
    raw = data.get("rewards", [])
    if not isinstance(raw, list) or len(raw) > MAX_ENTRIES:
        problems.append(f"rewards : liste de {MAX_ENTRIES} récompenses au plus")
        raw = []
    rewards: dict[str, Reward] = {}
    ignored: set[str] = set()
    for item in raw:
        reward = _parse_reward(item, apps, problems, ignored)
        if reward is None:
            continue
        if reward.id in rewards:
            problems.append(f"rewards[{reward.id}] : défini deux fois")
        rewards[reward.id] = reward
    codes = _parse_codes(data.get("codes", {}), {**(known.rewards if known else {}), **rewards}, ignored, problems)
    if problems:
        raise SecretsError("\n".join(problems))
    return SecretBook(rewards, codes, apps, icons, dict(names), updated, revision, minimum, source)


@dataclass(frozen=True)
class Redemption:
    status: str  # INVALID: unknown code · NEW: something was unlocked · KNOWN: all of it already was
    rewards: tuple[Reward, ...] = ()  # everything the code grants
    new: tuple[Reward, ...] = ()  # what it just unlocked


def redeem(book: SecretBook, code: str, unlocked: Collection[str]) -> Redemption:
    """What ``code`` grants. Pure: the caller records ``new`` (an unknown or repeated code changes nothing)."""
    ids = book.codes.get(normalize_code(code))
    if not ids:
        return Redemption(INVALID)
    rewards = tuple(book.rewards[i] for i in ids)
    new = tuple(reward for reward in rewards if reward.id not in unlocked)
    return Redemption(NEW if new else KNOWN, rewards, new)


def with_unlocked(catalog: Catalog, book: SecretBook, unlocked: Collection[str]) -> Catalog:
    """``catalog`` plus the hidden applications the user unlocked.

    An application the catalogue already lists (a hidden one that went public) is left to the catalogue, and one
    that would share an executable name or an installer AppId with a listed one is refused: same invariants as
    ``parse_catalog``. It then goes through the normal rules of distribution, verification and installation.
    """
    listed = {app.id for app in catalog.applications}
    executables = {app.executable_name.lower() for app in catalog.applications if app.executable_name}
    guids = {app.installer.app_id for app in catalog.applications if app.installer}
    extra: list[AppEntry] = []
    for reward in book.rewards.values():
        app = book.applications.get(reward.app) if reward.kind == "application" and reward.id in unlocked else None
        if app is None or app.id in listed:
            continue
        exe, guid = app.executable_name.lower(), app.installer.app_id if app.installer else ""
        if (exe and exe in executables) or (guid and guid in guids):
            log.warning("secrets.application_refused id=%s (executable or AppId already used)", app.id)
            continue
        extra.append(app)
        listed.add(app.id)
        executables.add(exe)
        guids.add(guid)
    return replace(catalog, applications=(*catalog.applications, *extra)) if extra else catalog
