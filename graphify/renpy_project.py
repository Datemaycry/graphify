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

from graphify.extractors.renpy import extract_renpy
from graphify.renpy_rpa import normalize_asset_path


SCRIPT_LIMIT = 8 * 1024 * 1024
PROJECT_LIMIT = 40 * 1024 * 1024
SCRIPT_EXTENSIONS = {".rpy", ".rpyc"}
COMPILED_LINKS = {"renpy_jump", "renpy_call"}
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


def project_graph(root: Path, output: Path, decompile, read_index, *, nexus_commit: str | None = None) -> dict:
    root = root.resolve(strict=True)
    output = output.resolve()
    if output.is_relative_to(root):
        raise ValueError("The output must be outside the game directory.")
    if output.exists():
        raise FileExistsError(output)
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
                try:
                    data = decompile(data).encode("utf-8")
                except Exception as exc:
                    skipped.append({"script": logical, "reason": type(exc).__name__})
                    continue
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
                "line_origin": "reconstructed" if suffix == ".rpyc" else "source",
            }
        if not origins:
            raise ValueError("No unambiguous supported script was found.")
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
    }
    with output.open("x", encoding="utf-8") as stream:
        json.dump(graph, stream, ensure_ascii=False, indent=2)
    return graph["renpy_projection"]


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
    matrix = modes.add_parser("matrix")
    matrix.add_argument("fixtures", type=Path)
    args = parser.parse_args()
    decompile, read_index = load_nexus(args.nexus)
    if args.mode == "project":
        revision = subprocess.run(
            ["git", "-C", str(args.nexus.resolve()), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        report = project_graph(
            args.game, args.output, decompile, read_index,
            nexus_commit=revision.stdout.strip() if revision.returncode == 0 else None,
        )
        print(f"{len(report['scripts'])} scripts; {len(report['skipped'])} skipped.")
    else:
        print(json.dumps(coverage_matrix(args.fixtures, decompile), indent=2))


if __name__ == "__main__":
    main()
