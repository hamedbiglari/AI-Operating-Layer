[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$ArchiveJsonPath,

    [switch]$Delete
)

$ErrorActionPreference = "Stop"
$Repository = "hamedbiglari/AI-Operating-Layer"
$ApiRoot = "https://api.github.com"
$ArchivePath = (Resolve-Path -LiteralPath $ArchiveJsonPath).Path

function Get-FailedWorkflowRuns {
    param(
        [hashtable]$Headers,
        [string]$RepositoryName
    )

    $runs = New-Object System.Collections.ArrayList
    for ($page = 1; $page -le 100; $page++) {
        $uri = "$ApiRoot/repos/$RepositoryName/actions/runs?status=failure&per_page=100&page=$page"
        $response = Invoke-RestMethod -Method Get -Uri $uri -Headers $Headers -UseBasicParsing
        $items = @($response.workflow_runs)
        foreach ($item in $items) {
            [void]$runs.Add($item)
        }
        if ($items.Count -lt 100) {
            return $runs.ToArray()
        }
    }

    throw "Stopped after 100 pages; refusing to act on a possibly incomplete run list."
}

$archive = Get-Content -LiteralPath $ArchivePath -Raw | ConvertFrom-Json
if ($archive.repository -ne $Repository) {
    throw "Archive repository does not match $Repository."
}

$expectedCount = [int]$archive.unique_runs_captured
if ($expectedCount -lt 1 -or $expectedCount -ne [int]$archive.total_count_reported) {
    throw "Archive completeness fields are inconsistent."
}

$archivedRuns = @($archive.runs)
$archivedIds = @($archivedRuns | ForEach-Object { [string]$_.id })
$uniqueArchivedIds = @($archivedIds | Sort-Object -Unique)
if ($archivedRuns.Count -ne $expectedCount -or $uniqueArchivedIds.Count -ne $expectedCount) {
    throw "Archive run count or uniqueness check failed."
}
if (@($archivedRuns | Where-Object { $_.conclusion -ne "failure" }).Count -gt 0) {
    throw "Archive contains a run whose conclusion is not failure."
}

$token = $null
$ghCommand = Get-Command gh -ErrorAction SilentlyContinue
if ($ghCommand) {
    try {
        $candidate = & gh auth token 2>$null
        if ($LASTEXITCODE -eq 0 -and $candidate) {
            $token = ([string]($candidate | Select-Object -First 1)).Trim()
        }
    } catch {
        $token = $null
    }
}

if (-not $token) {
    $credentialInput = @("protocol=https", "host=github.com", "", "") -join [Environment]::NewLine
    try {
        $credentialOutput = $credentialInput | & git credential fill 2>$null
        if ($LASTEXITCODE -eq 0) {
            $passwordLine = $credentialOutput | Where-Object { $_ -like "password=*" } | Select-Object -First 1
            if ($passwordLine) {
                $token = ([string]$passwordLine).Substring(9)
            }
        }
    } catch {
        $token = $null
    }
}

if (-not $token) {
    throw "No GitHub token found. Sign in with GitHub CLI or Git Credential Manager; the token must have Actions: write."
}

$headers = @{
    Authorization = "Bearer $token"
    Accept = "application/vnd.github+json"
    "X-GitHub-Api-Version" = "2022-11-28"
}

$currentRuns = @(Get-FailedWorkflowRuns -Headers $headers -RepositoryName $Repository)
$currentIds = New-Object "System.Collections.Generic.HashSet[string]"
$archivedIdSet = New-Object "System.Collections.Generic.HashSet[string]"
foreach ($id in $archivedIds) {
    [void]$archivedIdSet.Add([string]$id)
}
foreach ($run in $currentRuns) {
    [void]$currentIds.Add([string]$run.id)
}

$newIds = @()
foreach ($id in $currentIds) {
    if (-not $archivedIdSet.Contains($id)) {
        $newIds += $id
    }
}
if ($newIds.Count -gt 0) {
    throw "Found $($newIds.Count) failed run(s) not in the archive. Refresh the archive before deleting anything."
}

$alreadyMissing = 0
foreach ($id in $archivedIds) {
    if (-not $currentIds.Contains([string]$id)) {
        $alreadyMissing++
    }
}

Write-Host "Archived failed runs: $expectedCount"
Write-Host "Still present in Actions: $($currentIds.Count)"
Write-Host "Already absent: $alreadyMissing"

if (-not $Delete) {
    Write-Host "Dry run only. Review the archive and counts; pass -Delete to remove these archived runs."
    return
}

$deleted = 0
$failedIds = New-Object System.Collections.ArrayList
$stopReason = $null
$index = 0

foreach ($id in $archivedIds) {
    $index++
    if (-not $currentIds.Contains([string]$id)) {
        continue
    }

    $uri = "$ApiRoot/repos/$Repository/actions/runs/$id"
    try {
        Invoke-RestMethod -Method Delete -Uri $uri -Headers $headers -UseBasicParsing | Out-Null
        $deleted++
    } catch {
        $statusCode = 0
        try {
            $statusCode = [int]$_.Exception.Response.StatusCode
        } catch {
            $statusCode = 0
        }

        if ($statusCode -eq 404) {
            $alreadyMissing++
        } else {
            [void]$failedIds.Add([string]$id)
            $stopReason = "HTTP $statusCode while deleting run ${id}: $($_.Exception.Message)"
            break
        }
    }

    if (($index % 50) -eq 0) {
        Write-Host "Processed $index of $expectedCount archived runs..."
    }
    Start-Sleep -Milliseconds 150
}

$remainingRuns = @(Get-FailedWorkflowRuns -Headers $headers -RepositoryName $Repository)
$remainingIds = @($remainingRuns | ForEach-Object { [string]$_.id })
$unarchivedRemaining = @($remainingIds | Where-Object { -not $archivedIdSet.Contains($_) })

$report = [pscustomobject]@{
    repository = $Repository
    archive_file = $ArchivePath
    archived_run_count = $expectedCount
    deleted_count = $deleted
    already_missing_count = $alreadyMissing
    failed_run_ids = @($failedIds)
    remaining_failure_count = $remainingIds.Count
    remaining_unarchived_ids = $unarchivedRemaining
    stop_reason = $stopReason
    completed_at_utc = [DateTime]::UtcNow.ToString("o")
}
$reportPath = Join-Path (Split-Path -Parent $ArchivePath) ("actions-cleanup-report-" + [DateTime]::UtcNow.ToString("yyyyMMdd-HHmmss") + ".json")
$report | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $reportPath -Encoding UTF8

Write-Host "Deleted: $deleted"
Write-Host "Already absent: $alreadyMissing"
Write-Host "Remaining failed runs: $($remainingIds.Count)"
Write-Host "Cleanup report: $reportPath"

if ($stopReason) {
    Write-Warning $stopReason
}
if ($remainingIds.Count -eq 0) {
    Write-Host "No failed workflow runs remain."
} else {
    Write-Warning "Some failed workflow runs remain. Keep the archive and cleanup report."
}
