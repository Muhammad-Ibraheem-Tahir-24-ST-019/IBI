"""Workspace-sandboxed file tools and coding helpers."""

from __future__ import annotations

import ast
import fnmatch
import os
import re
from pathlib import Path
from typing import Any

from ..core.tools import ToolContext, ToolRegistry, ToolSpec

SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".mypy_cache", ".ruff_cache", ".pytest_cache", ".idea"}
MAX_SEARCH_FILE_BYTES = 1_000_000
MAX_SEARCH_FILES = 3000
MAX_READ_LINES = 400
MAX_LIST_ENTRIES = 300


class FilesError(RuntimeError):
    """A file operation was rejected (outside the workspace, missing, too large, …)."""


def _human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


class FileSandbox:
    """Resolve user/model supplied paths strictly inside the configured workspace."""

    def __init__(self, workspace: str | os.PathLike[str]) -> None:
        if not str(workspace).strip():
            raise FilesError("No workspace folder is configured (set files.workspace).")
        self.root = Path(workspace).expanduser().resolve()

    def resolve(self, path: str, *, must_exist: bool = False) -> Path:
        raw = str(path if path is not None else "").strip()
        if not raw:
            raise FilesError("A file path is required.")
        if "\x00" in raw:
            raise FilesError("The path contains an invalid character.")
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = self.root / candidate
        resolved = candidate.resolve(strict=False)
        if resolved != self.root and self.root not in resolved.parents:
            raise FilesError(
                f"'{raw}' is outside the workspace ({self.root}). Only files inside the workspace can be accessed."
            )
        if must_exist and not resolved.exists():
            raise FilesError(f"Not found: {raw}")
        return resolved

    def display(self, path: Path) -> str:
        try:
            rel = path.resolve().relative_to(self.root)
            return rel.as_posix() or "."
        except ValueError:
            return path.name


# ------------------------------------------------------------------ read tools
def _list(args: dict[str, Any], ctx: ToolContext) -> str:
    sb = FileSandbox(ctx.config.files.workspace)
    target = sb.resolve(args.get("path") or ".", must_exist=True)
    if not target.is_dir():
        raise FilesError(f"'{sb.display(target)}' is not a directory.")
    pattern = (args.get("pattern") or "*").strip() or "*"
    entries = []
    try:
        children = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    except OSError as exc:
        raise FilesError(f"Could not list {sb.display(target)}: {exc}") from exc
    for child in children:
        if not fnmatch.fnmatch(child.name.lower(), pattern.lower()):
            continue
        if child.is_dir():
            entries.append(f"dir  {child.name}/")
        else:
            try:
                size = child.stat().st_size
            except OSError:
                size = 0
            entries.append(f"file {child.name} ({_human_size(size)})")
        if len(entries) >= MAX_LIST_ENTRIES:
            entries.append("… (more entries not shown)")
            break
    where = sb.display(target)
    if not entries:
        return f"{where}: no files matched."
    return f"{where}:\n" + "\n".join(entries)


def _read(args: dict[str, Any], ctx: ToolContext) -> str:
    sb = FileSandbox(ctx.config.files.workspace)
    target = sb.resolve(args["path"], must_exist=True)
    if not target.is_file():
        raise FilesError(f"'{sb.display(target)}' is not a file.")
    size = target.stat().st_size
    limit = ctx.config.files.max_read_bytes
    if size > limit:
        raise FilesError(f"{sb.display(target)} is {_human_size(size)}, larger than the read limit ({_human_size(limit)}).")
    data = target.read_bytes()
    if b"\x00" in data[:4096]:
        raise FilesError(f"{sb.display(target)} looks like a binary file and cannot be read as text.")
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    total = len(lines)
    start = max(1, int(args.get("start_line") or 1))
    end = int(args.get("end_line") or 0) or total
    end = min(end, total, start + MAX_READ_LINES - 1)
    if start > total:
        return f"{sb.display(target)} has only {total} lines."
    numbered = [f"{i:>4}: {lines[i - 1]}" for i in range(start, end + 1)]
    header = f"{sb.display(target)} (lines {start}–{end} of {total}):"
    body = "\n".join(numbered)
    if end < total:
        body += f"\n… ({total - end} more lines; call files_read with start_line={end + 1})"
    return f"{header}\n{body}"


def _search(args: dict[str, Any], ctx: ToolContext) -> str:
    sb = FileSandbox(ctx.config.files.workspace)
    query = str(args.get("query") or "")
    if not query.strip():
        raise FilesError("A search query is required.")
    pattern = (args.get("pattern") or "*").strip() or "*"
    regex_mode = bool(args.get("regex"))
    max_results = int(args.get("max_results") or 30)
    needle = None
    if regex_mode:
        try:
            needle = re.compile(query, re.I)
        except re.error as exc:
            raise FilesError(f"Invalid regular expression: {exc}") from exc
    sub = sb.resolve(args.get("path") or ".", must_exist=True)
    if not sub.is_dir():
        raise FilesError(f"'{sb.display(sub)}' is not a directory.")
    results: list[str] = []
    files_scanned = 0
    for dirpath, dirnames, filenames in os.walk(sub):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for filename in sorted(filenames):
            if not fnmatch.fnmatch(filename.lower(), pattern.lower()):
                continue
            path = Path(dirpath) / filename
            try:
                if path.is_symlink() or path.stat().st_size > MAX_SEARCH_FILE_BYTES:
                    continue
                data = path.read_bytes()
            except OSError:
                continue
            if b"\x00" in data[:2048]:
                continue
            files_scanned += 1
            rel = sb.display(path)
            for lineno, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
                hit = bool(needle.search(line)) if needle is not None else query.lower() in line.lower()
                if hit:
                    results.append(f"{rel}:{lineno}: {line.strip()[:200]}")
                    if len(results) >= max_results:
                        return "\n".join(results) + f"\n… (stopped at {max_results} matches)"
            if files_scanned >= MAX_SEARCH_FILES:
                results.append(f"… (scanned the first {MAX_SEARCH_FILES} files; narrow the search path or pattern)")
                return "\n".join(results)
    if not results:
        return f"No matches for '{query}' in {sb.display(sub)}."
    return "\n".join(results) + f"\n\n{len(results)} match(es) in {files_scanned} file(s)."


# ------------------------------------------------------------------ code outline
def _py_args(args: ast.arguments) -> str:
    parts: list[str] = []
    positional = list(args.posonlyargs) + list(args.args)
    defaults = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    for a, default in zip(positional, defaults, strict=True):
        if a.arg in ("self", "cls"):
            continue
        parts.append(a.arg + ("=…" if default is not None else ""))
    if args.vararg:
        parts.append("*" + args.vararg.arg)
    elif args.kwonlyargs:
        parts.append("*")
    for a, default in zip(args.kwonlyargs, args.kw_defaults, strict=True):
        parts.append(a.arg + ("=…" if default is not None else ""))
    if args.kwarg:
        parts.append("**" + args.kwarg.arg)
    rendered = ", ".join(parts)
    return rendered if len(rendered) <= 60 else rendered[:57] + "…"


def python_outline(source: str) -> list[str]:
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise FilesError(f"Could not parse Python source: {exc.msg} (line {exc.lineno}).") from exc
    lines: list[str] = []

    def describe(node: ast.AST) -> str | None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
            return f"{prefix} {node.name}({_py_args(node.args)})"
        if isinstance(node, ast.ClassDef):
            bases = ", ".join(ast.unparse(b) for b in node.bases)
            return f"class {node.name}" + (f"({bases})" if bases else "")
        return None

    for node in tree.body:
        text = describe(node)
        if text is not None:
            lines.append(f"L{node.lineno}: {text}")
            if isinstance(node, ast.ClassDef):
                for child in node.body:
                    sub = describe(child)
                    if sub is not None:
                        lines.append(f"    L{child.lineno}: {sub}")
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [t.id for t in targets if isinstance(t, ast.Name)]
            if names:
                lines.append(f"L{node.lineno}: {', '.join(names)} = …")
    return lines


_GENERIC_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+(\w+)"), "class"),
    (re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s*\*?\s*(\w+)"), "function"),
    (re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?(?:\(|function\b)"), "function"),
    (re.compile(r"^\s*(?:export\s+)?(?:interface|type|enum)\s+(\w+)"), "type"),
    (re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?fn\s+(\w+)"), "fn"),
    (re.compile(r"^\s*(?:pub\s+)?(?:struct|enum|trait)\s+(\w+)"), "type"),
    (re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?(\w+)\s*\("), "func"),
    (re.compile(r"^\s*(?:public|private|protected|static|final|\s)+[\w<>\[\],\s]+\s+(\w+)\s*\([^;]*\)\s*\{"), "method"),
    (re.compile(r"^([A-Za-z_][\w.]*)\s*\([^)]*\)\s*\{"), "function"),
]


def generic_outline(source: str) -> list[str]:
    lines: list[str] = []
    for lineno, line in enumerate(source.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith(("//", "#", "*", "/*")):
            continue
        for pattern, kind in _GENERIC_PATTERNS:
            if pattern.search(line):
                lines.append(f"L{lineno}: [{kind}] {stripped[:100]}")
                break
        if len(lines) >= 200:
            lines.append("… (outline truncated)")
            break
    return lines


def _code_outline(args: dict[str, Any], ctx: ToolContext) -> str:
    sb = FileSandbox(ctx.config.files.workspace)
    target = sb.resolve(args["path"], must_exist=True)
    if not target.is_file():
        raise FilesError(f"'{sb.display(target)}' is not a file.")
    if target.stat().st_size > ctx.config.files.max_read_bytes:
        raise FilesError(f"{sb.display(target)} is too large to outline.")
    source = target.read_bytes().decode("utf-8", errors="replace")
    lines = python_outline(source) if target.suffix.lower() == ".py" else generic_outline(source)
    if not lines:
        return f"{sb.display(target)}: no classes or functions were found."
    return f"{sb.display(target)} outline:\n" + "\n".join(lines)


# ----------------------------------------------------------------- write tools
def _write(args: dict[str, Any], ctx: ToolContext) -> str:
    sb = FileSandbox(ctx.config.files.workspace)
    target = sb.resolve(args["path"])
    content = args.get("content")
    if not isinstance(content, str):
        raise FilesError("The 'content' argument must be text.")
    encoded = content.encode("utf-8")
    limit = ctx.config.files.max_write_bytes
    if len(encoded) > limit:
        raise FilesError(f"Content is {_human_size(len(encoded))}, larger than the write limit ({_human_size(limit)}).")
    if target.exists() and target.is_dir():
        raise FilesError(f"'{sb.display(target)}' is a directory.")
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if args.get("append") else "w"
    with open(target, mode, encoding="utf-8", newline="\n") as fh:
        fh.write(content)
    verb = "Appended" if args.get("append") else "Wrote"
    return f"{verb} {_human_size(len(encoded))} to {sb.display(target)}."


def _edit(args: dict[str, Any], ctx: ToolContext) -> str:
    sb = FileSandbox(ctx.config.files.workspace)
    target = sb.resolve(args["path"], must_exist=True)
    if not target.is_file():
        raise FilesError(f"'{sb.display(target)}' is not a file.")
    old = args.get("old")
    new = args.get("new")
    if not isinstance(old, str) or not old:
        raise FilesError("The 'old' text to replace is required and must not be empty.")
    if not isinstance(new, str):
        raise FilesError("The 'new' text must be a string.")
    size = target.stat().st_size
    if size > ctx.config.files.max_read_bytes:
        raise FilesError(f"{sb.display(target)} is too large to edit with this tool.")
    text = target.read_text(encoding="utf-8", errors="replace")
    count = text.count(old)
    if count == 0:
        raise FilesError(f"The 'old' text was not found in {sb.display(target)}.")
    replace_all = bool(args.get("replace_all"))
    if count > 1 and not replace_all:
        raise FilesError(
            f"The 'old' text appears {count} times in {sb.display(target)}. Include more surrounding context or set replace_all=true."
        )
    updated = text.replace(old, new) if replace_all else text.replace(old, new, 1)
    encoded = updated.encode("utf-8")
    if len(encoded) > ctx.config.files.max_write_bytes:
        raise FilesError("The edited file would exceed the write limit.")
    target.write_text(updated, encoding="utf-8", newline="\n")
    return f"Replaced {count if replace_all else 1} occurrence(s) in {sb.display(target)}."


def register(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            name="files_list",
            description="List files and folders inside the workspace (optionally filtered by a glob pattern such as '*.py').",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "maxLength": 500},
                    "pattern": {"type": "string", "maxLength": 100},
                },
            },
            handler=_list,
            category="files_read",
            risk="safe",
            keywords=("list", "files", "folder", "directory", "workspace", "project", "ls", "dir"),
        )
    )
    registry.register(
        ToolSpec(
            name="files_read",
            description="Read a text file from the workspace with line numbers. Use start_line/end_line for large files.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "maxLength": 500},
                    "start_line": {"type": "integer", "minimum": 1},
                    "end_line": {"type": "integer", "minimum": 1},
                },
                "required": ["path"],
            },
            handler=_read,
            category="files_read",
            risk="safe",
            keywords=("read", "file", "open", "show", "cat", "content", "view", "lines", "code"),
        )
    )
    registry.register(
        ToolSpec(
            name="files_search",
            description="Search for text inside workspace files (plain text or regular expression) and return matching lines.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "maxLength": 300},
                    "path": {"type": "string", "maxLength": 500},
                    "pattern": {"type": "string", "maxLength": 100},
                    "regex": {"type": "boolean"},
                    "max_results": {"type": "integer", "minimum": 1, "maximum": 100},
                },
                "required": ["query"],
            },
            handler=_search,
            category="files_read",
            risk="safe",
            keywords=("search", "grep", "find", "code", "text", "match", "files", "contains"),
        )
    )
    registry.register(
        ToolSpec(
            name="code_outline",
            description="Summarise the classes, functions and methods of a source file (Python AST, generic patterns elsewhere).",
            parameters={
                "type": "object",
                "properties": {"path": {"type": "string", "maxLength": 500}},
                "required": ["path"],
            },
            handler=_code_outline,
            category="files_read",
            risk="safe",
            keywords=("outline", "structure", "code", "class", "function", "method", "summarize", "explain", "symbols"),
        )
    )
    registry.register(
        ToolSpec(
            name="files_write",
            description="Create or overwrite a text file inside the workspace (set append=true to add to the end).",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "maxLength": 500},
                    "content": {"type": "string"},
                    "append": {"type": "boolean"},
                },
                "required": ["path", "content"],
            },
            handler=_write,
            category="files_write",
            risk="confirm",
            keywords=("write", "create", "save", "file", "edit", "make", "append", "code"),
        )
    )
    registry.register(
        ToolSpec(
            name="files_edit",
            description="Replace an exact piece of text in a workspace file. Fails if the old text is missing or ambiguous.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "maxLength": 500},
                    "old": {"type": "string"},
                    "new": {"type": "string"},
                    "replace_all": {"type": "boolean"},
                },
                "required": ["path", "old", "new"],
            },
            handler=_edit,
            category="files_write",
            risk="confirm",
            keywords=("edit", "replace", "change", "fix", "update", "refactor", "file", "code", "patch"),
        )
    )
