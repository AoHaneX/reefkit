# Catalogue ReefKit Launcher

`catalog.json` décrit les applications ReefKit : celles que **ReefKit Launcher** sait télécharger, installer et
mettre à jour depuis GitHub Releases, et celles qui sont en développement ou prévues. Les règles de nommage sont celles de la
convention de release ReefKit, décrite en tête de [`packaging/reefkit_release.py`](../packaging/reefkit_release.py). Le launcher embarque ce fichier et
reçoit ses mises à jour en ligne (voir « Catalogue officiel en ligne ») ; ajouter une application ne demande
**aucune modification du code, ni nouvelle version du launcher**.

| Fichier | Rôle |
| --- | --- |
| `catalog.json` | Le catalogue embarqué dans le launcher (copie de repli ; la source officielle est le dépôt `reefkit-catalog`) |
| `catalog.schema.json` | Schéma JSON (draft 2020-12), pour l'éditeur et les outils |
| `validate_catalog.py` | Validation : structure, règles de cohérence, dépôts locaux, releases GitHub |
| `tests/test_validate_catalog.py` | Tests du validateur (`python -m pytest tests`) |

## Catalogue officiel en ligne

La source officielle est le dépôt public **`AoHaneX/reefkit-catalog`** (`catalog.json` + `assets/apps/`). Sa CI valide
le catalogue avec les règles de ce dépôt, le **signe** (Ed25519, clé privée dans un secret GitHub, jamais dans un
dépôt) et publie `catalog.json`, `catalog.json.sig` et les mascottes sur sa branche `published`, la seule que
lisent les launchers. Sa procédure (ajouter une application, changer un statut, publier une mascotte, corriger un
catalogue, tourner la clé) est dans le README de ce dépôt.

Côté launcher (`core/remote_catalog.py`), activé par défaut, désactivable dans Paramètres :

| Étape | Règle |
| --- | --- |
| Ordre de préférence | catalogue en ligne valide > dernière copie valide en cache > catalogue embarqué |
| Quand | au démarrage et toutes les 6 h (le cycle de vérification des mises à jour), ou à la demande (« Vérifier les mises à jour ») ; jamais sur le fil de l'interface |
| Transport | HTTPS vers `raw.githubusercontent.com/AoHaneX/…` seulement, `If-None-Match` (ETag) : une réponse 304 ne retélécharge rien |
| Adoption | signature valide d'une clé de `TRUSTED_KEYS`, puis validation complète (`parse_catalog`) : propriétaires autorisés, noms de fichiers, chemins, arguments silencieux. Rien d'exécutable ne vient du catalogue |
| Régression | refusé s'il est plus ancien (`updated`, puis `revision`) que la copie en cache ou embarquée, ou daté de plus d'un jour dans le futur |
| Schéma | `catalogVersion` inconnu ou `minLauncherVersion` supérieur à la version du launcher : refusé, l'ancien catalogue reste ; les champs inconnus sont ignorés |
| Cache | `%LOCALAPPDATA%\ReefKit\Cache\catalog\` : les octets signés (`catalog.json`), `meta.json` (adresse, ETag, SHA-256) et `icons/` ; écritures atomiques ; une copie altérée ou venue d'une autre adresse est ignorée |
| Mascottes | `icons` du catalogue (nom, SHA-256, taille) : une mascotte n'est utilisée qu'après vérification de la taille, de l'empreinte, de l'en-tête PNG et des dimensions. Repli : mascotte embarquée, puis monogramme. Jamais de mascotte inventée |
| Applications installées | retirée du catalogue en ligne, une application installée reste dans la bibliothèque (lancement, mise à jour, désinstallation) ; rien n'est désinstallé ni supprimé. Une application **cachée** dont le manifeste n'est plus publié reste visible jusqu'au prochain démarrage seulement : ne retirer un manifeste qu'après avoir laissé le temps de désinstaller |

Réglages (`settings.json`) : `official_catalog` (vrai par défaut), `remote_catalog_url` (avancé : un autre catalogue
d'un dépôt AoHaneX public, **sans signature**, qui remplace l'officiel ; une adresse déjà saisie avant le catalogue en ligne est
conservée) et `catalog_last_refresh` (affichée dans Paramètres avec la dernière raison de refus). Les mascottes
embarquées (`assets/apps/`) restent la solution de repli : on les met à jour à chaque version du launcher.

Le catalogue du launcher et celui du dépôt `reefkit-catalog` doivent rester d'accord : à chaque version du launcher,
recopier le catalogue officiel dans `catalog.json` ici (applications, `updated` et `revision`, mais pas `icons`, qui ne
sert qu'au téléchargement) et ses mascottes dans `assets/apps/` (empreintes à comparer à `icons`) ; ce que la version
du launcher ajoute et qui n'est pas encore publié (`features`, `compatibleApps`) reste dans la copie embarquée. Un
launcher livré avec un catalogue plus récent que celui en ligne l'emporte jusqu'à la prochaine publication.

## Secrets du récif (manifeste secondaire)

Les codes, leurs récompenses et les applications cachées ne sont **pas** dans `catalog.json` : ils vivent dans un second
fichier, `secrets.json`, publié à côté du catalogue (même dossier, donc `…/published/secrets.json` et
`secrets.json.sig`). Un launcher qui ne le connaît pas n'y accède jamais et ne voit aucune application cachée ; le
catalogue public reste inchangé. Le launcher embarque une version de départ (`assets/secrets.json`, les codes des
mascottes de Shrimp'It) et la complète avec la copie signée :

| Règle | Détail |
| --- | --- |
| Source | uniquement le catalogue officiel signé ; jamais avec une adresse de catalogue personnalisée |
| Adoption | même signature Ed25519 (`TRUSTED_KEYS`), puis `parse_secrets` ; absent (404) : le registre en cours est conservé |
| Régression | refusé s'il est plus ancien (`updated`, puis `revision`) que celui déjà connu, daté de plus d'un jour dans le futur, ou si `minLauncherVersion` dépasse la version du launcher |
| Fusion | l'embarqué est complété, jamais réduit : la copie distante gagne sur le même identifiant ou code. Le manifeste signé remplace le précédent : il doit être complet (voir plus bas) |
| Cache | `Cache\catalog\secrets.json` + `secrets.meta.json` (SHA-256) ; copie altérée ignorée |
| Images | `icons` (200 au plus ; nom, SHA-256, taille) comme dans le catalogue, vérifiées une à une ; chargées à chaque actualisation, y compris quand le catalogue du jour est refusé |

```json
{
  "secretsVersion": 1,
  "updated": "2026-12-27",
  "revision": 0,
  "minLauncherVersion": "1.4.0",
  "officialNames": { "shrimpit": "Shrimpy classique" },
  "icons": { "shrimpit-golden.png": { "sha256": "…", "size": 9876 } },
  "applications": [ { "id": "…", "…": "entrée complète, mêmes champs qu'une application du catalogue" } ],
  "rewards": [
    {
      "id": "mascot:shrimpit/golden", "name": "Shrimpy Doré", "icon": "shrimpit-golden.png",
      "card": { "title": "Golden Shrimpy", "description": "…", "rarity": "legendary", "collection": "Originale" }
    },
    { "id": "application:<id>" }
  ],
  "codes": { "CODE": ["mascot:shrimpit/golden"] }
}
```

- `rewards[].id` : `<type>:<nom>`, `mascot:<application>/<variante>` pour une mascotte (`default` est réservé à la mascotte
  officielle). `reefkit` est un propriétaire à part : la mascotte du launcher lui-même (**Rift**, le logo de la barre
  latérale), qui n'est jamais une application du catalogue. `mascot:reefkit/neon` ajoute donc une variante de Rift,
  avec les mêmes champs, le même code, la même carte et les mêmes animations (`reefkit/neon` dans `animations.json`) que
  n'importe quelle variante, sans nouvelle version de ReefKit. Types : `application`, `mascot`, `theme`, `background`, `easter_egg` ; un autre type est ignoré.
- `mascot` : `name` et `icon` (PNG en minuscules) obligatoires, `free: true` pour l'offrir sans code ; `application` :
  `name` et `icon` repris de l'application cachée par défaut.
- `card` (mascotte, facultatif) : la carte montrée au déblocage. `title`, `description` (200 caractères au plus) et
  `rarity` (`common`, `rare`, `epic`, `legendary`, `unique`) ; `collection` (« Originale » par défaut), `color`
  (`#rrggbb`, remplace la couleur de la rareté) et `image` (PNG de `assets/cards/` du launcher ; sans elle, la carte
  montre la mascotte). Les images de carte ne sont pas téléchargées.
- `officialNames` : le nom de la mascotte officielle d'une application (`"shrimpit": "Shrimpy classique"`), `reefkit` pour
  Rift (`"reefkit": "Rift"`) ; la copie signée complète l'embarquée.
- `codes` : sans casse, 40 caractères au plus, chacun vers une ou plusieurs récompenses ; 200 récompenses et 200 codes
  au plus. Un code déjà publié ne se réutilise pas pour autre chose.
- Un manifeste se suffit à lui-même : il complète le registre embarqué et remplace le manifeste signé précédent (il ne
  s'y ajoute pas). Il peut n'ajouter que des `codes` vers des récompenses embarquées ; un code vers une récompense que
  ni le launcher ni ce manifeste ne définissent refuse tout le manifeste, y compris vers une récompense d'un manifeste
  précédent : republier alors ses récompenses. Redéfinir une récompense ou un code embarqué le remplace (la copie
  signée gagne) : ne le faire que pour corriger.
- Les identifiants de récompense sont stables : ils sont mémorisés dans `state.json`, jamais le code saisi.

Publication : l'outil de `reefkit-catalog` doit signer `secrets.json` comme `catalog.json` et publier ses images dans
`assets/apps/` (pas encore fait : seule la partie launcher est écrite et testée avec des faux). L'ajout d'un code dans
`assets/secrets.json` demande, lui, une nouvelle version du launcher.

## Animations des mascottes (manifeste complémentaire)

Ce qu'un clic sur la mascotte d'une application joue (une animation, un son, un poing, un tour sur elle-même…) est décrit
dans un troisième fichier signé, `animations.json`, publié à côté du catalogue (`…/published/animations.json`,
`animations.json.sig`, fichiers dans `…/published/assets/animations/`). Il suit les mêmes règles que `secrets.json`
(source officielle seulement, même signature Ed25519, refusé s'il est plus ancien, daté de plus d'un jour dans le futur ou
si `minLauncherVersion` dépasse le launcher, absent (404) : le cache est conservé). Un launcher qui ne le connaît pas
(ReefKit 1.3.0) ne le demande jamais, et `catalog.json` n'a pas changé d'un octet : rien ne se casse. Le dépôt
`reefkit-catalog` n'y écrit que `interactions` ; la publication ajoute `files` (SHA-256 et taille de chaque fichier),
`updated` et `revision`.

```json
{
  "animationsVersion": 1,
  "updated": "2026-12-27",
  "revision": 3,
  "files": { "sardiping-show-1.webp": { "sha256": "…", "size": 1221546 } },
  "interactions": {
    "sardiping/default": {
      "effect": "movie",
      "mode": "random",
      "stage": 3,
      "movies": [{ "file": "sardiping-show-1.webp", "ms": 5200 }]
    }
  }
}
```

| Champ | Sens |
| --- | --- |
| clé de `interactions` | `<application>/<variante>` : `sardiping/default` (mascotte officielle), `shrimpit/skeleton`… Seule cette variante joue l'entrée ; une variante sans entrée ne joue jamais celle de l'officielle |
| `effect` | Un effet que ReefKit connaît : `movie` (animation), `punch` (images lancées vers la fenêtre), `notes` (images qui s'envolent), `spin` (un tour sur elle-même), `swim` (s'enfuit et revient). Un autre nom est ignoré (launcher plus ancien) |
| `movies` | `movie` seulement, 1 à 8 : `{ "file", "ms" }` avec un WebP animé ou un GIF et la durée de lecture (100 à 30 000 ms) ; une animation est jouée une fois par clic |
| `mode` | `random` (défaut : une animation tirée au hasard par clic) ou `sequence` (dans l'ordre, en boucle) |
| `stage` | `movie` seulement, de 1 à 6 (défaut 1) : 1 joue sur la mascotte (même toile que son image) ; 3 sur un carré trois fois plus grand centré sur elle, qui doit contenir la mascotte en son milieu à sa taille |
| `pictures` | `punch` et `notes` seulement, 1 à 12 PNG ou WebP : ces effets n'empruntent jamais les images d'une autre mascotte |
| `sound` | Facultatif, tous les effets : un WAV PCM (le volume est celui du fichier), joué avec l'effet |
| `files` | Écrit par la publication : nom (minuscules, `.webp`, `.gif`, `.png` ou `.wav`, sans dossier), `sha256`, `size` |

Limites vérifiées par le launcher comme par `catalogtool.py` : 64 fichiers, 100 variantes ; WebP et GIF 4 Mio,
PNG et WebP d'images 512 Kio, WAV 1 Mio ; 2048 px de côté au plus. Hors règles : le manifeste entier est refusé et
l'ancien reste, y compris quand un seul fichier manque ou est refusé au téléchargement : rien n'est remplacé ni effacé
avant que tous les nouveaux fichiers soient là. Pour changer un fichier, lui donner un nouveau nom (`…-2.webp`) : un
même nom au contenu changé remplace l'ancien dès qu'il est téléchargé.

Un launcher lit un manifeste en entier : une valeur qu'il ne connaît pas (version de schéma, rareté, extension de
fichier) le fait refuser, et il garde l'ancien. Une nouveauté de ce genre ne s'adresse donc qu'aux launchers qui la
lisent ; avec 1.4.0, publier des manifestes que 1.4.0 comprend.

Côté launcher : voir « Animations distantes » dans [ARCHITECTURE.md](ARCHITECTURE.md). Les fichiers sont mis en
cache (`Cache\catalog\animations\`) et seuls ceux qui manquent ou ont changé sont téléchargés ; une animation dont un fichier
manque ou est altéré n'est pas jouée à moitié : la variante garde son effet embarqué s'il existe, sinon une image fixe
(ou un tour sur elle-même pour une variante). Aucune animation ne peut être du code : seuls les effets de la liste
existent.

## Ce qui change sans nouvelle version du launcher

Avec les trois fichiers signés (`catalog.json`, `secrets.json`, `animations.json`) : ajouter une application, changer
sa description, ses `features`, son statut ou sa note `news` ; ajouter ou modifier une mascotte, une variante d'une
application ou de Rift, un code, une application cachée ; ajouter ou modifier une animation WebP ou GIF, un son WAV,
sa durée, son ordre ou son plateau. Ce qui demande une version du launcher : un nouvel effet d'animation, un type de
récompense avec un écran, une image de carte de déblocage, un nouveau champ du catalogue, un nouveau propriétaire
GitHub autorisé. Le tableau complet est dans [ARCHITECTURE.md](ARCHITECTURE.md) (« Contenu dynamique »), et
`tests/test_dynamic_content.py` en vérifie la chaîne complète.

## Statuts

| `status` | Bibliothèque | Fiche | Téléchargement public |
| --- | --- | --- | --- |
| `available` | Icône en couleur, statut d'installation | Installer, Lancer, Mettre à jour, notes de version | Oui |
| `in-development` | Icône désaturée, badge « En développement » | Description et message « en cours de développement » | Non |
| `planned` | Icône désaturée, badge « À venir » | Description et message « prévue » | Non |

Le statut est fixé **par le catalogue uniquement**, jamais par la visibilité d'un dépôt GitHub. Les cartes grisées
restent cliquables et ouvrent leur fiche. Seules les applications `available` sont interrogées sur GitHub. Les
versions de test d'un testeur autorisé passent par un fichier local séparé (voir [DEVELOPPEUR.md](DEVELOPPEUR.md)) ;
le catalogue ne contient jamais de dépôt privé.

## Outils sans interface

Une entrée `kind: "tool"` (aujourd'hui `reefkit-tools`) suit les mêmes règles de publication qu'une application
portable : `install.types: ["portable"]`, `assets.installer: null`, `ReefKitTools-v{version}-win64.zip` avec
l'exécutable à la racine et `SHA256SUMS.txt`. Le launcher l'installe, la met à jour et la désinstalle, mais **ne la
lance pas** : pas de bouton « Lancer », pas de raccourci, pas d'entrée du menu Démarrer. Sa fiche porte le badge
« Outil sans interface », les applications compatibles détectées et des commandes à copier pour les assistants IA.
Une entrée `tool` sans `icon` affiche le monogramme provisoire. Ses données (`userData`) ne sont jamais supprimées.
Pour publier : passer `status` à `available` et renseigner `availableVersion`, comme pour une application. Le dépôt
d'un outil n'a pas à se trouver sous `apps/` : `--repos` ne le signale pas s'il est absent.

## Champs d'une application

| Champ | Sens |
| --- | --- |
| `id` | Identifiant unique et stable, en minuscules avec tirets (`manta-layers`). Ne jamais le changer, y compris en changeant de statut. |
| `displayName`, `description` | Nom et description affichés |
| `status` | `available`, `in-development` ou `planned` (voir ci-dessus) |
| `kind` | Facultatif : `app` (défaut, application avec fenêtre) ou `tool` (outil sans interface, voir ci-dessous) |
| `compatibleApps` | Facultatif, `tool` seulement : identifiants des applications avec lesquelles l'outil fonctionne ; la fiche indique lesquelles sont installées |
| `features` | Facultatif : ce que l'application permet de faire, une phrase courte par entrée (8 au plus, 160 caractères). Elles forment la liste de la bulle « ? » à côté du statut. Absent : pas de bulle. |
| `news` | Facultatif : une courte note éditoriale (80 caractères au plus, texte brut) qui allume la pastille bleue de l'application chez ceux qui ne l'ont pas encore vue (« Nouveauté : … » en infobulle). Changer le texte la rallume. Absent ou trop long : ignoré, sans rien casser ; les anciens launchers ne la connaissent pas. |
| `portfolioPage` | Facultatif : nom du fichier de la fiche de l'application sur le portfolio (`octotap.html`, minuscules, chiffres et tirets, extension `.html`). Jamais une adresse ni un chemin : le launcher ajoute l'adresse de base du portfolio (`PORTFOLIO_BASE_URL` dans `core/catalog.py`, le seul endroit à changer si le site déménage). Il alimente « Voir la page du projet » du menu « ⋯ », indépendamment du dépôt GitHub, de l'installation et du statut. Absent ou invalide : l'entrée n'apparaît pas. Pour une application sans fiche dédiée, mettre la page générale `reefkit.html`. |
| `developmentBuilds` | Facultatif (`false`) : des versions de test existent pour des testeurs autorisés. La fiche publique le mentionne ; aucun dépôt n'est indiqué. |
| `icon` | Facultatif : nom d'un PNG de `src/reefkit_launcher/assets/apps/` (mascotte officielle, 256 px, fond transparent). Absent ou introuvable : le launcher affiche un monogramme provisoire, jamais une mascotte inventée. La version grisée est calculée à l'affichage, le fichier n'est jamais modifié. |

**Bloc de publication** : les champs suivants sont obligatoires pour une application `available`. Pour une
application `in-development` ou `planned`, ils sont facultatifs mais vont **ensemble** (tous ou aucun) : les garder
permet de passer à `available` sans rien perdre, et d'installer une version de test.

| Champ | Sens |
| --- | --- |
| `distribution.repository` | Dépôt GitHub dont les releases sont lues |
| `distribution.publicRepository` | Facultatif : dépôt public qui porterait les binaires d'un code resté privé |
| `distribution.channel` | `latest` : la dernière release publiée (ni brouillon, ni préversion). Le client GitHub sait lire un futur canal `beta` (préversions comprises), mais le schéma et le launcher le refusent en V1 |
| `availableVersion` | Dernière version publiée connue : obligatoire pour `available`, `null` sinon. Le launcher interroge GitHub pour trouver plus récent. |
| `platform` | `windows` / `x64`, Windows 10 minimum |
| `tag` | `v{version}` |
| `assets` | Noms selon la convention ; `{version}` est remplacé par `MAJOR.MINOR.PATCH` |
| `executable` | Nom de l'exécutable et chemin relatif dans l'archive (à la racine) |
| `install.types`, `install.preferred` | `portable` (extraire le ZIP) et/ou `installer` (Inno Setup silencieux) |
| `install.installer` | AppId Inno Setup, arguments silencieux, clé de désinstallation, dossier par défaut |
| `userData` | Emplacements des données utilisateur, à ne jamais effacer lors d'une mise à jour |
| `requirements` | Programmes externes, avec `bundled` (livré avec l'application, comme FFmpeg pour Narwhave) et l'ordre de détection |
| `compatibility` | `firstConventionVersion` et règles `legacy` pour les releases plus anciennes |

## Résolution par le launcher

Pour une version `X.Y.Z` d'une application :

1. lire la release `vX.Y.Z` (ou la dernière publiée) de `distribution.repository` ;
2. chercher les fichiers de `assets`. S'ils manquent, appliquer la règle `compatibility.legacy` dont l'intervalle
   `versions.min`–`versions.max` (bornes comprises) contient `X.Y.Z` : ses noms, son `executableRelativePath` et
   son mode d'intégrité. Si aucun ne correspond, la version n'est pas installable automatiquement ;
3. vérifier le SHA-256 : `SHA256SUMS.txt` (convention, ou `integrity: checksums-file`), sinon les empreintes du texte
   de la release (`release-notes`, en majuscules) ;
4. **portable** : extraire l'archive dans un dossier neuf, lancer `executable.relativePath` ; pour une mise à jour,
   remplacer le dossier. **installeur** : lancer le Setup avec `silentArguments`. Dans les deux cas, ne jamais
   toucher aux emplacements `userData`.

Cette résolution est implémentée dans `validate_catalog.resolve_assets` et, à l'identique, dans le launcher
(`src/reefkit_launcher/core/resolver.py`). Le launcher exige en plus qu'au moins une empreinte de confiance existe
(`digest` GitHub, `SHA256SUMS.txt` ou notes) et que toutes concordent ; sinon il refuse l'installation.

## Valider

```powershell
python reefkit\validate_catalog.py
python reefkit\validate_catalog.py --repos apps
$env:GITHUB_TOKEN = gh auth token; python reefkit\validate_catalog.py --repos apps --online
```

- sans option : structure et règles (identifiants, exécutables et AppId uniques, statut, bloc de publication complet,
  noms conformes, exécutable à la racine, intervalles `legacy` cohérents…) ; le schéma est aussi appliqué si le
  paquet `jsonschema` est installé ;
- `--repos apps` : chaque dépôt sous `apps/` décrit la même application dans `packaging/release.json` et garde le
  même AppId dans son script Inno Setup ;
- `--online` : pour chaque application `available`, `availableVersion` existe sur GitHub, est publiée, ses
  fichiers se résolvent (convention ou `legacy`), et signale une release plus récente.

## Ajouter une application

Une application suit trois étapes, **sans changer d'`id`** :

1. **Prévue** : `id`, `displayName`, `description`, `status: "planned"` (et `icon` si la mascotte officielle
   existe déjà). Elle apparaît grisée, badge « À venir ».
2. **En développement** : `status: "in-development"` ; ajouter le bloc de publication dès que le dépôt, l'exécutable et
   l'installeur sont connus, avec `availableVersion: null` (nécessaire pour installer une version de test).
3. **Disponible** : après la première release publiée, `status: "available"` et `availableVersion`.

Exemple d'application prévue (Nautilink, nom de travail de la fiche
« spécifications de synchronisation », devenue SquidLink, aujourd'hui
« En développement ») :

```json
{
  "id": "nautilink",
  "displayName": "Nautilink",
  "description": "Synchronisation de fichiers et de dossiers entre le PC et un disque externe…",
  "status": "planned",
  "developmentBuilds": false
}
```

Pour publier :

1. Dans le dépôt de l'application :
   - copier `packaging/reefkit_release.py` et `tests/test_reefkit_release.py` depuis un dépôt existant, sans les
     modifier ;
   - écrire `packaging/release.json` (`convention`, `id`, `appName`, `displayName`, `repository`, `executable`,
     `installer`, `versionSources`, `changelog`, `userData`, `notes`) ;
   - PyInstaller en mode « un dossier », sans console ; ZIP créé avec `shutil.make_archive(base, "zip", dossier)`
     pour que l'exécutable soit à la racine ;
   - Inno Setup : générer un **nouvel** AppId une seule fois, ne plus jamais le changer ; installation pour
     l'utilisateur courant (`PrivilegesRequired=lowest`), `[InstallDelete]` de `{app}\_internal`, données
     utilisateur hors de `{app}` ;
   - dans le script de build, appeler `reefkit_release.py version --tag`, puis `finalize` et `smoke` ;
   - copier un workflow existant (`release.yml`) et adapter les noms ;
   - tenir un `CHANGELOG.md` avec des sections `## X.Y.Z`.
2. Dans `catalog.json`, compléter l'entrée (copier le bloc de publication d'une application existante), avec
   `availableVersion: null` et `status: "in-development"` tant qu'aucune release n'est publiée, et
   `compatibility.legacy: []` pour une nouvelle application.
   Copier la mascotte officielle en PNG 256 px dans `src/reefkit_launcher/assets/apps/<id>.png` et renseigner `icon`.
   Renseigner aussi `portfolioPage` (le nom du fichier de la fiche sur le portfolio, par exemple `ma-app.html`, une
   fois la page en ligne ; `reefkit.html` tant qu'elle n'existe pas), sans toucher au code Python.
   Le dépôt doit appartenir à un compte de `ALLOWED_OWNERS` (`core/catalog.py`, aujourd'hui `AoHaneX`).
3. Lancer `python reefkit\validate_catalog.py --repos apps` et les tests du validateur.
4. Après la première release publiée : `availableVersion`, `status: "available"`, puis `--online`. Ajouter aussi sa
   case dans `packaging/reefkit.iss` (`[Components]`, `[Registry]`, `CurPageChanged`) : un test l'exige.
