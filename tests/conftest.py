"""Shared fixtures: a scripted HTTP transport (no network), catalogue copies, release payloads, ZIP builders."""

from __future__ import annotations

import copy
import gc
import hashlib
import io
import json
import os
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QThreadPool
from PySide6.QtWidgets import QApplication

from reefkit_launcher.core.catalog import parse_catalog
from reefkit_launcher.core.http import NetworkError, Response

ROOT = Path(__file__).resolve().parents[1]
SHIPPED_CATALOG_DATA = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
# No shipped application is "planned" any more: the tests add a synthetic one to keep that status covered.
PLANNED_APP = {
    "id": "future-app",
    "displayName": "Future App",
    "description": "Application prévue, fictive, réservée aux tests.",
    "status": "planned",
    "developmentBuilds": False,
}
CATALOG_DATA = {**SHIPPED_CATALOG_DATA, "applications": [*SHIPPED_CATALOG_DATA["applications"], PLANNED_APP]}


@pytest.fixture(autouse=True)
def isolated_appdata(tmp_path_factory, monkeypatch):
    """Start menu shortcuts go under %APPDATA%: never let a test write or delete the real ones."""
    monkeypatch.setenv("APPDATA", str(tmp_path_factory.mktemp("appdata")))


@pytest.fixture(autouse=True)
def fake_profile(tmp_path_factory, monkeypatch):
    """Assistant detection and connection only ever see this made-up profile, never the real configurations."""
    from reefkit_launcher.core.assistants import Environment

    profile = Environment.isolated(tmp_path_factory.mktemp("profile"))
    monkeypatch.setattr(Environment, "system", classmethod(lambda cls: profile))
    return profile


@pytest.fixture(autouse=True)
def quiet_playback(monkeypatch):
    """No test makes a noise, and the « Animations et sons » choices of one test never reach the next.

    Yields the sounds Windows was asked to play: ``(path, flags)``."""
    import sys

    from reefkit_launcher.ui import mascot_effects

    asked: list[tuple] = []
    if sys.platform == "win32":
        import winsound

        monkeypatch.setattr(winsound, "PlaySound", lambda *args: asked.append(args))
    yield asked
    mascot_effects._playback = mascot_effects.Playback()


@pytest.fixture(autouse=True)
def no_setup_request(monkeypatch):
    """A test never consumes the request a real installation left in the registry."""
    from reefkit_launcher.core import windows

    monkeypatch.setattr(windows, "take_setup_request", lambda name: False)


@pytest.fixture(autouse=True)
def no_registry_writes(monkeypatch):
    """No test ever changes the real Windows registry (« Start with Windows », uninstall entries, setup request).

    ``reset_settings`` turns « Start with Windows » off: unguarded, a test run would delete the developer's own
    ``Run`` value, and fail with WinError 5 where the registry is read-only. The helpers are replaced by an in-memory
    ``Run`` key and every ``winreg`` write is made to fail loudly, so a new path to the registry cannot slip through.
    """
    from reefkit_launcher.core import windows

    run_values: dict[str, str] = {}

    def set_run_entry(name: str, command: str | None) -> None:
        if command is None:
            run_values.pop(name, None)
        else:
            run_values[name] = command

    monkeypatch.setattr(windows, "set_run_entry", set_run_entry)
    monkeypatch.setattr(windows, "get_run_entry", run_values.get)
    monkeypatch.setattr(windows, "startup_disabled_by_user", lambda name: False)
    monkeypatch.setattr(windows, "remove_user_uninstall_entry", lambda app_id: False)
    if windows.IS_WINDOWS:

        def refuse(*_args, **_kwargs):
            raise AssertionError("a test tried to write the real Windows registry")

        for name in ("CreateKey", "CreateKeyEx", "SetValue", "SetValueEx", "DeleteKey", "DeleteKeyEx", "DeleteValue"):
            monkeypatch.setattr(windows.winreg, name, refuse)
    return run_values


@pytest.fixture(autouse=True)
def test_catalogue(tmp_path_factory, monkeypatch):
    """Controllers read CATALOG_DATA (shipped catalogue + PLANNED_APP) instead of the bundled file."""
    path = tmp_path_factory.getbasetemp() / "catalog.test.json"
    if not path.is_file():
        path.write_text(json.dumps(CATALOG_DATA, ensure_ascii=False), encoding="utf-8")
    from reefkit_launcher.ui import controller

    monkeypatch.setattr(controller, "bundled_catalog", lambda: path)
    return path


@pytest.fixture
def launcher(qapp, tmp_path, transport):
    """Controllers sharing one home folder: a second one is a restart, its settings are read back from the disk.

    ``launcher()`` -> a controller on that home; ``launcher.paths`` is the home; every controller is shut down
    after the test. No network (the scripted transport answers nothing) and no real installation is detected.
    """
    from reefkit_launcher.core.detection import Probes
    from reefkit_launcher.core.storage import Settings
    from reefkit_launcher.paths import AppPaths
    from reefkit_launcher.ui.controller import Controller

    probes = Probes(uninstall_entries=lambda a, k: [], file_version=lambda p: None, expand=lambda p: "Z:/none")
    paths = AppPaths(tmp_path / "home")
    paths.ensure()
    started: list[Controller] = []

    def build() -> Controller:
        controller = Controller(paths, Settings.load(paths.settings_file), transport, probes)
        controller.installer.running = lambda folder: []
        started.append(controller)
        return controller

    build.paths = paths
    yield build
    for controller in started:
        controller.shutdown()
        controller.runner._graveyard.clear()
        controller.deleteLater()
    qapp.processEvents()


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    from reefkit_launcher.ui import theme

    app.setStyleSheet(theme.stylesheet())
    yield app
    pool = QThreadPool.globalInstance()
    pool.clear()
    pool.waitForDone(8000)
    app.closeAllWindows()
    gc.collect()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    app.processEvents()
    app.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    app.processEvents()


class FakeTransport:
    """``routes[url]`` is a Response, a list of them (consumed in order), an exception, or a callable."""

    def __init__(self) -> None:
        self.routes: dict[str, object] = {}
        self.calls: list[tuple[str, dict]] = []

    def get(self, url, headers=None, timeout=20.0):
        self.calls.append((url, dict(headers or {})))
        route = self.routes.get(url)
        if isinstance(route, list):
            route = route.pop(0) if len(route) > 1 else route[0]
        if callable(route) and not isinstance(route, Response):
            route = route(url, headers or {})
        if isinstance(route, BaseException):
            raise route
        if route is None:
            raise NetworkError(f"no route for {url}")
        return copy.copy(route)


def response(status: int = 200, body: bytes | str | dict | list = b"", headers: dict | None = None) -> Response:
    if isinstance(body, dict | list):
        body = json.dumps(body).encode()
    elif isinstance(body, str):
        body = body.encode()
    return Response(status, headers or {}, _body=body)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def release_payload(
    repo: str,
    version: str,
    assets: dict[str, bytes],
    body: str = "## Notes",
    digest: bool = True,
    prerelease: bool = False,
    draft: bool = False,
) -> dict:
    return {
        "tag_name": f"v{version}",
        "name": f"App v{version}",
        "body": body,
        "draft": draft,
        "prerelease": prerelease,
        "published_at": "2026-11-07T22:09:48Z",
        "html_url": f"https://github.com/{repo}/releases/tag/v{version}",
        "assets": [
            {
                "name": name,
                "size": len(data),
                "browser_download_url": f"https://github.com/{repo}/releases/download/v{version}/{name}",
                "digest": f"sha256:{sha(data)}" if digest else None,
                "content_type": "application/octet-stream",
            }
            for name, data in assets.items()
        ],
    }


def serve_release(transport: FakeTransport, payload: dict, assets: dict[str, bytes]) -> None:
    for asset in payload["assets"]:
        transport.routes[asset["browser_download_url"]] = response(200, assets[asset["name"]])


@pytest.fixture
def catalog_data() -> dict:
    return copy.deepcopy(CATALOG_DATA)


@pytest.fixture
def catalog(catalog_data):
    return parse_catalog(catalog_data)


@pytest.fixture
def transport() -> FakeTransport:
    return FakeTransport()


@pytest.fixture
def no_sleep() -> Callable[[float], None]:
    return lambda _seconds: None
