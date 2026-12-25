#define AppName "Windows Skydive"
#define AppVersion "1.2.2"

[Setup]
AppId={{8E5F21B9-4D1B-4C7A-9B3C-2C8A7F4D1100}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Chandan-14r
AppPublisherURL=https://github.com/Chandan-14r/windows-skydive
AppSupportURL=https://github.com/Chandan-14r/windows-skydive/issues
AppUpdatesURL=https://github.com/Chandan-14r/windows-skydive/releases
DefaultDirName={autopf}\Windows Skydive
DefaultGroupName=Windows Skydive
OutputDir=..\dist
OutputBaseFilename=WindowsSkydive-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupIconFile=skydive.ico
VersionInfoVersion=1.2.2.0
PrivilegesRequired=lowest
CloseApplications=yes
RestartApplications=no
UninstallDisplayIcon={app}\windows-skydive.exe
UninstallDisplayName={#AppName} {#AppVersion}

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional options:"; Flags: unchecked
Name: "autostart"; Description: "Start Windows Skydive when I sign in to Windows"; GroupDescription: "Additional options:"; Flags: unchecked

[Files]
Source: "..\backend\dist\windows-skydive\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\frontend\dist\*"; DestDir: "{app}\frontend\dist"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\app_packs\*.json"; DestDir: "{app}\app_packs"; Flags: onlyifdoesntexist
Source: "..\plugins\*.py"; DestDir: "{app}\plugins"; Flags: ignoreversion
Source: "..\agents\*.md"; DestDir: "{app}\agents"; Flags: ignoreversion
Source: "..\.env.example"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Windows Skydive"; Filename: "{app}\windows-skydive.exe"
Name: "{autodesktop}\Windows Skydive"; Filename: "{app}\windows-skydive.exe"; Tasks: desktopicon
Name: "{userstartup}\Windows Skydive"; Filename: "{app}\windows-skydive.exe"; Tasks: autostart

[Run]
Filename: "{app}\windows-skydive.exe"; Description: "Launch Windows Skydive"; Flags: nowait postinstall skipifsilent
