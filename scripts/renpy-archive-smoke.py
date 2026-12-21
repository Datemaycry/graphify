"""Verify command interoperability and time a synthetic Ren’Py corpus."""

import json, os, pathlib, runpy, subprocess, sys, tempfile, time
repo = pathlib.Path(__file__).resolve().parents[1]
os.environ["PYTHONPATH"] = os.pathsep.join(filter(None, (str(repo), os.environ.get("PYTHONPATH"))))
os.environ["GRAPHIFY_BACKEND"] = "none"
os.environ["PYTHONUTF8"] = "1"
write_archive = runpy.run_path(str(repo / "tests/test_renpy_project.py"))["write_rpa"]
with tempfile.TemporaryDirectory() as temp:
    root = pathlib.Path(temp)
    game = root / "game"
    game.mkdir()
    script = game / "script.rpy"
    source = b'label start:\n    play music "audio/a.ogg"\n    play sound "audio/b.ogg"\n'
    script.write_bytes(source)
    archive = game / "sound.rpa"
    graph = game / "graphify-out/graph.json"
    def run(*args):
        t = time.monotonic()
        result = subprocess.run([sys.executable, "-m", "graphify", *args], cwd=game, capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(result.stdout + result.stderr)
        return round(time.monotonic() - t, 3)
    def matches(expected):
        try:
            g = json.loads(graph.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return {n["rpa_path"] for n in g["nodes"] if n.get("rpa_archive")} == set(expected) == {e["renpy_target"] for e in g.get("links", g.get("edges", [])) if e.get("relation") == "references_asset"}
    print("extract_raw", run("extract", ".", "--code-only", "--no-cluster"), flush=True)
    assert matches([])
    write_archive(archive, "audio/a.ogg", b"OggS A")
    print("incremental_raw", run("extract", ".", "--incremental", "--code-only", "--no-cluster"), flush=True)
    assert matches(["audio/a.ogg"])
    write_archive(archive, "audio/b.ogg", b"OggS B")
    print("update_clustered", run("update", "."), flush=True)
    assert matches(["audio/b.ogg"])
    logfile = root / "watch.log"
    with logfile.open("wb") as stream:
        process = subprocess.Popen([sys.executable, "-u", "-m", "graphify", "watch", "."], cwd=game, stdout=stream, stderr=subprocess.STDOUT)
        def wait_for(check, label):
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and process.poll() is None:
                if check():
                    print(label, flush=True)
                    return
                time.sleep(0.15)
            raise AssertionError(label + "\n" + logfile.read_text(encoding="utf-8", errors="replace"))
        try:
            wait_for(lambda: "Debounce:" in logfile.read_text(encoding="utf-8", errors="replace"), "watch_ready")
            archive.unlink()
            wait_for(lambda: matches([]), "watch_deleted")
        finally:
            process.terminate()
            process.wait(timeout=10)
    assert script.read_bytes() == source
    write_archive(archive, "audio/a.ogg", b"OggS A")
    print("incremental_clustered", run("extract", ".", "--incremental", "--code-only"), flush=True)
    assert matches(["audio/a.ogg"])
    before = graph.stat().st_mtime_ns
    print("noop", run("update", "."), flush=True)
    assert graph.stat().st_mtime_ns == before
    for i in range(120):
        (game / f"script_{i}.rpy").write_text(f'label scene_{i}:\n    play music "audio/a.ogg"\n    return\n', encoding="utf-8")
    print("120_scripts_full", run("extract", ".", "--force", "--code-only"), flush=True)
    write_archive(archive, "audio/b.ogg", b"OggS B")
    print("120_scripts_changed_archive", run("update", "."), flush=True)
    assert matches(["audio/b.ogg"])
    print("120_scripts_noop", run("update", "."), flush=True)
