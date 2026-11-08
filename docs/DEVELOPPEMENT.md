# Développement, tests et compilation

## Environnement

Python 3.13 (3.12 minimum), Windows 10/11 x64.

```powershell
cd Reefkit\riftkit
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -e .[dev]
```

Versions validées le 2026-11-08 : PySide6-Essentials 6.12.0, packaging 26.3, pytest 9.2.0, ruff 0.17.4,
PyInstaller 6.22.3, Inno Setup 6.

Lancer depuis les sources : `.venv\Scripts\python -m riftkit_launcher`. Pour ne pas toucher à son vrai profil,
définir `RIFTKIT_HOME` vers un dossier de test avant le lancement.

## Vérifications

```powershell
$env:QT_QPA_PLATFORM = "offscreen"     # tests d'interface sans fenêtre
.venv\Scripts\python -m pytest
.venv\Scripts\python -m ruff check src tests packaging validate_catalog.py
.venv\Scripts\python -m ruff format --check src tests packaging
.venv\Scripts\python validate_catalog.py --repos ..\apps
```

Les tests n'accèdent jamais au réseau (`tests/conftest.py:FakeTransport`) et n'installent aucune vraie application.
Ils couvrent : catalogue, réponses GitHub (ETag, 403/404/429/5xx, hors ligne), versions, résolution des fichiers,
téléchargements (reprise, annulation, intégrité), extraction ZIP dangereuse, installation, échec, restauration,
installeur Inno Setup simulé, détection, réglages, historique de navigation, filtres, et un parcours complet par
le contrôleur Qt (`tests/test_ui_controller.py`).

## Compiler

```powershell
.\scripts\build_windows.ps1            # tests + lint + PyInstaller + auto-test + ZIP + installeur + SHA256SUMS.txt
.\scripts\build_windows.ps1 -SkipTests -SkipInstaller
```

Résultat dans `release\` : `RiftKit-vX.Y.Z-win64.zip` (exécutable à la racine), `RiftKit-vX.Y.Z-setup.exe`
(Inno Setup, utilisateur courant, sans droits d'administrateur), `SHA256SUMS.txt`. Ces noms suivent la
[convention de release ReefKit](../../docs/conventions-releases.md), pour que le launcher puisse un jour figurer
dans son propre catalogue.

- `packaging/riftkit.spec` : un dossier, sans console, ressources et `catalog.json` embarqués sous
  `_internal\riftkit_launcher\`, informations de version Windows.
- `packaging/riftkit.iss` : AppId `{7FC9E222-77EC-40C3-B5AC-4D40F7765988}` (**ne jamais le changer**) ; la
  désinstallation retire l'entrée « démarrage avec Windows » mais conserve `%LOCALAPPDATA%\RiftKit`.
- `packaging/make_icon.py` régénère l'icône provisoire (`riftkit.ico` et `assets/brand/riftkit.png`).
- `RiftKit.exe --self-test` vérifie, sans fenêtre ni réseau, que le catalogue et les ressources sont lisibles.

## Version du launcher

`src/riftkit_launcher/__init__.py:__version__`, au format `MAJOR.MINOR.PATCH` (tag `vX.Y.Z`), comme les
applications de la suite.

## Conventions

- Commentaires et docstrings en anglais ; interface en français.
- Messages de commit en anglais : `feat|fix|chore|docs: phrase`.
- Les journaux sont des lignes `événement clé=valeur` dans `%LOCALAPPDATA%\RiftKit\Logs\riftkit.log` (rotation 1 Mo × 3).
