#!/usr/bin/env python3
"""
Citavex Local AI Copilot & Continuous Learning Engine.
- 100% offline by default (zero internet required).
- Built-in zero-dependency smart engine: TF-IDF search, extractive PDF summarization,
  heuristic Literature Matrix extraction, grounded Q&A, citation & organization commands.
- Optional Local Ollama LLM auto-detection (http://127.0.0.1:11434) with model switching.
- Continuous feedback loop: saves thumbs up/down + corrections in SQLite (`agent_feedback`,
  `agent_memory`), dynamically boosts search/extraction accuracy, injects learned few-shot
  examples into Ollama prompts, and exports JSONL datasets for fine-tuning.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import urllib.error
import urllib.request
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

try:
    import pymupdf as fitz
except ImportError:
    try:
        import fitz
    except ImportError:
        fitz = None

OLLAMA_DEFAULT_URL = "http://127.0.0.1:11434"
PREFERRED_MODEL_ORDER = (
    "qwen2.5", "llama3.2", "llama3.1", "gemma2", "mistral", "phi3", "deepseek-r1", "llama3",
)
STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for", "of", "with", "by",
    "from", "as", "is", "was", "are", "were", "be", "been", "being", "have", "has", "had",
    "do", "does", "did", "will", "would", "could", "should", "may", "might", "can", "this",
    "that", "these", "those", "it", "its", "they", "them", "their", "we", "our", "you", "your",
    "what", "which", "who", "how", "when", "where", "why", "about", "into", "over", "under",
    "between", "through", "during", "using", "used", "use", "paper", "papers", "study", "studies",
    "my", "me", "show", "find", "list", "get", "give", "tell", "please", "all",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def tokenize(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-zA-Z0-9]{2,}", (text or "").lower()) if w not in STOPWORDS]


def split_sentences(text: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if not cleaned:
        return []
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", cleaned)
    return [s.strip() for s in parts if 25 <= len(s.strip()) <= 450]


def detect_ollama(base_url: str = OLLAMA_DEFAULT_URL, timeout: float = 0.8) -> dict[str, Any]:
    """Check if a LOCAL Ollama server is running on loopback. Never accesses the internet."""
    if not any(h in base_url for h in ("127.0.0.1", "localhost", "::1")):
        return {"available": False, "models": [], "recommended": "", "url": base_url}
    try:
        req = urllib.request.Request(f"{base_url.rstrip('/')}/api/tags", headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
        rec = ""
        for pref in PREFERRED_MODEL_ORDER:
            hit = next((m for m in models if pref in m.lower()), None)
            if hit:
                rec = hit
                break
        if not rec and models:
            rec = models[0]
        return {"available": True, "models": models, "recommended": rec, "url": base_url}
    except Exception:
        return {"available": False, "models": [], "recommended": "", "url": base_url}


def call_ollama(model: str, prompt: str, system: str = "", base_url: str = OLLAMA_DEFAULT_URL, timeout: float = 45.0) -> str | None:
    if not model or not any(h in base_url for h in ("127.0.0.1", "localhost", "::1")):
        return None
    payload = {
        "model": model,
        "prompt": prompt,
        "system": system,
        "stream": False,
        "options": {"temperature": 0.2},
    }
    try:
        req = urllib.request.Request(
            f"{base_url.rstrip('/')}/api/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        return (data.get("response") or "").strip() or None
    except Exception:
        return None


def extract_pdf_pages(pdf_path: Path, max_pages: int = 25) -> list[dict[str, Any]]:
    if not pdf_path.exists() or fitz is None:
        return []
    pages = []
    try:
        with fitz.open(str(pdf_path)) as doc:
            for i in range(min(max_pages, len(doc))):
                pages.append({"page": i + 1, "text": doc[i].get_text("text") or ""})
    except Exception:
        return []
    return pages


def get_learned_boosts(conn: sqlite3.Connection) -> dict[str, float]:
    boosts: dict[str, float] = {}
    rows = conn.execute("SELECT key, value, weight FROM agent_memory WHERE kind = 'keyword_boost'").fetchall()
    for r in rows:
        boosts[r["key"].lower()] = float(r["weight"] or 1.0)
    return boosts


def get_learned_rules(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, kind, key, value, weight, date_updated FROM agent_memory ORDER BY weight DESC, date_updated DESC LIMIT 50"
    ).fetchall()
    return [dict(r) for r in rows]


def get_recent_corrections(conn: sqlite3.Connection, limit: int = 6) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT command, response, correction
        FROM agent_feedback
        WHERE correction != '' OR rating = 1
        ORDER BY date_created DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def score_sentences(text: str, query_tokens: list[str], boosts: dict[str, float], top_k: int = 4) -> list[str]:
    sents = split_sentences(text)
    if not sents:
        return []
    doc_freq: Counter[str] = Counter()
    sent_tokens = [tokenize(s) for s in sents]
    for toks in sent_tokens:
        for t in set(toks):
            doc_freq[t] += 1
    n = max(len(sents), 1)
    qset = set(query_tokens)
    scored: list[tuple[float, int, str]] = []
    for idx, (s, toks) in enumerate(zip(sents, sent_tokens)):
        if not toks:
            continue
        score = 0.0
        for t in toks:
            idf = math.log(1 + n / (1 + doc_freq[t]))
            w = boosts.get(t, 1.0)
            if t in qset:
                score += idf * 2.8 * w
            else:
                score += idf * 0.12 * w
        # Slight preference for informative sentences with numbers or key academic verbs
        if re.search(r"\b(propose|find|show|demonstrate|evaluate|achieve|outperform|conclude|limit)\w*\b", s, re.I):
            score *= 1.25
        if re.search(r"\d+(\.\d+)?\s*(%|p\s*[<>=]|n\s*=|accuracy|f1|auc|rmse)", s, re.I):
            score *= 1.3
        # Avoid very front-matter email/copyright lines
        if "@" in s or "copyright" in s.lower() or "doi:" in s.lower():
            score *= 0.2
        scored.append((score / max(math.sqrt(len(toks)), 1.0), idx, s))
    scored.sort(key=lambda x: x[0], reverse=True)
    best = sorted(scored[:top_k], key=lambda x: x[1])
    return [x[2] for x in best]


def heuristic_extract_fields(paper: dict[str, Any], pages: list[dict[str, Any]], boosts: dict[str, float]) -> dict[str, str]:
    """Extract structured Literature Review Matrix fields offline from abstract + PDF text."""
    full_text = (paper.get("abstract") or "") + "\n\n" + "\n\n".join(
        f"[p.{pg['page']}] {pg['text']}" for pg in pages[:20]
    )
    if not full_text.strip():
        return {}

    def pick_by_patterns(patterns: list[str], extra_kw: list[str], max_sents: int = 2) -> str:
        candidates = []
        for pg in pages[:20]:
            for s in split_sentences(pg["text"]):
                if any(re.search(pat, s, re.I) for pat in patterns):
                    candidates.append((pg["page"], s))
        if not candidates and paper.get("abstract"):
            for s in split_sentences(paper["abstract"]):
                if any(re.search(pat, s, re.I) for pat in patterns):
                    candidates.append((0, s))
        if candidates:
            scored = []
            for pnum, s in candidates:
                toks = tokenize(s)
                sc = sum(boosts.get(t, 1.0) for t in toks) / max(math.sqrt(len(toks)), 1.0)
                if re.search(r"\d+(\.\d+)?", s):
                    sc *= 1.15
                scored.append((sc, pnum, s))
            scored.sort(key=lambda x: x[0], reverse=True)
            out = []
            for _, pnum, s in scored[:max_sents]:
                tag = f" [p.{pnum}]" if pnum else ""
                out.append(f"{s}{tag}")
            return " ".join(out)[:520]
        # Fallback TF-IDF sentence match
        best = score_sentences(full_text, extra_kw, boosts, top_k=1)
        return best[0][:400] if best else ""

    return {
        "research_question": pick_by_patterns(
            [r"\b(we investigate|research question|this paper (?:studies|examines|explores|addresses|proposes)|objective of this|aim of this|we ask whether)\b"],
            ["objective", "research", "question", "investigate", "propose", "goal"],
        ),
        "methodology": pick_by_patterns(
            [r"\b(method(?:ology)?|approach|we (?:use|apply|employ|train|design|conduct)|experiment(?:al)?|framework|model|architecture|randomized|regression|survey|systematic review|meta-analysis)\b"],
            ["method", "model", "framework", "approach", "experiment", "design"],
        ),
        "dataset_sample": pick_by_patterns(
            [r"\b(dataset|corpus|benchmark|sample of|participants|respondents|n\s*=\s*\d+|collected from|consisting of \d+|we evaluate on)\b"],
            ["dataset", "sample", "participants", "corpus", "benchmark"],
        ),
        "key_findings": pick_by_patterns(
            [r"\b(we find|results show|findings indicate|demonstrate that|outperform|significantly|our experiments show|conclude that|evidence suggests)\b"],
            ["findings", "results", "show", "demonstrate", "outperform", "significant"],
            max_sents=2,
        ),
        "metrics_results": pick_by_patterns(
            [r"(\d+(?:\.\d+)?\s*%|\bf1\b|\bauc\b|\baccuracy\b|\brmse\b|\bmae\b|\bbleu\b|p\s*[<>=]\s*0?\.\d+|effect size|confidence interval|r\^?2\s*=)"],
            ["accuracy", "score", "percent", "metric", "improvement"],
        ),
        "limitations": pick_by_patterns(
            [r"\b(limitation|caveat|future work|shortcoming|threat to validity|fails? to|does not capture|small sample|restricted to|generalizab)\b"],
            ["limitation", "future", "weakness", "constraint", "challenge"],
        ),
    }


def find_matching_papers(query: str, papers: list[dict[str, Any]], boosts: dict[str, float]) -> list[dict[str, Any]]:
    ql = (query or "").strip().lower()
    if not ql:
        return papers[:5]
    # Exact cite_key or id match
    exact = [p for p in papers if p.get("id", "").lower() == ql or p.get("cite_key", "").lower() == ql]
    if exact:
        return exact
    qtoks = tokenize(ql)
    scored = []
    for p in papers:
        hay = " ".join([
            p.get("title", ""), " ".join(p.get("authors", [])), p.get("venue", ""),
            p.get("year", ""), p.get("cite_key", ""), " ".join(p.get("tags", [])),
            p.get("abstract", ""), p.get("notes_md", ""), json.dumps(p.get("extraction", {})),
        ]).lower()
        sc = 0.0
        if ql in p.get("title", "").lower():
            sc += 15.0
        if ql in hay:
            sc += 6.0
        htoks = Counter(tokenize(hay))
        for t in qtoks:
            if htoks[t]:
                sc += (1.0 + math.log(htoks[t])) * boosts.get(t, 1.0)
        if sc > 0:
            scored.append((sc, p))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [x[1] for x in scored]


def get_agent_status(conn: sqlite3.Connection, cfg: dict[str, Any]) -> dict[str, Any]:
    ollama = detect_ollama(cfg.get("ollama_url") or OLLAMA_DEFAULT_URL)
    selected_model = cfg.get("agent_model") or "auto"
    if selected_model == "auto":
        active_engine = f"ollama:{ollama['recommended']}" if ollama["available"] and ollama["recommended"] else "citavex-offline-smart"
    elif selected_model == "citavex-offline-smart":
        active_engine = "citavex-offline-smart"
    elif ollama["available"] and selected_model in ollama["models"]:
        active_engine = f"ollama:{selected_model}"
    else:
        active_engine = "citavex-offline-smart"

    total_fb = conn.execute("SELECT COUNT(*) FROM agent_feedback").fetchone()[0]
    helpful = conn.execute("SELECT COUNT(*) FROM agent_feedback WHERE rating = 1").fetchone()[0]
    corrections = conn.execute("SELECT COUNT(*) FROM agent_feedback WHERE correction != ''").fetchone()[0]
    memories = conn.execute("SELECT COUNT(*) FROM agent_memory").fetchone()[0]
    convos = conn.execute("SELECT COUNT(*) FROM agent_conversations").fetchone()[0]
    helpful_rate = round((helpful / total_fb) * 100, 1) if total_fb else 0.0

    return {
        "active_engine": active_engine,
        "selected_model": selected_model,
        "offline_mode": bool(cfg.get("offline_mode", True)),
        "ollama": ollama,
        "learning": {
            "total_commands": convos,
            "total_feedback": total_fb,
            "helpful_count": helpful,
            "helpful_rate": helpful_rate,
            "corrections_learned": corrections,
            "memory_entries": memories,
        },
    }


def record_feedback(
    conn: sqlite3.Connection,
    conversation_id: str,
    rating: int,
    correction: str = "",
    domain_hint: str = "",
) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM agent_conversations WHERE id = ?", (conversation_id,)).fetchone()
    cmd = row["command"] if row else ""
    resp = row["response"] if row else ""
    fid = str(uuid.uuid4())[:8]
    ts = now_iso()
    conn.execute(
        """
        INSERT INTO agent_feedback (id, conversation_id, command, response, rating, correction, domain_hint, date_created)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (fid, conversation_id, cmd, resp, int(rating), (correction or "").strip(), (domain_hint or "").strip(), ts),
    )

    # Adaptive local learning: adjust keyword boost weights from thumbs-up / corrections
    learned_items = []
    if rating > 0:
        for tok in tokenize(cmd)[:6]:
            conn.execute(
                """
                INSERT INTO agent_memory (id, kind, key, value, weight, date_updated)
                VALUES (?, 'keyword_boost', ?, 'Reinforced from helpful feedback', 1.15, ?)
                ON CONFLICT(kind, key) DO UPDATE SET
                    weight = MIN(weight + 0.15, 3.0),
                    date_updated = excluded.date_updated
                """,
                (str(uuid.uuid4())[:8], tok, ts),
            )
            learned_items.append(tok)
    elif rating < 0:
        for tok in tokenize(cmd)[:4]:
            conn.execute(
                """
                INSERT INTO agent_memory (id, kind, key, value, weight, date_updated)
                VALUES (?, 'keyword_boost', ?, 'Downweighted from negative feedback', 0.9, ?)
                ON CONFLICT(kind, key) DO UPDATE SET
                    weight = MAX(weight - 0.1, 0.4),
                    date_updated = excluded.date_updated
                """,
                (str(uuid.uuid4())[:8], tok, ts),
            )

    if correction and correction.strip():
        key = (cmd[:60].strip() or f"correction-{fid}").lower()
        conn.execute(
            """
            INSERT INTO agent_memory (id, kind, key, value, weight, date_updated)
            VALUES (?, 'correction_rule', ?, ?, 2.0, ?)
            ON CONFLICT(kind, key) DO UPDATE SET
                value = excluded.value,
                weight = MIN(weight + 0.25, 4.0),
                date_updated = excluded.date_updated
            """,
            (str(uuid.uuid4())[:8], key, correction.strip(), ts),
        )
        learned_items.append("correction_rule")
        # Also boost important words appearing inside the user's correction
        for tok in tokenize(correction)[:8]:
            conn.execute(
                """
                INSERT INTO agent_memory (id, kind, key, value, weight, date_updated)
                VALUES (?, 'keyword_boost', ?, 'Learned from user correction', 1.25, ?)
                ON CONFLICT(kind, key) DO UPDATE SET
                    weight = MIN(weight + 0.2, 3.0),
                    date_updated = excluded.date_updated
                """,
                (str(uuid.uuid4())[:8], tok, ts),
            )

    conn.commit()
    return {"id": fid, "learned": learned_items, "status": "learned"}


def export_training_jsonl(conn: sqlite3.Connection) -> str:
    rows = conn.execute(
        "SELECT command, response, rating, correction, domain_hint, date_created FROM agent_feedback ORDER BY date_created DESC"
    ).fetchall()
    lines = []
    for r in rows:
        target = r["correction"].strip() if r["correction"] and r["correction"].strip() else (r["response"] if r["rating"] > 0 else "")
        if not target:
            continue
        item = {
            "messages": [
                {"role": "system", "content": "You are Citavex, an accurate local academic research assistant. Never fabricate citations."},
                {"role": "user", "content": r["command"]},
                {"role": "assistant", "content": target},
            ],
            "metadata": {"rating": r["rating"], "domain": r["domain_hint"], "date": r["date_created"]},
        }
        lines.append(json.dumps(item, ensure_ascii=False))
    return "\n".join(lines)


def execute_command(
    command: str,
    conn: sqlite3.Connection,
    cfg: dict[str, Any],
    lib_root: Path,
    papers: list[dict[str, Any]],
    helpers: dict[str, Callable[..., Any]],
) -> dict[str, Any]:
    """Execute a natural-language command completely locally (optional local Ollama boost)."""
    cmd = (command or "").strip()
    cl = cmd.lower()
    boosts = get_learned_boosts(conn)
    status = get_agent_status(conn, cfg)
    use_ollama = status["active_engine"].startswith("ollama:")
    ollama_model = status["active_engine"].split(":", 1)[1] if use_ollama else ""
    actions: list[str] = []
    answer = ""

    def _ask_ollama_if_enabled(prompt: str, fallback: str) -> str:
        if not use_ollama:
            return fallback
        corrs = get_recent_corrections(conn, limit=5)
        rules = [r for r in get_learned_rules(conn) if r["kind"] in ("correction_rule", "preference")][:6]
        sys_parts = [
            "You are Citavex, a concise, accurate local academic research assistant.",
            "Only cite papers and facts explicitly provided in context. Never fabricate DOIs, quotes, or numbers.",
        ]
        if rules:
            sys_parts.append("User-taught preferences & corrections:\n" + "\n".join(f"- {r['value']}" for r in rules))
        if corrs:
            sys_parts.append("Recent helpful examples:\n" + "\n".join(f"Q: {c['command']}\nA: {(c['correction'] or c['response'])[:240]}" for c in corrs[:3]))
        out = call_ollama(ollama_model, prompt, "\n\n".join(sys_parts), cfg.get("ollama_url") or OLLAMA_DEFAULT_URL)
        return out or fallback

    # 1. Help / Capabilities
    if cl in ("help", "?", "commands", "what can you do"):
        answer = (
            "### Citavex Local AI Copilot Commands\n"
            "- **Search & Q&A**: `find papers about <topic>`, `what do my papers say about <question>`\n"
            "- **Summarize**: `summarize <title or cite key>`\n"
            "- **Extract Matrix Data**: `extract data from <paper>` or `extract all unread`\n"
            "- **Draft Literature Review**: `draft literature review` (saves to `library\\reviews\\`)\n"
            "- **Organize**: `tag <paper> as tag1, tag2`, `mark <paper> as read`, `star <paper>`, `create collection <name>`\n"
            "- **Cite**: `cite <paper> in apa|ieee|mla|chicago|harvard|bibtex`\n"
            "- **Domain Alerts**: `add alert for <domain>`, `list alerts`, `check new papers` *(only hits internet when you ask!)*\n"
            "- **Feedback**: Click 👍/👎 or write a correction below any answer to improve future ranking, extraction, and local Ollama prompts."
        )

    # 2. Library stats
    elif cl in ("stats", "status", "overview"):
        total = len(papers)
        unread = sum(1 for p in papers if p.get("status") == "unread")
        reading = sum(1 for p in papers if p.get("status") == "reading")
        read_c = sum(1 for p in papers if p.get("status") == "read")
        extracted = sum(1 for p in papers if any((p.get("extraction") or {}).values()))
        answer = (
            f"**Citavex Status**\n"
            f"- Engine: `{status['active_engine']}`\n"
            f"- Mode: **{'Offline (Zero internet)' if status['offline_mode'] else 'Manual Online Allowed'}**\n"
            f"- Papers: **{total}** total ({unread} unread, {reading} reading, {read_c} read)\n"
            f"- Matrix Extracted: **{extracted}/{total}** papers\n"
            f"- Learning Memory: **{status['learning']['memory_entries']}** rules/weights, **{status['learning']['corrections_learned']}** user corrections"
        )

    # 3. Create collection
    elif re.match(r"^(?:create|new|add)\s+collection\s+(.+)$", cmd, re.I):
        cname = re.match(r"^(?:create|new|add)\s+collection\s+(.+)$", cmd, re.I).group(1).strip().strip('"\'')
        helpers["create_collection"](cname)
        actions.append(f"Created collection '{cname}'")
        answer = f"Created collection **{cname}**."

    # 4. Tag paper
    elif re.match(r"^tag\s+(.+?)\s+(?:as|with)\s+(.+)$", cmd, re.I):
        m = re.match(r"^tag\s+(.+?)\s+(?:as|with)\s+(.+)$", cmd, re.I)
        hits = find_matching_papers(m.group(1), papers, boosts)
        if not hits:
            answer = f"I couldn't find a paper matching **{m.group(1)}**."
        else:
            p = hits[0]
            new_tags = [t.strip() for t in re.split(r"[,;]+", m.group(2)) if t.strip()]
            merged = sorted(set((p.get("tags") or []) + new_tags))
            helpers["update_paper"](p["id"], {"tags": merged})
            actions.append(f"Tagged {p['cite_key']} -> {', '.join(merged)}")
            answer = f"Updated tags for **{p['title']}**: {', '.join(f'`{t}`' for t in merged)}."

    # 5. Mark status / star
    elif re.match(r"^(?:mark|set)\s+(.+?)\s+(?:as\s+)?(read|unread|reading)$", cmd, re.I):
        m = re.match(r"^(?:mark|set)\s+(.+?)\s+(?:as\s+)?(read|unread|reading)$", cmd, re.I)
        hits = find_matching_papers(m.group(1), papers, boosts)
        if not hits:
            answer = f"No paper matched **{m.group(1)}**."
        else:
            p = hits[0]
            st = m.group(2).lower()
            helpers["update_paper"](p["id"], {"status": st})
            actions.append(f"Set {p['cite_key']} status = {st}")
            answer = f"Marked **{p['title']}** as **{st}**."

    elif re.match(r"^star\s+(.+)$", cmd, re.I):
        q = re.match(r"^star\s+(.+)$", cmd, re.I).group(1).strip()
        hits = find_matching_papers(q, papers, boosts)
        if not hits:
            answer = f"No paper matched **{q}**."
        else:
            p = hits[0]
            helpers["update_paper"](p["id"], {"starred": True})
            actions.append(f"Starred {p['cite_key']}")
            answer = f"Added **{p['title']}** to Favorites ★."

    # 6. Cite command
    elif re.match(r"^cite\s+(.+?)(?:\s+(?:in|as)\s+(apa|ieee|mla|chicago|harvard|bibtex|ris))?$", cmd, re.I):
        m = re.match(r"^cite\s+(.+?)(?:\s+(?:in|as)\s+(apa|ieee|mla|chicago|harvard|bibtex|ris))?$", cmd, re.I)
        hits = find_matching_papers(m.group(1), papers, boosts)
        style = (m.group(2) or cfg.get("default_citation_style") or "apa").lower()
        if not hits:
            answer = f"No paper matched **{m.group(1)}**."
        else:
            p = hits[0]
            formatted = helpers["format_paper"](p, style)
            answer = f"**{style.upper()} Citation for _{p['title']}_**\n\n{formatted}"

    # 7. Extract structured data (single or all unread)
    elif re.match(r"^extract\s+(?:data\s+from\s+|matrix\s+for\s+)?(.+)$", cmd, re.I):
        target = re.match(r"^extract\s+(?:data\s+from\s+|matrix\s+for\s+)?(.+)$", cmd, re.I).group(1).strip()
        if target.lower() in ("all", "all unread", "all papers", "unread"):
            targets = [p for p in papers if p.get("pdf_filename") and (target.lower() not in ("all unread", "unread") or p.get("status") == "unread")]
        else:
            targets = find_matching_papers(target, papers, boosts)[:1]
        if not targets:
            answer = "No matching papers with PDFs found to extract from. Upload a PDF first!"
        else:
            done_lines = []
            for p in targets[:10]:
                pdf_path = lib_root / "pdfs" / p["pdf_filename"]
                pages = extract_pdf_pages(pdf_path)
                ext = heuristic_extract_fields(p, pages, boosts)
                if ext:
                    helpers["update_paper"](p["id"], {"extraction": ext})
                    actions.append(f"Extracted {len([v for v in ext.values() if v])} fields for {p['cite_key']}")
                    done_lines.append(f"- **{p['title']}** (`{p['cite_key']}`): " + ", ".join(k for k, v in ext.items() if v))
                else:
                    done_lines.append(f"- **{p['title']}**: No extractable text found.")
            answer = "### Literature Matrix Extraction Complete\n" + "\n".join(done_lines) + "\n\nOpen the **Literature Matrix** tab to review or refine these fields."

    # 8. Summarize paper
    elif re.match(r"^(?:summarize|summary|read|explain)\s+(.+)$", cmd, re.I):
        q = re.match(r"^(?:summarize|summary|read|explain)\s+(.+)$", cmd, re.I).group(1).strip()
        hits = find_matching_papers(q, papers, boosts)
        if not hits:
            answer = f"No paper matched **{q}**. Try `find papers about <topic>`."
        else:
            p = hits[0]
            pages = extract_pdf_pages(lib_root / "pdfs" / p["pdf_filename"]) if p.get("pdf_filename") else []
            raw_text = (p.get("abstract") or "") + "\n" + "\n".join(pg["text"] for pg in pages[:8])
            key_sents = score_sentences(raw_text, tokenize(p.get("title", "")), boosts, top_k=5)
            ext = heuristic_extract_fields(p, pages, boosts) if pages else (p.get("extraction") or {})
            fallback = (
                f"### Summary: {p['title']}\n"
                f"**Authors:** {', '.join(p.get('authors') or ['Unknown'])} ({p.get('year') or 'n.d.'})  \n"
                f"**Venue:** {p.get('venue') or 'Unspecified'}\n\n"
                f"**Key Takeaways**\n" + ("\n".join(f"- {s}" for s in key_sents) if key_sents else (p.get("abstract") or "No abstract/PDF text available.")) +
                (f"\n\n**Quick Extraction**\n- **Methodology:** {ext.get('methodology') or '—'}\n- **Key Findings:** {ext.get('key_findings') or '—'}\n- **Limitations:** {ext.get('limitations') or '—'}" if ext else "")
            )
            if use_ollama and raw_text.strip():
                answer = _ask_ollama_if_enabled(
                    f"Summarize this paper clearly with Research Question, Methodology, Key Findings, and Limitations.\n\nTitle: {p['title']}\nAuthors: {', '.join(p.get('authors', []))}\nText:\n{raw_text[:6000]}",
                    fallback,
                )
            else:
                answer = fallback

    # 9. Draft Literature Review
    elif "literature review" in cl or "draft review" in cl or "synthesize" in cl:
        if not papers:
            answer = "Your library is empty. Import PDFs or BibTeX entries first, then run `draft literature review`."
        else:
            lines = [
                f"# Literature Review Synthesis ({len(papers)} Papers)",
                "",
                f"_Generated offline by Citavex Copilot on {now_iso()}_",
                "",
                "## 1. Corpus Overview",
                "",
                "| Cite Key | Paper | Year | Methodology | Key Findings |",
                "|---|---|---|---|---|",
            ]
            for p in papers:
                ext = p.get("extraction") or {}
                c = lambda v: str(v or "—").replace("|", "/").replace("\n", " ")[:140]
                lines.append(f"| `{p.get('cite_key','')}` | {c(p.get('title'))} | {c(p.get('year'))} | {c(ext.get('methodology'))} | {c(ext.get('key_findings') or p.get('abstract'))} |")
            lines += ["", "## 2. Thematic Highlights & Gaps", ""]
            for p in papers[:12]:
                ext = p.get("extraction") or {}
                lines.append(f"### {p.get('title')} (`{p.get('cite_key')}`, {p.get('year') or 'n.d.'})")
                if ext.get("key_findings"):
                    lines.append(f"- **Findings:** {ext['key_findings']}")
                elif p.get("abstract"):
                    lines.append(f"- **Abstract highlight:** {p['abstract'][:320]}")
                if ext.get("limitations"):
                    lines.append(f"- **Gap / Limitation:** {ext['limitations']}")
                lines.append("")
            draft = "\n".join(lines)
            out_name = f"citavex_lit_review_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"
            out_path = lib_root / "reviews" / out_name
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(draft, encoding="utf-8")
            actions.append(f"Saved draft to library\\reviews\\{out_name}")
            answer = f"Drafted a grounded literature review across **{len(papers)} papers** and saved it to **`library\\reviews\\{out_name}`**.\n\nOpen **Reviews & Skills** to edit or expand it."

    # 10. Domain Alert commands
    elif re.match(r"^add\s+alert\s+(?:for\s+)?(.+)$", cmd, re.I):
        topic = re.match(r"^add\s+alert\s+(?:for\s+)?(.+)$", cmd, re.I).group(1).strip()
        helpers["create_alert"](topic, topic)
        actions.append(f"Created domain alert for '{topic}'")
        answer = f"Added domain alert for **{topic}**. Click **Check New Papers** in the **Domain Alerts** tab whenever you want to fetch updates (zero internet used otherwise)."

    elif cl in ("list alerts", "alerts", "show alerts"):
        alerts = helpers["list_alerts"]()
        if not alerts:
            answer = "No domain alerts configured yet. Add one in the **Domain Alerts** tab or type `add alert for <your topic>`."
        else:
            answer = "### Watched Research Domains\n" + "\n".join(
                f"- **{a['name']}** — keywords: `{a['keywords']}` ({a['unread_count']} unread)" for a in alerts
            )

    elif cl in ("check new papers", "check alerts", "check updates"):
        if status["offline_mode"]:
            answer = "Citavex is currently in **Offline Mode**. To fetch newly published papers, switch to **Manual Online** or click **Check Now** inside the **Domain Alerts** tab."
        else:
            res = helpers["check_alerts"]()
            actions.append(f"Checked alerts: {res['new_count']} new paper(s)")
            answer = f"Checked **{res['checked_domains']}** domain(s) and found **{res['new_count']}** new paper(s)! Open **Domain Alerts** to review and save them."

    # 11. Default: Grounded Search / Q&A across local papers + PDFs
    else:
        hits = find_matching_papers(cmd, papers, boosts)[:5]
        if not hits:
            answer = (
                f"I searched your local library for **\"{cmd}\"** and found no matching papers yet.\n\n"
                "Try `help` to see all commands, or upload PDFs / import BibTeX in the **Library** tab."
            )
        else:
            qtoks = tokenize(cmd)
            snippets = []
            context_blocks = []
            for p in hits:
                pages = extract_pdf_pages(lib_root / "pdfs" / p["pdf_filename"], max_pages=10) if p.get("pdf_filename") else []
                txt = (p.get("abstract") or "") + " " + " ".join(pg["text"] for pg in pages[:6])
                best = score_sentences(txt, qtoks, boosts, top_k=2)
                snip = " ".join(best) if best else (p.get("abstract") or "")[:240]
                snippets.append(f"- **{p['title']}** ({p.get('year') or 'n.d.'}, `{p.get('cite_key')}`)\n  {snip or 'No text preview yet.'}")
                context_blocks.append(f"[{p.get('cite_key')}] {p['title']} ({p.get('year')}): {snip}")
            fallback = f"### Top Local Matches for \"{cmd}\"\n\n" + "\n".join(snippets)
            if use_ollama and context_blocks:
                answer = _ask_ollama_if_enabled(
                    f"Question/command: {cmd}\n\nUse ONLY these local library papers and cite by [cite_key]:\n" + "\n".join(context_blocks),
                    fallback,
                )
            else:
                answer = fallback

    # Save turn to conversation history
    cid = str(uuid.uuid4())[:8]
    ts = now_iso()
    conn.execute(
        """
        INSERT INTO agent_conversations (id, command, response, engine, actions_json, date_created)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (cid, cmd, answer, status["active_engine"], json.dumps(actions, ensure_ascii=False), ts),
    )
    conn.commit()
    return {
        "id": cid,
        "command": cmd,
        "response": answer,
        "engine": status["active_engine"],
        "actions": actions,
        "date_created": ts,
    }
