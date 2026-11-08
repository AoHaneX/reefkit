@echo off
rem Double-click: start ReefKit from the sources with the real profile (%LOCALAPPDATA%\ReefKit), no console.
rem To test without touching the real profile, use Tester-ReefKit.bat instead.
setlocal DisableDelayedExpansion
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
    echo Environnement Python introuvable dans le dossier .venv.
    echo Lancez une fois Tester-ReefKit.bat : il le cree et installe les dependances.
    pause
    exit /b 1
)
if not exist "%~dp0src\reefkit_launcher\__main__.py" (
    echo Les fichiers sources de ReefKit sont introuvables.
    echo Placez ce fichier a la racine du projet ReefKit.
    pause
    exit /b 1
)
rem Sources first: still works after the project folder is renamed (stale editable install).
set "PYTHONPATH=%~dp0src"
set "REEFKIT_HOME="
set "REEFKIT_SANDBOX_SYSTEM="
start "" /D "%~dp0" "%~dp0.venv\Scripts\pythonw.exe" -m reefkit_launcher %*
endlocal
