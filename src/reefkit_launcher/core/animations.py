"""Remote mascot animations: what a click on a mascot *variant* does, and the files it plays (no Qt).

The behaviours themselves are code in ``ui/mascot_effects.py``; this module only describes *which* of them a variant
uses and with what pictures, sounds and lengths. The description is a signed manifest, ``animations.json``, published
next to the official catalogue (see ``remote_catalog`` and ``docs/CATALOGUE.md``). Like ``secrets.json``, a launcher
that does not know it never opens it, and the catalogue itself is untouched.

A manifest never carries code. Every behaviour names one *effect* of ``EFFECTS``; every file is a plain name checked
against its declared SHA-256 and size, and against its own format (``check_media``), before it is ever played::

    {
      "animationsVersion": 1, "updated": "2026-12-27", "revision": 3,
      "files": {"sardiping-show.webp": {"sha256": "…", "size": 123456}},
      "interactions": {
        "sardiping/default": {"effect": "movie", "stage": 3, "movies": [{"file": "sardiping-show.webp", "ms": 5200}]}
      }
    }

``effect`` and what it needs: ``movie`` (``movies``: animated WebP or GIF, one is played per click, ``mode`` says at
random or in order), ``punch`` and ``notes`` (``pictures``: PNG or WebP flying across the window), ``spin`` and
``swim`` (nothing: they move the variant's own picture). Any effect may add a ``sound`` (WAV). A variant never plays
another variant's files: what is not declared here for it stays what the launcher itself ships for that same variant.
"""

from __future__ import annotations

import hashlib
import io
import logging
import re
import struct
import wave
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

from reefkit_launcher.core import versions

log = logging.getLogger(__name__)

SUPPORTED_VERSION = 1
EFFECTS = ("spin", "movie", "notes", "punch", "swim")  # what ``MascotLabel`` knows how to do (a test checks)
MODES = ("random", "sequence")
MIN_MS, MAX_MS = 100, 30_000  # how long one animation is shown
MAX_STAGE = 6.0  # a movie may be drawn up to this many times the mascot's own size
MAX_SIDE = 2048  # px, the side of a picture or of a movie's canvas
MAX_FILES, MAX_INTERACTIONS, MAX_CLIPS, MAX_PICTURES = 64, 100, 8, 12
# Where a file may be used: its extensions and its largest size in bytes.
ROLES = {
    "movie": ((".webp", ".gif"), 4 * 1024 * 1024),
    "picture": ((".png", ".webp"), 512 * 1024),
    "sound": ((".wav",), 1024 * 1024),
}

_NAME = re.compile(r"[a-z0-9]+(?:[-_][a-z0-9]+)*\.(?:webp|gif|png|wav)")  # matched with fullmatch
_VARIANT = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*/[a-z0-9]+(?:-[a-z0-9]+)*")  # <application>/<variant>
_SHA256 = re.compile(r"[0-9a-f]{64}")


class AnimationsError(ValueError):
    """A manifest that must not be used; the message lists every problem."""


@dataclass(frozen=True)
class FileSpec:
    sha256: str
    size: int


@dataclass(frozen=True)
class Clip:
    file: str
    ms: int  # how long it is shown, whatever the file's own length says


@dataclass(frozen=True)
class Behaviour:
    """What a click on ``variant`` does. File names are bare names in a manifest, absolute paths once ``usable``."""

    variant: str
    effect: str
    clips: tuple[Clip, ...] = ()
    pictures: tuple[str, ...] = ()
    sound: str = ""
    mode: str = "random"
    stage: float = 1.0  # movie only: 1 plays on the mascot, more on a square this many times bigger around it

    @property
    def files(self) -> tuple[str, ...]:
        return (*(clip.file for clip in self.clips), *self.pictures, *([self.sound] if self.sound else []))


@dataclass(frozen=True)
class AnimationBook:
    interactions: dict[str, Behaviour] = field(default_factory=dict)
    files: dict[str, FileSpec] = field(default_factory=dict)
    updated: str = ""
    revision: int = 0
    minimum_launcher: str = ""
    source: str = "remote"

    @property
    def order(self) -> tuple[str, int]:
        return self.updated, self.revision

    def needed(self) -> dict[str, FileSpec]:
        """The files some behaviour plays (a declared file nobody uses is never downloaded)."""
        names = {name for behaviour in self.interactions.values() for name in behaviour.files}
        return {name: spec for name, spec in self.files.items() if name in names}


# --- media -------------------------------------------------------------------------------------------------


def _png_size(data: bytes) -> tuple[int, int] | None:
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR" or len(data) < 24:
        return None
    return struct.unpack(">II", data[16:24])


def _gif_size(data: bytes) -> tuple[int, int] | None:
    return struct.unpack("<HH", data[6:10]) if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10 else None


def _webp_size(data: bytes) -> tuple[int, int] | None:
    """Canvas size of a WebP (animated ones are always ``VP8X``); ``None`` when the header is not a WebP's."""
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP" or len(data) < 30:
        return None
    kind = data[12:16]
    if kind == b"VP8X":
        return 1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little")
    if kind == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
        width, height = struct.unpack("<HH", data[26:30])
        return width & 0x3FFF, height & 0x3FFF
    if kind == b"VP8L" and data[20] == 0x2F:
        bits = int.from_bytes(data[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    return None


def check_media(name: str, data: bytes) -> str | None:
    """Why ``data`` is not an acceptable ``name`` (decided by its extension), or ``None``: header and dimensions for
    pictures and movies, PCM format for sounds (``winsound`` plays nothing else). Sizes are the caller's business."""
    extension = Path(name).suffix.lower()
    if extension == ".wav":
        try:
            with wave.open(io.BytesIO(data)) as sound:
                if sound.getcomptype() != "NONE" or sound.getnframes() <= 0:
                    return "son WAV illisible (PCM sans compression attendu)"
                if sound.getnframes() * sound.getsampwidth() * sound.getnchannels() > len(data):
                    return "son WAV tronqué ou à taille annoncée fausse"
        except (wave.Error, EOFError):
            return "ce n'est pas un WAV PCM"
        return None
    measure = {".png": _png_size, ".gif": _gif_size, ".webp": _webp_size}.get(extension)
    if measure is None:
        return "format non pris en charge"
    size = measure(data)
    if size is None:
        return f"ce n'est pas un {extension[1:].upper()}"
    if not all(0 < side <= MAX_SIDE for side in size):
        return "dimensions de l'image refusées"
    return None


# --- parsing -----------------------------------------------------------------------------------------------


def _parse_files(raw: Any, problems: list[str]) -> dict[str, FileSpec]:
    if not isinstance(raw, dict) or len(raw) > MAX_FILES:
        problems.append(f"files : objet de {MAX_FILES} fichiers au plus")
        return {}
    largest = max(limit for _, limit in ROLES.values())
    files = {}
    for name, spec in raw.items():
        spec = spec if isinstance(spec, dict) else {}
        sha, size = spec.get("sha256"), spec.get("size")
        if not _NAME.fullmatch(name) or len(name) > 64 or not (isinstance(sha, str) and _SHA256.fullmatch(sha)):
            problems.append(f"files[{name}] : nom en minuscules (.webp, .gif, .png, .wav) et sha256 hexadécimal")
        elif type(size) is not int or not 0 < size <= largest:
            problems.append(f"files[{name}].size : entre 1 et {largest} octets")
        else:
            files[name] = FileSpec(sha, size)
    return files


def _file(name: Any, role: str, where: str, files: dict[str, FileSpec], problems: list[str]) -> str:
    """``name`` if it is a declared file fit for ``role``, else a problem is recorded."""
    extensions, limit = ROLES[role]
    spec = files.get(name) if isinstance(name, str) else None
    if spec is None or not name.endswith(extensions):
        problems.append(f"{where} : fichier déclaré dans « files » ({' ou '.join(extensions)}) attendu")
    elif spec.size > limit:
        problems.append(f"{where} : {name} dépasse {limit} octets pour cet usage")
    else:
        return name
    return ""


def _parse_behaviour(variant: str, raw: Any, files: dict[str, FileSpec], problems: list[str]) -> Behaviour | None:
    where = f"interactions[{variant}]"
    if not _VARIANT.fullmatch(variant) or not isinstance(raw, dict):
        problems.append(f"{where} : <application>/<variante> et objet attendus")
        return None
    effect = raw.get("effect")
    if isinstance(effect, str) and effect not in EFFECTS:  # a behaviour of a newer ReefKit: ignored, not fatal
        log.info("animations.effect_ignored variant=%s effect=%s", variant, effect)
        return None
    count = len(problems)
    if effect not in EFFECTS:
        problems.append(f"{where}.effect : {', '.join(EFFECTS)}")
    mode = raw.get("mode", "random")
    if mode not in MODES:
        problems.append(f"{where}.mode : {', '.join(MODES)}")
    stage = raw.get("stage", 1)
    if isinstance(stage, bool) or not isinstance(stage, int | float) or not 1 <= stage <= MAX_STAGE:
        problems.append(f"{where}.stage : nombre de 1 à {MAX_STAGE:g}")
    movies, pictures = raw.get("movies", []), raw.get("pictures", [])
    uses = {"movie": "movies", "punch": "pictures", "notes": "pictures"}.get(effect) if effect in EFFECTS else None
    for key, items, limit in (("movies", movies, MAX_CLIPS), ("pictures", pictures, MAX_PICTURES)):
        if not isinstance(items, list) or len(items) > limit or bool(items) != (uses == key):
            problems.append(f"{where}.{key} : " + (f"1 à {limit} éléments" if uses == key else "pas pour cet effet"))
    sound = raw.get("sound", "")
    clips, names = [], []
    if isinstance(movies, list):
        for item in movies:
            item = item if isinstance(item, dict) else {}
            ms = item.get("ms")
            if type(ms) is not int or not MIN_MS <= ms <= MAX_MS:
                problems.append(f"{where}.movies.ms : entier de {MIN_MS} à {MAX_MS}")
            else:
                clips.append(Clip(_file(item.get("file"), "movie", f"{where}.movies.file", files, problems), ms))
    if isinstance(pictures, list):
        names = [_file(name, "picture", f"{where}.pictures", files, problems) for name in pictures]
    if sound:
        sound = _file(sound, "sound", f"{where}.sound", files, problems)
    if len(problems) != count:
        return None
    return Behaviour(variant, effect, tuple(clips), tuple(names), sound, mode, float(stage))


def parse_animations(data: Any, source: str = "remote") -> AnimationBook:
    """Validate a decoded manifest. Raises :class:`AnimationsError` listing every problem."""
    if not isinstance(data, dict):
        raise AnimationsError("animations : objet JSON attendu")
    problems: list[str] = []
    if data.get("animationsVersion") != SUPPORTED_VERSION:
        problems.append(f"animationsVersion {data.get('animationsVersion')!r} non pris en charge")
    updated = str(data.get("updated", ""))
    try:
        valid = bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", updated)) and bool(date.fromisoformat(updated))
    except ValueError:  # an impossible date such as 2026-02-30
        valid = False
    if not valid:
        problems.append("updated : date AAAA-MM-JJ")
    revision = data.get("revision", 0)
    if type(revision) is not int or revision < 0:
        problems.append("revision : entier positif ou nul")
        revision = 0
    minimum = data.get("minLauncherVersion", "")
    if minimum and not (isinstance(minimum, str) and versions.is_strict(minimum)):
        problems.append("minLauncherVersion : MAJOR.MINOR.PATCH")
        minimum = ""
    files = _parse_files(data.get("files", {}), problems)
    raw = data.get("interactions", {})
    if not isinstance(raw, dict) or len(raw) > MAX_INTERACTIONS:
        problems.append(f"interactions : objet de {MAX_INTERACTIONS} variantes au plus")
        raw = {}
    parsed = (_parse_behaviour(variant, item, files, problems) for variant, item in raw.items())
    interactions = {behaviour.variant: behaviour for behaviour in parsed if behaviour is not None}
    if problems:
        raise AnimationsError("\n".join(problems))
    return AnimationBook(interactions, files, updated, revision, minimum, source)


# --- what can be played now --------------------------------------------------------------------------------


def _intact(path: Path, spec: FileSpec) -> bool:
    try:
        data = path.read_bytes()
    except OSError:
        return False
    return len(data) == spec.size and hashlib.sha256(data).hexdigest() == spec.sha256


def usable(book: AnimationBook, directory: Path) -> dict[str, Behaviour]:
    """The behaviours whose every file is in ``directory``, intact (size and SHA-256), with absolute file names.

    One missing or altered file makes its whole behaviour unusable (the variant then keeps what the launcher ships
    for it, or stays a plain picture): it never plays half an animation, nor another variant's."""
    intact: dict[str, bool] = {}  # a file shared by several behaviours is read once

    def good(name: str) -> bool:
        if name not in intact:
            intact[name] = _intact(directory / name, book.files[name])
        return intact[name]

    def at(name: str) -> str:
        return str(directory / name)

    return {
        variant: replace(
            behaviour,
            clips=tuple(Clip(at(clip.file), clip.ms) for clip in behaviour.clips),
            pictures=tuple(at(name) for name in behaviour.pictures),
            sound=at(behaviour.sound) if behaviour.sound else "",
        )
        for variant, behaviour in book.interactions.items()
        if all(good(name) for name in behaviour.files)
    }
