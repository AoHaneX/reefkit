# Catalogue ReefKit Launcher

`catalog.json` décrit les applications ReefKit que **ReefKit Launcher** sait télécharger, installer et
mettre à jour depuis GitHub Releases. Les règles de nommage sont celles de la
[convention de release ReefKit](../../docs/conventions-releases.md). Le launcher embarque ce fichier ; ajouter une
application ne demande **aucune modification du code**.

| Fichier | Rôle |
| --- | --- |
| `catalog.json` | Le catalogue (embarqué dans le launcher) |
| `catalog.schema.json` | Schéma JSON (draft 2020-12), pour l'éditeur et les outils |
| `validate_catalog.py` | Validation : structure, règles de cohérence, dépôts locaux, releases GitHub |
| `tests/test_validate_catalog.py` | Tests du validateur (`python -m pytest tests`) |

## Champs d'une application

| Champ | Sens |
| --- | --- |
| `id` | Identifiant unique et stable, en minuscules avec tirets (`manta-layers`). Ne jamais le changer. |
| `displayName`, `description` | Nom et description affichés |
| `icon` | Facultatif : nom d'un PNG de `src/reefkit_launcher/assets/apps/` (mascotte officielle, 256 px, fond transparent). Absent ou introuvable : le launcher affiche un monogramme provisoire, jamais une mascotte inventée |
| `distribution.repository` | Dépôt GitHub dont les releases sont lues |
| `distribution.public` | `false` : le launcher n'affiche pas l'application ; `privateReason` dit pourquoi |
| `distribution.publicRepository` | Facultatif : dépôt public qui porterait les binaires d'un code resté privé |
| `distribution.channel` | `latest` : la dernière release publiée (ni brouillon, ni préversion). Le client GitHub sait déjà lire un futur canal `beta` (préversions comprises), mais le schéma et le launcher le refusent en V1 |
| `availableVersion` | Dernière version publiée connue, ou `null`. Le launcher interroge GitHub pour trouver plus récent. |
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

- sans option : structure et règles (identifiants, exécutables et AppId uniques, noms conformes, exécutable à la
  racine, intervalles `legacy` cohérents, application privée justifiée…) ; le schéma est aussi appliqué si le
  paquet `jsonschema` est installé ;
- `--repos apps` : chaque dépôt sous `apps/` décrit la même application dans `packaging/release.json` et garde le
  même AppId dans son script Inno Setup ;
- `--online` : `availableVersion` existe sur GitHub, est publiée, ses fichiers se résolvent (convention ou
  `legacy`), et signale une release plus récente. Un dépôt privé est ignoré sans `GITHUB_TOKEN`.

## Ajouter une application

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
2. Dans `catalog.json`, ajouter l'entrée (copier une application existante), avec `availableVersion: null` et
   `public: false` tant qu'aucune release n'est publiée, et `compatibility.legacy: []` pour une nouvelle application.
   Copier la mascotte officielle en PNG 256 px dans `src/reefkit_launcher/assets/apps/<id>.png` et renseigner `icon`.
   Le dépôt doit appartenir à un compte de `ALLOWED_OWNERS` (`core/catalog.py`, aujourd'hui `AoHaneX`).
3. Lancer `python reefkit\validate_catalog.py --repos apps` et les tests du validateur.
4. Après la première release publiée : `availableVersion`, `public: true`, puis `--online`.
