# ReefKit Launcher — règles pour les agents

- Lire `README.md` puis `docs/ARCHITECTURE.md` avant toute modification.
- `core/` ne dépend jamais de Qt ; tout accès réseau passe par `Transport`, tout accès système par `Probes`.
- L'interface ne se fige jamais : réseau, téléchargements et installations passent par `ui/tasks.TaskRunner`.
- Ajouter une application = modifier `catalog.json` (+ PNG dans `assets/apps/`), jamais le code. Un nouveau *type*
  d'entrée (comme `kind: "tool"`) est une décision d'architecture : la documenter dans `docs/ARCHITECTURE.md`.
  Seule exception (2026-12-23) : la page « Applications à installer » de `packaging/reefkit.iss` a sa liste écrite
  à la main ; une application qui passe `available` y ajoute sa case (voir `docs/CATALOGUE.md`), un test l'exige.
- Ne jamais élargir `ALLOWED_OWNERS`, `http.ALLOWED_HOSTS` ou les règles d'extraction sans décision documentée.
- Ne jamais supprimer de données utilisateur des applications. Fermer une application : seulement ses instances
  identifiées par le chemin exact de son exécutable (`core/processes.py`), après confirmation, d'abord par une
  demande de fermeture normale ; un arrêt forcé exige une seconde confirmation explicite. Désinstaller :
  seulement via `core/uninstall.py` (jamais de suppression récursive d'un chemin non vérifié).
- Charte : `assets/design/reef_tokens.json` est une copie exacte du Reef Design System ; ne pas la modifier à la main,
  ajouter les valeurs manquantes dans `ui/theme.py:EXTENSIONS` avec leur provenance. Ne jamais inventer de mascotte.
- Ne jamais changer l'AppId Inno Setup de `packaging/reefkit.iss`.
- Accès développeur (`core/devaccess.py`) : jamais de `gh auth token`, de jeton dans le code, le catalogue, les
  journaux ou `developer.json` ; toujours vérifier les droits auprès de GitHub ; `developer.json` n'est jamais
  embarqué ni versionné avec de vrais dépôts. Le statut d'une application vient du catalogue, jamais de la
  visibilité de son dépôt.
- Commentaires en anglais, interface en français. Lancer `pytest`, `ruff check` et `validate_catalog.py` avant de
  livrer ; signaler toute vérification non faite.
- Pas de chemins absolus propres à un PC dans le code distribué.
