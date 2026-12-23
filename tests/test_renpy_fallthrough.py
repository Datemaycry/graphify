"""A label that the script runs into (no jump/return before it) is marked: it is not unreached."""
from tests.test_renpy_auto_images import project
from tests.test_renpy_rpa import graph_of


def test_labels_reached_by_running_on_are_marked(tmp_path):
    script = ('label start:\n    "a"\nlabel suite:\n    jump fin\n\ndefine x = 1\nscreen s():\n    text "t"\n'
              'label apres_jump:\n    if x:\n        return\nlabel apres_if:\n    python:\n        pass\n'
              'label apres_python:\n    return\nlabel apres_return:\n    return\nlabel fin:\n    return\n')
    graph = graph_of(project(tmp_path, script))
    assert {n["label"] for n in graph["nodes"] if n.get("_renpy_fallthrough")} == {"suite", "apres_if", "apres_python"}
