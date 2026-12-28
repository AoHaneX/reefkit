"""The mascot of a details page reacts to a click, as on the portfolio and in the applications themselves.

What a click does belongs to one mascot *variant* (``INTERACTIONS``, keyed by ``<app id>/<variant>``), never to an
application: the official Shrimp'It plays one of its two animations at random, OctoTap throws a fist at the window
(with its punch), JellyTimer plays its clock (with its ticking), CoralPick changes colors, Manta Layers swims off
and comes back in the foreground, SquidLink crackles with electricity (no sound for these four). Narwhave sends
one to three music notes flying up at each click (they stack). The ReefKit logo in the sidebar spins. A variant
without an entry never inherits the official mascot's animation: it turns once on itself (``interaction_for``).
Purely decorative: nothing here can fail loudly (a missing sound device or image plugin just means no sound or
no animation).

To give a variant its own interaction, add its id to ``INTERACTIONS`` with a behaviour ``MascotLabel`` already
knows (``spin``, ``movie``, ``notes``, ``punch``, ``swim``), its animations and its sound. A catalogue never
supplies behaviour, only pictures and names: the signed ``animations.json`` (``core/animations``) may declare, for any
variant, one of those same behaviours with its own files, and then wins over ``INTERACTIONS`` for that variant, without
a new version of ReefKit. When its files are missing or invalid the variant keeps what ``INTERACTIONS`` says for it
(never another variant's), or stays a plain picture.
"""

# ruff: noqa: S311  (the randomness only picks where a fist lands, which animation or which notes play)
from __future__ import annotations

import contextlib
import functools
import math
import random
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QMouseEvent, QMovie, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from reefkit_launcher.core.animations import Behaviour
from reefkit_launcher.core.sounds import scaled_copy
from reefkit_launcher.paths import asset
from reefkit_launcher.ui.widgets import Label

SPIN_MS = 850  # one turn, as on the portfolio (a fast start that settles)
CLOCK_MS = 3700  # 37 frames of 100 ms: the animation plays once
COLORS_MS = 4200  # 42 frames of 100 ms (the author's GIF has 84); drawn on the still's canvas, same visible height
# Shrimp'It's animations: file and length in ms (the author's GIFs, on the still's canvas and height)
SHRIMP_MOVIES = (
    ("shrimpit-quality.webp", 6330),
    ("shrimpit-shrink.webp", 2290),
)
SPARKS_MS = 3160  # 38 frames of 80-90 ms, as in the author's GIF (same canvas and visible height as the still)
NOTE_SPEED = (170, 250)  # px per second, so a note leaves the window in about 1.5 to 3 s
NOTE_SIDE = (44, 64)  # px
BOB_MS, BOB_PX = 520, 6  # Narwhave hops twice, a little, as if it were singing
NOTE_FADE = 0.7  # share of the flight after which a note fades out
MAX_NOTES = 24  # clicking fast stacks notes, but not without limit
SWIM_MS = 6000  # swims off, comes back huge across the window, then home from below
PUNCH_MS = 1800  # the whole punch: flight, hold, fade
IMPACT, FADE = 0.12, 0.70  # shares of PUNCH_MS: the fist flies in fast, stays, then fades out
FILL = (1.5, 2.1)  # final size of a fist, in short sides of the window (its image has margins)
MAX_ANGLE = 35  # degrees of tilt either side
SWIM_AWAY, SWIM_GONE, SWIM_PASS, SWIM_WAIT = 0.16, 0.22, 0.70, 0.74  # shares of SWIM_MS
SWIM_SMOOTH_UP_TO = 300  # px: the pixel art is enlarged crisp beyond this, smooth up to it
MAX_FISTS = 12  # clicking fast stacks fists, but not without limit
START_SIDE = 28  # a fist leaves the mascot at about its size


@dataclass(frozen=True)
class Interaction:
    """What a click on one mascot variant does: a behaviour ReefKit knows, its animations and its sound."""

    effect: str  # spin | movie | notes | punch | swim
    movies: tuple[tuple[str, int], ...] = ()  # (file, milliseconds): "movie" plays one of them per click
    sound: str | None = None  # played with the effect (with a movie only if it did start)
    mode: str = "random"  # which movie a click plays: "random", or "sequence" (in order, round and round)
    pictures: tuple[str, ...] = ()  # punch, notes: what flies; none: the pictures shipped with ReefKit
    stage: float = 1.0  # movie: 1 plays on the mascot; more, on a square this many times bigger around it


# Mascot variant id -> interaction. A new behaviour is new code and new assets, so this is not catalogue data.
INTERACTIONS = {
    "reefkit/default": Interaction("spin"),  # the logo in the sidebar, not a catalogue application
    "shrimpit/default": Interaction("movie", SHRIMP_MOVIES),
    "narwhave/default": Interaction("notes"),
    "octotap/default": Interaction("punch", sound="punch.wav"),
    "jellytimer/default": Interaction("movie", (("clock.webp", CLOCK_MS),), "clock.wav"),
    "coralpick/default": Interaction("movie", (("coralpick-colors.webp", COLORS_MS),)),
    "manta-layers/default": Interaction("swim"),
    "squidlink/default": Interaction("movie", (("squidlink-electricity.webp", SPARKS_MS),)),
}
BASE_INTERACTION = Interaction("spin")  # what a variant does when nothing more specific is declared
TEST_SOUND = "punch.wav"  # what « Tester le volume » plays
OFF = "off"  # what ``MascotLabel.played`` says for a click while the animations are switched off
_remote: dict[str, Interaction] = {}  # what the signed animations manifest declared, files verified (absolute paths)


def set_remote_interactions(behaviours: Mapping[str, Behaviour]) -> None:
    """Use these (complete, verified) remote behaviours over ``INTERACTIONS``; an empty mapping goes back to it."""
    global _remote
    _remote = {
        variant: Interaction(
            b.effect, tuple((clip.file, clip.ms) for clip in b.clips), b.sound or None, b.mode, b.pictures, b.stage
        )
        for variant, b in behaviours.items()
    }


@dataclass(frozen=True)
class Playback:
    """The user's choices about effects (Settings, « Animations et sons »); one set for the whole launcher."""

    animations: bool = True  # a click plays the mascot's animation
    sounds: bool = True
    volume: int = 100  # percent of the Windows volume, which itself is never touched
    folder: Path | None = None  # where the quieter copies of the sounds are kept (the launcher's cache)

    @property
    def audible(self) -> bool:
        return self.sounds and self.volume > 0


class _Hub(QObject):
    changed = Signal()  # the playback choices changed: an effect or a sound in progress may have to stop
    clicked = Signal()  # a mascot that reacts was clicked (what the usage counters count)
    animated = Signal()  # ... and an animation really started


_playback = Playback()
hub = _Hub()


def playback() -> Playback:
    return _playback


def set_playback(animations: bool, sounds: bool, volume: int, folder: Path | None = None) -> None:
    """Apply the choices at once: what is playing and no longer allowed stops, nothing new starts."""
    global _playback
    _playback = Playback(animations, sounds, max(0, min(100, int(volume))), folder or _playback.folder)
    if not _playback.audible:
        stop_sound()
    hub.changed.emit()


def interaction_for(variant_id: str) -> Interaction | None:
    """The click behaviour of a mascot: the remote one, else its own entry, else a spin for any variant (an official
    mascot without an entry, like ReefKit Tools', stays a plain picture)."""
    own = _remote.get(variant_id) or INTERACTIONS.get(variant_id)
    return own or (None if variant_id.endswith("/default") else BASE_INTERACTION)


def mascot_file(name: str) -> str:
    """A file shipped with ReefKit by its name, or a verified downloaded one by its absolute path."""
    return name if Path(name).is_absolute() else str(asset("mascots", name))


def play_sound(name: str) -> None:
    """Fire and forget, at the chosen volume; a missing sound device must never break the window.

    Nothing is read or decoded while the sounds are off (or at 0 %)."""
    if sys.platform != "win32" or not _playback.audible:
        return  # shortcut: ReefKit is Windows-only, no sound elsewhere
    import winsound

    path = Path(mascot_file(name))
    if _playback.volume < 100:
        path = scaled_copy(path, _playback.volume, _playback.folder or path.parent / ".quiet")
        if path is None:
            return  # a sound that cannot be made quieter is not played louder than asked
    with contextlib.suppress(OSError, RuntimeError):  # SND_ASYNC cannot play from memory: it needs the file on disk
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)


def stop_sound() -> None:
    """Cut a sound still playing (same tolerance as ``play_sound``)."""
    if sys.platform != "win32":
        return
    import winsound

    with contextlib.suppress(OSError, RuntimeError):
        winsound.PlaySound(None, winsound.SND_PURGE)


def fist_frame(p: float) -> tuple[float, float]:
    """How far a fist has flown (0 at the mascot, 1 landed) and its opacity, at progress ``p`` in 0..1."""
    if p < IMPACT:
        return 1 - (1 - p / IMPACT) ** 3, 1.0  # fast start, hard stop: a blow, not a zoom
    return 1.0, 1.0 if p < FADE else max(0.0, 1.0 - (p - FADE) / (1 - FADE))


def _heading(dx: float, dy: float) -> float:
    """Rotation (degrees, clockwise) that points the top of the picture, where Manta's antennae are, along (dx, dy)."""
    return math.degrees(math.atan2(dy, dx)) + 90


def swim_pose(
    p: float, w: int, h: int, origin: QPointF, small: float, big: float, from_left: bool, away_left: bool
) -> tuple[float, float, float, float] | None:
    """Where the mascot is at progress ``p`` in 0..1 (None: out of sight): centre x, centre y, side, rotation (degrees).

    It leaves for a top corner and shrinks, comes in from a bottom corner at ``big`` and crosses the window
    like something in the foreground, then rises from below the window to its place and its normal size. Whenever
    it moves, its antennae (the top of the picture) lead the way."""
    if p < SWIM_AWAY:
        t = p / SWIM_AWAY
        goal = QPointF(-0.2 * w if away_left else 1.2 * w, -0.35 * h)
        pos = origin + (goal - origin) * t**3
        turn = min(1.0, t * 4)  # it turns toward where it goes, then goes
        return pos.x(), pos.y(), small * (1 - 0.5 * t**3), _heading(goal.x() - origin.x(), goal.y() - origin.y()) * turn
    if p < SWIM_GONE or SWIM_PASS <= p < SWIM_WAIT:
        return None
    if p < SWIM_PASS:
        t = (p - SWIM_GONE) / (SWIM_PASS - SWIM_GONE)
        ctrl = [(-0.45 * big, h + 0.45 * big), (0.25 * w, 0.15 * h), (0.7 * w, 1.0 * h), (w + 0.45 * big, -0.1 * big)]
        if not from_left:
            ctrl = [(w - x, y) for x, y in ctrl]
        weights = ((1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t**2 * (1 - t), t**3)
        speeds = (3 * (1 - t) ** 2, 6 * t * (1 - t), 3 * t**2)  # weights of the curve's derivative
        x, y = (sum(wt * c[k] for wt, c in zip(weights, ctrl, strict=True)) for k in (0, 1))
        dx, dy = (sum(sp * (ctrl[n + 1][k] - ctrl[n][k]) for n, sp in enumerate(speeds)) for k in (0, 1))
        return x, y, big * (1 + 0.04 * math.sin(6 * math.pi * t)), _heading(dx, dy)
    t = (p - SWIM_WAIT) / (1 - SWIM_WAIT)
    e = 1 - (1 - t) ** 3
    side = 0.8 * big + (small - 0.8 * big) * e
    return origin.x(), h + 0.4 * big + (origin.y() - h - 0.4 * big) * e, side, 0.0  # straight up: antennae first


class SwimOverlay(QWidget):
    """Covers its window, lets every click through and draws the swimming mascot.

    Only the area the mascot covered and now covers is repainted, not the whole window."""

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.pixmap = QPixmap()
        self.born = 0.0
        self.running = False
        self.pose: tuple[float, float, float, float] | None = None
        self.dirty = QRect()
        self.timer = QTimer(self, interval=16)
        self.timer.timeout.connect(self._tick)
        self.hide()

    def start(self, pixmap: QPixmap, origin: QPoint, small: float, done: Callable[[], None]) -> None:
        self.pixmap, self.origin, self.small, self.done = pixmap, QPointF(origin), small, done
        self.from_left, self.away_left = random.random() < 0.5, random.random() < 0.5
        self.born = time.monotonic()
        self.running = True
        self.pose, self.dirty = None, QRect()
        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()
        self.timer.start()

    def cancel(self) -> None:
        self.running = False
        self.timer.stop()
        self.hide()

    def _tick(self) -> None:
        if self.geometry() != self.parentWidget().rect():
            self.setGeometry(self.parentWidget().rect())
            self.dirty = self.rect()
        p = min((time.monotonic() - self.born) * 1000 / SWIM_MS, 1.0)
        big = max(1.25 * min(self.width(), self.height()), 3 * self.small)
        self.pose = swim_pose(
            p, self.width(), self.height(), self.origin, self.small, big, self.from_left, self.away_left
        )
        area = QRect()
        if self.pose:
            x, y, side, _ = self.pose
            half = int(side * 0.72) + 2  # a turned square reaches 0.71 of its side from its centre
            area = QRect(int(x) - half, int(y) - half, 2 * half, 2 * half)
        self.update(self.dirty.united(area))
        self.dirty = area
        if p >= 1.0:
            self.cancel()
            self.done()

    def paintEvent(self, event) -> None:
        if not self.running or self.pose is None:
            return
        x, y, side, angle = self.pose
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, side <= SWIM_SMOOTH_UP_TO)
        painter.translate(x, y)
        painter.rotate(angle)
        painter.drawPixmap(QRectF(-side / 2, -side / 2, side, side), self.pixmap, QRectF(self.pixmap.rect()))


def bob_offset(t: float) -> float:
    """Height (px, 0 at rest) of Narwhave's hops at progress ``t`` in 0..1: two hops, the second a bit lower."""
    return round(BOB_PX * abs(math.sin(2 * math.pi * t)) * (1 - 0.4 * t))


def note_pose(
    p: float, x0: float, y0: float, side: float, drift: float, sway: float, phase: float
) -> tuple[float, float, float, float]:
    """A music note at progress ``p`` in 0..1 of its flight: centre x, centre y, tilt in degrees, opacity.

    It rises from (x0, y0) to just above the top of the window, swaying and drifting sideways, and fades out
    over the last part of the climb."""
    wave = 2 * math.pi * (1.5 * p + phase)
    x = x0 + drift * p + sway * math.sin(wave)
    y = y0 - (y0 + side) * p
    opacity = 1.0 if p < NOTE_FADE else max(0.0, (1 - p) / (1 - NOTE_FADE))
    return x, y, 12 * math.cos(wave), opacity


@functools.cache
def note_pictures() -> tuple[QPixmap, ...]:
    return tuple(QPixmap(str(path)) for path in sorted(asset("mascots").glob("note-*.webp")))


@dataclass
class _Note:
    pixmap: QPixmap
    x0: float
    y0: float
    side: float
    drift: float
    sway: float
    phase: float
    born: float
    seconds: float


class NotesOverlay(QWidget):
    """Covers its window, lets every click through and draws the music notes flying up.

    Only the area the notes covered and now cover is repainted."""

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.notes: list[_Note] = []
        self.dirty = QRect()
        self.timer = QTimer(self, interval=16)
        self.timer.timeout.connect(self._tick)
        self.hide()

    def clear(self) -> None:
        self.notes = []
        self.dirty = QRect()
        self.timer.stop()
        self.hide()

    def release(self, pixmaps: list[QPixmap], origin: QPoint) -> None:
        """Send one note up per picture, a little apart from each other in time and place."""
        self.setGeometry(self.parentWidget().rect())
        now = time.monotonic()
        for pixmap in pixmaps:
            side = random.uniform(*NOTE_SIDE)
            y0 = origin.y() - 20.0
            note = _Note(
                pixmap,
                origin.x() + random.uniform(-30, 30),
                y0,
                side,
                random.uniform(-50, 50),
                random.uniform(6, 14),
                random.random(),
                now + random.uniform(0, 0.18),
                (y0 + side) / random.uniform(*NOTE_SPEED),
            )
            self.notes = [*self.notes, note][-MAX_NOTES:]
        self.raise_()
        self.show()
        self.timer.start()

    def _poses(self, now: float):
        for note in self.notes:
            p = (now - note.born) / note.seconds
            if 0 <= p < 1:
                yield note, p, note_pose(p, note.x0, note.y0, note.side, note.drift, note.sway, note.phase)

    def _tick(self) -> None:
        now = time.monotonic()
        self.notes = [n for n in self.notes if now < n.born + n.seconds]
        area = QRect()
        for note, _, (x, y, _, _) in self._poses(now):
            half = int(note.side * 0.75) + 2
            area = area.united(QRect(int(x) - half, int(y) - half, 2 * half, 2 * half))
        self.update(self.dirty.united(area))
        self.dirty = area
        if not self.notes:
            self.timer.stop()
            self.hide()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        for note, _, (x, y, angle, opacity) in self._poses(time.monotonic()):
            painter.save()
            painter.setOpacity(opacity)
            painter.translate(x, y)
            painter.rotate(angle)
            painter.drawPixmap(
                QRectF(-note.side / 2, -note.side / 2, note.side, note.side), note.pixmap, QRectF(note.pixmap.rect())
            )
            painter.restore()


@dataclass
class _Fist:
    pixmap: QPixmap
    origin: QPointF
    target: QPointF
    side: float
    angle: float
    mirror: bool
    born: float


class PunchOverlay(QWidget):
    """Covers its window, lets every click through and draws the fists in flight."""

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.fists: list[_Fist] = []
        self.timer = QTimer(self, interval=16)
        self.timer.timeout.connect(self._tick)
        self.hide()

    def clear(self) -> None:
        self.fists = []
        self.timer.stop()
        self.hide()

    def throw(self, pixmap: QPixmap, origin: QPoint) -> None:
        self.setGeometry(self.parentWidget().rect())
        w, h = self.width(), self.height()
        fist = _Fist(
            pixmap,
            QPointF(origin),
            QPointF(w * random.uniform(0.3, 0.7), h * random.uniform(0.35, 0.65)),  # never twice the same spot
            min(w, h) * random.uniform(*FILL),
            random.uniform(-MAX_ANGLE, MAX_ANGLE),
            random.random() < 0.5,
            time.monotonic(),
        )
        self.fists = [*self.fists, fist][-MAX_FISTS:]
        self.raise_()
        self.show()
        self.timer.start()

    def _tick(self) -> None:
        now = time.monotonic()
        self.fists = [f for f in self.fists if (now - f.born) * 1000 < PUNCH_MS]
        if not self.fists:
            self.timer.stop()
            self.hide()
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        now = time.monotonic()
        for fist in self.fists:
            flown, opacity = fist_frame(min((now - fist.born) * 1000 / PUNCH_MS, 1.0))
            side = START_SIDE + (fist.side - START_SIDE) * flown
            painter.save()
            painter.setOpacity(opacity)
            painter.translate(fist.origin + (fist.target - fist.origin) * flown)
            painter.rotate(fist.angle * flown)  # it straightens its tilt on the way in
            painter.scale(-1 if fist.mirror else 1, 1)
            painter.drawPixmap(QRectF(-side / 2, -side / 2, side, side), fist.pixmap, QRectF(fist.pixmap.rect()))
            painter.restore()


class StageOverlay(Label):
    """Plays a movie bigger than the mascot over its window, centred on the mascot; every click goes through.

    The movie holds the mascot itself, so the label underneath is blank while it plays; the part that would fall
    outside the window is cut off."""

    def __init__(self, host: QWidget) -> None:
        super().__init__(parent=host)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def play(self, movie: QMovie, centre: QPoint) -> None:
        size = movie.scaledSize()
        corner = QPoint(centre.x() - size.width() // 2, centre.y() - size.height() // 2)
        self.setGeometry(QRect(corner, size))
        self.setMovie(movie)
        self.raise_()
        self.show()

    def end(self) -> None:
        self.clear()
        self.hide()


class MascotLabel(Label):
    """The big mascot of a details page: a click plays the interaction of the variant shown, if it has one."""

    played = Signal(str)  # the effect that started, or OFF for a click while the animations are off

    def __init__(self, **properties) -> None:
        super().__init__(**properties)
        self._still = QPixmap()
        self._variant = ""
        self._interaction: Interaction | None = None
        self._busy = False
        self._spin: QVariantAnimation | None = None
        self._movie: QMovie | None = None
        self._overlay: PunchOverlay | None = None
        self._swimmer: SwimOverlay | None = None
        self._notes: NotesOverlay | None = None
        self._stage: StageOverlay | None = None
        self._next = 0  # which movie a "sequence" plays next
        self._sounding = False  # a sound of this mascot was started (and is cut when the mascot is replaced)
        self._bob: QVariantAnimation | None = None
        self._movie_timer = QTimer(self, singleShot=True)  # ends the movie, whatever its file's own length says
        self._movie_timer.timeout.connect(self._stop)
        self._large = QPixmap()
        hub.changed.connect(self._playback_changed)

    def _playback_changed(self) -> None:
        """A choice of « Animations et sons » changed: end what is no longer allowed, at once."""
        if not _playback.animations:
            self._cancel()
            if not self._still.isNull():
                self.setPixmap(self._still)

    def set_mascot(self, pixmap: QPixmap, variant_id: str, large: QPixmap | None = None) -> None:
        """Show ``pixmap`` as the resting picture of the mascot ``variant_id`` (``<app id>/<variant>``).

        A different mascot, another application's or another variant of the same one, is a new visual identity: whatever
        the old one was doing ends at once (movie, timers, overlays, sound) and its picture is never shown again.
        A refresh of the same mascot lets its effect finish (the picture it returns to is the new one)."""
        if variant_id != self._variant:
            self._cancel()
            self._variant = variant_id
        self._still = pixmap
        self._large = large or pixmap  # what the swimming mascot is drawn from when it is huge
        if not self._busy:
            self.setPixmap(pixmap)
        self._resolve()

    def _resolve(self) -> Interaction | None:
        """What a click does now. Asked again at every click: a refresh of the remote animations reaches a mascot
        that is already on screen (the logo of the sidebar is never set again) without waiting for a new picture."""
        interaction = interaction_for(self._variant)
        if interaction != self._interaction:
            self._next = 0  # a "sequence" starts again from its first movie
            self._interaction = interaction
            self.setCursor(Qt.CursorShape.PointingHandCursor if interaction else Qt.CursorShape.ArrowCursor)
        return interaction

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._resolve():
            self.play()
            event.accept()
        else:
            super().mousePressEvent(event)

    def play(self) -> None:
        interaction = self._resolve()
        if interaction is None or self._still.isNull():
            return
        hub.clicked.emit()
        if not _playback.animations:
            self._sound(interaction)  # no timer, movie or overlay: the click only has its sound, if sounds are on
            self.played.emit(OFF)  # still a click (the logo checks for updates)
            return
        effect = interaction.effect
        started = True
        if effect == "punch":
            self._punch(interaction)  # fists stack: a new click always throws
        elif effect == "notes":
            self._release_notes(interaction)  # so do notes
        elif self._busy:
            return
        elif effect == "spin":
            self._do_spin()
            self._sound(interaction)
        elif effect == "swim":
            self._do_swim()
            self._sound(interaction)
        elif effect == "movie":
            started = self._do_movie(interaction)  # a file that does not decode is a click, not an animation
        else:
            return
        if started:
            hub.animated.emit()
        self.played.emit(effect)

    def _sound(self, interaction: Interaction) -> None:
        if interaction.sound and _playback.audible:
            self._sounding = True
            play_sound(interaction.sound)

    def _release_notes(self, interaction: Interaction) -> None:
        host = self.window()
        if self._notes is None or self._notes.parentWidget() is not host:
            self._notes = NotesOverlay(host)
        pool = list(interaction.pictures) or [p for p in note_pictures() if not p.isNull()]  # files, or pixmaps
        if pool:  # one to three different notes
            chosen = random.sample(pool, min(random.randint(1, 3), len(pool)))
            pictures = [QPixmap(item) if isinstance(item, str) else item for item in chosen]
            self._notes.release([p for p in pictures if not p.isNull()], self.mapTo(host, self.rect().center()))
        self._do_bob()
        self._sound(interaction)

    def _punch(self, interaction: Interaction) -> None:
        host = self.window()
        if self._overlay is None or self._overlay.parentWidget() is not host:
            self._overlay = PunchOverlay(host)
        fists = list(interaction.pictures) or [str(path) for path in sorted(asset("mascots").glob("punch-*.webp"))]
        if fists:
            self._overlay.throw(QPixmap(random.choice(fists)), self.mapTo(host, self.rect().center()))
        self._sound(interaction)

    def _do_spin(self) -> None:
        self._busy = True
        curve = QEasingCurve(QEasingCurve.Type.BezierSpline)  # cubic-bezier(0.25, 0.7, 0.25, 1), as on the site
        curve.addCubicBezierSegment(QPointF(0.25, 0.7), QPointF(0.25, 1.0), QPointF(1.0, 1.0))
        spin = QVariantAnimation(self, startValue=0.0, endValue=360.0, duration=SPIN_MS, easingCurve=curve)
        spin.valueChanged.connect(self._rotated)
        spin.finished.connect(self._stop)
        self._spin = spin
        spin.start()

    def _rotated(self, degrees: float) -> None:
        self._shown(0.0, degrees)

    def _shown(self, up: float, degrees: float = 0.0) -> None:
        """The resting picture, moved ``up`` px and turned by ``degrees``, on a canvas of the same size and density."""
        picture = QPixmap(self._still.size())
        picture.setDevicePixelRatio(self._still.devicePixelRatio())
        picture.fill(Qt.GlobalColor.transparent)
        size = self._still.deviceIndependentSize()  # the painter works in device-independent pixels
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.translate(size.width() / 2, size.height() / 2 - up)
        painter.rotate(degrees)
        painter.drawPixmap(QPointF(-size.width() / 2, -size.height() / 2), self._still)
        painter.end()
        self.setPixmap(picture)

    def _do_bob(self) -> None:
        """Two small hops (restarted by each click) while the notes fly: it seems to sing."""
        if self._bob is None:
            self._bob = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=BOB_MS)
            self._bob.valueChanged.connect(lambda t: self._shown(bob_offset(float(t))))
            self._bob.finished.connect(self._rest)
        self._bob.stop()
        self._bob.start()

    def _rest(self) -> None:
        if not self._busy and not self._still.isNull():
            self.setPixmap(self._still)

    def _do_movie(self, interaction: Interaction) -> bool:
        """Whether a movie really started."""
        if not interaction.movies:
            return False
        movies = interaction.movies
        clip = movies[self._next % len(movies)] if interaction.mode == "sequence" else random.choice(movies)
        if not self._play_movie(*clip, interaction.stage):
            return False
        self._next += 1
        self._sound(interaction)
        return True

    def _blank(self) -> QPixmap:
        """A transparent picture of the mascot's size: the label shows it while an overlay draws the mascot."""
        blank = QPixmap(self._still.size())
        blank.setDevicePixelRatio(self._still.devicePixelRatio())
        blank.fill(Qt.GlobalColor.transparent)
        return blank

    def _do_swim(self) -> None:
        host = self.window()
        if self._swimmer is None or self._swimmer.parentWidget() is not host:
            self._swimmer = SwimOverlay(host)
        self._busy = True
        self.setPixmap(self._blank())  # the overlay draws it from here on, at the same place and size
        self._swimmer.start(self._large, self.mapTo(host, self.rect().center()), self._still.width(), self._stop)

    def _play_movie(self, name: str, milliseconds: int, stage: float = 1.0) -> bool:
        movie = QMovie(mascot_file(name))
        if not movie.isValid():  # no WebP image plugin: the mascot just stays still
            return False
        self._busy = True
        self._movie = movie
        if stage > 1.0:  # a canvas bigger than the mascot, which sits in the middle of it at its own size
            host = self.window()
            if self._stage is None or self._stage.parentWidget() is not host:
                self._stage = StageOverlay(host)
            movie.jumpToFrame(0)
            frame = movie.currentImage().size()
            side = round(self._still.width() * stage)
            movie.setScaledSize(QSize(side, round(side * frame.height() / frame.width()) if frame.width() else side))
            self.setPixmap(self._blank())
            self._stage.play(movie, self.mapTo(host, self.rect().center()))
        else:
            movie.setScaledSize(self._still.size())
            self.setMovie(movie)
        movie.start()
        self._movie_timer.start(milliseconds + 60)
        return True

    def _cancel(self) -> None:
        """The mascot is being replaced: end what the old one was doing, overlays and sound included, without
        drawing its picture again (the caller sets the new one)."""
        sound, self._sounding = self._sounding, False
        self._stop(rest=False)
        for overlay in (self._overlay, self._notes):
            if overlay is not None:
                overlay.clear()
        if sound:
            stop_sound()

    def _stop(self, rest: bool = True) -> None:
        """Back to the resting picture (``rest``), with every timer, animation and movie of the effect ended."""
        self._movie_timer.stop()
        if self._spin is not None:
            self._spin.stop()
            self._spin.deleteLater()
            self._spin = None
        if self._bob is not None:
            self._bob.stop()
        if self._swimmer is not None and self._swimmer.running:
            self._swimmer.cancel()
        if self._stage is not None:
            self._stage.end()
        if self._movie is not None:
            self._movie.stop()
            self._movie.deleteLater()
            self._movie = None
        self._busy = False
        if rest and not self._still.isNull():
            self.setPixmap(self._still)
