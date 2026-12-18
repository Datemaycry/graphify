"""Ren'Py ``.rpy`` extractor: global labels and static ``jump``/``call`` (first batch).

Static text analysis only; no Ren'Py runtime, no ``.rpyc``/RPA, never executes
anything. Scope of this batch:

* ``label name:`` / ``label name(args):`` with a *global* name -> a node
  carrying its file and 1-based line (``source_location="L<n>"``).
* ``menu name:`` -> the same kind of node (Ren'Py makes it a label just before
  the menu), at the menu's declaration line; resolved like any label, so a name
  shared with a label or another menu is ambiguous. ``menu:`` creates none.
  The jumps/calls written in a named menu's block leave from the menu node
  (``start -> menu -> fin``); after the block they leave from the enclosing
  label again. An anonymous menu's choices stay with the enclosing label.
* ``jump name`` and ``call name[(args)] [from x]`` with a static, global target
  -> a ``calls`` edge from the enclosing label (or the file node before the
  first label); ``context`` says which statement it came from
  (``renpy_jump`` or ``renpy_call``).

Blocks written in another language are skipped up to the next line at the
opener's indentation or less (so the script resumes at the right level):
``python:``/``init python:``, ``testcase``/``testsuite`` (their ``call x`` runs a
testcase, not a label) and ``screen`` (a ``label _("x"):`` there is a widget).
A leading UTF-8 BOM is dropped so a label on line 1 is still seen. Indented
labels in ``example`` blocks are real labels and are kept. ``style``,
``transform`` are not handled yet.

Left out on purpose: local labels (``.name``), ``jump expression`` /
``call expression``, ``call screen``, ``call ... from`` label creation,
``renpy.jump()``-style calls in Python, menus and screens as graph entities.

Cross-file resolution cannot happen here (one file at a time). Label nodes use
the defining file's stem (``_make_id(stem, name)``); a reference carries the
bare placeholder id ``_make_id("renpy_label", name)`` and
``extract._resolve_renpy_label_targets`` retargets it only when exactly one
label of that name exists in the corpus. Absent or ambiguous names are dropped,
never presented as resolved.

Edge semantics: both statements are ``calls`` edges, the statement kind lives
in ``context``. They are *possible* control transfers, not executed paths: a
``jump`` under an ``if`` or inside a ``menu`` choice yields the same edge as an
unconditional one (conditions are not modelled). ``calls`` (not a new relation)
is deliberate: the shared build keeps one edge per node pair, and only
``calls`` has the existing machinery to keep the opposite direction
(``reverse_call``) and the other statement's site (``also_seen``) when two
labels jump/call each other or are linked by both a jump and a call. A
dedicated ``jumps_to`` relation silently lost those. Each edge keeps the
written name in ``renpy_target`` so the pass can be re-run on an already
resolved graph (an incremental rebuild), where unchanged callers are not
re-extracted.
The ``_renpy_label`` node marker is persisted in graph.json and forwarded as
resolver context by ``graphify update`` / ``extract`` so labels of unchanged
files stay visible.
"""
from __future__ import annotations

import re

from pathlib import Path
from graphify.extractors.base import _file_stem, _make_id, _read_source_text

PLACEHOLDER_PREFIX = "renpy_label"
RENPY_REF_CONTEXTS = ("renpy_jump", "renpy_call")

_NAME = r"[^\W\d]\w*"  # global name: no dot, so local labels never match
_LABEL_RE = re.compile(rf"^label\s+({_NAME})\s*(?:\([^)]*\))?\s*(?:hide\s*)?:$")
# `menu name:` is a global jump target (a label placed just before the menu).
# An anonymous `menu:` or `menu (args):` has no name and creates no target.
_MENU_RE = re.compile(rf"^menu\s+({_NAME})\s*(?:\([^)]*\))?\s*:$")
_JUMP_RE = re.compile(rf"^jump\s+({_NAME})$")
_CALL_RE = re.compile(rf"^call\s+({_NAME})\s*(?:\(.*\))?\s*(?:from\s+{_NAME})?$")
# Blocks written in another language than Ren'Py script: their lines must never
# be read as statements (a screen `label _("x"):` widget, a testcase `call x`).
# Only python, testcase/testsuite and screen are skipped; style and transform
# are deliberately left alone.
_PYTHON_BLOCK_RE = re.compile(r"^(?:init(?:\s+-?\d+)?\s+)?python\b[^:]*:$")
_FOREIGN_BLOCK_RE = re.compile(
    rf"^(?:testcase|testsuite)\s+{_NAME}\s*:$|^screen\s+{_NAME}\b.*:$"
)
_NOT_LABELS = frozenset({"expression", "screen"})  # dynamic / non-label forms


def placeholder_id(name: str) -> str:
    return _make_id(PLACEHOLDER_PREFIX, name)


def _strip_comment(line: str, in_triple: str | None) -> tuple[str, str | None]:
    """Return (code-with-strings-kept-comment-removed, open triple quote or None).

    A line fully inside a triple-quoted string yields ``""`` so it can never
    look like a statement.
    """
    out = []
    i, n = 0, len(line)
    quote: str | None = in_triple
    started_in_string = in_triple is not None
    while i < n:
        ch = line[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if len(quote) == 3 and line.startswith(quote, i):
                quote = None
                i += 3
                continue
            if len(quote) == 1 and ch == quote:
                quote = None
            i += 1
            continue
        if ch == "#":
            break
        if ch in "\"'":
            quote = ch * 3 if line.startswith(ch * 3, i) else ch
            out.append(ch)
            i += len(quote)
            continue
        out.append(ch)
        i += 1
    open_triple = quote if quote and len(quote) == 3 else None
    if started_in_string and not out:
        return "", open_triple
    return "".join(out), open_triple


def extract_renpy(path: Path) -> dict:
    try:
        src = _read_source_text(path)
    except OSError:
        return {"nodes": [], "edges": [], "error": f"cannot read {path}"}

    if src.startswith("\ufeff"):  # UTF-8 BOM: not part of the first statement
        src = src[1:]

    stem = _file_stem(path)
    str_path = str(path)
    file_nid = _make_id(str_path)
    nodes: list[dict] = [{"id": file_nid, "label": path.name, "file_type": "code",
                          "source_file": str_path, "source_location": "L1"}]
    edges: list[dict] = []
    seen_ids = {file_nid}
    seen_edges: set[tuple] = set()

    current = file_nid
    in_triple: str | None = None
    skip_indent: int | None = None  # indent of the foreign block being skipped
    label_counts: dict[str, int] = {}
    # Open named menus: (indent of the `menu name:` line, context to restore).
    # Inside the block, statements belong to the menu node (its choices' jumps
    # leave from it); at or below its indent, back to the enclosing context.
    menu_stack: list[tuple[int, str]] = []

    for lineno, raw in enumerate(src.split("\n"), 1):
        code, in_triple_next = _strip_comment(raw, in_triple)
        was_in_string = in_triple is not None
        in_triple = in_triple_next
        if was_in_string and not code.strip():
            continue
        text = code.strip()
        if not text:
            continue
        indent = len(code[: len(code) - len(code.lstrip())].expandtabs(8))

        if skip_indent is not None:
            if indent > skip_indent:
                continue  # inside a foreign-language block, never a Ren'Py statement
            skip_indent = None  # back at (or above) the opener's level: script again
        if _PYTHON_BLOCK_RE.match(text) or _FOREIGN_BLOCK_RE.match(text):
            skip_indent = indent
            continue

        while menu_stack and indent <= menu_stack[-1][0]:
            current = menu_stack.pop()[1]

        m = _LABEL_RE.match(text)
        is_menu = False
        if not m:
            m = _MENU_RE.match(text)
            is_menu = m is not None
        if m:
            name = m.group(1)
            count = label_counts.get(name, 0)
            label_counts[name] = count + 1
            nid = _make_id(stem, name) if count == 0 else _make_id(stem, name, f"L{lineno}")
            if nid not in seen_ids:
                seen_ids.add(nid)
                nodes.append({"id": nid, "label": name, "file_type": "code",
                              "source_file": str_path, "source_location": f"L{lineno}",
                              "_renpy_label": True})
                edges.append({"source": file_nid, "target": nid, "relation": "contains",
                              "confidence": "EXTRACTED", "source_file": str_path,
                              "source_location": f"L{lineno}", "weight": 1.0})
            if is_menu:
                menu_stack.append((indent, current))
            current = nid
            continue

        for regex, relation, context in ((_JUMP_RE, "calls", "renpy_jump"),
                                         (_CALL_RE, "calls", "renpy_call")):
            m = regex.match(text)
            if not m or m.group(1) in _NOT_LABELS:
                continue
            key = (current, m.group(1), context)
            if key in seen_edges:
                break
            seen_edges.add(key)
            edges.append({"source": current, "target": placeholder_id(m.group(1)),
                          "relation": relation, "confidence": "EXTRACTED",
                          "source_file": str_path, "source_location": f"L{lineno}",
                          "context": context, "renpy_target": m.group(1), "weight": 1.0})
            break

    return {"nodes": nodes, "edges": edges}
