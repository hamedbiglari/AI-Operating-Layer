# AIOL for Android — Release Artifact Evidence (R-034, §34/§36)

Date: 2026-12-25 · Worktree: `C:\Users\Hamed\Downloads\AIOL-CI-335748dad`
Source revision: `335748dad9b7a88fa3a0b48bd3fcdd8a70febf58` (dirty working tree)

## Status: BLOCKED — no APK or AAB produced

The Android client source exists (`apps/android/`, generated from `apps/shared`), but this
environment cannot build an Android artifact.

### Exact blocker (measured)

| Requirement | State |
| --- | --- |
| JDK 17 (`java`) | MISSING — `java` not on PATH, `JAVA_HOME` empty, no JDK directory found |
| Android SDK (`ANDROID_HOME`, `ANDROID_SDK_ROOT`) | MISSING — both empty, no SDK directory found |
| Android NDK 27 (`NDK_HOME`) | MISSING |
| Gradle | MISSING (no `~/.gradle`) |
| `adb` / emulator / device | MISSING |
| Rust Android targets | MISSING — only `x86_64-pc-windows-msvc` installed |
| Disk free | 3.04 GB (insufficient for SDK + NDK + Gradle + Rust targets) |

### Required environment

- JDK 17, Android SDK (cmdline-tools, platform-tools, build-tools, platform API 26+), NDK 27.
- Rust targets: `aarch64-linux-android`, `armv7-linux-androideabi`, `i686-linux-android`, `x86_64-linux-android`.
- Node 22+, an Android emulator or authorized test device, and an owner-provided upload keystore
  (`src-tauri/gen/android/keystore.properties`, never committed).

### Required commands (not executed)

```bash
cd apps/android
npm ci
node scripts/configure-release.mjs https://<production-api>/api/v1
npm run setup          # bash scripts/mobile-setup.sh android  (tauri android init + VaultPlugin.kt)
npx tauri android build --apk
npm run build          # tauri android build --aab
adb install <apk>
```

### Configured metadata (from source)

- Application ID: `app.aiol.client`; version name `0.1.0`; `minSdkVersion` 26.
- Secure credential storage: `src-tauri/mobile/android/VaultPlugin.kt` (Android Keystore); app backup disabled
  by `scripts/mobile-setup.sh` (`android:allowBackup="false"`).
- Network configuration: CSP `connect-src` narrowed to the configured https origin by `configure-release.mjs`.

### Unexecuted tests (must not be reported as passed)

- APK install / launch / upgrade / uninstall on emulator or device.
- AAB build and release signing.
- Debug vs release distinction.

No artifact, signing, installation, or store publication is claimed.

## نصب و حذف (فارسی — پس از ساخت)

پس از ساخت APK: فایل APK را روی دستگاه نصب کنید یا `adb install <apk>` را اجرا کنید. برای حذف، برنامه را از تنظیمات دستگاه Uninstall کنید. این مرحله در این محیط اجرا نشده است.
## Owner deferral (2026-12-25)

R-034 is **deferred entirely** by owner instruction until the owner completes Windows acceptance
testing and explicitly authorizes Android development. No Android build or toolchain work was
performed in the final-verification session; existing Android changes are preserved.