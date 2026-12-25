"""
User-uploaded learning materials for RAG (phase 2).

A material is a PDF, Markdown or text file, or a web page (URL). Ingestion:
    extract text (per page for PDFs) -> split into overlapping chunks
    -> embed -> store in document_chunks under the material's document.
Once a document is 'ready', rag.retrieve searches it alongside the roadmap's
tasks, because match_chunks covers every ready document of the roadmap.
"""
import io
import ipaddress
import logging
import os
import re
import socket
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from pypdf import PdfReader

from src.dao.db import ops
from src.services import embeddings

log = logging.getLogger(__name__)
op = ops()

MAX_FILE_BYTES = 10 * 1024 * 1024      # uploads
MAX_URL_BYTES = 5 * 1024 * 1024        # downloaded pages
MAX_DOCUMENTS_PER_ROADMAP = 20
MAX_CHUNKS_PER_DOCUMENT = 300          # bounds embedding cost per document
CHUNK_CHARS = 1200                     # ~300 tokens
OVERLAP_CHARS = 200                    # context carried into the next chunk
MAX_REDIRECTS = 3
FETCH_TIMEOUT = 15
STALE_AFTER = timedelta(minutes=10)    # 'processing' longer than this = crashed
_transport = None                      # tests swap in an httpx.MockTransport

# Sites such as Wikipedia refuse automated clients whose User-Agent has no
# contact details. Set MATERIALS_USER_AGENT to e.g.
#   "MomentumAI-Materials/1.0 (https://your-app.example; you@example.com)"
USER_AGENT = os.getenv("MATERIALS_USER_AGENT") or f"MomentumAI-Materials/1.0 python-httpx/{httpx.__version__}"
BLOCKED_MESSAGE = ("That website blocks automated downloads. Open the page in your browser, "
                   "save it as a PDF and upload the file instead.")

CONTENT_TYPES = {"pdf": "application/pdf", "md": "text/markdown", "txt": "text/plain"}


class MaterialError(ValueError):
    """A problem with the material itself; the message is safe to show users."""


# --- file type ----------------------------------------------------------

def detect_file_type(filename: str, data: bytes) -> str:
    """'pdf', 'md' or 'txt'. Checks content, not only the extension."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext == "pdf":
        if not data.startswith(b"%PDF-"):
            raise MaterialError("This file is not a valid PDF.")
        return "pdf"
    if ext in ("md", "markdown", "txt"):
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            raise MaterialError("Text files must be UTF-8 encoded.")
        return "md" if ext in ("md", "markdown") else "txt"
    raise MaterialError("Unsupported file type. Upload a PDF, Markdown (.md) or text (.txt) file.")


def safe_filename(filename: str) -> str:
    """A storage-safe version of the user's filename (the original is kept as the title)."""
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", filename).strip("._") or "file"
    return name[-100:]


def storage_path(user_id: str, roadmap_id: int, filename: str) -> str:
    # The first folder is the user id: the bucket's read policy relies on it.
    return f"{user_id}/{roadmap_id}/{uuid.uuid4().hex}-{safe_filename(filename)}"


# --- text extraction ----------------------------------------------------

Page = tuple[int | None, str]   # (page number or None, text)


def extract_pdf(data: bytes) -> list[Page]:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise MaterialError("Password-protected PDFs are not supported.")
        pages = [(i + 1, page.extract_text() or "") for i, page in enumerate(reader.pages)]
    except MaterialError:
        raise
    except Exception as e:
        raise MaterialError(f"Could not read this PDF ({type(e).__name__}).")
    if not any(text.strip() for _, text in pages):
        raise MaterialError("No text found in this PDF. Scanned PDFs (images of pages) are not supported yet.")
    return pages


def extract_plain(data: bytes) -> list[Page]:
    text = data.decode("utf-8", errors="replace")
    if not text.strip():
        raise MaterialError("This file is empty.")
    return [(None, text)]


def extract_html(html: str) -> tuple[str | None, str]:
    """(page title, main text) of an HTML page, without navigation and scripts."""
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else None
    for tag in soup(["script", "style", "noscript", "svg", "nav", "header", "footer", "aside", "form"]):
        tag.decompose()
    main = soup.find("article") or soup.find("main") or soup.body or soup
    text = main.get_text("\n")
    text = re.sub(r"\n[ \t]*(\n[ \t]*)+", "\n\n", text)   # collapse blank lines
    return title, text.strip()


# --- chunking -----------------------------------------------------------

def _split_long(text: str, size: int) -> list[str]:
    """Splits one oversized paragraph at sentence ends, then hard-wraps."""
    pieces, current = [], ""
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if current and len(current) + 1 + len(sentence) > size:
            pieces.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}" if current else sentence
    if current:
        pieces.append(current)
    return [p[i:i + size] for p in pieces for i in range(0, len(p), size)]


def chunk_text(text: str, size: int = CHUNK_CHARS, overlap: int = OVERLAP_CHARS) -> list[str]:
    """Paragraph-aware chunks of at most `size` characters. Each chunk starts
    with the last ~`overlap` characters of the previous one, so a sentence cut
    at a boundary is still found with its context."""
    units = []
    for para in re.split(r"\n\s*\n", text):
        para = re.sub(r"[ \t]+", " ", para).strip()
        if para:
            units.extend(_split_long(para, size) if len(para) > size else [para])

    chunks, current = [], ""
    for unit in units:
        if current and len(current) + 2 + len(unit) > size:
            chunks.append(current)
            tail = current[-overlap:] if overlap else ""
            if " " in tail:
                tail = tail[tail.index(" ") + 1:]          # start at a word
            current = f"{tail}\n\n{unit}" if tail and len(tail) + 2 + len(unit) <= size else unit
        else:
            current = f"{current}\n\n{unit}" if current else unit
    if current:
        chunks.append(current)
    return chunks


_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


def chunk_markdown(text: str) -> list[dict]:
    """Chunks Markdown section by section. Each chunk starts with its heading
    path ("Guide > Joins"), so it is about one topic and embeds clearly; a
    whole file as one chunk mixes topics and matches every question weakly."""
    sections: list[tuple[str, str]] = []   # (heading path, body)
    path: list[tuple[int, str]] = []
    body: list[str] = []
    in_code = False

    def flush():
        text = "\n".join(body).strip()
        if text:
            sections.append((" > ".join(h for _, h in path), text))

    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_code = not in_code
        match = None if in_code else _HEADING.match(line)
        if match:
            flush()
            body = []
            level = len(match.group(1))
            path = [(lv, h) for lv, h in path if lv < level] + [(level, match.group(2).strip())]
        else:
            body.append(line)
    flush()

    if not sections:
        return chunk_pages([(None, text)])
    out = []
    for heading, section_text in sections:
        for content in chunk_text(section_text):
            chunk = {"content": f"{heading}\n\n{content}" if heading else content, "metadata": {}}
            if heading:
                chunk["metadata"]["section"] = heading.split(" > ")[-1][:120]
            out.append(chunk)
    return out


def chunk_pages(pages: list[Page]) -> list[dict]:
    """Chunks per page, so every chunk can cite its exact page."""
    out = []
    for page, text in pages:
        for content in chunk_text(text):
            out.append({"content": content, "metadata": {"page": page} if page else {}})
    return out


# --- URL fetching (with SSRF protection) --------------------------------

def _assert_public_host(host: str) -> None:
    """Refuses hosts that resolve to private, loopback, link-local or reserved
    addresses, so a user cannot make the server fetch internal resources."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        raise MaterialError("Could not resolve that website's address.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise MaterialError("That address is not a public website.")


def validate_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise MaterialError("Enter a full http:// or https:// link.")
    return parsed.geturl()


def validate_public_url(url: str) -> str:
    """validate_url plus the public-address check, so an obviously internal
    link is refused at once instead of being saved as a failed material.
    fetch_url checks again on every request and redirect."""
    url = validate_url(url)
    _assert_public_host(urlparse(url).hostname)
    return url


def fetch_url(url: str) -> tuple[str | None, list[Page]]:
    """Downloads a page (HTML, plain text or PDF) and returns (title, pages)."""
    current = validate_url(url)
    with httpx.Client(timeout=FETCH_TIMEOUT, follow_redirects=False, transport=_transport,
                      headers={"User-Agent": USER_AGENT}) as client:
        for _ in range(MAX_REDIRECTS + 1):
            _assert_public_host(urlparse(current).hostname)
            with client.stream("GET", current) as resp:
                if resp.is_redirect:
                    current = validate_url(urljoin(current, resp.headers.get("location", "")))
                    continue
                if resp.status_code in (401, 403, 429):
                    raise MaterialError(BLOCKED_MESSAGE)
                if resp.status_code >= 400:
                    raise MaterialError(f"The website answered with HTTP {resp.status_code}.")

                body = b""
                for part in resp.iter_bytes():
                    body += part
                    if len(body) > MAX_URL_BYTES:
                        raise MaterialError("That page is larger than 5 MB.")
                content_type = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                charset = resp.encoding or "utf-8"
                break
        else:
            raise MaterialError("Too many redirects.")

    if content_type == "application/pdf" or body.startswith(b"%PDF-"):
        return None, extract_pdf(body)
    if content_type in ("text/html", "application/xhtml+xml", ""):
        title, text = extract_html(body.decode(charset, errors="replace"))
    elif content_type.startswith("text/"):
        title, text = None, body.decode(charset, errors="replace")
    else:
        raise MaterialError(f"Unsupported page type ({content_type}).")
    if not text.strip():
        raise MaterialError("No readable text found on that page.")
    return title, [(None, text)]


# --- ingestion ----------------------------------------------------------

def _store_chunks(document: dict, title: str, chunks: list[dict]) -> int:
    if not chunks:
        raise MaterialError("No text could be extracted.")
    if len(chunks) > MAX_CHUNKS_PER_DOCUMENT:
        raise MaterialError(
            f"This material is too long ({len(chunks)} sections; the limit is "
            f"{MAX_CHUNKS_PER_DOCUMENT}). Split it into smaller files."
        )
    # The title is embedded with each chunk so "in my SQL notes..." can match it.
    vectors = embeddings.embed_texts([f"{title}\n\n{c['content']}" for c in chunks])
    rows = [
        {
            "document_id": document["document_id"],
            "user_id": document["user_id"],
            "roadmap_id": document["roadmap_id"],
            "chunk_index": i,
            "content": c["content"],
            "metadata": c["metadata"],
            "embedding": v,
        }
        for i, (c, v) in enumerate(zip(chunks, vectors))
    ]
    op.add_document_chunks(rows)
    return len(rows)


def _fail(document: dict, error: Exception) -> None:
    message = str(error) if isinstance(error, MaterialError) else \
        "Processing failed. Please try again later."
    if isinstance(error, embeddings.EmbeddingError):
        message = "The search index is unavailable right now. Please try again later."
    op.update_document(document["document_id"], {"status": "failed", "error": message[:500]})


def ingest_file(document: dict, data: bytes) -> None:
    """Background task: extract, chunk and embed an uploaded file."""
    try:
        if document["source_type"] == "pdf":
            chunks = chunk_pages(extract_pdf(data))
        elif document["source_type"] == "md":
            chunks = chunk_markdown(extract_plain(data)[0][1])
        else:
            chunks = chunk_pages(extract_plain(data))
        count = _store_chunks(document, document["title"], chunks)
        op.update_document(document["document_id"], {"status": "ready", "chunk_count": count, "error": None})
        log.info("Ingested document %s: %d chunks", document["document_id"], count)
    except Exception as e:
        if not isinstance(e, MaterialError):
            log.exception("Ingesting document %s failed", document["document_id"])
        _fail(document, e)


def ingest_url(document: dict) -> None:
    """Background task: fetch, extract, chunk and embed a web page."""
    try:
        page_title, pages = fetch_url(document["source_url"])
        title = (page_title or document["title"])[:200]
        count = _store_chunks(document, title, chunk_pages(pages))
        op.update_document(document["document_id"],
                           {"status": "ready", "chunk_count": count, "title": title, "error": None})
        log.info("Ingested URL document %s: %d chunks", document["document_id"], count)
    except Exception as e:
        if not isinstance(e, (MaterialError, httpx.HTTPError)):
            log.exception("Ingesting URL document %s failed", document["document_id"])
        if isinstance(e, httpx.HTTPError):
            e = MaterialError("Could not download that page.")
        _fail(document, e)


# --- listing --------------------------------------------------------------

def _is_stale(document: dict) -> bool:
    created = datetime.fromisoformat(document["created_at"])
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - created > STALE_AFTER


def list_materials(user_id: str, roadmap_id: int) -> list[dict]:
    """The user's materials (not the internal task index). A document stuck
    in 'processing' (e.g. the server restarted mid-ingestion) is marked failed."""
    materials = []
    for doc in op.list_documents(user_id, roadmap_id):
        if doc["source_type"] == "roadmap_task":
            continue
        if doc["status"] == "processing" and _is_stale(doc):
            doc = {**doc, "status": "failed", "error": "Processing timed out. Please upload it again."}
            op.update_document(doc["document_id"], {"status": "failed", "error": doc["error"]})
        materials.append(doc)
    return materials
