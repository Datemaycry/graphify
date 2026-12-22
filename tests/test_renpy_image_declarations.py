"""Images written in screens (``add``, ``imagebutton``) and images declared by an expression."""
from tests.test_renpy_auto_images import assets, project, unresolved
from tests.test_renpy_rpa import graph_of, links


def pairs(graph):
    """(line, written target, label of the node reached, file:line of that node)."""
    nodes = {n["id"]: n for n in graph["nodes"]}
    # One edge per pair of nodes: repeated references are listed under also_seen.
    return sorted(
        (int(site["source_location"][1:]), e["renpy_target"], nodes[e["target"]]["label"],
         nodes[e["target"]].get("source_location"))
        for e in links(graph, "references_asset") for site in (e, *e.get("also_seen", [])))


def test_an_image_declared_by_an_expression_links_to_its_declaration(tmp_path):
    script = ('image solid = Solid("#000")\n'           # 1
              'image anim:\n    "images/anim.png"\n'    # 2
              'image alias = "solid"\n'                 # 4
              'layeredimage eileen:\n    always "x"\n\n'  # 5
              'label start:\n'                          # 8
              '    scene solid\n    show anim\n    show alias\n    show eileen happy\n')
    graph = graph_of(project(tmp_path, script, ["images/solid.png"]))
    assert pairs(graph) == [
        (4, "solid", "solid", "L1"), (9, "solid", "solid", "L1"), (10, "anim", "anim", "L2"),
        (11, "alias", "alias", "L4"), (12, "eileen happy", "eileen", "L5")]
    assert unresolved(graph) == {}


def test_two_declarations_of_one_name_stay_ambiguous(tmp_path):
    script = 'image x = Solid("#000")\nimage x = Solid("#fff")\nlabel start:\n    show x\n'
    graph = graph_of(project(tmp_path, script))
    assert assets(graph) == {}
    assert len(unresolved(graph)[("x", "ambiguous")]) == 2


def test_add_and_imagebutton_in_screens_reference_names_and_files(tmp_path):
    script = ('image logo = Solid("#000")\n'                       # 1
              'screen hud():\n'                                    # 2
              '    add "logo" zoom 0.5\n'                          # 3
              '    add "gui/bar.png"\n'                            # 4
              "    add 'panel.png'\n"                              # 5  found under images/
              '    imagebutton idle "gui/idle.png" hover "logo":\n'  # 6
              '        selected_idle "auto_name"\n'                # 7  automatic image
              '    add "#000"\n    add Solid("#fff")\n    add some_variable\n'
              '    add "gui/[name].png"\n'                         # 11 dynamic
              '    imagebutton auto "gui/b_%s.png"\n'              # 12 dynamic
              '    frame:\n        background "gui/missing.png"\n'  # 14
              '    text "add \\"nothing.png\\""\n')
    graph = graph_of(project(tmp_path, script, [
        "gui/bar.png", "images/panel.png", "gui/idle.png", "images/sub/auto_name.png"]))
    assert [(line, target, label) for line, target, label, _ in pairs(graph)] == [
        (3, "logo", "logo"), (4, "gui/bar.png", "gui/bar.png"), (5, "panel.png", "images/panel.png"),
        (6, "gui/idle.png", "gui/idle.png"), (6, "logo", "logo"),
        (7, "auto_name", "images/sub/auto_name.png")]
    assert {(r["line"], r["status"]) for n in graph["nodes"] for r in n.get("renpy_unresolved_refs", [])} == {
        ("L11", "unverified"), ("L12", "unverified"), ("L14", "absent")}


def test_declaration_links_survive_an_incremental_update_of_the_caller_only(tmp_path):
    root = project(tmp_path, 'image solid = Solid("#000")\n')
    caller = root / "game" / "caller.rpy"
    caller.write_text("label start:\n    return\n", encoding="utf-8")
    graph_of(root)
    caller.write_text("label start:\n    scene solid\n", encoding="utf-8")
    graph = graph_of(root, "update", ".", "--no-cluster")
    assert [p[1:] for p in pairs(graph)] == [("solid", "solid", "L1")]


def test_a_solid_colour_declaration_is_not_a_missing_image(tmp_path):
    graph = graph_of(project(tmp_path, 'image red = "#c00"\nlabel start:\n    scene red\n'))
    assert unresolved(graph) == {}
    assert [p[1:3] for p in pairs(graph)] == [("red", "red")]
