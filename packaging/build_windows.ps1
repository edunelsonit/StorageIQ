$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    python -m pip install -e ".[packaging]"
    python -m PyInstaller --noconfirm --clean --windowed --name StorageIQ `
        packaging/launcher.py
    $iscc = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if (-not $iscc) {
        $candidate = Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"
        if (Test-Path $candidate) {
            $iscc = @{ Source = $candidate }
        }
    }
    if (-not $iscc) {
        throw "Inno Setup 6 (ISCC.exe) is required to build the installer."
    }
    & $iscc.Source packaging/windows/storageiq.iss
} finally {
    Pop-Location
}
