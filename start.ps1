[CmdletBinding()]
param(
    [switch]$Demo,
    [ValidateRange(1, 65535)]
    [int]$Port = 8765,
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Run setup first with: powershell -NoProfile -ExecutionPolicy Bypass -File .\setup.ps1'
}

$arguments = @((Join-Path $PSScriptRoot 'dashboard.py'), '--port', $Port)
if ($Demo) {
    $arguments += '--demo'
}
if ($NoBrowser) {
    $arguments += '--no-browser'
}
& $python @arguments
exit $LASTEXITCODE
