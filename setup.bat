@echo off
setlocal
title Citavex Setup
echo ============================================
echo   Citavex — Free Offline Reference Manager
echo ============================================
echo.

cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Creating local Python virtual environment...
    where py >nul 2>nul
    if %errorlevel%==0 (
        py -3 -m venv .venv
    ) else (
        python -m venv .venv
    )
    if errorlevel 1 (
        echo ERROR: Python 3.10+ not found. Please install Python from https://python.org
        pause
        exit /b 1
    )
)

echo [2/3] Installing required packages (pymupdf, pypdf, requests)...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt

echo [3/3] Creating library folders...
for %%D in (data library\inbox library\pdfs library\notes library\reviews library\exports) do (
    if not exist "%%D" mkdir "%%D"
)

echo.
echo Setup complete! Launching Citavex at http://127.0.0.1:8765 ...
start "" http://127.0.0.1:8765
".venv\Scripts\python.exe" "app\server.py"
pause
