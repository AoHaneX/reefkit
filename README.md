# ReefKit Launcher

Bibliothèque Windows des applications **ReefKit** (Shrimp'It, Manta Layers, Narwhave, SquidLink…) : découverte, installation,
lancement et mises à jour depuis les **GitHub Releases** publiques, sans serveur, sans compte et sans jeton GitHub.

- Grille d'applications façon bibliothèque de jeux, avec filtres **Toutes / Installées / Non installées** et
  recherche.
- Fiche par application : version installée et dernière version, taille, statut, notes de version (Markdown sûr),
  lien vers le dépôt, bouton principal selon l'état (Installer, Lancer, Mettre à jour, Annuler, Réessayer).
- Barre latérale : accueil, une icône par application avec pastille de mise à jour, paramètres, **Retour / Suivant**
  avec un véritable historique (aussi Alt+←/→ et les boutons latéraux de la souris).
- Installation **portable** (ZIP vérifié, extrait dans `%LOCALAPPDATA%\ReefKit\Apps\<id>\versions\<X.Y.Z>`) ou par
  l'**installeur Inno Setup** de la release. Version précédente conservée et restaurable.
- Détection des installations existantes (clé de désinstallation Windows, dossier connu) et choix manuel d'un exécutable.
- Mises à jour : vérification au démarrage, toutes les 6 h et à la demande ; installation automatique facultative
  (désactivée par défaut), jamais pendant l'utilisation de l'application.
- Démarrage avec Windows (clé `Run` de l'utilisateur), zone de notification, instance unique, fonctionnement hors ligne.

Charte graphique : **Reef Design System v0.2** (copie exacte de `design-tokens.json`, la même que Narwhave), police
Chakra Petch, mascottes officielles des applications.

## Démarrage rapide (sources)

```powershell
cd Reefkit\reefkit
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -e .[dev]
.venv\Scripts\python -m reefkit_launcher
```

**Lancer ReefKit** (vrai profil `%LOCALAPPDATA%\ReefKit`, sans console) : double-cliquer sur `Lancer-ReefKit.bat`.

**Gestion des applications** : clic droit sur une application (accueil ou barre latérale) pour Lancer, Installer,
Mettre à jour, consulter l'Historique des versions ou Désinstaller ; ordre de la barre latérale réglable par
glisser-déposer (conservé) ; sur la fiche, une croix à côté de « Lancer » ferme toutes les instances ouvertes,
et « Historique des versions » affiche les notes de chaque version.

**Applications à venir et versions de test** : la bibliothèque montre aussi les applications en développement et
prévues (grisées, fiche consultable). Un testeur autorisé peut installer des versions de test depuis un dépôt GitHub
privé, via GitHub CLI et un `developer.json` local : voir [docs/DEVELOPPEUR.md](docs/DEVELOPPEUR.md).

**Tester sans toucher au vrai profil** : double-cliquer sur `Tester-ReefKit.bat` (ou `.\scripts\run_local.ps1`).
ReefKit démarre dans un bac à sable isolé (`.sandbox\`) où les applications déjà installées sur le PC sont reconnues mais
en lecture seule (jamais mises à jour ni désinstallées) ;
options `-Fresh`, `-SimulateUpdate <id>`, `-Exe`, `-WithSystemApps` : voir
[docs/DEVELOPPEMENT.md](docs/DEVELOPPEMENT.md#tester-en-local-bac-à-sable).

Tests et lint : `.venv\Scripts\python -m pytest` puis `.venv\Scripts\python -m ruff check src tests packaging scripts`.
Build Windows (exécutable autonome, ZIP portable, installeur) : `.\scripts\build_windows.ps1`.

## Arborescence

| Chemin | Rôle |
| --- | --- |
| `catalog.json`, `catalog.schema.json`, `validate_catalog.py` | Catalogue des applications, son schéma, son validateur ([docs/CATALOGUE.md](docs/CATALOGUE.md)) |
| `src/reefkit_launcher/core/` | Logique métier sans Qt : catalogue, GitHub, versions, téléchargement, installation, détection |
| `src/reefkit_launcher/ui/` | Interface PySide6 : fenêtre, pages, barre latérale, zone de notification, thème |
| `src/reefkit_launcher/assets/` | Jetons de la charte, police, mascottes, fond, icônes |
| `tests/` | Tests pytest (réseau simulé, aucune vraie installation) |
| `packaging/`, `scripts/` | PyInstaller, Inno Setup, icône, script de build |
| `docs/` | Architecture, catalogue, développement, tests manuels |

## Documentation

- [Architecture et fonctionnement](docs/ARCHITECTURE.md) : modules, dépendances, installations et mises à jour,
  sécurité, limitations connues.
- [Catalogue](docs/CATALOGUE.md) : format, ajout d'une application, releases attendues, versionnement.
- [Développement et compilation](docs/DEVELOPPEMENT.md).
- [Tests manuels sous Windows](docs/TESTS-MANUELS.md).

## Données sur le PC

Tout ce que le launcher écrit est sous `%LOCALAPPDATA%\ReefKit\` (`Apps`, `Cache`, `Downloads`, `Logs`,
`settings.json`, `state.json`). Les données des applications (préférences, projets, historiques) vivent ailleurs,
selon la convention de release ReefKit, et ne sont jamais supprimées par ReefKit.
