; AIOL Windows NSIS hooks.
; Keep the currentUser install inside %LOCALAPPDATA%\AIOL and never trust a stale
; persisted path from an earlier automated test install (for example C:\aiolpt\...).
; Automated tests may opt into a temporary path under %LOCALAPPDATA% with /AIOL_TEST=1;
; the test harness must back up and restore registry and shortcuts around that run.

!macro NSIS_HOOK_PREINSTALL
  StrCpy $R6 0
  ${GetOptions} $CMDLINE "/AIOL_TEST=" $R0
  ${If} $R0 == "1"
    StrCpy $R6 1
  ${EndIf}

  ; Compare canonical paths and enforce a full directory boundary.
  GetFullPathName $INSTDIR "$INSTDIR"
  StrCpy $R9 "$LOCALAPPDATA\${PRODUCTNAME}"
  StrCmp $INSTDIR $R9 aiol_install_path_ok

  StrCpy $R9 "$LOCALAPPDATA\${PRODUCTNAME}\"
  StrLen $R8 $R9
  StrCpy $R7 "$INSTDIR" $R8
  StrCmp $R7 $R9 aiol_install_path_ok

  ; Test-only isolation: allow any directory under %LOCALAPPDATA% when explicitly requested.
  ${If} $R6 = 1
    StrCpy $R9 "$LOCALAPPDATA\"
    StrLen $R8 $R9
    StrCpy $R7 "$INSTDIR" $R8
    StrCmp $R7 $R9 aiol_install_path_ok
  ${EndIf}

  ; Fallback: ignore inaccessible/non-standard persisted paths.
  StrCpy $INSTDIR "$LOCALAPPDATA\${PRODUCTNAME}"

aiol_install_path_ok:
  SetOutPath $INSTDIR
!macroend

!macro NSIS_HOOK_POSTINSTALL
  ; Shortcut creation already uses the sanitized $INSTDIR; persist it again after install.
  WriteRegStr SHCTX "${MANUPRODUCTKEY}" "" $INSTDIR
!macroend