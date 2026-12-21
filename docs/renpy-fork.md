# Recette Ren’Py du fork

Installer le fork depuis son dépôt avec l’interpréteur Python 3.14.6 et les versions consignées dans `uv.lock`. L’extra `watch` fournit watchdog 6.0.0. Les mêmes commandes `uv` sont prévues pour Windows et Linux.

```text
uv sync --locked --extra watch --group dev
uv run --no-sync python -m pytest -q tests/test_renpy.py tests/test_renpy_project.py tests/test_renpy_rpa.py
uv run --no-sync python scripts/renpy-archive-smoke.py
```

Le script de recette utilise uniquement des données synthétiques dans un répertoire temporaire et positionne `GRAPHIFY_BACKEND=none`. Il passe du graphe brut à la sortie clusterisée, lance le watcher, revient à l’extraction incrémentale, puis vérifie qu’une mise à jour à vide ne réécrit pas le graphe. Il mesure ensuite l’extraction et les mises à jour sur 121 scripts.

## Informations exportées

- Labels et menus nommés, appels et sauts statiques.
- Appels, affichage et inclusion statiques d’écrans. `use` part de l’écran qui le contient. `source_file` et `source_location` situent l’instruction.
- Références statiques d’images et de sons, fichiers libres ou entrées des index RPA-2.0 et RPA-3.0. L’identifiant d’une entrée inclut son chemin d’archive par rapport au corpus.
- `renpy_unresolved_refs` décrit les références absentes, ambiguës ou reconnues comme dynamiques. Une référence non résolue ne crée aucun lien certain.

## Périmètre

La lecture des archives porte sur l’en-tête et l’index borné. Les ressources et scripts situés à l’intérieur des archives restent des données. Les scripts compilés `.rpyc` et les références calculées pendant l’exécution ne sont pas interprétés. Tutoriel 8.2 fournit un corpus d’écrans et de scripts, les cas d’archives sont couverts par des fixtures synthétiques.
