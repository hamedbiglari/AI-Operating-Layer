[CmdletBinding()]
param([switch]$Delete)
$ErrorActionPreference = 'Stop'
$repo = 'hamedbiglari/AI-Operating-Layer'
function Read-GitHubJson([string]$Endpoint) {
    $json = gh api $Endpoint
    if ($LASTEXITCODE -ne 0) { throw "Cannot read $Endpoint" }
    return ($json | ConvertFrom-Json)
}
if ((Read-GitHubJson 'user').login -ne 'hamedbiglari') { throw 'Unexpected GitHub account' }
$dir = Join-Path $env:LOCALAPPDATA ('AIOL-CI-archive\' + (Get-Date -Format yyyyMMdd-HHmmss))
New-Item -ItemType Directory -Path $dir | Out-Null
Write-Host "Archive $dir"
$api = "repos/$repo/actions/runs"
$pages = gh api --paginate --slurp "$api`?per_page=100"
if ($LASTEXITCODE -ne 0) { throw 'History unavailable' }
$pages | Set-Content (Join-Path $dir 'history.json') -Encoding UTF8
$runs = @((ConvertFrom-Json -InputObject ($pages -join "`n")).workflow_runs | Sort-Object created_at -Descending)
$deleted = 0
$eligible = 0
foreach ($group in ($runs | Group-Object workflow_id,head_branch,event)) {
    $green = $group.Group[0]
    if ($green.conclusion -ne 'success' -or $green.head_repository.full_name -ne $repo) { continue }
    foreach ($run in $group.Group) {
        if ($run.conclusion -ne 'failure' -or $run.head_repository.full_name -ne $repo -or $run.path -ne $green.path -or $run.created_at -ge $green.created_at) { continue }
        if ($run.event -eq 'pull_request') {
            if (@($run.pull_requests).Count -ne 1 -or @($green.pull_requests).Count -ne 1 -or $run.pull_requests[0].number -ne $green.pull_requests[0].number) { continue }
        }
        $id = $run.id
        if ($run.head_sha -ne $green.head_sha) {
            $status = gh api "repos/$repo/compare/$($run.head_sha)...$($green.head_sha)?per_page=1" --jq .status
            if ($LASTEXITCODE -ne 0 -or $status -ne 'ahead') { continue }
        }
        $eligible++
        Write-Host "$id -> $($green.id) $($green.name)"
        if (!$Delete) { continue }
        $zip = Join-Path $dir "$id.zip"
        $info = New-Object System.Diagnostics.ProcessStartInfo
        $info.FileName = (Get-Command gh.exe).Source
        $info.Arguments = "api $api/$id/logs"
        $info.UseShellExecute = $false
        $info.CreateNoWindow = $true
        $info.RedirectStandardOutput = $true
        $proc = [Diagnostics.Process]::Start($info)
        $stream = [IO.File]::Create($zip)
        try { $proc.StandardOutput.BaseStream.CopyTo($stream) } finally { $stream.Dispose() }
        $proc.WaitForExit()
        if ($proc.ExitCode -ne 0) { continue }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $archive = [IO.Compression.ZipFile]::OpenRead($zip)
        try { $empty = $archive.Entries.Count -eq 0 } finally { $archive.Dispose() }
        if ($empty) {
            if ($id -notin @(47103710178,47807617986,47834521557,47841937630)) {
                Write-Warning "Skipped $id because GitHub returned an empty log archive"
                continue
            }
            $jobs = Read-GitHubJson "$api/$id/jobs?per_page=100"
            if (!$jobs.total_count -or $jobs.total_count -ne @($jobs.jobs).Count) {
                Write-Warning "Incomplete job history for $id"
                continue
            }
            $record = Join-Path $dir "$id.jobs.json"
            $jobs | ConvertTo-Json -Depth 30 | Set-Content $record -Encoding UTF8
            $saved = Get-Content $record -Raw | ConvertFrom-Json
            if (@($saved.jobs).Count -ne $jobs.total_count) { throw "Archive verification failed for $id" }
            Write-Host "Empty log ZIP for $id. Saved job and step results."
        }
        $current = Read-GitHubJson "$api/$id"
        $success = Read-GitHubJson "$api/$($green.id)"
        if ($current.conclusion -ne 'failure' -or $current.run_attempt -ne $run.run_attempt -or $success.conclusion -ne 'success') { continue }
        gh api --method DELETE "$api/$id"
        if ($LASTEXITCODE -ne 0) { throw "Delete failed $id" }
        "$id -> $($green.id)" | Add-Content (Join-Path $dir 'deleted.txt')
        $deleted++
    }
}
Write-Host "Eligible=$eligible Deleted=$deleted"
gh api "$api`?status=failure" --jq .total_count
