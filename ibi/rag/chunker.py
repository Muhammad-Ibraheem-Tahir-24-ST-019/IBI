"""Text chunking that respects markdown headings, paragraphs and sentences."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class Chunk:
    text: str
    heading: str = ""


_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")


def _sections(text: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    heading = ""
    buffer: list[str] = []
    for line in text.split("\n"):
        match = _HEADING_RE.match(line)
        if match:
            if buffer and "\n".join(buffer).strip():
                sections.append((heading, "\n".join(buffer)))
            buffer = []
            heading = match.group(2).strip()[:120]
        else:
            buffer.append(line)
    if buffer and "\n".join(buffer).strip():
        sections.append((heading, "\n".join(buffer)))
    return sections


def _hard_split(piece: str, max_chars: int) -> list[str]:
    pieces: list[str] = []
    while len(piece) > max_chars:
        cut = piece.rfind(" ", 0, max_chars)
        if cut < max_chars // 2:
            cut = max_chars
        pieces.append(piece[:cut].strip())
        piece = piece[cut:].strip()
    if piece:
        pieces.append(piece)
    return pieces


def _paragraph_pieces(body: str, max_chars: int) -> list[str]:
    pieces: list[str] = []
    for para in re.split(r"\n\s*\n", body):
        para = re.sub(r"[ \t]+\n", "\n", para).strip()
        if not para:
            continue
        if len(para) <= max_chars:
            pieces.append(para)
            continue
        current = ""
        for sentence in re.split(r"(?<=[.!?。])\s+|\n", para):
            sentence = sentence.strip()
            if not sentence:
                continue
            if len(sentence) > max_chars:
                if current:
                    pieces.append(current)
                    current = ""
                pieces.extend(_hard_split(sentence, max_chars))
                continue
            if not current:
                current = sentence
            elif len(current) + 1 + len(sentence) <= max_chars:
                current = f"{current} {sentence}"
            else:
                pieces.append(current)
                current = sentence
        if current:
            pieces.append(current)
    return pieces


def chunk_text(text: str, max_chars: int = 900, overlap: int = 120) -> list[Chunk]:
    """Split a document into overlapping, heading-tagged chunks of at most ``max_chars``."""
    max_chars = max(100, int(max_chars))
    overlap = max(0, min(int(overlap), max_chars // 2))
    normalized = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.strip():
        return []
    chunks: list[Chunk] = []
    for heading, body in _sections(normalized):
        current = ""
        for piece in _paragraph_pieces(body, max_chars):
            if not current:
                current = piece
                continue
            if len(current) + 2 + len(piece) <= max_chars:
                current = f"{current}\n\n{piece}"
                continue
            chunks.append(Chunk(text=current, heading=heading))
            tail = ""
            if overlap:
                tail = current[-overlap:]
                space = tail.find(" ")
                if space != -1 and space < len(tail) - 1:
                    tail = tail[space + 1 :]
                tail = tail.strip()
            if tail and len(tail) + 2 + len(piece) <= max_chars:
                current = f"{tail}\n\n{piece}"
            else:
                current = piece
        if current.strip():
            chunks.append(Chunk(text=current.strip(), heading=heading))
    return chunks
