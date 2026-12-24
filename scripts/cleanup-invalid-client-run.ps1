[CmdletBinding()]
param([switch]$Delete)
$ErrorActionPreference='Stop'
$api='repos/hamedbiglari/AI-Operating-Layer/actions/runs'
function Read-RunData([string]$endpoint) {
    $json=gh api $endpoint
    if ($LASTEXITCODE -ne 0) { throw "Cannot verify $endpoint" }
    return ($json | ConvertFrom-Json)
}
$bad=Read-RunData "$api/48937953714"
$good=Read-RunData "$api/48938380676"
$jobs=Read-RunData "$api/48937953714/jobs"
if ($bad.head_sha -ne '9814358b22ec6ab38d73ffd5daa6e48954e86983' -or
    $good.head_sha -ne '9ebab9c367d1a804b25ec3deb3c2cb3e66cbca5c' -or
    $bad.path -ne '.github/workflows/clients.yml' -or $good.path -ne $bad.path -or
    $bad.head_branch -ne $good.head_branch -or $bad.conclusion -ne 'failure' -or
    $bad.run_attempt -ne 1 -or $jobs.total_count -ne 0 -or $good.conclusion -ne 'success') { throw 'Run details changed' }
$dir=Join-Path $env:LOCALAPPDATA 'AIOL-CI-archive\20261214-082913'
$file=Join-Path $dir '48937953714-invalid-workflow.json'
@{failed=$bad;replacement=$good;jobs=$jobs;reason='Duplicate needs in desktop, android and ios. GitHub refused rerun. Successor PR validated the corrected workflow.'} | ConvertTo-Json -Depth 40 | Set-Content $file -Encoding UTF8
if ((Get-Content $file -Raw | ConvertFrom-Json).failed.id -ne 48937953714) { throw 'Archive verification failed' }
if ($Delete) {
    gh api --method DELETE "$api/48937953714"
    if ($LASTEXITCODE) { throw 'Deletion failed' }
    '48937953714' | Add-Content "$dir\deleted.txt"
    Write-Host 'Deleted 48937953714'
    Start-Sleep -Seconds 5
    gh api "${api}?status=failure" --jq .total_count
}
