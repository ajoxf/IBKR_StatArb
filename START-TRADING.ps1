# NEXUS IB - futures spread signals. The PowerShell launcher, for a desk
# that prefers it to START-TRADING.bat. Same rules: the safety tests run
# first and the desk does NOT start if one fails.
#
#   powershell -ExecutionPolicy Bypass -File START-TRADING.ps1

$ErrorActionPreference = 'Stop'
# UTF-8 end to end: the console, and every Python process under it.
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8 = '1'
Set-Location -Path $PSScriptRoot

$pyExe = $null
$pyArgs = @()
foreach ($candidate in @(@('py', '-3.11'), @('py', '-3.14'), @('py', '-3'),
                         @('python'))) {
    $exe = $candidate[0]
    $rest = @($candidate | Select-Object -Skip 1)
    try {
        & $exe @rest -c 'import sys' 2>$null
        if ($LASTEXITCODE -eq 0) { $pyExe = $exe; $pyArgs = $rest; break }
    } catch { }
}
if (-not $pyExe) {
    Write-Host '[X] No Python was found. Install Python 3.11 (64-bit) from python.org.'
    exit 1
}
Write-Host "Using Python: $pyExe $($pyArgs -join ' ')"

if (-not (Test-Path config.json)) { Copy-Item config.example.json config.json }
if (-not (Test-Path .env)) { Copy-Item .env.example .env }

Write-Host 'Checking dependencies...'
& $pyExe @pyArgs -m pip install --quiet --disable-pip-version-check -r requirements.txt
if ($LASTEXITCODE -ne 0) { Write-Host '[!] Could not update dependencies - carrying on with what is installed.' }

Write-Host 'Running the safety tests...'
& $pyExe @pyArgs -m pytest tests -q
if ($LASTEXITCODE -ne 0) {
    Write-Host ''
    Write-Host '[X] THE SAFETY TESTS FAILED. The desk has NOT been started.'
    Write-Host '    Do not use this build. Send the lines above to whoever maintains it.'
    exit 1
}

Write-Host 'All checks passed. Starting NEXUS IB on http://127.0.0.1:8010'
& $pyExe @pyArgs start.py --config config.json
