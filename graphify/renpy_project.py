"""Opt-in static projection for loose and archived Ren'Py scripts."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from graphify.extractors.renpy import extract_renpy
from graphify.paths import write_json_atomic
from graphify.renpy_rpa import normalize_asset_path
from graphify.watch import _rebuild_lock


SCRIPT_LIMIT = 8 * 1024 * 1024
PROJECT_LIMIT = 40 * 1024 * 1024
SCRIPT_EXTENSIONS = {".rpy", ".rpyc"}
COMPILED_LINKS = {"renpy_jump", "renpy_call"}
PROJECTION_VERSION = 2
WINDOWS_DEVICE = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", re.I)


def load_nexus(path: Path):
    """Load an explicitly selected, trusted Nexus checkout and its vendored reader."""
    path = path.resolve(strict=True)
    if not (path / "core/browser_analysis.py").is_file() or not (path / "vendor/unrpyc/decompiler").is_dir():
        raise ValueError("Supply the local Ren'Py Nexus checkout, including vendor/unrpyc.")
    sys.path[0:0] = [str(path), str(path / "vendor/unrpyc")]
    from core.browser_analysis import _decompile
    from core.rpa_archive import read_rpa_index

    return _decompile, read_rpa_index


def relative_name(name: str) -> Path:
    clean = normalize_asset_path(name)
    if clean is None or any(
        re.search(r'[<>:"|?*\x00-\x1f]', part) or part.endswith((".", " "))
        or WINDOWS_DEVICE.match(part)
        for part in clean.split("/")
    ):
        raise ValueError("Invalid script path in Ren'Py inventory.")
    return Path(clean)


def bounded_read(path: Path) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(SCRIPT_LIMIT + 1)
    if len(data) > SCRIPT_LIMIT:
        raise ValueError(f"Script exceeds the per-file limit: {path.name}")
    return data


def project_sources(root: Path, read_index):
    """Group script candidates by logical path, without opening payloads."""
    grouped = defaultdict(list)

    def add(name: str, physical: Path, entry=None) -> None:
        path = relative_name(name)
        logical = path.with_suffix(".rpy").as_posix()
        grouped[logical.casefold()].append((logical, path.suffix.lower(), physical, entry))

    root = root.resolve(strict=True)
    warnings = []
    for folder, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "graphify-out"
                         and (Path(folder) / d).resolve().is_relative_to(root))
        for name in sorted(names):
            file = Path(folder) / name
            if file.is_symlink() or not file.is_file() or not file.resolve().is_relative_to(root):
                continue
            suffix = file.suffix.lower()
            if suffix in SCRIPT_EXTENSIONS:
                add(file.relative_to(root).as_posix(), file)
            elif suffix == ".rpa":
                try:
                    index = read_index(str(file))
                except Exception as exc:
                    warnings.append({"archive": file.relative_to(root).as_posix(), "reason": type(exc).__name__})
                    continue
                for entry in index.entries:
                    if Path(entry.path).suffix.lower() in SCRIPT_EXTENSIONS:
                        if any(segment.offset < (25 if index.format == "RPA-2.0" else 34) for segment in entry.segments):
                            raise ValueError("A script segment overlaps its archive header.")
                        add(file.relative_to(root).parent.joinpath(entry.path).as_posix(), file, entry)
    return grouped, warnings


def project_graph(root: Path, output: Path, decompile, read_index, *, nexus_commit: str | None = None,
                  update: bool = False, compare=None) -> dict:
    root = root.resolve(strict=True)
    output = output.resolve()
    if output.is_relative_to(root):
        raise ValueError("The output must be outside the game directory.")
    if update:
        cache = output.with_name(output.name + ".cache")
        with _rebuild_lock(cache, blocking=True):
            return _project_graph(root, output, decompile, read_index, nexus_commit, update, compare)
    return _project_graph(root, output, decompile, read_index, nexus_commit, update, compare)


def _project_graph(root, output, decompile, read_index, nexus_commit, update, compare):
    if output.exists() and not update:
        raise FileExistsError(output)
    project_id = sha256(os.fsencode(os.path.normcase(root))).hexdigest()
    previous = {}
    if output.exists():
        previous = json.loads(output.read_text(encoding="utf-8")).get("renpy_projection", {})
        if previous.get("project_id") != project_id:
            raise ValueError("This output cannot be updated for the selected game.")
    cache = output.with_name(output.name + ".cache")
    previous_scripts = previous.get("scripts", {})
    grouped, warnings = project_sources(root, read_index)
    origins = {}
    skipped = []
    total = 0
    with tempfile.TemporaryDirectory(prefix="graphify-renpy-") as directory:
        projected = Path(directory)
        for key in sorted(grouped):
            candidates = grouped[key]
            preferred = [candidate for candidate in candidates if candidate[1] == ".rpy"] or candidates
            if len(preferred) != 1:
                skipped.append({"script": key, "reason": "ambiguous", "candidates": [
                    file.relative_to(root).as_posix() + (f"::{entry.path}" if entry else "")
                    for _, _, file, entry in preferred
                ]})
                continue
            logical, suffix, physical, entry = preferred[0]
            if entry is None:
                data = bounded_read(physical)
            else:
                if entry.size > SCRIPT_LIMIT:
                    raise ValueError(f"Archived script exceeds the per-file limit: {logical}")
                chunks = []
                with physical.open("rb") as stream:
                    for segment in entry.segments:
                        stream.seek(segment.offset)
                        chunk = stream.read(segment.length)
                        if len(chunk) != segment.length:
                            raise ValueError(f"Archive changed during read: {physical.name}")
                        chunks.append(segment.prefix + chunk)
                data = b"".join(chunks)
            source_hash = sha256(data).hexdigest()
            if suffix == ".rpyc":
                if not data.startswith(b"RENPY RPC2"):
                    skipped.append({"script": logical, "reason": "unsupported compiled header"})
                    continue
                old = previous_scripts.get(logical, {})
                cache_key = sha256(f"{nexus_commit}:{source_hash}".encode()).hexdigest()
                cached = cache / f"{cache_key}.rpy"
                recovered = None
                if update and nexus_commit and old.get("source_sha256") == source_hash:
                    try:
                        candidate = bounded_read(cached)
                    except (OSError, ValueError):
                        pass
                    else:
                        if sha256(candidate).hexdigest() == old.get("projected_sha256"):
                            recovered = candidate
                if recovered is None:
                    try:
                        recovered = decompile(data).encode("utf-8")
                    except Exception as exc:
                        skipped.append({"script": logical, "reason": type(exc).__name__})
                        continue
                    if update and nexus_commit and len(recovered) <= SCRIPT_LIMIT:
                        cache.mkdir(parents=True, exist_ok=True)
                        cached.write_bytes(recovered)
                data = recovered
            total += len(data)
            if len(data) > SCRIPT_LIMIT or total > PROJECT_LIMIT:
                raise ValueError("Projected scripts exceed the size limit.")
            path = projected / logical
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            origins[logical] = {
                "kind": "rpyc_rpc2" if suffix == ".rpyc" else "rpy",
                "path": physical.relative_to(root).as_posix(),
                "archive_entry": entry.path if entry else None,
                "source_sha256": source_hash,
                "projected_sha256": sha256(data).hexdigest(),
                "line_origin": "reconstructed" if suffix == ".rpyc" else "source",
            }
        if not origins:
            raise ValueError("No unambiguous supported script was found.")
        if (
            previous.get("version") == PROJECTION_VERSION and previous.get("nexus_commit") == nexus_commit
            and previous_scripts == origins and previous.get("skipped") == skipped
            and previous.get("unreadable_archives") == warnings
            and (compare is None) == ("nexus_comparison" not in previous)
        ):
            return previous
        comparison = compare(projected) if compare is not None else None
        env = dict(os.environ, GRAPHIFY_BACKEND="none", PYTHONUTF8="1")
        # A caller may use an editable fork or PYTHONPATH. Resolve relative
        # import roots before the child changes into the projection directory.
        import_roots = [str(Path(__file__).resolve().parents[1]), *(str(Path(p).resolve()) for p in sys.path if p)]
        env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(import_roots))
        subprocess.run(
            [sys.executable, "-m", "graphify", "extract", ".", "--code-only", "--no-cluster"],
            cwd=projected, env=env, check=True, timeout=180,
        )
        graph = json.loads((projected / "graphify-out/graph.json").read_text(encoding="utf-8"))

    def is_compiled(source_file: str) -> bool:
        return origins.get(source_file, {}).get("kind") == "rpyc_rpc2"

    graph["nodes"] = [
        node for node in graph["nodes"]
        if not (is_compiled(node.get("source_file")) and node.get("_renpy_screen"))
    ]
    ids = {node["id"] for node in graph["nodes"]}
    links_key = "links" if "links" in graph else "edges"
    graph[links_key] = [
        edge for edge in graph[links_key]
        if edge["source"] in ids and edge["target"] in ids
        and (not is_compiled(edge.get("source_file")) or edge.get("context") in COMPILED_LINKS
             or edge.get("relation") == "contains")
    ]
    for node in graph["nodes"]:
        origin = origins.get(node.get("source_file"))
        if origin:
            node["renpy_source"] = origin
        if is_compiled(node.get("source_file")):
            node.pop("renpy_unresolved_refs", None)
            continue
        for ref in node.get("renpy_unresolved_refs", []):
            if ref.get("context") in {"renpy_scene", "renpy_show", "renpy_play"}:
                ref.update(status="unverified", reason="asset inventory was not projected")
    graph["renpy_projection"] = {
        "scripts": origins, "skipped": skipped, "unreadable_archives": warnings,
        "compiled_scope": ["labels", "named_menus", "static_jump", "static_call"],
        "resource_inventory_projected": False,
        "nexus_commit": nexus_commit,
        "project_id": project_id,
        "version": PROJECTION_VERSION,
    }
    if comparison is not None:
        graph["renpy_projection"]["nexus_comparison"] = compare_sites(graph, comparison)
    if update:
        write_json_atomic(output, graph, indent=2)
        # Retain only cache entries belonging to the current compiled scripts.
        used = {
            sha256(f"{nexus_commit}:{origin['source_sha256']}".encode()).hexdigest()
            for origin in origins.values() if origin["kind"] == "rpyc_rpc2"
        }
        for path in cache.glob("*.rpy"):
            if re.fullmatch(r"[a-f0-9]{64}", path.stem) and path.stem not in used:
                path.unlink(missing_ok=True)
    else:
        with output.open("x", encoding="utf-8") as stream:
            json.dump(graph, stream, ensure_ascii=False, indent=2)
    return graph["renpy_projection"]


def compare_sites(graph: dict, report: dict) -> dict:
    """Compare facts from the same bytes within each tool's coverage."""
    origins = graph["renpy_projection"]["scripts"]
    expected = {path: origin["projected_sha256"] for path, origin in origins.items()}
    if report.get("source_files") != expected:
        raise ValueError("Nexus fingerprints differ from the projected sources.")
    scope = {path for path, origin in origins.items() if origin["kind"] == "rpy"}
    sites = {
        (site["source_file"], site["source_location"])
        for edge in graph.get("links", graph.get("edges", []))
        if edge.get("relation") == "references_screen"
        for site in [edge, *edge.get("also_seen", [])]
        if site.get("source_file") in scope and site.get("source_location")
    }
    definitions = Counter(item["screen"] for item in report.get("screen_definitions", []))
    nexus_sites = {
        (item["file"], f"L{item['line']}")
        for item in report.get("screen_references", [])
        if item["file"] in scope and definitions[item["screen"]] == 1
    }
    labels = {node["label"] for node in graph["nodes"] if node.get("_renpy_label")}
    nexus_labels = set(report.get("all_labels", []))
    return {
        "verified_scripts": len(expected), "comparable_source_scripts": len(scope),
        "shared_labels_or_menus": len(labels & nexus_labels),
        "graphify_only_labels_or_menus": sorted(labels - nexus_labels),
        "nexus_only_labels": sorted(nexus_labels - labels),
        "shared_screen_sites": len(sites & nexus_sites),
        "graphify_only_screen_sites": len(sites - nexus_sites),
        "nexus_only_screen_sites": len(nexus_sites - sites),
    }


def coverage_matrix(fixtures: Path, decompile) -> dict:
    """Compare parser facts and reconstructed line numbers against the originals."""
    counts = defaultdict(Counter)

    def profile(path: Path) -> Counter:
        extracted = extract_renpy(path)
        facts = Counter()
        for node in extracted["nodes"]:
            kind = "label_or_menu" if node.get("_renpy_label") else "screen" if node.get("_renpy_screen") else None
            if kind:
                facts[kind, node["label"], node["source_location"]] += 1
        for edge in extracted["edges"]:
            if edge.get("renpy_target"):
                facts[edge["context"], edge["renpy_target"], edge["source_location"]] += 1
        return facts

    pairs = sorted((fixtures / "compiled").rglob("*.rpyc"))
    if not pairs:
        raise ValueError("No compiled fixtures found.")
    with tempfile.TemporaryDirectory(prefix="graphify-rpyc-matrix-") as directory:
        for compiled in pairs:
            relative = compiled.relative_to(fixtures / "compiled").with_suffix(".rpy")
            reconstructed = Path(directory) / relative
            reconstructed.parent.mkdir(parents=True, exist_ok=True)
            data = bounded_read(compiled)
            if not data.startswith(b"RENPY RPC2"):
                raise ValueError(f"Unsupported fixture header: {relative}")
            reconstructed.write_text(decompile(data), encoding="utf-8")
            source, recovered = profile(fixtures / "originals" / relative), profile(reconstructed)
            for label, facts in (("original", source), ("reconstructed", recovered), ("same_line", source & recovered)):
                for (category, _, _), quantity in facts.items():
                    counts[category][label] += quantity
    return {"pairs": len(pairs), "facts": dict(sorted(counts.items()))}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nexus", type=Path, required=True, help="Trusted local Nexus checkout")
    modes = parser.add_subparsers(dest="mode", required=True)
    project = modes.add_parser("project")
    project.add_argument("game", type=Path)
    project.add_argument("output", type=Path)
    project.add_argument("--update", action="store_true", help="Refresh this project's existing graph")
    project.add_argument("--watch", action="store_true", help="Poll for changed scripts until interrupted")
    project.add_argument("--compare-nexus", action="store_true", help="Compare verified projected source sites")
    matrix = modes.add_parser("matrix")
    matrix.add_argument("fixtures", type=Path)
    args = parser.parse_args()
    decompile, read_index = load_nexus(args.nexus)
    if args.mode == "project":
        revision = subprocess.run(
            ["git", "-C", str(args.nexus.resolve()), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        def compare(projected):
            from core.standalone_analysis import scan_project
            with tempfile.TemporaryDirectory(prefix="graphify-nexus-") as runtime:
                return scan_project(projected, Path(runtime))

        while True:
            before = args.output.stat().st_mtime_ns if args.output.exists() else None
            try:
                report = project_graph(
                    args.game, args.output, decompile, read_index,
                    nexus_commit=revision.stdout.strip() if revision.returncode == 0 else None,
                    update=args.update or args.watch, compare=compare if args.compare_nexus else None,
                )
                if before != args.output.stat().st_mtime_ns:
                    print(f"{len(report['scripts'])} scripts; {len(report['skipped'])} skipped.", flush=True)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                if not args.watch:
                    raise
                print(str(exc), file=sys.stderr, flush=True)
            if not args.watch:
                break
            try:
                time.sleep(5)
            except KeyboardInterrupt:
                break
    else:
        print(json.dumps(coverage_matrix(args.fixtures, decompile), indent=2))


if __name__ == "__main__":
    main()
