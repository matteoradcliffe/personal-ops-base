[CmdletBinding()]
param(
    [switch]$Demo,
    [switch]$NoLaunch,
    [ValidateRange(1, 65535)]
    [int]$Port = 8765,
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'

function Test-Python([string]$Executable) {
    if (-not (Test-Path -LiteralPath $Executable -PathType Leaf)) {
        return $false
    }
    try {
        & $Executable -c 'import sys; sys.exit(sys.version_info < (3, 11))' *> $null
        return $LASTEXITCODE -eq 0
    } catch {
        return $false
    }
}

function Find-Python {
    $launcher = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue
    if ($launcher) {
        try {
            # List installed runtimes before running Python so the launcher cannot install one.
            $runtimes = & $launcher.Source -0p 2>$null
        } catch {
            $runtimes = @()
        }
        foreach ($runtime in $runtimes) {
            if ($runtime -match '^\s*-\S+\s+(?:\*\s*)?(?<executable>(?:[A-Za-z]:\\|\\\\).+?)\s*$') {
                $executable = $Matches.executable.Trim('"')
                if (Test-Python $executable) {
                    return $executable
                }
            }
        }
    }

    foreach ($command in (Get-Command python.exe -CommandType Application -All -ErrorAction SilentlyContinue)) {
        # Skip Microsoft Store aliases that can open an installation prompt.
        if ($command.Source -notmatch '\\Microsoft\\WindowsApps\\' -and (Test-Python $command.Source)) {
            return $command.Source
        }
    }

    throw 'Install Python 3.11 or newer from https://www.python.org/downloads/windows/, open a new terminal, then rerun setup.'
}

$environment = Join-Path $PSScriptRoot '.venv'
$python = Join-Path $environment 'Scripts\python.exe'

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    $systemPython = Find-Python
    Write-Host 'Creating the project environment...'
    & $systemPython -m venv $environment
    if ($LASTEXITCODE -ne 0) {
        throw 'Could not create the project environment.'
    }
}

if (-not (Test-Python $python)) {
    throw 'The project environment cannot run Python 3.11 or newer. Move .venv out of this folder and rerun setup.'
}

Write-Host 'Installing dashboard dependencies...'
& $python -m pip install --disable-pip-version-check -r (Join-Path $PSScriptRoot 'requirements.txt')
if ($LASTEXITCODE -ne 0) {
    throw 'Dependency installation failed. Review the pip output and rerun setup.'
}

if (-not $Demo) {
    & $python (Join-Path $PSScriptRoot 'dashboard.py') --setup
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}

if (-not $NoLaunch) {
    & (Join-Path $PSScriptRoot 'start.ps1') -Demo:$Demo -Port $Port -NoBrowser:$NoBrowser
    exit $LASTEXITCODE
}
