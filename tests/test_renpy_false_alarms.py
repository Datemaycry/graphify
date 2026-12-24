"""What a Ren'Py game does on purpose is not a fault: built names, partial playback, capitals in archives, guarded jumps."""
from tests.test_renpy_auto_images import assets, project, unresolved
from tests.test_renpy_rpa import graph_of, rpa


def refs(graph):
    return {(r["name"], bool(r.get("guarded"))) for n in graph["nodes"] for r in n.get("_renpy_refs", [])}


def test_a_name_built_while_playing_is_not_read_as_its_first_part(tmp_path):
    script = ('screen s(i):\n'
              '    textbutton "a" action Call("scene_" + i + "_end")\n'
              '    textbutton "b" action Jump("page_%s" % i)\n'
              '    textbutton "c" action Jump("whole", "extra")\n'
              '    add "gui/logo_" + i + ".png"\n'
              '    imagebutton:\n        idle "gui/btn_{}.png".format(i)\n'
              'label start:\n    play music "audio/track" + extension\n')
    graph = graph_of(project(tmp_path, script))
    assert refs(graph) == {("whole", False)}
    assert {status for _, status in unresolved(graph)} == {"unverified"}


def test_partial_playback_marks_are_not_part_of_the_file_name(tmp_path):
    script = ('label start:\n    play music "<from 10.0 to 20>audio/theme.mp3"\n    play sound "<silence 1.5>"\n')
    graph = graph_of(project(tmp_path, script, ["audio/theme.mp3"]))
    assert set(assets(graph)) == {"audio/theme.mp3"}
    assert not unresolved(graph)


def test_capitals_do_not_count_inside_an_archive_either(tmp_path):
    root = project(tmp_path, 'label start:\n    play music "audio/Music/Theme_Calm.mp3"\n')
    rpa(root / "game" / "audio.rpa", ["audio/music/Theme_calm.mp3"])
    graph = graph_of(root)
    assert set(assets(graph)) == {"audio/Music/Theme_Calm.mp3"}
    assert not unresolved(graph)


def test_a_jump_behind_an_existence_test_is_marked_as_guarded(tmp_path):
    script = ('label start:\n'
              '    if renpy.loadable("extra.rpy"):\n        call extra_setup\n'
              '    elif renpy.has_label("bonus"):\n        jump bonus\n'
              '    else:\n        jump nowhere\n'
              '    if not renpy.loadable("extra.rpy"):\n        jump elsewhere\n'
              '    call twice\n'
              '    if renpy.has_label("twice"):\n        call twice\n')
    graph = graph_of(project(tmp_path, script))
    assert refs(graph) == {("extra_setup", True), ("bonus", True), ("nowhere", False), ("elsewhere", False), ("twice", False)}


def test_capitals_do_not_count_for_a_loose_file_on_any_system(tmp_path):
    graph = graph_of(project(tmp_path, 'label start:\n    play music "audio/Theme.mp3"\n', ["audio/theme.mp3"]))
    assert set(assets(graph)) == {"audio/Theme.mp3"}
    assert [n["source_file"] for n in graph["nodes"] if n.get("asset_kind")] == ["game/audio/theme.mp3"]
    assert not unresolved(graph)
