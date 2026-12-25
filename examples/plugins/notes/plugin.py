"""Example IBI plugin: small local notes with add / list / search tools.

Copy this folder into ``<IBI_HOME>/plugins/notes`` (or add its parent folder to
``plugins.dirs`` in settings), then enable it from Settings -> Plugins or with
``ibi plugins load notes``.

Notes are stored as JSON in ``<IBI_HOME>/plugin-data/notes.json``. Plugin tools
belong to the ``plugins`` permission category, which defaults to "ask"; set
``permissions.overrides.notes_list = "allow"`` if you want listing without a
prompt.
"""

from __future__ import annotations

import json
import threading
import time
import uuid

_LOCK = threading.Lock()


def _store(ctx):
    folder = ctx.paths.home / "plugin-data"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "notes.json"


def _load(ctx):
    try:
        data = json.loads(_store(ctx).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return data if isinstance(data, list) else []


def _save(ctx, notes):
    path = _store(ctx)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(notes, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _fmt(note):
    return f"[{note.get('id')}] {note.get('created')} — {note.get('text')}"


def _add(args, ctx):
    text = " ".join(str(args.get("text", "")).split())
    if not text:
        return "Please provide the note text."
    with _LOCK:
        notes = _load(ctx)
        note = {"id": uuid.uuid4().hex[:8], "text": text[:2000], "created": time.strftime("%Y-%m-%d %H:%M")}
        notes.append(note)
        _save(ctx, notes)
    return f"Saved note {note['id']}: {note['text'][:80]}"


def _list(args, ctx):
    limit = max(1, min(int(args.get("limit") or 10), 50))
    notes = _load(ctx)
    if not notes:
        return "No notes saved yet."
    shown = notes[-limit:]
    return f"{len(notes)} note(s), showing the {len(shown)} most recent:\n" + "\n".join(_fmt(n) for n in shown)


def _search(args, ctx):
    query = str(args.get("query", "")).lower().strip()
    if not query:
        return "Please provide a search query."
    hits = [n for n in _load(ctx) if query in str(n.get("text", "")).lower()]
    if not hits:
        return f"No notes match '{query}'."
    return "\n".join(_fmt(n) for n in hits[:20])


def setup(ctx):
    ctx.register_tool(
        "notes_add",
        "Save a short text note in the local notes store.",
        {
            "type": "object",
            "properties": {"text": {"type": "string", "description": "Note text to save (max 2000 characters)"}},
            "required": ["text"],
        },
        _add,
        risk="safe",
        keywords=("note", "notes", "remember", "save"),
    )
    ctx.register_tool(
        "notes_list",
        "List the most recent saved notes.",
        {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50}}},
        _list,
        risk="safe",
        keywords=("notes", "list", "recent"),
    )
    ctx.register_tool(
        "notes_search",
        "Search saved notes for a word or phrase.",
        {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Text to look for"}},
            "required": ["query"],
        },
        _search,
        risk="safe",
        keywords=("notes", "search", "find"),
    )
