"""Ren'Py defines images from the files under ``game/images`` (name = lowercased file stem, subfolders ignored)."""
import pytest

from tests.test_renpy_rpa import graph_of, links, rpa


def project(tmp_path, script, files=()):
    game = tmp_path / "game"
    game.mkdir(parents=True)
    (game / "script.rpy").write_text(script, encoding="utf-8")
    for name in files:
        path = game / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    return tmp_path


def assets(graph):
    return {e["renpy_target"]: e["target"] for e in links(graph, "references_asset")}


def labels(graph):
    return {n["id"]: n["label"] for n in graph["nodes"]}


def unresolved(graph):
    return {(r["name"], r["status"]): r["candidates"] for n in graph["nodes"] for r in n.get("renpy_unresolved_refs", [])}


def resolved(graph):
    names = labels(graph)
    return {target: names[node] for target, node in assets(graph).items()}


def test_files_under_images_define_images_by_lowercased_stem_in_any_subfolder(tmp_path):
    graph = graph_of(project(
        tmp_path, "label start:\n    scene bg room\n    show eileen happy\n    show sylvie\n    show nothing\n",
        ["images/BG Room.jpg", "images/chars/eileen/Eileen Happy.png", "images/sylvie@2.webp", "gui/nothing.png"]))
    assert resolved(graph) == {
        "bg room": "images/BG Room.jpg", "eileen happy": "images/chars/eileen/Eileen Happy.png",
        "sylvie": "images/sylvie@2.webp"}
    assert unresolved(graph) == {("nothing", "absent"): []}


def test_two_files_for_one_name_stay_ambiguous_and_the_plain_file_wins_over_its_oversample(tmp_path):
    graph = graph_of(project(
        tmp_path, "label start:\n    scene twin\n    scene sharp\n    scene movie\n",
        ["images/a/twin.png", "images/b/twin.jpg", "images/sharp.png", "images/sharp@2.png", "images/movie.gif"]))
    assert resolved(graph) == {"sharp": "images/sharp.png"}
    assert unresolved(graph) == {("twin", "ambiguous"): ["game/images/a/twin.png", "game/images/b/twin.jpg"],
                                 ("movie", "absent"): []}


def test_an_image_statement_takes_precedence_even_when_it_is_not_a_file_path(tmp_path):
    script = ('image bg = "images/other.png"\nimage solid = Solid("#000")\nimage anim:\n    "images/anim.png"\n'
              'layeredimage eileen:\n    always "images/base.png"\n\n'
              'label start:\n    scene bg\n    scene solid\n    show anim\n    show eileen happy\n')
    graph = graph_of(project(tmp_path, script, [
        "images/other.png", "images/bg.png", "images/solid.png", "images/anim.png", "images/eileen happy.png"]))
    # Not a file path: the reference stops at the declaration, never at the same-named file.
    assert resolved(graph) == {"bg": "images/other.png", "solid": "solid", "anim": "anim",
                               "eileen happy": "eileen"}
    assert unresolved(graph) == {}


def test_automatic_image_inside_an_archive_and_loose_plus_archive_is_ambiguous(tmp_path):
    root = project(tmp_path, "label start:\n    scene packed\n    scene both\n", ["images/both.png"])
    rpa(root / "game" / "a.rpa", ["images/sub/packed.png", "images/both.png"])
    graph = graph_of(root)
    assert resolved(graph) == {"packed": "images/sub/packed.png"}
    assert len(unresolved(graph)[("both", "ambiguous")]) == 2


@pytest.mark.parametrize("command", [("update", ".", "--no-cluster"),
                                     ("extract", ".", "--incremental", "--code-only")])
def test_adding_and_removing_an_image_file_refreshes_links_without_touching_scripts(tmp_path, command):
    root = project(tmp_path, "label start:\n    scene later\n")
    assert assets(graph_of(root)) == {}
    (root / "game" / "images").mkdir()
    (root / "game" / "images" / "later.png").write_bytes(b"x")
    assert set(assets(graph_of(root, *command))) == {"later"}
    (root / "game" / "images" / "later.png").unlink()
    graph = graph_of(root, *command)
    assert assets(graph) == {}
    assert not [n for n in graph["nodes"] if n.get("asset_kind")]


def test_black_is_defined_by_renpy_and_leading_or_doubled_slashes_are_game_relative(tmp_path):
    graph = graph_of(project(
        tmp_path,
        'screen s():\n    imagebutton idle "/gallery/close_idle.png" hover "//menu/icon.png"\n'
        'label start:\n    scene black\n    show black\n    scene nowhere\n',
        ["gallery/close_idle.png", "menu/icon.png"]))
    assert set(resolved(graph)) == {"/gallery/close_idle.png", "//menu/icon.png"}
    assert unresolved(graph) == {("nowhere", "absent"): []}
