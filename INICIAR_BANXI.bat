@echo off
cd /d "%~dp0"
".\.venv\Scripts\python.exe" -m streamlit run app.py
if errorlevel 1 echo BANXI se cerró con un error.
pause
