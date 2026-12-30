# AIOL Owner Preview

Start in Windows PowerShell from the repository root:

    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\owner-preview\Start-AIOL-OwnerPreview.ps1

Use -NoLaunch to start the services without opening the candidate. The launcher uses the x64 native login candidate under `release-artifacts/windows/native-login-design-20261229/exe`. It connects to the API at http://127.0.0.1:8010. The captured email inbox is at http://127.0.0.1:8025/.

Open the [Web App login](http://127.0.0.1:8010/web-app/#screen-login) and request the six-digit email code. Use the same preview email address as in Windows and retrieve the code from the [local inbox](http://127.0.0.1:8025/). The preview serves the canonical Web App and its assets from the API origin.

- [Registration](http://127.0.0.1:8010/web-app/#screen-signup)
- [Administrator users](http://127.0.0.1:8010/web-app/#screen-admin-users)
- [Workspace dashboard](http://127.0.0.1:8010/web-app/#screen-dashboard)
- [API liveness](http://127.0.0.1:8010/api/v1/health/live)

The account identities are admin@aiol.test and user@aiol.test. From the same Windows account and computer that ran the startup script, retrieve either password directly to the clipboard:

    $preview = Import-Clixml (Join-Path $env:LOCALAPPDATA 'AIOL-OwnerPreview\credentials.clixml')
    Set-Clipboard -Value $preview.Admin.GetNetworkCredential().Password
    Set-Clipboard -Value $preview.User.GetNetworkCredential().Password

Run only the Set-Clipboard line for the account you intend to use. Clear the clipboard after signing in. Windows DPAPI encrypts the stored passwords for the current Windows user. The file stays outside Git.

Stop with Stop-AIOL-OwnerPreview.ps1. Get-AIOL-OwnerPreviewStatus.ps1 lists services. Reset-AIOL-OwnerPreviewData.ps1 asks before removing preview containers and volumes. PostgreSQL and Redis have no published ports. The preview uses a dedicated Docker project and synthetic accounts in separate organizations. Email is captured in memory and never relayed.

## Native Windows regression

Use a Windows desktop session with the installed WebView2 Runtime, Windows PowerShell, and Node.js 24.21.0. The test uses WebView2's Chrome DevTools Protocol through Node's built-in WebSocket. It sends mouse and keyboard events to the packaged application's renderer and checks the real session endpoints and in-app navigation. The runner needs neither an additional driver nor a package install. An interactive Windows CI worker or a clean restored Windows environment can use the same commands after bringing up Preview and provisioning local DPAPI credentials.

Close other Owner Preview windows before running this test so it has exclusive use of the preview session vault. Run from the repository root with the preview API running:

```powershell
powershell.exe -NoProfile -File .\tools\owner-preview\Test-AIOL-OwnerPreviewWindows.ps1 `
  -Executable .\release-artifacts\windows\native-login-design-20261229\exe\aiol-client.exe `
  -EvidenceDirectory .\release-artifacts\verification\native-login-design-ui
```

For a fail-before reproduction, pass `-Baseline` and point `-Executable` at the previous `native-signup-candidate-20261229` binary. Both modes verify the executable hash first. The baseline uses a synthetic invalid password. Acceptance reads the preview passwords through stdin without printing them or capturing screenshots after credential entry. Debugging is limited to the child application's fresh WebView2 profile and a temporary loopback port. The owner launcher starts the application normally.

If the WebView does not appear, use an interactive Windows session, check that WebView2 starts, and run again with the same verified executable. A missing DPAPI vault can be investigated by running the preview startup script as the Windows account that originally created it. To recover the automation and evidence, restore the repository scripts, candidate, and manifest together. Provision test credentials on the restored machine as needed. The DPAPI file and temporary browser profiles are local secrets and belong outside a recovery archive.
