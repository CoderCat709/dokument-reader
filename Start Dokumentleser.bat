@echo off
cd /d "%~dp0"
python -m pip install --quiet pypdf python-docx cryptography
python docscan.py
if errorlevel 1 pause
