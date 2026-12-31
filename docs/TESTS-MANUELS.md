# Tests manuels sous Windows

Les scénarios ci-dessous demandent de vrais exécutables, le registre ou la zone de notification ; ils ne sont pas
couverts par les tests automatiques. Les scénarios 1 et 3 à 12 se jouent dans le bac à sable local
(`Tester-ReefKit.bat`, voir [DEVELOPPEMENT.md](DEVELOPPEMENT.md#tester-en-local-bac-à-sable)) : pour le
scénario 9, `Tester-ReefKit.bat -SimulateUpdate <id>` remplace la modification manuelle de `state.json`.
Les scénarios 2, 13, 15 à 18 et 21 demandent ReefKit installé (ou `-WithSystemApps` pour le 13).

## Préparation

1. Construire avec `.\scripts\build_windows.ps1`.
2. Installer `release\ReefKit-v1.0.0-setup.exe` (aucune demande d'administrateur ne doit apparaître).

## Scénarios

| # | Action | Résultat attendu |
| --- | --- | --- |
| 1 | Lancer ReefKit | La bibliothèque s'affiche ; les applications disponibles sont en couleurs (installées ou non) ; Narwhave et SquidLink « En développement » sont grisées, cliquables, sans bouton d'installation |
| 2 | Relancer ReefKit pendant qu'il tourne | Aucune 2ᵉ fenêtre : la fenêtre existante passe au premier plan |
| 3 | Filtres Installées / Non installées, recherche « manta », « shrimpit » | Grille filtrée ; état vide explicite si rien ne correspond |
| 4 | Ouvrir une fiche, Paramètres, puis Retour, Retour, Suivant (boutons, Alt+←/→, boutons de souris) | Historique respecté, sélection de la barre latérale à jour |
| 5 | Fiche d'une application non installée → Installer | Progression réelle, puis « À jour » ; dossier `%LOCALAPPDATA%\ReefKit\Apps\<id>\versions\<X.Y.Z>` |
| 6 | Pendant le téléchargement → Annuler | Retour à « Non installée », aucun fichier `.part` restant dans `Downloads` |
| 7 | Lancer | L'application s'ouvre dans sa propre fenêtre ; ReefKit reste réactif |
| 8 | Couper le réseau, relancer ReefKit, Lancer une application installée | Fonctionne ; la vérification indique « Hors ligne » et le cache est affiché |
| 9 | `Tester-ReefKit.bat -SimulateUpdate <id>` sur une copie portable du bac à sable, puis « Vérifier » | « Mise à jour disponible », pastille, notification unique, versions « 0.0.1 → X.Y.Z » |
| 10 | Application ouverte → Mettre à jour | Message « Application ouverte » : Réessayer / Reporter ; jamais de fermeture forcée |
| 11 | Mettre à jour (application fermée) | Nouvelle version active ; « Restaurer la version… » disponible ; données de l'application intactes |
| 12 | Restaurer la version précédente | Ancienne version active ; la plus récente reste restaurable |
| 13 | Application installée par son installeur Inno Setup, publier une version plus récente | Mise à jour par l'installeur (même dossier `%LOCALAPPDATA%\Programs\…`), journal dans `Logs\<id>-setup-*.log` |
| 14 | Application installée ailleurs sans clé de registre → « Choisir l'exécutable… » | Un mauvais nom de fichier est refusé ; le bon est accepté et lançable |
| 15 | Paramètres → Lancer au démarrage, puis redémarrer la session | Valeur `ReefKit` dans `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` ; avec « Démarrer réduit », seule l'icône de notification apparaît |
| 16 | Désactiver le démarrage dans le Gestionnaire des tâches, rouvrir Paramètres | La case reflète l'état réel et un message l'explique |
| 17 | « Fermer réduit… » activé, fermer la fenêtre | ReefKit reste dans la zone de notification (message une seule fois) ; menu : Ouvrir, Vérifier, Quitter |
| 18 | Installation automatique activée, une mise à jour disponible, application fermée | Installée sans intervention, notification « Mise à jour installée » |
| 19 | « Vider le cache… » (choisir les catégories), Rétablir les paramètres par défaut (confirmation) | Cache vidé ; réglages par défaut ; démarrage avec Windows désactivé ; applications intactes |
| 20 | Fermer puis rouvrir ReefKit | Taille de fenêtre, réglages, applications installées et versions conservés |
| 21 | Désinstaller ReefKit (Paramètres Windows) | Entrée `Run` supprimée ; `%LOCALAPPDATA%\ReefKit` et les applications installées conservés |

### Accès développeur (voir [DEVELOPPEUR.md](DEVELOPPEUR.md))

| # | Action | Résultat attendu |
| --- | --- | --- |
| 22 | Sans GitHub CLI ni `developer.json` : ouvrir Paramètres → Accès développeur | « GitHub CLI : non installé » et les instructions ; bibliothèque et fiches identiques au mode public |
| 23 | GitHub CLI installé, `gh auth logout` puis « Rafraîchir la session » | « non connecté » ; aucune version de test ; « Connecter GitHub » ouvre `gh auth login --web` |
| 24 | `developer.json` vers un dépôt privé AoHaneX auquel le compte n'a pas accès | « aucun accès avec ce compte » ; fiches identiques au mode public |
| 25 | Dépôt privé accessible, pré-release `v0.x.y-beta.1` avec un `.zip` correspondant à `asset_pattern` | Badge « Version de test », panneau sur la fiche ; installation après confirmation, progression, « Version de test » installée, **Lancer** l'ouvre |
| 26 | Même dépôt, pré-release sans fichier correspondant, ou aucune release | Message explicite dans le panneau ; aucun téléchargement ; jamais l'archive « Source code » |
| 27 | Couper le réseau pendant le téléchargement d'une version de test | Erreur « GitHub est injoignable » ; aucun fichier `.part` restant dans `Downloads` ; **Réessayer** relance |
| 28 | Installer une version de test `.exe` (application décrite avec `install.installer`) | Installeur Inno Setup lancé après vérification, sans droits d'administrateur ; journal `Logs\<id>-setup-<version>.log` |

### Gestionnaire d'applications

| # | Action | Résultat attendu |
| --- | --- | --- |
| 29 | Clic droit sur une application (accueil, puis barre latérale) | Même menu : Voir la fiche, Lancer / Installer, Mettre à jour (grisé sans mise à jour), Historique, Désinstaller |
| 30 | Glisser une icône de la barre latérale vers le haut, relâcher ; puis Échap pendant un glisser | Ligne d'insertion visible, nouvel ordre appliqué ; Échap annule ; ordre conservé après redémarrage |
| 31 | Ouvrir 3 fois Shrimp'It, puis sa fiche | Une croix apparaît à côté de « Lancer » (info-bulle « 3 instances ouvertes ») ; elle disparaît quand toutes les fenêtres sont fermées |
| 32 | Croix → Annuler (puis Échap, puis ✕ de la fenêtre) | Rien n'est fermé |
| 33 | Croix → Tout fermer, avec un document non enregistré dans une instance | Les autres se ferment ; l'application demande d'enregistrer ; ReefKit propose « Forcer la fermeture » (seconde confirmation) |
| 34 | Fiche de Shrimp'It → bouton « Historique des versions » | Versions de la plus récente à la plus ancienne, « Installée » sur la version présente, notes affichées en cliquant ; hors ligne : cache |
| 35 | Désinstaller une copie portable (fiche ou menu) | Confirmation rouge ; dossier `Apps\<id>` supprimé ; données (`%LOCALAPPDATA%\BlueShrimp\…`) intactes ; Installer réapparaît |
| 36 | Désinstaller une installation Inno Setup | Désinstalleur officiel silencieux, journal `Logs\<id>-uninstall-*.log` ; l'application disparaît aussi de Paramètres Windows › Applications |
| 37 | Désinstaller pendant que l'application est ouverte | Proposition « Fermer et désinstaller » ; rien n'est supprimé sans fermeture |
| 38 | Fiche d'une application installée → « ⋯ » | Menu sous le bouton, dans la fenêtre : Ouvrir le dossier d'installation, Créer un raccourci sur le bureau (raccourci qui lance l'application), Voir sur GitHub, Voir la page du projet (ouvre la fiche du portfolio dans le navigateur par défaut), puis « Désinstaller… » en rouge après un séparateur ; Échap ou un clic à côté le ferme. Non installée : seulement « Voir sur GitHub » et « Voir la page du projet » ; OctoTap, JellyTimer et ReefKit Tools aussi |
| 39 | Installer une application, puis taper son nom dans la recherche Windows | Une entrée « ReefKit » apparaît (dossier `Menu Démarrer\Programs\ReefKit`) ; elle lance l'application sans ouvrir ReefKit |
| 40 | Mettre à jour, puis « Restaurer » la version précédente, puis relancer via la recherche Windows | L'entrée lance toujours la version courante du launcher, sans doublon |
| 41 | Désinstaller l'application, ou supprimer son dossier `Apps\<id>` à la main puis relancer ReefKit | L'entrée disparaît ; le dossier `ReefKit` du menu Démarrer disparaît quand il est vide |

### Outils sans interface

| # | Action | Résultat attendu |
| --- | --- | --- |
| 42 | Ouvrir ReefKit sans ReefKit Tools | Icône de prise sous Accueil ; absent de la bibliothèque et de la liste des applications ; page avec « Installer », boutons de connexion inactifs |
| 43 | Installer depuis la page | Ni « Lancer » ni « Fermer » ; aucune entrée dans `Menu Démarrer\Programs\ReefKit` ; les connecteurs apparaissent |
| 44 | Connecter un assistant réel (après copie de sa configuration), puis le relancer | Confirmation avec fichiers et permissions ; sauvegarde dans `ReefKit\Backups\assistants` ; seule l'entrée `reefkit` ajoutée ; « Phrase de vérification » répond ; état « Connexion vérifiée » pour Claude Code et Grok Build seulement |
| 45 | Vérifier la connexion (fenêtre avec la phrase à copier), Déconnecter, puis « Restaurer une sauvegarde » | Seule l'entrée `reefkit` disparaît, puis revient ; autres serveurs et réglages intacts |
| 46 | « Connecter plusieurs assistants » avec une configuration volontairement invalide | Rien coché d'avance ; l'assistant invalide échoue avec une explication, les autres sont configurés ; « Relancer les échecs » |
| 47 | « ⋯ » d'une carte : prompt et configuration manuelle ; installer Shrimp'It pour la première fois | Chemin permanent, commandes et JSON/TOML valides ; bandeau de suggestion, « Plus tard » et « Ne plus afficher » respectés |
| 47b | Connecteurs : désactiver puis réactiver ; « Autoriser les modifications » ; ajouter et retirer un dossier ; « Vérifier le fonctionnement » | L'état affiché suit ; autoriser demande une confirmation ; `reefkit-tools config show` concorde ; serveur MCP « OK » |
| 48 | Publier une version plus récente, mettre à jour depuis la page | Point sur l'icône ; chemins copiés **identiques** ; `%LOCALAPPDATA%\ReefKit\Tools` intact |
| 49 | Désinstaller | `Apps\reefkit-tools` supprimé ; `%LOCALAPPDATA%\ReefKit\Tools` conservé ; l'entrée sous Accueil reste |
| 50 | Windows Sandbox : lancer le Setup, cocher et décocher des applications, terminer en lançant ReefKit | Liste sans menu déroulant, ReefKit Tools coché ; l'espace demandé suit les cases ; les applications cochées s'installent |
| 51 | Désinstaller ReefKit (les applications restent), relancer le Setup | Les applications présentes sont grisées, « déjà installé » |
| 52 | Relancer le Setup par-dessus une installation | Pas de page d'applications ; aucune application retirée ne revient |

## Vérifié pendant le développement (2026-11-08)

- Vraies releases GitHub, sans rien exécuter : installation portable de Shrimp'It v1.1.0 (convention 1, SHA-256
  confirmé par `digest` et `SHA256SUMS.txt`) et de Manta Layers v1.0.0 (règle `legacy`, exécutable dans
  `MantaLayers/`), détection de la copie installée.
- Détection réelle, par la clé de désinstallation, de Shrimp'It 1.1.0 et Manta Layers 1.0.0 installés sur le PC de
  développement.
- Interface en mode offscreen : bibliothèque, fiche, paramètres, état vide, fenêtre étroite (captures).
- `ReefKit.exe --self-test` sur la build PyInstaller depuis un autre dossier ; compilation de l'installeur Inno Setup.

Non vérifiés automatiquement : les scénarios 2, 7, 13, 15 à 18 et 21 ci-dessus.

## Vérifié pour l'accès développeur (2026-11-09)

- Tests automatiques (`tests/test_devaccess.py`, `tests/test_app_status.py`) avec un GitHub CLI simulé : scénarios
  du cahier des charges 1 à 12.
- Vrai GitHub CLI 2.103.3 sur le PC de développement : session détectée, `permissions.pull` accordé sur un dépôt
  AoHaneX et refusé pour un dépôt inexistant, liste des releases, choix de la release, téléchargement d'un asset par
  `gh api` octet pour octet avec SHA-256 conforme à l'empreinte GitHub, téléchargement tronqué refusé sans `.part`.
- Non vérifiés : scénarios 25 à 28 avec une vraie pré-release privée (aucune n'existe encore).

## Vérifié pour le gestionnaire d'applications (2026-11-29)

Appels système réels, sans simulation, sur des copies jetables (dossier temporaire avec espace et accent) :

- Installeur `ReefKit-v1.0.0-setup.exe` de la build installé en silencieux, puis ReefKit lancé (profil bac à sable) :
  instance retrouvée par le chemin exact, désinstallation refusée tant qu'elle est ouverte, fermeture par `WM_CLOSE`.
- Processus sans fenêtre (copie de `PING.EXE`) : `terminate` refuse une mauvaise date de création et un mauvais
  chemin (processus intact), fermeture normale signalée « sans fenêtre », arrêt forcé effectif.
- Raccourci `.lnk` créé dans un dossier de test : cible et dossier de travail exacts, accents compris.
- Désinstallation Inno Setup par le désinstalleur officiel (`unins000.exe` de la clé) : exécutable et entrée HKCU
  supprimés, journal `reefkit-uninstall-*.log` écrit. Désinstallation d'une copie portable `Apps\<id>` : dossier
  supprimé sans reste.
- Non vérifiés à la main dans l'interface : scénarios 29 à 38 (menus, glisser-déposer, dialogues).

## Catalogue officiel en ligne (à vérifier une fois `reefkit-catalog` publié)

Automatisé hors ligne (`tests/test_remote_catalog.py`, `tests/test_ui_controller.py`) : signature, cache, ETag,
anti-régression, mascottes, désactivation, nouvelle application sans redémarrage. À faire à la main, une fois le dépôt
public et le secret `CATALOG_SIGNING_KEY` posés :

1. Premier lancement avec Internet (profil neuf, `REEFKIT_HOME` vers un dossier vide) : Paramètres → Catalogue affiche
   « en ligne » et la date d'actualisation ; `Cache\catalog\` contient `catalog.json`, `meta.json` et `icons\`.
2. Couper le réseau, relancer : « en ligne (copie en cache) », applications installées lançables.
3. Sans cache ni réseau : catalogue livré avec ReefKit.
4. Ajouter une application `planned` avec mascotte dans `reefkit-catalog`, fusionner, attendre la publication, cliquer
   « Vérifier maintenant » : la tuile et l'entrée de la barre latérale apparaissent avec leur mascotte, sans redémarrer.
5. La passer en `available` sans release publique : la CI refuse. Avec une release : la fiche propose « Installer ».
6. Décocher « Actualiser le catalogue officiel en ligne » : retour immédiat au catalogue livré, plus aucune requête vers
   `reefkit-catalog` (journal `reefkit.log`).
7. Retirer du catalogue une application installée : elle reste lançable et désinstallable.

## Secrets du récif et thème de la mascotte (à vérifier sur un vrai bureau)

Automatisé (`tests/test_secrets.py`, `tests/test_mascot_effects.py`) : codes, déblocages, applications cachées,
variantes, animations par variante, manifeste signé. Rendu vérifié hors écran (galerie, réglages, bibliothèque).
À faire à la main :

1. Paramètres → Secrets du récif : un code inconnu affiche « Ce code n'est pas valide. », un code valide la mascotte
   débloquée avec **Utiliser maintenant**, le même code une seconde fois « Déjà débloqué ».
1b. Un code qui débloque une mascotte ouvre sa carte (fond marin, bordure à la couleur de sa rareté, description
   en italique) ; × et Échap la ferment ; « Voir le projet » ouvre la fiche de l'application dans ReefKit (pas le navigateur) et ferme la
   carte ; ressaisir le code n'ouvre aucune carte.
2. ⋯ → Thème de la mascotte sur Shrimp'It : seules la classique et les mascottes débloquées sont proposées, avec
   l'indication générale qu'il peut en rester d'autres ; aucune carte verrouillée ni aucun nom caché.
3. Appliquer : la tuile, la barre de gauche, la fiche et (si installée) la page ReefKit Tools changent ensemble ; une
   application non installée reste grisée, une mise à jour garde sa pastille. Les autres applications ne bougent pas.
4. Cliquer la mascotte spéciale : elle fait un tour sur elle-même. Revenir à l'officielle : le clic rejoue l'une des deux animations.
5. Changer de mascotte en plein effet (OctoTap, JellyTimer) : l'animation, le son et les poings s'arrêtent d'un coup.
6. Quitter, relancer ReefKit (et « Rétablir les paramètres par défaut ») : le choix et les déblocages sont conservés.
7. Redimensionner la galerie jusqu'au minimum, écran 125 % et 150 % : rien n'est coupé.


## Animations de mascottes distantes (à vérifier une fois `animations.json` publié sur `reefkit-catalog`)

Prérequis : catalogue officiel avec l'entrée SardiPing et `animations.json` publiés (branche `published`), ReefKit de la
prochaine version mineure. Une version 1.3.0 ne demande jamais ces fichiers.

1. Premier démarrage en ligne : `Cache\catalog\animations.json` et `Cache\catalog\animations\` apparaissent (deux WebP,
   environ 2,4 Mo en tout). Aux démarrages suivants, rien n'est retéléchargé.
2. Cliquer la mascotte de SardiPing (bibliothèque, barre latérale, fiche) : le poisson quitte le cadran, l'aiguille retombe,
   des vagues passent ; l'animation déborde autour de la mascotte, qui reste à sa place et à sa taille. Cliquer plusieurs fois :
   l'une des deux trajectoires, au hasard.
3. Changer de mascotte de SardiPing ou d'onglet en plein effet : l'animation s'arrête d'un coup, la mascotte revient intacte.
4. Hors ligne (réseau coupé) et après relance : la même animation joue depuis le cache.
5. Supprimer un fichier de `Cache\catalog\animations\` ou l'altérer, relancer hors ligne : le clic ne joue rien (mascotte
   fixe), sans message d'erreur ni blocage ; en ligne, le fichier est retéléchargé à la prochaine actualisation.
6. Shrimp'It, OctoTap, JellyTimer, CoralPick, Narwhave : leurs animations d'origine fonctionnent toujours, avec leur son.
7. Une variante débloquée (ex. Shrimp'It squelette) ne joue jamais l'animation de l'officielle : un tour sur elle-même,
   sauf si le manifeste en déclare une pour elle.
8. Écran 125 % et 150 %, fenêtre au minimum : l'animation n'est coupée que par le bord de la fenêtre, pas par la tuile.

## ReefKit 1.4.0 (à vérifier sur un vrai bureau)

Automatisé (`pytest`) : favoris, filtres, sous-menu du tray (menu vérifié hors écran), réparation, installation d'une
version, export et import, animations et sons coupés, pastilles, cache, mascotte de ReefKit, compteurs, migration d'un
dossier 1.3.0, chaîne dynamique complète avec de faux manifestes signés. À faire à la main, avec un vrai profil :

1. **Migration** : lancer la 1.4.0 sur un dossier `%LOCALAPPDATA%\ReefKit` de la 1.3.0 : applications installées,
   réglages, ordre et version précédente conservés ; aucune pastille bleue au premier lancement ; `usage.json` apparaît
   à la fermeture ; le démarrage avec Windows n'a pas bougé.
2. **Favoris** : étoile sur une tuile et sur une fiche ; filtre Favoris ; « Favoris en premier » ; relancer : tout est
   gardé ; désinstaller un favori : l'étoile reste.
3. **Zone de notification** : le sous-menu **Lancer** liste les favoris installés avec leur mascotte, lance l'un d'eux,
   se grise sans favori ; il n'affiche pas ReefKit Tools. Écran 125 % et 150 % : icônes nettes.
4. **Réparer** : supprimer un fichier du dossier d'une application portable (fermée), ⋯ → Réparer : le fichier revient,
   les données ne bougent pas. Sur une copie intacte : « rien à réparer ». Application ouverte : refusé avec un message.
   Copie posée par l'installeur Windows : l'installeur officiel de la même version repasse dessus (non essayé hors
   mocks).
5. **Installer une version** : Historique → une version plus ancienne → confirmation, installation, « Restaurer la
   version… » remet la plus récente, et la mise à jour automatique ne la réinstalle pas aussitôt. Une copie posée par
   l'installeur Windows refuse le retour en arrière.
6. **Export et import** : exporter, lire le fichier (aucun chemin, aucun code, aucune application cachée), changer des
   réglages, importer : le résumé montre les différences, `backups\` reçoit une sauvegarde, rien ne s'installe ni ne
   se lance. Importer un fichier non JSON, trop gros, ou avec un mauvais type : refus clair, aucun changement.
7. **Animations et sons** : couper les animations : un clic sur une mascotte ne joue que son son, le logo vérifie
   toujours les mises à jour ; couper les sons ; curseur de volume et « Tester le volume » ; le volume de Windows ne bouge pas.
8. **Pastilles** : après une version publiée plus récente que celle déjà vue, la pastille bleue apparaît sur la tuile,
   dans la barre latérale et (pour un outil) sur la page ReefKit Tools, à côté de la cyan, sans se confondre avec elle
   (écran 125 %, 150 %, 200 %) ; ouvrir la fiche l'efface.
9. **Stockage** : les tailles par catégorie s'affichent sans figer la fenêtre ; « Vider le cache… » énumère ce qui est
   supprimé et ce qui ne l'est jamais ; après le nettoyage, applications, favoris, déblocages, catalogue, sauvegardes et
   versions précédentes sont intacts, et les images distantes se retéléchargent à la vérification suivante. Refusé pendant
   une installation.
10. **Rift** : Paramètres → Mascotte de ReefKit : l'officielle est choisie, la galerie indique qu'il peut en rester
    d'autres seulement s'il en existe ; avec une variante publiée, l'aperçu, « Appliquer » et « Revenir à l'officielle »
    changent le logo à l'instant ; le clic sur le logo vérifie toujours les mises à jour ; l'icône de la fenêtre et de la
    zone de notification ne change pas.
11. **Statistiques** : sept clics rapides sur le numéro de version (Paramètres → Général) ouvrent « Le carnet du
    récif » ; les lancements, installations et clics de mascotte y montent ; couper la case arrête le comptage ;
    « Réinitialiser » remet à zéro sans toucher aux réglages ni aux déblocages ; aucun trafic réseau n'est causé par ces
    compteurs.
12. **Contenu dynamique** : publier sur `reefkit-catalog` une description modifiée, une variante de Rift et une
    animation pour elle ; relancer une vérification : tout apparaît sans redémarrer ReefKit, hors ligne aussi après
    un redémarrage ; une signature invalide ou un fichier altéré est refusé sans rien perdre.
13. **Arrêt propre** : quitter pendant une vérification, puis pendant un nettoyage du cache : pas de processus
    résiduel dans le Gestionnaire des tâches, pas de fichier `.tmp` restant dans `%LOCALAPPDATA%\ReefKit`.
