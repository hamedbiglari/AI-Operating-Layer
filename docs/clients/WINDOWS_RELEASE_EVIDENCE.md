# AIOL for Windows — Release Artifact Evidence (R-033, §33/§36)

Date: 2026-12-25 · Worktree: `C:\Users\Hamed\Downloads\AIOL-CI-335748dad`
Source revision: `335748dad9b7a88fa3a0b48bd3fcdd8a70febf58` (dirty working tree, branch `HEAD` detached)

## Artifacts

| Field | NSIS installer (primary) | MSI (secondary) |
| --- | --- | --- |
| Filename | `AIOL_0.1.0_x64-setup.exe` | `AIOL_0.1.0_x64_en-US.msi` |
| Version | 0.1.0 | 0.1.0 |
| Platform | Windows x64 | Windows x64 |
| Path | `apps/windows/src-tauri/target/release/bundle/nsis/` | `apps/windows/src-tauri/target/release/bundle/msi/` |
| Size (bytes) | 1936309 | 2605056 |
| SHA-256 | `8F9BD616B02569BBE9C5336B22F015B11A7A6D734CA672E66ABB6162405CD663` | `D0E45852D4B50A75D7DA959A396A3115C1C0C65D60A3DD911BC5D839C56C663F` |
| Signing status | NotSigned | NotSigned |
| Installation result | PASSED (silent `/S /D=C:\aiolpt\win-install-test`, exit 0) | not run (NSIS installer verified) |
| Launch result | HISTORICAL PASSED (previous session; process started, window title `AIOL`); owner-reported Windows shortcut access denied 2026-12-25 — **PENDING VERIFICATION, not fixed** | — |
| Upgrade result | PARTIAL: same-version reinstall over existing install PASSED (exit 0); cross-version upgrade NOT TESTED (no second-version artifact built) | — |
| Uninstallation result | PASSED (silent `/S`, exit 0, install dir removed) | — |
| Known limitations | unsigned; dev backend default; no updater key | unsigned; same |

## Build evidence

- Build command: `cd apps/windows && npm ci && npm run build` (`tauri build`, targets `nsis`, `msi`).
- Build environment: Windows 10/11 x64, Node v24.21.0, npm 11.19.0, cargo 1.99.1, rustc 1.99.1 (`x86_64-pc-windows-msvc`), VS 2022 Build Tools (MSVC).
- Dependency versions: `@tauri-apps/cli` 2.12.4; Rust crates per `apps/windows/src-tauri/Cargo.lock` (530 packages; tauri 2.12, tauri-plugin-opener 2.7, tauri-plugin-updater 2.14, keyring 3.6, winreg 0.56).
- Release profile: `lto = true`, `codegen-units = 1`, `opt-level = "s"`, `strip = true`, `panic = "abort"`.
- Bundled payload: `aiol-client.exe` (4901376 bytes) + `uninstall.exe` (79267 bytes).

## Requirements and limitations (§33 documentation)

- Required Windows versions: Windows 10/11 x64.
- Runtime dependencies: Microsoft Edge WebView2 (the installer uses `downloadBootstrapper` and fetches it if missing — requires network).
- Administrator privilege requirements: none — NSIS `installMode = currentUser` (per-user install under `%LOCALAPPDATA%`).
- Signing status: **unsigned** (no Authenticode certificate configured). No claim of signing is made.
- Windows trust prompts: because the installer is unsigned, Windows SmartScreen may show "Windows protected your PC / unknown publisher"; the user must choose "More info → Run anyway". No elevation prompt (per-user install).
- Backend configuration: default build points at `http://127.0.0.1:8010/api/v1` (development). A production build uses `node scripts/configure-release.mjs https://<production-api>/api/v1` (owner-provided `AIOL_API_BASE_URL`; not available in this environment).
- Updates: the Tauri updater is only compiled in when `AIOL_UPDATER_PUBKEY` is supplied at configure time and `TAURI_SIGNING_PRIVATE_KEY` at build time; neither was available, so this artifact has no updater.
- Upgrade path: not exercised (only one version built).
- Credential storage: OS Credential Manager via `keyring` (`windows-native`); no API keys or production secrets are embedded.

## Installation and uninstallation (English)

Install: double-click `AIOL_0.1.0_x64-setup.exe` and follow the wizard (per-user, no admin). Silent: `AIOL_0.1.0_x64-setup.exe /S`.
Launch: Start menu → AIOL (or `%LOCALAPPDATA%\AIOL\aiol-client.exe`).
Uninstall: Settings → Apps → AIOL → Uninstall, or run `uninstall.exe /S`.

## نصب و حذف (فارسی)

نصب: روی فایل `AIOL_0.1.0_x64-setup.exe` دوبار کلیک کنید و مراحل نصب را دنبال کنید (نصب برای کاربر جاری، بدون نیاز به دسترسی مدیر). نصب بی‌صدا: `AIOL_0.1.0_x64-setup.exe /S`.
اجرا: منوی Start → AIOL.
حذف: Settings → Apps → AIOL → Uninstall، یا اجرای `uninstall.exe /S`.
توجه: این نصب‌کننده امضای دیجیتال (Authenticode) ندارد؛ بنابراین ممکن است Windows SmartScreen پیام «ناشر ناشناس» نمایش دهد. برای ادامه «More info → Run anyway» را انتخاب کنید.
## Final-verification re-check (2026-12-25)

Artifacts were re-verified (not rebuilt): NSIS 1,936,309 bytes SHA-256
`8F9BD616B02569BBE9C5336B22F015B11A7A6D734CA672E66ABB6162405CD663`; MSI 2,605,056 bytes SHA-256
`D0E45852D4B50A75D7DA959A396A3115C1C0C65D60A3DD911BC5D839C56C663F`; both NotSigned. Manual owner
acceptance remains pending.
## Owner-reported startup issue — PENDING VERIFICATION (2026-12-25)

The owner reported **Windows shortcut access denied** when using the installed application.
This is recorded as an open, unverified startup failure; it is **not fixed**. Installer hashes
are unchanged from the values above:

- NSIS: 1,936,309 bytes, SHA-256 `8F9BD616B02569BBE9C5336B22F015B11A7A6D734CA672E66ABB6162405CD663`
- MSI: 2,605,056 bytes, SHA-256 `D0E45852D4B50A75D7DA959A396A3115C1C0C65D60A3DD911BC5D839C56C663F`

Status: **R-033 PENDING VERIFICATION**. Next action: reproduce the shortcut/startup failure,
identify root cause, fix, rebuild only if required, update hashes, and obtain owner acceptance.
Do not claim the startup failure is fixed until verified.