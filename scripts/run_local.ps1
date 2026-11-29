<#
.SYNOPSIS
    Lance ReefKit en local dans un bac à sable (.sandbox\), sans toucher au vrai profil %LOCALAPPDATA%\ReefKit.
.DESCRIPTION
    Les réglages, le cache, les journaux et les applications installées par ReefKit vont dans le bac à sable.
    Le bac à sable est isolé : les applications déjà installées sur le PC sont reconnues en lecture seule (lancement
    possible ; une mise à jour installe une copie séparée dans le bac à sable ; jamais de désinstallation). -WithSystemApps les fait détecter (scénarios
    de détection et de mise à jour par l'installeur) : les lancer ou les mettre à jour agit alors sur la vraie
    installation. L'option « Lancer au démarrage » écrit la vraie entrée HKCU\...\Run : la désactiver avant de
    quitter.
.EXAMPLE
    .\scripts\run_local.ps1                            # depuis les sources
.EXAMPLE
    .\scripts\run_local.ps1 -Fresh                     # repart d'un bac à sable vide
.EXAMPLE
    .\scripts\run_local.ps1 -SimulateUpdate shrimpit   # fait croire qu'une ancienne version est installée
.EXAMPLE
    .\scripts\run_local.ps1 -Exe                       # lance la build dist\ReefKit\ReefKit.exe
.EXAMPLE
    .\scripts\run_local.ps1 -Minimized                 # démarre dans la zone de notification
.EXAMPLE
    .\scripts\run_local.ps1 -WithSystemApps            # détecte aussi les vraies installations du PC
#>
param(
    [switch]$Fresh,
    [string]$SimulateUpdate = "",
    [switch]$Exe,
    [switch]$Minimized,
    [switch]$WithSystemApps,
    [string]$Sandbox = ""
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
if (-not $Sandbox) { $Sandbox = Join-Path $Root ".sandbox" }
$Sandbox = [System.IO.Path]::GetFullPath($Sandbox)
$Marker = Join-Path $Sandbox ".reefkit-sandbox"
$Python = Join-Path $Root ".venv\Scripts\python.exe"

# Python environment: created on first use, repaired when the editable install points elsewhere
# (for example after the project folder was renamed).
if (-not (Test-Path $Python)) {
    Write-Host "Création de l'environnement Python (.venv)..."
    & py -3.13 -m venv (Join-Path $Root ".venv")
    if ($LASTEXITCODE -ne 0) { throw "Impossible de créer .venv : installer Python 3.13 (py -3.13)." }
}
$Installed = & $Python -c "import importlib.util; print(importlib.util.find_spec('reefkit_launcher') is not None)"
if ("$Installed".Trim() -ne "True") {
    Write-Host "Installation de ReefKit dans .venv..."
    & $Python -m pip install --quiet -e ".[dev]"
    if ($LASTEXITCODE -ne 0) { throw "pip install a échoué." }
}

if ($Fresh -and (Test-Path $Sandbox)) {
    # Only a folder this script created is ever deleted.
    if (-not (Test-Path $Marker)) { throw "$Sandbox n'est pas un bac à sable ReefKit : rien n'est supprimé." }
    Remove-Item -LiteralPath $Sandbox -Recurse -Force
    Write-Host "Bac à sable vidé."
}
if (-not (Test-Path $Sandbox)) { New-Item -ItemType Directory -Path $Sandbox | Out-Null }
if (-not (Test-Path $Marker)) { Set-Content -LiteralPath $Marker -Value "Bac a sable ReefKit (scripts\run_local.ps1)" }

if ($SimulateUpdate) {
    & $Python (Join-Path $Root "scripts\sandbox_state.py") simulate-update $Sandbox $SimulateUpdate
    if ($LASTEXITCODE -ne 0) { exit 1 }
}

$Arguments = @()
if ($Minimized) { $Arguments += "--minimized" }

$env:REEFKIT_HOME = $Sandbox
if ($WithSystemApps) {
    $env:REEFKIT_SANDBOX_SYSTEM = "1"
    Write-Warning "Les vraies installations du PC sont détectées : les mettre à jour agit sur elles."
} else {
    Remove-Item Env:REEFKIT_SANDBOX_SYSTEM -ErrorAction SilentlyContinue
}
Write-Host "Bac à sable : $Sandbox"
Write-Host "Journal     : $(Join-Path $Sandbox 'Logs\reefkit.log')"
if ($Exe) {
    $Program = Join-Path $Root "dist\ReefKit\ReefKit.exe"
    if (-not (Test-Path $Program)) { throw "Build absente : lancer d'abord .\scripts\build_windows.ps1 -SkipInstaller" }
    & $Program @Arguments | Out-Null   # waits for the window to close
} else {
    & $Python -m reefkit_launcher @Arguments
}
exit $LASTEXITCODE
