"""Entry point: logging, single instance, Qt application, main window."""

from __future__ import annotations

import argparse
import contextlib
import getpass
import logging
import logging.handlers
import sys
from pathlib import Path

from riftkit_launcher import APP_NAME, __version__
from riftkit_launcher.paths import AppPaths, asset, bundled_catalog

log = logging.getLogger("riftkit")
APP_USER_MODEL_ID = "BlueShrimp.RiftKit"


class _TolerantRotatingHandler(logging.handlers.RotatingFileHandler):
    """Rotation can fail on Windows when another process reads the log; keep logging instead of crashing."""

    def doRollover(self) -> None:
        with contextlib.suppress(OSError):
            super().doRollover()


def setup_logging(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "riftkit.log"
    handler = _TolerantRotatingHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    # One event per line, "event key=value" messages: easy to grep and to parse.
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)

    def excepthook(kind, value, traceback) -> None:
        logging.getLogger("riftkit").critical("unhandled exception", exc_info=(kind, value, traceback))
        sys.__excepthook__(kind, value, traceback)

    sys.excepthook = excepthook
    return path


def self_test() -> int:
    """Packaging check (no network, no window): catalogue, charter and assets are readable."""
    from riftkit_launcher.core.catalog import load_file

    catalog = load_file(bundled_catalog(), "bundled")
    required = [
        asset("design", "reef_tokens.json"),
        asset("fonts", "chakra-petch-bold.ttf"),
        asset("icons", "home.png"),
    ]
    required += [asset("apps", app.icon) for app in catalog.applications if app.icon]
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="RiftKit", description="RiftKit Launcher")
    parser.add_argument("--minimized", action="store_true", help="start in the notification area (Windows startup)")
    parser.add_argument("--self-test", action="store_true", help="check bundled resources and exit")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    args = parser.parse_args(argv)
    if args.self_test:
        return self_test()

    paths = AppPaths.default()
    paths.ensure()
    log_file = setup_logging(paths.logs)
    log.info("launcher.start version=%s home=%s", __version__, paths.home)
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
    server_name = f"RiftKit-{getpass.getuser()}"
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

    from riftkit_launcher.core.storage import Settings
    from riftkit_launcher.ui import theme
    from riftkit_launcher.ui.controller import Controller
    from riftkit_launcher.ui.main_window import MainWindow

    app.setStyle("Fusion")
    app.setStyleSheet(theme.stylesheet())
    icon = QIcon(str(asset("brand", "riftkit.png")))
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
    log.info("launcher.exit code=%s log=%s", code, log_file)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
