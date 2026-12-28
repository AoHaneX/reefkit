"""Launcher settings: Windows startup, updates, storage, general."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from reefkit_launcher import LAUNCHER_REPOSITORY, __version__
from reefkit_launcher.core import cache, windows
from reefkit_launcher.core.catalog import LAUNCHER_PORTFOLIO_PAGE, portfolio_url
from reefkit_launcher.core.library import human_size
from reefkit_launcher.core.mascots import LAUNCHER_ID
from reefkit_launcher.core.preferences import BACKUP_FOLDER, PreferencesError
from reefkit_launcher.core.reef_secrets import INVALID, MAX_CODE_LENGTH, NEW, Reward
from reefkit_launcher.ui import theme
from reefkit_launcher.ui.controller import Controller
from reefkit_launcher.ui.mascot_window import choose as choose_mascot
from reefkit_launcher.ui.unlock_card import UnlockCard
from reefkit_launcher.ui.usage_window import ClickEgg
from reefkit_launcher.ui.usage_window import show as show_usage
from reefkit_launcher.ui.widgets import Chip, Label, app_pixmap, clear


def _section(title: str, subtitle: str = "") -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(*theme.PANEL_MARGINS)
    layout.setSpacing(theme.PANEL_SPACING)
    label = Label(title)
    label.setObjectName("section")
    layout.addWidget(label)
    if subtitle:
        hint = Label(subtitle)
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
    return frame, layout


def _value_row(label: str) -> tuple[QHBoxLayout, QLabel]:
    row = QHBoxLayout()
    name = Label(label)
    name.setObjectName("fieldLabel")
    name.setMinimumWidth(230)
    value = Label()
    value.setObjectName("fieldValue")
    value.setWordWrap(True)
    value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    row.addWidget(name, 0, Qt.AlignmentFlag.AlignTop)
    row.addWidget(value, 1)
    return row, value


class SettingsPage(QWidget):
    settings_changed = Signal()
    open_app = Signal(str)  # a hidden application was just unlocked: its page

    def __init__(self, controller: Controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        settings = controller.settings
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        root = QVBoxLayout(body)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(18)
        title = Label("Paramètres")
        title.setObjectName("pageTitle")
        root.addWidget(title)

        # Windows startup.
        frame, box = _section("Démarrage de Windows", "Réglage propre à votre session, sans droits d'administrateur.")
        self.startup = QCheckBox("Lancer ReefKit au démarrage de Windows")
        self.startup.toggled.connect(self._set_startup)
        self.minimized = QCheckBox("Démarrer réduit dans la zone de notification")
        self.minimized.setChecked(settings.start_minimized)
        self.minimized.toggled.connect(lambda on: self._save("start_minimized", on))
        self.close_to_tray = QCheckBox(
            "Fermer la fenêtre réduit ReefKit dans la zone de notification (sinon : quitter)"
        )
        self.close_to_tray.setChecked(settings.close_to_tray)
        self.close_to_tray.toggled.connect(lambda on: self._save("close_to_tray", on))
        self.startup_note = Label()
        self.startup_note.setObjectName("muted")
        self.startup_note.setWordWrap(True)
        for widget in (self.startup, self.minimized, self.close_to_tray, self.startup_note):
            box.addWidget(widget)
        root.addWidget(frame)

        # Updates.
        frame, box = _section("Mises à jour")
        self.auto_check = QCheckBox("Rechercher automatiquement les mises à jour (au démarrage puis toutes les 6 h)")
        self.auto_check.setChecked(settings.check_updates_automatically)
        self.auto_check.toggled.connect(self._set_auto_check)
        self.auto_install = QCheckBox("Installer automatiquement les mises à jour")
        self.auto_install.setChecked(settings.install_updates_automatically)
        self.auto_install.toggled.connect(self._set_auto_install)
        auto_hint = Label(
            "Seules les mises à jour vérifiées des applications installées par ReefKit sont installées, et jamais "
            "pendant leur utilisation. En cas de doute, la mise à jour est reportée et vous êtes prévenu."
        )
        auto_hint.setObjectName("muted")
        auto_hint.setWordWrap(True)
        check_row = QHBoxLayout()
        self.check_now = QPushButton("Vérifier maintenant")
        self.check_now.setCursor(Qt.CursorShape.PointingHandCursor)
        self.check_now.clicked.connect(lambda: controller.check_updates(manual=True))
        self.last_check = Label()
        self.last_check.setObjectName("muted")
        check_row.addWidget(self.check_now)
        check_row.addWidget(self.last_check, 1)
        for widget in (self.auto_check, self.auto_install, auto_hint):
            box.addWidget(widget)
        box.addLayout(check_row)
        root.addWidget(frame)

        frame, box = _section("Assistants IA")
        self.suggestions = QCheckBox("Proposer ReefKit Tools après l'installation d'une application compatible")
        self.suggestions.setChecked(settings.tool_suggestions)
        self.suggestions.toggled.connect(self._set_suggestions)
        box.addWidget(self.suggestions)
        root.addWidget(frame)

        # ReefKit's own mascot: the logo of the sidebar.
        frame, box = _section(
            "Mascotte de ReefKit",
            "Le logo en haut de la barre latérale est la mascotte de ReefKit. Un clic dessus vérifie les mises à jour "
            "et la fait réagir. Son apparence se change ici ; l'icône de ReefKit dans Windows reste la même.",
        )
        mascot_row = QHBoxLayout()
        self.mascot_picture = Label()
        self.mascot_picture.setFixedSize(64, 64)
        self.mascot_name = Label()
        self.mascot_name.setObjectName("fieldValue")
        self.mascot_name.setWordWrap(True)
        self.mascot_button = QPushButton("Choisir la mascotte…")
        self.mascot_button.clicked.connect(lambda: choose_mascot(controller, LAUNCHER_ID, self.window()))
        self.mascot_button.setCursor(Qt.CursorShape.PointingHandCursor)
        mascot_row.addWidget(self.mascot_picture)
        mascot_row.addWidget(self.mascot_name, 1)
        mascot_row.addWidget(self.mascot_button)
        box.addLayout(mascot_row)
        root.addWidget(frame)

        # Mascot animations and sounds: applied at once, kept in settings.json.
        frame, box = _section(
            "Animations et sons",
            "Réglages des effets des mascottes. Ils ne concernent que ReefKit : le volume de Windows n'est jamais "
            "modifié, et les indicateurs de progression restent affichés quoi que vous choisissiez.",
        )
        self.animations = QCheckBox("Animer les mascottes quand on clique dessus")
        self.animations.toggled.connect(lambda on: controller.set_media_settings(animations=on))
        self.sounds = QCheckBox("Jouer les effets sonores des mascottes")
        self.sounds.toggled.connect(self._set_sounds)
        volume_row = QHBoxLayout()
        volume_name = Label("Volume des effets")
        volume_name.setObjectName("fieldLabel")
        volume_name.setMinimumWidth(230)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setAccessibleName("Volume des effets sonores")
        self.volume.valueChanged.connect(self._volume_moved)
        self.volume.sliderReleased.connect(lambda: controller.set_media_settings(volume=self.volume.value()))
        self.volume_value = Label("100 %")
        self.volume_value.setMinimumWidth(48)
        self.volume_test = QPushButton("Tester le volume")
        self.volume_test.clicked.connect(controller.play_test_sound)
        volume_row.addWidget(volume_name)
        volume_row.addWidget(self.volume, 1)
        volume_row.addWidget(self.volume_value)
        volume_row.addWidget(self.volume_test)
        media_reset = QPushButton("Rétablir ces réglages")
        media_reset.clicked.connect(self._reset_media)
        media_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.volume_test.setCursor(Qt.CursorShape.PointingHandCursor)
        for widget in (self.animations, self.sounds):
            box.addWidget(widget)
        box.addLayout(volume_row)
        reset_row = QHBoxLayout()
        reset_row.addWidget(media_reset)
        reset_row.addStretch()
        box.addLayout(reset_row)
        root.addWidget(frame)

        # Storage.
        frame, box = _section("Stockage")
        row, self.apps_dir = _value_row("Dossier des applications")
        box.addLayout(row)
        row, self.downloads_dir = _value_row("Téléchargements temporaires")
        box.addLayout(row)
        row, self.cache_total = _value_row("Cache de ReefKit")
        box.addLayout(row)
        self.cache_rows: dict[str, QLabel] = {}
        for category in cache.CATEGORIES:
            row, value = _value_row(f"   {category.label}")
            box.addLayout(row)
            self.cache_rows[category.id] = value
        storage_buttons = QHBoxLayout()
        open_apps = QPushButton("Ouvrir le dossier")
        open_apps.clicked.connect(lambda: self._open(controller.paths.apps))
        self.clean = QPushButton("Vider le cache…")
        self.clean.setToolTip("Libère les copies que ReefKit peut retélécharger ; rien d'autre n'est touché")
        self.clean.clicked.connect(self._clear_cache)
        for button in (open_apps, self.clean):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            storage_buttons.addWidget(button)
        storage_buttons.addStretch()
        box.addLayout(storage_buttons)
        storage_hint = Label(
            "Les applications déjà installées restent à leur emplacement. Les données des applications (projets, "
            "préférences, historique) sont stockées ailleurs et ne sont jamais supprimées par ReefKit. Vider le "
            "cache ne supprime ni vos paramètres, favoris ou déblocages, ni les sauvegardes, ni les versions "
            "précédentes, ni le dernier catalogue valide."
        )
        storage_hint.setObjectName("muted")
        storage_hint.setWordWrap(True)
        box.addWidget(storage_hint)
        root.addWidget(frame)

        # Catalogue.
        frame, box = _section(
            "Catalogue",
            "La liste des applications est actualisée en ligne, sans compte ni mise à jour de ReefKit : le catalogue "
            "officiel n'est adopté qu'après vérification de sa signature, puis conservé pour fonctionner hors ligne. "
            "Désactivé, ReefKit utilise le catalogue livré avec lui. Les applications installées ne sont jamais "
            "touchées par un changement de catalogue.",
        )
        self.official = QCheckBox("Actualiser le catalogue officiel en ligne")
        self.official.toggled.connect(controller.set_official_catalog)
        box.addWidget(self.official)
        row, self.catalog_info = _value_row("Catalogue utilisé")
        box.addLayout(row)
        row, self.catalog_refresh = _value_row("Dernière actualisation réussie")
        box.addLayout(row)
        self.catalog_problem = Label()
        self.catalog_problem.setObjectName("muted")
        self.catalog_problem.setWordWrap(True)
        box.addWidget(self.catalog_problem)
        advanced = Label("Avancé : adresse d'un autre catalogue (sans signature, remplace le catalogue officiel)")
        advanced.setObjectName("muted")
        advanced.setWordWrap(True)
        box.addWidget(advanced)
        remote_row = QHBoxLayout()
        self.remote = QLineEdit(settings.remote_catalog_url)
        self.remote.setPlaceholderText("https://raw.githubusercontent.com/AoHaneX/…/catalog.json")
        save_remote = QPushButton("Enregistrer")
        save_remote.clicked.connect(self._save_remote)
        remote_row.addWidget(self.remote, 1)
        remote_row.addWidget(save_remote)
        box.addLayout(remote_row)
        root.addWidget(frame)

        # Developer access (optional, for authorised testers only).
        frame, box = _section(
            "Accès développeur",
            "Facultatif, réservé aux testeurs autorisés : installe des versions de test depuis des dépôts GitHub "
            "privés en réutilisant la connexion de GitHub CLI. ReefKit n'enregistre aucun jeton ; l'accès à chaque "
            "dépôt est vérifié auprès de GitHub.",
        )
        row, self.gh_state = _value_row("GitHub CLI")
        box.addLayout(row)
        row, self.gh_session = _value_row("Session GitHub")
        box.addLayout(row)
        row, self.dev_config = _value_row("Configuration locale")
        box.addLayout(row)
        row, self.dev_apps = _value_row("Versions de test")
        box.addLayout(row)
        dev_buttons = QHBoxLayout()
        self.gh_connect = QPushButton("Connecter GitHub")
        self.gh_connect.clicked.connect(self._connect_github)
        self.gh_refresh = QPushButton("Rafraîchir la session")
        self.gh_refresh.clicked.connect(controller.refresh_developer)
        open_config = QPushButton("Ouvrir le dossier de configuration")
        open_config.clicked.connect(lambda: self._open(controller.paths.home))
        for button in (self.gh_connect, self.gh_refresh, open_config):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            dev_buttons.addWidget(button)
        dev_buttons.addStretch()
        box.addLayout(dev_buttons)
        root.addWidget(frame)

        # Secrets du récif: codes that unlock mascots and hidden applications (the list of codes is never shown).
        frame, box = _section(
            "Secrets du récif", "Vous connaissez un code ? Saisissez-le pour débloquer un contenu caché."
        )
        code_row = QHBoxLayout()
        self.secret_code = QLineEdit()
        self.secret_code.setPlaceholderText("Code")
        self.secret_code.setMaxLength(MAX_CODE_LENGTH)
        self.secret_code.returnPressed.connect(self._redeem)
        self.secret_unlock = QPushButton("Débloquer")
        self.secret_unlock.clicked.connect(self._redeem)
        code_row.addWidget(self.secret_code, 1)
        code_row.addWidget(self.secret_unlock)
        box.addLayout(code_row)
        # Two labels, each styled once: a label restyled after creation keeps the size of its first style.
        self._cards: list[Reward] = []  # the cards still to show after a code
        self.secret_message = Label(objectName="accent", wordWrap=True)
        self.secret_error = Label(objectName="warning", wordWrap=True)
        for message in (self.secret_message, self.secret_error):
            message.hide()
            box.addWidget(message)
        self.secret_rewards = QVBoxLayout()
        box.addLayout(self.secret_rewards)
        root.addWidget(frame)

        # Backup: the shareable preferences as a readable file.
        frame, box = _section(
            "Sauvegarde et restauration",
            "Enregistrez vos préférences dans un fichier pour les retrouver sur un autre PC ou après une "
            "réinstallation. Le fichier contient vos réglages généraux, vos favoris, l'ordre des applications et "
            "les mascottes choisies ; il ne contient jamais de code, de déblocage, d'accès développeur, de "
            "chemin local ni de cache, et l'importer n'installe ni ne lance rien.",
        )
        backup_row = QHBoxLayout()
        export = QPushButton("Exporter mes paramètres…")
        export.clicked.connect(self._export)
        import_ = QPushButton("Importer des paramètres…")
        import_.clicked.connect(self._import)
        for button in (export, import_):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            backup_row.addWidget(button)
        backup_row.addStretch()
        box.addLayout(backup_row)
        root.addWidget(frame)

        # Local counters: the switch and the reset. The window that shows them is a small secret (see _usage_egg).
        frame, box = _section(
            "Statistiques locales",
            "ReefKit peut compter quelques usages (ouvertures, lancements, installations, mascottes…) pour votre "
            "seul plaisir. Ce sont de simples nombres, gardés sur ce PC : aucun envoi, aucun identifiant, aucun "
            "code, aucun chemin.",
        )
        self.usage = QCheckBox("Compter mes usages sur ce PC")
        self.usage.setChecked(settings.usage_statistics)
        self.usage.toggled.connect(controller.set_usage_enabled)
        reset_usage = QPushButton("Réinitialiser les compteurs…")
        reset_usage.clicked.connect(self._reset_usage)
        usage_row = QHBoxLayout()
        usage_row.addWidget(self.usage)
        usage_row.addStretch()
        usage_row.addWidget(reset_usage)
        reset_usage.setCursor(Qt.CursorShape.PointingHandCursor)
        box.addLayout(usage_row)
        root.addWidget(frame)

        # General.
        frame, box = _section("Général")
        row, version = _value_row("Version de ReefKit")
        version.setText(__version__)
        self._usage_egg = ClickEgg(version, lambda: show_usage(controller, self))
        box.addLayout(row)
        row, self.logs_dir = _value_row("Journaux")
        box.addLayout(row)
        general = QHBoxLayout()
        logs = QPushButton("Ouvrir les journaux")
        logs.clicked.connect(lambda: self._open(controller.paths.logs))
        repo = QPushButton("Dépôt GitHub du projet")
        repo.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(f"https://github.com/{LAUNCHER_REPOSITORY}")))
        page = QPushButton("Page du projet")
        page.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(portfolio_url(LAUNCHER_PORTFOLIO_PAGE))))
        reset = QPushButton("Rétablir les paramètres par défaut")
        reset.setObjectName("danger")
        reset.clicked.connect(self._reset)
        for button in (logs, repo, page, reset):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            general.addWidget(button)
        general.addStretch()
        box.addLayout(general)
        root.addWidget(frame)
        root.addStretch()

        self.tokens = Chip(f"Charte Reef {theme.TOKENS_VERSION}")
        root.addWidget(self.tokens, 0, Qt.AlignmentFlag.AlignLeft)

        # Every settings action uses the cyan style of « Lancer » so it reads as a button on the dark panels;
        # the destructive reset keeps its danger style.
        for button in body.findChildren(QPushButton):
            if not button.objectName():
                button.setObjectName("accent")
        controller.checking_changed.connect(self._checking)
        controller.cache_changed.connect(self._show_cache)
        controller.launcher_mascot_changed.connect(self._show_mascot)
        controller.catalog_changed.connect(self._show_catalog)
        controller.developer_changed.connect(self._show_developer)
        self.refresh()

    def refresh(self) -> None:
        """Re-read everything from disk and the registry (another tool may have changed Windows startup)."""
        settings = self.controller.settings
        enabled = self.controller.startup_enabled()
        for box, value in (
            (self.startup, enabled),
            (self.minimized, settings.start_minimized),
            (self.close_to_tray, settings.close_to_tray),
            (self.auto_check, settings.check_updates_automatically),
            (self.auto_install, settings.install_updates_automatically),
            (self.suggestions, settings.tool_suggestions),
            (self.animations, settings.mascot_animations),
            (self.sounds, settings.sound_effects),
            (self.usage, settings.usage_statistics),
        ):
            box.blockSignals(True)
            box.setChecked(value)
            box.blockSignals(False)
        self.volume.blockSignals(True)
        self.volume.setValue(settings.sound_volume)
        self.volume.blockSignals(False)
        self._show_volume()
        self.startup.setEnabled(windows.IS_WINDOWS)
        self.minimized.setEnabled(True)
        disabled_by_user = self.controller.startup_disabled_by_user()
        self.startup_note.setText(
            "Le démarrage automatique a été désactivé dans le Gestionnaire des tâches de Windows."
            if disabled_by_user
            else ""
        )
        self.startup_note.setVisible(bool(disabled_by_user))
        self.remote.setText(settings.remote_catalog_url)
        self.official.blockSignals(True)
        self.official.setChecked(settings.official_catalog)
        self.official.blockSignals(False)
        self.official.setEnabled(not settings.remote_catalog_url)
        paths = self.controller.paths
        self.apps_dir.setText(str(paths.apps))
        self.downloads_dir.setText(str(paths.downloads))
        self.logs_dir.setText(str(paths.logs))
        self._show_catalog()
        self._show_last_check()
        self._show_developer()
        self._show_cache()
        self._show_mascot()

    def _show_mascot(self) -> None:
        variant = self.controller.launcher_mascot()
        self.mascot_picture.setPixmap(app_pixmap(self.controller.mascot_owner(LAUNCHER_ID), 64, icon=variant.icon))
        self.mascot_name.setText(variant.name)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.controller.refresh_cache_usage()  # the folders are walked in a worker, the figures arrive a moment later

    def _show_cache(self) -> None:
        usage = self.controller.cache_usage
        if usage is None:
            self.cache_total.setText("calcul impossible" if self.controller.cache_unmeasurable else "calcul en cours…")
            self.clean.setEnabled(False)
            return
        total = sum(item.size for item in usage)
        self.cache_total.setText(f"{human_size(total) if total else '0 o'} (tout est récupérable)")
        for item in usage:
            self.cache_rows[item.category.id].setText(human_size(item.size) if item.size else "0 o")
        self.clean.setEnabled(total > 0)

    def _clear_cache(self) -> None:
        usage = [item for item in self.controller.cache_usage or [] if item.size]
        if not usage:
            return
        costs = "\n".join(f"• {item.category.label} : {item.category.cost}" for item in usage)
        answer = QMessageBox.question(
            self,
            "Vider le cache",
            f"Libérer {human_size(sum(item.size for item in usage))} ?\n\n{costs}\n\n"
            "Ne sont jamais supprimés : les applications installées et leurs données, vos paramètres, favoris et "
            "déblocages, les sauvegardes, les versions précédentes et le dernier catalogue valide.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.controller.clean_cache()

    def _show_developer(self) -> None:
        """GitHub CLI, session, local configuration and the verified test builds; never a token or CLI output."""
        controller = self.controller
        installed = controller.developer.provider.available()
        self.gh_state.setText(
            "installé"
            if installed
            else "non installé — installez-le avec « winget install --id GitHub.cli » ou depuis "
            "https://cli.github.com, puis cliquez sur « Connecter GitHub »."
        )
        snapshot = controller.dev_snapshot
        session = snapshot.session if snapshot else None
        if controller.dev_refreshing:
            session_text = "vérification…"
        elif session is None:
            session_text = "non vérifiée — cliquez sur « Rafraîchir la session »."
        elif session.signed_in:
            session_text = f"connecté en tant que {session.login}"
        elif session.state == "signed-out":
            session_text = "non connecté — cliquez sur « Connecter GitHub »."
        else:
            session_text = session.message or "indisponible"
        self.gh_session.setText(session_text)
        config = controller.paths.developer_file
        if snapshot and snapshot.config_error:
            config_text = f"{config} — {snapshot.config_error}"
        elif config.is_file():
            count = len(snapshot.apps) if snapshot else 0
            config_text = f"{config}" + (f" — {count} application(s) du catalogue configurée(s)" if snapshot else "")
        else:
            config_text = f"absente (facultative) : {config} — voir la documentation développeur."
        self.dev_config.setText(config_text)
        lines = []
        if snapshot and session and session.signed_in:
            names = {app.id: app.display_name for app in controller.catalog.visible}
            for app_id, state in sorted(snapshot.apps.items()):
                name = names.get(app_id, app_id)
                if state.granted and state.release:
                    lines.append(f"{name} : accès vérifié, version de test {state.release.version}")
                elif state.granted:
                    lines.append(f"{name} : accès vérifié — {state.problem or 'aucune version de test'}")
                elif state.access == "denied":
                    lines.append(f"{name} : aucun accès avec ce compte")
                else:
                    lines.append(f"{name} : {state.problem or 'non vérifié'}")
        self.dev_apps.setText("\n".join(lines) or "—")
        self.gh_connect.setEnabled(not controller.dev_refreshing)
        self.gh_refresh.setEnabled(installed and not controller.dev_refreshing)

    def _connect_github(self) -> None:
        if not self.controller.developer.provider.available():
            QMessageBox.information(
                self,
                "GitHub CLI",
                "GitHub CLI n'est pas installé. Installez-le avec « winget install --id GitHub.cli » "
                "(ou depuis https://cli.github.com), puis revenez ici.",
            )
            return
        if self.controller.connect_github():
            QMessageBox.information(
                self,
                "Connecter GitHub",
                "Une fenêtre GitHub CLI s'est ouverte : suivez la connexion dans votre navigateur, puis cliquez sur "
                "« Rafraîchir la session ».",
            )
        else:
            QMessageBox.warning(self, "Connecter GitHub", "Impossible de lancer GitHub CLI.")

    def _show_catalog(self) -> None:
        controller = self.controller
        catalog = controller.catalog
        sources = {"bundled": "livré avec ReefKit", "cache": "en ligne (copie en cache)", "remote": "en ligne"}
        self.catalog_info.setText(
            f"{sources.get(catalog.source, catalog.source)}, version du {catalog.updated} "
            f"({len(catalog.applications)} applications)"
        )
        last = controller.settings.catalog_last_refresh
        try:
            self.catalog_refresh.setText(
                datetime.fromisoformat(last).strftime("%d/%m/%Y à %H:%M") if last else "jamais"
            )
        except ValueError:
            self.catalog_refresh.setText(last)
        error = controller.catalog_error
        self.catalog_problem.setText(f"Dernière tentative non adoptée : {error}" if error else "")
        self.catalog_problem.setVisible(bool(error))

    def _show_last_check(self) -> None:
        last = self.controller.settings.last_check
        if not last:
            self.last_check.setText("Aucune vérification pour le moment.")
            return
        try:
            moment = datetime.fromisoformat(last)
            text = moment.strftime("%d/%m/%Y à %H:%M")
        except ValueError:
            text = last
        self.last_check.setText(f"Dernière vérification : {text}")

    def _checking(self, checking: bool) -> None:
        self.check_now.setEnabled(not checking)
        self.check_now.setText("Vérification…" if checking else "Vérifier maintenant")
        if not checking:
            self._show_last_check()

    def _set_suggestions(self, enabled: bool) -> None:
        if enabled:
            self.controller.settings.tool_suggestion_after = ""  # asked again: no more waiting
        self._save("tool_suggestions", enabled)

    def _say(self, text: str, error: bool = False) -> None:
        self.secret_message.setVisible(not error)
        self.secret_error.setVisible(error)
        (self.secret_error if error else self.secret_message).setText(text)

    def _redeem(self) -> None:
        code = self.secret_code.text()
        if not code.strip():
            return
        result = self.controller.redeem(code)
        clear(self.secret_rewards)
        if result.status == INVALID:
            self._say("Ce code n'est pas valide.", error=True)
            return
        names = ", ".join(reward.name for reward in result.rewards)
        self._say(f"Débloqué : {names}." if result.status == NEW else f"Déjà débloqué : {names}.")
        self.secret_code.clear()
        for reward in result.rewards:
            self.secret_rewards.addWidget(self._reward_row(reward))
        self._cards = [reward for reward in result.new if reward.card is not None]
        self._next_card()

    def _show_project(self, app_id: str) -> None:
        self._cards.clear()  # the visitor left for the project: no more cards on top of its page
        self.open_app.emit(app_id)

    def _next_card(self) -> None:
        """The card of each mascot a code just unlocked, one after the other (the window stays usable behind)."""
        while self._cards:
            reward = self._cards.pop(0)
            app = self.controller.mascot_owner(reward.app)
            if app is None:
                continue
            card = UnlockCard(reward, app, self.window(), project=reward.app != LAUNCHER_ID)
            card.project_requested.connect(self._show_project)
            card.finished.connect(self._next_card)
            card.finished.connect(card.deleteLater)
            card.open()
            return

    def _reward_row(self, reward: Reward) -> QWidget:
        """What a code gave: its picture and name, and the one thing that can be done with it now."""
        controller = self.controller
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 4, 0, 4)
        view = controller.view(reward.app) if reward.app else None
        app = (
            view.app if view else controller.mascot_owner(reward.app) or controller.secrets.applications.get(reward.app)
        )
        picture = Label()
        picture.setFixedSize(64, 64)
        if app is not None and reward.kind in ("mascot", "application"):
            picture.setPixmap(app_pixmap(app, 64, icon=reward.icon or None))
        text = Label(f"Application : {reward.name}" if reward.kind == "application" else reward.name)
        text.setObjectName("fieldValue")
        text.setWordWrap(True)
        layout.addWidget(picture)
        layout.addWidget(text, 1)
        action = None
        if reward.kind == "mascot" and app is not None and reward.app in (LAUNCHER_ID, *controller.views):
            action = QPushButton("Utiliser maintenant")
            action.setEnabled(controller.mascot_of(app).id != reward.variant_id)
            action.clicked.connect(lambda: self._use(reward, action))
        elif reward.kind == "application" and view is not None:
            action = QPushButton("Voir la fiche")
            action.clicked.connect(lambda: self.open_app.emit(reward.app))
        if action is not None:
            action.setObjectName("accent")
            action.setCursor(Qt.CursorShape.PointingHandCursor)
            layout.addWidget(action)
        return row

    def _use(self, reward: Reward, action: QPushButton) -> None:
        if self.controller.set_mascot(reward.app, reward.variant_id):
            action.setEnabled(False)
            action.setText("Utilisée")

    def _save(self, name: str, value: object) -> None:
        setattr(self.controller.settings, name, value)
        self.controller.save_settings()
        self.settings_changed.emit()

    def _set_startup(self, enabled: bool) -> None:
        try:
            self.controller.set_startup(enabled)
        except OSError as error:
            QMessageBox.warning(self, "Démarrage de Windows", f"Réglage impossible : {error}")
        self.refresh()

    def _set_sounds(self, enabled: bool) -> None:
        self.controller.set_media_settings(sounds=enabled)
        self._show_volume()

    def _volume_moved(self, value: int) -> None:
        self.volume_value.setText(f"{value} %")
        if not self.volume.isSliderDown():  # the arrow keys and the wheel; a drag is saved when it is released
            self.controller.set_media_settings(volume=value)

    def _show_volume(self) -> None:
        self.volume_value.setText(f"{self.volume.value()} %")
        for widget in (self.volume, self.volume_value, self.volume_test):
            widget.setEnabled(self.controller.settings.sound_effects)

    def _reset_usage(self) -> None:
        answer = QMessageBox.question(
            self,
            "Réinitialiser les compteurs",
            "Remettre tous les compteurs d'usage à zéro ? Vos paramètres, vos déblocages et vos applications ne "
            "sont pas touchés.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.controller.reset_usage()

    def _reset_media(self) -> None:
        self.controller.reset_media_settings()
        self.refresh()

    def _set_auto_check(self, enabled: bool) -> None:
        self._save("check_updates_automatically", enabled)
        self.controller.apply_periodic_setting()

    def _set_auto_install(self, enabled: bool) -> None:
        if enabled:
            answer = QMessageBox.question(
                self,
                "Installation automatique",
                "ReefKit installera seul les mises à jour vérifiées des applications qu'il gère, lorsqu'elles ne "
                "sont pas ouvertes. Activer ?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.auto_install.blockSignals(True)
                self.auto_install.setChecked(False)
                self.auto_install.blockSignals(False)
                return
        self._save("install_updates_automatically", enabled)

    def _save_remote(self) -> None:
        url = self.remote.text().strip()
        if url and not url.startswith("https://raw.githubusercontent.com/AoHaneX/"):
            QMessageBox.warning(
                self,
                "Catalogue distant",
                "Seuls les fichiers des dépôts AoHaneX sur raw.githubusercontent.com sont acceptés.",
            )
            return
        self.controller.set_remote_catalog(url)
        self.refresh()

    def _open(self, path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        windows.open_folder(path)

    def _export(self) -> None:
        name, _ = QFileDialog.getSaveFileName(
            self,
            "Exporter mes paramètres",
            f"reefkit-parametres-{date.today().isoformat()}.json",
            "Paramètres ReefKit (*.json)",
        )
        if not name:
            return
        problem = self.controller.export_preferences(Path(name))
        if problem:
            QMessageBox.warning(self, "Exporter mes paramètres", problem)
        else:
            QMessageBox.information(self, "Exporter mes paramètres", "Vos paramètres ont été exportés.")

    def _import(self) -> None:
        name, _ = QFileDialog.getOpenFileName(
            self, "Importer des paramètres", "", "Paramètres ReefKit (*.json);;Tous les fichiers (*)"
        )
        if not name:
            return
        try:
            plan = self.controller.prepare_import(Path(name))
        except PreferencesError as error:
            QMessageBox.warning(self, "Importer des paramètres", str(error))
            return
        notes = "\n".join(plan.ignored)
        if plan.empty:
            QMessageBox.information(
                self,
                "Importer des paramètres",
                "Ce fichier ne change aucun de vos paramètres actuels." + (f"\n\n{notes}" if notes else ""),
            )
            return
        lines = "\n".join(f"• {line}" for line in plan.changes)
        backups = self.controller.paths.home / BACKUP_FOLDER
        answer = QMessageBox.question(
            self,
            "Importer des paramètres",
            f"Cette sauvegarde va modifier :\n\n{lines}\n\n"
            + (f"{notes}\n\n" if notes else "")
            + f"Vos paramètres actuels seront d'abord enregistrés dans « {backups} ». Appliquer ?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        problem = self.controller.apply_import(plan)
        self.refresh()
        self.settings_changed.emit()
        if problem:
            QMessageBox.warning(self, "Importer des paramètres", problem)
        else:
            QMessageBox.information(self, "Importer des paramètres", "Paramètres importés.")

    def _reset(self) -> None:
        answer = QMessageBox.question(
            self,
            "Rétablir les paramètres",
            "Rétablir tous les paramètres par défaut ? Le démarrage avec Windows sera désactivé, et vos favoris, "
            "l'ordre des applications et vos choix de réglages seront effacés (« Exporter mes paramètres… » les "
            "garde d'abord). Les applications installées et leurs données, vos déblocages, vos mascottes et vos "
            "compteurs locaux ne sont pas touchés.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.controller.reset_settings()
            self.refresh()
            self.settings_changed.emit()
