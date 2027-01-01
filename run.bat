@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe py -3.12 -m venv .venv
if errorlevel 1 goto fail
.venv\Scripts\python.exe -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto fail
if not exist .env copy .env.example .env >nul && notepad .env
set LOCAL=1
.venv\Scripts\python.exe -m streamlit run app.py --server.address localhost --browser.gatherUsageStats false
:fail
pause
