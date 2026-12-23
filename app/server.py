#!/usr/bin/env python3
"""
Citavex — Local + Cloud-Sync Mendeley-Style Reference Manager
Zero-framework Python 3.12 backend (stdlib + optional PyMuPDF/pypdf/requests).
Stores SQLite DB safely in D:/Antigravity/data/ and PDFs/Notes/Reviews/Exports
in a configurable library root (Local folder or Google Drive / OneDrive sync folder).
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

# Optional PDF libraries installed in D:\Antigravity\.venv
try:
    import pymupdf as fitz  # PyMuPDF (modern import, no FutureWarning)
except ImportError:
    try:
        import fitz  # type: ignore
    except ImportError:
        fitz = None

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

# Local AI Copilot & On-Demand Domain Alerts modules
APP_DIR_IMPORT = str(Path(__file__).resolve().parent)
if APP_DIR_IMPORT not in sys.path:
    sys.path.insert(0, APP_DIR_IMPORT)
import agent as ai_agent  # noqa: E402
import alerts as domain_alerts  # noqa: E402

APP_DIR = Path(__file__).resolve().parent
BASE_DIR = APP_DIR.parent
STATIC_DIR = APP_DIR / "static"
DATA_DIR = BASE_DIR / "data"
CONFIG_PATH = DATA_DIR / "config.json"
DB_PATH = DATA_DIR / "library.sqlite"
SKILLS_DIR = BASE_DIR / ".agents" / "skills"

DEFAULT_LIBRARY_ROOT = BASE_DIR / "library"
SUBDIRS = ("inbox", "pdfs", "notes", "reviews", "exports")

USER_AGENT = "Citavex/1.0 (Academic Reference Manager; mailto:local@citavex.invalid)"
DB_LOCK = threading.RLock()


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def ensure_dirs(lib_root: Path) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    lib_root.mkdir(parents=True, exist_ok=True)
    for sd in SUBDIRS:
        (lib_root / sd).mkdir(parents=True, exist_ok=True)


def load_config() -> dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    defaults = {
        "library_root": str(DEFAULT_LIBRARY_ROOT),
        "storage_mode": "local",  # "local" or "drive"
        "offline_mode": True,     # Strictly zero internet unless user triggers an action!
        "auto_watch_inbox": True,
        "auto_fetch_metadata": False,  # Disabled by default for offline-first independence
        "default_citation_style": "apa",
        "agent_model": "auto",    # "auto", "citavex-offline-smart", or an installed Ollama model
        "ollama_url": "http://127.0.0.1:11434",
        "desktop_notifications": True,
        "port": 8765,
    }
    if CONFIG_PATH.exists():
        try:
            saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            defaults.update(saved)
        except Exception:
            pass
    lib_root = Path(defaults["library_root"])
    ensure_dirs(lib_root)
    return defaults


def save_config(cfg: dict[str, Any]) -> dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ensure_dirs(Path(cfg["library_root"]))
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return cfg


def get_lib_root() -> Path:
    return Path(load_config()["library_root"])


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db() -> None:
    with DB_LOCK, get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS papers (
                id TEXT PRIMARY KEY,
                cite_key TEXT DEFAULT '',
                title TEXT NOT NULL,
                authors TEXT DEFAULT '[]',
                year TEXT DEFAULT '',
                venue TEXT DEFAULT '',
                volume TEXT DEFAULT '',
                issue TEXT DEFAULT '',
                pages TEXT DEFAULT '',
                publisher TEXT DEFAULT '',
                doc_type TEXT DEFAULT 'journal-article',
                doi TEXT DEFAULT '',
                arxiv_id TEXT DEFAULT '',
                url TEXT DEFAULT '',
                abstract TEXT DEFAULT '',
                keywords TEXT DEFAULT '[]',
                tags TEXT DEFAULT '[]',
                status TEXT DEFAULT 'unread',
                starred INTEGER DEFAULT 0,
                rating INTEGER DEFAULT 0,
                pdf_filename TEXT DEFAULT '',
                pdf_sha256 TEXT DEFAULT '',
                page_count INTEGER DEFAULT 0,
                extraction_json TEXT DEFAULT '{}',
                notes_md TEXT DEFAULT '',
                date_added TEXT NOT NULL,
                date_updated TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS collections (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                description TEXT DEFAULT '',
                color TEXT DEFAULT '#1f4e79',
                date_created TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS paper_collections (
                paper_id TEXT NOT NULL,
                collection_id TEXT NOT NULL,
                PRIMARY KEY (paper_id, collection_id),
                FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE,
                FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS annotations (
                id TEXT PRIMARY KEY,
                paper_id TEXT NOT NULL,
                page_num INTEGER DEFAULT 1,
                kind TEXT DEFAULT 'highlight',
                color TEXT DEFAULT '#ffe066',
                quote TEXT DEFAULT '',
                note TEXT DEFAULT '',
                date_created TEXT NOT NULL,
                FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS agent_conversations (
                id TEXT PRIMARY KEY,
                command TEXT NOT NULL,
                response TEXT NOT NULL,
                engine TEXT DEFAULT 'citavex-offline-smart',
                actions_json TEXT DEFAULT '[]',
                date_created TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS agent_feedback (
                id TEXT PRIMARY KEY,
                conversation_id TEXT DEFAULT '',
                command TEXT DEFAULT '',
                response TEXT DEFAULT '',
                rating INTEGER DEFAULT 0,
                correction TEXT DEFAULT '',
                domain_hint TEXT DEFAULT '',
                date_created TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS agent_memory (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                key TEXT NOT NULL,
                value TEXT DEFAULT '',
                weight REAL DEFAULT 1.0,
                date_updated TEXT NOT NULL,
                UNIQUE(kind, key)
            );

            CREATE TABLE IF NOT EXISTS domain_alerts (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                keywords TEXT NOT NULL,
                exclude_keywords TEXT DEFAULT '',
                venue_filter TEXT DEFAULT '',
                sources TEXT DEFAULT 'arxiv,openalex',
                rss_url TEXT DEFAULT '',
                enabled INTEGER DEFAULT 1,
                last_checked TEXT DEFAULT '',
                date_created TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS alert_notifications (
                id TEXT PRIMARY KEY,
                alert_id TEXT,
                title TEXT NOT NULL,
                authors TEXT DEFAULT '[]',
                year TEXT DEFAULT '',
                published_date TEXT DEFAULT '',
                venue TEXT DEFAULT '',
                doi TEXT DEFAULT '',
                arxiv_id TEXT DEFAULT '',
                url TEXT DEFAULT '',
                abstract TEXT DEFAULT '',
                source TEXT DEFAULT '',
                status TEXT DEFAULT 'unread',
                date_found TEXT NOT NULL,
                FOREIGN KEY (alert_id) REFERENCES domain_alerts(id) ON DELETE SET NULL
            );

            CREATE INDEX IF NOT EXISTS idx_papers_doi ON papers(doi);
            CREATE INDEX IF NOT EXISTS idx_papers_sha ON papers(pdf_sha256);
            CREATE INDEX IF NOT EXISTS idx_annotations_paper ON annotations(paper_id);
            CREATE INDEX IF NOT EXISTS idx_notif_status ON alert_notifications(status);
            """
        )
        # Seed a default collection if empty
        cur = conn.execute("SELECT COUNT(*) FROM collections").fetchone()
        if cur[0] == 0:
            conn.execute(
                "INSERT INTO collections (id, name, description, color, date_created) VALUES (?, ?, ?, ?, ?)",
                (str(uuid.uuid4())[:8], "Core Literature", "Primary papers for literature review", "#1f4e79", now_iso()),
            )
            conn.execute(
                "INSERT INTO collections (id, name, description, color, date_created) VALUES (?, ?, ?, ?, ?)",
                (str(uuid.uuid4())[:8], "To Read", "Inbox papers queued for deep reading", "#b91c1c", now_iso()),
            )
        conn.commit()


def safe_slug(text: str, max_len: int = 50) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", (text or "paper").strip()).strip("_")
    return (s[:max_len] or "paper").lower()


def parse_json_list(val: Any) -> list[str]:
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    if isinstance(val, str):
        v = val.strip()
        if not v:
            return []
        try:
            parsed = json.loads(v)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except Exception:
            pass
        return [x.strip() for x in re.split(r"[,;\n]+", v) if x.strip()]
    return []


def generate_cite_key(authors: list[str], year: str, title: str) -> str:
    first_author = "anon"
    if authors:
        parts = authors[0].replace(",", " ").split()
        # Pick last word unless comma-separated "Last, First"
        if "," in authors[0]:
            first_author = authors[0].split(",")[0]
        elif parts:
            first_author = parts[-1]
    yr = re.sub(r"\D", "", year or "")[:4] or "nd"
    stop = {"the", "a", "an", "on", "of", "in", "for", "and", "to", "with", "using", "via", "from"}
    words = [w for w in re.findall(r"[a-zA-Z]+", title or "") if w.lower() not in stop]
    kw = words[0].lower() if words else "paper"
    return f"{re.sub(r'[^a-zA-Z]', '', first_author).lower() or 'ref'}{yr}{kw}"


def serialize_paper(row: sqlite3.Row, conn: sqlite3.Connection) -> dict[str, Any]:
    d = dict(row)
    d["authors"] = parse_json_list(d.get("authors"))
    d["keywords"] = parse_json_list(d.get("keywords"))
    d["tags"] = parse_json_list(d.get("tags"))
    d["starred"] = bool(d.get("starred"))
    try:
        d["extraction"] = json.loads(d.pop("extraction_json") or "{}")
    except Exception:
        d.pop("extraction_json", None)
        d["extraction"] = {}
    cols = conn.execute(
        """
        SELECT c.id, c.name, c.color
        FROM collections c
        JOIN paper_collections pc ON pc.collection_id = c.id
        WHERE pc.paper_id = ?
        ORDER BY c.name
        """,
        (d["id"],),
    ).fetchall()
    d["collections"] = [dict(c) for c in cols]
    ann_cnt = conn.execute("SELECT COUNT(*) FROM annotations WHERE paper_id = ?", (d["id"],)).fetchone()[0]
    d["annotation_count"] = ann_cnt
    lib_root = get_lib_root()
    d["pdf_exists"] = bool(d["pdf_filename"] and (lib_root / "pdfs" / d["pdf_filename"]).exists())
    return d


def sync_library_index() -> None:
    """Write a portable JSON catalog into library_root so Drive sync carries metadata safely."""
    try:
        lib_root = get_lib_root()
        ensure_dirs(lib_root)
        with DB_LOCK, get_conn() as conn:
            rows = conn.execute("SELECT * FROM papers ORDER BY date_added DESC").fetchall()
            papers = [serialize_paper(r, conn) for r in rows]
            cols = [dict(r) for r in conn.execute("SELECT * FROM collections ORDER BY name").fetchall()]
        payload = {
            "app": "Citavex",
            "updated_at": now_iso(),
            "paper_count": len(papers),
            "collections": cols,
            "papers": papers,
        }
        (lib_root / "library_index.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        print(f"[warn] sync_library_index failed: {e}", file=sys.stderr)


def sync_paper_markdown_note(paper_id: str) -> None:
    """Write a clean Markdown reading note + annotations file inside library/notes/."""
    try:
        with DB_LOCK, get_conn() as conn:
            row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
            if not row:
                return
            p = serialize_paper(row, conn)
            anns = [
                dict(a)
                for a in conn.execute(
                    "SELECT * FROM annotations WHERE paper_id = ? ORDER BY page_num, date_created", (paper_id,)
                ).fetchall()
            ]
        lib_root = get_lib_root()
        ensure_dirs(lib_root)
        key = p.get("cite_key") or p["id"]
        note_path = lib_root / "notes" / f"{safe_slug(key, 40)}_{p['id']}.md"
        ext = p.get("extraction") or {}
        safe_title = p["title"].replace('"', "'")
        lines = [
            "---",
            f"id: {p['id']}",
            f"cite_key: {p['cite_key']}",
            f'title: "{safe_title}"',
            f"authors: {json.dumps(p['authors'], ensure_ascii=False)}",
            f"year: \"{p['year']}\"",
            f"venue: \"{p['venue']}\"",
            f"doi: \"{p['doi']}\"",
            f"status: {p['status']}",
            f"tags: {json.dumps(p['tags'], ensure_ascii=False)}",
            f"pdf: \"{p['pdf_filename']}\"",
            f"updated_at: {p['date_updated']}",
            "---",
            "",
            f"# {p['title']}",
            "",
            f"**Authors:** {', '.join(p['authors']) or 'Unknown'}  ",
            f"**Year / Venue:** {p['year'] or 'n.d.'} — {p['venue'] or 'Unspecified'}  ",
            f"**DOI:** {p['doi'] or 'N/A'}  ",
            "",
        ]
        if p.get("abstract"):
            lines += ["## Abstract", "", p["abstract"], ""]
        if any(ext.values()):
            lines += ["## Structured Data Extraction", ""]
            labels = [
                ("research_question", "Research Question / Objective"),
                ("methodology", "Methodology / Design"),
                ("dataset_sample", "Dataset / Sample"),
                ("key_findings", "Key Findings"),
                ("metrics_results", "Metrics / Quantitative Results"),
                ("limitations", "Limitations / Gaps"),
                ("relevance", "Relevance to My Review"),
            ]
            for k, lbl in labels:
                if ext.get(k):
                    lines += [f"- **{lbl}:** {ext[k]}"]
            lines.append("")
        if p.get("notes_md"):
            lines += ["## Reading Notes", "", p["notes_md"], ""]
        if anns:
            lines += ["## Highlights & Annotations", ""]
            for a in anns:
                tag = f"p.{a['page_num']}" if a.get("page_num") else "note"
                lines += [f"### [{tag}] ({a.get('kind', 'highlight')})"]
                if a.get("quote"):
                    lines += [f"> {a['quote']}", ""]
                if a.get("note"):
                    lines += [a["note"], ""]
        note_path.write_text("\n".join(lines), encoding="utf-8")
    except Exception as e:
        print(f"[warn] sync_paper_markdown_note failed: {e}", file=sys.stderr)


# ---------------------------------------------------------------------------
# PDF extraction & Metadata Lookup
# ---------------------------------------------------------------------------

DOI_REGEX = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Z0-9]+)\b", re.IGNORECASE)
ARXIV_REGEX = re.compile(r"\barXiv:\s*(\d{4}\.\d{4,5}(?:v\d+)?)\b", re.IGNORECASE)


def extract_pdf_info(pdf_path: Path, max_pages: int = 3) -> dict[str, Any]:
    info: dict[str, Any] = {
        "title": "",
        "authors": [],
        "year": "",
        "doi": "",
        "arxiv_id": "",
        "page_count": 0,
        "text_preview": "",
        "abstract": "",
    }
    text_chunks: list[str] = []

    if fitz is not None:
        try:
            with fitz.open(str(pdf_path)) as doc:
                info["page_count"] = len(doc)
                meta = doc.metadata or {}
                if meta.get("title"):
                    info["title"] = meta["title"].strip()
                if meta.get("author"):
                    info["authors"] = [
                        a.strip() for a in re.split(r"[;,]| and ", meta["author"]) if a.strip()
                    ]
                cd = meta.get("creationDate") or meta.get("modDate") or ""
                ym = re.search(r"(19|20)\d{2}", cd)
                if ym:
                    info["year"] = ym.group(0)
                for i in range(min(max_pages, len(doc))):
                    text_chunks.append(doc[i].get_text("text"))
        except Exception as e:
            print(f"[warn] PyMuPDF failed on {pdf_path.name}: {e}", file=sys.stderr)
    elif PdfReader is not None:
        try:
            reader = PdfReader(str(pdf_path))
            info["page_count"] = len(reader.pages)
            meta = reader.metadata or {}
            if getattr(meta, "title", None):
                info["title"] = str(meta.title).strip()
            if getattr(meta, "author", None):
                info["authors"] = [
                    a.strip() for a in re.split(r"[;,]| and ", str(meta.author)) if a.strip()
                ]
            for i in range(min(max_pages, len(reader.pages))):
                text_chunks.append(reader.pages[i].extract_text() or "")
        except Exception as e:
            print(f"[warn] pypdf failed on {pdf_path.name}: {e}", file=sys.stderr)

    full_preview = "\n".join(text_chunks)
    info["text_preview"] = full_preview[:6000]

    doi_match = DOI_REGEX.search(full_preview)
    if doi_match:
        info["doi"] = doi_match.group(1).rstrip(".,;)]}")

    arxiv_match = ARXIV_REGEX.search(full_preview)
    if arxiv_match:
        info["arxiv_id"] = arxiv_match.group(1)

    if not info["title"] or len(info["title"]) < 4 or info["title"].lower().startswith("untitled"):
        # Guess title from first non-trivial lines
        lines = [ln.strip() for ln in full_preview.splitlines() if len(ln.strip()) > 10]
        if lines:
            info["title"] = lines[0][:180]
        else:
            info["title"] = pdf_path.stem.replace("_", " ").replace("-", " ")

    abs_match = re.search(
        r"\bAbstract\b[:.\s]*\n?(.*?)(?:\n\s*(?:Keywords|Index Terms|1\.?\s+Introduction|Introduction)\b|\n\n)",
        full_preview,
        re.IGNORECASE | re.DOTALL,
    )
    if abs_match:
        info["abstract"] = re.sub(r"\s+", " ", abs_match.group(1)).strip()[:2000]

    if not info["year"]:
        ym = re.search(r"\b(19[89]\d|20[0-3]\d)\b", full_preview[:2500])
        if ym:
            info["year"] = ym.group(1)

    return info


def extract_pdf_full_text(pdf_path: Path, page_start: int = 1, page_end: int = 50) -> dict[str, Any]:
    pages: list[dict[str, Any]] = []
    total = 0
    if fitz is not None:
        with fitz.open(str(pdf_path)) as doc:
            total = len(doc)
            s = max(0, page_start - 1)
            e = min(total, page_end)
            for i in range(s, e):
                pages.append({"page": i + 1, "text": doc[i].get_text("text")})
    elif PdfReader is not None:
        reader = PdfReader(str(pdf_path))
        total = len(reader.pages)
        s = max(0, page_start - 1)
        e = min(total, page_end)
        for i in range(s, e):
            pages.append({"page": i + 1, "text": reader.pages[i].extract_text() or ""})
    else:
        return {"error": "No PDF parser available (install pymupdf or pypdf)", "total_pages": 0, "pages": []}
    return {"total_pages": total, "pages": pages}


def http_get_json(url: str, timeout: int = 12) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def http_get_text(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def lookup_doi_crossref(doi: str) -> dict[str, Any] | None:
    clean_doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", doi.strip(), flags=re.IGNORECASE)
    if not clean_doi:
        return None
    url = f"https://api.crossref.org/works/{urllib.parse.quote(clean_doi, safe='')}"
    data = http_get_json(url)
    msg = data.get("message", {})
    if not msg:
        return None
    authors = []
    for a in msg.get("author", []):
        fam = a.get("family", "")
        giv = a.get("given", "")
        if fam and giv:
            authors.append(f"{fam}, {giv}")
        elif fam or giv:
            authors.append(fam or giv)
    yr = ""
    for k in ("published-print", "published-online", "issued", "created"):
        dp = (msg.get(k) or {}).get("date-parts")
        if dp and dp[0]:
            yr = str(dp[0][0])
            break
    abstract = re.sub(r"<[^>]+>", "", msg.get("abstract") or "").strip()
    return {
        "title": (msg.get("title") or [""])[0],
        "authors": authors,
        "year": yr,
        "venue": (msg.get("container-title") or [""])[0],
        "volume": str(msg.get("volume") or ""),
        "issue": str(msg.get("issue") or ""),
        "pages": str(msg.get("page") or ""),
        "publisher": str(msg.get("publisher") or ""),
        "doc_type": msg.get("type") or "journal-article",
        "doi": msg.get("DOI") or clean_doi,
        "url": msg.get("URL") or f"https://doi.org/{clean_doi}",
        "abstract": abstract,
        "source": "crossref",
    }


def lookup_arxiv(arxiv_id: str) -> dict[str, Any] | None:
    aid = re.sub(r"^arXiv:\s*", "", arxiv_id.strip(), flags=re.IGNORECASE)
    if not aid:
        return None
    xml_text = http_get_text(f"https://export.arxiv.org/api/query?id_list={urllib.parse.quote(aid)}")
    root = ET.fromstring(xml_text)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    entry = root.find("a:entry", ns)
    if entry is None:
        return None
    title_el = entry.find("a:title", ns)
    sum_el = entry.find("a:summary", ns)
    pub_el = entry.find("a:published", ns)
    authors = [
        el.findtext("a:name", default="", namespaces=ns).strip()
        for el in entry.findall("a:author", ns)
    ]
    title = re.sub(r"\s+", " ", (title_el.text if title_el is not None else "")).strip()
    if not title:
        return None
    yr = (pub_el.text[:4] if pub_el is not None and pub_el.text else "")
    return {
        "title": title,
        "authors": [a for a in authors if a],
        "year": yr,
        "venue": "arXiv preprint",
        "arxiv_id": aid,
        "doc_type": "preprint",
        "url": f"https://arxiv.org/abs/{aid}",
        "abstract": re.sub(r"\s+", " ", (sum_el.text if sum_el is not None else "")).strip(),
        "source": "arxiv",
    }


def lookup_title_openalex(query: str) -> dict[str, Any] | None:
    if not query.strip():
        return None
    url = f"https://api.openalex.org/works?search={urllib.parse.quote(query.strip())}&per-page=1"
    data = http_get_json(url)
    results = data.get("results") or []
    if not results:
        return None
    w = results[0]
    authors = []
    for auth in w.get("authorships", []):
        name = (auth.get("author") or {}).get("display_name")
        if name:
            authors.append(name)
    # Reconstruct abstract from inverted index if present
    abstract = ""
    inv = w.get("abstract_inverted_index")
    if isinstance(inv, dict):
        pos_map: dict[int, str] = {}
        for word, positions in inv.items():
            for pos in positions:
                pos_map[pos] = word
        abstract = " ".join(pos_map[k] for k in sorted(pos_map.keys()))
    ploc = w.get("primary_location") or {}
    src = ploc.get("source") or {}
    bib = w.get("biblio") or {}
    doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", w.get("doi") or "", flags=re.IGNORECASE)
    pages = ""
    if bib.get("first_page"):
        pages = str(bib["first_page"])
        if bib.get("last_page") and bib["last_page"] != bib["first_page"]:
            pages += f"-{bib['last_page']}"
    return {
        "title": w.get("title") or "",
        "authors": authors,
        "year": str(w.get("publication_year") or ""),
        "venue": src.get("display_name") or "",
        "volume": str(bib.get("volume") or ""),
        "issue": str(bib.get("issue") or ""),
        "pages": pages,
        "doi": doi,
        "url": w.get("doi") or ploc.get("landing_page_url") or "",
        "abstract": abstract[:2500],
        "source": "openalex",
    }


def lookup_metadata(doi: str = "", arxiv_id: str = "", title: str = "") -> dict[str, Any] | None:
    errors = []
    if doi:
        try:
            res = lookup_doi_crossref(doi)
            if res:
                return res
        except Exception as e:
            errors.append(f"crossref: {e}")
    if arxiv_id:
        try:
            res = lookup_arxiv(arxiv_id)
            if res:
                return res
        except Exception as e:
            errors.append(f"arxiv: {e}")
    if title:
        try:
            res = lookup_title_openalex(title)
            if res:
                return res
        except Exception as e:
            errors.append(f"openalex: {e}")
    if errors:
        print(f"[warn] metadata lookup errors: {'; '.join(errors)}", file=sys.stderr)
    return None


# ---------------------------------------------------------------------------
# Import PDFs (upload or watched inbox)
# ---------------------------------------------------------------------------

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def import_pdf_file(source_path: Path, move_source: bool = False, auto_fetch: bool = True, collection_ids: list[str] | None = None) -> dict[str, Any]:
    lib_root = get_lib_root()
    ensure_dirs(lib_root)
    digest = sha256_file(source_path)

    with DB_LOCK, get_conn() as conn:
        existing = conn.execute("SELECT * FROM papers WHERE pdf_sha256 = ?", (digest,)).fetchone()
        if existing:
            if move_source and source_path.exists() and source_path.parent == (lib_root / "inbox"):
                dup_dir = lib_root / "inbox" / "duplicates"
                dup_dir.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source_path), str(dup_dir / source_path.name))
            return {"status": "duplicate", "paper": serialize_paper(existing, conn)}

    info = extract_pdf_info(source_path)
    meta: dict[str, Any] = {}
    if auto_fetch and (info.get("doi") or info.get("arxiv_id")):
        fetched = lookup_metadata(doi=info.get("doi", ""), arxiv_id=info.get("arxiv_id", ""))
        if fetched:
            meta = fetched

    title = (meta.get("title") or info.get("title") or source_path.stem).strip()
    authors = meta.get("authors") or info.get("authors") or []
    year = str(meta.get("year") or info.get("year") or "")
    doi = str(meta.get("doi") or info.get("doi") or "")
    arxiv_id = str(meta.get("arxiv_id") or info.get("arxiv_id") or "")
    venue = str(meta.get("venue") or "")
    abstract = str(meta.get("abstract") or info.get("abstract") or "")
    cite_key = generate_cite_key(authors, year, title)

    first_auth_slug = safe_slug(authors[0].split(",")[0] if authors else "anon", 20)
    dest_name = f"{year or 'nd'}_{first_auth_slug}_{safe_slug(title, 40)}_{digest[:6]}.pdf"
    dest_path = lib_root / "pdfs" / dest_name

    if move_source:
        shutil.move(str(source_path), str(dest_path))
    else:
        shutil.copy2(str(source_path), str(dest_path))

    pid = str(uuid.uuid4())[:8]
    ts = now_iso()
    with DB_LOCK, get_conn() as conn:
        conn.execute(
            """
            INSERT INTO papers (
                id, cite_key, title, authors, year, venue, volume, issue, pages,
                publisher, doc_type, doi, arxiv_id, url, abstract, keywords, tags,
                status, starred, rating, pdf_filename, pdf_sha256, page_count,
                extraction_json, notes_md, date_added, date_updated
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pid, cite_key, title, json.dumps(authors, ensure_ascii=False),
                year, venue, meta.get("volume", ""), meta.get("issue", ""),
                meta.get("pages", ""), meta.get("publisher", ""),
                meta.get("doc_type", "journal-article"), doi, arxiv_id,
                meta.get("url", ""), abstract, "[]", "[]",
                "unread", 0, 0, dest_name, digest, int(info.get("page_count") or 0),
                "{}", "", ts, ts,
            ),
        )
        for cid in (collection_ids or []):
            conn.execute(
                "INSERT OR IGNORE INTO paper_collections (paper_id, collection_id) VALUES (?, ?)",
                (pid, cid),
            )
        conn.commit()
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (pid,)).fetchone()
        paper = serialize_paper(row, conn)

    sync_paper_markdown_note(pid)
    sync_library_index()
    return {"status": "imported", "paper": paper}


def scan_inbox() -> dict[str, Any]:
    cfg = load_config()
    lib_root = Path(cfg["library_root"])
    inbox = lib_root / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    pdfs = sorted([p for p in inbox.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"])
    imported = []
    duplicates = []
    errors = []
    allow_fetch = (not cfg.get("offline_mode", True)) and bool(cfg.get("auto_fetch_metadata", False))
    for pdf in pdfs:
        try:
            res = import_pdf_file(pdf, move_source=True, auto_fetch=allow_fetch)
            if res["status"] == "imported":
                imported.append(res["paper"]["title"])
            else:
                duplicates.append(pdf.name)
        except Exception as e:
            errors.append({"file": pdf.name, "error": str(e)})
    return {"scanned": len(pdfs), "imported": imported, "duplicates": duplicates, "errors": errors}


# ---------------------------------------------------------------------------
# Citation Formatting & BibTeX / RIS Import & Export
# ---------------------------------------------------------------------------

def _fmt_author_apa(name: str) -> str:
    if "," in name:
        last, rest = [x.strip() for x in name.split(",", 1)]
    else:
        parts = name.strip().split()
        if len(parts) <= 1:
            return name.strip()
        last, rest = parts[-1], " ".join(parts[:-1])
    initials = " ".join(f"{w[0].upper()}." for w in re.split(r"[\s.-]+", rest) if w)
    return f"{last}, {initials}".strip()


def _fmt_author_ieee(name: str) -> str:
    if "," in name:
        last, rest = [x.strip() for x in name.split(",", 1)]
    else:
        parts = name.strip().split()
        if len(parts) <= 1:
            return name.strip()
        last, rest = parts[-1], " ".join(parts[:-1])
    initials = " ".join(f"{w[0].upper()}." for w in re.split(r"[\s.-]+", rest) if w)
    return f"{initials} {last}".strip()


def format_citation(p: dict[str, Any], style: str = "apa") -> str:
    style = style.lower()
    authors = p.get("authors") or []
    title = (p.get("title") or "Untitled").rstrip(".")
    year = p.get("year") or "n.d."
    venue = p.get("venue") or ""
    vol = p.get("volume") or ""
    iss = p.get("issue") or ""
    pages = p.get("pages") or ""
    doi = p.get("doi") or ""
    doi_url = f"https://doi.org/{doi}" if doi else (p.get("url") or "")

    if style == "ieee":
        if not authors:
            a_str = "Anon."
        elif len(authors) > 6:
            a_str = f"{_fmt_author_ieee(authors[0])} et al."
        else:
            fa = [_fmt_author_ieee(a) for a in authors]
            a_str = ", ".join(fa[:-1]) + (", and " if len(fa) > 2 else " and ") + fa[-1] if len(fa) > 1 else fa[0]
        parts = [f'{a_str}, "{title},"']
        if venue:
            parts.append(f"{venue},")
        if vol:
            parts.append(f"vol. {vol},")
        if iss:
            parts.append(f"no. {iss},")
        if pages:
            parts.append(f"pp. {pages},")
        parts.append(f"{year}.")
        if doi:
            parts.append(f"doi: {doi}.")
        return " ".join(parts)

    if style == "mla":
        if not authors:
            a_str = ""
        elif len(authors) == 1:
            a_str = f"{authors[0]}."
        elif len(authors) == 2:
            a_str = f"{authors[0]}, and {authors[1]}."
        else:
            a_str = f"{authors[0]}, et al."
        bits = [b for b in [a_str, f'"{title}."'] if b]
        if venue:
            bits.append(venue + ("," if (vol or iss or year or pages) else "."))
        if vol:
            bits.append(f"vol. {vol},")
        if iss:
            bits.append(f"no. {iss},")
        if year:
            bits.append(f"{year},")
        if pages:
            bits.append(f"pp. {pages}.")
        if doi_url:
            bits.append(f"{doi_url}.")
        return " ".join(bits)

    if style in ("chicago", "harvard"):
        fa = authors
        if not fa:
            a_str = "Anonymous."
        elif len(fa) == 1:
            a_str = f"{fa[0]}."
        elif len(fa) <= 3:
            a_str = ", ".join(fa[:-1]) + f", and {fa[-1]}."
        else:
            a_str = f"{fa[0]}, et al."
        if style == "harvard":
            a_str = a_str.rstrip(".")
            v_part = f"{venue}, {vol}({iss}), pp.{pages}." if (venue and vol and iss and pages) else (f"{venue}." if venue else "")
            tail = f" doi:{doi}." if doi else ""
            return f"{a_str} ({year}) '{title}', {v_part}{tail}".strip()
        v_part = f"{venue} {vol}" + (f", no. {iss}" if iss else "") + (f" ({year})" if year else "") + (f": {pages}." if pages else ".")
        return f"{a_str} {year}. \"{title}.\" {v_part} {doi_url}".strip()

    # Default: APA 7
    if not authors:
        a_str = "Anonymous."
    else:
        fa = [_fmt_author_apa(a) for a in authors]
        if len(fa) == 1:
            a_str = fa[0]
        elif len(fa) <= 20:
            a_str = ", ".join(fa[:-1]) + f", & {fa[-1]}"
        else:
            a_str = ", ".join(fa[:19]) + f", . . . {fa[-1]}"
    res = f"{a_str} ({year}). {title}."
    if venue:
        res += f" {venue}"
        if vol:
            res += f", {vol}"
            if iss:
                res += f"({iss})"
        if pages:
            res += f", {pages}"
        res += "."
    if doi_url:
        res += f" {doi_url}"
    return res


def to_bibtex_entry(p: dict[str, Any]) -> str:
    dtype = (p.get("doc_type") or "article").lower()
    if "proc" in dtype or "conf" in dtype:
        entry_type = "inproceedings"
        venue_field = "booktitle"
    elif "book" in dtype:
        entry_type = "book"
        venue_field = "publisher"
    elif "preprint" in dtype or p.get("arxiv_id"):
        entry_type = "misc"
        venue_field = "howpublished"
    else:
        entry_type = "article"
        venue_field = "journal"
    key = p.get("cite_key") or generate_cite_key(p.get("authors") or [], p.get("year") or "", p.get("title") or "")
    fields = [("title", p.get("title") or "")]
    if p.get("authors"):
        fields.append(("author", " and ".join(p["authors"])))
    if p.get("year"):
        fields.append(("year", p["year"]))
    if p.get("venue"):
        fields.append((venue_field, p["venue"]))
    if p.get("volume"):
        fields.append(("volume", p["volume"]))
    if p.get("issue"):
        fields.append(("number", p["issue"]))
    if p.get("pages"):
        fields.append(("pages", p["pages"]))
    if p.get("publisher") and venue_field != "publisher":
        fields.append(("publisher", p["publisher"]))
    if p.get("doi"):
        fields.append(("doi", p["doi"]))
    if p.get("arxiv_id"):
        fields.append(("eprint", p["arxiv_id"]))
        fields.append(("archivePrefix", "arXiv"))
    if p.get("url"):
        fields.append(("url", p["url"]))
    if p.get("abstract"):
        fields.append(("abstract", p["abstract"].replace("{", "(").replace("}", ")")))
    if p.get("tags"):
        fields.append(("keywords", ", ".join(p["tags"])))
    body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields if v)
    return f"@{entry_type}{{{key},\n{body}\n}}"


def to_ris_entry(p: dict[str, Any]) -> str:
    dtype = (p.get("doc_type") or "article").lower()
    ty = "CONF" if ("conf" in dtype or "proc" in dtype) else ("BOOK" if "book" in dtype else "JOUR")
    lines = [f"TY  - {ty}", f"TI  - {p.get('title', '')}"]
    for a in p.get("authors") or []:
        lines.append(f"AU  - {a}")
    if p.get("year"):
        lines.append(f"PY  - {p['year']}")
    if p.get("venue"):
        lines.append(f"JO  - {p['venue']}")
    if p.get("volume"):
        lines.append(f"VL  - {p['volume']}")
    if p.get("issue"):
        lines.append(f"IS  - {p['issue']}")
    if p.get("pages"):
        parts = re.split(r"[-–]+", p["pages"], maxsplit=1)
        lines.append(f"SP  - {parts[0].strip()}")
        if len(parts) > 1:
            lines.append(f"EP  - {parts[1].strip()}")
    if p.get("doi"):
        lines.append(f"DO  - {p['doi']}")
    if p.get("url"):
        lines.append(f"UR  - {p['url']}")
    if p.get("abstract"):
        lines.append(f"AB  - {p['abstract']}")
    for t in p.get("tags") or []:
        lines.append(f"KW  - {t}")
    lines.append("ER  - ")
    return "\n".join(lines)


def parse_bibtex(text: str) -> list[dict[str, Any]]:
    entries = []
    for m in re.finditer(r"@(\w+)\s*\{\s*([^,]+)\s*,(.*?)\n\}", text, re.DOTALL):
        etype, key, body = m.group(1).lower(), m.group(2).strip(), m.group(3)
        if etype in ("comment", "string", "preamble"):
            continue
        fields: dict[str, str] = {}
        for fm in re.finditer(r"(\w+)\s*=\s*(?:\{((?:[^{}]|\{[^{}]*\})*)\}|\"([^\"]*)\"|(\w+))", body, re.DOTALL):
            k = fm.group(1).lower()
            v = fm.group(2) if fm.group(2) is not None else (fm.group(3) if fm.group(3) is not None else (fm.group(4) or ""))
            fields[k] = re.sub(r"\s+", " ", v).strip()
        authors = [a.strip() for a in re.split(r"\s+and\s+", fields.get("author", "")) if a.strip()]
        entries.append({
            "cite_key": key,
            "title": fields.get("title", "").strip("{}"),
            "authors": authors,
            "year": fields.get("year", ""),
            "venue": fields.get("journal") or fields.get("booktitle") or fields.get("howpublished") or "",
            "volume": fields.get("volume", ""),
            "issue": fields.get("number", ""),
            "pages": fields.get("pages", "").replace("--", "-"),
            "publisher": fields.get("publisher", ""),
            "doi": fields.get("doi", ""),
            "arxiv_id": fields.get("eprint", "") if "arxiv" in fields.get("archiveprefix", "").lower() else "",
            "url": fields.get("url", ""),
            "abstract": fields.get("abstract", ""),
            "tags": [t.strip() for t in re.split(r"[,;]+", fields.get("keywords", "")) if t.strip()],
            "doc_type": "conference-paper" if etype == "inproceedings" else ("book" if etype == "book" else "journal-article"),
        })
    return entries


def parse_ris(text: str) -> list[dict[str, Any]]:
    entries = []
    blocks = re.split(r"\nER\s*-\s*", text)
    for blk in blocks:
        if "TI  -" not in blk and "T1  -" not in blk:
            continue
        item: dict[str, Any] = {"authors": [], "tags": [], "pages": ""}
        sp, ep = "", ""
        for line in blk.splitlines():
            m = re.match(r"^([A-Z0-9]{2})\s{2}-\s*(.*)$", line.strip())
            if not m:
                continue
            tag, val = m.group(1), m.group(2).strip()
            if tag in ("TI", "T1"):
                item["title"] = val
            elif tag in ("AU", "A1"):
                item["authors"].append(val)
            elif tag in ("PY", "Y1"):
                item["year"] = re.search(r"\d{4}", val).group(0) if re.search(r"\d{4}", val) else val
            elif tag in ("JO", "T2", "JF", "BT"):
                item["venue"] = val
            elif tag == "VL":
                item["volume"] = val
            elif tag == "IS":
                item["issue"] = val
            elif tag == "SP":
                sp = val
            elif tag == "EP":
                ep = val
            elif tag == "DO":
                item["doi"] = val
            elif tag == "UR":
                item["url"] = val
            elif tag == "AB":
                item["abstract"] = val
            elif tag == "KW":
                item["tags"].append(val)
            elif tag == "PB":
                item["publisher"] = val
        if sp:
            item["pages"] = f"{sp}-{ep}" if ep else sp
        if item.get("title"):
            entries.append(item)
    return entries


# ---------------------------------------------------------------------------
# Detect Cloud Drive folders (Google Drive, OneDrive, Dropbox)
# ---------------------------------------------------------------------------

def detect_drive_folders() -> list[dict[str, str]]:
    found = []
    home = Path.home()
    candidates = [
        ("Google Drive", home / "Google Drive"),
        ("OneDrive", home / "OneDrive"),
        ("Dropbox", home / "Dropbox"),
    ]
    for letter in "DEFGHIJKLMNOPQRSTUVWXYZ":
        root = Path(f"{letter}:\\")
        if root.exists():
            for sub in ("My Drive", "Google Drive", "OneDrive", "Dropbox"):
                p = root / sub
                if p.exists():
                    candidates.append((f"{sub} ({letter}:)", p))
    seen = set()
    for label, path in candidates:
        sp = str(path)
        if sp in seen:
            continue
        if path.exists():
            seen.add(sp)
            found.append({
                "label": label,
                "path": str(path / "Citavex_Library"),
                "root": sp,
            })
    return found


def list_installed_skills() -> list[dict[str, Any]]:
    skills = []
    if not SKILLS_DIR.exists():
        return skills
    for child in sorted(SKILLS_DIR.iterdir()):
        sm = child / "SKILL.md"
        if not child.is_dir() or not sm.exists():
            continue
        raw = sm.read_text(encoding="utf-8", errors="replace")
        name = child.name
        desc = ""
        source = "custom"
        fm = re.match(r"^---\s*\n(.*?)\n---", raw, re.DOTALL)
        if fm:
            block = fm.group(1)
            nm = re.search(r"^name:\s*(.+)$", block, re.MULTILINE)
            if nm:
                name = nm.group(1).strip().strip("\"'")
            dm = re.search(r"^description:\s*(.+?)(?:\n[a-zA-Z0-9_-]+:|\Z)", block, re.MULTILINE | re.DOTALL)
            if dm:
                desc = re.sub(r"\s+", " ", dm.group(1).lstrip(">-").strip()).strip("\"'")
            sm_m = re.search(r"^source:\s*(.+)$", block, re.MULTILINE)
            if sm_m:
                source = sm_m.group(1).strip().strip("\"'")
        skills.append({
            "folder": child.name,
            "name": name,
            "description": desc[:320],
            "path": str(sm),
            "source": source,
            "has_scripts": (child / "scripts").exists(),
        })
    return skills


# ---------------------------------------------------------------------------
# HTTP Server Handler
# ---------------------------------------------------------------------------

class CitavexHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def log_message(self, format: str, *args) -> None:
        # Keep console quiet except errors
        if args and str(args[1]).startswith(("4", "5")):
            super().log_message(format, *args)

    def _send_json(self, data: Any, status: int = 200) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_text(self, text: str, content_type: str, filename: str | None = None) -> None:
        raw = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        body = self.rfile.read(length)
        return json.loads(body.decode("utf-8"))

    def _filter_papers(self, qs: dict[str, list[str]]) -> list[dict[str, Any]]:
        collection_id = (qs.get("collection") or [""])[0]
        tag = (qs.get("tag") or [""])[0]
        status = (qs.get("status") or [""])[0]
        starred = (qs.get("starred") or [""])[0]
        q = (qs.get("q") or [""])[0].strip().lower()
        sort = (qs.get("sort") or ["date_added"])[0]
        direction = "ASC" if (qs.get("dir") or ["desc"])[0].lower() == "asc" else "DESC"
        allowed_sort = {"date_added", "year", "title", "venue", "rating", "status"}
        sort_col = sort if sort in allowed_sort else "date_added"

        sql = "SELECT DISTINCT p.* FROM papers p"
        params: list[Any] = []
        where: list[str] = []
        if collection_id:
            sql += " JOIN paper_collections pc ON pc.paper_id = p.id"
            where.append("pc.collection_id = ?")
            params.append(collection_id)
        if status and status != "all":
            where.append("p.status = ?")
            params.append(status)
        if starred == "1":
            where.append("p.starred = 1")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += f" ORDER BY p.{sort_col} {direction}, p.date_added DESC"

        with DB_LOCK, get_conn() as conn:
            rows = conn.execute(sql, params).fetchall()
            papers = [serialize_paper(r, conn) for r in rows]

        if tag:
            tl = tag.lower()
            papers = [p for p in papers if any(t.lower() == tl for t in p["tags"])]
        if q:
            def matches(p: dict[str, Any]) -> bool:
                hay = " ".join([
                    p.get("title", ""),
                    " ".join(p.get("authors", [])),
                    p.get("venue", ""),
                    p.get("year", ""),
                    p.get("doi", ""),
                    p.get("abstract", ""),
                    " ".join(p.get("tags", [])),
                    p.get("notes_md", ""),
                    json.dumps(p.get("extraction", {})),
                ]).lower()
                return q in hay
            papers = [p for p in papers if matches(p)]
        return papers

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        try:
            if path == "/api/config":
                cfg = load_config()
                cfg["pdf_engine"] = "pymupdf" if fitz else ("pypdf" if PdfReader else "none")
                return self._send_json(cfg)

            if path == "/api/detect-drive-folders":
                return self._send_json({"folders": detect_drive_folders()})

            if path == "/api/stats":
                lib_root = get_lib_root()
                inbox_cnt = len([p for p in (lib_root / "inbox").glob("*.pdf")]) if (lib_root / "inbox").exists() else 0
                with DB_LOCK, get_conn() as conn:
                    total = conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
                    unread = conn.execute("SELECT COUNT(*) FROM papers WHERE status='unread'").fetchone()[0]
                    reading = conn.execute("SELECT COUNT(*) FROM papers WHERE status='reading'").fetchone()[0]
                    read_cnt = conn.execute("SELECT COUNT(*) FROM papers WHERE status='read'").fetchone()[0]
                    starred = conn.execute("SELECT COUNT(*) FROM papers WHERE starred=1").fetchone()[0]
                    anns = conn.execute("SELECT COUNT(*) FROM annotations").fetchone()[0]
                    unread_notifs = conn.execute("SELECT COUNT(*) FROM alert_notifications WHERE status='unread'").fetchone()[0]
                    all_tags_rows = conn.execute("SELECT tags FROM papers").fetchall()
                tag_counts: dict[str, int] = {}
                for r in all_tags_rows:
                    for t in parse_json_list(r[0]):
                        tag_counts[t] = tag_counts.get(t, 0) + 1
                tags_sorted = [{"name": k, "count": v} for k, v in sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))]
                return self._send_json({
                    "total": total, "unread": unread, "reading": reading, "read": read_cnt,
                    "starred": starred, "inbox_pending": inbox_cnt, "annotations": anns,
                    "unread_notifications": unread_notifs, "tags": tags_sorted,
                })

            if path == "/api/collections":
                with DB_LOCK, get_conn() as conn:
                    rows = conn.execute(
                        """
                        SELECT c.*, COUNT(pc.paper_id) AS paper_count
                        FROM collections c
                        LEFT JOIN paper_collections pc ON pc.collection_id = c.id
                        GROUP BY c.id
                        ORDER BY c.name
                        """
                    ).fetchall()
                return self._send_json({"collections": [dict(r) for r in rows]})

            if path == "/api/papers":
                return self._send_json({"papers": self._filter_papers(qs)})

            m = re.match(r"^/api/papers/([^/]+)$", path)
            if m:
                pid = m.group(1)
                with DB_LOCK, get_conn() as conn:
                    row = conn.execute("SELECT * FROM papers WHERE id = ?", (pid,)).fetchone()
                    if not row:
                        return self._send_json({"error": "Not found"}, 404)
                    paper = serialize_paper(row, conn)
                    anns = [
                        dict(a) for a in conn.execute(
                            "SELECT * FROM annotations WHERE paper_id = ? ORDER BY page_num, date_created", (pid,)
                        ).fetchall()
                    ]
                paper["annotations"] = anns
                paper["citations"] = {st: format_citation(paper, st) for st in ("apa", "ieee", "mla", "chicago", "harvard")}
                paper["bibtex"] = to_bibtex_entry(paper)
                paper["ris"] = to_ris_entry(paper)
                return self._send_json(paper)

            m = re.match(r"^/api/papers/([^/]+)/pdf$", path)
            if m:
                pid = m.group(1)
                with DB_LOCK, get_conn() as conn:
                    row = conn.execute("SELECT pdf_filename FROM papers WHERE id = ?", (pid,)).fetchone()
                if not row or not row["pdf_filename"]:
                    return self._send_json({"error": "No PDF attached"}, 404)
                pdf_path = (get_lib_root() / "pdfs" / Path(row["pdf_filename"]).name).resolve()
                if not pdf_path.exists():
                    return self._send_json({"error": "PDF file missing on disk"}, 404)
                data = pdf_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Disposition", f'inline; filename="{pdf_path.name}"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            m = re.match(r"^/api/papers/([^/]+)/text$", path)
            if m:
                pid = m.group(1)
                pstart = int((qs.get("start") or ["1"])[0])
                pend = int((qs.get("end") or ["50"])[0])
                with DB_LOCK, get_conn() as conn:
                    row = conn.execute("SELECT pdf_filename FROM papers WHERE id = ?", (pid,)).fetchone()
                if not row or not row["pdf_filename"]:
                    return self._send_json({"error": "No PDF attached"}, 404)
                pdf_path = get_lib_root() / "pdfs" / Path(row["pdf_filename"]).name
                if not pdf_path.exists():
                    return self._send_json({"error": "PDF missing"}, 404)
                return self._send_json(extract_pdf_full_text(pdf_path, pstart, pend))

            m = re.match(r"^/api/papers/([^/]+)/annotations$", path)
            if m:
                pid = m.group(1)
                with DB_LOCK, get_conn() as conn:
                    rows = conn.execute(
                        "SELECT * FROM annotations WHERE paper_id = ? ORDER BY page_num, date_created", (pid,)
                    ).fetchall()
                return self._send_json({"annotations": [dict(r) for r in rows]})

            if path == "/api/export/bibtex":
                papers = self._filter_papers(qs)
                text = "\n\n".join(to_bibtex_entry(p) for p in papers)
                (get_lib_root() / "exports" / "library.bib").write_text(text, encoding="utf-8")
                return self._send_text(text, "application/x-bibtex", "citavex_library.bib")

            if path == "/api/export/ris":
                papers = self._filter_papers(qs)
                text = "\n\n".join(to_ris_entry(p) for p in papers)
                (get_lib_root() / "exports" / "library.ris").write_text(text, encoding="utf-8")
                return self._send_text(text, "application/x-research-info-systems", "citavex_library.ris")

            if path == "/api/export/bibliography":
                style = (qs.get("style") or ["apa"])[0]
                papers = self._filter_papers(qs)
                text = "\n\n".join(format_citation(p, style) for p in papers)
                (get_lib_root() / "exports" / f"bibliography_{style}.txt").write_text(text, encoding="utf-8")
                return self._send_text(text, "text/plain", f"bibliography_{style}.txt")

            if path == "/api/export/csv":
                papers = self._filter_papers(qs)
                buf = io.StringIO()
                writer = csv.writer(buf)
                writer.writerow([
                    "Cite Key", "Title", "Authors", "Year", "Venue", "DOI", "Status", "Tags",
                    "Research Question", "Methodology", "Dataset / Sample", "Key Findings",
                    "Metrics / Results", "Limitations", "Relevance", "Notes",
                ])
                for p in papers:
                    ext = p.get("extraction") or {}
                    writer.writerow([
                        p.get("cite_key", ""), p.get("title", ""), "; ".join(p.get("authors", [])),
                        p.get("year", ""), p.get("venue", ""), p.get("doi", ""), p.get("status", ""),
                        "; ".join(p.get("tags", [])), ext.get("research_question", ""),
                        ext.get("methodology", ""), ext.get("dataset_sample", ""),
                        ext.get("key_findings", ""), ext.get("metrics_results", ""),
                        ext.get("limitations", ""), ext.get("relevance", ""),
                        p.get("notes_md", "").replace("\n", " "),
                    ])
                csv_text = buf.getvalue()
                (get_lib_root() / "exports" / "literature_matrix.csv").write_text(csv_text, encoding="utf-8-sig")
                return self._send_text(csv_text, "text/csv", "literature_matrix.csv")

            if path == "/api/export/markdown-matrix":
                papers = self._filter_papers(qs)
                lines = [
                    "# Literature Review Matrix",
                    "",
                    f"_Exported {now_iso()} ({len(papers)} papers)_",
                    "",
                    "| Paper | Year | Research Question | Methodology | Dataset / Sample | Key Findings | Limitations |",
                    "|---|---|---|---|---|---|---|",
                ]
                for p in papers:
                    ext = p.get("extraction") or {}
                    auth = p["authors"][0].split(",")[0] if p.get("authors") else "Anon"
                    cell = lambda v: (str(v or "—").replace("|", "/").replace("\n", " ").strip())
                    lines.append(
                        f"| **{cell(auth)} ({cell(p.get('year'))})**: {cell(p.get('title'))} | {cell(p.get('year'))} | "
                        f"{cell(ext.get('research_question'))} | {cell(ext.get('methodology'))} | "
                        f"{cell(ext.get('dataset_sample'))} | {cell(ext.get('key_findings'))} | {cell(ext.get('limitations'))} |"
                    )
                md_text = "\n".join(lines)
                (get_lib_root() / "exports" / "literature_matrix.md").write_text(md_text, encoding="utf-8")
                return self._send_text(md_text, "text/markdown", "literature_matrix.md")

            if path == "/api/reviews":
                rev_dir = get_lib_root() / "reviews"
                rev_dir.mkdir(parents=True, exist_ok=True)
                items = []
                for f in sorted(rev_dir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
                    if f.is_file() and f.suffix.lower() in (".md", ".txt", ".csv"):
                        items.append({
                            "name": f.name,
                            "size": f.stat().st_size,
                            "modified": datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc).isoformat(),
                            "content": f.read_text(encoding="utf-8", errors="replace")[:50000],
                        })
                return self._send_json({"reviews": items})

            if path == "/api/skills":
                return self._send_json({"skills": list_installed_skills()})

            # --- Local AI Copilot Endpoints ---
            if path == "/api/agent/status":
                with DB_LOCK, get_conn() as conn:
                    return self._send_json(ai_agent.get_agent_status(conn, load_config()))

            if path == "/api/agent/history":
                with DB_LOCK, get_conn() as conn:
                    rows = conn.execute(
                        "SELECT * FROM agent_conversations ORDER BY date_created DESC LIMIT 40"
                    ).fetchall()
                items = []
                for r in reversed(rows):
                    d = dict(r)
                    try:
                        d["actions"] = json.loads(d.pop("actions_json") or "[]")
                    except Exception:
                        d["actions"] = []
                    items.append(d)
                return self._send_json({"history": items})

            if path == "/api/agent/memory":
                with DB_LOCK, get_conn() as conn:
                    return self._send_json({"memory": ai_agent.get_learned_rules(conn)})

            if path == "/api/agent/export-training":
                with DB_LOCK, get_conn() as conn:
                    jsonl = ai_agent.export_training_jsonl(conn)
                (get_lib_root() / "exports" / "citavex_training_data.jsonl").write_text(jsonl, encoding="utf-8")
                return self._send_text(jsonl, "application/x-ndjson", "citavex_training_data.jsonl")

            # --- Domain Alerts & Notifications Endpoints ---
            if path == "/api/alerts":
                with DB_LOCK, get_conn() as conn:
                    rows = conn.execute(
                        """
                        SELECT a.*,
                            (SELECT COUNT(*) FROM alert_notifications n WHERE n.alert_id = a.id AND n.status = 'unread') AS unread_count
                        FROM domain_alerts a
                        ORDER BY a.date_created DESC
                        """
                    ).fetchall()
                return self._send_json({"alerts": [dict(r) for r in rows]})

            if path == "/api/notifications":
                st = (qs.get("status") or ["unread"])[0]
                with DB_LOCK, get_conn() as conn:
                    if st == "all":
                        rows = conn.execute("SELECT * FROM alert_notifications ORDER BY date_found DESC LIMIT 150").fetchall()
                    else:
                        rows = conn.execute("SELECT * FROM alert_notifications WHERE status = ? ORDER BY date_found DESC LIMIT 150", (st,)).fetchall()
                items = []
                for r in rows:
                    d = dict(r)
                    d["authors"] = parse_json_list(d.get("authors"))
                    items.append(d)
                return self._send_json({"notifications": items})

            # Static files fallback
            if path == "/":
                self.path = "/index.html"
            return super().do_GET()

        except Exception as e:
            return self._send_json({"error": str(e)}, 500)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            body = self._read_json()

            if path == "/api/config":
                cfg = load_config()
                for k in (
                    "library_root", "storage_mode", "offline_mode", "auto_watch_inbox",
                    "auto_fetch_metadata", "default_citation_style", "agent_model",
                    "ollama_url", "desktop_notifications",
                ):
                    if k in body and body[k] is not None:
                        cfg[k] = body[k]
                save_config(cfg)
                sync_library_index()
                return self._send_json(cfg)

            if path == "/api/inbox/scan":
                return self._send_json(scan_inbox())

            if path == "/api/papers/lookup":
                res = lookup_metadata(
                    doi=body.get("doi", ""),
                    arxiv_id=body.get("arxiv_id", ""),
                    title=body.get("title", ""),
                )
                if not res:
                    return self._send_json({"error": "No metadata found online (check DOI/arXiv/title or internet access)."}, 404)
                return self._send_json(res)

            if path == "/api/papers/upload":
                filename = Path(body.get("filename") or "paper.pdf").name
                if not filename.lower().endswith(".pdf"):
                    filename += ".pdf"
                b64 = body.get("content_base64", "")
                if "," in b64 and b64.startswith("data:"):
                    b64 = b64.split(",", 1)[1]
                raw = base64.b64decode(b64)
                tmp_path = DATA_DIR / f"upload_{uuid.uuid4().hex}_{filename}"
                tmp_path.write_bytes(raw)
                try:
                    cids = body.get("collection_ids") or []
                    cfg = load_config()
                    allow_fetch = (not cfg.get("offline_mode", True)) and bool(cfg.get("auto_fetch_metadata", False))
                    res = import_pdf_file(
                        tmp_path,
                        move_source=True,
                        auto_fetch=allow_fetch,
                        collection_ids=cids,
                    )
                    return self._send_json(res, 201 if res["status"] == "imported" else 200)
                finally:
                    if tmp_path.exists():
                        tmp_path.unlink(missing_ok=True)

            if path == "/api/papers":
                title = (body.get("title") or "").strip()
                if not title:
                    return self._send_json({"error": "Title is required"}, 400)
                authors = parse_json_list(body.get("authors"))
                year = str(body.get("year") or "")
                cite_key = (body.get("cite_key") or "").strip() or generate_cite_key(authors, year, title)
                pid = str(uuid.uuid4())[:8]
                ts = now_iso()
                with DB_LOCK, get_conn() as conn:
                    conn.execute(
                        """
                        INSERT INTO papers (
                            id, cite_key, title, authors, year, venue, volume, issue, pages,
                            publisher, doc_type, doi, arxiv_id, url, abstract, keywords, tags,
                            status, starred, rating, extraction_json, notes_md, date_added, date_updated
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            pid, cite_key, title, json.dumps(authors, ensure_ascii=False),
                            year, body.get("venue", ""), body.get("volume", ""), body.get("issue", ""),
                            body.get("pages", ""), body.get("publisher", ""),
                            body.get("doc_type", "journal-article"), body.get("doi", ""),
                            body.get("arxiv_id", ""), body.get("url", ""), body.get("abstract", ""),
                            json.dumps(parse_json_list(body.get("keywords")), ensure_ascii=False),
                            json.dumps(parse_json_list(body.get("tags")), ensure_ascii=False),
                            body.get("status", "unread"), 1 if body.get("starred") else 0,
                            int(body.get("rating") or 0),
                            json.dumps(body.get("extraction") or {}, ensure_ascii=False),
                            body.get("notes_md", ""), ts, ts,
                        ),
                    )
                    for cid in (body.get("collection_ids") or []):
                        conn.execute(
                            "INSERT OR IGNORE INTO paper_collections (paper_id, collection_id) VALUES (?, ?)",
                            (pid, cid),
                        )
                    conn.commit()
                    paper = serialize_paper(conn.execute("SELECT * FROM papers WHERE id = ?", (pid,)).fetchone(), conn)
                sync_paper_markdown_note(pid)
                sync_library_index()
                return self._send_json(paper, 201)

            if path == "/api/papers/import-bib":
                fmt = (body.get("format") or "auto").lower()
                text = body.get("content") or ""
                if fmt == "auto":
                    fmt = "ris" if ("TY  -" in text and "ER  -" in text) else "bibtex"
                items = parse_ris(text) if fmt == "ris" else parse_bibtex(text)
                added = 0
                cids = body.get("collection_ids") or []
                ts = now_iso()
                with DB_LOCK, get_conn() as conn:
                    for it in items:
                        title = (it.get("title") or "").strip()
                        if not title:
                            continue
                        doi = (it.get("doi") or "").strip()
                        if doi:
                            exists = conn.execute("SELECT id FROM papers WHERE doi = ?", (doi,)).fetchone()
                            if exists:
                                continue
                        pid = str(uuid.uuid4())[:8]
                        authors = it.get("authors") or []
                        ck = it.get("cite_key") or generate_cite_key(authors, it.get("year", ""), title)
                        conn.execute(
                            """
                            INSERT INTO papers (
                                id, cite_key, title, authors, year, venue, volume, issue, pages,
                                publisher, doc_type, doi, arxiv_id, url, abstract, tags,
                                status, date_added, date_updated
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unread', ?, ?)
                            """,
                            (
                                pid, ck, title, json.dumps(authors, ensure_ascii=False),
                                it.get("year", ""), it.get("venue", ""), it.get("volume", ""),
                                it.get("issue", ""), it.get("pages", ""), it.get("publisher", ""),
                                it.get("doc_type", "journal-article"), doi, it.get("arxiv_id", ""),
                                it.get("url", ""), it.get("abstract", ""),
                                json.dumps(it.get("tags") or [], ensure_ascii=False), ts, ts,
                            ),
                        )
                        for cid in cids:
                            conn.execute(
                                "INSERT OR IGNORE INTO paper_collections (paper_id, collection_id) VALUES (?, ?)",
                                (pid, cid),
                            )
                        added += 1
                    conn.commit()
                sync_library_index()
                return self._send_json({"format": fmt, "parsed": len(items), "added": added})

            m = re.match(r"^/api/papers/([^/]+)/fetch-metadata$", path)
            if m:
                pid = m.group(1)
                with DB_LOCK, get_conn() as conn:
                    row = conn.execute("SELECT * FROM papers WHERE id = ?", (pid,)).fetchone()
                    if not row:
                        return self._send_json({"error": "Not found"}, 404)
                meta = lookup_metadata(
                    doi=body.get("doi") or row["doi"] or "",
                    arxiv_id=body.get("arxiv_id") or row["arxiv_id"] or "",
                    title=body.get("title") or row["title"] or "",
                )
                if not meta:
                    return self._send_json({"error": "No matching metadata found online"}, 404)
                with DB_LOCK, get_conn() as conn:
                    authors = meta.get("authors") or parse_json_list(row["authors"])
                    year = meta.get("year") or row["year"]
                    title = meta.get("title") or row["title"]
                    ck = generate_cite_key(authors, year, title)
                    conn.execute(
                        """
                        UPDATE papers SET
                            cite_key=?, title=?, authors=?, year=?, venue=?, volume=?, issue=?,
                            pages=?, publisher=?, doc_type=?, doi=?, arxiv_id=?, url=?,
                            abstract=CASE WHEN ?!='' THEN ? ELSE abstract END,
                            date_updated=?
                        WHERE id=?
                        """,
                        (
                            ck, title, json.dumps(authors, ensure_ascii=False), year,
                            meta.get("venue") or row["venue"], meta.get("volume") or row["volume"],
                            meta.get("issue") or row["issue"], meta.get("pages") or row["pages"],
                            meta.get("publisher") or row["publisher"], meta.get("doc_type") or row["doc_type"],
                            meta.get("doi") or row["doi"], meta.get("arxiv_id") or row["arxiv_id"],
                            meta.get("url") or row["url"],
                            meta.get("abstract", ""), meta.get("abstract", ""),
                            now_iso(), pid,
                        ),
                    )
                    conn.commit()
                    paper = serialize_paper(conn.execute("SELECT * FROM papers WHERE id = ?", (pid,)).fetchone(), conn)
                sync_paper_markdown_note(pid)
                sync_library_index()
                return self._send_json({"source": meta.get("source", "api"), "paper": paper})

            m = re.match(r"^/api/papers/([^/]+)/annotations$", path)
            if m:
                pid = m.group(1)
                aid = str(uuid.uuid4())[:8]
                ts = now_iso()
                with DB_LOCK, get_conn() as conn:
                    conn.execute(
                        """
                        INSERT INTO annotations (id, paper_id, page_num, kind, color, quote, note, date_created)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            aid, pid, int(body.get("page_num") or 1),
                            body.get("kind", "highlight"), body.get("color", "#ffe066"),
                            body.get("quote", ""), body.get("note", ""), ts,
                        ),
                    )
                    conn.commit()
                    ann = dict(conn.execute("SELECT * FROM annotations WHERE id = ?", (aid,)).fetchone())
                sync_paper_markdown_note(pid)
                return self._send_json(ann, 201)

            if path == "/api/collections":
                name = (body.get("name") or "").strip()
                if not name:
                    return self._send_json({"error": "Collection name required"}, 400)
                cid = str(uuid.uuid4())[:8]
                with DB_LOCK, get_conn() as conn:
                    conn.execute(
                        "INSERT INTO collections (id, name, description, color, date_created) VALUES (?, ?, ?, ?, ?)",
                        (cid, name, body.get("description", ""), body.get("color", "#1f4e79"), now_iso()),
                    )
                    conn.commit()
                    col = dict(conn.execute("SELECT * FROM collections WHERE id = ?", (cid,)).fetchone())
                sync_library_index()
                return self._send_json(col, 201)

            m = re.match(r"^/api/collections/([^/]+)/papers$", path)
            if m:
                cid = m.group(1)
                pid = body.get("paper_id")
                with DB_LOCK, get_conn() as conn:
                    conn.execute(
                        "INSERT OR IGNORE INTO paper_collections (paper_id, collection_id) VALUES (?, ?)",
                        (pid, cid),
                    )
                    conn.commit()
                sync_library_index()
                return self._send_json({"ok": True})

            if path == "/api/reviews":
                name = re.sub(r"[^a-zA-Z0-9._-]+", "_", (body.get("name") or f"review_{int(time.time())}.md"))
                if not name.endswith((".md", ".txt", ".csv")):
                    name += ".md"
                out = get_lib_root() / "reviews" / name
                out.write_text(body.get("content", ""), encoding="utf-8")
                return self._send_json({"name": name, "path": str(out)}, 201)

            # --- Local AI Copilot POST Endpoints ---
            if path == "/api/agent/command":
                cmd = (body.get("command") or "").strip()
                if not cmd:
                    return self._send_json({"error": "Command is required"}, 400)
                cfg = load_config()
                lib_root = Path(cfg["library_root"])

                def _create_col(cname: str):
                    with DB_LOCK, get_conn() as c2:
                        c2.execute(
                            "INSERT OR IGNORE INTO collections (id, name, description, color, date_created) VALUES (?, ?, '', '#1f4e79', ?)",
                            (str(uuid.uuid4())[:8], cname, now_iso()),
                        )
                        c2.commit()
                    sync_library_index()

                def _update_paper(pid: str, patch: dict[str, Any]):
                    with DB_LOCK, get_conn() as c2:
                        row = c2.execute("SELECT * FROM papers WHERE id = ?", (pid,)).fetchone()
                        if not row:
                            return
                        ups: dict[str, Any] = {"date_updated": now_iso()}
                        if "status" in patch:
                            ups["status"] = str(patch["status"])
                        if "starred" in patch:
                            ups["starred"] = 1 if patch["starred"] else 0
                        if "tags" in patch:
                            ups["tags"] = json.dumps(parse_json_list(patch["tags"]), ensure_ascii=False)
                        if "extraction" in patch and isinstance(patch["extraction"], dict):
                            cur_ext = json.loads(row["extraction_json"] or "{}")
                            cur_ext.update(patch["extraction"])
                            ups["extraction_json"] = json.dumps(cur_ext, ensure_ascii=False)
                        sets = ", ".join(f"{k}=?" for k in ups.keys())
                        c2.execute(f"UPDATE papers SET {sets} WHERE id=?", list(ups.values()) + [pid])
                        c2.commit()
                    sync_paper_markdown_note(pid)
                    sync_library_index()

                def _format_paper(p: dict[str, Any], style: str) -> str:
                    if style == "bibtex":
                        return to_bibtex_entry(p)
                    if style == "ris":
                        return to_ris_entry(p)
                    return format_citation(p, style)

                def _create_alert(name: str, keywords: str):
                    with DB_LOCK, get_conn() as c2:
                        c2.execute(
                            "INSERT INTO domain_alerts (id, name, keywords, sources, enabled, date_created) VALUES (?, ?, ?, 'arxiv,openalex', 1, ?)",
                            (str(uuid.uuid4())[:8], name, keywords, now_iso()),
                        )
                        c2.commit()

                def _list_alerts():
                    with DB_LOCK, get_conn() as c2:
                        rows = c2.execute(
                            "SELECT a.*, (SELECT COUNT(*) FROM alert_notifications n WHERE n.alert_id = a.id AND n.status='unread') AS unread_count FROM domain_alerts a"
                        ).fetchall()
                    return [dict(r) for r in rows]

                def _check_alerts():
                    with DB_LOCK, get_conn() as c2:
                        return domain_alerts.check_domain_alerts(c2, desktop_notify=bool(cfg.get("desktop_notifications", True)))

                with DB_LOCK, get_conn() as conn:
                    rows = conn.execute("SELECT * FROM papers ORDER BY date_added DESC").fetchall()
                    papers_list = [serialize_paper(r, conn) for r in rows]
                    res = ai_agent.execute_command(
                        cmd, conn, cfg, lib_root, papers_list,
                        {
                            "create_collection": _create_col,
                            "update_paper": _update_paper,
                            "format_paper": _format_paper,
                            "create_alert": _create_alert,
                            "list_alerts": _list_alerts,
                            "check_alerts": _check_alerts,
                        },
                    )
                return self._send_json(res)

            if path == "/api/agent/feedback":
                with DB_LOCK, get_conn() as conn:
                    res = ai_agent.record_feedback(
                        conn,
                        conversation_id=body.get("conversation_id", ""),
                        rating=int(body.get("rating", 0)),
                        correction=body.get("correction", ""),
                        domain_hint=body.get("domain_hint", ""),
                    )
                return self._send_json(res, 201)

            if path == "/api/agent/memory":
                kind = body.get("kind", "preference")
                key = (body.get("key") or "").strip().lower()
                val = (body.get("value") or "").strip()
                if not key or not val:
                    return self._send_json({"error": "Key and value are required"}, 400)
                with DB_LOCK, get_conn() as conn:
                    conn.execute(
                        """
                        INSERT INTO agent_memory (id, kind, key, value, weight, date_updated)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(kind, key) DO UPDATE SET
                            value = excluded.value,
                            weight = excluded.weight,
                            date_updated = excluded.date_updated
                        """,
                        (str(uuid.uuid4())[:8], kind, key, val, float(body.get("weight", 2.0)), now_iso()),
                    )
                    conn.commit()
                return self._send_json({"ok": True}, 201)

            # --- Domain Alerts & Notifications POST Endpoints ---
            if path == "/api/alerts":
                name = (body.get("name") or "").strip()
                keywords = (body.get("keywords") or name).strip()
                if not name or not keywords:
                    return self._send_json({"error": "Domain name and keywords are required"}, 400)
                aid = str(uuid.uuid4())[:8]
                with DB_LOCK, get_conn() as conn:
                    conn.execute(
                        """
                        INSERT INTO domain_alerts (id, name, keywords, exclude_keywords, venue_filter, sources, rss_url, enabled, date_created)
                        VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                        """,
                        (
                            aid, name, keywords, body.get("exclude_keywords", ""),
                            body.get("venue_filter", ""), body.get("sources", "arxiv,openalex"),
                            body.get("rss_url", ""), now_iso(),
                        ),
                    )
                    conn.commit()
                    row = dict(conn.execute("SELECT * FROM domain_alerts WHERE id = ?", (aid,)).fetchone())
                return self._send_json(row, 201)

            if path == "/api/alerts/check":
                # Strictly explicit user-triggered check (allowed even when Offline Mode is on!)
                cfg = load_config()
                with DB_LOCK, get_conn() as conn:
                    res = domain_alerts.check_domain_alerts(
                        conn,
                        alert_id=body.get("alert_id") or None,
                        desktop_notify=bool(cfg.get("desktop_notifications", True)),
                    )
                return self._send_json(res)

            m = re.match(r"^/api/notifications/([^/]+)/save$", path)
            if m:
                nid = m.group(1)
                with DB_LOCK, get_conn() as conn:
                    n = conn.execute("SELECT * FROM alert_notifications WHERE id = ?", (nid,)).fetchone()
                    if not n:
                        return self._send_json({"error": "Notification not found"}, 404)
                    authors = parse_json_list(n["authors"])
                    ck = generate_cite_key(authors, n["year"], n["title"])
                    pid = str(uuid.uuid4())[:8]
                    ts = now_iso()
                    conn.execute(
                        """
                        INSERT INTO papers (
                            id, cite_key, title, authors, year, venue, doc_type, doi, arxiv_id, url,
                            abstract, tags, status, date_added, date_updated
                        ) VALUES (?, ?, ?, ?, ?, ?, 'journal-article', ?, ?, ?, ?, ?, 'unread', ?, ?)
                        """,
                        (
                            pid, ck, n["title"], json.dumps(authors, ensure_ascii=False),
                            n["year"], n["venue"], n["doi"], n["arxiv_id"], n["url"],
                            n["abstract"], json.dumps(["alert", n["source"] or "new"], ensure_ascii=False),
                            ts, ts,
                        ),
                    )
                    conn.execute("UPDATE alert_notifications SET status = 'saved' WHERE id = ?", (nid,))
                    conn.commit()
                    paper = serialize_paper(conn.execute("SELECT * FROM papers WHERE id = ?", (pid,)).fetchone(), conn)
                sync_paper_markdown_note(pid)
                sync_library_index()
                return self._send_json({"paper": paper}, 201)

            m = re.match(r"^/api/notifications/([^/]+)/dismiss$", path)
            if m:
                with DB_LOCK, get_conn() as conn:
                    conn.execute("UPDATE alert_notifications SET status = 'dismissed' WHERE id = ?", (m.group(1),))
                    conn.commit()
                return self._send_json({"ok": True})

            if path == "/api/notifications/dismiss-all":
                with DB_LOCK, get_conn() as conn:
                    conn.execute("UPDATE alert_notifications SET status = 'dismissed' WHERE status = 'unread'")
                    conn.commit()
                return self._send_json({"ok": True})

            return self._send_json({"error": "Unknown endpoint"}, 404)
        except sqlite3.IntegrityError as e:
            return self._send_json({"error": f"Already exists: {e}"}, 409)
        except Exception as e:
            return self._send_json({"error": str(e)}, 500)

    def do_PUT(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            body = self._read_json()
            m = re.match(r"^/api/papers/([^/]+)$", path)
            if m:
                pid = m.group(1)
                with DB_LOCK, get_conn() as conn:
                    row = conn.execute("SELECT * FROM papers WHERE id = ?", (pid,)).fetchone()
                    if not row:
                        return self._send_json({"error": "Not found"}, 404)
                    updates: dict[str, Any] = {"date_updated": now_iso()}
                    for f in ("cite_key", "title", "year", "venue", "volume", "issue", "pages", "publisher", "doc_type", "doi", "arxiv_id", "url", "abstract", "status", "notes_md"):
                        if f in body:
                            updates[f] = str(body[f] if body[f] is not None else "")
                    for lf in ("authors", "keywords", "tags"):
                        if lf in body:
                            updates[lf] = json.dumps(parse_json_list(body[lf]), ensure_ascii=False)
                    if "starred" in body:
                        updates["starred"] = 1 if body["starred"] else 0
                    if "rating" in body:
                        updates["rating"] = int(body["rating"] or 0)
                    if "extraction" in body and isinstance(body["extraction"], dict):
                        cur_ext = json.loads(row["extraction_json"] or "{}")
                        cur_ext.update(body["extraction"])
                        updates["extraction_json"] = json.dumps(cur_ext, ensure_ascii=False)
                    sets = ", ".join(f"{k}=?" for k in updates.keys())
                    conn.execute(f"UPDATE papers SET {sets} WHERE id=?", list(updates.values()) + [pid])
                    if "collection_ids" in body and isinstance(body["collection_ids"], list):
                        conn.execute("DELETE FROM paper_collections WHERE paper_id=?", (pid,))
                        for cid in body["collection_ids"]:
                            conn.execute(
                                "INSERT OR IGNORE INTO paper_collections (paper_id, collection_id) VALUES (?, ?)",
                                (pid, cid),
                            )
                    conn.commit()
                    paper = serialize_paper(conn.execute("SELECT * FROM papers WHERE id = ?", (pid,)).fetchone(), conn)
                sync_paper_markdown_note(pid)
                sync_library_index()
                return self._send_json(paper)

            m = re.match(r"^/api/collections/([^/]+)$", path)
            if m:
                cid = m.group(1)
                with DB_LOCK, get_conn() as conn:
                    conn.execute(
                        "UPDATE collections SET name=?, description=?, color=? WHERE id=?",
                        (body.get("name", ""), body.get("description", ""), body.get("color", "#1f4e79"), cid),
                    )
                    conn.commit()
                sync_library_index()
                return self._send_json({"ok": True})

            m = re.match(r"^/api/alerts/([^/]+)$", path)
            if m:
                aid = m.group(1)
                with DB_LOCK, get_conn() as conn:
                    row = conn.execute("SELECT * FROM domain_alerts WHERE id=?", (aid,)).fetchone()
                    if not row:
                        return self._send_json({"error": "Not found"}, 404)
                    conn.execute(
                        """
                        UPDATE domain_alerts SET name=?, keywords=?, exclude_keywords=?,
                        venue_filter=?, sources=?, rss_url=?, enabled=? WHERE id=?
                        """,
                        (
                            body.get("name", row["name"]),
                            body.get("keywords", row["keywords"]),
                            body.get("exclude_keywords", row["exclude_keywords"]),
                            body.get("venue_filter", row["venue_filter"]),
                            body.get("sources", row["sources"]),
                            body.get("rss_url", row["rss_url"]),
                            1 if body.get("enabled", row["enabled"]) else 0,
                            aid,
                        ),
                    )
                    conn.commit()
                return self._send_json({"ok": True})

            return self._send_json({"error": "Unknown endpoint"}, 404)
        except Exception as e:
            return self._send_json({"error": str(e)}, 500)

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        try:
            m = re.match(r"^/api/papers/([^/]+)$", path)
            if m:
                pid = m.group(1)
                del_pdf = (qs.get("delete_pdf") or ["0"])[0] == "1"
                with DB_LOCK, get_conn() as conn:
                    row = conn.execute("SELECT pdf_filename FROM papers WHERE id = ?", (pid,)).fetchone()
                    if not row:
                        return self._send_json({"error": "Not found"}, 404)
                    conn.execute("DELETE FROM papers WHERE id = ?", (pid,))
                    conn.commit()
                if del_pdf and row["pdf_filename"]:
                    fp = get_lib_root() / "pdfs" / Path(row["pdf_filename"]).name
                    if fp.exists():
                        fp.unlink(missing_ok=True)
                sync_library_index()
                return self._send_json({"ok": True})

            m = re.match(r"^/api/annotations/([^/]+)$", path)
            if m:
                aid = m.group(1)
                with DB_LOCK, get_conn() as conn:
                    row = conn.execute("SELECT paper_id FROM annotations WHERE id = ?", (aid,)).fetchone()
                    conn.execute("DELETE FROM annotations WHERE id = ?", (aid,))
                    conn.commit()
                if row:
                    sync_paper_markdown_note(row["paper_id"])
                return self._send_json({"ok": True})

            m = re.match(r"^/api/collections/([^/]+)/papers/([^/]+)$", path)
            if m:
                cid, pid = m.group(1), m.group(2)
                with DB_LOCK, get_conn() as conn:
                    conn.execute(
                        "DELETE FROM paper_collections WHERE collection_id=? AND paper_id=?", (cid, pid)
                    )
                    conn.commit()
                sync_library_index()
                return self._send_json({"ok": True})

            m = re.match(r"^/api/collections/([^/]+)$", path)
            if m:
                cid = m.group(1)
                with DB_LOCK, get_conn() as conn:
                    conn.execute("DELETE FROM collections WHERE id=?", (cid,))
                    conn.commit()
                sync_library_index()
                return self._send_json({"ok": True})

            m = re.match(r"^/api/agent/memory/([^/]+)$", path)
            if m:
                with DB_LOCK, get_conn() as conn:
                    conn.execute("DELETE FROM agent_memory WHERE id=?", (m.group(1),))
                    conn.commit()
                return self._send_json({"ok": True})

            m = re.match(r"^/api/alerts/([^/]+)$", path)
            if m:
                with DB_LOCK, get_conn() as conn:
                    conn.execute("DELETE FROM domain_alerts WHERE id=?", (m.group(1),))
                    conn.commit()
                return self._send_json({"ok": True})

            return self._send_json({"error": "Unknown endpoint"}, 404)
        except Exception as e:
            return self._send_json({"error": str(e)}, 500)


def run_inbox_watcher(stop_event: threading.Event) -> None:
    while not stop_event.is_set():
        try:
            cfg = load_config()
            if cfg.get("auto_watch_inbox", True):
                inbox = Path(cfg["library_root"]) / "inbox"
                if inbox.exists() and any(inbox.glob("*.pdf")):
                    scan_inbox()
        except Exception as e:
            print(f"[warn] watcher: {e}", file=sys.stderr)
        stop_event.wait(6)


def main() -> None:
    cfg = load_config()
    init_db()
    sync_library_index()
    port = int(os.environ.get("CITAVEX_PORT") or cfg.get("port") or 8765)
    for attempt in range(10):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port + attempt), CitavexHandler)
            port = port + attempt
            break
        except OSError:
            continue
    else:
        raise RuntimeError("No free port available in 8765-8774")

    stop_event = threading.Event()
    watcher = threading.Thread(target=run_inbox_watcher, args=(stop_event,), daemon=True)
    watcher.start()

    print(f"Citavex running at http://127.0.0.1:{port}", flush=True)
    print(f"Library root: {cfg['library_root']}", flush=True)
    print(f"PDF engine: {'PyMuPDF' if fitz else ('pypdf' if PdfReader else 'none')}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        stop_event.set()
        server.shutdown()


if __name__ == "__main__":
    main()
