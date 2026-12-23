#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

echo "============================================"
echo "  Citavex — Free Offline Reference Manager"
echo "============================================"

if [ ! -d ".venv" ]; then
  echo "[1/3] Creating local Python virtual environment..."
  python3 -m venv .venv
fi

echo "[2/3] Installing dependencies..."
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt

echo "[3/3] Creating library folders..."
mkdir -p data library/inbox library/pdfs library/notes library/reviews library/exports

echo "Launching Citavex at http://127.0.0.1:8765 ..."
(sleep 1 && (open http://127.0.0.1:8765 2>/dev/null || xdg-open http://127.0.0.1:8765 2>/dev/null || true)) &
exec .venv/bin/python app/server.py
