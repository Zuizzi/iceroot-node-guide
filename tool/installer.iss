; Inno Setup script for Slotwatch (called IceRoot Node Tool before 2.7.0; its files and folders keep that name). Built by .github/workflows/release-tool.yml:
; PyInstaller first writes dist\IceRoot Node Tool\, then ISCC /DAppVer=<version> installer.iss
; Per-user install (no administrator rights), Start menu shortcut, normal uninstall.

#ifndef AppVer
  #define AppVer "0.0"
#endif

[Setup]
AppId={{8F3A6C2E-1B7D-4E59-9A0C-5D2E7F41B6A3}
AppName=Slotwatch
AppVersion={#AppVer}
AppVerName=Slotwatch {#AppVer}
AppPublisher=Zuizzi (unofficial community tool)
AppPublisherURL=https://zuizzi.github.io/iceroot-node-guide/tool/
AppSupportURL=https://github.com/Zuizzi/iceroot-node-guide/issues
AppUpdatesURL=https://zuizzi.github.io/iceroot-node-guide/tool/
DefaultDirName={localappdata}\Programs\IceRoot Node Tool
DefaultGroupName=Slotwatch
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=IceRoot-Node-Tool-Setup
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\IceRoot Node Tool.exe
UninstallDisplayName=Slotwatch
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
RestartApplications=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "..\dist\IceRoot Node Tool\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[InstallDelete]
; remove files of an older version before copying the new ones
Type: filesandordirs; Name: "{app}\_internal"
; and the shortcuts with the old name
Type: files; Name: "{userprograms}\IceRoot Node Tool.lnk"
Type: files; Name: "{userdesktop}\IceRoot Node Tool.lnk"

[Icons]
Name: "{userprograms}\Slotwatch"; Filename: "{app}\IceRoot Node Tool.exe"
Name: "{userdesktop}\Slotwatch"; Filename: "{app}\IceRoot Node Tool.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\IceRoot Node Tool.exe"; Description: "Start Slotwatch"; Flags: nowait postinstall skipifsilent
; after an update started from inside the tool (silent install): open the new version again
Filename: "{app}\IceRoot Node Tool.exe"; Parameters: "--updated"; Flags: nowait; Check: WizardSilent

[UninstallRun]
Filename: "{cmd}"; Parameters: "/c taskkill /im ""IceRoot Node Tool.exe"" /f"; Flags: runhidden; RunOnceId: "StopTool"

[UninstallDelete]
; the "Start with Windows" entry the tool may have created
Type: files; Name: "{userstartup}\IceRoot Node Tool.cmd"
