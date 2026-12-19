#define AppName "Windows Skydive"
#define AppVersion "1.1.0"

[Setup]
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Chandan-14r
AppPublisherURL=https://github.com/Chandan-14r/windows-skydive
DefaultDirName={autopf}\Windows Skydive
DefaultGroupName=Windows Skydive
OutputDir=..\dist
OutputBaseFilename=WindowsSkydive-Setup-1.1.0
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=skydive.ico
VersionInfoVersion=1.1.0.0
PrivilegesRequired=lowest
UninstallDisplayIcon={app}\windows-skydive.exe

[Files]
Source: "..\backend\dist\windows-skydive\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\frontend\dist\*"; DestDir: "{app}\frontend\dist"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\app_packs\*.json"; DestDir: "{app}\app_packs"; Flags: onlyifdoesntexist
Source: "..\.env.example"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Windows Skydive"; Filename: "{app}\windows-skydive.exe"
Name: "{autodesktop}\Windows Skydive"; Filename: "{app}\windows-skydive.exe"

[Run]
Filename: "{app}\windows-skydive.exe"; Description: "Launch Windows Skydive"; Flags: nowait postinstall skipifsilent
