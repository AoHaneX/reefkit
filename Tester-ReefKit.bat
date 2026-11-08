@echo off
rem Double-click: start ReefKit from the sources in a local sandbox (.sandbox\), real profile untouched.
rem Options are passed through, e.g. Tester-ReefKit.bat -Fresh   or   Tester-ReefKit.bat -SimulateUpdate shrimpit
setlocal DisableDelayedExpansion
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\run_local.ps1" %*
if errorlevel 1 pause
endlocal
