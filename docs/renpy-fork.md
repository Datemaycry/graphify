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

Les commandes principales lisent les en-têtes et les index RPA bornés. Elles résolvent les ressources statiques sans charger leur contenu. Tutoriel 8.2 fournit un corpus d’écrans et de scripts, et les archives de test sont synthétiques.

## Projection des jeux distribués

La commande facultative `renpy_project` lit les scripts libres et les entrées de scripts des archives. Elle utilise le lecteur RPA et le décompilateur vendus dans un checkout local de confiance de Ren’Py Nexus. Les scripts projetés sont temporaires. Graphify fonctionne hors ligne avec le backend désactivé.

```text
python -m graphify.renpy_project --nexus <checkout-nexus> matrix <checkout-nexus>/vendor/unrpyc/testcases
python -m graphify.renpy_project --nexus <checkout-nexus> project <dossier-game> <nouveau-graphe.json>
```

Le dossier `game` est lu seulement et la sortie doit être nouvelle et extérieure. Pour un même chemin logique, les sources `.rpy` ont priorité sur les fichiers compilés. Plusieurs sources au même niveau de priorité sont signalées comme ambiguës et écartées. Chaque nœud exporté indique le chemin physique relatif au jeu, l’entrée interne éventuelle, l’empreinte des octets lus et l’origine de sa ligne.

La matrice des 28 paires RPC2 retrouve les 85 labels ou menus du texte sur les mêmes lignes, avec deux labels supplémentaires dans le texte reconstitué. Les 25 sauts et 28 appels statiques concordent. Les écrans et leurs inclusions sont incomplets (81 déclarations sur 127 et 5 `use` sur 33). Le graphe compilé est donc limité aux labels, menus, sauts et appels statiques. Les lignes sont indiquées comme reconstituées. Le contenu audio et graphique n’est pas projeté, et ces références ne sont pas présentées comme vérifiées.

Cette projection régénère un nouveau JSON. `watch` et les mises à jour incrémentales du fork s’appliquent aux graphes natifs, avec scripts libres et ressources RPA indexées.
