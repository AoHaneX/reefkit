# ReefKit

[![Checks](https://github.com/AoHaneX/reefkit/actions/workflows/checks.yml/badge.svg)](https://github.com/AoHaneX/reefkit/actions/workflows/checks.yml)

ReefKit, c'est la bibliothèque qui regroupe toutes les applications **BlueShrimp** au même endroit : Shrimp'It,
Manta Layers, CoralPick, et bientôt OctoTap, JellyTimer, Narwhave et SquidLink. Un peu comme un launcher de jeux, mais pour des outils.

Vous choisissez une application, vous cliquez sur **Installer**, et ReefKit s'occupe du reste : il télécharge la
dernière version publiée sur GitHub, vérifie qu'elle n'a pas été abîmée en route, l'installe, puis vous prévient
quand une mise à jour sort. Pas de compte, pas de serveur, pas de droits d'administrateur.

![La bibliothèque de ReefKit : CoralPick, Manta Layers, Narwhave, Shrimp'It et SquidLink](docs/images/bibliotheque.png)

## Installer ReefKit

Il vous faut Windows 10 ou 11 en 64 bits. Python n'est pas nécessaire : tout est inclus.

Rendez-vous sur la [page des releases](https://github.com/AoHaneX/reefkit/releases/latest) et choisissez l'une des
deux versions :

| Fichier | Pour qui |
| --- | --- |
| `ReefKit-vX.Y.Z-setup.exe` | **L'installeur** ajoute ReefKit au menu Démarrer et, si vous le souhaitez, au bureau. Pour le désinstaller, ouvrez Paramètres Windows › Applications. |
| `ReefKit-vX.Y.Z-win64.zip` | **La version portable** se lance avec `ReefKit.exe` après extraction de toute l’archive dans un dossier vide. Gardez le dossier `_internal` à côté de l’exécutable. |

L'installeur fonctionne pour votre seul compte Windows : il ne demande jamais de droits d'administrateur.

À la première installation, il propose aussi les applications à installer avec ReefKit (Shrimp'It, Manta Layers,
CoralPick, et ReefKit Tools, coché par défaut). Il ne télécharge rien lui-même : ReefKit le fait à son premier
lancement, avec ses vérifications habituelles. Installation sans interface : `/COMPONENTS="shrimpit,coralpick"`
choisit la liste (`shrimpit`, `mantalayers`, `coralpick`, `reefkittools`), `/COMPONENTS="!reefkittools"` n'installe
rien de plus.

> **Windows affiche « Windows a protégé votre ordinateur » ?** C'est normal : ReefKit n'est pas signé
> numériquement. Cliquez sur **Informations complémentaires**, puis sur **Exécuter quand même**.

Vous voulez vérifier que le fichier téléchargé est intact ? Comparez son empreinte avec celle du fichier
`SHA256SUMS.txt` de la release :

```powershell
Get-FileHash .\ReefKit-v1.0.0-setup.exe -Algorithm SHA256
```

### Mettre à jour ReefKit

À partir de la v1.0.2, ReefKit vérifie sa propre version au démarrage et toutes les six heures si les vérifications
automatiques sont activées. **Vérifier maintenant** lance aussi la recherche. Quand une nouvelle version est
disponible, cliquez sur **Télécharger ReefKit**, puis sur **Installer** ou **Ouvrir la version portable**.
L’installeur met à jour le dossier d’installation sur place. La version portable extrait la nouvelle copie
dans un dossier voisin `ReefKit-vX.Y.Z`. Utilisez le `ReefKit.exe` de ce dossier à vos prochains lancements.

La v1.0.0 et la v1.0.1 ne se vérifient pas elles-mêmes : pour les quitter, téléchargez l’installeur ou le ZIP depuis la
[dernière release](https://github.com/AoHaneX/reefkit/releases/latest). Vos applications et réglages sont conservés.

## Prise en main

### La bibliothèque

Au démarrage, ReefKit affiche toutes les applications de la suite. Le badge sous chaque mascotte indique où vous en
êtes : **Non installée**, **À jour**, **Mise à jour disponible**… Les applications encore **en développement**
apparaissent en gris : vous pouvez consulter leur fiche, mais pas encore les installer.

Les filtres **Toutes / Installées / Non installées / Favoris** et la barre de recherche aident à s'y retrouver. La
barre de gauche donne un accès direct à chaque application. Les flèches en haut (ou Alt+← / Alt+→, ou les boutons
latéraux de la souris) permettent de revenir en arrière, comme dans un navigateur.

- **Favoris** : l'étoile d'une tuile ou d'une fiche met l'application en favori (installée ou non, et le favori
  survit à une désinstallation) ; « Favoris en premier » les place avant les autres. Dans la zone de notification, le
  sous-menu **Lancer** liste les favoris installés et en lance un d'un clic.
- **Pastilles** : une pastille cyan signale une mise à jour disponible, une pastille **bleue** une nouveauté (une
  nouvelle application, une version plus récente que celle que vous avez vue, ou une note du catalogue). Ouvrir la
  fiche efface la bleue ; elle n'ouvre, ne télécharge et n'installe rien.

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
- **Installer une autre version** : dans l'historique des versions (menu « ⋯ »), **Installer cette version** installe
  une version publiée compatible, même plus ancienne, avec la même vérification d'empreinte que pour une mise à jour.
  Une version plus ancienne demande une confirmation, et la plus récente n'est pas réinstallée dans votre dos
  (**Mettre à jour** la remet quand vous voulez). C'est impossible pour une copie du PC que ReefKit ne gère pas, une
  application ouverte ou une version dont aucune empreinte de confiance n'est publiée.
- **Réparer** : le menu « ⋯ » d'une application installée par ReefKit propose **Réparer**. ReefKit télécharge de nouveau
  le paquet officiel de la version installée, vérifie son empreinte puis le compare fichier par fichier : si rien n'est
  abîmé ni manquant, rien ne change ; sinon le dossier de la version est remplacé par une copie neuve (une copie posée
  par l'installeur Windows repasse par l'installeur officiel). Vos données et les fichiers que vous avez ajoutés dans
  le dossier de l'application sont conservés ; un fichier de ce dossier qui porte le nom d'un fichier officiel est
  remplacé par l'officiel.
- **Fermer l'application** : quand elle est ouverte, une croix apparaît à côté de **Lancer**. ReefKit lui demande de
  se fermer normalement, comme si vous cliquiez sur sa croix, et vous laisse enregistrer votre travail. Il ne force la
  fermeture qu'après une seconde confirmation de votre part.

### ReefKit Tools : connecter votre assistant IA

**ReefKit Tools** n'a pas de fenêtre : c'est un serveur MCP local et une ligne de commande qui permettent à vos
assistants IA d'utiliser les applications ReefKit. Il a sa propre entrée, sous **Accueil** (icône de prise), et sa page.

- **Connecter** : ReefKit repère Claude Code, Claude Desktop, Codex, Google Antigravity et Grok Build installés sur ce
  PC. Un bouton montre ce qui va changer et les permissions actuelles ; après confirmation, ReefKit sauvegarde la
  configuration, n'ajoute que l'entrée `reefkit` et vérifie le résultat. Plusieurs assistants peuvent être connectés
  en une fois ; l'échec de l'un n'arrête pas les autres. Il faut ensuite ouvrir une nouvelle session ou relancer
  l'assistant : ReefKit ne le ferme jamais à votre place.
- Sur chaque carte : **Vérifier la connexion** ouvre une fenêtre avec le résultat et la phrase à envoyer à
  l'assistant ; **Déconnecter** ne retire que l'entrée `reefkit`. Le bouton **⋯** donne le reste : réparer, restaurer
  la dernière sauvegarde, indiquer un fichier de configuration placé ailleurs, copier un prompt de connexion ou suivre
  la configuration manuelle (ces deux dernières marchent hors ligne). Les logos affichés sont lus dans les
  applications installées sur ce PC ; sans logo, un pictogramme propre à chaque assistant. Les cartes sont rangées en
deux groupes repliables : installés sur ce PC, puis non installés et autres.
- « Configuré » veut dire que le fichier est correct. « Connexion vérifiée » n'apparaît que quand l'assistant le
  confirme lui-même (Claude Code et Grok Build, par leur ligne de commande).
- Un assistant utilisé seulement dans un navigateur ne peut pas lancer un serveur local.

Connecter un assistant n'accorde **aucun droit nouveau**. L'activation des connecteurs, les dossiers autorisés
et l'autorisation de modifier se règlent sur la même page, une fois pour toutes les applications et tous les assistants. Les copies de
sauvegarde restent dans `%LOCALAPPDATA%\ReefKit\Backups\assistants` ; elles peuvent contenir les secrets que vos
fichiers de configuration contenaient déjà. Le chemin enregistré
(`%LOCALAPPDATA%\ReefKit\bin\reefkit-tools\reefkit-tools.exe`) ne change pas avec les mises à jour.

Après la première installation d'une application compatible, ReefKit peut proposer ReefKit Tools dans un bandeau
discret (« Plus tard » ou « Ne plus afficher » ; réglage dans les paramètres).

### Le menu « ⋯ » et le clic droit

Le bouton **⋯** de la fiche, comme le clic droit sur une application (dans la bibliothèque ou la barre de gauche),
regroupe les autres actions :

- ouvrir le dossier d'installation ;
- créer un raccourci sur le bureau (les applications installées par ReefKit ont déjà une entrée dans le menu
  Démarrer : tapez leur nom dans la recherche Windows, sans passer par ReefKit) ;
- voir l'application sur GitHub ;
- **voir la page du projet** sur le portfolio, même pour une application non installée ou encore en développement ;
- **changer le thème de la mascotte** de l'application (voir plus bas) ;
- consulter l'**historique des versions** ;
- **désinstaller**. Vos données sont conservées : seule l'application est retirée.

Sur la page **ReefKit Tools**, le même bouton **⋯** propose : vérifier les mises à jour, les notes de version,
ouvrir le dossier d'installation, voir sur GitHub, voir la page du projet et désinstaller.

Vous pouvez aussi réorganiser la barre de gauche par glisser-déposer ; l'ordre est mémorisé.

![L'historique des versions de Shrimp'It, avec les notes de chaque version](docs/images/historique.png)

### Le thème de la mascotte

**⋯ → Thème de la mascotte** ouvre une petite galerie des mascottes de l'application : la mascotte classique, toujours
disponible, et celles que vous avez débloquées. Cliquez une carte pour l'aperçu, puis **Appliquer** ; **Revenir à
l'officielle** remet la mascotte classique, **Annuler** ne change rien. Le choix est propre à chaque application et
change sa mascotte partout dans ReefKit (bibliothèque, barre de gauche, fiche, page ReefKit Tools). Seule l'image
change : l'application, elle, n'est pas modifiée.

La mascotte classique garde ses petites animations au clic ; une mascotte spéciale sans animation à elle fait un tour sur elle-même.

**Rift**, le logo de ReefKit en haut de la barre latérale, est une mascotte comme les autres : Paramètres → **Mascotte
de ReefKit** ouvre la même galerie (variantes libres ou débloquées par un code, aperçu, retour à l'officielle). Le clic
sur le logo continue de vérifier les mises à jour, et l'icône de ReefKit dans Windows ne change pas.

### Les secrets du récif

Dans les paramètres, la section **Secrets du récif** accepte des codes (majuscules et espaces sans importance) qui
débloquent des surprises : des mascottes, et plus tard d'autres contenus. Un code invalide ne change rien ; un code déjà
utilisé le dit simplement. Quand un code débloque une mascotte, sa **carte** s'ouvre, la même que celle du jeu de
collection Shrimpy du portfolio (rareté, collection, description) ; son bouton « Voir le projet » ouvre la fiche de l'application dans ReefKit. Rien n'est installé automatiquement, aucun compte n'est nécessaire, et ce que vous avez
débloqué est conservé (même après « Rétablir les paramètres par défaut »). À vous de les trouver.

### Les paramètres

La roue crantée en bas à gauche ouvre les paramètres :

- lancer ReefKit au démarrage de Windows, éventuellement réduit dans la zone de notification ;
- choisir si la croix de la fenêtre quitte ReefKit ou le garde dans la zone de notification ;
- rechercher et installer automatiquement les mises à jour. L'installation automatique est désactivée par défaut ;
  activée, elle ne concerne que les applications installées par ReefKit, et jamais pendant leur utilisation ;
- **Animations et sons** : couper les animations des mascottes ou les sons, régler leur volume (celui de Windows n'est
  jamais touché) ;
- **Stockage** : voir la taille du cache par catégorie et le **vider** sans toucher aux applications, aux paramètres,
  aux favoris ni aux déblocages ;
- **Sauvegarde et restauration** : exporter vos préférences (réglages généraux, favoris, ordre des applications,
  mascottes choisies) dans un fichier, ou en importer un. Le fichier ne contient jamais de code, de déblocage,
  d'accès développeur ni de chemin, et l'importer n'installe ni ne lance rien ;
- **Statistiques locales** : de simples compteurs (ouvertures, lancements, installations…) gardés sur ce PC, jamais
  envoyés, qu'une case coupe et qu'un bouton remet à zéro. Un petit secret du numéro de version, dans Général, les
  affiche ;
- ouvrir le dossier des applications.

![Les paramètres : démarrage, mises à jour et stockage](docs/images/parametres.png)

## Où sont mes données ?

Presque tout ce que ReefKit écrit se trouve dans `%LOCALAPPDATA%\ReefKit` : les applications installées en version portable
(`Apps`), le cache, les journaux, vos réglages et vos favoris (`settings.json`), l'état des installations, vos
secrets débloqués et le choix des mascottes (`state.json`), vos compteurs locaux (`usage.json`) et les sauvegardes
automatiques faites avant un import de paramètres (`backups`).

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

**Comment ReefKit connaît-il les nouvelles applications ?** Il actualise sa liste en ligne (catalogue officiel signé,
dépôt `reefkit-catalog`), sans compte et sans nouvelle version de ReefKit. Si GitHub est injoignable ou si le catalogue
est invalide, il garde le dernier catalogue valide. Paramètres → Catalogue permet de le désactiver.

**ReefKit envoie-t-il des statistiques ?** Non. Les compteurs d'usage (Paramètres → Statistiques locales) restent
dans `usage.json` sur votre PC : aucun envoi, aucun identifiant, aucun code ni chemin. Vous pouvez les couper et les
remettre à zéro.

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
