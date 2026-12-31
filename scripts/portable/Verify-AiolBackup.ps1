param(
    [Parameter(Mandatory = $true)][string]$Backup,
    [string]$Python = 'python'
)
$ErrorActionPreference = 'Stop'
$tool = Join-Path $PSScriptRoot 'aiol_backup.py'
& $Python $tool verify --backup $Backup
if ($LASTEXITCODE -ne 0) { throw "Backup verification failed with exit code $LASTEXITCODE" }