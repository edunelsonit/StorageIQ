#define AppName "StorageIQ"
#define AppVersion "0.2.0"

[Setup]
AppId={{2F0AC2AB-4B10-4C5B-AE10-C70C94EBC83F}
AppName={#AppName}
AppVersion={#AppVersion}
DefaultDirName={autopf}\StorageIQ
DefaultGroupName=StorageIQ
OutputDir=..\..\dist
OutputBaseFilename=StorageIQ-Setup
ArchitecturesInstallIn64BitMode=x64
PrivilegesRequired=lowest
WizardStyle=modern
UninstallDisplayIcon={app}\StorageIQ.exe

[Files]
Source: "..\..\dist\StorageIQ\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs

[Icons]
Name: "{group}\StorageIQ"; Filename: "{app}\StorageIQ.exe"
Name: "{autodesktop}\StorageIQ"; Filename: "{app}\StorageIQ.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional icons:"

[Run]
Filename: "{app}\StorageIQ.exe"; Description: "Launch StorageIQ"; Flags: postinstall nowait skipifsilent
