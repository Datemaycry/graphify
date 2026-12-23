"""Screen actions Jump/Call/Show/ShowMenu/ToggleScreen with a literal name are references like the statements."""
from tests.test_renpy_auto_images import project, unresolved
from tests.test_renpy_rpa import graph_of, links


def test_screen_actions_link_labels_and_screens_and_report_the_missing_ones(tmp_path):
    script = ('screen menu_a():\n'
              '    textbutton "a" action Jump("cible")\n'
              '    imagebutton action [Hide("menu_a"), Call(\'routine\'), Show("autre")]\n'
              '    textbutton "b" action ShowMenu("reglages")\n'
              '    textbutton "c" action Jump("perdu")\n'
              '    textbutton "d" action Jump(variable)\n'
              '    textbutton "Jump(\'faux\')" action renpy.Call("jamais")\n'
              '    use autre\n'
              'screen autre():\n    text "x"\nscreen reglages():\n    text "y"\n'
              'label start:\n    call screen menu_a\nlabel cible:\n    return\nlabel routine:\n    return\n')
    graph = graph_of(project(tmp_path, script))
    names = {n["id"]: n["label"] for n in graph["nodes"]}
    from_screen = {(names[e["source"]], names[e["target"]]) for relation in ("calls", "references_screen")
                   for e in links(graph, relation) if names[e["source"]] == "menu_a"}
    assert from_screen == {("menu_a", "cible"), ("menu_a", "routine"), ("menu_a", "autre"), ("menu_a", "reglages")}
    refs = {r["name"] for n in graph["nodes"] for r in n.get("_renpy_refs", [])}
    assert "perdu" in refs and not refs & {"faux", "jamais", "variable"}
    assert ("expression", "unverified") in unresolved(graph)
