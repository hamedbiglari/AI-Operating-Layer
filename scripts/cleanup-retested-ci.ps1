[CmdletBinding()]
param([switch]$Delete, [ValidatePattern('^\d{8}-\d{6}$')][string]$Resume = '20261214-082913')
$ErrorActionPreference = 'Stop'
$repo = 'hamedbiglari/AI-Operating-Layer'
function Read-GitHubJson([string]$Endpoint) {
    for ($i=1; $i -le 5; $i++) {
        $json = gh api $Endpoint
        if ($LASTEXITCODE -eq 0) { return ($json | ConvertFrom-Json) }
        if ($i -lt 5) { Start-Sleep -Seconds (3*$i) }
    }
    throw "Read failed $Endpoint"
}
if ((Read-GitHubJson 'user').login -ne 'hamedbiglari') { throw 'Unexpected GitHub account' }
$dir = Join-Path $env:LOCALAPPDATA "AIOL-CI-archive\$Resume"
$done = @(Get-Content -LiteralPath "$dir\deleted.txt")
Write-Host "Archive $dir"
$api = "repos/$repo/actions/runs"
$ids = @(49208475804,49208470456,49155714329,49155709380,49155687114,49155682018,49155082286,49155078341,49154599533,49154595303,49154296502,49154289585,49153910524,49153903843,49153534786,49153528919,49153220680,49153213481,49152949235,49152944682,49152711737,49152706850,49152264318,49152260341,49152249590,49152243105,49151950285,49151946140,49151731617,49151725003,49151661325,49151655349,49151291951,49151286510,49150885455,49150880498,49150824596,49150820066,49150345389,49150339109,49150315191,49150310987,49150144188,49150137073,49149920211,49149915464,49149885817,49149878110,49149866178,49149858320,49149382138,49149375204,49146012260,49146006690,49144459185,49144453440,49141375600,49141371243,49141355829,49141351344,48980665865,48980663301,48980660225,48977867089,48977863081,48976729110,48976374219,48938380745,48937957659,48937953714,48936702204,48936178811,48935796640,48935791239,48854253873,48852807167,48832895204,48258174329,47889600060,47807617653)
$ids += @(49214499734,49214499585,49214496919,49214494244,49214454725,49214450795)
$pending = @($ids | Where-Object { "$_" -notin $done })
Write-Host "Previously deleted=$($done.Count) Remaining=$($pending.Count)"
$deleted = 0
$deadline = (Get-Date).AddHours(6)
while ($pending.Count -and (Get-Date) -lt $deadline) {
    $next = @()
    foreach ($id in $pending) {
        try { $run = Read-GitHubJson "$api/$id" } catch { Write-Warning $_; $next += $id; continue }
        if (!$run) { Write-Warning "Missing $id"; continue }
        if ($run.status -ne 'completed') { $next += $id; continue }
        if ($run.run_attempt -lt 2) { Write-Warning "No second attempt for $id"; continue }
        $run | ConvertTo-Json -Depth 40 | Set-Content "$dir\$id.json" -Encoding UTF8
        Write-Host "$id $($run.conclusion)"
        if ($run.conclusion -ne 'failure' -or !$Delete) { continue }
        $saved = $true
        foreach ($attempt in 1..$run.run_attempt) {
            try { $jobs = Read-GitHubJson "$api/$id/attempts/$attempt/jobs?per_page=100" } catch { $next += $id; $saved = $false; break }
            $file = "$dir\$id-$attempt.json"
            $jobs | ConvertTo-Json -Depth 40 | Set-Content $file -Encoding UTF8
            $record = Get-Content $file -Raw | ConvertFrom-Json
            if (!$record.total_count -or @($record.jobs).Count -ne $record.total_count) { $saved = $false; break }
        }
        if (!$saved) { Write-Warning "Incomplete job archive $id"; continue }
        try { $live = Read-GitHubJson "$api/$id" } catch { $next += $id; continue }
        if ($live.conclusion -ne 'failure' -or $live.status -ne 'completed' -or $live.run_attempt -ne $run.run_attempt) { continue }
        gh api --method DELETE "$api/$id"
        if ($LASTEXITCODE) { Write-Warning "Verify deletion $id"; $next += $id; continue }
        $id | Add-Content "$dir\deleted.txt"
        $deleted++
    }
    $pending = $next
    Write-Host "Pending=$($pending.Count) NewlyDeleted=$deleted"
    if ($pending.Count) { Start-Sleep -Seconds 90 }
}
gh api "${api}?status=failure" --jq .total_count
