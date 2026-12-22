"""Static, bounded reader for RPA-2.0 and RPA-3.0 Ren'Py archive indexes.

Only the header line and the compressed index are read: nothing is extracted
to disk and nothing from the game is executed. The index is a pickle, so it is
loaded with an unpickler that refuses every global (no class, no function, no
``__reduce__`` payload can be built) and only plain data survives.

Other RPA versions and ``.rpy`` files stored inside an archive are not handled.
"""
from __future__ import annotations

import io
import pickle
import re
import zlib
from hashlib import sha256
from pathlib import Path

# The files Ren'Py turns into images by itself (config.image_extensions under config.image_directories).
AUTO_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".avif", ".svg"})
_OVERSAMPLE_RE = re.compile(r"^(.*?)@\d+(?:\.\d+)?$")


def is_auto_image(path) -> bool:
    """Whether a path may define an image: an image file somewhere under an ``images`` folder."""
    path = Path(path)
    return path.suffix.lower() in AUTO_IMAGE_SUFFIXES and "images" in path.parts[:-1]


def auto_image_name(relative: str) -> tuple[str, bool] | None:
    """``images/a/Eileen Happy@2.png`` -> ("eileen happy", True); None for any other file."""
    path = Path(relative)
    if not relative.startswith("images/") or path.suffix.lower() not in AUTO_IMAGE_SUFFIXES:
        return None
    oversampled = _OVERSAMPLE_RE.match(path.stem)
    stem = oversampled.group(1) if oversampled else path.stem
    return " ".join(stem.lower().split()), bool(oversampled)


MAX_COMPRESSED_INDEX = 64 * 1024 * 1024
MAX_INDEX = 256 * 1024 * 1024
MAX_ENTRIES = 1_000_000
MAX_PATH_LEN = 1024
_HEADER_RE = re.compile(rb"^RPA-3\.0 ([0-9a-fA-F]{16}) ([0-9a-fA-F]{8})\n$")
_HEADER_RPA2_RE = re.compile(rb"^RPA-2\.0 ([0-9a-fA-F]{16})\n$")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_ENTRY_PARTS = (2, 3)  # (offset, length) or (offset, length, prefix)


class RpaError(ValueError):
    """The file is not a well-formed RPA-3.0 archive within the bounds."""


def rpa_index_signature(paths: set[str]) -> str:
    """Hash the asset names that can affect static reference resolution."""
    digest = sha256()
    for path in sorted(paths):
        digest.update(path.encode("utf-8", errors="surrogatepass"))
        digest.update(b"\0")
    return digest.hexdigest()


class _DataOnlyUnpickler(pickle.Unpickler):
    def find_class(self, module, name):  # noqa: D401 - refuses every global
        raise pickle.UnpicklingError(f"global {module}.{name} refused")

    def persistent_load(self, pid):
        raise pickle.UnpicklingError("persistent ids refused")


def normalize_asset_path(value) -> str | None:
    """A game-relative POSIX path, or None when it is empty, absolute or escapes."""
    if isinstance(value, bytes):
        try:
            value = value.decode("utf-8")
        except UnicodeDecodeError:
            return None
    if not isinstance(value, str) or not value or len(value) > MAX_PATH_LEN:
        return None
    if "\0" in value or "\\" in value or value.startswith("/") or _DRIVE_RE.match(value):
        return None
    if any(part in ("", ".", "..") for part in value.split("/")):
        return None
    return value


def read_rpa3_index(path: Path) -> set[str]:
    """Return valid RPA-2.0 or RPA-3.0 paths; raise RpaError otherwise."""
    try:
        with open(path, "rb") as fh:
            size = fh.seek(0, io.SEEK_END)
            fh.seek(0)
            line = fh.readline(64)
            match = _HEADER_RE.match(line)
            if match:
                index_offset, key = int(match.group(1), 16), int(match.group(2), 16)
            else:
                match = _HEADER_RPA2_RE.match(line)
                if not match:
                    raise RpaError("not an RPA-2.0 or RPA-3.0 header")
                index_offset, key = int(match.group(1), 16), 0
            if not len(line) <= index_offset < size:
                raise RpaError("index offset out of bounds")
            if size - index_offset > MAX_COMPRESSED_INDEX:
                raise RpaError("index too large")
            fh.seek(index_offset)
            packed = fh.read(size - index_offset)
    except OSError as exc:
        raise RpaError(str(exc)) from exc
    inflater = zlib.decompressobj()
    try:
        raw = inflater.decompress(packed, MAX_INDEX)
    except zlib.error as exc:
        raise RpaError("index is not zlib data") from exc
    if inflater.unconsumed_tail:
        raise RpaError("index too large once decompressed")
    try:
        index = _DataOnlyUnpickler(io.BytesIO(raw), encoding="utf-8", errors="strict").load()
    except Exception as exc:  # any pickle failure: the archive is refused
        raise RpaError(f"index refused: {exc}") from exc
    if not isinstance(index, dict) or len(index) > MAX_ENTRIES:
        raise RpaError("index is not a bounded mapping")
    names: set[str] = set()
    data_start = len(line)
    for name, parts in index.items():
        clean = normalize_asset_path(name)
        if clean is None or not isinstance(parts, (list, tuple)) or not parts:
            continue
        if all(_valid_part(p, key, data_start, index_offset) for p in parts):
            names.add(clean)
    return names


def _valid_part(part, key: int, data_start: int, index_offset: int) -> bool:
    if not isinstance(part, (list, tuple)) or len(part) not in _ENTRY_PARTS:
        return False
    offset, length = part[0], part[1]
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in (offset, length)):
        return False
    offset, length = offset ^ key, length ^ key
    return offset >= data_start and length >= 0 and offset + length <= index_offset
