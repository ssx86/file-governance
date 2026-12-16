Unicode True
RequestExecutionLevel user
Name "File Governance ${VERSION}"
OutFile "${OUT}\File-Governance-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\File Governance Native"
SetCompressor /SOLID lzma
Icon "..\assets\brand.ico"
UninstallIcon "..\assets\brand.ico"
VIProductVersion "${VERSION}.0"
VIAddVersionKey "FileDescription" "File Governance"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductName" "File Governance"
VIAddVersionKey "LegalCopyright" "MIT · File Governance contributors"
!include "MUI2.nsh"
!define MUI_ICON "..\assets\brand.ico"
!define MUI_UNICON "..\assets\brand.ico"
!define MUI_WELCOMEPAGE_TEXT "安装适用于当前用户的原生磁盘工作台。$\r$\n$\r$\n首次启动将自动扫描本机固定磁盘与可用移动盘的文件元数据。关闭窗口后后台采集会继续，可从会话与设置完全退出。$\r$\n$\r$\n如已安装旧版，请先退出，旧版索引将保留。"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\FileGovernance.exe"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"
!define REG "Software\Microsoft\Windows\CurrentVersion\Uninstall\FileGovernanceNative"
Section
 SetShellVarContext current
 SetOutPath "$INSTDIR"
 IfFileExists "$INSTDIR\file-governance.exe" 0 install
 IfFileExists "$INSTDIR\Uninstall.exe" 0 busy
 ClearErrors
 FileOpen $0 "$INSTDIR\file-governance.exe" a
 IfErrors busy
 FileClose $0
 FileOpen $0 "$INSTDIR\FileGovernance.exe" a
 IfErrors busy
 FileClose $0
 Goto install
 busy:
 MessageBox MB_ICONSTOP "请先从会话与设置完全退出，关闭旧版 MCP 客户端，再运行安装程序。" /SD IDOK
 SetErrorLevel 2
 Abort
 install:
 File "${OUT}\portable\FileGovernance.exe"
 File "${OUT}\portable\file-governance.exe"
 File "${OUT}\portable\SKILL.md"
 File "${OUT}\portable\README.md"
 File "${OUT}\portable\LICENSE"
 WriteUninstaller "$INSTDIR\Uninstall.exe"
 CreateShortCut "$DESKTOP\File Governance Native.lnk" "$INSTDIR\FileGovernance.exe"
 CreateShortCut "$SMPROGRAMS\File Governance Native.lnk" "$INSTDIR\FileGovernance.exe"
 WriteRegStr HKCU "${REG}" "DisplayName" "File Governance Native"
 WriteRegStr HKCU "${REG}" "DisplayVersion" "${VERSION}"
 WriteRegStr HKCU "${REG}" "DisplayIcon" "$INSTDIR\FileGovernance.exe"
 WriteRegStr HKCU "${REG}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
 WriteRegDWORD HKCU "${REG}" "NoModify" 1
 WriteRegDWORD HKCU "${REG}" "NoRepair" 1
SectionEnd
Section "Uninstall"
 SetShellVarContext current
 IfFileExists "$INSTDIR\FileGovernance.exe" 0 check_cli
 ClearErrors
 FileOpen $0 "$INSTDIR\FileGovernance.exe" a
 IfErrors busy
 FileClose $0
 check_cli:
 IfFileExists "$INSTDIR\file-governance.exe" 0 remove
 ClearErrors
 FileOpen $0 "$INSTDIR\file-governance.exe" a
 IfErrors busy
 FileClose $0
 remove:
 ClearErrors
 Delete "$INSTDIR\file-governance.exe"
 IfErrors busy
 Delete "$INSTDIR\FileGovernance.exe"
 IfErrors busy
 Delete "$DESKTOP\File Governance Native.lnk"
 Delete "$SMPROGRAMS\File Governance Native.lnk"
 Delete "$INSTDIR\SKILL.md"
 Delete "$INSTDIR\README.md"
 Delete "$INSTDIR\LICENSE"
 Delete "$INSTDIR\Uninstall.exe"
 DeleteRegKey HKCU "${REG}"
 RMDir "$INSTDIR"
 Goto done
 busy:
 MessageBox MB_ICONSTOP "请先完全退出应用，并断开所有 MCP 客户端后重试。" /SD IDOK
 SetErrorLevel 2
 Abort
 done:
SectionEnd
