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
    foreach ($command in (Get-Command python.exe -CommandType Application -All -ErrorAction SilentlyContinue)) {
        # Skip Microsoft Store aliases that can open an installation prompt.
        if ($command.Source -notmatch '\\Microsoft\\WindowsApps\\' -and (Test-Python $command.Source)) {
            return $command.Source
        }
    }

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

    throw 'Install Python 3.11 or newer from https://www.python.org/downloads/windows/, open a new terminal, then rerun setup.'
}

$projectPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$python = if (Test-Python $projectPython) { $projectPython } else { Find-Python }
$setupArguments = @((Join-Path $PSScriptRoot 'setup_starter.py'), '--port', $Port)
if ($Demo) { $setupArguments += '--demo' }
if ($NoLaunch) { $setupArguments += '--no-launch' }
if ($NoBrowser) { $setupArguments += '--no-browser' }
& $python @setupArguments
exit $LASTEXITCODE
