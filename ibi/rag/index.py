"""Local document index: chunking + SQLite FTS5 (BM25) with LIKE fallback and optional embeddings."""

from __future__ import annotations

import array
import hashlib
import logging
import math
import os
import re
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ..config import Config
from ..db import Database, utcnow
from ..providers.base import ProviderError
from .chunker import chunk_text
from .extract import UnsupportedDocument, extract_text, is_supported_file

SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__",
    "dist", "build", ".mypy_cache", ".ruff_cache", ".pytest_cache", ".idea", ".ibi",
}
MAX_FILES_PER_RUN = 5000
EMBED_BATCH = 16

_STOPWORDS = frozenset(
    {
        "the", "and", "for", "that", "with", "this", "what", "when", "where", "which", "how", "why", "who",
        "are", "was", "were", "you", "your", "can", "could", "should", "would", "does", "did", "from",
        "have", "has", "had", "about", "into", "tell", "please", "give", "there", "their", "they", "them",
        "then", "than", "but", "not", "all", "any", "our", "out", "its", "it's", "been", "being", "will",
        "just", "like", "some", "more", "most", "also", "very", "much", "many",
    }
)
_TERM_RE = re.compile(r"[a-z0-9_]{2,}", re.I)


class RagError(RuntimeError):
    """A document indexing or retrieval request was invalid."""


@dataclass
class SearchHit:
    chunk_id: int
    document_id: int
    source: str
    title: str
    ordinal: int
    heading: str
    content: str
    score: float

    def to_dict(self, *, snippet_chars: int = 500) -> dict[str, Any]:
        text = " ".join(self.content.split())
        return {
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "source": self.source,
            "title": self.title or Path(self.source).name,
            "heading": self.heading,
            "content": text[:snippet_chars],
            "snippet": text[:280] + ("…" if len(text) > 280 else ""),
            "score": round(float(self.score), 5),
        }


def _terms(query: str) -> list[str]:
    seen: list[str] = []
    for term in _TERM_RE.findall((query or "").lower()):
        if term in _STOPWORDS or term in seen:
            continue
        seen.append(term)
        if len(seen) >= 12:
            break
    return seen


def _like_escape(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _rrf(result_lists: list[list[SearchHit]], k: int, constant: int = 60) -> list[SearchHit]:
    scores: dict[int, float] = {}
    meta: dict[int, SearchHit] = {}
    for hits in result_lists:
        for rank, hit in enumerate(hits, 1):
            scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + 1.0 / (constant + rank)
            meta.setdefault(hit.chunk_id, hit)
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:k]
    return [replace(meta[chunk_id], score=score) for chunk_id, score in ranked]


class RagIndex:
    def __init__(self, db: Database, config: Config, providers: Any = None, logger: logging.Logger | None = None):
        self.db = db
        self.config = config
        self.providers = providers
        self.log = logger or logging.getLogger("ibi.rag")

    # ------------------------------------------------------------------ roots
    def allowed_roots(self) -> list[Path]:
        roots: list[Path] = []
        for raw in self.config.rag.roots:
            if str(raw).strip():
                roots.append(Path(raw).expanduser().resolve())
        return roots

    def is_allowed(self, path: Path) -> bool:
        resolved = Path(path).expanduser().resolve()
        return any(resolved == root or root in resolved.parents for root in self.allowed_roots())

    # ---------------------------------------------------------------- indexing
    def _embed(self, texts: list[str]) -> list[list[float]] | None:
        if self.providers is None:
            return None
        vectors: list[list[float]] = []
        try:
            for start in range(0, len(texts), EMBED_BATCH):
                batch = texts[start : start + EMBED_BATCH]
                vectors.extend(self.providers.embed(batch, model=self.config.rag.embed_model, timeout=120))
        except (ProviderError, Exception) as exc:  # embeddings are optional: degrade to keyword search
            self.log.warning("Embedding computation failed (%s); falling back to keyword search.", exc)
            return None
        return vectors

    def _store_vector(self, conn: sqlite3.Connection, chunk_id: int, vector: list[float]) -> None:
        blob = array.array("f", vector).tobytes()
        conn.execute(
            "INSERT OR REPLACE INTO embeddings (chunk_id, model, dim, vector) VALUES (?,?,?,?)",
            (chunk_id, self.config.rag.embed_model, len(vector), blob),
        )

    def _delete_document_rows(self, conn: sqlite3.Connection, doc_id: int) -> None:
        conn.execute("DELETE FROM embeddings WHERE chunk_id IN (SELECT id FROM chunks WHERE document_id=?)", (doc_id,))
        conn.execute("DELETE FROM chunks WHERE document_id=?", (doc_id,))
        conn.execute("DELETE FROM documents WHERE id=?", (doc_id,))

    def index_file(self, path: Path) -> tuple[str, int]:
        """Index one file. Returns ("indexed" | "skipped", chunks_added). Raises RagError/UnsupportedDocument."""
        path = Path(path).expanduser().resolve()
        try:
            stat = path.stat()
        except OSError as exc:
            raise RagError(f"Could not read {path}: {exc}") from exc
        if stat.st_size > self.config.rag.max_file_bytes:
            raise RagError(f"file is larger than the {self.config.rag.max_file_bytes // 1000} KB indexing limit")
        source = str(path)
        row = self.db.query_one("SELECT * FROM documents WHERE source=?", (source,))
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError as exc:
            raise RagError(f"Could not read {path}: {exc}") from exc
        if row is not None and row["sha256"] == digest:
            return "skipped", 0
        text = extract_text(path)
        if not text.strip():
            if row is not None:
                with self.db.transaction() as conn:
                    self._delete_document_rows(conn, int(row["id"]))
            return "skipped", 0
        chunks = chunk_text(text, self.config.rag.chunk_chars, self.config.rag.chunk_overlap)
        if not chunks:
            return "skipped", 0
        vectors: list[list[float]] | None = None
        if self.config.rag.embeddings:
            vectors = self._embed([c.text for c in chunks])
            if vectors is not None and len(vectors) != len(chunks):
                vectors = None
        now = utcnow()
        title = path.stem[:200]
        with self.db.transaction() as conn:
            if row is not None:
                doc_id = int(row["id"])
                conn.execute("DELETE FROM embeddings WHERE chunk_id IN (SELECT id FROM chunks WHERE document_id=?)", (doc_id,))
                conn.execute("DELETE FROM chunks WHERE document_id=?", (doc_id,))
                conn.execute(
                    "UPDATE documents SET title=?, mtime=?, size=?, sha256=?, indexed_at=? WHERE id=?",
                    (title, stat.st_mtime, stat.st_size, digest, now, doc_id),
                )
            else:
                cur = conn.execute(
                    "INSERT INTO documents (source, title, mtime, size, sha256, indexed_at) VALUES (?,?,?,?,?,?)",
                    (source, title, stat.st_mtime, stat.st_size, digest, now),
                )
                doc_id = int(cur.lastrowid)
            for ordinal, chunk in enumerate(chunks):
                cur = conn.execute(
                    "INSERT INTO chunks (document_id, ordinal, heading, content) VALUES (?,?,?,?)",
                    (doc_id, ordinal, chunk.heading, chunk.text),
                )
                if vectors is not None:
                    self._store_vector(conn, int(cur.lastrowid), vectors[ordinal])
        return "indexed", len(chunks)

    def _candidate_files(self, target: Path, recursive: bool) -> list[Path]:
        if target.is_file():
            return [target] if is_supported_file(target) else []
        files: list[Path] = []
        if recursive:
            for dirpath, dirnames, filenames in os.walk(target):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
                for name in sorted(filenames):
                    candidate = Path(dirpath) / name
                    if is_supported_file(candidate):
                        files.append(candidate)
                        if len(files) >= MAX_FILES_PER_RUN:
                            return files
        else:
            for child in sorted(target.iterdir()):
                if child.is_file() and is_supported_file(child):
                    files.append(child)
                    if len(files) >= MAX_FILES_PER_RUN:
                        break
        return files

    def _remove_stale(self, target: Path) -> int:
        removed = 0
        rows = self.db.query("SELECT id, source FROM documents")
        for row in rows:
            source = Path(row["source"])
            if (source == target or target in source.parents) and not source.exists():
                with self.db.transaction() as conn:
                    self._delete_document_rows(conn, int(row["id"]))
                removed += 1
        return removed

    def index_path(self, path: str | os.PathLike[str], *, recursive: bool = True, allow_outside: bool = False) -> dict[str, Any]:
        target = Path(path).expanduser().resolve()
        if not allow_outside and not self.is_allowed(target):
            roots = ", ".join(str(r) for r in self.allowed_roots()) or "(none configured)"
            raise RagError(
                f"'{target}' is outside the configured document folders ({roots}). "
                "Add the folder to rag.roots in settings first."
            )
        if not target.exists():
            raise RagError(f"Path does not exist: {target}")
        stats: dict[str, Any] = {
            "path": str(target),
            "files_indexed": 0,
            "files_skipped": 0,
            "files_failed": 0,
            "files_removed": 0,
            "chunks_added": 0,
            "errors": [],
        }
        for candidate in self._candidate_files(target, recursive):
            try:
                status, added = self.index_file(candidate)
            except (RagError, UnsupportedDocument) as exc:
                stats["files_failed"] += 1
                if len(stats["errors"]) < 8:
                    stats["errors"].append(f"{candidate.name}: {exc}")
                continue
            except Exception as exc:  # keep going: one bad file must not stop the whole index
                stats["files_failed"] += 1
                if len(stats["errors"]) < 8:
                    stats["errors"].append(f"{candidate.name}: {exc}")
                continue
            if status == "indexed":
                stats["files_indexed"] += 1
                stats["chunks_added"] += added
            else:
                stats["files_skipped"] += 1
        if target.is_dir():
            stats["files_removed"] = self._remove_stale(target)
        return stats

    def index_roots(self) -> dict[str, Any]:
        totals: dict[str, Any] = {
            "files_indexed": 0,
            "files_skipped": 0,
            "files_failed": 0,
            "files_removed": 0,
            "chunks_added": 0,
            "errors": [],
            "roots": [],
        }
        for root in self.allowed_roots():
            if not root.exists():
                totals["errors"].append(f"{root}: folder does not exist")
                continue
            result = self.index_path(root, recursive=True, allow_outside=True)
            totals["roots"].append(str(root))
            for key in ("files_indexed", "files_skipped", "files_failed", "files_removed", "chunks_added"):
                totals[key] += result[key]
            totals["errors"].extend(result["errors"][: 8 - len(totals["errors"])])
        return totals

    # ------------------------------------------------------------- management
    def remove_document(self, doc_id: int) -> bool:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT id FROM documents WHERE id=?", (doc_id,)).fetchone()
            if row is None:
                return False
            self._delete_document_rows(conn, doc_id)
        return True

    def clear(self) -> int:
        with self.db.transaction() as conn:
            count = int(conn.execute("SELECT COUNT(*) AS n FROM documents").fetchone()["n"])
            conn.execute("DELETE FROM embeddings")
            conn.execute("DELETE FROM chunks")
            conn.execute("DELETE FROM documents")
        return count

    def list_documents(self) -> list[dict[str, Any]]:
        rows = self.db.query(
            """SELECT d.id, d.source, d.title, d.size, d.mtime, d.indexed_at,
                      (SELECT COUNT(*) FROM chunks c WHERE c.document_id=d.id) AS chunks
               FROM documents d ORDER BY d.indexed_at DESC, d.id DESC"""
        )
        return [dict(r) for r in rows]

    def stats(self) -> dict[str, Any]:
        def count(table: str) -> int:
            if table not in ("documents", "chunks", "embeddings"):
                raise ValueError(f"Unexpected table: {table}")
            row = self.db.query_one(f"SELECT COUNT(*) AS n FROM {table}")  # nosec B608  # noqa: S608 - table validated above
            return int(row["n"]) if row else 0

        return {
            "documents": count("documents"),
            "chunks": count("chunks"),
            "embeddings": count("embeddings"),
            "roots": [str(r) for r in self.allowed_roots()],
            "fts": bool(self.db.fts_enabled),
            "embeddings_enabled": bool(self.config.rag.embeddings),
        }

    # ---------------------------------------------------------------- search
    def _fts_search(self, terms: list[str], limit: int) -> list[SearchHit]:
        if not self.db.fts_enabled:
            return []
        match_query = " OR ".join(f'"{term}"*' for term in terms)
        try:
            rows = self.db.query(
                """SELECT c.id AS chunk_id, c.document_id, c.ordinal, c.heading, c.content,
                          d.source, d.title, bm25(chunks_fts, 1.0, 2.0) AS rank_score
                   FROM chunks_fts
                   JOIN chunks c ON c.id = chunks_fts.rowid
                   JOIN documents d ON d.id = c.document_id
                   WHERE chunks_fts MATCH ?
                   ORDER BY rank_score
                   LIMIT ?""",
                (match_query, limit),
            )
        except sqlite3.OperationalError as exc:
            self.log.warning("FTS query failed (%s); trying plain search.", exc)
            return []
        return [
            SearchHit(
                chunk_id=int(r["chunk_id"]),
                document_id=int(r["document_id"]),
                source=r["source"],
                title=r["title"],
                ordinal=int(r["ordinal"]),
                heading=r["heading"],
                content=r["content"],
                score=-float(r["rank_score"]),
            )
            for r in rows
        ]

    def _like_search(self, terms: list[str], limit: int) -> list[SearchHit]:
        clauses: list[str] = []
        params: list[Any] = []
        for term in terms:
            pattern = f"%{_like_escape(term)}%"
            clauses.append("(c.content LIKE ? ESCAPE '\\' OR c.heading LIKE ? ESCAPE '\\')")
            params.extend([pattern, pattern])
        sql = (
            "SELECT c.id AS chunk_id, c.document_id, c.ordinal, c.heading, c.content, d.source, d.title "  # nosec B608  # noqa: S608
            "FROM chunks c JOIN documents d ON d.id = c.document_id "
            f"WHERE {' OR '.join(clauses)} LIMIT 400"
        )
        rows = self.db.query(sql, params)
        scored: list[SearchHit] = []
        for r in rows:
            haystack = f"{r['heading']} {r['content']}".lower()
            matches = sum(1 for term in terms if term in haystack)
            if matches == 0:
                continue
            scored.append(
                SearchHit(
                    chunk_id=int(r["chunk_id"]),
                    document_id=int(r["document_id"]),
                    source=r["source"],
                    title=r["title"],
                    ordinal=int(r["ordinal"]),
                    heading=r["heading"],
                    content=r["content"],
                    score=matches / len(terms),
                )
            )
        scored.sort(key=lambda h: (-h.score, h.chunk_id))
        return scored[:limit]

    def _dense_search(self, query: str, limit: int) -> list[SearchHit]:
        rows = self.db.query(
            """SELECT e.vector, c.id AS chunk_id, c.document_id, c.ordinal, c.heading, c.content, d.source, d.title
               FROM embeddings e
               JOIN chunks c ON c.id = e.chunk_id
               JOIN documents d ON d.id = c.document_id"""
        )
        if not rows:
            return []
        vectors = self._embed([query])
        if not vectors:
            return []
        query_vec = vectors[0]
        query_norm = math.sqrt(sum(x * x for x in query_vec)) or 1.0
        scored: list[tuple[float, SearchHit]] = []
        for r in rows:
            vec = array.array("f")
            blob = r["vector"]
            if len(blob) != len(query_vec) * 4:
                continue
            vec.frombytes(blob)
            norm = math.sqrt(sum(x * x for x in vec)) or 1.0
            similarity = sum(a * b for a, b in zip(vec, query_vec, strict=False)) / (norm * query_norm)
            hit = SearchHit(
                chunk_id=int(r["chunk_id"]),
                document_id=int(r["document_id"]),
                source=r["source"],
                title=r["title"],
                ordinal=int(r["ordinal"]),
                heading=r["heading"],
                content=r["content"],
                score=similarity,
            )
            scored.append((similarity, hit))
        scored.sort(key=lambda pair: (-pair[0], pair[1].chunk_id))
        return [hit for _, hit in scored[:limit]]

    def search(self, query: str, k: int | None = None) -> list[dict[str, Any]]:
        """Return the most relevant document passages for a query, best first."""
        if not self.config.rag.enabled:
            return []
        k = max(1, int(k or self.config.rag.top_k))
        terms = _terms(query)
        if not terms:
            return []
        count_row = self.db.query_one("SELECT COUNT(*) AS n FROM chunks")
        if not count_row or int(count_row["n"]) == 0:
            return []
        pool = max(k * 3, 10)
        lexical = self._fts_search(terms, pool)
        if not lexical:
            lexical = self._like_search(terms, pool)
        hits: list[SearchHit]
        if self.config.rag.embeddings:
            dense = self._dense_search(query, pool)
            if dense and lexical:
                hits = _rrf([lexical, dense], k)
            elif dense:
                hits = dense[:k]
            else:
                hits = lexical[:k]
        else:
            hits = lexical[:k]
        results: list[dict[str, Any]] = []
        seen_chunks: set[int] = set()
        for hit in hits:
            if hit.chunk_id in seen_chunks:
                continue
            seen_chunks.add(hit.chunk_id)
            results.append(hit.to_dict())
        return results
