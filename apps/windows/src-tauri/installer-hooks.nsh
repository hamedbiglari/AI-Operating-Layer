; Production NSIS packages restrict installation to the current-user AIOL tree.
; Test the production package in an isolated Windows profile or VM.

; Resolve only locations allowed by the per-user package. An empty result
; means the caller must use the default directory.
!macro AIOL_RESOLVE_INSTALL_PATH Input Output
  GetFullPathName $R7 "${Input}"
  StrCpy $R9 "$LOCALAPPDATA\${PRODUCTNAME}"
  ${If} $R7 != $R9
    StrCpy $R9 "$R9\"
    StrLen $R8 $R9
    StrCpy $R8 $R7 $R8
    ${If} $R8 != $R9
      StrCpy $R7 ""
    ${EndIf}
  ${EndIf}
  StrCpy ${Output} $R7
!macroend

!macro AIOL_READ_EXISTING_INSTALL Output
  StrCpy ${Output} ""
  ReadRegStr $R3 SHCTX "${MANUPRODUCTKEY}" ""
  ${If} $R3 != ""
    !insertmacro AIOL_RESOLVE_INSTALL_PATH $R3 $R3
    ReadRegStr $R4 SHCTX "${UNINSTKEY}" "UninstallString"
    ${If} $R3 != ""
    ${AndIf} $R4 == '$\"$R3\uninstall.exe$\"'
      ClearErrors
      FileOpen $R4 "$R3\${MAINBINARYNAME}.exe" r
      ${IfNot} ${Errors}
        FileClose $R4
        FileOpen $R4 "$R3\uninstall.exe" r
        ${IfNot} ${Errors}
          FileClose $R4
          StrCpy ${Output} $R3
        ${EndIf}
      ${EndIf}
    ${EndIf}
  ${EndIf}
  ClearErrors
!macroend

!macro NSIS_HOOK_PREINSTALL
  !insertmacro AIOL_RESOLVE_INSTALL_PATH $INSTDIR $INSTDIR
  ${If} $INSTDIR == ""
    StrCpy $INSTDIR "$LOCALAPPDATA\${PRODUCTNAME}"
  ${EndIf}
!macroend
