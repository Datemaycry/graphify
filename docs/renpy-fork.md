# Recette Ren’Py du fork

Installer le fork depuis son dépôt avec l’interpréteur Python 3.14.6 et les versions consignées dans `uv.lock`. L’extra `watch` fournit watchdog 6.0.0. Les mêmes commandes `uv` sont prévues pour Windows et Linux.

```text
uv sync --locked --extra watch --group dev
uv run --no-sync python -m pytest -q tests/test_renpy.py tests/test_renpy_project.py tests/test_renpy_projection.py tests/test_renpy_rpa.py
uv run --no-sync python scripts/renpy-archive-smoke.py
```

Le script de recette utilise uniquement des données synthétiques dans un répertoire temporaire et positionne `GRAPHIFY_BACKEND=none`. Il passe du graphe brut à la sortie clusterisée, lance le watcher, revient à l’extraction incrémentale, puis vérifie qu’une mise à jour à vide ne réécrit pas le graphe. Il mesure ensuite l’extraction et les mises à jour sur 121 scripts.

## Informations exportées

- Labels et menus nommés, appels et sauts statiques.
- Appels, affichage et inclusion statiques d’écrans. `use` part de l’écran qui le contient. `source_file` et `source_location` situent l’instruction.
- Références statiques d’images et de sons, fichiers libres ou entrées des index RPA-2.0 et RPA-3.0. L’identifiant d’une entrée inclut son chemin d’archive par rapport au corpus.
- Images automatiques : sans instruction `image` pour le nom demandé, les fichiers `.png`, `.jpg`, `.jpeg`, `.webp`, `.avif` et `.svg` de `game/images/` (sous-dossiers et entrées RPA compris) définissent l’image par leur nom en minuscules ; un suffixe `@2` est une variante, écartée si le fichier simple existe. Une instruction `image` reste prioritaire : si elle n’est pas un chemin de fichier littéral, ou s’il s’agit d’une `layeredimage`, la référence pointe vers un nœud de déclaration (nom, fichier, ligne). Les chaînes de `add` et des boutons image des écrans sont suivies (chemin, ou nom d’image) ; les valeurs avec `[…]` ou `%s` sont `unverified`. Non pris en compte : `config.image_directories`, `config.image_extensions`, `renpy.image()` en Python, la sélection d’attributs de Ren’Py.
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

La matrice des paires RPC2 mesure les lignes concordantes avec les originaux. Les écrans et leurs inclusions sont incomplets (81 déclarations sur 127 et 5 `use` sur 33 lors de la recette initiale). Le graphe compilé est limité aux labels, y compris les labels locaux qualifiés, aux menus et aux sauts et appels statiques. Les lignes sont indiquées comme reconstituées. Le contenu audio et graphique n’est pas projeté.

Pour rafraîchir la projection, utiliser une sortie dédiée dès la première génération.

```text
python -m graphify.renpy_project --nexus <checkout-nexus> project <dossier-game> <projection.json> --update
python -m graphify.renpy_project --nexus <checkout-nexus> project <dossier-game> <projection.json> --watch
python -m graphify.renpy_project --nexus <checkout-nexus> project <dossier-game> <projection.json> --update --compare-nexus
```

`--watch` vérifie les entrées toutes les cinq secondes. Quand les scripts n’ont pas changé, le JSON reste identique. Pour un checkout Nexus épinglé, le dossier adjacent `projection.json.cache` conserve le texte reconstruit privé. Il peut être supprimé une fois le watcher arrêté. Quand un script change, seuls les compilés dont le cache manque ou diffère sont reconstruits. Les liens sont recalculés sur tout le corpus pour retirer ceux qui ont perdu leur cible. Les anciennes projections sans identifiant de projet doivent être recréées dans un nouveau fichier.

`--compare-nexus` demande les dépendances du scanner Nexus dans l’environnement Python. La recette utilise le checkout `8bff5e3c4f3f37764956f92a5de42bb616f0f976` avec Pillow 12.3.0 sous Windows. Chaque fichier comparé doit avoir la même empreinte SHA-256 dans les deux outils. Le rapport compare les noms de labels et menus sur tout le corpus et les sites d’appel d’écrans sur les sources originales. Cette mesure porte sur les scripts lus, y compris le texte reconstruit. Elle ne mesure pas le comportement dans le moteur Ren’Py.
