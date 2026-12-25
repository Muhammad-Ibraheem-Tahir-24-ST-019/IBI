"""Document search and indexing tools (local RAG)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core.tools import ToolContext, ToolRegistry, ToolSpec


class DocsError(RuntimeError):
    """Document tools are unavailable or the request was invalid."""


def _rag(ctx: ToolContext) -> Any:
    rag = getattr(ctx.services, "rag", None) if ctx.services is not None else None
    if rag is None:
        raise DocsError("Document search is not available in this session.")
    if not ctx.config.rag.enabled:
        raise DocsError("Document search is disabled in settings (rag.enabled=false).")
    return rag


def _docs_search(args: dict[str, Any], ctx: ToolContext) -> str:
    rag = _rag(ctx)
    query = str(args.get("query") or "").strip()
    if not query:
        raise DocsError("A search query is required.")
    hits = rag.search(query, k=int(args.get("top_k") or ctx.config.rag.top_k))
    if not hits:
        stats = rag.stats()
        if stats["documents"] == 0:
            return "No documents are indexed yet. Add folders to rag.roots in settings and run docs_index first."
        return f"No passages in the indexed documents matched '{query}'."
    blocks = []
    for i, hit in enumerate(hits, start=1):
        label = hit["title"] + (f" — {hit['heading']}" if hit.get("heading") else "")
        blocks.append(f"[{i}] {label} ({hit['source']})\n{hit['content']}")
    return "\n\n".join(blocks)


def _docs_index(args: dict[str, Any], ctx: ToolContext) -> str:
    rag = _rag(ctx)
    raw_path = str(args.get("path") or "").strip()
    if raw_path:
        stats = rag.index_path(raw_path, recursive=not bool(args.get("top_level_only")))
        summary = (
            f"Indexed {stats['files_indexed']} file(s) ({stats['chunks_added']} chunks), "
            f"{stats['files_skipped']} unchanged, {stats['files_failed']} failed, {stats['files_removed']} removed."
        )
        prefix = f"{Path(raw_path).expanduser()}: "
    else:
        stats = rag.index_roots()
        roots = ", ".join(stats.get("roots") or []) or "(no folders configured)"
        summary = (
            f"Indexed {stats['files_indexed']} file(s) ({stats['chunks_added']} chunks), "
            f"{stats['files_skipped']} unchanged, {stats['files_failed']} failed, {stats['files_removed']} removed "
            f"across: {roots}."
        )
        prefix = ""
    errors = stats.get("errors") or []
    if errors:
        summary += "\nProblems:\n" + "\n".join(f"- {e}" for e in errors[:8])
    return prefix + summary


def register(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            name="docs_search",
            description="Search the user's indexed local documents (notes, PDFs, docs, code) and return the best matching passages.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "maxLength": 400},
                    "top_k": {"type": "integer", "minimum": 1, "maximum": 12},
                },
                "required": ["query"],
            },
            handler=_docs_search,
            category="docs",
            risk="safe",
            keywords=("document", "documents", "docs", "notes", "files", "search", "find", "passages", "pdf", "my"),
        )
    )
    registry.register(
        ToolSpec(
            name="docs_index",
            description="Scan the configured document folders (or one folder inside them) and update the local search index.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "maxLength": 500},
                    "top_level_only": {"type": "boolean"},
                },
            },
            handler=_docs_index,
            category="docs",
            risk="safe",
            keywords=("index", "reindex", "documents", "docs", "scan", "update", "refresh", "folder"),
        )
    )
