"""Entry point: logging, single instance, Qt application, main window."""

from __future__ import annotations

import argparse
import contextlib
import getpass
import hashlib
import json
import logging
import logging.handlers
import os
import sys
from pathlib import Path

from reefkit_launcher import APP_NAME, __version__
from reefkit_launcher.paths import AppPaths, asset, bundled_catalog, bundled_secrets, is_sandbox, sandbox_isolated

log = logging.getLogger("reefkit")
APP_USER_MODEL_ID = "BlueShrimp.ReefKit"


class _TolerantRotatingHandler(logging.handlers.RotatingFileHandler):
    """Rotation can fail on Windows when another process reads the log; keep logging instead of crashing."""

    def doRollover(self) -> None:
        with contextlib.suppress(OSError):
            super().doRollover()


def setup_logging(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "reefkit.log"
    handler = _TolerantRotatingHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    # One event per line, "event key=value" messages: easy to grep and to parse.
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)

    def excepthook(kind, value, traceback) -> None:
        logging.getLogger("reefkit").critical("unhandled exception", exc_info=(kind, value, traceback))
        sys.__excepthook__(kind, value, traceback)

    sys.excepthook = excepthook
    return path


def self_test() -> int:
    """Packaging check (no network, no window): catalogue, charter and assets are readable."""
    from reefkit_launcher.core.catalog import load_file
    from reefkit_launcher.core.reef_secrets import parse_secrets

    catalog = load_file(bundled_catalog(), "bundled")
    secrets = parse_secrets(json.loads(bundled_secrets().read_text(encoding="utf-8")))  # raises: the build is bad
    required = [
        asset("design", "reef_tokens.json"),
        asset("fonts", "chakra-petch-bold.ttf"),
        asset("icons", "home.png"),
        asset("icons", "settings.png"),
        asset("brand", "reefkit.png"),
        asset("brand", "reefkit-logo.png"),
        *(asset("mascots", name) for name in ("clock.webp", "clock.wav", "punch.wav", "punch-red-1.webp")),
    ]
    required += [asset("apps", app.icon) for app in catalog.applications if app.icon]
    required += [asset("apps", reward.icon) for reward in secrets.rewards.values() if reward.icon]
    required += [asset("cards", "card-background.jpg")]
    required += [
        asset("cards", reward.card.image) for reward in secrets.rewards.values() if reward.card and reward.card.image
    ]
    missing = [str(path) for path in required if not path.is_file()]
    for line in missing:
        print(f"MISSING {line}")
    print(f"{APP_NAME} {__version__}: {len(catalog.applications)} application(s), {len(missing)} missing asset(s)")
    return 1 if missing else 0


def _set_app_user_model_id() -> None:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except (AttributeError, OSError):
            pass


def instance_name(sandbox_home: Path | None = None) -> str:
    """Name of the single-instance local server.

    A sandbox (REEFKIT_HOME) gets its own name, derived from its folder, so a test copy can run next to the
    installed launcher without one of them silently showing the other.
    """
    name = f"ReefKit-{getpass.getuser()}"
    if sandbox_home is not None:
        digest = hashlib.sha256(str(sandbox_home.resolve()).lower().encode("utf-8")).hexdigest()[:12]
        name += f"-sandbox-{digest}"
    return name


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ReefKit", description="ReefKit Launcher")
    parser.add_argument("--minimized", action="store_true", help="start in the notification area (Windows startup)")
    parser.add_argument("--self-test", action="store_true", help="check bundled resources and exit")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    args = parser.parse_args(argv)
    if args.self_test:
        return self_test()

    paths = AppPaths.default()
    paths.ensure()
    log_file = setup_logging(paths.logs)
    log.info(
        "launcher.start version=%s home=%s sandbox=%s isolated=%s",
        __version__,
        paths.home,
        is_sandbox(),
        sandbox_isolated(),
    )
    _set_app_user_model_id()

    from PySide6.QtGui import QIcon
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv if argv is None else [sys.argv[0], *argv])
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("BlueShrimp")
    app.setApplicationVersion(__version__)
    app.setQuitOnLastWindowClosed(False)

    # Single instance: a second launch asks the first one to show itself, then exits.
    server_name = instance_name(paths.home if is_sandbox() else None)
    probe = QLocalSocket()
    probe.connectToServer(server_name)
    if probe.waitForConnected(400):
        probe.write(b"show")
        probe.waitForBytesWritten(400)
        probe.disconnectFromServer()
        log.info("launcher.already_running")
        return 0
    QLocalServer.removeServer(server_name)
    server = QLocalServer()
    server.listen(server_name)

    from reefkit_launcher.core.storage import Settings
    from reefkit_launcher.ui import theme
    from reefkit_launcher.ui.controller import Controller
    from reefkit_launcher.ui.main_window import MainWindow

    app.setStyle("Fusion")
    app.setStyleSheet(theme.stylesheet())
    icon = QIcon(str(asset("brand", "reefkit.png")))
    app.setWindowIcon(icon)

    settings = Settings.load(paths.settings_file)
    controller = Controller(paths, settings)
    window = MainWindow(controller, icon)

    def on_connection() -> None:
        socket = server.nextPendingConnection()
        if socket is not None:
            socket.readyRead.connect(window.bring_to_front)
            socket.disconnected.connect(socket.deleteLater)
            window.bring_to_front()

    server.newConnection.connect(on_connection)

    if args.minimized and settings.start_minimized and window.tray.isSystemTrayAvailable():
        log.info("launcher.started_minimized")
    else:
        window.show()
    controller.start()
    code = app.exec()
    server.close()
    if window.launcher_handoff is not None:
        from PySide6.QtWidgets import QMessageBox

        from reefkit_launcher.core.launching import LaunchError, launch

        executable, arguments = window.launcher_handoff
        try:
            launch(executable, arguments)
        except LaunchError as error:
            log.exception("launcher.update_handoff_failed")
            QMessageBox.critical(None, "Mise à jour de ReefKit", f"{error}\n\nFichier préparé : {executable}")
            code = 1
    log.info("launcher.exit code=%s log=%s", code, log_file)
    if controller.abandoned_tasks:
        # A network read that cannot be interrupted would keep the invisible process alive until its timeout.
        logging.shutdown()
        os._exit(code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
