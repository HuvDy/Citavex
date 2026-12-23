# Citavex — Free, Offline-First Academic Reference Manager & Literature Review Studio

[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![Offline First](https://img.shields.io/badge/mode-offline%20first-success.svg)](#offline-first-guarantee)

**Citavex** is a free, open-source, Mendeley-inspired reference manager, PDF reader, literature review matrix studio, **local AI copilot with continuous feedback learning**, and **on-demand domain alert tracker** — completely independent of the internet by default.

---

## Features

- **Mendeley-Style 3-Pane Library**: Organize papers with **Collections** (many-to-many, zero duplicate PDFs), **Tags**, **Unread / Reading / Read / Favorites**, searchable/sortable table, and drag-and-drop PDF upload.
- **Watched Inbox Folder**: Drop PDFs into `library/inbox/` — Citavex automatically imports, deduplicates (SHA-256), and extracts text, title, abstract, DOI, and arXiv IDs offline via PyMuPDF.
- **Built-in PDF Reader & Notebook**: Read PDFs side-by-side with page-linked highlights and notes. Every paper auto-syncs a clean Markdown note inside `library/notes/`.
- **Literature Review Data Matrix**: Inline-editable extraction table (*Research Question, Methodology, Dataset/Sample, Key Findings, Metrics, Limitations, Relevance*) with one-click export to **Excel CSV** and **Markdown tables**.
- **Citations & Exports**: Formatted **APA 7, IEEE, MLA 9, Chicago, Harvard**, **BibTeX (`.bib`)**, and **RIS (`.ris`)**. Import existing `.bib`/`.ris` libraries directly.
- **Local Disk or Cloud Drive Sync**: Switch `library_root` in **Settings** to any Google Drive, OneDrive, or Dropbox desktop sync folder. PDFs, notes, reviews, exports, and a portable `library_index.json` sync safely while `data/library.sqlite` stays local to avoid corruption.
- **Local AI Copilot (100% Offline)**:
  - Press **`Ctrl+K`** anywhere (or open the **AI Copilot** tab) to run commands:
    - `summarize <paper>`
    - `extract data from <paper>` or `extract all unread`
    - `draft literature review`
    - `tag <paper> as llm, survey` / `mark <paper> as read` / `star <paper>`
    - `cite <paper> in apa|ieee|mla|chicago|harvard|bibtex`
    - `add alert for <topic>` / `list alerts` / `check new papers`
  - **Automatic Model Selection**: Runs out-of-the-box with the built-in zero-dependency **Offline Smart Engine** (TF-IDF semantic search, extractive summarization, heuristic matrix extraction). If you install **[Ollama](https://ollama.com/)** locally (`http://127.0.0.1:11434`), Citavex auto-detects installed models and lets you switch to the smoothest one (`qwen2.5`, `llama3.2`, `mistral`, `gemma2`, etc.).
  - **Improves As You Work**: Use **👍 Helpful**, **👎 Needs fix**, or **Teach Correction** on any reply. Citavex stores feedback locally in SQLite, reinforces domain keyword weights, saves extraction rules, injects learned preferences into local Ollama prompts, and exports **`citavex_training_data.jsonl`** for fine-tuning.
- **On-Demand Domain Alerts & Journal Notifications**:
  - Watch topics, keywords, journals/venues, or custom RSS/Atom feeds across **arXiv**, **OpenAlex**, and **Crossref**.
  - **Zero background internet calls**: Citavex only checks for new papers when **you** click **Check Now (Uses Internet)**.
  - Deduplicates against saved papers and supports one-click **Save to Library** + optional Windows desktop toast alerts.
- **29 Bundled Academic AI Agent Skills (`.agents/skills/`)**: Works natively with Antigravity / agentic coding tools for deep literature reviews, systematic screening, multi-perspective peer review, citation verification, and writing.

---

## Offline-First Guarantee

- **Offline Mode is ON by default.** No external CDNs, no external web fonts, no telemetry, no background polling.
- Outbound internet is **only** used when you explicitly click:
  1. **Check Now (Uses Internet)** in the **Alerts** tab, or
  2. **Fetch DOI/Meta** / **Lookup** for a paper.

---

## Quick Start (Free One-Click Install)

### Windows
1. Download or clone this repository.
2. Double-click **`setup.bat`** (creates `.venv`, installs `pymupdf`, `pypdf`, `requests`, creates folders, and opens `http://127.0.0.1:8765`).
3. On subsequent runs, double-click **`Start-Citavex.bat`** (or `Start-Citavex.ps1`).

### macOS / Linux
```bash
chmod +x setup.sh
./setup.sh
```

### Optional: Add a Stronger Local LLM (Ollama)
Citavex works completely offline without Ollama. If you want conversational synthesis from a local LLM:
1. Install [Ollama](https://ollama.com/)
2. Run e.g. `ollama pull qwen2.5:7b` or `ollama pull llama3.2:3b`
3. In Citavex → **AI Copilot** → **Refresh Models** (auto-selected!).

---

## Folder Structure

```text
Citavex/
├── setup.bat / setup.sh        # One-click free installers
├── Start-Citavex.bat / .ps1    # Launchers
├── requirements.txt            # Minimal Python dependencies
├── pyproject.toml              # Package metadata
├── LICENSE                     # MIT License (free to use & share)
├── app/
│   ├── server.py               # Local HTTP + SQLite backend
│   ├── agent.py                # Offline AI Copilot + learning engine
│   ├── alerts.py               # On-demand Domain Alerts & RSS watcher
│   └── static/                 # Zero-CDN HTML/CSS/JS interface
├── .agents/
│   ├── rules/AGENTS.md         # Research integrity & layout rules
│   └── skills/                 # 29 academic research skills
├── data/                       # Created locally (ignored by Git)
└── library/                    # PDFs, inbox, notes, reviews, exports (ignored by Git)
```

---

## Credits & Bundled Skills

Citavex packages adapted versions of the following open-source academic research skill suites in `.agents/skills/`:
- [`Imbad0202/academic-research-skills`](https://github.com/Imbad0202/academic-research-skills)
- [`lcrawfurd/claude-skills`](https://github.com/lcrawfurd/claude-skills)
- [`lingzhi227/agent-research-skills`](https://github.com/lingzhi227/agent-research-skills)

Please respect each upstream repository's license when redistributing.

---

## License

MIT License — free for anyone to download, use, customize, and share as their personal research paper manager.
