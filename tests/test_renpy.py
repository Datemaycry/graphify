"""Ren'Py .rpy first-batch support: global labels, static jump/call."""
from pathlib import Path

from graphify.detect import FileType, classify_file
from graphify.extract import _get_extractor, extract

FIXTURES = Path(__file__).parent / "fixtures" / "renpy"
SCRIPT = FIXTURES / "script.rpy"
CHAPTER2 = FIXTURES / "chapter2.rpy"


def _line_of(path: Path, needle: str, nth: int = 1) -> int:
    seen = 0
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip() == needle:
            seen += 1
            if seen == nth:
                return i
    raise AssertionError(f"{needle!r} not found in {path}")


def _graph(tmp_path):
    return extract([SCRIPT, CHAPTER2], cache_root=tmp_path)


def _label_nodes(result):
    return [n for n in result["nodes"] if n.get("_renpy_label")]


def _kind(e):
    """'jumps_to' / 'calls' label of a Ren'Py edge, read from its context."""
    return "jumps_to" if e.get("context") == "renpy_jump" else "calls"


def _is_renpy(e):
    return e.get("context") in ("renpy_jump", "renpy_call")


def _edge_set(result):
    by_id = {n["id"]: n for n in result["nodes"]}
    out = set()
    for e in result["edges"]:
        if _is_renpy(e) and e["source"] in by_id and e["target"] in by_id:
            out.add((by_id[e["source"]]["label"], _kind(e), by_id[e["target"]]["label"]))
    return out


def test_rpy_is_classified_and_has_an_extractor():
    assert classify_file(SCRIPT) == FileType.CODE
    assert _get_extractor(SCRIPT) is not None


def test_local_labels_resolve_with_their_global_scope(tmp_path):
    script = tmp_path / "scopes.rpy"
    script.write_text(
        "label start:\n    jump .scene\n"
        "label .scene:\n    call next.scene\n"
        "label next:\n    jump .scene\n"
        "label next.scene:\n    return\n"
        "label next_scene:\n    return\n",
        encoding="utf-8",
    )
    result = extract([script], cache_root=tmp_path)
    assert _edge_set(result) == {
        ("start", "jumps_to", "start.scene"),
        ("start.scene", "calls", "next.scene"),
        ("next", "jumps_to", "next.scene"),
    }
    assert {node["label"] for node in _label_nodes(result)} == {
        "start", "start.scene", "next", "next.scene", "next_scene",
    }


def test_labels_are_nodes_with_file_and_line(tmp_path):
    r = _graph(tmp_path)
    labels = {(n["label"], n["source_file"].split("/")[-1], n["source_location"])
              for n in _label_nodes(r)}
    assert ("start", "script.rpy", f"L{_line_of(SCRIPT, 'label start:')}") in labels
    assert ("chapter2_intro", "chapter2.rpy",
            f"L{_line_of(CHAPTER2, 'label chapter2_intro:')}") in labels
    assert ("finale", "chapter2.rpy", f"L{_line_of(CHAPTER2, 'label finale:')}") in labels


def test_static_jump_and_call_reach_the_right_label_across_files(tmp_path):
    edges = _edge_set(_graph(tmp_path))
    assert ("start", "jumps_to", "chapter2_intro") in edges      # cross-file jump
    assert ("start", "calls", "shared_scene") in edges            # cross-file call
    assert ("start", "calls", "local_helper") in edges            # same-file call
    assert ("chapter2_intro", "jumps_to", "finale") in edges      # same-file jump
    assert ("shared_scene", "calls", "local_helper") in edges     # call back across files
    assert ("finale", "jumps_to", "start") in edges


def test_edges_carry_the_source_line_of_the_statement(tmp_path):
    r = _graph(tmp_path)
    by_id = {n["id"]: n["label"] for n in r["nodes"]}
    e = next(e for e in r["edges"]
             if by_id.get(e["source"]) == "start" and by_id.get(e["target"]) == "chapter2_intro")
    assert e["source_location"] == f"L{_line_of(SCRIPT, 'jump chapter2_intro')}"
    assert e["confidence"] == "EXTRACTED"


def test_missing_ambiguous_and_dynamic_targets_are_not_resolved(tmp_path):
    r = _graph(tmp_path)
    labels = {n["label"] for n in r["nodes"]}
    targets_of_start = {t for s, _, t in _edge_set(r) if s == "start"}
    assert "missing_label" not in labels | targets_of_start      # absent: no link, no stub
    assert "dup_label" not in targets_of_start                    # ambiguous (2 files)
    assert "dynamic_target" not in labels | targets_of_start      # jump expression
    assert "expression" not in labels | targets_of_start
    assert "inventory_screen" not in labels | targets_of_start    # call screen
    assert "local_name" not in labels | targets_of_start          # local label ref
    dangling = [e for e in r["edges"]
                if _is_renpy(e) and e["target"] not in {n["id"] for n in r["nodes"]}]
    assert dangling == []


def test_fake_jumps_in_comments_strings_and_python_blocks_are_ignored(tmp_path):
    r = _graph(tmp_path)
    seen = {n["label"] for n in r["nodes"]}
    for ghost in ("ghost_comment", "ghost_string", "ghost_dialogue", "ghost_triple",
                  "ghost_comment_in_label", "ghost_python_block"):
        assert ghost not in seen
    assert ("start", "calls", "ghost_dialogue") not in _edge_set(r)


# ---------------------------------------------------------------------------
# Real `graphify update` path: the edges after an incremental rebuild must
# equal the edges of a full extraction of the same working-tree state.
# ---------------------------------------------------------------------------
import json
import os
import subprocess
import sys

_CALLER = "label start:\n    jump target_a\n    call target_b\n    return\n"
_TARGET = "label target_a:\n    return\n\nlabel target_b:\n    return\n"


def _cli(cwd: Path, *args: str) -> str:
    env = dict(os.environ, GRAPHIFY_BACKEND="none", PYTHONUTF8="1",
               PYTHONPATH=str(Path(__file__).parent.parent))
    r = subprocess.run([sys.executable, "-m", "graphify", *args], cwd=cwd, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout + r.stderr


def _renpy_edges(root: Path) -> set:
    g = json.loads((root / "graphify-out" / "graph.json").read_text(encoding="utf-8"))
    by_id = {n["id"]: n for n in g["nodes"]}
    out = set()
    for e in g["links"]:
        if _is_renpy(e):
            s, t = by_id[e.get("_src", e["source"])], by_id.get(e.get("_tgt", e["target"]))  # real direction
            assert t is not None, f"dangling edge {e}"
            out.add((s["source_file"], s["label"], _kind(e), t["source_file"], t["label"]))
    return out


def _write(root: Path, files: dict) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def _full_edges(root: Path, tmp_path: Path, tag: str) -> set:
    clone = tmp_path / f"full_{tag}"
    clone.mkdir()
    for p in root.rglob("*.rpy"):
        _write(clone, {str(p.relative_to(root)): p.read_text(encoding="utf-8")})
    _cli(clone, "extract", ".", "--code-only")
    return _renpy_edges(clone)


def _update_and_compare(root: Path, tmp_path: Path, tag: str) -> set:
    _cli(root, "update", ".", "--no-cluster")
    inc = _renpy_edges(root)
    assert inc == _full_edges(root, tmp_path, tag), tag
    return inc


def test_update_after_changing_only_the_caller_keeps_links_to_unchanged_labels(tmp_path):
    root = tmp_path / "p"
    _write(root, {"caller.rpy": _CALLER, "target.rpy": _TARGET})
    _cli(root, "extract", ".", "--code-only")
    _write(root, {"caller.rpy": _CALLER + "\nlabel extra:\n    jump target_b\n"})
    edges = _update_and_compare(root, tmp_path, "caller")
    assert ("caller.rpy", "start", "jumps_to", "target.rpy", "target_a") in edges
    assert ("caller.rpy", "extra", "jumps_to", "target.rpy", "target_b") in edges


def test_update_drops_old_link_when_target_label_is_renamed_or_removed(tmp_path):
    root = tmp_path / "p"
    _write(root, {"caller.rpy": _CALLER, "target.rpy": _TARGET})
    _cli(root, "extract", ".", "--code-only")
    _write(root, {"target.rpy": _TARGET.replace("label target_a:", "label target_a_renamed:")})
    edges = _update_and_compare(root, tmp_path, "renamed")
    assert not any(e[4] == "target_a" for e in edges)            # old link gone
    assert ("caller.rpy", "start", "calls", "target.rpy", "target_b") in edges
    _write(root, {"target.rpy": "label target_a_renamed:\n    return\n"})
    edges = _update_and_compare(root, tmp_path, "removed")
    assert edges == set()


def test_update_makes_a_target_ambiguous_then_resolvable_again(tmp_path):
    root = tmp_path / "p"
    _write(root, {"caller.rpy": _CALLER, "target.rpy": _TARGET})
    _cli(root, "extract", ".", "--code-only")
    _write(root, {"third.rpy": "label target_a:\n    return\n"})   # second global label
    edges = _update_and_compare(root, tmp_path, "dup")
    assert not any(e[4] == "target_a" for e in edges)            # ambiguous: no resolved link
    assert ("caller.rpy", "start", "calls", "target.rpy", "target_b") in edges
    (root / "third.rpy").unlink()
    edges = _update_and_compare(root, tmp_path, "undup")
    assert ("caller.rpy", "start", "jumps_to", "target.rpy", "target_a") in edges


def test_same_label_in_two_script_rpy_files_stays_distinct_and_ambiguous(tmp_path):
    root = tmp_path / "p"
    _write(root, {"caller.rpy": "label start:\n    jump common\n",
                  "x/script.rpy": "label common:\n    return\n",
                  "y/script.rpy": "label common:\n    return\n"})
    _cli(root, "extract", ".", "--code-only")
    g = json.loads((root / "graphify-out" / "graph.json").read_text(encoding="utf-8"))
    commons = [n for n in g["nodes"] if n["label"] == "common"]
    assert len({n["id"] for n in commons}) == 2
    assert {n["source_file"] for n in commons} == {"x/script.rpy", "y/script.rpy"}
    assert _renpy_edges(root) == set()                            # ambiguous: no link
    _write(root, {"caller.rpy": "label start:\n    jump common\n    jump other\n"})
    assert _update_and_compare(root, tmp_path, "twoscripts") == set()


def test_graph_json_carries_label_marker_and_keeps_refs_without_paths(tmp_path):
    root = tmp_path / "p"
    _write(root, {"caller.rpy": "label start:\n    jump target_a\n    jump ghost\n",
                  "target.rpy": "label target_a:\n    return\n"})
    _cli(root, "extract", ".", "--code-only")
    text = (root / "graphify-out" / "graph.json").read_text(encoding="utf-8")
    g = json.loads(text)
    by_label = {n["label"]: n for n in g["nodes"]}
    assert by_label["start"]["_renpy_label"] and by_label["target_a"]["_renpy_label"]
    refs = by_label["start"]["_renpy_refs"]
    assert [(r["name"], r["context"], r["line"]) for r in refs] == [
        ("target_a", "renpy_jump", "L2"), ("ghost", "renpy_jump", "L3")]
    assert str(tmp_path) not in text                      # no absolute path leaks
    assert not any(n["label"] == "ghost" for n in g["nodes"])   # no stub node for it
    assert {e["relation"] for e in g["links"] if _is_renpy(e)} == {"calls"}


def test_jump_under_a_condition_or_menu_gives_the_same_jumps_to_edge(tmp_path):
    root = tmp_path / "p"
    _write(root, {"a.rpy": "label start:\n    if flag:\n        jump goal\n"
                           "    menu:\n        \"x\":\n            jump goal2\n",
                  "b.rpy": "label goal:\n    return\nlabel goal2:\n    return\n"})
    _cli(root, "extract", ".", "--code-only")
    assert _renpy_edges(root) == {("a.rpy", "start", "jumps_to", "b.rpy", "goal"),
                                  ("a.rpy", "start", "jumps_to", "b.rpy", "goal2")}


# ---------------------------------------------------------------------------
# Pairs of labels linked in both directions, or by a jump and a call. The
# shared build keeps one edge per node pair; the existing `calls` model keeps the
# opposite direction (`reverse_call`) and the other site (`also_seen`).
# ---------------------------------------------------------------------------

def _pair_files(a: str, b: str) -> dict:
    return {"a.rpy": a, "b.rpy": b}


def _graph_json(root: Path) -> dict:
    return json.loads((root / "graphify-out" / "graph.json").read_text(encoding="utf-8"))


def _directions(root: Path) -> set:
    """Every (caller, callee) the graph can restore: stored arc + reverse_call stamp."""
    g = _graph_json(root)
    lab = {n["id"]: n["label"] for n in g["nodes"]}
    out = set()
    for e in g["links"]:
        if not _is_renpy(e):
            continue
        out.add((lab[e.get("_src", e["source"])], lab[e.get("_tgt", e["target"])]))
        if e.get("reverse_call"):
            out.add((lab[e.get("_tgt", e["target"])], lab[e.get("_src", e["source"])]))
    return out


def _extract_then_update(tmp_path: Path, files: dict, touch: str, flags=()):
    root = tmp_path / "p"
    _write(root, files)
    _cli(root, "extract", ".", "--code-only")
    full = _directions(root)
    _write(root, {touch: files[touch] + "\nlabel zz_touch:\n    return\n"})
    _cli(root, "update", ".", *flags)
    return full, _directions(root), root


def test_mutual_jumps_keep_both_directions_after_extract_and_update(tmp_path):
    files = _pair_files("label a:\n    jump b\n", "label b:\n    jump a\n")
    full, upd, _ = _extract_then_update(tmp_path, files, "a.rpy")
    assert full == {("a", "b"), ("b", "a")}
    assert upd == full


def test_mutual_calls_keep_both_directions_after_extract_and_update(tmp_path):
    files = _pair_files("label a:\n    call b\n", "label b:\n    call a\n")
    full, upd, _ = _extract_then_update(tmp_path, files, "a.rpy")
    assert full == upd == {("a", "b"), ("b", "a")}


def test_jump_one_way_and_call_back_keep_both_directions(tmp_path):
    files = _pair_files("label a:\n    jump b\n", "label b:\n    call a\n")
    full, upd, _ = _extract_then_update(tmp_path, files, "a.rpy")
    assert full == upd == {("a", "b"), ("b", "a")}


def test_jump_and_call_on_the_same_pair_keep_both_statement_sites(tmp_path):
    files = _pair_files("label a:\n    jump b\n    call b\n", "label b:\n    return\n")
    root = tmp_path / "p"
    _write(root, files)
    _cli(root, "extract", ".", "--code-only")
    g = _graph_json(root)
    e = next(e for e in g["links"] if _is_renpy(e))
    sites = {e.get("source_location")} | {s.get("source_location") for s in e.get("also_seen", [])}
    assert sites == {"L2", "L3"}                      # the jump line and the call line
    _write(root, {"a.rpy": files["a.rpy"] + "\nlabel zz:\n    return\n"})
    _cli(root, "update", ".")
    e = next(e for e in _graph_json(root)["links"] if _is_renpy(e) and e.get("_src", e["source"]).endswith("a_a"))
    assert {e.get("source_location")} | {s.get("source_location") for s in e.get("also_seen", [])} == {"L2", "L3"}


def test_update_no_cluster_keeps_the_same_directions(tmp_path):
    files = _pair_files("label a:\n    jump b\n", "label b:\n    jump a\n")
    full, upd, _ = _extract_then_update(tmp_path, files, "a.rpy", flags=("--no-cluster",))
    assert full == upd == {("a", "b"), ("b", "a")}


# ---------------------------------------------------------------------------
# Incremental `graphify extract` (re-run over an existing graph.json + manifest):
# same expectations as `update`, compared with a full extraction of the same state.
# ---------------------------------------------------------------------------

def _extract_and_compare(root: Path, tmp_path: Path, tag: str) -> set:
    _cli(root, "extract", ".", "--code-only")
    inc = _directions_and_edges(root)
    clone = tmp_path / f"fullx_{tag}"
    clone.mkdir()
    for p in root.rglob("*.rpy"):
        _write(clone, {str(p.relative_to(root)): p.read_text(encoding="utf-8")})
    _cli(clone, "extract", ".", "--code-only")
    assert inc == _directions_and_edges(clone), tag
    return inc


def _directions_and_edges(root: Path) -> set:
    g = _graph_json(root)
    lab = {n["id"]: (n["source_file"], n["label"]) for n in g["nodes"]}
    out = set()
    for e in g["links"]:
        if _is_renpy(e):
            s, t = e.get("_src", e["source"]), e.get("_tgt", e["target"])
            assert t in lab, f"dangling {e}"
            out.add((lab[s], lab[t]))
            if e.get("reverse_call"):
                out.add((lab[t], lab[s]))
    return out


def test_incremental_extract_keeps_links_to_labels_in_unchanged_files(tmp_path):
    root = tmp_path / "p"
    _write(root, {"caller.rpy": _CALLER, "target.rpy": _TARGET})
    _cli(root, "extract", ".", "--code-only")
    _write(root, {"caller.rpy": _CALLER + "\nlabel extra:\n    jump target_b\n"})
    out = _cli(root, "extract", ".", "--code-only")
    assert "1 unchanged" in out                                   # really the incremental path
    edges = _extract_and_compare(root, tmp_path, "s1")
    assert (("caller.rpy", "extra"), ("target.rpy", "target_b")) in edges


def test_incremental_extract_follows_rename_removal_duplicate_and_restore(tmp_path):
    root = tmp_path / "p"
    _write(root, {"caller.rpy": _CALLER, "target.rpy": _TARGET})
    _cli(root, "extract", ".", "--code-only")
    _write(root, {"target.rpy": _TARGET.replace("label target_a:", "label target_a_renamed:")})
    assert not any(t[1] == "target_a" for _, t in _extract_and_compare(root, tmp_path, "ren"))
    _write(root, {"target.rpy": "label target_a_renamed:\n    return\n"})
    assert _extract_and_compare(root, tmp_path, "rm") == set()
    _write(root, {"target.rpy": _TARGET})                          # restore
    assert (("caller.rpy", "start"), ("target.rpy", "target_a")) in _extract_and_compare(root, tmp_path, "back")
    _write(root, {"third.rpy": "label target_a:\n    return\n"})   # ambiguous
    assert not any(t[1] == "target_a" for _, t in _extract_and_compare(root, tmp_path, "dup"))
    (root / "third.rpy").unlink()
    assert (("caller.rpy", "start"), ("target.rpy", "target_a")) in _extract_and_compare(root, tmp_path, "undup")


def test_incremental_extract_keeps_the_reverse_direction_of_a_mutual_pair(tmp_path):
    root = tmp_path / "p"
    _write(root, _pair_files("label a:\n    jump b\n", "label b:\n    jump a\n"))
    _cli(root, "extract", ".", "--code-only")
    _write(root, {"a.rpy": "label a:\n    jump b\n\nlabel zz:\n    return\n"})
    edges = _extract_and_compare(root, tmp_path, "mutual")
    assert {(s[1], t[1]) for s, t in edges} == {("a", "b"), ("b", "a")}


# ---------------------------------------------------------------------------
# Defects found on a real corpus (Ren'Py Nexus vendored tutorials):
# testcase / screen blocks are other languages, and a UTF-8 BOM hid a label.
# ---------------------------------------------------------------------------

def _extract_files(tmp_path: Path, files: dict):
    paths = []
    root = tmp_path / "proj"
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        paths.append(p)
    return extract(sorted(paths), cache_root=tmp_path / "cache")


def _node(result, label, source_suffix=None):
    return [n for n in result["nodes"]
            if n["label"] == label and (source_suffix is None or n["source_file"].endswith(source_suffix))]


def test_testcase_call_makes_no_link_and_no_pending_reference(tmp_path):
    r = _extract_files(tmp_path, {
        "game.rpy": "label bar:\n    return\n\nlabel foo:\n    return\n",
        "tc.rpy": ("testcase foo:\n    call bar\n    jump bar\n    click until label bar\n\n"
                   "testsuite all:\n    testcase inner:\n        call foo\n\n"
                   "label after:\n    call bar\n    return\n"),
    })
    edges = _edge_set(r)
    assert ("after", "calls", "bar") in edges                       # resumes after the block
    assert not any(s == "tc.rpy" for s, _, _ in edges)               # nothing leaves the testcase blocks
    assert {t for _, _, t in edges} == {"bar"}                        # only the real call after the block
    refs = [(n["label"], ref["name"], ref["line"]) for n in r["nodes"] for ref in n.get("_renpy_refs", [])]
    assert refs == [("after", "bar", f"L{_line_of_text(tmp_path, 'tc.rpy', 'call bar', 2)}")]


def _line_of_text(tmp_path: Path, rel: str, needle: str, nth: int = 1) -> int:
    seen = 0
    for i, line in enumerate((tmp_path / "proj" / rel).read_text(encoding="utf-8").splitlines(), 1):
        if line.strip() == needle:
            seen += 1
            if seen == nth:
                return i
    raise AssertionError(needle)


def test_screen_label_widget_creates_no_label_and_keeps_the_file_node(tmp_path):
    r = _extract_files(tmp_path, {"screens.rpy": (
        'screen confirm(message):\n    frame:\n        vbox:\n'
        '            label _(message):\n                style "confirm_prompt"\n'
        '            label title\n\n'
        'label real_one:\n    jump real_two\n\nlabel real_two:\n    return\n')})
    assert _node(r, "_") == []                                      # no phantom label
    files = [n for n in r["nodes"] if n["label"] == "screens.rpy"]
    assert len(files) == 1 and not files[0].get("_renpy_label")     # file node survives, unclobbered
    assert {n["label"] for n in r["nodes"] if n.get("_renpy_label")} == {"real_one", "real_two"}
    assert ("real_one", "jumps_to", "real_two") in _edge_set(r)     # resumed after the screen


def test_blocks_resume_at_the_right_indentation_and_example_labels_are_kept(tmp_path):
    r = _extract_files(tmp_path, {"t.rpy": (
        'example demo:\n'
        '    screen imagemap_example():\n'
        '        label _("x"):\n'
        '            style "s"\n'
        '    label inside_example:\n'
        '        jump after_example\n'
        '    testcase hidden:\n'
        '        call after_example\n'
        '    label second_inside:\n'
        '        return\n'
        'label after_example:\n    return\n')})
    got = {n["label"] for n in r["nodes"] if n.get("_renpy_label")}
    assert got == {"inside_example", "second_inside", "after_example"}
    edges = _edge_set(r)
    assert ("inside_example", "jumps_to", "after_example") in edges
    assert not any(s == "second_inside" or s == "inside_example" and k == "calls" for s, k, _ in edges)


def test_utf8_bom_does_not_hide_the_first_label(tmp_path):
    r = _extract_files(tmp_path, {
        "first.rpy": b"\xef\xbb\xbflabel first_scene:\n    return\n",
        "caller.rpy": "label start:\n    call first_scene\n    jump first_scene\n"})
    first = _node(r, "first_scene")
    assert [n["source_location"] for n in first] == ["L1"]
    assert ("start", "calls", "first_scene") in _edge_set(r)
    assert ("start", "jumps_to", "first_scene") in _edge_set(r)


# ---------------------------------------------------------------------------
# Named menus: `menu name:` is a global jump target (a label just before the
# menu); an anonymous `menu:` creates none. Same resolution as labels.
# ---------------------------------------------------------------------------

_MENU_FILES = {
    "a.rpy": "label start:\n    jump choose_path\n    jump hub\n    jump anon_nothing\n",
    "b.rpy": ('label hub:\n    menu choose_path:\n        "A":\n            jump hub\n'
              '    menu:\n        "B":\n            return\n'),
}


def test_jump_resolves_to_a_named_menu_in_another_file_with_file_and_line(tmp_path):
    r = _extract_files(tmp_path, _MENU_FILES)
    menus = _node(r, "choose_path")
    assert [(n["source_file"].split("/")[-1], n["source_location"]) for n in menus] == [
        ("b.rpy", f"L{_line_of_text(tmp_path, 'b.rpy', 'menu choose_path:')}")]
    assert menus[0].get("_renpy_label")
    assert ("start", "jumps_to", "choose_path") in _edge_set(r)       # cross-file
    assert ("start", "jumps_to", "hub") in _edge_set(r)               # labels unaffected


def test_anonymous_menu_creates_no_named_target(tmp_path):
    r = _extract_files(tmp_path, _MENU_FILES)
    assert {n["label"] for n in r["nodes"] if n.get("_renpy_label")} == {"start", "hub", "choose_path"}
    assert not any(t == "anon_nothing" for _, _, t in _edge_set(r))   # absent: no link


def test_named_menu_ambiguous_with_a_label_or_another_menu_stays_unlinked(tmp_path):
    r = _extract_files(tmp_path, {
        "a.rpy": "label start:\n    jump dup_name\n    jump dup_menu\n",
        "b.rpy": "label dup_name:\n    return\n\nlabel x:\n    menu dup_menu:\n        \"o\":\n            return\n",
        "c.rpy": "label y:\n    menu dup_name:\n        \"o\":\n            return\n    menu dup_menu:\n        \"p\":\n            return\n"})
    targets = {t for s, _, t in _edge_set(r) if s == "start"}
    assert targets == set()                                           # both names ambiguous


def test_menu_inside_testcase_or_python_blocks_is_not_a_target(tmp_path):
    r = _extract_files(tmp_path, {
        "a.rpy": "label start:\n    jump ghost_menu\n",
        "b.rpy": "testcase t:\n    menu ghost_menu:\n        pass\n\ninit python:\n    menu ghost_menu:\n        pass\n"})
    assert _node(r, "ghost_menu") == []
    assert not any(t == "ghost_menu" for _, _, t in _edge_set(r))


def test_named_menu_follows_update_and_incremental_extract(tmp_path):
    root = tmp_path / "p"
    _write(root, _MENU_FILES)
    _cli(root, "extract", ".", "--code-only")
    # change only the caller: link to the menu of the unchanged file survives
    _write(root, {"a.rpy": _MENU_FILES["a.rpy"] + "\nlabel more:\n    jump choose_path\n"})
    edges = _update_and_compare(root, tmp_path, "menu_update")
    assert ("a.rpy", "start", "jumps_to", "b.rpy", "choose_path") in edges
    # rename the menu: the old link disappears
    _write(root, {"b.rpy": _MENU_FILES["b.rpy"].replace("menu choose_path:", "menu renamed_path:")})
    edges = _extract_and_compare(root, tmp_path, "menu_ren")
    assert not any(t[1] == "choose_path" for _, t in edges)
    # restore: it comes back
    _write(root, {"b.rpy": _MENU_FILES["b.rpy"]})
    assert (("a.rpy", "start"), ("b.rpy", "choose_path")) in _extract_and_compare(root, tmp_path, "menu_back")


# ---------------------------------------------------------------------------
# A named menu is an entry point: the jumps of its choices leave from the menu
# node, and statements after the menu block go back to the enclosing label.
# ---------------------------------------------------------------------------

_FLOW_FILES = {
    "a.rpy": "label start:\n    jump choose\n",
    "b.rpy": ('label hub:\n    menu choose:\n        "Go":\n            jump fin\n'
              '        "Stay":\n            jump hub\n    jump after_menu\n\n'
              'label after_menu:\n    return\n\nlabel fin:\n    return\n'),
}


def _reachable_path(root_or_result, src: str, dst: str):
    """Shortest directed path of Ren'Py edges from label `src` to `dst` in graph.json."""
    g = root_or_result
    lab = {n["id"]: n["label"] for n in g["nodes"] if n.get("_renpy_label")}
    adj: dict = {}
    for e in g["links"]:
        if not _is_renpy(e):
            continue
        s, t = e.get("_src", e["source"]), e.get("_tgt", e["target"])
        adj.setdefault(s, set()).add(t)
        if e.get("reverse_call"):
            adj.setdefault(t, set()).add(s)
    start = next(i for i, l in lab.items() if l == src)
    queue, seen = [[start]], {start}
    while queue:
        path = queue.pop(0)
        if lab.get(path[-1]) == dst:
            return [lab[i] for i in path]
        for nxt in sorted(adj.get(path[-1], ())):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(path + [nxt])
    return None


def test_choice_jumps_leave_from_the_named_menu_and_the_path_is_complete(tmp_path):
    root = tmp_path / "p"
    _write(root, _FLOW_FILES)
    _cli(root, "extract", ".", "--code-only")
    g = _graph_json(root)
    assert _reachable_path(g, "start", "fin") == ["start", "choose", "fin"]
    lab = {n["id"]: n["label"] for n in g["nodes"]}
    edges = {(lab[e.get("_src", e["source"])], lab[e.get("_tgt", e["target"])])
             for e in g["links"] if _is_renpy(e)}
    assert {("start", "choose"), ("choose", "fin"), ("choose", "hub")} <= edges
    # the statement after the menu block belongs to the enclosing label, not the menu
    assert ("hub", "after_menu") in edges and ("choose", "after_menu") not in edges
    assert ("hub", "fin") not in edges and ("hub", "hub") not in edges


def test_anonymous_menu_choices_still_belong_to_the_enclosing_label(tmp_path):
    r = _extract_files(tmp_path, {
        "a.rpy": 'label start:\n    menu:\n        "x":\n            jump fin\n    jump after\n\nlabel fin:\n    return\n\nlabel after:\n    return\n'})
    assert {("start", "jumps_to", "fin"), ("start", "jumps_to", "after")} <= _edge_set(r)


def test_menu_attribution_is_stable_through_update_and_incremental_extract(tmp_path):
    root = tmp_path / "p"
    _write(root, _FLOW_FILES)
    _cli(root, "extract", ".", "--code-only")
    _write(root, {"a.rpy": _FLOW_FILES["a.rpy"] + "\nlabel more:\n    return\n"})
    _update_and_compare(root, tmp_path, "flow_update")
    _write(root, {"a.rpy": _FLOW_FILES["a.rpy"] + "\nlabel more2:\n    return\n"})
    edges = _extract_and_compare(root, tmp_path, "flow_extract")
    assert (("b.rpy", "choose"), ("b.rpy", "fin")) in edges
    assert (("b.rpy", "choose"), ("b.rpy", "after_menu")) not in edges
