"""Static Ren'Py scripts: labels, named menus, screens and asset references.

Static text analysis only; no Ren'Py runtime, no ``.rpyc``/RPA, never executes
anything. Scope of this batch:

* ``label name:`` / ``label name(args):`` -> a node
  carrying its file and 1-based line (``source_location="L<n>"``).
* ``menu name:`` -> the same kind of node (Ren'Py makes it a label just before
  the menu), at the menu's declaration line; resolved like any label, so a name
  shared with a label or another menu is ambiguous. ``menu:`` creates none.
  The jumps/calls written in a named menu's block leave from the menu node
  (``start -> menu -> fin``); after the block they leave from the enclosing
  label again. An anonymous menu's choices stay with the enclosing label.
* ``jump name`` and ``call name[(args)] [from x]`` with a static target
  -> a ``calls`` edge from the enclosing label (or the file node before the
  first label); ``context`` says which statement it came from
  (``renpy_jump`` or ``renpy_call``).

Blocks written in another language are skipped up to the next line at the
opener's indentation or less (so the script resumes at the right level):
``python:``/``init python:``, ``testcase``/``testsuite`` (their ``call x`` runs a
testcase, not a label). Inside a ``screen``, only static ``use`` references
are read as screen-language statements. A ``label _("x"):`` there is a widget.
A leading UTF-8 BOM is dropped so a label on line 1 is still seen. Indented
labels in ``example`` blocks are real labels and are kept. ``style``,
``transform`` are not handled yet.

Local names are qualified with the current global label. Left out on purpose: runtime targets of dynamic
expressions (screen actions ``Jump``/``Call``/``Show`` with a literal name are
read), ``call ... from`` label creation and Python ``renpy.jump()`` calls.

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
# Screens and assets: resolved by extract._resolve_renpy_assets, never by the label pass.
RENPY_SCREEN_CONTEXTS = ("renpy_call_screen", "renpy_show_screen", "renpy_use_screen")
# `add`/imagebutton in screens and `image x = "other name"` accept an image name or a file path.
RENPY_DISPLAYABLE_CONTEXTS = ("renpy_add", "renpy_imagebutton", "renpy_image")
RENPY_IMAGE_CONTEXTS = ("renpy_scene", "renpy_show", *RENPY_DISPLAYABLE_CONTEXTS)
RENPY_ASSET_CONTEXTS = (*RENPY_SCREEN_CONTEXTS, *RENPY_IMAGE_CONTEXTS, "renpy_play")

_NAME = r"[^\W\d]\w*"
_LABEL_NAME = rf"(?:{_NAME}(?:\.{_NAME})?|\.{_NAME})"
_LABEL_RE = re.compile(rf"^label\s+({_LABEL_NAME})\s*(?:\([^)]*\))?\s*(?:hide\s*)?:$")
# `menu name:` is a global jump target (a label placed just before the menu).
# An anonymous `menu:` or `menu (args):` has no name and creates no target.
_MENU_RE = re.compile(rf"^menu\s+({_NAME})\s*(?:\([^)]*\))?\s*:$")
_JUMP_RE = re.compile(rf"^jump\s+({_LABEL_NAME})$")
_CALL_RE = re.compile(rf"^call\s+({_LABEL_NAME})\s*(?:\(.*\))?\s*(?:from\s+{_NAME})?$")
# Blocks written in another language than Ren'Py script: their lines must never
# be read as statements (a screen `label _("x"):` widget, a testcase `call x`).
# Only python, testcase/testsuite and screen are skipped; style and transform
# are deliberately left alone.
_PYTHON_BLOCK_RE = re.compile(r"^(?:init(?:\s+-?\d+)?\s+)?python\b[^:]*:$")
_FOREIGN_BLOCK_RE = re.compile(
    rf"^(?:testcase|testsuite)\s+{_NAME}\s*:$|^screen\s+{_NAME}\b.*:$"
)
_SCREEN_RE = re.compile(rf"^screen\s+({_NAME})\b.*:$")
_CALL_SCREEN_RE = re.compile(
    rf"^call\s+screen\s+({_NAME})\s*(?:\(.*\))?(?:\s+nopredict)?(?:\s+with\s+\S.*)?$"
)
_SHOW_SCREEN_RE = re.compile(
    rf"^show\s+screen\s+({_NAME})\s*(?:\(.*\))?(?:\s+(?:as|onlayer|zorder|with)\s+\S.*)?$"
)
_USE_SCREEN_RE = re.compile(rf"^use\s+({_NAME})\s*(?:\(.*\))?(?:\s+id\s+\S.*)?\s*:?$")
_STR = r"""("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')"""
_IMAGE_RE = re.compile(rf"^image\s+(\S(?:.*?\S)?)\s*=\s*{_STR}$")
# Any other `image` statement still owns its name: the file of the same name must not be linked instead.
_IMAGE_DECL_RE = re.compile(r"^image\s+([\w.-]+(?:\s+[\w.-]+)*)\s*(?:=.*|:)$")
_LAYERED_RE = re.compile(r"^layeredimage\s+([\w.-]+(?:\s+[\w.-]+)*)\s*:$")
_ADD_RE = re.compile(rf"^add\s+{_STR}")
# Lines that carry button or background images; the properties may share one line.
_BUTTON_LINE_RE = re.compile(
    r"^(?:imagebutton|imagemap|hotspot|auto|ground|idle|hover|selected_idle|selected_hover|"
    r"selected_insensitive|insensitive|background|foreground)\b")
_BUTTON_IMAGE_RE = re.compile(
    rf"(?<![\w\"'])(?:auto|ground|idle|hover|selected_idle|selected_hover|selected_insensitive|"
    rf"insensitive|background|foreground)\s+{_STR}")
# Screen actions that transfer control or open a screen. A literal name is a reference; anything else is dynamic.
_ACTION_RE = re.compile(r"""(?<![\w.])(Jump|Call|Show|ShowMenu|ToggleScreen|ShowTransient)\(\s*("[^"\\]*"|'[^'\\]*'|[^\s),][^),]*)""")
_ACTIONS = {"Jump": ("calls", "renpy_jump"), "Call": ("calls", "renpy_call")}
_SCENE_RE = re.compile(r"^scene\s+(.+?)\s*:?$")
_SHOW_IMAGE_RE = re.compile(r"^show\s+(?!screen\b)(.+?)\s*:?$")
_SCENE_STOP = frozenset({"at", "with", "as", "behind", "onlayer", "zorder", "expression"})
_PLAY_RE = re.compile(rf"^(?:play|queue)\s+{_NAME}\s+{_STR}(?:\s+.*)?$")
_NOT_LABELS = frozenset({"expression", "screen"})  # dynamic / non-label forms


def placeholder_id(name: str) -> str:
    return _make_id(PLACEHOLDER_PREFIX, name)


def _literal(token: str) -> str | None:
    """Value of a plain quoted literal (no escapes, no interpolation), else None."""
    body = token[1:-1]
    return None if "\\" in body or "[" in body or "{" in body else body


def _built(rest: str) -> bool:
    """The text goes on: ``"a_" + x``, ``"a_%s" % x``, ``"a_{}".format(x)``. The quoted part alone is not the name."""
    return rest.lstrip().startswith(("+", "%", "."))


# A jump behind a test that the target exists is the game's own answer to its absence.
_GUARD_RE = re.compile(r"^(?:if|elif)\s+renpy\.(?:loadable|has_label)\s*\(.*:$")
_PARTIAL_PLAYBACK_RE = re.compile(r"^<[^<>]*>")


def _in_string(line: str, at: int) -> bool:
    quote = None
    for ch in line[:at]:
        if quote:
            quote = None if ch == quote else quote
        elif ch in "\"'":
            quote = ch
    return quote is not None


def _scene_name(rest: str) -> str | None:
    words = []
    for word in rest.split():
        if word in _SCENE_STOP:
            break
        words.append(word)
    if not words or "expression" in rest.split() or any(not re.fullmatch(r"[\w.-]+", w) for w in words):
        return None
    return " ".join(words)


def _strip_comment(line: str, in_triple: str | None, keep: bool = False) -> tuple[str, str | None]:
    """Return (code-with-strings-kept-comment-removed, open triple quote or None).

    A line fully inside a triple-quoted string yields ``""`` so it can never
    look like a statement. ``keep`` also keeps the text of the strings (the
    default empties them so their content can never look like code).
    """
    out = []
    i, n = 0, len(line)
    quote: str | None = in_triple
    started_in_string = in_triple is not None
    while i < n:
        ch = line[i]
        if quote:
            if ch == "\\":
                if keep:
                    out.append(line[i:i + 2])
                i += 2
                continue
            if len(quote) == 3 and line.startswith(quote, i):
                quote = None
                if keep:
                    out.append(line[i:i + 3])
                i += 3
                continue
            if len(quote) == 1 and ch == quote:
                quote = None
            if keep:
                out.append(ch)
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
    global_label = ""
    in_triple: str | None = None
    skip_indent: int | None = None  # indent of the foreign block being skipped
    screen_owner: str | None = None
    screen_python_indent: int | None = None
    # Body of the label being read: does its last direct statement leave (jump/return)? If not, the script runs on.
    flow: dict | None = None
    label_counts: dict[str, int] = {}
    # Open named menus: (indent of the `menu name:` line, context to restore).
    # Inside the block, statements belong to the menu node (its choices' jumps
    # leave from it); at or below its indent, back to the enclosing context.
    guard: int | None = None  # indent of the `if renpy.loadable(...)` being read
    menu_stack: list[tuple[int, str]] = []
    images: list[dict] = []  # static `image name = "path"` declarations of this file
    dynamic_refs: dict[str, list[dict]] = {}

    def mark_dynamic(source: str, context: str, line: int) -> None:
        dynamic_refs.setdefault(source, []).append({
            "status": "unverified", "name": "expression",
            "context": context, "line": f"L{line}", "candidates": [],
        })

    def emit(source: str, name: str, relation: str, context: str, line: int, guarded: bool = False) -> None:
        key = (source, name, context, guarded)
        if context in RENPY_REF_CONTEXTS and key in seen_edges:
            return
        seen_edges.add(key)
        placeholder = placeholder_id(name) if context in RENPY_REF_CONTEXTS else _make_id("renpy_ref", context, name)
        edges.append({"source": source, "target": placeholder,
                      "relation": relation, "confidence": "EXTRACTED",
                      "source_file": str_path, "source_location": f"L{line}",
                      "context": context, "renpy_target": name, "weight": 1.0,
                      **({"guarded": True} if guarded else {})})

    def emit_displayable(source: str, token: str, context: str, line: int, built: bool = False) -> None:
        value = None if built else _literal(token)
        if value is None or "%" in value:
            mark_dynamic(source, context, line)
        elif value and not value.startswith("#"):  # "#rrggbb" is a solid colour
            emit(source, value, "references_asset", context, line)

    def declare_image(name: str, line: int, *, layered: bool = False) -> str:
        """Node for a declaration that is not a plain file path: references stop at it."""
        nid = _make_id(stem, "image", name, f"L{line}")
        if nid not in seen_ids:
            seen_ids.add(nid)
            nodes.append({"id": nid, "label": name, "file_type": "code", "source_file": str_path,
                          "source_location": f"L{line}", "_renpy_image": f"L{line}"})
            edges.append({"source": file_nid, "target": nid, "relation": "contains",
                          "confidence": "EXTRACTED", "source_file": str_path,
                          "source_location": f"L{line}", "weight": 1.0})
        images.append({"name": name, "path": None, "line": f"L{line}",
                       **({"layered": True} if layered else {})})
        return nid

    for lineno, raw in enumerate(src.split("\n"), 1):
        code, in_triple_next = _strip_comment(raw, in_triple)
        full = _strip_comment(raw, in_triple, True)[0].strip()  # same line, string text kept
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
                if screen_owner is not None:
                    if screen_python_indent is not None and indent <= screen_python_indent:
                        screen_python_indent = None
                    if screen_python_indent is None:
                        if _PYTHON_BLOCK_RE.match(text):
                            screen_python_indent = indent
                        else:
                            use = _USE_SCREEN_RE.match(full)
                            if use and use.group(1) not in _NOT_LABELS:
                                emit(screen_owner, use.group(1), "references_screen", "renpy_use_screen", lineno)
                            elif re.match(r"^use\s+expression\b", text):
                                mark_dynamic(screen_owner, "renpy_use_screen", lineno)
                            for action in _ACTION_RE.finditer(full):
                                if _in_string(full, action.start()):
                                    continue
                                relation, context = _ACTIONS.get(action.group(1), ("references_screen", "renpy_show_screen"))
                                token = action.group(2).strip()
                                value = _literal(token) if token[0] in "\"'" and not _built(full[action.end():]) else None
                                if value is None:
                                    mark_dynamic(screen_owner, context, lineno)
                                elif value and not value.startswith("."):
                                    emit(screen_owner, value, relation, context, lineno)
                            added = _ADD_RE.match(full)
                            if added:
                                emit_displayable(screen_owner, added.group(1), "renpy_add", lineno, _built(full[added.end():]))
                            elif _BUTTON_LINE_RE.match(text):
                                for button in _BUTTON_IMAGE_RE.finditer(full):
                                    emit_displayable(screen_owner, button.group(1), "renpy_imagebutton", lineno,
                                                 _built(full[button.end():]))
                continue  # inside a foreign-language block, never a Ren'Py statement
            skip_indent = None  # back at (or above) the opener's level: script again
            screen_owner = None
            screen_python_indent = None
        runs_on = flow is not None and not flow["ended"]
        if flow is not None and indent > flow["indent"]:  # top-level define/screen/init do not stop the script
            flow["body"] = flow["body"] or indent
            flow["ended"] = indent == flow["body"] and re.match(r"^(jump|return)\b", text) is not None
        if _PYTHON_BLOCK_RE.match(text) or _FOREIGN_BLOCK_RE.match(text):
            skip_indent = indent
            sm = _SCREEN_RE.match(text)
            if sm:
                nid = _make_id(stem, "screen", sm.group(1), f"L{lineno}")
                screen_owner = nid
                if nid not in seen_ids:
                    seen_ids.add(nid)
                    nodes.append({"id": nid, "label": sm.group(1), "file_type": "code",
                                  "source_file": str_path, "source_location": f"L{lineno}",
                                  "_renpy_screen": True})
                    edges.append({"source": file_nid, "target": nid, "relation": "contains",
                                  "confidence": "EXTRACTED", "source_file": str_path,
                                  "source_location": f"L{lineno}", "weight": 1.0})
            continue

        if guard is not None and indent <= guard:
            guard = None
        if _GUARD_RE.match(text):
            guard = indent
        while menu_stack and indent <= menu_stack[-1][0]:
            current = menu_stack.pop()[1]

        m = _LABEL_RE.match(text)
        is_menu = False
        if not m:
            m = _MENU_RE.match(text)
            is_menu = m is not None
        if m:
            name = m.group(1)
            if name.startswith("."):
                name = global_label + name
            owner, dot, _ = name.partition(".")
            if dot and (not owner or owner != global_label):
                continue
            if not is_menu and not dot:
                global_label = name
            count = label_counts.get(name, 0)
            label_counts[name] = count + 1
            nid = _make_id(stem, name, f"L{lineno}") if dot or count else _make_id(stem, name)
            if nid not in seen_ids:
                seen_ids.add(nid)
                nodes.append({"id": nid, "label": name, "file_type": "code",
                              "source_file": str_path, "source_location": f"L{lineno}",
                              "_renpy_label": True, **({"_renpy_fallthrough": True} if runs_on else {})})
                edges.append({"source": file_nid, "target": nid, "relation": "contains",
                              "confidence": "EXTRACTED", "source_file": str_path,
                              "source_location": f"L{lineno}", "weight": 1.0})
            if is_menu:
                menu_stack.append((indent, current))
            current = nid
            if not is_menu:
                flow = {"indent": indent, "body": None, "ended": False}
            continue

        declaration = _IMAGE_DECL_RE.match(text)
        if declaration:
            name = " ".join(declaration.group(1).split())
            im = _IMAGE_RE.match(full)
            value = _literal(im.group(2)) if im else None
            if value and Path(value).suffix:  # a plain file path: references link to the file
                images.append({"name": name, "path": value, "line": f"L{lineno}"})
            else:
                node = declare_image(name, lineno)
                if value and not value.startswith("#"):  # `image alias = "other image"`
                    emit(node, value, "references_asset", "renpy_image", lineno)
            continue
        layered = _LAYERED_RE.match(text)
        if layered:
            declare_image(" ".join(layered.group(1).split()), lineno, layered=True)
            continue

        dynamic_screen = re.match(r"^(call|show)\s+screen\s+expression\b", text)
        if dynamic_screen:
            mark_dynamic(current, f"renpy_{dynamic_screen.group(1)}_screen", lineno)
            continue

        target = None
        for regex, relation, context in ((_JUMP_RE, "calls", "renpy_jump"),
                                         (_CALL_SCREEN_RE, "references_screen", "renpy_call_screen"),
                                         (_SHOW_SCREEN_RE, "references_screen", "renpy_show_screen"),
                                         (_CALL_RE, "calls", "renpy_call"),
                                         (_SCENE_RE, "references_asset", "renpy_scene"),
                                         (_SHOW_IMAGE_RE, "references_asset", "renpy_show"),
                                         (_PLAY_RE, "references_asset", "renpy_play")):
            m = regex.match(full if context == "renpy_play" else text)
            if not m:
                continue
            if context in RENPY_IMAGE_CONTEXTS:
                name = _scene_name(m.group(1))
            elif context == "renpy_play":
                name = None if _built(full[m.end(1):]) else _literal(m.group(1))
                if name:
                    name = _PARTIAL_PLAYBACK_RE.sub("", name)
                    if not name:
                        break  # "<silence 1.5>": nothing to look for
            else:
                name = m.group(1)
                if context in RENPY_REF_CONTEXTS and name.startswith("."):
                    name = global_label + name if global_label else None
            if name and name not in _NOT_LABELS:
                target = (name, relation, context)
            elif context == "renpy_play" or (
                context in RENPY_IMAGE_CONTEXTS and "expression" in text.split()
            ):
                mark_dynamic(current, context, lineno)
            break
        if target is None:
            continue
        name, relation, context = target
        emit(current, name, relation, context, lineno, guard is not None and context in ("renpy_jump", "renpy_call"))

    if images:
        nodes[0]["_renpy_images"] = images
    for node in nodes:
        if node["id"] in dynamic_refs:
            node["renpy_unresolved_refs"] = dynamic_refs[node["id"]]
    return {"nodes": nodes, "edges": edges}
