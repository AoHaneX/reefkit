"""Edit an assistant's MCP configuration without harming the rest of it.

No Qt. Only named server entries are ever changed. Every write is checked twice: the new text must parse to
exactly the old content plus the wanted change, and the file must not have moved since it was read. It is then
replaced atomically. A timestamped copy is kept first; it may hold the user's own secrets, so it stays in the
user's local folder and is never logged.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

KEPT_BACKUPS = 10
JSON_KEY, TOML_KEY = "mcpServers", "mcp_servers"


class ConfigError(Exception):
    """A message that can be shown to the user as is."""


@dataclass(frozen=True)
class Document:
    """A configuration file as read: ``raw`` is ``None`` when it does not exist yet."""

    path: Path
    raw: bytes | None
    text: str
    data: dict

    @property
    def toml(self) -> bool:
        return self.path.suffix.lower() == ".toml"

    @property
    def key(self) -> str:
        return TOML_KEY if self.toml else JSON_KEY

    @property
    def servers(self) -> dict:
        servers = self.data.get(self.key, {})
        if not isinstance(servers, dict):
            raise ConfigError(f"Le fichier {self.path.name} a une forme inattendue : rien n'est modifié.")
        return servers


def _parse(path: Path, text: str) -> dict:
    try:
        if path.suffix.lower() == ".toml":
            return tomllib.loads(text)
        data = json.loads(text) if text.strip() else {}
    except ValueError as error:
        raise ConfigError(f"Le fichier {path.name} est invalide : corrigez-le avant de continuer.") from error
    if not isinstance(data, dict):
        raise ConfigError(f"Le fichier {path.name} a une forme inattendue : rien n'est modifié.")
    return data


def _bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except PermissionError as error:
        raise ConfigError(f"Accès refusé à {path.name} : vérifiez les droits du fichier.") from error
    except OSError as error:
        raise ConfigError(f"Lecture impossible de {path.name}.") from error


def read(path: Path) -> Document:
    raw = _bytes(path)
    try:
        text = (raw or b"").decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ConfigError(f"Le fichier {path.name} n'est pas en UTF-8 : rien n'est modifié.") from error
    return Document(path, raw, text, _parse(path, text))


# --- building the new text ------------------------------------------------------------------------------------


def _json_text(document: Document, data: dict) -> str:
    indented = re.search(r"\n([ \t]+)\S", document.text)
    text = json.dumps(data, ensure_ascii=False, indent=indented.group(1) if indented else 2)
    return text + ("\n" if document.text.endswith("\n") or not document.text else "")


def _table(line: str) -> tuple[str, ...] | None:
    """The dotted key of a ``[table]`` header line, else ``None``."""
    stripped = line.strip()
    if not stripped.startswith("[") or stripped.startswith("[["):
        return None
    try:
        data = tomllib.loads(stripped)
    except ValueError:
        return None
    keys = []
    while isinstance(data, dict) and data:
        key, data = next(iter(data.items()))
        keys.append(key)
    return tuple(keys)


def _toml_span(lines: list[str], name: str) -> tuple[int, int] | None:
    """Lines of ``[mcp_servers.<name>]`` and its sub-tables, blank and comment lines after them excluded."""
    start = end = None
    for index, line in enumerate(lines):
        header = _table(line)
        if header is None and not line.lstrip().startswith("[["):
            continue
        ours = header is not None and header[:2] == (TOML_KEY, name)
        if ours and start is None:
            start = index
        elif not ours and start is not None:
            end = index
            break
    if start is None:
        return None
    end = len(lines) if end is None else end
    while end > start and (not lines[end - 1].strip() or lines[end - 1].lstrip().startswith("#")):
        end -= 1
    return start, end


def toml_block(text: str, name: str) -> str | None:
    lines = text.splitlines(keepends=True)
    span = _toml_span(lines, name)
    return "".join(lines[span[0] : span[1]]) if span else None


def _toml_put(text: str, name: str, block: str | None) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    if block is not None:
        block = newline.join(block.splitlines()) + newline
    span = _toml_span(lines, name)
    if span:
        start, end = span
        if block is None:  # drop the blank line that separated the table too
            while end < len(lines) and not lines[end].strip():
                end += 1
        lines[start:end] = [block] if block else []
        return "".join(lines)
    if block is None:
        return text
    if text and not text.endswith("\n"):
        text += newline
    return f"{text}{newline if text else ''}{block}"


def _toml_key(name: str) -> str:
    return name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else json.dumps(name)


def _toml_with(block: str | None, name: str, values: Mapping[str, object]) -> str:
    """``block`` with ``values`` set in the server's main table; a ``None`` value removes the key."""
    lines = (block or f"[{TOML_KEY}.{_toml_key(name)}]\n").splitlines()
    main = next((i for i in range(1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
    head, tail = lines[:main], lines[main:]
    for key, value in values.items():
        rendered = None if value is None else f"{key} = {json.dumps(value, ensure_ascii=False)}"
        found = next((i for i, line in enumerate(head) if re.match(rf"\s*{re.escape(key)}\s*=", line)), None)
        if found is None:
            if rendered:
                head.append(rendered)
        elif rendered:
            head[found] = rendered
        else:
            del head[found]
    return "\n".join([*head, *tail])


def _expected(document: Document, name: str, entry: dict | None) -> dict:
    data = copy.deepcopy(document.data)
    servers = data.setdefault(document.key, {})
    if entry is None:
        servers.pop(name, None)
        if not servers and document.key not in document.data:
            del data[document.key]
    else:
        servers[name] = entry
    return data


def _meaning(data: dict, key: str) -> dict:
    """An empty server list and no server list mean the same thing."""
    return {k: v for k, v in data.items() if not (k == key and not v)}


@dataclass(frozen=True)
class Change:
    """One server entry to set (``entry``) or remove (``None``); ``block`` restores exact TOML lines."""

    name: str
    entry: dict | None
    block: str | None = None


def apply(document: Document, changes: list[Change]) -> str:
    """The new text of the file. Raises rather than produce anything else than exactly ``changes``."""
    text, current = document.text, document
    for change in changes:
        if change.name not in current.servers and change.entry is None:
            continue
        data = _expected(current, change.name, change.entry)
        if current.toml:
            block = None
            if change.entry is not None:
                old = current.servers.get(change.name, {})
                values = {k: v for k, v in change.entry.items() if old.get(k) != v}
                values.update({k: None for k in old if k not in change.entry})
                block = change.block or _toml_with(toml_block(text, change.name), change.name, values)
            text = _toml_put(text, change.name, block)
        else:
            text = _json_text(current, data)
        parsed = _parse(current.path, text)
        if _meaning(parsed, current.key) != _meaning(data, current.key):
            raise ConfigError(
                f"Impossible de modifier {current.path.name} sans risque : utilisez la configuration manuelle."
            )
        current = Document(current.path, current.raw, text, parsed)
    return text


# --- writing ----------------------------------------------------------------------------------------------------


def _replace(path: Path, content: bytes) -> None:
    target = path.resolve()  # never turn a linked file into a plain one
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.reefkit-{os.getpid()}")
    try:
        with open(temporary, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def write(document: Document, text: str) -> None:
    """Replace the file read as ``document``, unless someone changed it meanwhile."""
    if _bytes(document.path) != document.raw:
        raise ConfigError(f"{document.path.name} a été modifié pendant l'opération : réessayez.")
    content = text.encode("utf-8")
    if document.raw and document.raw.startswith(b"\xef\xbb\xbf"):
        content = b"\xef\xbb\xbf" + content
    try:
        _replace(document.path, content)
    except PermissionError as error:
        raise ConfigError(
            f"Écriture refusée dans {document.path.name} : fermez l'assistant ou vérifiez les droits."
        ) from error
    except OSError as error:
        raise ConfigError(f"Écriture impossible dans {document.path.name}.") from error


# --- backups ------------------------------------------------------------------------------------------------


def _digest(content: bytes | None) -> str | None:
    return None if content is None else hashlib.sha256(content).hexdigest()


class Backups:
    """``<root>/<assistant>/<time>/``: the file as it was, and what was changed in it."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _folders(self, assistant: str) -> list[Path]:
        folder = self.root / assistant
        return sorted(p for p in folder.iterdir() if (p / "manifest.json").is_file()) if folder.is_dir() else []

    def create(
        self, assistant: str, documents: list[Document], names: list[str], fields: dict[str, list[str]] | None = None
    ) -> Path:
        """``names``: the server entries about to change; ``fields``: per file, other top-level members."""
        folder = self.root / assistant / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        folder.mkdir(parents=True, exist_ok=True)
        files = []
        for index, document in enumerate(documents):
            copy_name = f"{index}-{document.path.name}" if document.raw is not None else None
            if copy_name:
                (folder / copy_name).write_bytes(document.raw)
            files.append({"path": str(document.path), "copy": copy_name, "after": None})
        self._save(folder, {"names": names, "fields": fields or {}, "files": files})
        for old in self._folders(assistant)[:-KEPT_BACKUPS]:  # only ever our own copies
            for item in old.iterdir():
                item.unlink()
            old.rmdir()
        return folder

    @staticmethod
    def _save(folder: Path, manifest: dict) -> None:
        (folder / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    def seal(self, folder: Path) -> None:
        """Remember what the files look like after the change, to notice later edits."""
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        for item in manifest["files"]:
            item["after"] = _digest(_bytes(Path(item["path"])))
        self._save(folder, manifest)

    def latest(self, assistant: str) -> Path | None:
        folders = self._folders(assistant)
        return folders[-1] if folders else None

    def modified_since(self, folder: Path) -> bool:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        return any(_digest(_bytes(Path(item["path"]))) != item["after"] for item in manifest["files"])

    def restore(self, assistant: str) -> None:
        """Undo the latest change. A file edited since keeps those edits: only the entries ReefKit changed
        are put back; an untouched file gets its exact previous content."""
        folder = self.latest(assistant)
        if folder is None:
            raise ConfigError("Aucune sauvegarde à restaurer.")
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        plan = []
        for item in manifest["files"]:
            path = Path(item["path"])
            previous = (folder / item["copy"]).read_bytes() if item["copy"] else None
            plan.append((path, previous, _digest(_bytes(path)) == item["after"]))
        fields = manifest.get("fields", {})
        undo = self.create(assistant, [read(path) for path, _, _ in plan], manifest["names"], fields)
        for path, previous, untouched in plan:
            current = read(path)
            if untouched:
                if previous is None:
                    path.unlink(missing_ok=True)  # we created it and nobody touched it
                else:
                    _replace(path, previous)
                continue
            text = (previous or b"").decode("utf-8-sig")
            old = Document(path, previous, text, _parse(path, text))
            if str(path) in fields:  # an extension's switch, beside preferences the user may have changed
                data = {**current.data, **{key: old.data[key] for key in fields[str(path)] if key in old.data}}
                for key in set(fields[str(path)]) - set(old.data):
                    data.pop(key, None)
                write(current, _json_text(current, data))
                continue
            changes = [
                Change(name, old.servers.get(name), toml_block(text, name) if old.toml else None)
                for name in manifest["names"]
            ]
            write(current, apply(current, changes))
        self.seal(undo)
