$PreviewVault = Join-Path $env:LOCALAPPDATA 'AIOL-OwnerPreview'
$PreviewFile = Join-Path $PreviewVault 'credentials.clixml'
$PreviewCompose = Join-Path $PSScriptRoot 'compose.yml'
function Invoke-PreviewCompose {
    & docker compose -f $PreviewCompose @args
    if ($LASTEXITCODE -ne 0) { throw "Owner Preview Compose exited with code $LASTEXITCODE." }
}
function Import-PreviewSecrets {
    $saved = Import-Clixml -LiteralPath $PreviewFile
    $env:PREVIEW_SECRET = $saved.Api.GetNetworkCredential().Password
    $env:PREVIEW_DB_PASSWORD = $saved.Database.GetNetworkCredential().Password
    return $saved
}
function Clear-PreviewSecrets {
    Remove-Item Env:PREVIEW_SECRET, Env:PREVIEW_DB_PASSWORD -ErrorAction SilentlyContinue
}
