"""Plain-text extraction for supported document types (no mandatory dependencies)."""

from __future__ import annotations

import html
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".txt", ".md", ".markdown", ".rst", ".log", ".csv", ".tsv",
        ".py", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".env.example",
        ".html", ".htm", ".xml", ".tex", ".sql", ".sh", ".bat", ".ps1",
        ".java", ".c", ".h", ".cpp", ".hpp", ".cs", ".go", ".rs", ".rb", ".php", ".css", ".scss",
        ".docx", ".pdf",
    }
)


class UnsupportedDocument(RuntimeError):
    """The file type cannot be indexed or the file could not be parsed."""


def is_supported_file(path: Path) -> bool:
    return path.suffix.lower() in SUPPORTED_EXTENSIONS


def strip_html(markup: str) -> str:
    text = re.sub(r"(?is)<(script|style|noscript|head)\b.*?</\1\s*>", " ", markup)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _docx_text(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError, OSError) as exc:
        raise UnsupportedDocument(f"Not a readable .docx file: {path.name}") from exc
    try:
        root = ElementTree.fromstring(xml)  # nosec B314  # noqa: S314 - local .docx XML; expat does not resolve external entities
    except ElementTree.ParseError as exc:
        raise UnsupportedDocument(f"Could not parse {path.name}: {exc}") from exc
    parts: list[str] = []
    for element in root.iter():
        tag = element.tag
        if tag.endswith("}t") or tag == "t":
            if element.text:
                parts.append(element.text)
        elif tag.endswith("}tab") or tag == "tab":
            parts.append("\t")
        elif tag.endswith("}br") or tag == "br":
            parts.append("\n")
        elif tag.endswith("}tc") or tag == "tc":
            parts.append("\t")
        elif tag.endswith("}p") or tag == "p":
            parts.append("\n")
    text = "".join(parts)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _pdf_text(path: Path) -> str:
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]
    except ImportError as exc:
        raise UnsupportedDocument(
            'PDF indexing needs the optional "docs" extra: pip install "ibi-assistant[docs]"'
        ) from exc
    try:
        reader = PdfReader(str(path))
        pages = [(page.extract_text() or "").strip() for page in reader.pages[:300]]
    except Exception as exc:
        raise UnsupportedDocument(f"Could not read PDF {path.name}: {exc}") from exc
    return "\n\n".join(p for p in pages if p).strip()


def extract_text(path: Path) -> str:
    path = Path(path)
    ext = path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise UnsupportedDocument(f"Unsupported file type '{ext or path.name}'.")
    if ext == ".docx":
        return _docx_text(path)
    if ext == ".pdf":
        return _pdf_text(path)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise UnsupportedDocument(f"Could not read {path.name}: {exc}") from exc
    if b"\x00" in data[:4096]:
        raise UnsupportedDocument(f"{path.name} looks like a binary file.")
    text = data.decode("utf-8", errors="replace")
    if ext in (".html", ".htm", ".xml"):
        text = strip_html(text)
    return text.replace("\r\n", "\n").replace("\r", "\n")
