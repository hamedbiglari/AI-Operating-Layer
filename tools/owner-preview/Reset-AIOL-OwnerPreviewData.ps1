[CmdletBinding(SupportsShouldProcess, ConfirmImpact="High")]
param()
$ErrorActionPreference = "Stop"
. "$PSScriptRoot\Preview.Common.ps1"
try { $null = Import-PreviewSecrets
if ($PSCmdlet.ShouldProcess("aiol-owner-preview", "Delete preview containers and data volumes")) { Invoke-PreviewCompose down --volumes }
} finally { Clear-PreviewSecrets }
