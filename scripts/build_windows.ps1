<#
.SYNOPSIS
    Build ReefKit Launcher for Windows: checks, PyInstaller (one folder), licences, self-test, portable ZIP,
    Inno Setup installer, SHA256SUMS.txt and release notes, named after the ReefKit release convention
    (packaging\reefkit_release.py): ReefKit-vX.Y.Z-win64.zip and ReefKit-vX.Y.Z-setup.exe.
.EXAMPLE
    .\scripts\build_windows.ps1                 # uses .venv\Scripts\python.exe
    .\scripts\build_windows.ps1 -SkipInstaller  # no Inno Setup
    .\scripts\build_windows.ps1 -Tag v1.0.0     # also checks the tag against the version of the code
#>
param(
    [string]$Python = "",
    [switch]$SkipTests,
    [switch]$SkipInstaller,
    [string]$Tag = ""
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
if (-not $Python) { $Python = Join-Path $Root ".venv\Scripts\python.exe" }
if (-not (Test-Path $Python)) { throw "Python introuvable : $Python (voir docs\DEVELOPPEMENT.md)" }

$ReleaseTool = Join-Path $Root "packaging\reefkit_release.py"
$TagArguments = if ($Tag) { @("--tag", $Tag) } else { @() }
$Version = & $Python $ReleaseTool version @TagArguments
if ($LASTEXITCODE) { throw "version (le tag doit correspondre à la version du code)" }
$Version = "$Version".Trim()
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
Copy-Item LICENSE (Join-Path $App "LICENSE.txt")
& $Python packaging\collect_licenses.py (Join-Path $App "licenses"); if ($LASTEXITCODE) { throw "licences" }

# Self-test from an unrelated folder with Python removed from PATH: proves the build is standalone.
$Saved = $env:PATH
$env:PATH = ($env:PATH -split ";" | Where-Object { $_ -notmatch "Python|\.venv" }) -join ";"
Push-Location $env:TEMP
try {
    $p = Start-Process -FilePath (Join-Path $App "ReefKit.exe") -ArgumentList "--self-test" -Wait -PassThru -NoNewWindow
    if ($p.ExitCode -ne 0) { throw "auto-test de l'exécutable : code $($p.ExitCode)" }
} finally { Pop-Location; $env:PATH = $Saved }

$Release = Join-Path $Root "release"
# Only this version's deliverables: an older build left in release\ must not reach SHA256SUMS.txt.
if (Test-Path $Release) { Remove-Item -Recurse -Force $Release }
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

# SHA256SUMS.txt and release-notes.md (from the CHANGELOG section), then the checks of the release workflow:
# checksums, and the portable copy extracted to a temporary folder passes its self-test.
$FinalizeArguments = @($ReleaseTool, "finalize", "--dir", $Release) + $TagArguments
if ($SkipInstaller) { $FinalizeArguments += "--allow-missing-installer" }
& $Python @FinalizeArguments; if ($LASTEXITCODE) { throw "finalize" }
& $Python $ReleaseTool verify --dir $Release; if ($LASTEXITCODE) { throw "verify" }
& $Python $ReleaseTool smoke --dir $Release "--arg=--self-test"; if ($LASTEXITCODE) { throw "smoke" }
Write-Host "Terminé : $Release"
