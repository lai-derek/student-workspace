; Student Workspace installer hooks, included by nsis/installer.nsi.
;
; Installing or updating replaces only the program: python\ and packages\ are removed first so
; no file from the old version is left behind. Processes still running from the program folder
; (a scheduled collection, say) are waited for and never ended. Uninstalling also removes the
; daily-collection task if its action runs this copy's collection script.
; No files outside the program folder are deleted.

!define SW_TASK "Student Workspace - Opportunity Discovery"
; A file only the app's own payload has: python\ and packages\ are removed only beside it.
!define SW_MARKER "packages\student-workspace\student-workspace-tool.json"
Var SwOwnsPayload

; Waits until no process runs from FOLDER. After two minutes it asks the student to try again.
!macro SW_WAIT_FOR_FOLDER FOLDER
  !define SW_ID ${__LINE__}
  System::Call 'Kernel32::SetEnvironmentVariable(t "SW_PROGRAM_FOLDER", t "${FOLDER}")'
  sw_wait_${SW_ID}:
    DetailPrint "Waiting for programs running from ${FOLDER}..."
    nsExec::ExecToStack `powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "$$folder = $$env:SW_PROGRAM_FOLDER.TrimEnd('\') + '\'; $$end = (Get-Date).AddMinutes(2); while (Get-CimInstance Win32_Process | Where-Object { $$_.ProcessId -ne $$PID -and $$_.ExecutablePath -and $$_.ExecutablePath.StartsWith($$folder, [StringComparison]::OrdinalIgnoreCase) }) { if ((Get-Date) -gt $$end) { exit 1 }; Start-Sleep -Seconds 1 }; exit 0"`
    Pop $0
    Pop $1
    ${If} $0 == 1
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "Something is still running from Student Workspace's folder, for example a daily collection:$\r$\n${FOLDER}$\r$\n$\r$\nWait for it to finish, then choose Retry." /SD IDCANCEL IDRETRY sw_wait_${SW_ID}
      Abort "Student Workspace is still running; nothing was changed."
    ${EndIf}
  !undef SW_ID
!macroend

; Removes the app's Python and package files from FOLDER.
!macro SW_REMOVE_PAYLOAD FOLDER
  ${If} ${FileExists} "${FOLDER}\${SW_MARKER}"
    RMDir /r "${FOLDER}\python"
    RMDir /r "${FOLDER}\packages"
  ${EndIf}
!macroend

!macro NSIS_HOOK_PREINSTALL
  !insertmacro SW_WAIT_FOR_FOLDER "$INSTDIR"
  ; Installed elsewhere before: the program moves here, and the old copy is removed. The app
  ; repairs WORKSPACE.md and the daily-collection task on its next launch.
  ReadRegStr $R9 SHCTX "${MANUPRODUCTKEY}" ""
  ${If} $R9 != ""
  ${AndIf} $R9 != $INSTDIR
  ${AndIf} ${FileExists} "$R9\${MAINBINARYNAME}.exe"
    !insertmacro SW_WAIT_FOR_FOLDER "$R9"
    !insertmacro SW_REMOVE_PAYLOAD "$R9"
    Delete "$R9\${MAINBINARYNAME}.exe"
    Delete "$R9\uninstall.exe"
    RMDir "$R9"
  ${EndIf}
  !insertmacro SW_REMOVE_PAYLOAD "$INSTDIR"
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  !insertmacro SW_WAIT_FOR_FOLDER "$INSTDIR"
  ; The uninstaller deletes the payload's files one by one first, the marker included.
  StrCpy $SwOwnsPayload 0
  ${If} ${FileExists} "$INSTDIR\${SW_MARKER}"
    StrCpy $SwOwnsPayload 1
  ${EndIf}
!macroend

; Match the exact single action registered by register-task.ps1. Another installation
; or the old workspace installer may use the same task name.
!macro SW_REMOVE_OWNED_TASK FOLDER TASK
  System::Call 'Kernel32::SetEnvironmentVariable(t "SW_PROGRAM_FOLDER", t "${FOLDER}")'
  System::Call 'Kernel32::SetEnvironmentVariable(t "SW_COLLECTION_TASK", t "${TASK}")'
  nsExec::Exec `powershell.exe -NoProfile -NonInteractive -Command "$$task = Get-ScheduledTask -TaskPath '\' -TaskName $$env:SW_COLLECTION_TASK -ErrorAction SilentlyContinue; $$script = Join-Path $$env:SW_PROGRAM_FOLDER 'packages\opportunity-discovery\scripts\run.ps1'; $$quote = [char]34; $$prefix = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ' + $$quote + $$script + $$quote + ' -WorkspacePath '; if ($$task -and @($$task.Actions).Count -eq 1 -and $$task.Actions[0].Execute -eq 'powershell.exe' -and ([string]$$task.Actions[0].Arguments).StartsWith($$prefix, [StringComparison]::OrdinalIgnoreCase)) { $$task | Unregister-ScheduledTask -Confirm:$$false -ErrorAction Stop }"`
  Pop $0
  ${If} $0 != 0
    DetailPrint "The daily-collection task could not be checked or removed."
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTUNINSTALL
  ${If} $SwOwnsPayload = 1
    RMDir /r "$INSTDIR\python"
    RMDir /r "$INSTDIR\packages"
  ${EndIf}
  RMDir "$INSTDIR"
  ${If} $UpdateMode <> 1
    !insertmacro SW_REMOVE_OWNED_TASK "$INSTDIR" "${SW_TASK}"
  ${EndIf}
!macroend
