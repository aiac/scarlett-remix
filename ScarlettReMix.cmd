@echo off
rem Start Scarlett ReMix in the background (tray icon, no console window).
rem Use start.cmd instead to see the log in a console.
cd /d "%~dp0"
start "" pythonw "%~dp0server.py" %*
