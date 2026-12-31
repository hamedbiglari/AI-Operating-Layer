
$ErrorActionPreference = "Stop"
. "$PSScriptRoot\Preview.Common.ps1"
try { $null = Import-PreviewSecrets
Invoke-PreviewCompose stop
} finally { Clear-PreviewSecrets }
