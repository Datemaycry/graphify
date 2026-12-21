"""Integration test for the fork's native Ren'Py project extraction."""
import base64
import json
import os
import pickle
import subprocess
import sys
import zlib


def write_rpa(path, name, payload):
    """Write a synthetic RPA-3.0 with one entry and a data-only index."""
    key = 0x13572468
    header = b"RPA-3.0 %016x %08x\n"
    start = len(header % (0, key))
    index = {name: [(start ^ key, len(payload) ^ key)]}
    path.write_bytes(
        header % (start + len(payload), key)
        + payload
        + zlib.compress(pickle.dumps(index, protocol=4))
    )


def test_renpy_project_with_loose_and_archived_assets(tmp_path):
    (tmp_path / "images").mkdir()
    (tmp_path / "images" / "title.png").write_bytes(base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
        "/x8AAwMCAO+jR1sAAAAASUVORK5CYII="
    ))
    write_rpa(tmp_path / "sound.rpa", "audio/theme.ogg", b"OggS synthetic fixture")
    (tmp_path / "screens.rpy").write_text("screen inventory():\n    text \"Inventory\"\n", encoding="utf-8")
    (tmp_path / "script.rpy").write_text(
        'image title = "images/title.png"\n'
        'label start:\n'
        '    call screen inventory\n'
        '    scene title\n'
        '    play music "audio/theme.ogg"\n'
        '    return\n',
        encoding="utf-8",
    )
    extraction = subprocess.run(
        [sys.executable, "-m", "graphify", "extract", ".", "--code-only"],
        cwd=tmp_path,
        env={**os.environ, "GRAPHIFY_BACKEND": "none"},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert extraction.returncode == 0, extraction.stdout + extraction.stderr
    graph = json.loads((tmp_path / "graphify-out" / "graph.json").read_text(encoding="utf-8"))
    nodes = {node["id"]: node for node in graph["nodes"]}

    def targets_at(relation, line):
        return [
            nodes[edge["target"]] for edge in graph["links"]
            if edge.get("relation") == relation
            and edge.get("source_file") == "script.rpy"
            and edge.get("source_location") == f"L{line}"
        ]

    screens = targets_at("references_screen", 3)
    assert len(screens) == 1 and screens[0]["label"] == "inventory"
    assert screens[0]["source_file"] == "screens.rpy"
    assert screens[0]["source_location"] == "L1"

    images = targets_at("references_asset", 4)
    assert len(images) == 1 and images[0]["source_file"] == "images/title.png"

    audio = targets_at("references_asset", 5)
    assert len(audio) == 1
    assert audio[0]["rpa_archive"] == "sound.rpa"
    assert audio[0]["rpa_path"] == "audio/theme.ogg"


def test_static_show_and_use_keep_screen_context(tmp_path):
    (tmp_path / "screens.rpy").write_text(
        'screen panel():\n'
        '    # use fake()\n'
        '    text "use fake()"\n'
        '    if True:\n'
        '        use item("one")\n'
        '        use item("two")\n'
        '    use missing()\n'
        '    use expression chooser\n'
        'screen item(value):\n'
        '    pass\n', encoding="utf-8",
    )
    (tmp_path / "script.rpy").write_text(
        'label start:\n'
        '    show screen panel()\n'
        '    show screen missing()\n'
        '    show screen expression chooser\n'
        '    return\n', encoding="utf-8",
    )
    extraction = subprocess.run(
        [sys.executable, "-m", "graphify", "extract", ".", "--code-only"],
        cwd=tmp_path, env={**os.environ, "GRAPHIFY_BACKEND": "none"},
        capture_output=True, text=True, timeout=120, check=False,
    )
    assert extraction.returncode == 0, extraction.stdout + extraction.stderr
    graph = json.loads((tmp_path / "graphify-out" / "graph.json").read_text(encoding="utf-8"))
    nodes = {node["id"]: node for node in graph["nodes"]}
    references = {
        (nodes[edge["source"]]["label"], nodes[edge["target"]]["label"],
         edge["source_file"], edge["source_location"], edge["context"])
        for edge in graph["links"] if edge.get("relation") == "references_screen"
    }
    assert ("start", "panel", "script.rpy", "L2", "renpy_show_screen") in references
    uses = [edge for edge in graph["links"] if edge.get("context") == "renpy_use_screen"]
    assert uses and all(nodes[edge["source"]]["label"] == "panel" for edge in uses)
    assert {node["label"] for node in nodes.values() if node.get("_renpy_screen")} == {"panel", "item"}
    unresolved = [ref for node in nodes.values() for ref in node.get("renpy_unresolved_refs", [])]
    assert {(ref.get("file"), ref["line"], ref["status"], ref["name"]) for ref in unresolved} == {
        ("screens.rpy", "L7", "absent", "missing"),
        ("script.rpy", "L3", "absent", "missing"),
        (None, "L8", "unverified", "expression"),
        (None, "L4", "unverified", "expression"),
    }
