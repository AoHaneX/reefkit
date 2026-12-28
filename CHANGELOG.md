# Journal des modifications

Format : [Keep a Changelog](https://keepachangelog.com/fr/1.1.0/), versions [SemVer](https://semver.org/lang/fr/).

## [Non publié]

### Ajouté

- **Bulle « ? »** à côté du statut d'une application (bibliothèque, fiche, page ReefKit Tools) et de chaque connecteur :
  elle ouvre la liste de ce qu'il est possible de faire. Les phrases des applications viennent du champ facultatif
  `features` du catalogue (8 au plus) ; sans lui, pas de bulle.
- **Manta Layers et JellyTimer** apparaissent comme compatibles avec les assistants IA (ReefKit Tools) : mention sur leur
  fiche, ligne dans la page ReefKit Tools et bulle « ? ».
- Un clic sur le **logo ReefKit** de la barre latérale le fait tourner et lance « Vérifier les mises à jour ».
- **Secrets du récif** : une section des paramètres accepte des codes (sans tenir compte de la casse) qui débloquent des
  récompenses, sans compte ni serveur, hors ligne pour les codes embarqués, sans jamais rien installer seul. Quatre
  mascottes spéciales de Shrimp'It au départ. Registre déclaratif (`assets/secrets.json`) complété, sans nouvelle
  version du launcher, par un `secrets.json` signé publié à côté du catalogue officiel ; les applications cachées
  n'apparaissent nulle part avant leur code puis suivent les règles habituelles de distribution. Les déblocages sont
  gardés dans `state.json`. Thèmes et images de fond : structure prête, sans écran.
- **Carte de déblocage** : quand un code débloque une mascotte, la carte « Shrimpy Collector » du portfolio s'ouvre
  (même fond, rareté, collection, description et lueur de bordure), avec un bouton « Voir le projet » qui ouvre la fiche de l'application dans ReefKit.
- **Thème de la mascotte** (menu « ⋯ ») : galerie compacte et redimensionnable pour choisir, application par application,
  une variante de mascotte, appliquée partout dans ReefKit ; retour à la mascotte officielle à tout moment, repli sans
  perdre le choix si une variante n'est plus disponible.

- **Animations de mascottes distantes** : ce qu'un clic sur une variante joue (animation WebP ou GIF, son WAV, images pour
  le poing ou les notes, durée, tirage au hasard ou dans l'ordre, un effet que ReefKit connaît déjà) vient d'un manifeste
  signé `animations.json` publié à côté du catalogue officiel, sans nouvelle version du launcher. Même signature et
  mêmes règles de régression que les secrets, fichiers vérifiés (SHA-256, taille, format, dimensions), mis en cache et
  téléchargés seulement s'ils manquent ou changent, utilisables hors ligne ; jamais de code ni de commande. Une
  animation distante invalide ou absente laisse la variante à son effet embarqué (jamais à celui d'une autre variante).
  Une animation peut déborder de l'icône (plateau agrandi, option `stage`) et un son accompagner n'importe quel effet.
  Les anciennes versions ne demandent jamais ce fichier. Première animation : celle de **SardiPing** (`sardiping/default`).

### Modifié

- Les animations de la mascotte sont attachées à la **variante** (`ui/mascot_effects.INTERACTIONS`) et non plus à
  l'application : la mascotte classique de Shrimp'It garde ses deux animations, une variante sans animation propre fait un tour sur elle-même ;
  changer de variante arrête proprement l'effet en cours (animation, minuteurs, surcouches, son).

## [1.3.0] - 2026-12-26

### Ajouté

- **Catalogue officiel en ligne**, activé par défaut : la liste des applications, leurs statuts et leurs mascottes
  s'actualisent sans nouvelle version de ReefKit (dépôt public `AoHaneX/reefkit-catalog`). Actualisé au démarrage en
  arrière-plan puis toutes les 6 h, ou à la demande, avec `ETag` ; la bibliothèque, les fiches et la barre latérale se
  mettent à jour sans redémarrer ; aucun compte ni jeton.
- Catalogue signé (Ed25519, clé publique embarquée), entièrement validé avant adoption, jamais plus ancien que celui
  déjà connu (`updated`, `revision`), avec prise en charge de l'évolution du schéma (`minLauncherVersion`, champs
  inconnus ignorés).
- Mascottes téléchargées avec le catalogue : empreinte SHA-256, taille et format PNG vérifiés, mises en cache ;
  repli sur la mascotte embarquée puis sur le monogramme.
- Hors ligne : catalogue en ligne valide, sinon dernière copie valide en cache, sinon catalogue embarqué. Une
  application installée retirée du catalogue reste dans la bibliothèque ; rien n'est désinstallé.
- Paramètres → Catalogue : case pour désactiver le catalogue officiel, dernière actualisation réussie, dernière
  raison de refus. Une adresse de catalogue personnalisée déjà saisie est conservée.
- **OctoTap** (automatisation locale des clics et des touches) et **JellyTimer** (minuteurs, chronomètre, alarmes et
  Pomodoro) rejoignent la bibliothèque avec leur mascotte officielle, au statut « En développement » : leur fiche
  décrit déjà l'application, l'installeur, les données conservées et les mises à jour, mais aucun téléchargement
  n'est proposé tant que leur première release publique n'existe pas.
- **Voir la page du projet** : nouvelle entrée du menu « ⋯ » d'une fiche, juste après « Voir sur GitHub », qui ouvre la
  fiche de l'application sur le portfolio dans le navigateur par défaut. Elle ne dépend ni de l'installation, ni du
  statut, ni de la visibilité du dépôt : elle existe aussi pour OctoTap, JellyTimer, Narwhave, SquidLink (page
  générale ReefKit en attendant leur fiche) et ReefKit Tools. Paramètres → Général : bouton « Page du projet » pour
  le launcher lui-même.
- **Mascottes cliquables** sur la fiche, comme sur le portfolio et dans les applications : Shrimp'It joue au hasard l'une de ses deux animations, OctoTap envoie un poing dans la fenêtre avec son bruit de coup (les clics rapides en empilent),
  JellyTimer joue son horloge une fois, avec son tic-tac, CoralPick change de couleurs une fois (sans son), Manta Layers s'enfuit par le haut, repasse en très grand au premier plan puis revient d'en bas à sa place, SquidLink crépite d'électricité (sans son pour ces quatre-là). Narwhave envoie une à trois notes de musique différentes qui s'envolent vers le haut de la fenêtre (elles s'empilent à chaque clic) pendant que la mascotte fait deux petits sauts, comme si elle chantait. Le logo ReefKit de la barre latérale tourne sur lui-même au clic. Les autres applications gardent une image simple.
  Aucune dépendance ajoutée : sons WAV joués par `winsound`, images WebP lues par Qt.
- Champ facultatif `portfolioPage` du catalogue (`"octotap.html"`) : un simple nom de fichier, jamais une adresse ; le
  domaine du portfolio est fixé en un seul endroit du launcher (`PORTFOLIO_BASE_URL`). Une valeur invalide masque
  l'entrée sans rien casser (le validateur et le schéma la refusent à la publication) ; les anciens catalogues, sans
  ce champ, fonctionnent comme avant et les anciens launchers l'ignorent.

### Modifié

- `CatalogStore` déplacé dans `core/remote_catalog.py` ; le cache du catalogue passe dans `Cache\catalog\`
  (l'ancien `Cache\catalog.json`, jamais signé, n'est plus lu).
- **Performances** : la progression d'une installation ne rafraîchit plus l'interface qu'au plus
  10 fois par seconde (installation 40 % plus courte avec une fiche ouverte, plus de gel) ; une page masquée n'est
  plus reconstruite à chaque événement ; les raccourcis déjà corrects du menu Démarrer sont reconnus sans lancer
  PowerShell ; la vérification des mises à jour interroge GitHub et les mascottes 4 à la fois et s'arrête quand
  rien ne répond ; la fermeture n'attend plus 8 s une requête bloquée ; le balayage des processus passe à 30 s fenêtre
  masquée ; les réponses JSON de GitHub sont demandées compressées (gzip) ; les grandes mascottes sont réduites en
  mémoire et le fond n'est décodé qu'au premier affichage.

### Corrigé

- Un fichier `.lnk` tronqué ne peut plus bloquer la synchronisation du menu Démarrer.
- Le texte de confirmation à la fermeture ne promet plus que « l'application installée reste intacte ».

## [1.2.1] - 2026-12-24

### Modifié

- Page ReefKit Tools : une seule case **Autoriser les modifications** et une seule liste de dossiers, valables pour
  toutes les applications.

## [1.2.0] - 2026-12-23

### Ajouté

- Page dédiée **ReefKit Tools** : entrée fixe sous Accueil (visible même sans installation), installation et mises à
  jour, connecteurs (Shrimp'It, CoralPick), permissions, diagnostic (vrai échange MCP), options avancées.
- **Connexion automatique des assistants IA** (Claude Code, Claude Desktop, Codex, Google Antigravity, Grok Build) :
  détection, confirmation, sauvegarde, connexion seule ou groupée, réparation, déconnexion, restauration, désactivation
  d'un ancien serveur en double. Prompt de connexion et configuration manuelle conservés. Cartes avec le logo de
  l'application installée (sinon un pictogramme), rangées en groupes repliables ; résultat, prompt et étapes manuelles dans une fenêtre.
- Bandeau discret après la première installation d'une application compatible, et mention « Compatible avec les
  assistants IA » sur sa fiche.

- Installateur : case « Installer ReefKit Tools au premier lancement », cochée par défaut (première installation
  seulement) ; le launcher le télécharge ensuite avec ses vérifications habituelles.

### Modifié

- Nouveau logo ReefKit (vague et corail) : barre latérale, fenêtre, zone de notification, exécutable et installateur.
- ReefKit peut désormais modifier la configuration d'un assistant, uniquement après confirmation et pour l'entrée
  `reefkit`.
- ReefKit Tools ne figure plus dans la bibliothèque, ses filtres ni la liste des applications de la barre latérale.
- Cases à cocher avec une vraie coche et un contour visible au clavier ; boutons « Désactiver » et « Déconnecter »
  d'un rouge plus vif.
- Barre latérale : logo, boutons Retour / Suivant et icônes alignés sur une même colonne ; plus de barre de défilement
  (la molette fait défiler les applications).

### Corrigé

- Ouvert par la case « Lancer ReefKit » à la fin de l'installation, ReefKit ne pouvait pas suivre le chemin permanent
  de ReefKit Tools (Windows le lui refusait) et sa page restait à moitié vide. L'installateur le lance désormais par
  l'Explorateur.
- Désinstaller ReefKit Tools pendant qu'un assistant l'utilise explique maintenant qu'il faut fermer l'assistant.

## [1.1.0] - 2026-12-21

### Ajouté

- Entrées de type « outil sans interface » (`kind: "tool"` du catalogue) : installées, mises à jour et désinstallées
  comme une application portable, mais sans « Lancer », sans raccourci et sans entrée du menu Démarrer. Leur fiche
  affiche le badge « Outil sans interface », les applications compatibles détectées et des commandes à copier pour
  les assistants IA (MCP, Claude Code, Codex, JSON). Leurs données ne sont jamais supprimées.
- Point de lancement permanent des outils : `%LOCALAPPDATA%\ReefKit\bin\<id>\` est une jonction vers la version
  installée, entretenue à chaque installation, mise à jour, restauration et au démarrage. Les commandes copiées pour
  les assistants l'utilisent ; elles ne changent plus. Les mises à jour automatiques s'appliquent donc aux outils, même
  si un serveur MCP est ouvert.
- Entrée ReefKit Tools au catalogue, version 0.1.0 (portable).
- Shrimp'It 1.4.0 au catalogue : il livre son serveur MCP dans `mcp\`, que ReefKit Tools détecte sans réglage.

### Corrigé

- Les minuteurs de vérification au démarrage ne s'exécutent plus sur un contrôleur déjà détruit (échecs aléatoires de la suite de tests).

## [1.0.2] - 2026-12-12

### Ajouté

- ReefKit détecte ses propres mises à jour, vérifie leur téléchargement et propose de lancer l’installeur
  ou d’ouvrir la nouvelle copie portable après fermeture du launcher.
- La migration depuis ReefKit 1.0.0 ou 1.0.1 se fait depuis la page des releases. Les versions suivantes
  seront proposées directement dans ReefKit.

## [1.0.1] - 2026-12-07

### Ajouté

- CoralPick v1.0.0, pipette de couleurs pour Windows, est installable depuis la bibliothèque.

- Licence : code sous licence MIT, logo, mascottes, icônes et fond réservés (`LICENSE`, livré sous le nom
  `LICENSE.txt` à côté de `ReefKit.exe` et affiché par l'installeur).
- README réécrit en guide d'utilisation, avec captures d'écran.
- Menu Démarrer : chaque application installée par ReefKit (ou choisie à la main) a une entrée dans
  `Menu Démarrer\Programs\ReefKit`, donc la recherche Windows la trouve sans ouvrir le launcher. L'entrée suit les
  mises à jour, la restauration d'une version précédente et la désinstallation ; les entrées devenues inutiles sont
  retirées au démarrage.

## [1.0.0] - 2026-11-29

Première version publiée de ReefKit, le launcher Windows des applications ReefKit.

### Ajouté

- Bibliothèque des applications du catalogue (Shrimp'It, Manta Layers, Narwhave, SquidLink) : grille avec filtres
  Toutes / Installées / Non installées et recherche ; applications en développement et prévues affichées grisées.
- Fiche par application : version installée et dernière version, taille, statut, notes de version, lien vers le
  dépôt, action principale selon l'état (Installer, Lancer, Mettre à jour, Annuler, Réessayer).
- Installation depuis les GitHub Releases publiques, sans compte ni jeton : copie portable (ZIP vérifié par SHA-256,
  extraction sécurisée) ou installeur Inno Setup de la release, sans droits d'administrateur. La version précédente
  est conservée et restaurable.
- Détection des installations existantes (clé de désinstallation Windows, dossier connu) et choix manuel d'un
  exécutable.
- Mises à jour : vérification au démarrage, toutes les 6 h et à la demande, pastille et notification ; installation
  automatique facultative (désactivée par défaut), jamais pendant l'utilisation de l'application.
- Gestionnaire d'applications : menu contextuel (accueil et barre latérale), ordre de la barre latérale par
  glisser-déposer, fermeture des instances ouvertes (fermeture normale, arrêt forcé sur seconde confirmation),
  historique des versions avec leurs notes, désinstallation (copie portable ou désinstalleur officiel), ouverture du
  dossier d'installation et raccourci sur le bureau.
- Versions de test pour les testeurs autorisés, depuis un dépôt privé via GitHub CLI (`developer.json` local).
- Barre latérale avec historique Retour / Suivant (Alt+←/→, boutons latéraux de la souris), zone de notification,
  démarrage avec Windows, instance unique, fonctionnement hors ligne.
- Charte Reef Design System v0.2, police Chakra Petch, logo officiel de ReefKit et mascottes des applications.
- Bac à sable local (`Tester-ReefKit.bat`) pour tester sans toucher au vrai profil ni aux applications installées.
- Licences des composants tiers (Qt, PySide6, Python, PyInstaller, packaging, Chakra Petch) livrées dans le dossier
  `licenses` de l'application.
