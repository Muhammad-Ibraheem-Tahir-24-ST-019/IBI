"""Local document search and retrieval-augmented generation."""

from .chunker import Chunk, chunk_text
from .extract import SUPPORTED_EXTENSIONS, UnsupportedDocument, extract_text, is_supported_file, strip_html
from .index import RagError, RagIndex, SearchHit

__all__ = [
    "SUPPORTED_EXTENSIONS",
    "Chunk",
    "RagError",
    "RagIndex",
    "SearchHit",
    "UnsupportedDocument",
    "chunk_text",
    "extract_text",
    "is_supported_file",
    "strip_html",
]
