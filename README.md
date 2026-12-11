# ReefKit

[![Checks](https://github.com/AoHaneX/reefkit/actions/workflows/checks.yml/badge.svg)](https://github.com/AoHaneX/reefkit/actions/workflows/checks.yml)

ReefKit, c'est la bibliothèque qui regroupe toutes les applications **BlueShrimp** au même endroit : Shrimp'It,
Manta Layers, et bientôt Narwhave et SquidLink. Un peu comme un launcher de jeux, mais pour des outils.

Vous choisissez une application, vous cliquez sur **Installer**, et ReefKit s'occupe du reste : il télécharge la
dernière version publiée sur GitHub, vérifie qu'elle n'a pas été abîmée en route, l'installe, puis vous prévient
quand une mise à jour sort. Pas de compte, pas de serveur, pas de droits d'administrateur.

![La bibliothèque de ReefKit : Manta Layers, Narwhave, Shrimp'It et SquidLink](docs/images/bibliotheque.png)

## Installer ReefKit

Il vous faut Windows 10 ou 11 en 64 bits. Python n'est pas nécessaire : tout est inclus.

Rendez-vous sur la [page des releases](https://github.com/AoHaneX/reefkit/releases/latest) et choisissez l'une des
deux versions :

| Fichier | Pour qui |
| --- | --- |
| `ReefKit-vX.Y.Z-setup.exe` | **L'installeur**, le plus simple. ReefKit s'ajoute au menu Démarrer (et au bureau si vous le souhaitez), se met à jour en relançant un installeur plus récent et se désinstalle depuis Paramètres Windows › Applications. |
| `ReefKit-vX.Y.Z-win64.zip` | **La version portable**, sans installation. Extrayez toute l'archive dans un dossier vide, puis lancez `ReefKit.exe`. Gardez le dossier `_internal` à côté de l'exécutable. Pour mettre à jour, remplacez simplement le dossier. |

L'installeur fonctionne pour votre seul compte Windows : il ne demande jamais de droits d'administrateur.

> **Windows affiche « Windows a protégé votre ordinateur » ?** C'est normal : ReefKit n'est pas signé
> numériquement. Cliquez sur **Informations complémentaires**, puis sur **Exécuter quand même**.

Vous voulez vérifier que le fichier téléchargé est intact ? Comparez son empreinte avec celle du fichier
`SHA256SUMS.txt` de la release :

```powershell
Get-FileHash .\ReefKit-v1.0.0-setup.exe -Algorithm SHA256
```

## Prise en main

### La bibliothèque

Au démarrage, ReefKit affiche toutes les applications de la suite. Le badge sous chaque mascotte indique où vous en
êtes : **Non installée**, **À jour**, **Mise à jour disponible**… Les applications encore **en développement**
apparaissent en gris : vous pouvez consulter leur fiche, mais pas encore les installer.

Les filtres **Toutes / Installées / Non installées** et la barre de recherche aident à s'y retrouver. La barre de
gauche donne un accès direct à chaque application ; une pastille y signale les mises à jour. Les flèches en haut
(ou Alt+← / Alt+→, ou les boutons latéraux de la souris) permettent de revenir en arrière, comme dans un navigateur.

### Installer une application

Cliquez sur une application pour ouvrir sa fiche, puis sur **Installer**.

![La fiche de Manta Layers, prête à être installée](docs/images/fiche-a-installer.png)

ReefKit télécharge la dernière version, vérifie son empreinte SHA-256 et l'installe dans votre dossier utilisateur
(`%LOCALAPPDATA%\ReefKit\Apps`). La fiche affiche aussi la taille du téléchargement et les nouveautés de la version.

Si l'application est déjà installée sur votre PC (avec son propre installeur), ReefKit la reconnaît tout seul. Sinon,
**Choisir l'exécutable…** permet de lui indiquer où elle se trouve.

### Lancer, mettre à jour, fermer

Une fois l'application installée, le bouton principal devient **Lancer**.

![La fiche de Shrimp'It installée : version, emplacement et nouveautés](docs/images/fiche-application.png)

- **Mises à jour** : ReefKit vérifie au démarrage puis toutes les 6 heures. Quand une nouvelle version sort, vous
  recevez une notification et le bouton devient **Mettre à jour**. Une mise à jour n'est jamais installée pendant
  que l'application est ouverte, et vos données (préférences, projets, historique) sont toujours conservées.
- **Revenir en arrière** : si ReefKit a installé l'application en version portable, la version précédente est
  gardée après une mise à jour. Le bouton **Restaurer la version…** de la fiche la remet en place en un clic.
- **Fermer l'application** : quand elle est ouverte, une croix apparaît à côté de **Lancer**. ReefKit lui demande de
  se fermer normalement, comme si vous cliquiez sur sa croix, et vous laisse enregistrer votre travail. Il ne force la
  fermeture qu'après une seconde confirmation de votre part.

### Le menu « ⋯ » et le clic droit

Le bouton **⋯** de la fiche, comme le clic droit sur une application (dans la bibliothèque ou la barre de gauche),
regroupe les autres actions :

- ouvrir le dossier d'installation ;
- créer un raccourci sur le bureau (les applications installées par ReefKit ont déjà une entrée dans le menu
  Démarrer : tapez leur nom dans la recherche Windows, sans passer par ReefKit) ;
- voir l'application sur GitHub ;
- consulter l'**historique des versions** ;
- **désinstaller**. Vos données sont conservées : seule l'application est retirée.

Vous pouvez aussi réorganiser la barre de gauche par glisser-déposer ; l'ordre est mémorisé.

![L'historique des versions de Shrimp'It, avec les notes de chaque version](docs/images/historique.png)

### Les paramètres

La roue crantée en bas à gauche ouvre les paramètres :

- lancer ReefKit au démarrage de Windows, éventuellement réduit dans la zone de notification ;
- choisir si la croix de la fenêtre quitte ReefKit ou le garde dans la zone de notification ;
- rechercher et installer automatiquement les mises à jour. L'installation automatique est désactivée par défaut ;
  activée, elle ne concerne que les applications installées par ReefKit, et jamais pendant leur utilisation ;
- ouvrir le dossier des applications ou nettoyer le cache des téléchargements.

![Les paramètres : démarrage, mises à jour et stockage](docs/images/parametres.png)

## Où sont mes données ?

Presque tout ce que ReefKit écrit se trouve dans `%LOCALAPPDATA%\ReefKit` : les applications installées en version portable
(`Apps`), le cache, les journaux, vos réglages (`settings.json`) et l'état des installations (`state.json`).

Les données de chaque application (projets, préférences, historique) sont rangées ailleurs, par l'application
elle-même. ReefKit n'y touche jamais, même quand il désinstalle une application.

Seule exception : une entrée par application dans le menu Démarrer (`%APPDATA%\Microsoft\Windows\Start Menu\Programs\ReefKit`),
retirée quand l'application est désinstallée par ReefKit.

Désinstaller ReefKit retire le launcher et son entrée « démarrage avec Windows », mais garde
`%LOCALAPPDATA%\ReefKit` et les applications qu'il a installées. Supprimez ce dossier vous-même si vous voulez
repartir de zéro.

## Questions fréquentes

**Faut-il un compte GitHub ?** Non. ReefKit lit les releases publiques de GitHub, sans connexion ni jeton.

**Et sans connexion Internet ?** Les applications installées se lancent normalement. ReefKit affiche les dernières
informations connues et vérifiera les mises à jour au retour du réseau.

**Est-ce que ReefKit peut installer n'importe quoi ?** Non. Il ne télécharge que depuis les dépôts GitHub de
BlueShrimp listés dans son catalogue, et refuse tout fichier dont l'empreinte ne correspond pas à celle publiée.

**Quelque chose ne marche pas ?** Le journal de ReefKit se trouve dans `%LOCALAPPDATA%\ReefKit\Logs\reefkit.log`.
Vous pouvez ouvrir une issue sur ce dépôt en le joignant.

## Pour les développeurs

ReefKit est écrit en Python 3.13 avec PySide6 (Qt 6).

```powershell
git clone https://github.com/AoHaneX/reefkit.git
cd reefkit
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -e .[dev]
.venv\Scripts\python -m reefkit_launcher
```

- `Lancer-ReefKit.bat` démarre ReefKit depuis les sources, avec votre vrai profil.
- `Tester-ReefKit.bat` le démarre dans un bac à sable isolé (`.sandbox\`), sans toucher à votre profil ni aux
  applications déjà installées sur le PC.
- Vérifications : `.venv\Scripts\python -m pytest`, puis `.venv\Scripts\python -m ruff check src tests packaging scripts`.
- Build Windows (exécutable, ZIP portable, installeur, empreintes et notes de release) :
  `.\scripts\build_windows.ps1`.

Documentation détaillée :

- [Architecture et fonctionnement](docs/ARCHITECTURE.md) : modules, installations et mises à jour, sécurité,
  limites connues.
- [Catalogue des applications](docs/CATALOGUE.md) : format, ajout d'une application, releases attendues.
- [Développement, compilation et publication d'une release](docs/DEVELOPPEMENT.md).
- [Versions de test pour les testeurs](docs/DEVELOPPEUR.md).
- [Tests manuels sous Windows](docs/TESTS-MANUELS.md).
- [Journal des modifications](CHANGELOG.md).

## Licence

Le code de ReefKit est distribué sous [licence MIT](LICENSE). Le logo de ReefKit, les mascottes des applications,
les icônes et le fond sont réservés : voir [LICENSE](LICENSE). Les composants tiers (Qt, PySide6, Python,
PyInstaller, police Chakra Petch…) gardent leur propre licence : voir [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
