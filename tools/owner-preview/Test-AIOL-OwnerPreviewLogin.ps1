$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\Preview.Common.ps1"
$saved = Import-Clixml -LiteralPath $PreviewFile
$base = 'http://127.0.0.1:8010/api/v1'
foreach ($account in @($saved.Admin, $saved.User)) {
    $payload = @{
        grant = 'password'
        email = $account.UserName
        password = $account.GetNetworkCredential().Password
        accept_terms = $true
        terms_version = '2026-11-01'
        client_platform = 'windows'
    } | ConvertTo-Json -Compress
    $tokens = Invoke-RestMethod -Uri "$base/auth/native/session" -Method Post -ContentType 'application/json' -Body $payload
    try {
        $headers = @{ Authorization = 'Bearer ' + $tokens.access_token }
        $me = Invoke-RestMethod -Uri "$base/auth/me" -Headers $headers
        $expectedAdmin = $account.UserName -eq $saved.Admin.UserName
        if ($me.user.email -ne $account.UserName -or $me.is_platform_admin -ne $expectedAdmin) {
            throw 'Unexpected account or platform permissions.'
        }
        Write-Output "Verified native password-session API for $($account.UserName). Platform admin: $expectedAdmin"
    } finally {
        $end = @{ refresh_token = $tokens.refresh_token } | ConvertTo-Json -Compress
        Invoke-RestMethod -Uri "$base/auth/native/session/end" -Method Post -ContentType 'application/json' -Body $end | Out-Null
    }
}
