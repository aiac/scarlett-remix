@echo off
rem Scarlett ReMix - web control for Scarlett 18i20 1st Gen
rem   start.cmd          real device
rem   start.cmd --sim    simulated device
cd /d "%~dp0"
python server.py %*
pause
