# Architecture de ReefKit Launcher (V1)

## Vue d'ensemble

```
catalog.json (embarqué, cache, en ligne signé) ──► core/remote_catalog + core/catalog ──┐
                                ├─► ui/controller (QObject, thread GUI) ──► ui/main_window + pages
GitHub API ──► core/github ─────┤        │  tâches longues : ui/tasks (QThreadPool)
                core/resolver ──┤        ▼
                                └─► core/installer ─► core/downloader ─► core/archive
                                    core/detection ─► core/windows (registre, processus, version de fichier)
                                    core/storage (settings.json, state.json)   core/launching
```

Deux couches strictement séparées :

- **`core/`** : aucune dépendance à Qt, entièrement testable. Tout accès réseau passe par un `Transport` (remplacé
  par un faux dans les tests) ; tout accès système par des `Probes` injectables.
- **`ui/`** : PySide6. Le `Controller` détient l'état affiché (`AppView` par application) et ne le modifie que sur
  le thread de l'interface. Les opérations bloquantes (GitHub, téléchargements, installations, nettoyage) tournent
  dans le `QThreadPool` ; leurs résultats reviennent par des signaux en file d'attente (`ui/tasks._Relay`).

## Modules

| Module | Rôle |
| --- | --- |
| `paths.py` | Emplacements : ressources (sources ou PyInstaller `_MEIPASS`), `%LOCALAPPDATA%\ReefKit` (surchargeable par `REEFKIT_HOME`) |
| `app.py` | Point d'entrée : options (`--minimized`, `--self-test`, `--version`), journalisation, instance unique (`QLocalServer`), AppUserModelID `BlueShrimp.ReefKit` |
| `core/catalog.py` | Modèle (`AppEntry`…), validation de sécurité (chaque catalogue est entièrement vérifié avant adoption) |
| `core/remote_catalog.py` | `CatalogStore` : catalogue officiel signé en ligne → cache → embarqué ; ETag, anti-régression, mascottes vérifiées |
| `core/ed25519.py` | Signature Ed25519 (RFC 8032), bibliothèque standard seulement ; clé publique embarquée dans `remote_catalog.TRUSTED_KEYS` |
| `core/versions.py` | Comparaison avec `packaging.version` (jamais alphabétique), tags `vX.Y.Z` |
| `core/http.py` | Transport HTTPS `urllib`, hôtes GitHub uniquement, redirections contrôlées |
| `core/github.py` | API REST `releases/latest`, cache disque + ETag, 403/404/429/5xx, limite de débit, hors ligne |
| `core/resolver.py` | Fichiers à installer (convention 1 puis règles `legacy`), lecture de `SHA256SUMS.txt` et des notes |
| `core/downloader.py` | Téléchargement reprenable (`Range`), annulable, taille + SHA-256 vérifiés, espace disque |
| `core/archive.py` | Extraction ZIP sûre : pas de chemin absolu, de `..`, de lien, de doublon ; taille bornée |
| `core/installer.py` | Installation portable, mise à jour, restauration, installeur Inno Setup, verrou par application |
| `core/detection.py` | Où est vraiment l'application : état du launcher vérifié sur disque, clé de désinstallation, dossier connu |
| `core/shortcuts.py` | Raccourcis `.lnk` (bureau, menu Démarrer `…\Programs\ReefKit`) écrits par `WScript.Shell` via PowerShell, chemins passés par variables d'environnement ; `Controller.sync_start_menu` aligne le dossier sur les applications installées |
| `core/launching.py` | Lancement détaché (`Popen` sans shell, dossier de l'exécutable) |
| `core/processes.py` | Instances ouvertes : correspondance exacte du chemin de l'exécutable installé, identité PID + date de création, fermeture normale (`WM_CLOSE`) puis arrêt forcé seulement sur demande |
| `core/uninstall.py` | Désinstallation : copie portable (`Apps\<id>` vérifié, renommage atomique puis suppression) ou désinstalleur Inno Setup officiel (`unins###.exe` du dossier d'installation, journal `Logs\<id>-uninstall-*.log`) ; attend la disparition de l'entrée Windows et retire l'entrée HKCU orpheline de cet AppId si l'application a disparu |
| `core/library.py` | Statut (installation et cycle de vie), action principale, action « version de test », filtres et recherche |
| `core/tools.py` | ReefKit Tools : prompt de connexion, étapes manuelles, applications compatibles détectées (sans Qt) |
| `core/tools_cli.py` | Interroge et règle ReefKit Tools par sa CLI (sans Qt, sans shell, avec délai), diagnostic |
| `core/assistants.py` | Détection des assistants IA, connexion, réparation, déconnexion, doublons, vérification (sans Qt) |
| `core/mcp_config.py` | Modification d'une configuration JSON ou TOML : entrées nommées seulement, écriture atomique, sauvegardes |
| `core/devaccess.py` | Accès développeur : `developer.json`, `DevAccessProvider` (GitHub CLI aujourd'hui), session, droit de lecture par dépôt, choix de la release de test et de son fichier, téléchargement vérifié |
| `core/storage.py` | `Settings` et `StateStore` (JSON écrits de façon atomique ; fichier corrompu mis de côté) |
| `core/windows.py` | Registre (désinstallation, `Run`, `StartupApproved`), processus en cours, version de fichier, Explorateur |
| `ui/theme.py` | Charte Reef v0.2 (`assets/design/reef_tokens.json`) → feuille de style Qt ; extensions documentées |
| `ui/navigation.py` | Historique Retour/Suivant (sans Qt, testé) |
| `ui/controller.py` | État de l'interface, vérifications, installations, notifications, mises à jour automatiques |
| `ui/app_actions.py` | Toutes les actions sur une application (menu contextuel, confirmations, historique), partagées par l'accueil, la barre latérale et la fiche |
| `ui/tools_page.py` | Page ReefKit Tools : en-tête, connecteurs, permissions, diagnostic, options avancées |
| `ui/assistants_panel.py` | Cartes des assistants (logos lus dans les applications installées, sinon un pictogramme dessiné à l'exécution ; aucun logo de marque dans le dépôt), confirmations, connexion groupée, fenêtres de résultat, de prompt et de configuration manuelle |
| `ui/tool_panel.py` | Ligne « texte à copier » et `copy_text` (presse-papiers) |
| `ui/history_window.py`, `ui/dialogs.py` | Fenêtre « Historique des versions », dialogues de confirmation |
| `ui/main_window.py`, `sidebar.py`, `library_page.py`, `app_page.py`, `settings_page.py`, `tray.py`, `widgets.py`, `markdown_view.py` | Interface |

## Dépendances

- **PySide6-Essentials** (comme Shrimp'It et Narwhave, pas le méta-paquet) et **packaging** (comparaison des versions).
- Bibliothèque standard pour le reste (`urllib`, `zipfile`, `hashlib`, `winreg`, `ctypes`).
- Développement : pytest, ruff, PyInstaller, jsonschema (validateur du catalogue).

## Installation portable

1. Résolution des fichiers de la release (convention, sinon règle `legacy` du catalogue).
2. Empreinte attendue : `digest` GitHub de l'asset, `SHA256SUMS.txt` (lui-même vérifié par son `digest`) ou notes de
   version (releases anciennes). **Au moins une** est exigée et **toutes doivent concorder**.
3. Espace disque vérifié, téléchargement dans `Downloads\<fichier>.part`, reprise après coupure, taille et SHA-256
   contrôlés, puis renommage.
4. Extraction dans `Apps\<id>\.staging-xxxx` après inspection de toutes les entrées ; l'exécutable attendu doit exister.
5. Promotion atomique (`rename`) vers `Apps\<id>\versions\<X.Y.Z>`, enregistrement dans `state.json`.
6. La version précédente est gardée (`previous`) ; les plus anciennes sont supprimées si elles ne tournent pas.
   Le paquet téléchargé et le dossier de staging sont toujours nettoyés.

En cas d'échec à n'importe quelle étape, la version installée n'est pas touchée. **Restaurer** échange version
courante et précédente (réversible). Les données utilisateur sont hors de `Apps\` (convention 1) : aucune étape ne
peut les atteindre.

## Installeur Inno Setup

Utilisé quand l'application est déjà installée par son installeur (même AppId : mise à jour en place) ou si le
catalogue le préfère. Seule la technologie `inno-setup` est reconnue, avec **les arguments du catalogue** (jamais
d'arguments silencieux génériques) plus `/LOG=` vers `Logs\`. Codes de retour Inno traduits ; une demande
d'élévation (erreur 740) est refusée et signalée. Le résultat est vérifié par la clé de désinstallation.

## Mises à jour

- Vérification : au démarrage (si activée), toutes les 6 h, ou « Vérifier maintenant » (bibliothèque, paramètres,
  zone de notification, F5). Grâce à l'ETag, une réponse `304` ne consomme pas le quota anonyme (60 requêtes/h).
- Une nouvelle version : pastille sur l'icône, bouton « Mettre à jour », versions « 1.1.0 → 1.2.0 », notes,
  notification Windows **une seule fois par version**.
- Avant toute mise à jour, les processus en cours dans le dossier de l'application sont recherchés : si elle est
  ouverte, l'utilisateur choisit Réessayer ou Reporter ; ReefKit ne ferme jamais une application.
- Installation automatique (désactivée par défaut, confirmation à l'activation) : seulement les installations gérées
  (portable ReefKit ou Inno Setup), vérifiées, non ouvertes, non reportées ; sinon notification « reportée ».
  **Restaurer** reporte la version écartée : l'installation automatique ne la remet pas en place ; une version
  plus récente est installée normalement.
- « Réessayer » (après une erreur ou quand l'application était ouverte) relance la dernière opération demandée :
  la mise à jour publique ou la version de test.
- Une installation détectée ou choisie à la main n'est pas modifiée : la mise à jour installe une copie portable
  gérée par ReefKit, après confirmation.

## Sécurité

La mise à jour du launcher est indépendante du catalogue. Les builds Windows vérifient les releases stables de
`AoHaneX/reefkit` via le même client GitHub. Le paquet passe par les contrôles habituels de taille et de SHA-256.
Le bouton de confirmation ferme normalement ReefKit avant de démarrer le programme préparé. Une installation Inno
conserve son dossier et son mode utilisateur ou machine. En mode portable, l’extraction contrôlée se fait dans un
nouveau dossier voisin et garde l’ancien exécutable. Les exécutions depuis les sources et le bac à sable ignorent
cette mise à jour.

- Téléchargements limités aux dépôts des comptes de `ALLOWED_OWNERS` et aux URL
  `https://github.com/<dépôt>/releases/download/…` ; redirections seulement vers les hôtes GitHub.
- Catalogue officiel en ligne (dépôt `AoHaneX/reefkit-catalog`, activé par défaut) : signature Ed25519 vérifiée avec
  une clé publique embarquée, validation complète avant adoption, jamais plus ancien que la copie connue ; sinon
  dernier catalogue valide (cache) ou catalogue embarqué. Voir [CATALOGUE.md](CATALOGUE.md).
- Archives de code source jamais considérées (ce ne sont pas des assets de release) ; noms d'assets sans dossier.
- Notes de version : Markdown GitHub **sans HTML**, aucune ressource distante chargée, seuls les liens `https` ouverts.
- Aucun jeton, aucun droit d'administrateur, aucune exécution hors du dossier vérifié de l'application.
- Versions de test (voir [DEVELOPPEUR.md](DEVELOPPEUR.md)) : authentification déléguée à GitHub CLI, jamais de
  `gh auth token` ; droit `permissions.pull` demandé à GitHub par dépôt, à l'actualisation et avant chaque
  téléchargement ; mêmes propriétaires autorisés que le public ; `developer.json` local, sans jeton, jamais embarqué ;
  commandes `gh` en liste d'arguments (jamais de shell), sortie jamais affichée ni journalisée.

## Statuts et versions de test

- `AppEntry.status` (`available`, `in-development`, `planned`) vient du catalogue. Seules les applications
  `available` sont interrogées sur GitHub et installables publiquement ; les autres affichent leur fiche.
- Icônes : `widgets.desaturated()` calcule à l'affichage une version en niveaux de gris (alpha conservé, légère
  transparence) de l'icône officielle ; les fichiers ne sont jamais modifiés.
- `Controller.refresh_developer()` (au démarrage seulement si `developer.json` existe, sinon à la demande) produit un
  `DevSnapshot` ; `AppView.dev` n'est rempli que pour un accès vérifié, sinon l'interface reste publique.
- `Controller.install_dev()` revérifie tout dans le thread de travail, puis réutilise `InstallManager`
  (`install_portable` / `install_with_installer`) avec un `PackageFetcher` qui télécharge par `gh api`.
  L'installation est enregistrée avec `channel: development` et n'est jamais remplacée automatiquement.
- Limite : toutes les empreintes (digest GitHub, `SHA256SUMS.txt`, notes) sont publiées par le même compte GitHub.
  Elles protègent contre un fichier corrompu ou substitué en transit, pas contre une compromission du compte :
  les exécutables ne sont pas signés.
- Bac à sable isolé (`REEFKIT_HOME` sans `REEFKIT_SANDBOX_SYSTEM=1`) : installation portable uniquement, un
  installeur Inno Setup n'y est jamais lancé (il écrirait dans le vrai profil Windows).
- Quitter ReefKit est refusé pendant l'étape « Installation… » (installeur Inno Setup en cours ou échange des
  dossiers), qui ne peut pas être interrompue ; le téléchargement et l'extraction restent annulables.

## Outils sans interface (`kind: "tool"`)

*Décision (2026-12-21).* ReefKit Tools (dépôt `AoHaneX/ReefKit-Tools`) est un programme en ligne de commande et un
serveur MCP, sans fenêtre. Le launcher doit pouvoir l'installer et le mettre à jour comme le reste de la suite, mais
« Lancer », le raccourci du bureau, l'entrée du menu Démarrer et le suivi des instances n'ont aucun sens pour lui.
Ce n'est donc pas « une application de plus » : le catalogue gagne un champ facultatif `kind` (`"app"` par défaut,
`"tool"`), lu par `core/catalog.py` (`AppEntry.kind`, `AppEntry.is_tool`) et décrit dans `catalog.schema.json` et
`validate_catalog.py`. Toutes les entrées existantes restent des `app` sans rien changer.

- **Identique à une application portable** : résolution, téléchargement vérifié, extraction, promotion atomique,
  version précédente gardée, restauration, désinstallation (`core/uninstall.py`), vérification des mises à jour.
  Aucun code d'installation n'est propre aux outils.
- **Différent** : pas d'action principale « Lancer » ni d'action secondaire (`core/library.py`), pas de « Lancer »,
  de « Fermer » ni de « Créer un raccourci » dans les menus, `Controller.launch` et `create_shortcut` ne font rien,
  `Controller.sync_start_menu` exclut les outils (donc `prune_start_menu` retire une entrée qui existerait).
  Le balayage des processus continue : une désinstallation attend la fin d'un serveur MCP encore ouvert ; une mise à
  jour, non (voir « Chemin stable »).
- **Données** : `%LOCALAPPDATA%\ReefKit\Tools` est hors de `Apps\` ; installer, mettre à jour ou désinstaller ne
  peut pas l'atteindre (testé dans `tests/test_tools.py`).
- **Catalogue** : l'entrée `reefkit-tools` est `available` (version 1.0.0 publiée), bloc de publication complet
  (portable seulement, `ReefKitTools-v{version}-win64.zip`, `reefkit-tools.exe` à la racine).
  Icône officielle `reefkit-tools.png` (la prise).
- **Page propre (décision 2026-12-22).** ReefKit Tools est un composant transversal : il a une entrée fixe sous
  Accueil (`Sidebar.tools`, hors de la liste déplaçable, visible même non installé) et une page (`Route.tools()`,
  `ui/tools_page.py`). `Controller.library_views()` et `app_order()` l'excluent de la bibliothèque et de la barre ;
  `Route.app("reefkit-tools")` est redirigée. L'identifiant est fixé dans `core/tools.TOOL_ID` : un autre outil futur
  resterait une entrée ordinaire de la bibliothèque. Installation, mise à jour, désinstallation et menus sont inchangés.
- **Connecteurs et permissions** : lus par `connectors list --json` et `config show --json`, modifiés par
  `connectors enable|disable|read-only` et `config add-dir|remove-dir` (`core/tools_cli.py`). Le launcher n'écrit jamais
  le fichier de configuration. Chaque appel : liste d'arguments (pas de shell), délai de 40 s, dans un `TaskRunner`.
  Interrogation seulement après installation, mise à jour, changement d'une application compatible ou clic ; jamais à
  chaque ouverture. Autoriser l'écriture demande une confirmation. Dans le bac à sable, `REEFKIT_TOOLS_HOME` pointe sous
  le dossier d'essai.
- **Diagnostic** : `--version`, puis un vrai échange MCP (`initialize`, `tools/list`) avec le serveur.
- **Connexion automatique (décision 2026-12-22, remplace « le launcher ne modifie jamais la configuration d'un autre
  programme »).** Seulement sur confirmation, et seulement l'entrée `reefkit` (ou un doublon désigné à l'utilisateur).
  Un assistant = une entrée `Assistant` dans `core/assistants.py` : fichiers, indices de présence, commande officielle,
  clé de désactivation.
  - La commande officielle (`claude`, `codex`, `grok` : `mcp add` / `remove`) n'est utilisée que si c'est un `.exe`
    (un script `.cmd` passerait par un shell) ; sinon le fichier est modifié directement. Claude Desktop et Antigravity :
    fichier seulement.
  - `core/mcp_config.py` : le nouveau texte doit se relire exactement comme l'ancien plus le changement voulu, sinon
    rien n'est écrit ; en TOML, seul le bloc du serveur est réécrit. Écriture atomique, refusée si le fichier a changé
    depuis la lecture. Sauvegarde horodatée avant (10 par assistant).
  - Restaurer : fichier intact depuis → contenu exact d'avant ; modifié depuis → seules les entrées touchées par
    ReefKit sont remises.
  - Claude Desktop : chaque fichier trouvé (documenté, Microsoft Store, `Claude-Data`) est écrit ; les emplacements
    Store viennent de signalements d'utilisateurs, pas de sa documentation.
  - États : « Configuré » vient des fichiers ; « Connexion vérifiée » seulement de `claude mcp get` ou
    `grok mcp doctor`. « Redémarrage nécessaire » est la mémoire de la session, ReefKit ne surveille ni ne ferme
    aucun assistant.
  - Bac à sable et tests : profil fictif (`Environment.isolated`), jamais les configurations réelles.
- **Prompt et configuration manuelle** restent disponibles (`core/tools.py`, hors ligne).
- **Suggestions** : après une première installation (`Controller.first_install`), un bandeau au plus par session ;
  « Plus tard » = 14 jours ; la compatibilité vient de `compatibleApps`.
- **Chemin stable (décision 2026-12-21, remplace un « non » antérieur).** L'exécutable vit dans
  `Apps\<id>\versions\<X.Y.Z>\` et son chemin change à chaque mise à jour ; un assistant qui l'aurait enregistré
  casserait. Pour un outil, le launcher entretient donc une **jonction de répertoire** `%LOCALAPPDATA%\ReefKit\bin\<id>`
  qui pointe toujours sur la version courante (`core/stable_path.py`) : le point de lancement permanent est
  `…\ReefKit\bin\reefkit-tools\reefkit-tools.exe`. Une jonction ne demande aucun droit administrateur, ne copie rien
  et n'est jamais une copie périmée. Elle est créée ou déplacée après chaque installation, mise à jour ou restauration
  (`InstallManager.sync_stable_path`), réparée au démarrage du launcher (`Controller.heal_stable_paths`) et retirée à la
  désinstallation (`rmdir`, la cible n'est pas touchée). Seule une jonction est remplacée ou supprimée, jamais un vrai
  dossier. Elle est hors de `Apps\<id>`, donc la garde de la désinstallation contre les liens reste intacte. La fiche
  donne ce chemin (`Controller.launch_point`) et se rabat sur le chemin réel si la jonction est absente ou fausse.
  Limite : une jonction ne se remplace pas de façon atomique, un client qui démarre à cet instant précis échoue une fois.
- **Mise à jour automatique.** Le chemin ne changeant plus, la mise à jour automatique s'applique aux outils. Un serveur
  MCP qu'un assistant garde ouvert ne la bloque pas : la nouvelle version est un nouveau dossier, l'ancienne reste
  (version précédente conservée, jamais supprimée tant qu'elle tourne) ; la session ouverte continue sur l'ancienne,
  la suivante démarre sur la nouvelle. La désinstallation attend toujours la fin du serveur.

## Charte graphique

La charte appliquée est celle de toute la suite, le **Reef Design System v0.2** (son fichier `design-tokens.json`,
copié tel quel dans `assets/design/reef_tokens.json`, identique à celui de Narwhave). Les valeurs absentes du fichier
officiel (boutons destructifs, texte sombre du bouton principal, filet métal) sont listées avec leur provenance dans
`ui/theme.py` (`EXTENSIONS`). Manta Layers utilise encore la palette v0.1 : divergence à arbitrer dans `reef-design`.

Ressources reprises (même auteur) : mascottes officielles réduites en 256 px (`assets/apps/`), fond océan de Narwhave,
effets au clic sur la mascotte de la fiche (`ui/mascot_effects.py`, `assets/mascots/` : quatre poings et le bruit de
coup d'OctoTap, horloge animée de JellyTimer et son tic-tac à 60 % de volume déjà appliqué, car `winsound` n'a pas de
réglage de volume ; animation « changement de couleurs » de CoralPick fournie par l'auteur le 2026-12-26 (GIF de 84 images recalé sur la hauteur de l'icône, WebP de 42 images en 256 px) ; les sons sont libres de droits, le tic-tac est une synthèse CC0 de JellyTimer),
icônes Accueil et Paramètres de Shrimp'It, police Chakra Petch (SIL OFL, licence jointe).
**Logo officiel** (vague et corail, fourni le 2026-12-23) : `assets/brand/reefkit-logo.png` (512 px, haut de la barre
latérale), `assets/brand/reefkit.png` (256 px, fenêtre et zone de notification) et `packaging/reefkit.ico` (16 à 256 px).
Image fournie sur fond transparent, seulement redimensionnée.

## Évolutions préparées

- **Canal bêta** : `GitHubClient.fetch_latest(repo, "beta")` lit `/releases` et retient la plus haute version
  préversions comprises ; il suffira d'autoriser `beta` dans le schéma et dans `catalog.SUPPORTED_CHANNELS`,
  puis d'ajouter un réglage.
- **Nouvelle application** : une entrée de catalogue + un PNG, sans code (voir [CATALOGUE.md](CATALOGUE.md)).
- **`PATH` pour les outils** : pour taper `reefkit-tools` dans un terminal ; le chemin stable
  `…\ReefKit\bin\<id>` suffirait à l'ajouter (voir « Outils sans interface »).

## Limitations connues (V1)

- Le catalogue officiel en ligne reste lisible même sans compte, mais une application ajoutée à distance puis retirée
  alors qu'elle est installée n'est conservée dans la bibliothèque que jusqu'au redémarrage de ReefKit (le catalogue
  embarqué, lui, garde ses applications installées). Un catalogue en ligne ne peut pas encore ajouter un nouveau
  propriétaire GitHub autorisé : `ALLOWED_OWNERS` reste dans le code du launcher.
- Narwhave est affichée « En développement » (sans téléchargement public) tant que sa première release n'est pas
  publiée ; de même pour SquidLink (dépôt privé, aucune release). Aucune application du catalogue n'est
  « À venir » pour l'instant ; les tests en ajoutent une fictive (`future-app`) pour couvrir ce statut.
- Versions de test : GitHub CLI est requis (pas encore de GitHub App) ; la confirmation précède le téléchargement
  (l'installeur vérifié est ensuite lancé sans seconde question) ; pas de pause automatique entre deux appareils
  partageant une session.
- Désinstallation limitée aux copies que ReefKit gère (portable ou Inno Setup avec clé de désinstallation) ; une
  copie « détectée » ou « choisie à la main » se désinstalle depuis Paramètres Windows.
- Instances ouvertes : seuls les processus dont l'exécutable est exactement celui de l'installation détectée sont
  comptés ; une application qui délègue sa fenêtre à un processus enfant d'un autre exécutable ne peut être fermée
  que par son processus principal. Balayage léger toutes les 3 s fenêtre visible (30 s sinon), dans un thread de travail.
- Historique des versions : 100 releases au plus (une page de l'API GitHub), lu sans jeton : rien pour un dépôt privé.
- Une installation sans clé de désinstallation ni information de version (`detected`, `manual`) n'affiche une mise à
  jour que si l'exécutable porte une `FileVersion` lisible.
- Un installeur qui exigerait l'élévation est refusé plutôt que relancé en administrateur.
- Le quota anonyme de l'API GitHub (60 requêtes/h par adresse IP) suffit largement pour quelques applications, mais
  pas pour des vérifications en rafale ; le launcher se met en pause jusqu'à la réinitialisation indiquée par GitHub.
- La charte v0.2 est encore « pending-user-validation ».
