@echo off
rem Starts collector A and restarts it automatically if it stops (Windows, no Docker).
rem Double-click this file. Keep the window open. Assumes the virtual env at ..\.venv (one level above the repo).
cd /d "%~dp0.."
if "%DATABASE_URL%"=="" set DATABASE_URL=postgresql://citibike:citibike@localhost:5432/citibike
:loop
"..\.venv\Scripts\python.exe" -m collector.run
echo Collector stopped at %date% %time%, restarting in 30 seconds...
timeout /t 30 /nobreak >nul
goto loop
