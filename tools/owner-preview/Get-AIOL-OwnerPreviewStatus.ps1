
$ErrorActionPreference = "Stop"
. "$PSScriptRoot\Preview.Common.ps1"
try { $null = Import-PreviewSecrets
Invoke-PreviewCompose ps
} finally { Clear-PreviewSecrets }
