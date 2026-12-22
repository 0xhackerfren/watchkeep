[CmdletBinding()]
param([switch]$WithMcp)
$ErrorActionPreference = 'Stop'
$Repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Push-Location $Repo
try {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3 -c 'import sys; assert sys.version_info >= (3,11)'
        if ($LASTEXITCODE -ne 0) { throw 'Install Python 3.11 or newer.' }
        & py -3 -m venv .venv
    } else {
        & python -c 'import sys; assert sys.version_info >= (3,11)'
        if ($LASTEXITCODE -ne 0) { throw 'Install Python 3.11 or newer.' }
        & python -m venv .venv
    }
    if ($LASTEXITCODE -ne 0) { throw 'Virtual environment creation failed.' }
    $Python = Join-Path $Repo '.venv\Scripts\python.exe'
    $Package = if ($WithMcp) { '.[mcp]' } else { '.' }
    & $Python -m pip install -e $Package
    if ($LASTEXITCODE -ne 0) { throw 'Package installation failed.' }
    & $Python -m unittest discover -s tests -p test_pfsense_readonly.py -v
    if ($LASTEXITCODE -ne 0) { throw 'Adapter tests failed.' }
    & $Python -m watchkeep.cli snapshot
    if ($LASTEXITCODE -ne 0) { throw 'Fixture smoke test failed.' }
    Write-Host 'Setup complete. No live infrastructure was contacted.'
} finally {
    Pop-Location
}
