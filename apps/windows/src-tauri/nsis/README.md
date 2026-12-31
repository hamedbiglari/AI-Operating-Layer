# AIOL NSIS template

The template is based on the [Tauri CLI 2.12.4 NSIS template](https://github.com/tauri-apps/tauri/blob/tauri-cli-v2.12.4/crates/tauri-bundler/src/bundle/windows/nsis/installer.nsi) under the included MIT license. Keep it synchronized with the CLI pin in `apps/shared/package.json`. Compare and reapply the AIOL changes before updating the pin.

AIOL checks the prior NSIS registration in `.onInit`, after selecting the current-user registry context and before restoring the directory or comparing versions. It requires readable application and uninstaller files and the expected quoted uninstall registration inside the AIOL installation tree. The reinstall page and silent version checks ignore invalid NSIS registrations. Before invoking a registered uninstaller, the installer validates again and constructs the command from the verified directory. The independent WiX discovery path continues to use Tauri's MSI behavior.

The preinstall hook validates an explicitly supplied destination before `SetOutPath` touches it. Stale registration is replaced only as part of normal installation into the selected destination. The recorded old directory and user data are outside that cleanup path.

Run `powershell -NoProfile -File apps/shared/test/nsis-discovery.test.ps1 -MakeNsis <path-to-makensis.exe>` for isolated discovery checks. The probe generates its own registry and filesystem identity. Use a disposable Windows VM for complete NSIS and MSI install, launch, upgrade and removal tests.
