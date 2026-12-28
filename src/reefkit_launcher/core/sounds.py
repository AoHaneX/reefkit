"""A quieter copy of a WAV sound, so the effects follow ReefKit's own volume setting.

``winsound`` plays a file at the volume of Windows and has no gain of its own, and ReefKit never touches the
system volume. A sound played below 100 % is therefore a copy whose samples were scaled once and kept in a cache
folder: nothing is decoded while the effects are off or at 100 %. Qt-free.
"""

from __future__ import annotations

import contextlib
import hashlib
import struct
import wave
from array import array
from pathlib import Path

CURVE = 2.0  # gain = (volume / 100) ** CURVE: loudness is not linear, a 50 % slider must sound about half as loud


def gain(volume: int) -> float:
    return (max(0, min(100, volume)) / 100) ** CURVE


def scaled_copy(source: Path, volume: int, folder: Path) -> Path | None:
    """The file to play ``source`` at ``volume`` percent: the source itself at 100, else a quieter copy in ``folder``.

    ``None`` means "stay silent": volume 0, an unreadable file, or a sample format that cannot be scaled (only
    8 and 16-bit PCM can; playing it at full volume when a lower one was asked would be worse than no sound).
    One copy is kept per source: asking for another volume replaces it."""
    if volume >= 100:
        return source
    if volume <= 0:
        return None
    try:
        stat = source.stat()
        key = hashlib.sha1(f"{source}|{stat.st_size}|{stat.st_mtime_ns}".encode(), usedforsecurity=False).hexdigest()[
            :10
        ]
        target = folder / f"{source.stem}-{key}-{volume}.wav"
        if target.is_file():
            return target
        with wave.open(str(source)) as reader:
            params = reader.getparams()
            frames = reader.readframes(params.nframes)
        if params.comptype != "NONE" or params.sampwidth not in (1, 2):
            return None
        factor = gain(volume)
        if params.sampwidth == 2:  # shortcut: little-endian host assumed, ReefKit is Windows-only
            samples = array("h")
            samples.frombytes(frames[: len(frames) - len(frames) % 2])
            scaled = array("h", (int(sample * factor) for sample in samples))
        else:  # 8-bit WAV is unsigned, silence at 128
            scaled = array("B", (int((sample - 128) * factor) + 128 for sample in frames))
        folder.mkdir(parents=True, exist_ok=True)
        for older in folder.glob(f"{source.stem}-{key}-*.wav"):
            with contextlib.suppress(OSError):
                older.unlink()
        temporary = target.with_suffix(".tmp")
        with wave.open(str(temporary), "wb") as writer:
            writer.setparams(params._replace(nframes=0))  # the header's count may lie: close() writes the real one
            writer.writeframes(scaled.tobytes())
        temporary.replace(target)
        return target
    except (OSError, EOFError, wave.Error, struct.error):
        return None
