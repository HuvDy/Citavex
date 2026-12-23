#!/usr/bin/env python3
"""
Citavex On-Demand Domain Alerts & Journal Watcher.
- Strictly MANUAL / USER-TRIGGERED by default — zero background internet polling!
- Supports arXiv API, OpenAlex Works API, Crossref Journals API, and custom RSS/Atom feeds.
- Deduplicates alerts against already-seen notifications AND papers already in the user's library.
- Optional Windows desktop toast notification when new papers are discovered.
"""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any

USER_AGENT = "Citavex/1.0 (Local Research Alerts; mailto:local@citavex.invalid)"


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _http_get(url: str, accept: str = "*/*", timeout: int = 15) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (title or "").lower())


def _matches_filters(item: dict[str, Any], venue_filter: str, exclude_kw: str) -> bool:
    hay = f"{item.get('title','')} {item.get('abstract','')} {item.get('venue','')}".lower()
    if exclude_kw.strip():
        for ex in [x.strip().lower() for x in re.split(r"[,;]+", exclude_kw) if x.strip()]:
            if ex in hay:
                return False
    if venue_filter.strip():
        venues = [v.strip().lower() for v in re.split(r"[,;]+", venue_filter) if v.strip()]
        v_hay = (item.get("venue") or "").lower()
        if venues and not any(v in v_hay for v in venues):
            return False
    return True


def fetch_arxiv_domain(keywords: str, limit: int = 10) -> list[dict[str, Any]]:
    terms = [t.strip() for t in re.split(r"[,;]+", keywords) if t.strip()]
    if not terms:
        return []
    q = " AND ".join(f'all:"{t}"' for t in terms[:3])
    url = (
        f"https://export.arxiv.org/api/query?search_query={urllib.parse.quote(q)}"
        f"&sortBy=submittedDate&sortOrder=descending&max_results={limit}"
    )
    xml_text = _http_get(url, "application/atom+xml")
    root = ET.fromstring(xml_text)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    results = []
    for entry in root.findall("a:entry", ns):
        title = re.sub(r"\s+", " ", entry.findtext("a:title", "", ns)).strip()
        if not title:
            continue
        aid_raw = entry.findtext("a:id", "", ns).strip()
        aid = aid_raw.split("/abs/")[-1] if "/abs/" in aid_raw else aid_raw
        pub = entry.findtext("a:published", "", ns).strip()
        summary = re.sub(r"\s+", " ", entry.findtext("a:summary", "", ns)).strip()
        authors = [a.findtext("a:name", "", ns).strip() for a in entry.findall("a:author", ns)]
        results.append({
            "title": title,
            "authors": [a for a in authors if a],
            "year": pub[:4] if pub else "",
            "published_date": pub[:10] if pub else "",
            "venue": "arXiv",
            "doi": "",
            "arxiv_id": aid,
            "url": f"https://arxiv.org/abs/{aid}" if aid else aid_raw,
            "abstract": summary[:1200],
            "source": "arxiv",
        })
    return results


def fetch_openalex_domain(keywords: str, venue_filter: str = "", limit: int = 10) -> list[dict[str, Any]]:
    query = keywords.strip()
    if not query:
        return []
    url = (
        f"https://api.openalex.org/works?search={urllib.parse.quote(query)}"
        f"&sort=publication_date:desc&per-page={limit}"
    )
    data = json.loads(_http_get(url, "application/json"))
    results = []
    for w in data.get("results", []):
        title = (w.get("title") or "").strip()
        if not title:
            continue
        authors = [
            (a.get("author") or {}).get("display_name", "").strip()
            for a in w.get("authorships", [])[:10]
        ]
        ploc = w.get("primary_location") or {}
        src = (ploc.get("source") or {}).get("display_name") or ""
        doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", w.get("doi") or "", flags=re.I)
        pub_date = str(w.get("publication_date") or "")
        # Reconstruct short abstract
        inv = w.get("abstract_inverted_index")
        abstract = ""
        if isinstance(inv, dict):
            pos_map = {pos: word for word, positions in inv.items() for pos in positions}
            abstract = " ".join(pos_map[k] for k in sorted(pos_map.keys()))[:1200]
        results.append({
            "title": title,
            "authors": [a for a in authors if a],
            "year": str(w.get("publication_year") or (pub_date[:4] if pub_date else "")),
            "published_date": pub_date[:10],
            "venue": src,
            "doi": doi,
            "arxiv_id": "",
            "url": w.get("doi") or ploc.get("landing_page_url") or "",
            "abstract": abstract,
            "source": "openalex",
        })
    return results


def fetch_crossref_domain(keywords: str, limit: int = 8) -> list[dict[str, Any]]:
    query = keywords.strip()
    if not query:
        return []
    url = (
        f"https://api.crossref.org/works?query={urllib.parse.quote(query)}"
        f"&sort=published&order=desc&rows={limit}"
    )
    data = json.loads(_http_get(url, "application/json"))
    results = []
    for m in (data.get("message") or {}).get("items", []):
        title = ((m.get("title") or [""])[0] or "").strip()
        if not title:
            continue
        authors = []
        for a in m.get("author", [])[:10]:
            nm = f"{a.get('family', '')}, {a.get('given', '')}".strip(", ")
            if nm:
                authors.append(nm)
        yr = ""
        pdate = ""
        for k in ("published-online", "published-print", "issued", "created"):
            dp = (m.get(k) or {}).get("date-parts")
            if dp and dp[0]:
                yr = str(dp[0][0])
                pdate = "-".join(f"{x:02d}" if i else str(x) for i, x in enumerate(dp[0][:3]))
                break
        doi = str(m.get("DOI") or "")
        results.append({
            "title": title,
            "authors": authors,
            "year": yr,
            "published_date": pdate,
            "venue": ((m.get("container-title") or [""])[0] or "").strip(),
            "doi": doi,
            "arxiv_id": "",
            "url": m.get("URL") or (f"https://doi.org/{doi}" if doi else ""),
            "abstract": re.sub(r"<[^>]+>", "", m.get("abstract") or "").strip()[:1200],
            "source": "crossref",
        })
    return results


def fetch_rss_feed(rss_url: str, limit: int = 12) -> list[dict[str, Any]]:
    if not rss_url.strip():
        return []
    xml_text = _http_get(rss_url.strip(), "application/rss+xml, application/atom+xml, text/xml")
    root = ET.fromstring(xml_text)
    results = []
    # RSS 2.0
    for item in root.findall(".//item")[:limit]:
        title = (item.findtext("title") or "").strip()
        if not title:
            continue
        link = (item.findtext("link") or "").strip()
        desc = re.sub(r"<[^>]+>", "", item.findtext("description") or "").strip()
        pub = (item.findtext("pubDate") or "").strip()
        results.append({
            "title": title,
            "authors": [],
            "year": re.search(r"\d{4}", pub).group(0) if re.search(r"\d{4}", pub) else "",
            "published_date": pub[:16],
            "venue": root.findtext("./channel/title") or "RSS Journal Feed",
            "doi": "",
            "arxiv_id": "",
            "url": link,
            "abstract": desc[:1200],
            "source": "rss",
        })
    if results:
        return results
    # Atom fallback
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for entry in root.findall("a:entry", ns)[:limit]:
        title = re.sub(r"\s+", " ", entry.findtext("a:title", "", ns)).strip()
        if not title:
            continue
        link_el = entry.find("a:link", ns)
        link = link_el.attrib.get("href", "") if link_el is not None else ""
        pub = entry.findtext("a:published", "", ns) or entry.findtext("a:updated", "", ns)
        desc = re.sub(r"<[^>]+>", "", entry.findtext("a:summary", "", ns)).strip()
        results.append({
            "title": title,
            "authors": [],
            "year": pub[:4] if pub else "",
            "published_date": pub[:10] if pub else "",
            "venue": root.findtext("a:title", "Atom Feed", ns),
            "doi": "",
            "arxiv_id": "",
            "url": link,
            "abstract": desc[:1200],
            "source": "rss",
        })
    return results


def send_windows_toast(title: str, message: str) -> None:
    """Best-effort local Windows desktop notification (no extra packages)."""
    if sys.platform != "win32":
        return
    try:
        safe_t = title.replace("'", "''")[:80]
        safe_m = message.replace("'", "''")[:180]
        ps = (
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
            "$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
            f"$t.GetElementsByTagName('text')[0].AppendChild($t.CreateTextNode('{safe_t}')) > $null;"
            f"$t.GetElementsByTagName('text')[1].AppendChild($t.CreateTextNode('{safe_m}')) > $null;"
            "$toast = [Windows.UI.Notifications.ToastNotification]::new($t);"
            "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Citavex').Show($toast)"
        )
        subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def check_domain_alerts(conn: sqlite3.Connection, alert_id: str | None = None, desktop_notify: bool = False) -> dict[str, Any]:
    """Explicit, user-triggered check of enabled domain alerts."""
    if alert_id:
        alerts = conn.execute("SELECT * FROM domain_alerts WHERE id = ?", (alert_id,)).fetchall()
    else:
        alerts = conn.execute("SELECT * FROM domain_alerts WHERE enabled = 1").fetchall()

    existing_dois = {r[0].lower() for r in conn.execute("SELECT doi FROM papers WHERE doi != ''").fetchall()}
    existing_dois |= {r[0].lower() for r in conn.execute("SELECT doi FROM alert_notifications WHERE doi != ''").fetchall()}
    existing_arxiv = {r[0].lower() for r in conn.execute("SELECT arxiv_id FROM papers WHERE arxiv_id != ''").fetchall()}
    existing_arxiv |= {r[0].lower() for r in conn.execute("SELECT arxiv_id FROM alert_notifications WHERE arxiv_id != ''").fetchall()}
    existing_titles = {_norm_title(r[0]) for r in conn.execute("SELECT title FROM papers").fetchall()}
    existing_titles |= {_norm_title(r[0]) for r in conn.execute("SELECT title FROM alert_notifications").fetchall()}

    new_items: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    ts = now_iso()

    for al in alerts:
        sources = [s.strip().lower() for s in (al["sources"] or "arxiv,openalex").split(",") if s.strip()]
        candidates: list[dict[str, Any]] = []
        if "arxiv" in sources:
            try:
                candidates.extend(fetch_arxiv_domain(al["keywords"], limit=8))
            except Exception as e:
                errors.append({"alert": al["name"], "source": "arxiv", "error": str(e)})
        if "openalex" in sources:
            try:
                candidates.extend(fetch_openalex_domain(al["keywords"], al["venue_filter"], limit=8))
            except Exception as e:
                errors.append({"alert": al["name"], "source": "openalex", "error": str(e)})
        if "crossref" in sources:
            try:
                candidates.extend(fetch_crossref_domain(al["keywords"], limit=6))
            except Exception as e:
                errors.append({"alert": al["name"], "source": "crossref", "error": str(e)})
        if al["rss_url"]:
            try:
                candidates.extend(fetch_rss_feed(al["rss_url"], limit=10))
            except Exception as e:
                errors.append({"alert": al["name"], "source": "rss", "error": str(e)})

        for c in candidates:
            if not _matches_filters(c, al["venue_filter"] or "", al["exclude_keywords"] or ""):
                continue
            doi_l = (c.get("doi") or "").lower()
            aid_l = (c.get("arxiv_id") or "").lower()
            nt = _norm_title(c.get("title") or "")
            if (doi_l and doi_l in existing_dois) or (aid_l and aid_l in existing_arxiv) or (nt and nt in existing_titles):
                continue
            if doi_l:
                existing_dois.add(doi_l)
            if aid_l:
                existing_arxiv.add(aid_l)
            if nt:
                existing_titles.add(nt)
            nid = str(uuid.uuid4())[:8]
            conn.execute(
                """
                INSERT INTO alert_notifications (
                    id, alert_id, title, authors, year, published_date, venue, doi, arxiv_id,
                    url, abstract, source, status, date_found
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unread', ?)
                """,
                (
                    nid, al["id"], c["title"], json.dumps(c.get("authors", []), ensure_ascii=False),
                    c.get("year", ""), c.get("published_date", ""), c.get("venue", ""),
                    c.get("doi", ""), c.get("arxiv_id", ""), c.get("url", ""),
                    c.get("abstract", ""), c.get("source", ""), ts,
                ),
            )
            new_items.append({"id": nid, "alert": al["name"], "title": c["title"], "source": c.get("source", "")})

        conn.execute("UPDATE domain_alerts SET last_checked = ? WHERE id = ?", (ts, al["id"]))

    conn.commit()
    if desktop_notify and new_items:
        send_windows_toast("Citavex — New Papers Found", f"{len(new_items)} new paper(s) matched your watched domains.")
    return {"checked_domains": len(alerts), "new_count": len(new_items), "new_items": new_items, "errors": errors}
