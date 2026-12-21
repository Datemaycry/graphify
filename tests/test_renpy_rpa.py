"""RPA-3.0 index reader and asset/screen resolution: bounds, refusals, ambiguity."""
import json
import os
import pickle
import subprocess
import sys
import zlib

import pytest

from graphify.renpy_rpa import RpaError, normalize_asset_path, read_rpa3_index

KEY = 0x13572468
HEADER = b"RPA-3.0 %016x %08x\n"


def rpa(path, entries, payload=b"x" * 8, index=None):
    start = len(HEADER % (0, KEY))
    table = {n: [(start ^ KEY, len(payload) ^ KEY)] for n in entries}
    blob = zlib.compress(pickle.dumps(table if index is None else index, protocol=2))
    path.write_bytes(HEADER % (start + len(payload), KEY) + payload + blob)
    return path


def test_reads_only_valid_inner_paths(tmp_path):
    names = read_rpa3_index(rpa(tmp_path / "a.rpa", ["audio/a.ogg", "../evil.ogg", "/abs.ogg", "x\\y.ogg", "c:/w.ogg", "a//b.ogg"]))
    assert names == {"audio/a.ogg"}


def test_rpa2_index_reads_only_in_bounds_entries(tmp_path):
    header = b"RPA-2.0 %016x\n"
    start = len(header % 0)
    payload = b"OggS"
    index = {
        "audio/ok.ogg": [(start, len(payload))],
        "audio/beyond.ogg": [(start, len(payload) + 1)],
    }
    archive = tmp_path / "legacy.rpa"
    archive.write_bytes(header % (start + len(payload)) + payload + zlib.compress(pickle.dumps(index)))
    assert read_rpa3_index(archive) == {"audio/ok.ogg"}


def test_entry_outside_the_data_area_is_refused(tmp_path):
    bad = {"audio/a.ogg": [(10 ** 9 ^ KEY, 4 ^ KEY)], "audio/b.ogg": [(34 ^ KEY, 2 ^ KEY)]}
    assert read_rpa3_index(rpa(tmp_path / "a.rpa", [], index=bad)) == {"audio/b.ogg"}


class Boom:
    def __reduce__(self):
        return (os.system, ("echo pwned > pwned.txt",))


def test_index_pickle_cannot_run_code(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RpaError):
        read_rpa3_index(rpa(tmp_path / "a.rpa", [], index={"a.ogg": Boom()}))
    assert not (tmp_path / "pwned.txt").exists()


@pytest.mark.parametrize("header", [b"RPA-2.0 0000000000000010 13572468\n", b"RPA-3.0 zz 13572468\n", b"RPA-3.0 %016x %08x\n" % (10 ** 6, KEY), b"junk"])
def test_bad_headers_are_refused(tmp_path, header):
    (tmp_path / "a.rpa").write_bytes(header + b"data")
    with pytest.raises(RpaError):
        read_rpa3_index(tmp_path / "a.rpa")


def test_decompression_bomb_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr("graphify.renpy_rpa.MAX_INDEX", 1024)
    with pytest.raises(RpaError):
        read_rpa3_index(rpa(tmp_path / "a.rpa", [f"audio/{i}.ogg" for i in range(500)]))


def test_path_normalisation():
    assert normalize_asset_path("audio/theme.ogg") == "audio/theme.ogg"
    assert all(normalize_asset_path(v) is None for v in ["", "..", "a/../b", "/a", "a\\b", "C:/a", "a\0b", "a//b", "./a"])


def graph_of(tmp_path, *args):
    out = subprocess.run([sys.executable, "-m", "graphify", *(args or ("extract", ".", "--code-only"))], cwd=tmp_path,
                         env={**os.environ, "GRAPHIFY_BACKEND": "none"}, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stdout + out.stderr
    return json.loads((tmp_path / "graphify-out" / "graph.json").read_text(encoding="utf-8"))


def links(graph, relation):
    return [e for e in graph.get("links", graph.get("edges", [])) if e.get("relation") == relation]


def test_update_after_removing_archive_matches_clean_extraction(tmp_path):
    script = 'label start:\n    play music "audio/theme.ogg"\n    play sound "audio/keep.ogg"\n'
    (tmp_path / "script.rpy").write_text(script, encoding="utf-8")
    archive = tmp_path / "sound.rpa"
    rpa(archive, ["audio/theme.ogg"])
    rpa(tmp_path / "keep.rpa", ["audio/keep.ogg"])
    initial = graph_of(tmp_path)
    assert len(links(initial, "references_asset")) == 2

    archive.unlink()
    updated = graph_of(tmp_path, "update", ".", "--no-cluster")

    clean = tmp_path.parent / "clean"
    clean.mkdir()
    (clean / "script.rpy").write_text(script, encoding="utf-8")
    rpa(clean / "keep.rpa", ["audio/keep.ogg"])
    rebuilt = graph_of(clean)
    assert {node["id"] for node in updated["nodes"]} == {node["id"] for node in rebuilt["nodes"]}
    fields = ("source", "target", "source_file", "source_location", "context", "renpy_target")
    assert {
        tuple(edge[field] for field in fields) for edge in links(updated, "references_asset")
    } == {
        tuple(edge[field] for field in fields) for edge in links(rebuilt, "references_asset")
    }


@pytest.mark.parametrize("entries", [["audio/new.ogg"], ["audio/old.ogg", "audio/new.ogg"]])
def test_update_after_replacing_archive_matches_clean_extraction(tmp_path, entries):
    script = (
        'label start:\n    play music "audio/old.ogg"\n    play sound "audio/new.ogg"\n'
    )
    (tmp_path / "script.rpy").write_text(script, encoding="utf-8")
    archive = rpa(tmp_path / "sound.rpa", ["audio/old.ogg"])
    initial = graph_of(tmp_path)
    assert {edge["renpy_target"] for edge in links(initial, "references_asset")} == {"audio/old.ogg"}

    rpa(archive, entries)
    updated = graph_of(tmp_path, "update", ".", "--no-cluster")

    clean = tmp_path / "clean"
    clean.mkdir()
    (clean / "script.rpy").write_text(script, encoding="utf-8")
    rpa(clean / archive.name, entries)
    rebuilt = graph_of(clean)
    for graph in (updated, rebuilt):
        assert {node["rpa_path"] for node in graph["nodes"] if node.get("rpa_archive")} == set(entries)
        assert {edge["renpy_target"] for edge in links(graph, "references_asset")} == set(entries)


@pytest.mark.parametrize("loose_asset", [False, True])
def test_update_after_adding_archive_matches_clean_extraction(tmp_path, loose_asset):
    script = 'label start:\n    play music "audio/theme.ogg"\n    return\n'
    project = tmp_path / "project"
    clean = tmp_path / "clean"
    for folder in (project, clean):
        folder.mkdir()
        (folder / "script.rpy").write_text(script, encoding="utf-8")
        if loose_asset:
            (folder / "audio").mkdir()
            (folder / "audio" / "theme.ogg").write_bytes(b"OggS")
    initial = graph_of(project)
    assert len(links(initial, "references_asset")) == int(loose_asset)
    graph_of(project, "update", ".", "--no-cluster")

    for folder in (project, clean):
        rpa(folder / "sound.rpa", ["audio/theme.ogg"])
    updated = graph_of(project, "update", ".", "--no-cluster")
    rebuilt = graph_of(clean)
    assert {node["id"] for node in updated["nodes"]} == {node["id"] for node in rebuilt["nodes"]}
    for graph in (updated, rebuilt):
        assert [edge["renpy_target"] for edge in links(graph, "references_asset")] == (
            [] if loose_asset else ["audio/theme.ogg"]
        )


@pytest.mark.parametrize("event_type", ["created", "modified", "deleted", "moved"])
def test_watch_dispatches_archive_changes_without_semantic_flag(tmp_path, monkeypatch, event_type):
    events = pytest.importorskip("watchdog.events")
    from watchdog import observers
    from watchdog.observers import polling
    from graphify import watch as watch_mod

    archive = tmp_path / "sound.rpa"
    if event_type != "deleted":
        rpa(archive, ["audio/theme.ogg"])
    event = {
        "created": events.FileCreatedEvent(str(archive)),
        "modified": events.FileModifiedEvent(str(archive)),
        "deleted": events.FileDeletedEvent(str(archive)),
        "moved": events.FileMovedEvent(str(tmp_path / "download.tmp"), str(archive)),
    }[event_type]

    class Observer:
        def schedule(self, handler, path, *, recursive, event_filter):
            self.handler = handler

        def start(self):
            self.handler.on_any_event(event)

        def stop(self):
            pass

        def join(self):
            pass

    rebuilt = []
    ticks = iter((None,))

    def sleep(_):
        if next(ticks, False) is False:
            raise KeyboardInterrupt

    monkeypatch.setattr(observers, "Observer", Observer)
    monkeypatch.setattr(polling, "PollingObserver", Observer)
    monkeypatch.setattr(watch_mod.time, "sleep", sleep)
    monkeypatch.setattr(watch_mod, "_rebuild_code", lambda path, **kwargs: rebuilt.append((path, kwargs)))
    watch_mod.watch(tmp_path, debounce=0)

    assert rebuilt == [(tmp_path, {"changed_paths": [archive]})]
    assert not (tmp_path / "graphify-out" / "needs_update").exists()


@pytest.mark.parametrize("options", [(), ("--no-cluster",)])
def test_incremental_extract_after_archive_only_changes(tmp_path, options):
    script = 'label start:\n    play music "audio/a.ogg"\n    play sound "audio/b.ogg"\n'
    project = tmp_path / "project"
    project.mkdir()
    (project / "script.rpy").write_text(script, encoding="utf-8")
    archive = project / "sound.rpa"
    graph_of(project, "extract", ".", "--code-only", *options)

    for step, entries in enumerate((["audio/a.ogg"], ["audio/b.ogg"], [])):
        clean = tmp_path / f"clean-{step}"
        clean.mkdir()
        (clean / "script.rpy").write_text(script, encoding="utf-8")
        if entries:
            rpa(archive, entries)
            rpa(clean / archive.name, entries)
        else:
            archive.unlink()
        updated = graph_of(project, "extract", ".", "--incremental", "--code-only", *options)
        rebuilt = graph_of(clean, "extract", ".", "--code-only", *options)
        assert {node["id"] for node in updated["nodes"]} == {node["id"] for node in rebuilt["nodes"]}
        for graph in (updated, rebuilt):
            assert {edge["renpy_target"] for edge in links(graph, "references_asset")} == set(entries)


def test_absent_ambiguous_and_dynamic_targets_give_no_link(tmp_path):
    (tmp_path / "game").mkdir()
    g = tmp_path / "game"
    rpa(g / "a.rpa", ["audio/both.ogg"])
    rpa(g / "b.rpa", ["audio/both.ogg"])
    (g / "audio").mkdir()
    (g / "audio" / "loose.ogg").write_bytes(b"OggS")
    rpa(g / "c.rpa", ["audio/loose.ogg"])  # loose file AND archive entry: ambiguous
    (g / "screens.rpy").write_text("screen twice():\n    pass\nscreen twice():\n    pass\n", encoding="utf-8")
    (g / "script.rpy").write_text(
        "label start:\n"
        '    play music "audio/both.ogg"\n'
        '    play music "audio/loose.ogg"\n'
        '    play music "audio/missing.ogg"\n'
        '    play music "../outside.ogg"\n'
        '    play music "audio/[track].ogg"\n'
        "    call screen twice\n"
        "    call screen nowhere\n"
        "    scene unknown\n"
        "    scene expression 'x'\n"
        "    return\n", encoding="utf-8")
    graph = graph_of(tmp_path)
    assert links(graph, "references_asset") == []
    assert links(graph, "references_screen") == []


def test_loose_audio_under_game_dir_and_call_edge_survive(tmp_path):
    g = tmp_path / "game"
    (g / "audio").mkdir(parents=True)
    (g / "audio" / "t.ogg").write_bytes(b"OggS")
    (g / "script.rpy").write_text('label start:\n    play sound "audio/t.ogg"\n    jump end\nlabel end:\n    return\n', encoding="utf-8")
    graph = graph_of(tmp_path)
    (asset,) = links(graph, "references_asset")
    target = next(n for n in graph["nodes"] if n["id"] == asset["target"])
    assert target["source_file"] == "game/audio/t.ogg" and asset["source_file"] == "game/script.rpy"
    assert len([e for e in graph["links"] if e.get("context") == "renpy_jump"]) == 1


def test_unreadable_archive_leaves_loose_reference_unverified(tmp_path):
    (tmp_path / "sound.rpa").write_bytes(b"not an RPA index")
    (tmp_path / "audio").mkdir()
    (tmp_path / "audio" / "theme.ogg").write_bytes(b"OggS")
    (tmp_path / "script.rpy").write_text(
        'label start:\n    play music "audio/theme.ogg"\n', encoding="utf-8",
    )
    graph = graph_of(tmp_path)
    assert not links(graph, "references_asset")
    (ref,) = [item for node in graph["nodes"] for item in node.get("renpy_unresolved_refs", [])]
    assert ref["status"] == "unverified" and ref["candidates"] == ["audio/theme.ogg", "sound.rpa"]


def test_update_after_invalid_archive_does_not_keep_a_confirmed_reference(tmp_path):
    (tmp_path / "script.rpy").write_text(
        'label start:\n    play music "audio/theme.ogg"\n', encoding="utf-8",
    )
    archive = rpa(tmp_path / "sound.rpa", ["audio/theme.ogg"])
    assert len(links(graph_of(tmp_path), "references_asset")) == 1
    archive.write_bytes(b"not an RPA index")
    updated = graph_of(tmp_path, "update", ".", "--no-cluster")
    assert not links(updated, "references_asset")
    (ref,) = [item for node in updated["nodes"] for item in node.get("renpy_unresolved_refs", [])]
    assert ref["status"] == "unverified"


def test_same_archive_and_entry_names_in_two_games_stay_distinct(tmp_path):
    for name in ("first", "second"):
        game = tmp_path / name / "game"
        game.mkdir(parents=True)
        (game / "script.rpy").write_text(
            'label start:\n    play music "audio/theme.ogg"\n', encoding="utf-8",
        )
        rpa(game / "sound.rpa", ["audio/theme.ogg"])
    graph = graph_of(tmp_path)
    by_id = {node["id"]: node for node in graph["nodes"]}
    assert {
        (edge["source_file"], by_id[edge["target"]]["source_file"])
        for edge in links(graph, "references_asset")
    } == {
        ("first/game/script.rpy", "first/game/sound.rpa"),
        ("second/game/script.rpy", "second/game/sound.rpa"),
    }
