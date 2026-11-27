@echo off
rem Build dist\ScarlettReMix.exe (one file, no console) with PyInstaller.
rem   py -m pip install pyinstaller
cd /d "%~dp0"
py -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name ScarlettReMix ^
  --icon assets\scarlett.ico ^
  --add-data "web;web" ^
  --exclude-module tkinter --exclude-module unittest --exclude-module pydoc ^
  server.py
if errorlevel 1 exit /b 1
echo.
echo Built: %~dp0dist\ScarlettReMix.exe
