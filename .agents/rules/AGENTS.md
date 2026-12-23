# Academic Research & Reference Manager Workspace Rules

This workspace (`D:\Antigravity`) hosts **Citavex**, a local + Drive-syncable Mendeley-style reference manager, plus curated academic research skills.

## Directory Conventions
- `library\inbox\` — Watched drop folder for incoming PDFs.
- `library\pdfs\` — Canonical PDF storage (or the user's configured Google Drive / OneDrive path in `data\config.json`).
- `library\notes\` — Per-paper Markdown reading notes and highlights.
- `library\reviews\` — Save all synthesized literature reviews, systematic review tables, and referee reports here.
- `library\exports\` — BibTeX (`.bib`), RIS (`.ris`), CSV matrix, Markdown matrix, and formatted bibliography outputs.
- `data\library.sqlite` — Local SQLite catalog (never move the live `.sqlite` file into a cloud sync folder).
- `skill-repos\` — Untouched upstream git clones (`academic-research-skills`, `lcrawfurd-claude-skills`, `agent-research-skills`).
- `.agents\skills\` — Active Antigravity skills discovered automatically when this folder is open.
- `.venv\` — Dedicated Python 3.12 environment (`pymupdf`, `pymupdf4llm`, `pypdf`, `requests`, `numpy`, `tabulate`).

## Research Integrity Rules
- **Verify every citation**: Never fabricate DOIs, venues, authors, quotes, or quantitative results.
- **Anchor every claim**: When reading PDFs from `library\pdfs\`, cite page numbers (`p. X`) and note `[NOT REPORTED]` when data is missing.
- **Prefer verified metadata**: Cross-check bibliographic details against Crossref, OpenAlex, or arXiv before finalizing `.bib`/`.ris` exports.
