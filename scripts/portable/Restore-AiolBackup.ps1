param(
    [Parameter(Mandatory = $true)][string]$Backup,
    [Parameter(Mandatory = $true)][string]$Target,
    [switch]$Force,
    [string]$Python = 'python'
)
$ErrorActionPreference = 'Stop'
$tool = Join-Path $PSScriptRoot 'aiol_backup.py'
$argsList = @($tool, 'restore', '--backup', $Backup, '--target', $Target)
if ($Force) { $argsList += '--force' }
& $Python @argsList
if ($LASTEXITCODE -ne 0) { throw "Restore failed with exit code $LASTEXITCODE" }