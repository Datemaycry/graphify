import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from graphify.renpy_project import project_graph


def test_archived_loose_and_compiled_scripts_keep_separate_origins(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    (game / "loose.rpy").write_text("label start:\n    jump archived\n", encoding="utf-8")
    (game / "compiled.rpyc").write_bytes(b"RENPY RPC2 synthetic")
    script = b"label archived:\n    call compiled\n    return\n"
    header = b"RPA-3.0 0000000000000000 00000000\n"
    (game / "scripts.rpa").write_bytes(header + script)

    def read_index(path):
        assert Path(path).name == "scripts.rpa"
        segment = SimpleNamespace(offset=len(header), length=len(script), prefix=b"")
        entry = SimpleNamespace(path="arc.rpy", size=len(script), segments=(segment,))
        return SimpleNamespace(format="RPA-3.0", entries=(entry,))

    output = tmp_path / "result.json"
    report = project_graph(game, output, lambda _: "label compiled:\n    return\n", read_index)
    graph = json.loads(output.read_text(encoding="utf-8"))
    assert set(report["scripts"]) == {"loose.rpy", "arc.rpy", "compiled.rpy"}
    assert report["scripts"]["arc.rpy"]["archive_entry"] == "arc.rpy"
    assert report["scripts"]["compiled.rpy"]["line_origin"] == "reconstructed"
    ids = {n["id"]: n["label"] for n in graph["nodes"]}
    assert {
        (ids[e["source"]], ids[e["target"]], e["source_location"])
        for e in graph.get("links", graph.get("edges", []))
        if e.get("context") in ("renpy_jump", "renpy_call")
    } == {("start", "archived", "L2"), ("archived", "compiled", "L2")}


def test_duplicate_archived_source_is_reported_without_selecting_one(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    (game / "safe.rpy").write_text("label start:\n    jump ambiguous\n", encoding="utf-8")
    (game / "duplicate.rpy").write_text("label ambiguous:\n    return\n", encoding="utf-8")
    (game / "duplicate.rpa").write_bytes(b"index")
    entry = SimpleNamespace(path="duplicate.rpy", size=0, segments=())
    output = tmp_path / "result.json"
    report = project_graph(game, output, None, lambda _: SimpleNamespace(format="RPA-3.0", entries=(entry,)))
    assert report["skipped"] == [{
        "script": "duplicate.rpy", "reason": "ambiguous",
        "candidates": ["duplicate.rpa::duplicate.rpy", "duplicate.rpy"],
    }]
    assert "duplicate.rpy" not in report["scripts"]


@pytest.mark.parametrize("name", ["../outside.rpy", "sub/file:rpy.rpy", "COM1.rpy"])
def test_archive_rejects_escaping_and_special_script_paths(tmp_path, name):
    game = tmp_path / "game"
    game.mkdir()
    (game / "pack.rpa").write_bytes(b"index")
    entry = SimpleNamespace(path=name, size=0, segments=())
    output = tmp_path / "result.json"
    with pytest.raises(ValueError, match="Invalid script path"):
        project_graph(game, output, None, lambda _: SimpleNamespace(format="RPA-3.0", entries=(entry,)))
    assert not output.exists()
