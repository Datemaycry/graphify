---
name: renpy-graphify
description: Guide l’extraction statique Ren’Py dans Graphify. À utiliser pour modifier ou vérifier le classement des fichiers .rpy, les labels, les menus nommés, les sauts et leur résolution incrémentale.
---

# Cartographier Ren’Py dans Graphify

Lis `graphify/extractors/renpy.py` et les tests pertinents de `tests/test_renpy.py`. Travaille en code seul, hors ligne, avec de petites fixtures dans un répertoire temporaire. Analyse les fichiers du jeu comme du texte. N’exécute aucun script du jeu et ne désérialise aucun fichier compilé ou index d’archive.

## Menus nommés

La [documentation Ren’Py](https://renpy.org/doc/html/menus.html) traite `menu nom:` comme un point d’entrée équivalent à un label placé juste avant le menu. Pour ajouter ce support, réutilise la résolution des labels globaux et conserve le fichier et la ligne de déclaration. Un `menu:` sans nom ne crée aucune cible nommée. La syntaxe des options du menu reste hors de ce lot.

## Vérification

1. Écris un test qui échoue avant le changement. Relie un `jump` statique au menu nommé dans un autre fichier. Une cible absente ou ambiguë ne doit produire aucun lien résolu. Préserve l’exclusion des blocs `screen`, `testcase`, `testsuite` et Python.
2. Contrôle détection, classement, sélection de l’extracteur et graphe final. Si la résolution change, compare reconstruction complète, `extract` incrémental et `update` sur les mêmes fixtures.
3. Relance `python -m pytest tests/test_renpy.py -q`. Si le corpus Ren’Py Nexus est accessible, analyse une seule copie de Tutorial 8.2. Vérifie `jump demo_transitions_menu` et conserve séparément la fixture où `jump missing_destination` doit rester sans lien.
4. Donne le SHA, les commandes, les résultats et les limites en quelques lignes. Signale la portée du graphe et régénère-le hors ligne lorsque le code indexable ou le moteur change.

Dans le graphe actuel, les sauts statiques utilisent `calls` avec `context=renpy_jump`. Après fusion de plusieurs relations sur une paire, certaines preuves gardent le fichier et la ligne sans conserver le type d’instruction. Ces arêtes décrivent des transferts possibles.
