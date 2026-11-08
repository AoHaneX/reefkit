<#
.SYNOPSIS
    Build ReefKit Launcher for Windows: checks, PyInstaller (one folder), self-test, portable ZIP, Inno Setup installer.
.EXAMPLE
    .\scripts\build_windows.ps1                 # uses .venv\Scripts\python.exe
    .\scripts\build_windows.ps1 -SkipInstaller  # no Inno Setup
#>
param(
    [string]$Python = "",
    [switch]$SkipTests,
    [switch]$SkipInstaller
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
if (-not $Python) { $Python = Join-Path $Root ".venv\Scripts\python.exe" }
if (-not (Test-Path $Python)) { throw "Python introuvable : $Python (voir docs\DEVELOPPEMENT.md)" }

$Version = (& $Python -c "import sys; sys.path.insert(0, 'src'); import reefkit_launcher as r; print(r.__version__)").Trim()
$Dist = Join-Path $Root "dist"
$Work = Join-Path $Root "build\pyinstaller"
Write-Host "ReefKit $Version"

if (-not $SkipTests) {
    $env:QT_QPA_PLATFORM = "offscreen"
    & $Python -m ruff check src tests packaging scripts validate_catalog.py; if ($LASTEXITCODE) { throw "ruff" }
    & $Python -m pytest -q -p no:cacheprovider; if ($LASTEXITCODE) { throw "pytest" }
    & $Python validate_catalog.py; if ($LASTEXITCODE) { throw "catalogue invalide" }
    Remove-Item Env:QT_QPA_PLATFORM
}

& $Python -m PyInstaller --noconfirm --clean --distpath $Dist --workpath $Work packaging\reefkit.spec
if ($LASTEXITCODE) { throw "PyInstaller" }
$App = Join-Path $Dist "ReefKit"

# Self-test from an unrelated folder with Python removed from PATH: proves the build is standalone.
$Saved = $env:PATH
$env:PATH = ($env:PATH -split ";" | Where-Object { $_ -notmatch "Python|\.venv" }) -join ";"
Push-Location $env:TEMP
try {
    $p = Start-Process -FilePath (Join-Path $App "ReefKit.exe") -ArgumentList "--self-test" -Wait -PassThru -NoNewWindow
    if ($p.ExitCode -ne 0) { throw "auto-test de l'exécutable : code $($p.ExitCode)" }
} finally { Pop-Location; $env:PATH = $Saved }

$Release = Join-Path $Root "release"
New-Item -ItemType Directory -Force -Path $Release | Out-Null
$Zip = Join-Path $Release "ReefKit-v$Version-win64"
& $Python -c "import shutil, sys; shutil.make_archive(sys.argv[1], 'zip', sys.argv[2])" $Zip $App
Write-Host "Archive : $Zip.zip"

if (-not $SkipInstaller) {
    $Iscc = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
        (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe")
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $Iscc) { throw "Inno Setup 6 introuvable (ou utilisez -SkipInstaller)" }
    & $Iscc "/DAppVersion=$Version" "/DOutputBaseName=ReefKit-v$Version-setup" "/DSourceDir=$App" "/DOutputDir=$Release" packaging\reefkit.iss
    if ($LASTEXITCODE) { throw "Inno Setup" }
}

# Same format as the ReefKit release convention: "<sha256 lowercase>  <name>", LF line endings.
$Lines = Get-ChildItem -Path $Release -File -Filter "ReefKit-v$Version-*" | Sort-Object Name | ForEach-Object {
    "{0}  {1}" -f (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower(), $_.Name
}
[IO.File]::WriteAllText((Join-Path $Release "SHA256SUMS.txt"), (($Lines -join "`n") + "`n"))
Write-Host "Terminé : $Release"
