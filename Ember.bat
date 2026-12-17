@echo off
REM Ember visible launcher — keeps a console attached so errors are readable.
cd /d "%~dp0"
".venv\Scripts\python.exe" main.py %*
if errorlevel 1 pause
