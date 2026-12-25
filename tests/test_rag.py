"""Local document search: chunking, text extraction, SQLite FTS index and docs tools."""

from __future__ import annotations

import pytest

from ibi.core.tools import ToolContext
from ibi.rag.chunker import chunk_text
from ibi.rag.extract import UnsupportedDocument, extract_text, is_supported_file
from ibi.rag.index import RagError


def ctx_for(services) -> ToolContext:
    return ToolContext(
        config=services.config, db=services.db, permissions=services.permissions, bus=services.bus, services=services
    )


# --------------------------------------------------------------------------
# Chunker & extraction
# --------------------------------------------------------------------------
def test_chunk_text_splits_on_markdown_headings():
    text = "# Handbook\n\nWelcome to the company.\n\n## Vacation\n\nYou get 25 days of paid leave.\n\n## Expenses\n\nSubmit receipts within 30 days."
    chunks = chunk_text(text, max_chars=200, overlap=20)
    assert [c.heading for c in chunks] == ["Handbook", "Vacation", "Expenses"]
    assert "Welcome to the company." in chunks[0].text
    assert "25 days of paid leave" in chunks[1].text
    assert all(len(c.text) <= 200 for c in chunks)


def test_chunk_text_respects_limits_and_overlap():
    paragraph = " ".join(f"Sentence number {i} talks about topic{i % 7}." for i in range(120))
    chunks = chunk_text(paragraph, max_chars=300, overlap=60)
    assert len(chunks) > 5
    assert all(len(c.text) <= 300 for c in chunks)
    assert all(c.text.strip() for c in chunks)
    # Consecutive chunks share trailing/leading text because of the overlap window.
    first_tail = chunks[0].text[-40:].split()[-2:]
    assert any(word in chunks[1].text for word in first_tail)


def test_chunk_text_edge_cases():
    assert chunk_text("") == []
    assert chunk_text("   \n\n  ") == []
    assert chunk_text("short text")[0].text == "short text"
    long_word = "a" * 500
    pieces = chunk_text(long_word, max_chars=120, overlap=0)
    assert all(len(p.text) <= 120 for p in pieces)
    assert sum(len(p.text) for p in pieces) == 500
    # Overlap is clamped to half of max_chars and max_chars has a floor of 100.
    tiny = chunk_text("word " * 400, max_chars=10, overlap=999)
    assert all(len(c.text) <= 100 for c in tiny)


def test_extract_text_formats(tmp_path):
    md = tmp_path / "doc.md"
    md.write_bytes(b"# Title\r\n\r\nBody text\r\n")
    assert extract_text(md) == "# Title\n\nBody text\n"

    html = tmp_path / "page.html"
    html.write_text("<html><body><h1>Hello</h1><script>bad()</script><p>World</p></body></html>", encoding="utf-8")
    extracted = extract_text(html)
    assert "Hello" in extracted and "World" in extracted and "bad()" not in extracted

    binary = tmp_path / "data.txt"
    binary.write_bytes(b"abc\x00def")
    with pytest.raises(UnsupportedDocument):
        extract_text(binary)

    unknown = tmp_path / "image.png"
    unknown.write_bytes(b"\x89PNG")
    with pytest.raises(UnsupportedDocument):
        extract_text(unknown)
    assert is_supported_file(md) and not is_supported_file(unknown)
    assert ".pdf" in ".pdf" and is_supported_file(tmp_path / "x.PDF")


# --------------------------------------------------------------------------
# Index
# --------------------------------------------------------------------------
@pytest.fixture
def docs_dir(services):
    return services.paths.docs_dir


def write_docs(docs_dir):
    (docs_dir / "handbook.md").write_text(
        "# Apollo Handbook\n\n## Onboarding\n\nThe Apollo onboarding checklist starts with a laptop and a badge.\n\n"
        "## Vacation\n\nEmployees receive 25 vacation days every year.\n",
        encoding="utf-8",
    )
    (docs_dir / "recipes.txt").write_text(
        "Grandma's pancake recipe needs flour, milk and two eggs. Cook on a hot griddle until golden.\n",
        encoding="utf-8",
    )
    (docs_dir / "nested").mkdir(exist_ok=True)
    (docs_dir / "nested" / "code.py").write_text("def compute_invoice_total(items):\n    return sum(items)\n", encoding="utf-8")
    (docs_dir / "ignored.bin").write_bytes(b"\x00\x01\x02")


def test_index_search_and_reindex(services, docs_dir):
    write_docs(docs_dir)
    rag = services.rag
    result = rag.index_roots()
    assert result["files_indexed"] == 3
    assert result["files_failed"] == 0
    assert result["chunks_added"] >= 3
    stats = rag.stats()
    assert stats["documents"] == 3 and stats["chunks"] == result["chunks_added"]
    assert stats["roots"] == [str(docs_dir)]
    assert stats["fts"] is True

    titles = {d["title"] for d in rag.list_documents()}
    assert titles == {"handbook", "recipes", "code"}

    hits = rag.search("vacation days")
    assert hits and hits[0]["title"] == "handbook"
    assert hits[0]["heading"] == "Vacation"
    assert "25 vacation days" in hits[0]["content"]
    for key in ("chunk_id", "document_id", "source", "title", "heading", "content", "snippet", "score"):
        assert key in hits[0]
    assert hits[0]["score"] > 0

    assert rag.search("invoice total items")[0]["title"] == "code"
    assert rag.search("flour milk eggs")[0]["title"] == "recipes"
    assert rag.search("vacation", k=1) and len(rag.search("vacation", k=1)) == 1
    assert rag.search("") == []
    assert rag.search("the and for") == []  # only stopwords
    assert rag.search("xylophone-quasar-nonexistent") == []

    # Unchanged files are skipped on the second run.
    again = rag.index_roots()
    assert again["files_indexed"] == 0
    assert again["files_skipped"] == 3
    assert rag.stats()["documents"] == 3

    # Editing a file re-indexes it without duplicating the document.
    (docs_dir / "recipes.txt").write_text("Updated pancake recipe: use buttermilk instead of milk.", encoding="utf-8")
    changed = rag.index_path(docs_dir)
    assert changed["files_indexed"] == 1 and changed["files_skipped"] == 2
    assert rag.search("buttermilk")[0]["title"] == "recipes"
    assert rag.search("griddle") == []
    assert rag.stats()["documents"] == 3

    # Deleting a file removes its stale document on the next folder index.
    (docs_dir / "nested" / "code.py").unlink()
    pruned = rag.index_path(docs_dir)
    assert pruned["files_removed"] == 1
    assert rag.search("compute_invoice_total") == []
    assert rag.stats()["documents"] == 2


def test_index_single_file_and_boundaries(services, docs_dir, tmp_path):
    write_docs(docs_dir)
    rag = services.rag
    outside = tmp_path / "outside.md"
    outside.write_text("# Secret\n\noutside the allowed roots\n", encoding="utf-8")

    with pytest.raises(RagError) as exc:
        rag.index_path(outside)
    assert "outside the configured document folders" in str(exc.value)
    assert rag.index_path(outside, allow_outside=True)["files_indexed"] == 1
    assert rag.search("outside allowed roots")

    with pytest.raises(RagError) as exc:
        rag.index_path(docs_dir / "missing.md")
    assert "does not exist" in str(exc.value)

    single = rag.index_path(docs_dir / "handbook.md")
    assert single["files_indexed"] == 1 and single["chunks_added"] >= 2
    assert rag.is_allowed(docs_dir / "handbook.md") is True
    assert rag.is_allowed(docs_dir.parent / "handbook.md") is False

    # top_level_only skips nested folders.
    rag.clear()
    top = rag.index_path(docs_dir, recursive=False)
    assert top["files_indexed"] == 2
    assert "code" not in {d["title"] for d in rag.list_documents()}


def test_document_management(services, docs_dir):
    write_docs(docs_dir)
    rag = services.rag
    rag.index_roots()
    docs = rag.list_documents()
    handbook = next(d for d in docs if d["title"] == "handbook")
    assert handbook["chunks"] >= 2 and handbook["size"] > 0
    assert rag.remove_document(handbook["id"]) is True
    assert rag.remove_document(handbook["id"]) is False
    assert rag.search("vacation") == []
    assert rag.stats()["documents"] == 2
    assert rag.clear() == 2
    assert rag.stats()["documents"] == 0 and rag.stats()["chunks"] == 0
    assert rag.search("pancake") == []


def test_embeddings_are_optional_and_degrade_gracefully(services, docs_dir, fake_ollama):
    write_docs(docs_dir)
    services.config.rag.embeddings = True
    rag = services.rag
    result = rag.index_roots()
    assert result["files_indexed"] == 3
    stats = rag.stats()
    assert stats["embeddings"] == stats["chunks"] and stats["embeddings"] > 0
    assert any(r["path"] == "/api/embed" for r in fake_ollama.requests)
    hits = rag.search("vacation days")
    assert hits and hits[0]["title"] == "handbook"


def test_embeddings_failure_falls_back_to_keyword_search(services, docs_dir, fake_ollama):
    write_docs(docs_dir)
    services.config.rag.embeddings = True
    rag = services.rag
    fake_ollama.embeddings = []  # wrong vector count -> provider error -> keyword fallback
    rag.index_roots()
    assert rag.stats()["embeddings"] == 0
    assert rag.search("vacation days")[0]["title"] == "handbook"


# --------------------------------------------------------------------------
# Docs tools through the registry
# --------------------------------------------------------------------------
def test_docs_tools(services, docs_dir):
    ctx = ctx_for(services)
    empty = services.registry.execute("docs_search", {"query": "vacation"}, ctx)
    assert empty.ok and "No documents are indexed yet" in empty.output

    write_docs(docs_dir)
    indexed = services.registry.execute("docs_index", {}, ctx)
    assert indexed.ok and "Indexed 3 file(s)" in indexed.output and "handbook" not in indexed.output

    found = services.registry.execute("docs_search", {"query": "vacation days", "top_k": 2}, ctx)
    assert found.ok
    assert "[1] handbook — Vacation" in found.output
    assert "25 vacation days" in found.output

    single = services.registry.execute("docs_index", {"path": str(docs_dir / "recipes.txt")}, ctx)
    assert single.ok and "Indexed 0 file(s)" in single.output and "1 unchanged" in single.output

    missing = services.registry.execute("docs_search", {"query": "zzzznotfound"}, ctx)
    assert missing.ok and "No passages" in missing.output

    # Disabled document search reports a clear error instead of running.
    services.config.rag.enabled = False
    disabled = services.registry.execute("docs_search", {"query": "vacation"}, ctx)
    assert not disabled.ok and "disabled" in disabled.error
