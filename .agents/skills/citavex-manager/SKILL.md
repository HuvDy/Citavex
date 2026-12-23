---
name: citavex-manager
description: >-
  Manage, read, analyze, annotate, extract structured literature-review data from,
  and export papers stored in the local Citavex Mendeley-style reference manager
  in D:\Antigravity. Use when the user asks to analyze saved PDFs, fill the literature
  review matrix, write reading notes, add annotations, generate BibTeX/RIS/APA
  citations, or synthesize a literature review from their saved library.
source: citavex-local
---

# Citavex Reference Library Manager

This skill connects Antigravity directly to the user's local (or Google Drive synced) Mendeley-style reference library in `D:\Antigravity`.

## Key Locations

- **Config**: `D:\Antigravity\data\config.json` (contains `library_root`, which may point to `D:\Antigravity\library` or a Google Drive / OneDrive sync folder)
- **SQLite Database**: `D:\Antigravity\data\library.sqlite`
- **Python Environment (with PyMuPDF, pypdf, requests)**: `D:\Antigravity\.venv\Scripts\python.exe`
- **Inside `<library_root>`**:
  - `inbox\` — Watched folder for new PDFs
  - `pdfs\` — Stored, SHA-256 deduplicated PDF files
  - `notes\` — Auto-synced Markdown reading notes & highlights per paper
  - `reviews\` — Generated Literature Reviews & peer-review reports
  - `exports\` — Exported `.bib`, `.ris`, `.csv`, `.md`, and formatted bibliographies
  - `library_index.json` — Portable Drive-sync-safe catalog of all papers and collections

## Common Workflows

### 1. List Papers & Collections in the Library
Run Python using `D:\Antigravity\.venv\Scripts\python.exe` to query `D:\Antigravity\data\library.sqlite` (tables: `papers`, `collections`, `paper_collections`, `annotations`), or read `<library_root>\library_index.json`.

### 2. Read & Analyze a Saved Paper PDF
Use `fitz` / `pymupdf` from `D:\Antigravity\.venv\Scripts\python.exe` to extract text page-by-page from `<library_root>\pdfs\<pdf_filename>`.
Always preserve page numbers (`[p. X]`) when quoting or attributing claims!

### 3. Write Extracted Data Back Into the Literature Review Matrix
Update `papers.extraction_json` in `D:\Antigravity\data\library.sqlite` (or call `PUT http://127.0.0.1:8765/api/papers/<id>` if the server is running) with the standardized keys:
- `research_question`: Core research question or objective
- `methodology`: Study design, method, model, or identification strategy
- `dataset_sample`: Dataset, corpus, geography, or sample size
- `key_findings`: Primary empirical/theoretical findings (with page refs)
- `metrics_results`: Key numbers, effect sizes, accuracy, p-values, CIs
- `limitations`: Author-stated & reviewer-identified limitations / gaps
- `relevance`: How this paper connects to the user's research question

### 4. Add Page-Referenced Annotations / Highlights
Insert into `annotations` (`id`, `paper_id`, `page_num`, `kind` = `highlight`|`finding`|`note`, `color`, `quote`, `note`, `date_created`) or `POST http://127.0.0.1:8765/api/papers/<id>/annotations`.

### 5. Write a Literature Review & Sync Exports
- Save synthesized literature reviews as Markdown files inside `<library_root>\reviews\<topic>_review.md`.
- Combine with `deep-research`, `literature-review`, `paper-review`, `academic-paper-reviewer`, and `citation-management` skills for deep critique and verified citations.
- Regenerate exports via the Citavex web app or `/api/export/bibtex`, `/api/export/ris`, `/api/export/csv`, and `/api/export/markdown-matrix`.

## Citation Integrity Rule
Never invent DOIs, authors, page numbers, sample sizes, or findings. Verify every claim directly against the PDF text in `<library_root>\pdfs\` or bibliographic APIs (Crossref, OpenAlex, arXiv). Flag missing information as `[NOT REPORTED IN PAPER]`.
