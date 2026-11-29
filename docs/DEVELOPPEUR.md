# Accès développeur : versions de test depuis des dépôts GitHub privés

ReefKit présente au public les applications **disponibles**, **en développement** et **à venir** (voir
[CATALOGUE.md](CATALOGUE.md)). Un testeur autorisé peut, avec le même launcher, installer des **versions de test**
publiées dans des dépôts GitHub privés. Rien de cela n'est visible ni actif pour les autres utilisateurs.

## Principe et sécurité

| Règle | Mise en œuvre |
| --- | --- |
| Aucun secret dans ReefKit | L'authentification est celle de **GitHub CLI** (`gh`). ReefKit n'appelle jamais `gh auth token`, ne lit, n'enregistre ni ne journalise aucun jeton. `developer.json` refuse tout champ ou valeur ressemblant à un jeton. |
| Un compte GitHub ne suffit pas | Pour chaque dépôt configuré, ReefKit demande à GitHub `permissions.pull` du compte connecté. Sans droit de lecture : interface publique, aucun téléchargement. |
| Vérifié au dernier moment | Session, droit sur le dépôt et release sont vérifiés à nouveau juste avant chaque téléchargement. |
| Dépôts autorisés seulement | Comme pour les téléchargements publics : propriétaires de `ALLOWED_OWNERS` (`core/catalog.py`, aujourd'hui `AoHaneX`). |
| Rien n'est exécuté sans accord | Confirmation avant tout téléchargement ; un installeur `.exe` n'est lancé qu'après vérification de la taille et du SHA-256. |
| Pas de sources prises pour un installeur | Seul un asset `.exe` ou `.zip` correspondant **exactement une fois** à `asset_pattern` est retenu ; les archives « Source code » ne sont pas des assets. Un ZIP sans l'exécutable du catalogue est refusé à l'extraction. |
| Public inchangé | Sans `developer.json`, GitHub CLI n'est jamais appelé au démarrage. Sans accès vérifié, fiches et bibliothèque restent identiques au mode public. |

Le badge « Version de test » et le panneau développeur ne protègent rien : la protection, ce sont les droits GitHub,
vérifiés côté GitHub. Le code passe par une interface `DevAccessProvider` (`core/devaccess.py`) : une future
authentification par **GitHub App** (flux OAuth « device » pour application de bureau) pourra remplacer GitHub CLI
sans toucher au catalogue ni à `developer.json`.

## 1. Installer et connecter GitHub CLI

```powershell
winget install --id GitHub.cli
```

(ou l'installeur de https://cli.github.com). Puis, dans ReefKit : **Paramètres → Accès développeur → Connecter GitHub**.
Une fenêtre `gh auth login --web` s'ouvre : suivre la connexion dans le navigateur, puis **Rafraîchir la session**.
La ligne « Session GitHub » affiche le compte connecté.

Sans ReefKit, la même connexion se fait avec :

```powershell
gh auth login --hostname github.com --git-protocol https --web
gh auth status
```

Le compte doit avoir accès en lecture au dépôt privé (propriétaire, collaborateur ou membre de l'organisation).
Si la session expire ou est révoquée, ReefKit revient au mode public et l'indique dans Paramètres ; se reconnecter
puis **Rafraîchir la session**.

## 2. Configurer ses dépôts privés : `developer.json`

Fichier **facultatif, local, jamais embarqué** : `%LOCALAPPDATA%\ReefKit\developer.json` (le dossier s'ouvre avec
**Ouvrir le dossier de configuration**). Partir de l'exemple anonymisé [developer.example.json](developer.example.json) :

```json
{
  "version": 1,
  "private_apps": {
    "narwhave": {
      "repository": "OWNER/PRIVATE_REPO",
      "channel": "prerelease",
      "asset_pattern": "Narwhave-v*-win64.zip"
    }
  }
}
```

| Champ | Sens |
| --- | --- |
| clé (`narwhave`) | `id` d'une application **du catalogue** (les autres clés sont ignorées) |
| `repository` | Dépôt GitHub des versions de test, `PROPRIÉTAIRE/DÉPÔT`. L'exemple `OWNER/…` est refusé tel quel. |
| `channel` | `prerelease` (défaut) : pré-releases seulement. `any` : pré-releases et releases. Les brouillons ne sont jamais utilisés. |
| `asset_pattern` | Motif du fichier Windows à installer (`*` et `?`), sans dossier, finissant par `.zip` (archive portable) ou `.exe` (installeur Inno Setup). Défaut : `*-setup.exe`. |

Aucun jeton, mot de passe ni en-tête d'autorisation : un tel champ rend le fichier invalide. Au démarrage, ReefKit
ne contacte GitHub CLI que si ce fichier existe.

Pour qu'une version de test s'installe, l'entrée du catalogue doit décrire l'application (bloc de publication :
`executable`, et `install.installer` pour un `.exe`). Une application `planned` sans ce bloc reste non installable,
même pour un développeur.

## 3. Installer une version de test

1. **Paramètres → Accès développeur → Rafraîchir la session** : chaque application configurée affiche « accès
   vérifié, version de test X », « aucun accès avec ce compte » ou le problème rencontré.
2. Dans la bibliothèque, l'application porte le badge **Version de test** ; sa fiche montre le panneau
   « Version de test » (version, date, fichier, taille, empreinte).
3. **Installer la version de développement** → confirmation → téléchargement par `gh api` (progression affichée,
   annulable) → vérification de la taille et du SHA-256 (empreinte GitHub et `SHA256SUMS.txt` s'il existe, qui doivent
   concorder ; au moins une est exigée, sinon la version de test n'est pas proposée) → installation :
   - `.zip` : extraction vérifiée dans `Apps\<id>\versions\<version>` (version précédente conservée, « Restaurer »
     possible) ;
   - `.exe` : installeur Inno Setup lancé avec les arguments du catalogue (utilisateur courant, sans droits
     d'administrateur), puis détection.
4. La version installée est enregistrée avec son canal (`development`) : la fiche indique « version de test »,
   **Lancer** l'ouvre, et elle n'est jamais remplacée par une mise à jour automatique. Une version publique plus
   récente reste proposée normalement.

## 4. Publier une release de test

Dans le dépôt privé de l'application (mêmes outils que la convention de release, [`packaging/reefkit_release.py`](../packaging/reefkit_release.py)) :

1. Mettre la version dans le code, par exemple `0.4.0b1` côté Python, et construire avec le script de build.
2. Tag au format `vMAJOR.MINOR.PATCH-suffixe`, par exemple `v0.4.0-beta.1` (le suffixe : lettres, chiffres, points).
3. Créer la release en **pré-release**, publiée (pas brouillon) :

   ```powershell
   gh release create v0.4.0-beta.1 --repo PROPRIÉTAIRE/DÉPÔT --prerelease --title "Narwhave 0.4.0-beta.1" `
     --notes "Version de test" dist\Narwhave-v0.4.0-beta.1-win64.zip dist\SHA256SUMS.txt
   ```

4. Joindre **un seul** fichier correspondant à `asset_pattern` (l'archive portable avec l'exécutable à la racine, ou
   l'installeur), et de préférence `SHA256SUMS.txt`. GitHub calcule aussi une empreinte pour chaque fichier.
5. Dans ReefKit : **Rafraîchir la session**, puis installer depuis la fiche.

## Dépannage

| Message | Cause |
| --- | --- |
| GitHub CLI non installé | `gh` introuvable dans le `PATH` ni dans `Program Files\GitHub CLI` |
| non connecté / session expirée | `gh auth status` échoue : **Connecter GitHub**, puis **Rafraîchir la session** |
| aucun accès avec ce compte | GitHub répond 404/403 ou `permissions.pull` faux pour ce dépôt |
| Aucune version de test publiée | Aucune release non brouillon du canal choisi, avec un tag `vX.Y.Z[-suffixe]` |
| aucun fichier Windows correspondant / plusieurs fichiers | `asset_pattern` ne désigne pas exactement un `.zip` ou `.exe` |
| developer.json invalide | Le message indique le champ ; un champ « token » ou une valeur de jeton est toujours refusé |

Les messages ne reprennent jamais la sortie de GitHub CLI ; le journal `Logs\reefkit.log` ne contient ni jeton, ni
nom de dépôt privé, seulement l'identifiant de l'application et la version.
