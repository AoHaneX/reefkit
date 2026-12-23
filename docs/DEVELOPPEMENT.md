# Développement, tests et compilation

## Environnement

Python 3.13 (3.12 minimum), Windows 10/11 x64.

```powershell
git clone https://github.com/AoHaneX/reefkit.git
cd reefkit
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -e .[dev]
```

Versions validées le 2026-11-08 : PySide6-Essentials 6.12.0, packaging 26.3, pytest 9.2.0, ruff 0.17.4,
PyInstaller 6.22.3, Inno Setup 6.

Lancer depuis les sources avec le vrai profil : double-cliquer sur `Lancer-ReefKit.bat` (sans console, avec
`src\` en tête du `PYTHONPATH`, donc insensible au renommage du dossier), ou
`.venv\Scripts\python -m reefkit_launcher` pour voir la console.

## Tester en local (bac à sable)

Double-cliquer sur `Tester-ReefKit.bat`, ou :

```powershell
.\scripts\run_local.ps1                            # depuis les sources
.\scripts\run_local.ps1 -Fresh                     # bac à sable remis à zéro
.\scripts\run_local.ps1 -SimulateUpdate shrimpit   # simule une ancienne version installée
.\scripts\run_local.ps1 -Exe                       # build dist\ReefKit\ReefKit.exe
.\scripts\run_local.ps1 -Minimized                 # démarrage dans la zone de notification
.\scripts\run_local.ps1 -WithSystemApps            # voit aussi les vraies installations du PC
```

Les options se passent aussi au `.bat` (`Tester-ReefKit.bat -Fresh`). Le script crée `.venv` au besoin et
réinstalle le package si l'installation éditable pointe ailleurs (dossier renommé).

- **Données** : tout va dans `.sandbox\` (ignoré par Git) via `REEFKIT_HOME`. Le vrai profil
  `%LOCALAPPDATA%\ReefKit` n'est ni lu ni créé. Le titre de la fenêtre indique « bac à sable » et l'instance
  unique est distincte : le bac à sable peut tourner à côté du ReefKit installé.
- **Isolation** : par défaut (`REEFKIT_SANDBOX_SYSTEM` absent), les applications déjà installées sur le PC sont
  reconnues comme installées mais en **lecture seule** : on peut les lancer et voir leur version et leur historique ;
  « Mettre à jour » installe une copie portable séparée dans `.sandbox\Apps\` après confirmation ; « Désinstaller »
  est désactivé. Rien ne peut modifier, écraser ni désinstaller une vraie installation, et l'installeur Windows d'une
  application n'est jamais lancé depuis le bac à sable.
- **Simuler une mise à jour** : après avoir installé une application dans le bac à sable,
  `-SimulateUpdate <id>` lui attribue la version `0.0.1` (fichiers inchangés) et efface ses marques « déjà
  notifiée / vue / reportée ». Au lancement, la vérification propose la mise à jour avec pastille et notification.
  Seule une copie portable du bac à sable peut être simulée (`scripts/sandbox_state.py`).
- **`-WithSystemApps`** : pour les scénarios de détection et de mise à jour par l'installeur Inno Setup. Ces
  actions portent alors sur les vraies installations.
- **Hors bac à sable** : l'option « Lancer au démarrage » écrit la vraie entrée `HKCU\…\Run` ; la désactiver
  avant de quitter. Le journal est dans `.sandbox\Logs\reefkit.log`.

## Vérifications

Les mêmes contrôles (sauf `--repos`) tournent sur GitHub Actions à chaque pull request et sur `main`
(`.github/workflows/checks.yml`, Windows, Python 3.13).

```powershell
$env:QT_QPA_PLATFORM = "offscreen"     # tests d'interface sans fenêtre
.venv\Scripts\python -m pytest
.venv\Scripts\python -m ruff check src tests packaging scripts validate_catalog.py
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
.\scripts\build_windows.ps1            # tests + lint + PyInstaller + licences + auto-test + ZIP + installeur + notes
.\scripts\build_windows.ps1 -SkipTests -SkipInstaller
.\scripts\build_windows.ps1 -Tag v1.0.0   # vérifie aussi que le tag correspond à la version du code
```

Le dossier `release\` est vidé, puis reçoit `ReefKit-vX.Y.Z-win64.zip` (exécutable à la racine),
`ReefKit-vX.Y.Z-setup.exe` (Inno Setup, utilisateur courant, sans droits d'administrateur), `SHA256SUMS.txt` et
`release-notes.md` (tirées de la section `## X.Y.Z` de `CHANGELOG.md`). Ces noms suivent la
convention de release ReefKit (décrite en tête de [`packaging/reefkit_release.py`](../packaging/reefkit_release.py)) : `packaging/reefkit_release.py` et
`tests/test_reefkit_release.py` sont **identiques** dans chaque dépôt ReefKit (modifier une copie, puis recopier) ;
ce qui est propre à ReefKit est dans `packaging/release.json`. Les textes de licence des composants embarqués sont
copiés dans `licenses\` par `packaging/collect_licenses.py` (voir `THIRD_PARTY_NOTICES.md`) ; les versions de build
sont figées dans `packaging/requirements-build.txt`.

- `packaging/reefkit.spec` : un dossier, sans console, ressources et `catalog.json` embarqués sous
  `_internal\reefkit_launcher\`, informations de version Windows.
- `packaging/reefkit.iss` : AppId `{7FC9E222-77EC-40C3-B5AC-4D40F7765988}` (**ne jamais le changer**) ; la
  désinstallation retire l'entrée « démarrage avec Windows » mais conserve `%LOCALAPPDATA%\ReefKit`. La page
  « Applications à installer » (première installation seulement) écrit une valeur `Install-<id>` (`InstallTools` pour
  ReefKit Tools) sous `HKCU\Software\BlueShrimp\ReefKit`, que le launcher lit puis efface à son démarrage. Sa liste
  et ses tailles approximatives sont écrites dans le script ; un test les compare à `catalog.json`.
- Logo : `assets/brand/reefkit-logo.png`, `assets/brand/reefkit.png` et `packaging/reefkit.ico`, tirés du logo officiel.
- `ReefKit.exe --self-test` vérifie, sans fenêtre ni réseau, que le catalogue et les ressources sont lisibles.

## Version du launcher

`src/reefkit_launcher/__init__.py:__version__`, au format `MAJOR.MINOR.PATCH` (tag `vX.Y.Z`), comme les
applications de la suite.

## Publier une release

1. Sur une branche : renommer `## [Non publié]` de `CHANGELOG.md` en `## [X.Y.Z] - AAAA-MM-JJ` et mettre la même
   version dans `__version__` ; PR, puis fusion sur `main`.
2. Poser le tag sur ce commit et le pousser : `git tag vX.Y.Z <commit>`, puis `git push origin vX.Y.Z`.
3. Le workflow `Windows release` refait les vérifications, construit, installe puis désinstalle l'installeur, et crée
   un **brouillon** de release avec le ZIP, l'installeur, `SHA256SUMS.txt` et les notes. Une release déjà publiée
   n'est jamais modifiée.
4. Relire le brouillon sur GitHub, puis le publier à la main.

## Conventions

- Commentaires et docstrings en anglais ; interface en français.
- Messages de commit en anglais : `feat|fix|chore: phrase`.
- Les journaux sont des lignes `événement clé=valeur` dans `%LOCALAPPDATA%\ReefKit\Logs\reefkit.log` (rotation 1 Mo × 3).
