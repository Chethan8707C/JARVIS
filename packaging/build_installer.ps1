param(
    [switch]$InstallPyInstaller = $false
)

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    throw "Virtual environment python not found at $Py"
}

Write-Host "[1/4] Ensuring multi-res Arc Reactor icon..."
& $Py -c "import tray; p = tray.ensure_app_icon(); print('Icon ready:', p)"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& $Py -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('PyInstaller') else 1)"
$HasPyInstaller = ($LASTEXITCODE -eq 0)

if (-not $HasPyInstaller) {
    if ($InstallPyInstaller) {
        Write-Host "[2/4] Installing PyInstaller into .venv..."
        & $Py -m pip install pyinstaller
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    } else {
        Write-Host "PyInstaller is not installed in .venv. Re-run with -InstallPyInstaller to install and build dist\JARVIS\JARVIS.exe."
        exit 0
    }
}

Write-Host "[3/4] Building standalone executable via PyInstaller..."
& $Py -m PyInstaller --noconfirm --clean (Join-Path $PSScriptRoot "jarvis.spec") --distpath (Join-Path $Root "dist") --workpath (Join-Path $Root "build\pyinstaller")
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$IsccPaths = @(
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 6\ISCC.exe"
)
$Iscc = $IsccPaths | Where-Object { Test-Path $_ } | Select-Object -First 1

if ($Iscc) {
    Write-Host "[4/4] Compiling one-click installer JarvisSetup.exe with Inno Setup..."
    & $Iscc (Join-Path $PSScriptRoot "jarvis_installer.iss")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    Write-Host "DONE! Installer ready at: $Root\dist\JarvisSetup.exe"
} else {
    Write-Host "[4/4] Inno Setup 6 (ISCC.exe) not found; creating portable ZIP bundle..."
    $DistDir = Join-Path $Root "dist\JARVIS"
    $ZipOut = Join-Path $Root "dist\JARVIS-Portable-Win64.zip"
    Compress-Archive -Path "$DistDir\*" -DestinationPath $ZipOut -Force
    Write-Host "DONE! Standalone app ready at: $DistDir\JARVIS.exe ($ZipOut)"
}
