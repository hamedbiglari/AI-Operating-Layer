param(
    [string]$Root = (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)),
    [Parameter(Mandatory = $true)][string]$Output,
    [string]$DatabaseDump,
    [string]$Python = 'python'
)
$ErrorActionPreference = 'Stop'
$tool = Join-Path $PSScriptRoot 'aiol_backup.py'
$argsList = @($tool, 'create', '--root', $Root, '--output', $Output)
if ($DatabaseDump) { $argsList += @('--database-dump', $DatabaseDump) }
& $Python @argsList
if ($LASTEXITCODE -ne 0) { throw "Backup creation failed with exit code $LASTEXITCODE" }