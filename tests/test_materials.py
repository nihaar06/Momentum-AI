"""Materials ingestion: file types, extraction, chunking, URL safety, pipeline.
Database, embeddings, DNS and HTTP are faked; no network calls."""
import io
import socket
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import httpx
import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from src.services import embeddings, materials
from src.services.materials import MaterialError

USER = "11111111-1111-1111-1111-111111111111"


def make_pdf(pages: list[str]) -> bytes:
    """A real PDF with one line of extractable text per page ('' = blank page)."""
    w = PdfWriter()
    font = w._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    }))
    for text in pages:
        page = w.add_blank_page(612, 792)
        if text:
            page[NameObject("/Resources")] = DictionaryObject(
                {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode())
            page[NameObject("/Contents")] = w._add_object(stream)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


# --- file types -----------------------------------------------------------

@pytest.mark.parametrize("name,data,expected", [
    ("notes.pdf", b"%PDF-1.7 ...", "pdf"),
    ("notes.MD", b"# SQL", "md"),
    ("notes.markdown", b"# SQL", "md"),
    ("notes.txt", "Café joins".encode(), "txt"),
])
def test_detect_file_type(name, data, expected):
    assert materials.detect_file_type(name, data) == expected


@pytest.mark.parametrize("name,data", [
    ("fake.pdf", b"<html>not a pdf"),        # extension lies
    ("notes.txt", b"\xff\xfe\x00bad"),       # not UTF-8
    ("slides.pptx", b"PK..."),
    ("noextension", b"hello"),
])
def test_detect_file_type_rejects(name, data):
    with pytest.raises(MaterialError):
        materials.detect_file_type(name, data)


def test_storage_path_is_under_user_folder_and_sanitised():
    path = materials.storage_path(USER, 7, "../../etc/My Notes (v2).pdf")
    assert path.startswith(f"{USER}/7/")
    assert ".." not in path and " " not in path and path.endswith("My_Notes_v2_.pdf")


# --- extraction -----------------------------------------------------------

def test_extract_pdf_keeps_page_numbers():
    pages = materials.extract_pdf(make_pdf(["Joins combine rows.", "Window functions rank rows."]))
    assert pages == [(1, "Joins combine rows."), (2, "Window functions rank rows.")]


def test_scanned_or_blank_pdf_is_a_clear_error():
    with pytest.raises(MaterialError, match="Scanned"):
        materials.extract_pdf(make_pdf(["", ""]))


def test_corrupt_pdf_is_a_clear_error():
    with pytest.raises(MaterialError, match="Could not read"):
        materials.extract_pdf(b"%PDF-1.4 garbage")


def test_extract_html_keeps_article_and_drops_chrome():
    html = """<html><head><title>SQL Joins Guide</title><script>track()</script></head>
    <body><nav>Home | About</nav>
    <article><h1>Joins</h1><p>An INNER JOIN returns matching rows.</p></article>
    <footer>Copyright</footer></body></html>"""
    title, text = materials.extract_html(html)
    assert title == "SQL Joins Guide"
    assert "INNER JOIN returns matching rows" in text
    assert "Home" not in text and "track" not in text and "Copyright" not in text


# --- chunking -------------------------------------------------------------

def test_short_text_is_one_chunk():
    assert materials.chunk_text("Para one.\n\nPara two.") == ["Para one.\n\nPara two."]


def test_chunks_respect_size_overlap_and_lose_nothing():
    paragraphs = [f"Paragraph {i} explains topic number {i} in detail." * 4 for i in range(30)]
    chunks = materials.chunk_text("\n\n".join(paragraphs), size=600, overlap=100)

    assert len(chunks) > 1
    assert all(len(c) <= 600 for c in chunks)
    for p in paragraphs:                         # every paragraph survives intact
        assert any(p in c for c in chunks)
    for prev, nxt in zip(chunks, chunks[1:]):    # each chunk opens with the previous tail
        assert nxt.split("\n\n")[0] in prev


def test_oversized_paragraph_is_split_at_sentences():
    para = " ".join(f"Sentence {i} is here." for i in range(200))
    chunks = materials.chunk_text(para, size=300, overlap=0)
    assert all(len(c) <= 300 for c in chunks)
    assert all(c.rstrip().endswith(".") for c in chunks)


def test_chunk_pages_records_page():
    chunks = materials.chunk_pages([(1, "Page one text."), (2, "Page two text."), (None, "Plain.")])
    assert [c["metadata"] for c in chunks] == [{"page": 1}, {"page": 2}, {}]


# --- URL safety -----------------------------------------------------------

def fake_dns(monkeypatch, mapping):
    def getaddrinfo(host, *args, **kwargs):
        if host not in mapping:
            raise socket.gaierror("unknown")
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (mapping[host], 0))]
    monkeypatch.setattr(materials.socket, "getaddrinfo", getaddrinfo)


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "::1"])
def test_private_addresses_are_refused(monkeypatch, ip):
    fake_dns(monkeypatch, {"internal.example": ip})
    with pytest.raises(MaterialError, match="not a public website"):
        materials._assert_public_host("internal.example")


@pytest.mark.parametrize("url", ["ftp://example.com/file", "javascript:alert(1)", "example.com/no-scheme"])
def test_non_http_urls_are_refused(url):
    with pytest.raises(MaterialError):
        materials.validate_url(url)


@pytest.fixture
def web(monkeypatch):
    """Fake public web: route path -> httpx.Response."""
    fake_dns(monkeypatch, {"docs.example.com": "93.184.216.34", "internal.example": "10.0.0.1"})
    routes = {}
    monkeypatch.setattr(materials, "_transport",
                        httpx.MockTransport(lambda req: routes[str(req.url)]))
    return routes


def test_fetch_html_page(web):
    web["https://docs.example.com/joins"] = httpx.Response(
        200, headers={"content-type": "text/html; charset=utf-8"},
        content=b"<title>Joins</title><main><p>LEFT JOIN keeps all left rows.</p></main>")
    title, pages = materials.fetch_url("https://docs.example.com/joins")
    assert title == "Joins" and "LEFT JOIN keeps all left rows." in pages[0][1]


def test_fetch_pdf_link(web):
    web["https://docs.example.com/guide.pdf"] = httpx.Response(
        200, headers={"content-type": "application/pdf"}, content=make_pdf(["Indexes speed up reads."]))
    title, pages = materials.fetch_url("https://docs.example.com/guide.pdf")
    assert title is None and pages == [(1, "Indexes speed up reads.")]


def test_redirect_to_private_address_is_refused(web):
    web["https://docs.example.com/go"] = httpx.Response(302, headers={"location": "http://internal.example/admin"})
    with pytest.raises(MaterialError, match="not a public website"):
        materials.fetch_url("https://docs.example.com/go")


def test_oversized_page_is_refused(web, monkeypatch):
    monkeypatch.setattr(materials, "MAX_URL_BYTES", 100)
    web["https://docs.example.com/big"] = httpx.Response(200, headers={"content-type": "text/plain"}, content=b"x" * 500)
    with pytest.raises(MaterialError, match="larger than"):
        materials.fetch_url("https://docs.example.com/big")


def test_http_error_page_is_refused(web):
    web["https://docs.example.com/missing"] = httpx.Response(404)
    with pytest.raises(MaterialError, match="404"):
        materials.fetch_url("https://docs.example.com/missing")


# --- ingestion pipeline ---------------------------------------------------

@pytest.fixture
def pipeline(monkeypatch):
    op = MagicMock()
    monkeypatch.setattr(materials, "op", op)
    embedded = []

    def embed(texts):
        embedded.extend(texts)
        return [[0.1] * 3 for _ in texts]

    monkeypatch.setattr(embeddings, "embed_texts", embed)
    return op, embedded


def document(source_type="pdf", **extra):
    return {"document_id": 5, "user_id": USER, "roadmap_id": 7, "title": "SQL notes.pdf",
            "source_type": source_type, **extra}


def test_ingest_pdf_stores_page_tagged_chunks(pipeline):
    op, embedded = pipeline
    materials.ingest_file(document(), make_pdf(["Joins combine rows.", "Window functions rank rows."]))

    rows = op.add_document_chunks.call_args.args[0]
    assert [r["metadata"] for r in rows] == [{"page": 1}, {"page": 2}]
    assert all(r["user_id"] == USER and r["roadmap_id"] == 7 and r["document_id"] == 5 for r in rows)
    assert embedded[0] == "SQL notes.pdf\n\nJoins combine rows."   # title embedded with the chunk
    assert rows[0]["content"] == "Joins combine rows."              # but not stored in it
    op.update_document.assert_called_with(5, {"status": "ready", "chunk_count": 2, "error": None})


def test_ingest_failure_is_recorded_with_a_friendly_message(pipeline):
    op, _ = pipeline
    materials.ingest_file(document(), make_pdf([""]))
    op.add_document_chunks.assert_not_called()
    status = op.update_document.call_args.args[1]
    assert status["status"] == "failed" and "Scanned PDFs" in status["error"]


def test_embedding_outage_is_recorded(pipeline, monkeypatch):
    op, _ = pipeline
    monkeypatch.setattr(embeddings, "embed_texts", MagicMock(side_effect=embeddings.EmbeddingError("429")))
    materials.ingest_file(document("txt", title="notes.txt"), b"Some notes")
    assert "search index is unavailable" in op.update_document.call_args.args[1]["error"]


def test_too_long_material_is_refused(pipeline, monkeypatch):
    op, _ = pipeline
    monkeypatch.setattr(materials, "MAX_CHUNKS_PER_DOCUMENT", 2)
    text = "\n\n".join(f"Paragraph {i}. " * 60 for i in range(10)).encode()
    materials.ingest_file(document("txt", title="long.txt"), text)
    assert "too long" in op.update_document.call_args.args[1]["error"]


def test_ingest_url_uses_page_title(pipeline, web):
    op, _ = pipeline
    web["https://docs.example.com/joins"] = httpx.Response(
        200, headers={"content-type": "text/html"}, content=b"<title>Joins Guide</title><p>Joins.</p>")
    materials.ingest_url(document("url", title="https://docs.example.com/joins",
                                  source_url="https://docs.example.com/joins"))
    fields = op.update_document.call_args.args[1]
    assert fields["status"] == "ready" and fields["title"] == "Joins Guide"


def test_unreachable_url_is_a_friendly_error(pipeline, monkeypatch):
    op, _ = pipeline
    fake_dns(monkeypatch, {"docs.example.com": "93.184.216.34"})

    def refuse(request):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(materials, "_transport", httpx.MockTransport(refuse))
    materials.ingest_url(document("url", source_url="https://docs.example.com/x"))
    assert op.update_document.call_args.args[1]["error"] == "Could not download that page."


# --- listing --------------------------------------------------------------

def test_list_hides_task_index_and_expires_stuck_uploads(pipeline):
    op, _ = pipeline
    old = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    new = datetime.now(timezone.utc).isoformat()
    op.list_documents.return_value = [
        {"document_id": 1, "source_type": "roadmap_task", "status": "ready", "created_at": old},
        {"document_id": 2, "source_type": "pdf", "status": "processing", "created_at": old},
        {"document_id": 3, "source_type": "md", "status": "processing", "created_at": new},
    ]
    listed = materials.list_materials(USER, 7)
    assert [(d["document_id"], d["status"]) for d in listed] == [(2, "failed"), (3, "processing")]
    op.update_document.assert_called_once()
    assert op.update_document.call_args.args[0] == 2


@pytest.mark.parametrize("code", [401, 403, 429])
def test_blocking_sites_suggest_uploading_a_pdf(web, code):
    web["https://docs.example.com/blocked"] = httpx.Response(code)
    with pytest.raises(MaterialError, match="save it as a PDF"):
        materials.fetch_url("https://docs.example.com/blocked")


def test_requests_send_the_configured_user_agent(web, monkeypatch):
    monkeypatch.setattr(materials, "USER_AGENT", "TestAgent/1.0 (contact@example.org)")
    seen = {}

    def handler(request):
        seen["ua"] = request.headers["user-agent"]
        return httpx.Response(200, headers={"content-type": "text/plain"}, content=b"hello")

    monkeypatch.setattr(materials, "_transport", httpx.MockTransport(handler))
    materials.fetch_url("https://docs.example.com/page")
    assert seen["ua"] == "TestAgent/1.0 (contact@example.org)"


# --- Markdown sections ------------------------------------------------------

GUIDE = """# SQL Style Guide

## The Kestrel Rule
Never use SELECT * in production.

## Joins
Always LEFT JOIN onto the calendar table.

### Example
```sql
# not a heading inside code
SELECT a FROM t
```
"""


def test_markdown_is_chunked_per_section_with_heading_path():
    chunks = materials.chunk_markdown(GUIDE)
    assert [c["metadata"]["section"] for c in chunks] == ["The Kestrel Rule", "Joins", "Example"]
    assert chunks[0]["content"] == "SQL Style Guide > The Kestrel Rule\n\nNever use SELECT * in production."
    assert chunks[2]["content"].startswith("SQL Style Guide > Joins > Example\n\n```sql")
    assert "# not a heading inside code" in chunks[2]["content"]


def test_markdown_without_headings_falls_back_to_plain_chunks():
    assert materials.chunk_markdown("Just a note.") == [{"content": "Just a note.", "metadata": {}}]


def test_ingest_markdown_stores_one_chunk_per_section(pipeline):
    op, _ = pipeline
    materials.ingest_file(document("md", title="guide.md"), GUIDE.encode())
    rows = op.add_document_chunks.call_args.args[0]
    assert len(rows) == 3
    op.update_document.assert_called_with(5, {"status": "ready", "chunk_count": 3, "error": None})
